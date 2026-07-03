"""client/response — event schema and token accounting (no network)."""
import os, sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
os.chdir(REPO)

from client.response import (
    TokenUsage,
    StreamEvent,
    StreamEventType,
    TextDelta,
    ToolCall,
    parse_tool_calls_arguments,
)

results = []
def check(label, cond):
    results.append((label, bool(cond)))
    print(("PASS" if cond else "FAIL"), "-", label)

# ---- TokenUsage.__add__ ----
a = TokenUsage(prompt_tokens=10, completion_tokens=5, total_tokens=15, cached_tokens=2)
b = TokenUsage(prompt_tokens=1, completion_tokens=2, total_tokens=3, cached_tokens=1)
s = a + b
check("TokenUsage add prompt", s.prompt_tokens == 11)
check("TokenUsage add completion", s.completion_tokens == 7)
check("TokenUsage add total", s.total_tokens == 18)
check("TokenUsage add cached", s.cached_tokens == 3)
check("TokenUsage default zeros", TokenUsage().total_tokens == 0)

# ---- parse_tool_calls_arguments ----
check("parse valid json", parse_tool_calls_arguments('{"a": 1, "b": "x"}') == {"a": 1, "b": "x"})
check("parse empty -> {}", parse_tool_calls_arguments("") == {})
bad = parse_tool_calls_arguments("{not json")
check("parse invalid -> raw_arguments", bad.get("raw_arguments") == "{not json")

# ---- StreamEvent ----
err = StreamEvent.stream_error("boom")
check("stream_error type", err.type == StreamEventType.ERROR)
check("stream_error carries message", err.error == "boom")

ev = StreamEvent(type=StreamEventType.TEXT_DELTA, text_delta=TextDelta(content="hi"))
check("text delta content", ev.text_delta.content == "hi")
check("TextDelta str()", str(TextDelta("yo")) == "yo")

# ---- ToolCall dataclass ----
tc = ToolCall(call_id="c1", name="read_file", arguments={"path": "x"})
check("ToolCall fields", tc.call_id == "c1" and tc.name == "read_file" and tc.arguments["path"] == "x")

print("\n=== SUMMARY ===")
failed = [l for l, ok in results if not ok]
print(f"{len(results)-len(failed)}/{len(results)} passed")
if failed:
    print("FAILED:", failed)
sys.exit(1 if failed else 0)
