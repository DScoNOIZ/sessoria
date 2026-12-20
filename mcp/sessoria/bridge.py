"""Serve bridge for the MCP server (MCP process itself stays read-only).

All mutations go through the opencode serve HTTP surface using fixed path
templates plus validated identifiers. Conflict order (verbatim):
dry_run -> fork (new UUID) -> update (skip-if-unchanged) -> explicit overwrite.

Serve base resolution (no hardcoded-port assumption — desktop sidecar
ports rotate each restart): explicit OPENCODE_SERVE_URL env (kept,
probed first) -> live discovery (desktop logs, opencode.log,
loopback LISTEN sockets, 4096 fallback) -> clear ConnectionError
naming how to set the env. Probes use a 2 s timeout and accept only a
serve-shaped answer (HTTP 200 + JSON); a bare HTTP response is not
enough. Basic auth (OPENCODE_SERVER_USERNAME/PASSWORD) is retried only
after an unauthenticated 401 and only for candidates with serve-specific
evidence (explicit env or a desktop log port) — never for arbitrary
loopback listeners. The working base is cached for the process lifetime
and dropped on transport failure.

Guards:
- loopback allowlist checked BEFORE any roundtrip (no variable hosts);
- identifiers validated against a strict shape (no traversal, no metachars);
- argv-style fixed paths only (no shell, no string-built commands);
- 20 s step timeout, response body hard-capped;
- literal queries capped at 1000 chars, ReDoS shapes rejected.
"""

import contextlib
import http.client
import json
import os
import re
import urllib.parse

STEP_TIMEOUT = 20
MAX_BODY = 20001
LITERAL_MAX = 1000

ALLOW_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
DEFAULT_SERVE_URL = "http://127.0.0.1:4096"

# Discovery (FIX stage11: desktop sidecar ports are ephemeral — :4096 is
# usually dead → ECONNREFUSED). Order: explicit OPENCODE_SERVE_URL env
# (kept, probed first) → live discovery → clear ConnectionError naming
# how to set the env. Probes use a fast timeout and require a serve-shaped
# answer (200 + JSON); auth is only retried on 401 for evidence-backed
# candidates. Loopback-only: candidates are 127.0.0.1/::1 by construction,
# and every candidate passes check_origin BEFORE any roundtrip (SSRF guard).
PROBE_TIMEOUT = 2
_PROBE_PATH = "/api/session?limit=1"
_OPCODE_LOG = os.path.expanduser("~/.local/share/opencode/log/opencode.log")
_DESKTOP_LOGS = os.path.expanduser("~/.config/ai.opencode.desktop/logs")
_PORT_RX = re.compile(r"(?:127\.0\.0\.1|localhost):(\d{2,5})")
_SERVE_CACHE = {"base": None, "auth": False}


def _auth_header():
    """Basic auth for desktop serve (mirrors plugin serveAuthHeader)."""
    try:
        user = os.environ.get("OPENCODE_SERVER_USERNAME", "")
        secret = os.environ.get("OPENCODE_SERVER_PASSWORD", "")
    except Exception:
        return {}
    if not user or not secret:
        return {}
    try:
        import base64
        token = base64.b64encode(("%s:%s" % (user, secret)).encode()).decode()
    except Exception:
        return {}
    return {"Authorization": "Basic " + token}


def _tail_ports(path, cap=65536):
    """Newest-first loopback ports from the tail of a log file."""
    found = []
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            try:
                fh.seek(0, os.SEEK_END)
                size = fh.tell()
                fh.seek(max(0, size - cap))
                if size > cap:
                    fh.readline()
            except Exception:
                fh.seek(0)
            text = fh.read(cap)
    except Exception:
        return found
    for match in _PORT_RX.finditer(text):
        try:
            port = int(match.group(1))
        except ValueError:
            continue
        if 1024 < port < 65536 and port not in found:
            found.append(port)
    found.reverse()
    return found


def _desktop_log_ports():
    """Ports from the latest desktop logs dir (server.log, then main.log)."""
    try:
        names = sorted(n for n in os.listdir(_DESKTOP_LOGS)
                       if re.fullmatch(r"\d{8}T\d{6}", n))
    except Exception:
        return []
    if not names:
        return []
    out = []
    latest = os.path.join(_DESKTOP_LOGS, names[-1])
    for leaf in ("server.log", "main.log"):
        for port in _tail_ports(os.path.join(latest, leaf)):
            if port not in out:
                out.append(port)
    return out


