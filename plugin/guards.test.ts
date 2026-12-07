import { describe, expect, test } from "bun:test"
import {
  assertNotBusy,
  assertSessionIdShape,
  BusyError,
  capOutput,
  checkNoSummaryWithoutForce,
  clampLimit,
  confirmHash,
  Denied,
  gateExecute,
  NeedsConfirm,
  redact,
  resolveSid,
  shortName,
  stableStringify,
  tier,
} from "./guards"

describe("tiers", () => {
  test("allow/ask/deny split", () => {
    for (const t of ["list", "search", "read", "info", "transcript"]) expect(tier(t)).toBe("allow")
    for (const t of ["fork", "rename", "part_update", "todo_update"]) expect(tier(t)).toBe("ask")
    for (const t of ["message_remove", "part_remove", "revert", "unrevert", "remove"])
      expect(tier(t)).toBe("deny")
    expect(tier("opencode_session_search")).toBe("allow")
    expect(() => tier("drop_database")).toThrow()
  })
  test("shortName strips prefix", () => {
    expect(shortName("opencode_session_fork")).toBe("fork")
  })
})

describe("tripwires (parity with tests/test_stage2.py)", () => {
  test("update without confirm -> NeedsConfirm", () => {
    expect(() => gateExecute({ tool: "opencode_session_fork", target: { sessionID: "ses_x" } })).toThrow(
      NeedsConfirm,
    )
  })
  test("confirm allows ask tier", () => {
    expect(
      gateExecute({ tool: "opencode_session_rename", confirm: true, target: { a: 1 }, sessionID: "s" })
        .permission,
    ).toBe("session_edit")
  })
  test("summary without force -> Denied", () => {
    expect(() =>
      gateExecute({
        tool: "opencode_session_fork",
        confirm: true,
        target: { include: "skip-compaction" },
        sessionID: "s",
      }),
    ).toThrow(Denied)
  })
  test("busy -> BusyError", () => {
    expect(() => assertNotBusy({ ses_b: "busy" }, "ses_b")).toThrow(BusyError)
    expect(() => assertNotBusy({ ses_b: "retry" }, "ses_b")).toThrow(BusyError)
    expect(() => assertNotBusy({ ses_b: "idle" }, "ses_b")).not.toThrow()
    expect(() => assertNotBusy({}, "ses_b")).not.toThrow()
    expect(() =>
      gateExecute({
        tool: "opencode_session_fork",
        confirm: true,
        target: {},
        statusMap: { ses_b: "busy" },
        sessionID: "ses_b",
      }),
    ).toThrow(BusyError)
    expect(() =>
      gateExecute({
        tool: "opencode_session_fork",
        confirm: true,
        target: {},
        statusMap: { ses_b: "retry" },
        sessionID: "ses_b",
      }),
    ).toThrow(BusyError)
  })
  test("summary gate is structural and runs after confirm", () => {
    expect(
      gateExecute({
        tool: "opencode_session_rename",
        confirm: true,
        target: { sessionID: "s", title: "summary of work" },
        sessionID: "s",
      }).permission,
    ).toBe("session_edit")
    expect(() =>
      gateExecute({
        tool: "opencode_session_fork",
        target: { sessionID: "s", part: { type: "compaction" } },
        sessionID: "s",
      }),
    ).toThrow(NeedsConfirm)
  })
  test("busy gate uses target sessionID", () => {
    expect(() =>
      gateExecute({
        tool: "opencode_session_fork",
        confirm: true,
        target: { sessionID: "ses_b" },
        statusMap: { ses_b: "busy" },
      }),
    ).toThrow(BusyError)
  })
  test("destructive without hash -> Denied; with hash -> allow", () => {
    const target = { sessionID: "ses_x" }
    expect(() =>
      gateExecute({ tool: "opencode_session_remove", target, sessionID: "ses_x" }),
    ).toThrow(Denied)
    expect(() =>
      gateExecute({
        tool: "opencode_session_remove",
        target,
        sessionID: "ses_x",
        confirmHash: "deadbeefdeadbeef",
      }),
    ).toThrow(Denied)
    expect(
      gateExecute({
        tool: "opencode_session_remove",
        target,
        sessionID: "ses_x",
        confirmHash: confirmHash(target),
      }).permission,
    ).toBe("session_destroy")
  })
})

describe("parity + bounds", () => {
  test("confirmHash matches python vector", () => {
    // python: hashlib.sha256(json.dumps({"messageID":"m","sessionID":"s"},sort_keys=True,
    //        separators=(",",":"),ensure_ascii=False).encode()).hexdigest()
    expect(stableStringify({ sessionID: "s", messageID: "m" })).toBe('{"messageID":"m","sessionID":"s"}')
    expect(confirmHash({ sessionID: "s", messageID: "m" })).toBe(
      "241fb0a8fbb0158ddabfa32254f6a1b5a97282e5eafb005cb086edd8010dd96e",
    )
  })
  test("current alias", () => {
    expect(resolveSid("current", "ses_abc")).toBe("ses_abc")
    expect(resolveSid(undefined, "ses_abc")).toBe("ses_abc")
    expect(resolveSid("ses_x", "ses_abc")).toBe("ses_x")
  })
  test("redact + cap", () => {
    expect(redact("k sk-abcdef1234567890 t")).not.toContain("sk-abcdef")
    expect(capOutput("x".repeat(30000)).length).toBeLessThanOrEqual(20000 + 64)
    expect(clampLimit(999)).toBe(50)
  })
  test("redact JSON-quoted and unquoted secrets", () => {
    expect(redact('{"password":"hunter2"}')).not.toContain("hunter2")
    expect(redact('"token": "abcd1234"')).not.toContain("abcd1234")
    expect(redact("api_key=hunter2")).not.toContain("hunter2")
    expect(redact('secret: "xyz98765"')).not.toContain("xyz98765")
    expect(redact('{"title":"hunter2 is not a secret key"}')).toContain("hunter2 is not a secret key")
  })
  test("summary gate force passes", () => {
    expect(() => checkNoSummaryWithoutForce({ a: "compaction" }, true)).not.toThrow()
  })
  test("summary gate scoped to payloads, not free text", () => {
    expect(() => checkNoSummaryWithoutForce({ title: "summary of work" }, false)).not.toThrow()
    expect(() => checkNoSummaryWithoutForce({ title: "compaction report" }, false)).not.toThrow()
    expect(() => checkNoSummaryWithoutForce({ include: "skip-compaction" }, false)).toThrow(Denied)
    expect(() => checkNoSummaryWithoutForce({ parts: [{ type: "compaction" }] }, false)).toThrow(Denied)
    expect(() => checkNoSummaryWithoutForce({ summary: "done" }, false)).toThrow(Denied)
    expect(() => checkNoSummaryWithoutForce({ summary: null }, false)).not.toThrow()
  })
  test("session id shape validated", () => {
    expect(assertSessionIdShape("ses_abc123")).toBe("ses_abc123")
    expect(() => assertSessionIdShape("../../etc/passwd")).toThrow()
    expect(() => assertSessionIdShape("")).toThrow()
  })
  test("undefined serializes as null (documented)", () => {
    expect(stableStringify({ a: undefined })).toBe('{"a":null}')
    expect(stableStringify([undefined])).toBe("[null]")
  })
})
