/** Pure guards for Sessoria session tools (no SDK imports; bun-testable).
 * Mirrors src/curate.py semantics 1:1 — confirmHash vectors must match.
 */
import { createHash } from "node:crypto"

export const ALLOW = new Set(["list", "search", "read", "info", "transcript"])
export const ASK = new Set(["fork", "rename", "part_update", "todo_update"])
export const DENY = new Set(["message_remove", "part_remove", "revert", "unrevert", "remove"])

export const PERMISSION_EDIT = "session_edit"
export const PERMISSION_DESTROY = "session_destroy"

export const MAX_OUTPUT_CHARS = 20000
const SNIPPET_LEN = 160

export function shortName(tool: string): string {
  return tool.includes("opencode_session_") ? tool.split("opencode_session_").pop()! : tool
}

export function tier(tool: string): "allow" | "ask" | "deny" {
  const n = shortName(tool)
  if (ALLOW.has(n)) return "allow"
  if (ASK.has(n)) return "ask"
  if (DENY.has(n)) return "deny"
  throw new Error(`unknown curator tool: ${tool}`)
}

/** Deterministic JSON for hashing (parity with Python json.dumps sort_keys, compact separators).
 *  `undefined` serializes as `"null"` (same as null): hashes stay stable for present-but-undefined
 *  optional fields, and Python None maps to null. Callers should omit absent fields instead. */
export function stableStringify(v: unknown): string {
  if (v === null || typeof v !== "object") return JSON.stringify(v) ?? "null"
  if (Array.isArray(v)) return `[${v.map(stableStringify).join(",")}]`
  const keys = Object.keys(v as Record<string, unknown>).sort()
  return `{${keys.map((k) => `${JSON.stringify(k)}:${stableStringify((v as Record<string, unknown>)[k])}`).join(",")}}`
}

export function confirmHash(target: Record<string, unknown>): string {
  return createHash("sha256").update(stableStringify(target)).digest("hex")
}

export function resolveSid(sidOrAlias: string | undefined, current: string): string {
  if (!sidOrAlias || sidOrAlias === "" || sidOrAlias === "current") return current
  return sidOrAlias
}

/** Session ids are used as permission patterns and keys; reject arbitrary strings. */
export const SESSION_ID_RX = /^ses_[A-Za-z0-9_-]+$/

export function assertSessionIdShape(sid: string): string {
  if (!SESSION_ID_RX.test(sid)) throw new Error(`invalid session id: ${sid}`)
  return sid
}

const SECRET_RX: Array<[RegExp, string]> = [
  [/sk-[A-Za-z0-9\-_]{8,}/g, "sk-***"],
  [/ghp_[A-Za-z0-9]{8,}/g, "ghp_***"],
  [/gho_[A-Za-z0-9]{8,}/g, "gho_***"],
  [/AKIA[0-9A-Z]{12,}/g, "AKIA***"],
  [/xox[baprs]-[A-Za-z0-9\-]{6,}/g, "xox***"],
  [/-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----/g, "[redacted-key]"],
  [/(api[_-]?key|token|secret|password)["']?\s*[:=]\s*['"]?([^\s'\";,]{4,})/gi, "$1=***"],
  [/bearer\s+[A-Za-z0-9\-._~+/=]{8,}/gi, "bearer ***"],
]

export function redact(text: string): string {
  try {
    let s = String(text)
    for (const [rx, repl] of SECRET_RX) s = s.replace(rx, repl as string)
    return s
  } catch {
    return "[redacted]"
  }
}

export function snip(text: string, len = SNIPPET_LEN): string {
  const t = String(text).split(/\s+/).join(" ")
  return t.length <= len ? t : t.slice(0, len) + "…"
}

export function capOutput(text: string): string {
  if (text.length <= MAX_OUTPUT_CHARS) return text
  return text.slice(0, MAX_OUTPUT_CHARS) + "\n[truncated:output-cap]"
}

export function clampLimit(v: unknown, def = 10): number {
  const n = Number(v)
  if (!Number.isFinite(n)) return def
  return Math.max(1, Math.min(50, Math.floor(n)))
}

export class NeedsConfirm extends Error {}
export class Denied extends Error {}
export class BusyError extends Error {
  sessionID: string
  status: string
  constructor(sessionID: string, status = "busy") {
    super(`session busy: ${sessionID} (status: ${status})`)
    this.sessionID = sessionID
    this.status = status
  }
}

/** SDK SessionStatus is idle | retry | busy: anything that is not explicitly idle blocks writes. */
export function assertNotBusy(statusMap: Record<string, string>, sessionID: string): void {
  const status = statusMap?.[sessionID]
  if (status && status !== "idle") throw new BusyError(sessionID, status)
}

/** True only for payloads that actually carry summary/compaction content, not free-text mentions. */
function hasSummaryPayload(v: unknown): boolean {
  if (Array.isArray(v)) return v.some(hasSummaryPayload)
  if (v === null || typeof v !== "object") return false
  for (const [k, val] of Object.entries(v as Record<string, unknown>)) {
    const key = k.toLowerCase()
    if (key === "summary" && val != null) return true
    if (key === "type" && typeof val === "string" && /^(compaction|summary)$/i.test(val)) return true
    if (key === "include" && typeof val === "string" && /compaction|summary/i.test(val)) return true
    if (hasSummaryPayload(val)) return true
  }
  return false
}

export function checkNoSummaryWithoutForce(target: unknown, force: boolean): void {
  if (force) return
  if (hasSummaryPayload(target)) throw new Denied("summary/compaction path requires force=true")
}

export function gateExecute(opts: {
  tool: string
  confirm?: boolean
  confirmHash?: string
  target?: Record<string, unknown>
  statusMap?: Record<string, string>
  sessionID?: string
  force?: boolean
}): { permission: string } {
  const name = shortName(opts.tool)
  const t = tier(opts.tool)
  if (t === "allow") return { permission: "allow" }
  const sid = opts.sessionID ?? (opts.target?.sessionID as string | undefined) ?? ""
  assertNotBusy(opts.statusMap ?? {}, sid)
  if (t === "ask") {
    if (!opts.confirm) {
      throw new NeedsConfirm(
        `${name}: dry_run preview only — re-invoke with confirm=true (skip-if-unchanged; overwrite needs explicit flag)`,
      )
    }
    checkNoSummaryWithoutForce(opts.target ?? {}, opts.force ?? false)
    return { permission: PERMISSION_EDIT }
  }
  // deny tier: confirm hash first, then the summary guard
  const expected = confirmHash(opts.target ?? {})
  if (!opts.confirmHash || opts.confirmHash !== expected) {
    throw new Denied(`${name}: deny-by-default — re-invoke with confirmHash=${expected} plus export-backup attached`)
  }
  checkNoSummaryWithoutForce(opts.target ?? {}, opts.force ?? false)
  return { permission: PERMISSION_DESTROY }
}

/** Bounded session/message row for list/info outputs (keys: sid,mid,ts,role,snip). */
export function toBoundedRow(sid: string, mid: string, ts: number, role: string, text: string): string {
  return capOutput(redact(JSON.stringify({ sid, mid, ts, role, snip: snip(text) })))
}
