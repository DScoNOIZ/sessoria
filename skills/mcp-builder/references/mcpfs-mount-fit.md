# mcpfs Mount Fit (MCP server as a read-only filesystem)

mcpfs (OpenAI, Apache-2.0, Rust workspace) exposes MCP servers as a read-only
filesystem: Linux FUSE locally, vhost-user virtio-fs for a Linux guest. It is
a developer demo, not production ready; mount only trusted servers.

## What the mount projects

- `resources/` and `skills/` as ordinary data files; `tools/<name>` as
  executable Bash scripts with `--help` and embedded schemas.
- Merged views across servers: unique names keep their paths; collisions get
  a server prefix, e.g. `tools/docs:search`.
- No mapping for prompts, sampling, interactive elicitation, or interactive
  OAuth. Design tools to work without them.

## Builder obligations

- Keep the catalog small: discovery runs once per server at mount time,
  processes the whole catalog before any file is opened, and enforces a
  shared 64 MiB catalog budget plus a 262,144 projected-node cap across the
  mount. Oversized catalogs fail the mount.
- Keep tool schemas bounded and argv-friendly: flat scalar args map to named
  options; `--help` embeds help up to 64 KiB. Complex fields must accept a
  JSON object.
- Return bounded output: every invocation is a separate MCP request, and
  results are buffered under per-connection limits (guest: 8 deferred opens,
  8 tool calls, 1,024 open files, 64 MiB snapshots, 64 MiB tool I/O).
- Serve stable resource and skill bytes: the mount verifies advertised
  SHA-256 and size on open, caches up to 256 entries / 16 MiB for 30 s, and
  clears a server's cache after each tool call. A tool call can invalidate
  what an agent just read.
- Assume the mount is read-only but tool calls are not: tools can mutate
  remote state, and in a guest any process that can execute a mounted tool
  acts with the backend's MCP credentials. Keep tools least-privilege and
  idempotent.
