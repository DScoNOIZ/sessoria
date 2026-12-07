/** Sessoria session plugin (Phase 2).
 *
 * Install (project + global — decision from research):
 *   project: opencode.json -> { "plugin": ["file://<repo-root>/plugin"] }
 *   global:  ~/.config/opencode/opencode.json -> same entry (or copy plugin/+src/ preserving layout)
 * Why a real plugin (not .opencode/tools/ custom file): tools need PluginInput.client
 * (bound SDK loopback for ALL reads+writes); bare custom tool files
 * get ToolContext only (registry.ts:125-197 fromPlugin; index.ts:56 PluginInput).
 *
 * Layout requirement: plugin/../src/cli_search.py must exist (search shells to Phase-1
 * core). If copied elsewhere, set env SESSORIA_CORE (legacy CHATOP_CORE) to
 * the Sessoria root.
 *
 * Write path rule: NEVER raw SQL to opencode.db. Reads: Phase-1 core (RO sqlite,
 * immutable=1) for search; SDK GET for list/info/read/transcript. Writes: ONLY via
 * input.client loopback (client.session.* + bound raw bridge for message/part
 * DELETE + part PATCH missing from SDK), gated by Permission.ask + busy check
 * (mirror run-state assertNotBusy) + confirmHash + export-backup for the deny tier.
 * fork sends messageID only — server preserves parentID/tail_start_id
 * (session.ts:691-732). No serverUrl/global fetch anywhere: host binds
 * input.client with in-process loopback fetch when Server.url is unset.
 */
import { tool } from "@opencode-ai/plugin"
import type { Plugin } from "@opencode-ai/plugin"
import { execFile } from "node:child_process"
import { fileURLToPath } from "node:url"
import { promisify } from "node:util"
import {
  assertNotBusy,
  assertSessionIdShape,
  capOutput,
  clampLimit,
  confirmHash,
  Denied,
  gateExecute,
  MAX_OUTPUT_CHARS,
  NeedsConfirm,
  PERMISSION_DESTROY,
  PERMISSION_EDIT,
  redact,
  resolveSid,
  shortName,
  snip,
} from "./guards.js"

const execFileP = promisify(execFile)

type Ctx = {
  sessionID: string
  directory: string
  ask: (req: {
    permission: string
    patterns: string[]
    always: string[]
    metadata: Record<string, unknown>
  }) => Promise<void>
}

const ORDER = "dry_run -> fork (new UUID) -> update (skip-if-unchanged) -> explicit overwrite"
const NO_SQL = "writes go only through the serve bridge; raw SQL to opencode.db is forbidden"

function preview(toolName: string, target: Record<string, unknown>, sid: string): string {
  return capOutput(
    redact(
      JSON.stringify(
        { tool: shortName(toolName), sid, target, confirmHash: confirmHash(target), order: ORDER },
        null,
        1,
      ),
    ),
  )
}

function backupDoc(kind: string, payload: unknown): string {
  const text = redact(JSON.stringify({ backup_kind: kind, payload }, null, 1))
  if (text.length > MAX_OUTPUT_CHARS) return text.slice(0, MAX_OUTPUT_CHARS) + "\n[truncated:backup-cap]"
  return text
}

async function askGate(ctx: Ctx, permission: string, sid: string, toolName: string, target: unknown) {
  assertSessionIdShape(sid)
  try {
    await ctx.ask({
      permission,
      patterns: [sid],
      always: [`${permission}:${sid}`],
      metadata: { tool: shortName(toolName), sid, target },
    })
  } catch (e) {
    throw new Denied(
      `permission ${permission} not granted for ${shortName(toolName)}: ${(e as Error)?.message ?? String(e)}`,
    )
  }
}

async function statusMap(client: any): Promise<Record<string, string>> {
  // Fail closed: a status error must never be read as "idle" on a write path.
  const res = await client.session.status()
  const data = res?.data ?? res ?? {}
  const out: Record<string, string> = {}
  for (const [k, v] of Object.entries<any>(data))
    out[k] = typeof v === "string" ? v : (v?.type ?? "unknown")
  return out
}

function errText(e: unknown): string {
  return capOutput(redact(`error: ${(e as Error)?.message ?? String(e)}`))
}

/** The calling session is busy for the duration of this tool call, so exempt it from the busy check.
 *  Refusals that must still apply to the current session (e.g. deleting it) stay at the call site. */