def _proc_listener_ports():
    """Loopback LISTEN ports via /proc/net/tcp{,6} (file reads only)."""
    ports = []
    for path, loop in (("/proc/net/tcp", ("0100007F",)),
                       ("/proc/net/tcp6", ("00000000000000000000000001000000",))):
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as fh:
                fh.readline()
                for line in fh:
                    parts = line.split()
                    if len(parts) < 4 or parts[3] != "0A":
                        continue
                    addr = parts[1]
                    if ":" not in addr:
                        continue
                    ip, hexport = addr.rsplit(":", 1)
                    if ip not in loop:
                        continue
                    try:
                        port = int(hexport, 16)
                    except ValueError:
                        continue
                    if 1024 < port < 65536 and port not in ports:
                        ports.append(port)
        except Exception:
            continue
    return ports


def _candidate_ports():
    """Ordered unique candidate serve ports: [(port, may_auth)] (newest first).

    may_auth is True only for serve-specific evidence: the explicit
    OPENCODE_SERVE_URL port or a port seen in the desktop logs. Ports
    harvested from generic loopback listeners never receive credentials.
    """
    ordered = []

    def add(port, may_auth=False):
        for i, (known, known_auth) in enumerate(ordered):
            if known == port:
                if may_auth and not known_auth:
                    ordered[i] = (port, True)
                return
        ordered.append((port, may_auth))

    for port in _desktop_log_ports():
        add(port, True)
    for port in _tail_ports(_OPCODE_LOG):
        add(port)
    for port in _proc_listener_ports():
        add(port)
    try:
        explicit = os.environ.get("OPENCODE_SERVE_URL", "")
        port = urllib.parse.urlparse(explicit or "").port
        if port and 1024 < port < 65536:
            add(port, True)
            ordered.sort(key=lambda item: item[0] != port)  # explicit first
    except Exception:
        pass
    add(4096)
    return ordered


def _serve_marker(status, content_type, raw):
    """Serve-specific answer shape: 200 + JSON from the v2 /api probe."""
    if status != 200 or "json" not in (content_type or "").lower():
        return False
    try:
        data = json.loads(raw.decode("utf-8", "replace"))
    except Exception:
        return False
    if isinstance(data, list):
        return all(isinstance(item, dict) for item in data)
    if isinstance(data, dict):
        return (not data) or any(k in data for k in ("data", "sessions", "items"))
    return False


def _probe_alive(base_url, may_auth=False):
    """True only when the base answers like opencode serve (200 + JSON).

    The probe is unauthenticated first. Basic auth is retried only after a
    401 and only when the candidate has serve-specific evidence (may_auth).
    """
    try:
        base = check_origin(base_url)
    except Exception:
        return False
    parts = urllib.parse.urlparse(base)
    host = parts.hostname or "127.0.0.1"
    port = parts.port or 4096
    conn_cls = (http.client.HTTPSConnection if parts.scheme == "https"
                else http.client.HTTPConnection)

    def attempt(headers):
        conn = conn_cls(host, port, timeout=PROBE_TIMEOUT)
        try:
            conn.request("GET", _PROBE_PATH, headers=headers)
            resp = conn.getresponse()
            raw = resp.read(4096)
            return resp.status, resp.getheader("content-type") or "", raw
        finally:
            with contextlib.suppress(Exception):
                conn.close()

    try:
        status, ctype, raw = attempt({})
    except Exception:
        return False
    if _serve_marker(status, ctype, raw):
        return True
    auth = _auth_header()
    if status == 401 and may_auth and auth:
        try:
            status, ctype, raw = attempt(auth)
        except Exception:
            return False
        return _serve_marker(status, ctype, raw)
    return False


def _no_serve_error(tried):
    return ("opencode serve unreachable (tried %s); desktop sidecar ports "
            "rotate each restart — find the live port in the latest "
            "~/.config/ai.opencode.desktop/logs/*/main.log "
            "(127.0.0.1:PORT) or via `ss -ltn`, then set "
            "OPENCODE_SERVE_URL=http://127.0.0.1:<PORT> (loopback only)"
            % (", ".join(tried) if tried else "no candidates"))


def resolve_serve_url():
    """Serve base URL: explicit env first, then live discovery (cached)."""
    cached = _SERVE_CACHE.get("base")
    if cached and _probe_alive(cached, may_auth=_SERVE_CACHE.get("auth", False)):
        return cached
    tried = []
    for port, may_auth in _candidate_ports():
        base = "http://127.0.0.1:%d" % port
        tried.append(base)
        if _probe_alive(base, may_auth=may_auth):
            _SERVE_CACHE["base"] = base
            _SERVE_CACHE["auth"] = may_auth
            return base
    _SERVE_CACHE["base"] = None
    _SERVE_CACHE["auth"] = False
    raise ConnectionError(_no_serve_error(tried))

