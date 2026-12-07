# Registry and Versioning

- Publish through the MCP registry with a `server.json` manifest
  (camelCase keys; `version` optional for MCPB/OCI bundles).
- Use semver for releases; semver RANGES are rejected by the registry API.
- Latest-marking and aggregator rules decide the default install version,
  so tag releases explicitly.
- Registry listing uses cursor pagination like tool lists: opaque cursor,
  server-chosen page size.
- Pin minimum spec compatibility to `2025-06-18` and target the
  `2026-07-28` spec (stateless `_meta`, `server/discover`, MRTR,
  `subscriptions/listen`); declare `ttlMs` and OAuth 2.1 capabilities in the manifest.
