# Transport: stdio Primary

## Decision table

| Case | Transport | Requirements |
|---|---|---|
| Same-machine server | stdio | `stdout` carries JSON-RPC only; `stderr` carries logs; client manages lifecycle |
| Shared remote server | Streamable HTTP on single `/mcp` | localhost bind, Origin check, OAuth 2.1 PKCE, HTTPS |
| Old SSE servers | Keep as legacy fallback | Never build new SSE endpoints |

## Rules

- Clients SHOULD support stdio; history shows same-machine servers belong on stdio
  (no ports, no auth round-trip, no DNS rebinding surface).
- Remote stateful servers need Redis plus sticky routing; prefer stateless default.
- FastMCP and all verified session MCPs ship stdio-first; follow that precedent.

## Minimal FastMCP stdio skeleton (Python)

```python
from fastmcp import FastMCP

mcp = FastMCP("session-mcp")

@mcp.tool()
def search_sessions(query: str, limit: int = 10) -> list[dict]:
    """Search sessions by keyword. Paginated, bounded, read-only."""
    ...

if __name__ == "__main__":
    mcp.run()  # stdio by default
```

## Minimal TS SDK stdio skeleton (TypeScript)

```typescript
import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { StdioServerTransport } from "@modelcontextprotocol/sdk/server/stdio.js";

const server = new McpServer({ name: "session-mcp", version: "1.0.0" });
server.tool("search_sessions", { query: "string" }, async ({ query }) => ({
  content: [{ type: "text", text: JSON.stringify([]) }],
}));

const transport = new StdioServerTransport();
await server.connect(transport);
```
