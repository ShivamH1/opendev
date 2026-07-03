# Tests

Standalone test scripts written while building the MCP, tool-discovery, and the
four feature phases (context management, approval, persistence, hooks). Each file
resolves the repo root from its own location and is runnable directly — no
`PYTHONPATH` or working-directory setup required.

## Running

```bash
# one suite
python test/test_phase1.py

# everything
python test/run_all.py
```

Each script prints per-check `PASS`/`FAIL` lines, a `=== SUMMARY ===`, and exits
non-zero if any check fails.

## Files

### Per-part unit suites

| File | Covers |
|------|--------|
| `test_safety.py` | `safety/commands` — dangerous vs safe vs neutral command classification. |
| `test_utils.py` | `utils/paths` (resolve/parent/binary) + `utils/text` (count/truncate). |
| `test_client.py` | `client/response` — `TokenUsage` math, arg parsing, `StreamEvent`. |
| `test_config.py` | `config/` — merge, MCP/Hook validators, `ApprovalPolicy`, layered `load_config`, `validate()`. |
| `test_context.py` | `context/manager` — message accumulation and OpenAI-shaped `get_messages`. |
| `test_registry.py` | `tools/registry` — register/lookup/unregister, `allowed_tools` filter, schemas, invoke validation. |
| `test_tools.py` | `tools/builtin` — read/write/edit/list_dir/glob/grep/todos/memory/shell `execute()`. |
| `test_subagents.py` | `subagents/` — frontmatter parsing, project-overrides-global loading, defaults, `SubAgent` facade. |
| `test_discovery.py` | Dynamic tool discovery: real `.opendev/tools` tool, `__`-skip, broken-file isolation + logging, project/global same-stem collision. |

### Feature-phase suites

| File | Covers |
|------|--------|
| `test_phase1.py` | Compaction/pruning + loop detection: thresholds, prune protect/minimum, summary collapse, `ChatCompactor`, loop repeat/cycle. |
| `test_phase2.py` | Approval decision logic (all policies) + the `registry.invoke` gate. |
| `test_phase2_ui.py` | Slash-command router + the interactive approval future (allow/deny). |
| `test_phase3.py` | Session/checkpoint persistence + `export/import_messages`; full CLI `/save`→`/resume`. |
| `test_phase4.py` | Lifecycle hooks: all five triggers, env vars, inline scripts, enable/disable. |

### Integration

| File | Covers |
|------|--------|
| `test_mcp.py` | MCP end-to-end against `mcp_dummy_server.py`: connect, register `server__tool`, schema, invoke, error path, shutdown. Needs `fastmcp`. |
| `mcp_dummy_server.py` | Support: a tiny stdio MCP server (`add`, `boom`) used by `test_mcp.py`. |
| `run_all.py` | Runs every suite and prints a combined pass/fail summary. |

These are self-contained assertion scripts (not `pytest`-based). Suites that
touch persistence/memory redirect their data dir to a temp folder; `test_tools.py`
and `test_phase4.py` adapt to POSIX vs Windows shell/echo syntax.