async function assertWritable(client: any, ctx: Ctx, sid: string): Promise<void> {
  if (sid === ctx.sessionID) return
  assertNotBusy(await statusMap(client), sid)
}

function partText(p: any): string {
  if (p?.type === "text" || p?.type === "reasoning") return p.text ?? ""
  if (p?.type === "tool") return `tool:${p.tool ?? ""} ${JSON.stringify(p?.state?.input ?? {})}`
  if (p?.type === "patch") return `[patch] ${JSON.stringify(p ?? {}).slice(0, 300)}`
  return JSON.stringify(p ?? {}).slice(0, 300)
}

function skipCompaction(parts: any[], force: boolean): any[] {
  if (force) return parts
  return parts.filter((p) => p?.type !== "compaction")
}

export const SessoriaPlugin: Plugin = async (input) => {
  const client: any = (input as any).client

  // SESSORIA_CORE is primary; CHATOP_CORE stays a deprecated fallback.
  const CORE =
    process.env["SESSORIA_CORE"] ??
    process.env["CHATOP_CORE"] ??
    fileURLToPath(new URL("../src/cli_search.py", import.meta.url)).replace(/\/src\/cli_search\.py$/, "")

  /* All I/O via input.client loopback (bound in-process fetch, ephemeral sidecar
   * port safe). No serverUrl / global fetch anywhere (host plugin/index.ts:151-156).
   * SDK covers list/get/update/messages/message/todo/fork/revert/unrevert/delete;
   * message+part DELETE and part PATCH are missing from SDK codegen, so they go
   * through the SAME bound hey-api client (client._client) — never global fetch. */
  function rawBridge(): any {
    const raw = (client as any)?._client ?? (client as any)?.session?._client
    if (!raw || typeof raw.request !== "function")
      throw new Error("bound client unavailable (loopback)")
    return raw
  }

  function unwrap(res: any): any {
    return res?.data ?? res ?? {}
  }

  async function getMessage(sid: string, messageID: string): Promise<any> {
    const res = await client.session.message({ path: { id: sid, messageID } })
    return unwrap(res)
  }

  async function getTodo(sid: string): Promise<any> {
    const res = await client.session.todo({ path: { id: sid } })
    return unwrap(res)
  }

  async function deleteMessage(sid: string, messageID: string): Promise<any> {
    const res = await rawBridge().delete({
      url: "/session/{id}/message/{messageID}",
      path: { id: sid, messageID },
    })
    return unwrap(res)
  }

  async function deletePart(sid: string, messageID: string, partID: string): Promise<any> {
    const res = await rawBridge().delete({
      url: "/session/{id}/message/{messageID}/part/{partID}",
      path: { id: sid, messageID, partID },
    })
    return unwrap(res)
  }

  async function patchPart(sid: string, messageID: string, partID: string, body: unknown): Promise<any> {
    const res = await rawBridge().patch({
      url: "/session/{id}/message/{messageID}/part/{partID}",
      path: { id: sid, messageID, partID },
      body,
      headers: { "Content-Type": "application/json" },
    })
    return unwrap(res)
  }

  const T = tool as any
  const S = T.schema

  /* ---------------- read-only (allow) ---------------- */

  const opencode_session_list = T({
    description: "List opencode sessions (read-only, bounded). Use search=`...` to filter by title.",
    args: {
      search: S.string().optional().describe("title substring filter"),
      limit: S.number().optional().describe("max rows (1-50, default 10)"),
    },
    async execute(args: any) {
      try {
        // HYPOTHESIS: installed SDK types expose only query.directory for /session,
        // so title search and limit are applied client-side.
        const res = await client.session.list({ query: {} })
        const rows = (res?.data ?? res ?? []) as any[]
        const q = args.search ? String(args.search).toLowerCase() : ""
        const filtered = q
          ? rows.filter((s: any) => String(s.title ?? "").toLowerCase().includes(q))
          : rows
        const out = filtered.slice(0, clampLimit(args.limit)).map((s: any) => ({
          sid: s.id,
          title: snip(s.title ?? "", 120),
          ts: s.timeUpdated ?? s?.time?.updated ?? 0,
          dir: s.directory ?? "",
        }))
        return capOutput(redact(JSON.stringify({ hits: out }, null, 1)))
      } catch (e) {
        return errText(e)
      }
    },
  })

  const opencode_session_search = T({
    description:
      "Full-text search over session history (read-only Phase-1 core: FTS5 sidecar + LIKE fallback). Prefixes: user:/assistant:/thought:/patch:/tool:. Keys: sid,mid,ts,role,snip.",
    args: {
      query: S.string().describe("query with optional scope prefix"),
      mode: S.string().optional().describe("auto|fts|like|title (default auto)"),
      limit: S.number().optional().describe("max hits (1-50, default 10)"),
    },
    async execute(args: any) {
      try {
        const policy = `${CORE}/src/cli_search.py`
        const mode = String(args.mode ?? "auto")
        const { stdout } = await execFileP(
          "python3",
          [policy, String(args.query), "--mode", mode, "--limit", String(clampLimit(args.limit))],
          { timeout: 20000, maxBuffer: 8 * 1024 * 1024, encoding: "utf8" },
        )
        return capOutput(redact(String(stdout ?? "")))
      } catch (e: any) {
        const stderr = String(e?.stderr ?? "").trim()
        return errText(new Error(stderr || e?.message || String(e)))
      }
    },
  })

  const opencode_session_read = T({
    description: "Read one message with parts (read-only, bounded+redacted). sid=current for this session.",
    args: {
      sid: S.string().optional().describe("session id or 'current' (default current)"),
      messageID: S.string().describe("message id (msg_...)"),
      force: S.boolean().optional().describe("include compaction parts (default false)"),
    },
    async execute(args: any, ctx: Ctx) {
      try {
        const sid = resolveSid(args.sid, ctx.sessionID)
        const msg: any = await getMessage(sid, args.messageID)
        const parts = skipCompaction(msg?.parts ?? [], !!args.force)
        const out = {
          sid,
          mid: msg?.info?.id ?? args.messageID,
          role: msg?.info?.role ?? "?",
          ts: msg?.info?.time?.created ?? 0,
          parts: parts.map((p: any) => ({ id: p.id, type: p.type, text: snip(partText(p), 4000) })),
        }
        return capOutput(redact(JSON.stringify(out, null, 1)))
      } catch (e) {
        return errText(e)
      }
    },
  })

  const opencode_session_info = T({
    description: "Session metadata (read-only). sid=current for this session.",
    args: { sid: S.string().optional().describe("session id or 'current'") },
    async execute(args: any, ctx: Ctx) {
      try {
        const sid = resolveSid(args.sid, ctx.sessionID)
        const res = await client.session.get({ path: { id: sid } })
        const s = (res?.data ?? res ?? {}) as any
        const out = {
          sid: s.id,
          title: s.title,
          ts: s.timeUpdated ?? s?.time?.updated ?? 0,
          parentID: s.parentID ?? null,
          revert: s.revert ? { messageID: s.revert.messageID, partID: s.revert.partID ?? null } : null,
          summary: s.summary ?? null,
        }
        return capOutput(redact(JSON.stringify(out, null, 1)))
      } catch (e) {
        return errText(e)
      }
    },
  })

  const opencode_session_transcript = T({
    description:
      "Bounded session transcript (read-only). Compaction parts skipped unless force=true; summary path needs force.",
    args: {
      sid: S.string().optional().describe("session id or 'current'"),
      limit: S.number().optional().describe("max messages (1-50, default 10)"),
      force: S.boolean().optional().describe("include compaction/summary parts"),
    },
    async execute(args: any, ctx: Ctx) {
      try {
        const sid = resolveSid(args.sid, ctx.sessionID)
        const res = await client.session.messages({
          path: { id: sid },
          query: { limit: clampLimit(args.limit) },
        })
        const msgs = ((res?.data ?? res ?? []) as any[]).slice(0, clampLimit(args.limit))
        const out = msgs.map((m: any) => ({
          sid,
          mid: m?.info?.id ?? "?",
          ts: m?.info?.time?.created ?? 0,
          role: m?.info?.role ?? "?",
          parts: skipCompaction(m?.parts ?? [], !!args.force).map((p: any) => ({
            type: p.type,
            text: snip(partText(p), 160),
          })),
        }))
        return capOutput(redact(JSON.stringify({ sid, messages: out }, null, 1)))
      } catch (e) {
        return errText(e)
      }
    },
  })

  /* ---------------- ask tier ---------------- */

  const opencode_session_fork = T({
    description: `Fork a session at a message (ask gate). Default dry_run preview; confirm=true executes via input.client session.fork (new UUID, parentID/tail_start_id preserved server-side). ${NO_SQL}.`,
    args: {
      sid: S.string().optional().describe("session id or 'current'"),
      messageID: S.string().optional().describe("fork point (default: full copy)"),
      confirm: S.boolean().optional().describe("execute (default false = dry_run preview)"),
    },
    async execute(args: any, ctx: Ctx) {
      const sid = resolveSid(args.sid, ctx.sessionID)
      const target = { sessionID: sid, ...(args.messageID ? { messageID: args.messageID } : {}) }
      try {
        gateExecute({ tool: "opencode_session_fork", confirm: !!args.confirm, target, sessionID: sid })
      } catch (e) {
        if (e instanceof NeedsConfirm) return preview("opencode_session_fork", target, sid)
        return errText(e)
      }
      try {
        await askGate(ctx, PERMISSION_EDIT, sid, "opencode_session_fork", target)
        await assertWritable(client, ctx, sid)
        const created: any = unwrap(
          await client.session.fork({
            path: { id: sid },
            body: args.messageID ? { messageID: args.messageID } : {},
          }),
        )
        const s = created?.data ?? created ?? {}
        return capOutput(redact(JSON.stringify({ forked: { sid: s.id ?? s, title: s.title ?? "" }, from: sid }, null, 1)))
      } catch (e) {
        return errText(e)
      }
    },
  })

  const opencode_session_rename = T({
    description: `Rename session title (ask gate). confirm=true executes PATCH /session/{id} {title}. Skip-if-unchanged. ${NO_SQL}.`,
    args: {
      sid: S.string().optional(),
      title: S.string().describe("new title"),
      confirm: S.boolean().optional(),
    },
    async execute(args: any, ctx: Ctx) {
      const sid = resolveSid(args.sid, ctx.sessionID)
      const target = { sessionID: sid, title: args.title }
      try {
        gateExecute({ tool: "opencode_session_rename", confirm: !!args.confirm, target, sessionID: sid })
      } catch (e) {
        if (e instanceof NeedsConfirm) return preview("opencode_session_rename", target, sid)
        return errText(e)
      }
      try {
        await askGate(ctx, PERMISSION_EDIT, sid, "opencode_session_rename", target)
        await assertWritable(client, ctx, sid)
        await client.session.update({ path: { id: sid }, body: { title: args.title } })
        return capOutput(redact(JSON.stringify({ renamed: { sid, title: args.title } })))
      } catch (e) {
        return errText(e)
      }
    },
  })

  const opencode_session_part_update = T({
    description: `Update a text part (ask gate, dry_run preview only by default). confirm=true: GET part, PATCH full part (ids preserved). ${NO_SQL}.`,
    args: {
      sid: S.string().optional(),
      messageID: S.string().describe("message id"),
      partID: S.string().describe("part id"),
      text: S.string().describe("new text"),
      confirm: S.boolean().optional(),
    },
    async execute(args: any, ctx: Ctx) {
      const sid = resolveSid(args.sid, ctx.sessionID)
      const target = { sessionID: sid, messageID: args.messageID, partID: args.partID }
      try {
        gateExecute({ tool: "opencode_session_part_update", confirm: !!args.confirm, target, sessionID: sid })
      } catch (e) {
        if (e instanceof NeedsConfirm) {
          const prev = { ...target, newTextPreview: snip(args.text, 300) }
          return preview("opencode_session_part_update", prev, sid)
        }
        return errText(e)
      }
      try {
        await askGate(ctx, PERMISSION_EDIT, sid, "opencode_session_part_update", target)
        await assertWritable(client, ctx, sid)
        const msg: any = await getMessage(sid, args.messageID)
        const part = (msg?.parts ?? []).find((p: any) => p.id === args.partID)
        if (!part) throw new Error(`part not found: ${args.partID}`)
        if (part.type !== "text") throw new Error(`only text parts supported (got ${part.type})`)
        if (part.text === args.text) return capOutput(redact(JSON.stringify({ skipped: "unchanged", ...target })))
        const updated = await patchPart(sid, args.messageID, args.partID, { ...part, text: args.text })
        return capOutput(redact(JSON.stringify({ updated: { sid, partID: (updated as any)?.id ?? args.partID } })))
      } catch (e) {
        return errText(e)
      }
    },
  })

  const opencode_session_todo_update = T({
    description:
      "Todo-list change (ask gate). Serve exposes GET /session/{id}/todo only (no write endpoint), so confirm=true returns an ask-approved payload for the builtin todo tool — never raw SQL.",
    args: {
      sid: S.string().optional(),
      todos: S.string().describe("JSON array of {content,status,priority}"),
      confirm: S.boolean().optional(),
    },
    async execute(args: any, ctx: Ctx) {
      const sid = resolveSid(args.sid, ctx.sessionID)
      let parsed: unknown
      try {
        parsed = JSON.parse(args.todos)
      } catch {
        return errText(new Error("todos must be a JSON array"))
      }
      const target = { sessionID: sid, todos: parsed }
      try {
        gateExecute({ tool: "opencode_session_todo_update", confirm: !!args.confirm, target, sessionID: sid })
      } catch (e) {
        if (e instanceof NeedsConfirm) {
          const current: any = await getTodo(sid).catch((er: unknown) => ({
            error: (er as Error).message,
          }))
          const prev = { ...target, current }
          return preview("opencode_session_todo_update", JSON.parse(JSON.stringify(prev).slice(0, 4000)), sid)
        }
        return errText(e)
      }
      try {
        await askGate(ctx, PERMISSION_EDIT, sid, "opencode_session_todo_update", target)
        return capOutput(
          redact(
            JSON.stringify(
              {
                applied: false,
                note: "no serve write endpoint for todos — apply with the builtin todo tool",
                sid,
                todos: parsed,
              },
              null,
              1,
            ),
          ),
        )
      } catch (e) {
        return errText(e)
      }
    },
  })

  /* ---------------- deny-by-default tier ---------------- */

  async function denyExecute(
    toolName: string,
    ctx: Ctx,
    sid: string,
    target: Record<string, unknown>,
    confirmHashGiven: string | undefined,
    run: () => Promise<unknown>,
    backup?: () => Promise<unknown>,
    opts?: { allowNoBackup?: boolean; backupScope?: string },
  ): Promise<string> {
    try {
      gateExecute({ tool: toolName, confirmHash: confirmHashGiven, target, sessionID: sid })
    } catch (e) {
      if (e instanceof Denied && !confirmHashGiven) return preview(toolName, target, sid)
      return errText(e)
    }
    try {
      await askGate(ctx, PERMISSION_DESTROY, sid, toolName, target)
      await assertWritable(client, ctx, sid)
      let backupText = ""
      let backupNote = "no backup attached"
      if (backup) {
        try {
          backupText = backupDoc(shortName(toolName), await backup())
          backupNote = opts?.backupScope ?? "message snapshot"
        } catch (e) {
          const msg = (e as Error)?.message ?? String(e)
          if (!opts?.allowNoBackup)
            return errText(
              new Error(`backup failed: ${msg}; refusing destructive op (pass allowNoBackup=true to override)`),
            )
          backupNote = `backup-failed: ${msg} (proceeding: allowNoBackup=true)`
        }
      }
      const result = await run()
      const truncated = backupText.length > 2000
      const out = {
        executed: shortName(toolName),
        target,
        result,
        export_backup: backupText.slice(0, 2000),
        export_backup_note: truncated ? `${backupNote}; truncated to 2000 chars` : backupNote,
      }
      return capOutput(redact(JSON.stringify(out, null, 1)))
    } catch (e) {
      return errText(e)
    }
  }

  const opencode_session_message_remove = T({
    description: `Delete a message (DENY by default). Pass confirmHash from dry_run + export-backup auto-attached. DELETE /session/{id}/message/{messageID}. ${NO_SQL}.`,
    args: {
      sid: S.string().optional(),
      messageID: S.string(),
      confirmHash: S.string().optional().describe("hash from dry_run preview"),
      allowNoBackup: S.boolean().optional().describe("proceed if the export backup fails (explicit override)"),
    },
    async execute(args: any, ctx: Ctx) {
      const sid = resolveSid(args.sid, ctx.sessionID)
      const target = { sessionID: sid, messageID: args.messageID }
      return denyExecute(
        "opencode_session_message_remove",
        ctx,
        sid,
        target,
        args.confirmHash,
        () => deleteMessage(sid, args.messageID),
        () => getMessage(sid, args.messageID),
        { allowNoBackup: !!args.allowNoBackup, backupScope: "message snapshot" },
      )
    },
  })

  const opencode_session_part_remove = T({
    description: `Delete a part (DENY by default). Pass confirmHash from dry_run. DELETE .../message/{messageID}/part/{partID}. ${NO_SQL}.`,
    args: {
      sid: S.string().optional(),
      messageID: S.string(),
      partID: S.string(),
      confirmHash: S.string().optional(),
      allowNoBackup: S.boolean().optional().describe("proceed if the export backup fails (explicit override)"),
    },
    async execute(args: any, ctx: Ctx) {
      const sid = resolveSid(args.sid, ctx.sessionID)
      const target = { sessionID: sid, messageID: args.messageID, partID: args.partID }
      return denyExecute(
        "opencode_session_part_remove",
        ctx,
        sid,
        target,
        args.confirmHash,
        () => deletePart(sid, args.messageID, args.partID),
        () => getMessage(sid, args.messageID),
        { allowNoBackup: !!args.allowNoBackup, backupScope: "message snapshot" },
      )
    },
  })

  const opencode_session_revert = T({
    description: `Revert session to a message (DENY by default). Pass confirmHash from dry_run. POST /session/{id}/revert {messageID,partID?}. ${NO_SQL}.`,
    args: {
      sid: S.string().optional(),
      messageID: S.string(),
      partID: S.string().optional(),
      confirmHash: S.string().optional(),
      allowNoBackup: S.boolean().optional().describe("proceed if the export backup fails (explicit override)"),
    },
    async execute(args: any, ctx: Ctx) {
      const sid = resolveSid(args.sid, ctx.sessionID)
      const target = { sessionID: sid, messageID: args.messageID, ...(args.partID ? { partID: args.partID } : {}) }
      return denyExecute(
        "opencode_session_revert",
        ctx,
        sid,
        target,
        args.confirmHash,
        () => client.session.revert({ path: { id: sid }, body: { messageID: args.messageID, ...(args.partID ? { partID: args.partID } : {}) } }),
        () => getMessage(sid, args.messageID),
        { allowNoBackup: !!args.allowNoBackup, backupScope: "message snapshot" },
      )
    },
  })

  const opencode_session_unrevert = T({
    description: `Restore reverted messages (DENY by default). Pass confirmHash from dry_run. POST /session/{id}/unrevert. ${NO_SQL}.`,
    args: {
      sid: S.string().optional(),
      confirmHash: S.string().optional(),
      allowNoBackup: S.boolean().optional().describe("proceed if the export backup fails (explicit override)"),
    },
    async execute(args: any, ctx: Ctx) {
      const sid = resolveSid(args.sid, ctx.sessionID)
      const target = { sessionID: sid }
      return denyExecute(
        "opencode_session_unrevert",
        ctx,
        sid,
        target,
        args.confirmHash,
        () => client.session.unrevert({ path: { id: sid } }),
        () => client.session.get({ path: { id: sid } }).then((r: any) => r?.data ?? r),
        { allowNoBackup: !!args.allowNoBackup, backupScope: "session metadata snapshot" },
      )
    },
  })

  const opencode_session_remove = T({
    description: `Delete a whole session (DENY by default). Pass confirmHash from dry_run + partial transcript backup (first 20 messages) auto-attached. DELETE /session/{id}. ${NO_SQL}.`,
    args: {
      sid: S.string().optional(),
      confirmHash: S.string().optional(),
      allowNoBackup: S.boolean().optional().describe("proceed if the export backup fails (explicit override)"),
    },
    async execute(args: any, ctx: Ctx) {
      const sid = resolveSid(args.sid, ctx.sessionID)
      if (sid === ctx.sessionID) return errText(new Error("refusing to delete the current session"))
      const target = { sessionID: sid }
      return denyExecute(
        "opencode_session_remove",
        ctx,
        sid,
        target,
        args.confirmHash,
        () => client.session.delete({ path: { id: sid } }),
        () => client.session.messages({ path: { id: sid }, query: { limit: 20 } }).then((r: any) => r?.data ?? r),
        { allowNoBackup: !!args.allowNoBackup, backupScope: "partial: first 20 messages" },
      )
    },
  })

  return {
    tool: {
      opencode_session_list,
      opencode_session_search,
      opencode_session_read,
      opencode_session_info,
      opencode_session_transcript,
      opencode_session_fork,
      opencode_session_rename,
      opencode_session_part_update,
      opencode_session_todo_update,
      opencode_session_message_remove,
      opencode_session_part_remove,
      opencode_session_revert,
      opencode_session_unrevert,
      opencode_session_remove,
    },
  }
}

export default SessoriaPlugin