_ID_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-]{0,120}$")

# Nested-quantifier / optional-atom-chain shapes stay rejected even though the
# MCP search path treats every query as a literal (regex mode not exposed).
_REDOS_SUBS = (")+", ")*", "++", "**", "+*", "*+", "|(|", "(|(")


def serve_url():
    """Serve base URL from env, defaulting to loopback.

    The env value is honored verbatim when explicitly set. When unset,
    callers that need a LIVE base should use resolve_serve_url()
    (explicit env → live discovery → clear error); bridge_call() does.
    """
    return os.environ.get("OPENCODE_SERVE_URL", DEFAULT_SERVE_URL)


def check_origin(base_url):
    """Validate origin BEFORE any roundtrip; raise on violation."""
    parts = urllib.parse.urlparse(base_url)
    host = parts.hostname or ""
    if host not in ALLOW_HOSTS:
        raise PermissionError("host not allowlisted: %s" % host)
    if parts.scheme == "http" and host in ALLOW_HOSTS:
        return base_url
    if parts.scheme == "https":
        return base_url
    raise ValueError("unsupported scheme for serve bridge")


def check_id(value, label="id"):
    """Validate session/message/part identifiers (strict shape)."""
    if not isinstance(value, str) or not _ID_RX.match(value):
        raise ValueError("bad %s shape" % label)
    return value


def check_query(query):
    """Cap literal queries; reject ReDoS shapes (never inside FTS MATCH)."""
    text = str(query or "")
    if len(text) > LITERAL_MAX:
        raise ValueError("query over 1000 chars")
    for shape in _REDOS_SUBS:
        if shape in text:
            raise ValueError("ReDoS shape rejected")
    if len(text) > 300 and ("(" in text or "[" in text):
        raise ValueError("query over 300 chars with group syntax")
    return text


def strip_controls(text):
    """Drop control chars (keep newline/tab); redaction happens separately."""
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", str(text))


def bridge_call(method, path, body=None, base_url=None):
    """One bounded roundtrip to the serve bridge; returns parsed payload."""
    if base_url is not None:
        base = check_origin(base_url)
    else:
        explicit = os.environ.get("OPENCODE_SERVE_URL")
        if explicit:
            try:
                base = check_origin(explicit)
            except Exception:
                raise
            if not _probe_alive(base, may_auth=True):
                try:
                    base = resolve_serve_url()
                except ConnectionError:
                    raise ConnectionError(
                        _no_serve_error([explicit]))
        else:
            base = resolve_serve_url()
    parts = urllib.parse.urlparse(base)
    host = parts.hostname or "127.0.0.1"
    port = parts.port or 4096
    use_tls = parts.scheme == "https"
    payload = None
    headers = {"Content-Type": "application/json"}
    headers.update(_auth_header())
    if body is not None:
        payload = json.dumps(body, ensure_ascii=False)
    conn_cls = http.client.HTTPSConnection if use_tls else http.client.HTTPConnection
    conn = conn_cls(host, port, timeout=STEP_TIMEOUT)
    try:
        try:
            conn.request(method, path, body=payload, headers=headers)
            resp = conn.getresponse()
            raw = resp.read(MAX_BODY)
        except (OSError, TimeoutError, http.client.HTTPException) as exc:
            _SERVE_CACHE["base"] = None
            _SERVE_CACHE["auth"] = False
            raise ConnectionError(
                _no_serve_error([base]) + " (last: %s)" % exc)
        text = strip_controls(raw.decode("utf-8", errors="replace"))
        if resp.status >= 400:
            raise RuntimeError("serve %s %s -> %s: %s"
                               % (method, path, resp.status, text[:300]))
        ctype = resp.getheader("content-type") or ""
        if "json" in ctype:
            try:
                return json.loads(text)
            except Exception:
                return {"text": text}
        return {"text": text}
    finally:
        conn.close()


def status_map(base_url=None):
    """Best-effort busy map from the serve surface; {} when unreachable.

    Desktop 2.5.1 exposes no /api/session/status route (shipped cli
    strings): the call fails 4xx and degrades to {}, so the busy guard
    never blocks on an unknown status.
    """
    try:
        data = bridge_call("GET", "/api/session/status", base_url=base_url)
    except Exception:
        return {}
    inner = data.get("text", data) if isinstance(data, dict) else {}
    if not isinstance(inner, dict):
        return {}
    out = {}
    for key, val in inner.items():
        if isinstance(val, str):
            out[key] = val
        elif isinstance(val, dict):
            out[key] = str(val.get("type", "idle"))
        else:
            out[key] = "idle"  # unknown status shape: never raise, never block
    return out
