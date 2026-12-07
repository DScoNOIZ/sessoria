# Capabilities: Tools, Resources, Prompts and Client Features

## Tools

- Expose `tools/list` with `listChanged:true` and a deterministic tool order.
- Every tool declares a strict JSON input schema and a bounded output shape.
- Set the 5 MCP annotations honestly so mcpproxy routes
  `call_tool_read | call_tool_write | call_tool_destructive` correctly
  (pessimistic default is `write`):
  `readOnlyHint`, `destructiveHint`, `idempotentHint`, `openWorldHint`.
  (Fifth surface signal: tool intent classification in mcpproxy routing.)
- Destructive tools require confirmation outside the LLM loop.

## Resources

- `resources/list` plus `resources/read`; add `subscribe` only for live data.
- Validate any resource URI origin BEFORE fetching (SSRF rule, see `mcp-auditor`).

## Prompts

- `prompts/list` plus `prompts/get` with string args; advertise `list_changed`.

## Completion, progress, cancellation

- `completion/complete` for argument autocompletion.
- Long-running `tools/call` handlers MUST emit `progress` notifications and
  honor `cancelled`; pair with server-side timeouts (20 s step, 45 s call,
  55 s hard cap).

## Elicitation

- `elicitation/create` collects missing user input in form or URL mode.
- Validate elicited values against the same strict schema as tool args;
  never interpolate them into shell, SQL, or file paths without allowlisting.

## Sampling

- `sampling/*` (including `sampling+tools` with `toolChoice: auto | required | none`)
  is opt-in and requires human approval per call.
- Treat sampled model output as untrusted: schema-validate before use.

## Roots

- Honor `roots/list` for project scope.
- Never depend on `roots_list_changed` (removed in 2026-07-28).

## Skills (extension)

- Beta extension `io.modelcontextprotocol/skills` (SEP-2640), negotiated
  separately from the core spec version: declare it under
  `capabilities.extensions` in `server/discover`. It depends only on
  Resources, so also declare `resources`.
- A server declaring it MUST implement `skills/list` (paginated) and
  `skills/get`; an entry is addressed by the URI of its `SKILL.md`.
- Optional `directoryRead: true` enables `resources/directory/read`; clients
  MUST NOT call it without the declaration.
- Skill format is the Agent Skills specification (agentskills.io): a
  directory with `SKILL.md` at the root, YAML frontmatter with at least
  `name` and `description`, plus optional references, scripts, examples,
  and assets.
- Skill files are served through `resources/read`. Every file entry carries
  `sha256:{hex}` of the raw bytes; serve stable content, because a host
  verifies digest and size on open.
- `resources/read` is transport, not activation: the host verifies, applies
  approval, and opens the acting window. Never design a server that assumes
  a read grants standing.
- Do not advertise the extension unless the skills exist, are paginated,
  and are integrity-stable. Pin the beta spec; it can change independently
  of `2026-07-28`.
