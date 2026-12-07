# Verify Commands

Run in order; publish only when every gate is green.

```bash
# 1. Automated scan of the server tree
python3 skills/mcp-auditor/scripts/scan_mcp.py ./src/my-mcp-server

# 2. Builder bounds check on the tool manifest
python3 skills/mcp-builder/scripts/scaffold_check.py ./src/my-mcp-server/tools.json

# 3. Security scanner in CI (MCPA-001/002/010/012/060/070 classes)
mcp-audit scan ./src/my-mcp-server
mcp-scan ./src/my-mcp-server

# 4. Test suite plus redaction tripwires (secrets must never echo)
pytest tests/ -q

# 5. stdio smoke test: list tools, call one, cancel one
printf '%s\n' \
  '{"jsonrpc":"2.0","id":1,"method":"tools/list","params":{}}' \
  | python3 -m my_mcp_server --stdio
```

## CI gate (suggested job)

```yaml
- run: python3 skills/mcp-auditor/scripts/scan_mcp.py ./src/my-mcp-server
- run: python3 skills/mcp-builder/scripts/scaffold_check.py ./src/my-mcp-server/tools.json
- run: mcp-audit scan ./src/my-mcp-server
- run: pytest tests/ -q
```

Any Critical finding fails the pipeline; High findings fail unless a
human-written waiver with expiry is attached.
