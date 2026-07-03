"""Phase 1 — Context compaction/pruning + loop detection."""
import os, sys, asyncio
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
os.chdir(REPO)

from config.config import Config
from context.manager import ContextManager
from context.loop_detector import LoopDetector
from context.compaction import ChatCompactor
from client.response import TokenUsage, StreamEvent, StreamEventType, TextDelta

results = []
def check(label, cond):
    results.append((label, bool(cond)))
    print(("PASS" if cond else "FAIL"), "-", label)

# ---- LoopDetector: exact repeat ----
ld = LoopDetector()
for _ in range(3):
    ld.record_action("tool_call", tool_name="read_file", args={"path": "a.py"})
check("loop: 3x identical tool_call flagged", ld.check_for_loop() is not None)
check("loop: message says 'times' (typo fixed)", "times" in (ld.check_for_loop() or ""))

# ---- LoopDetector: no false positive on varied actions ----
ld2 = LoopDetector()
ld2.record_action("tool_call", tool_name="read_file", args={"path": "a.py"})
ld2.record_action("tool_call", tool_name="read_file", args={"path": "b.py"})
check("loop: varied args not flagged", ld2.check_for_loop() is None)

# ---- LoopDetector: 2-cycle ----
ld3 = LoopDetector()
for _ in range(3):
    ld3.record_action("tool_call", tool_name="grep", args={"q": "x"})
    ld3.record_action("tool_call", tool_name="grep", args={"q": "y"})
check("loop: A/B/A/B cycle detected", (ld3.check_for_loop() or "").startswith("Detected repeating cycle"))

# ---- needs_compression threshold ----
cfg = Config()
cfg.model.context_window = 1000
cm = ContextManager(cfg)
cm.set_latest_usage(TokenUsage(total_tokens=700))
check("compression: 70% under threshold -> False", cm.needs_compression() is False)
cm.set_latest_usage(TokenUsage(total_tokens=850))
check("compression: 85% over threshold -> True", cm.needs_compression() is True)

# ---- prune_tool_outputs: protect recent, prune old ----
cfg2 = Config()
cm2 = ContextManager(cfg2)
cm2.add_user_message("first")
# add a big old tool output then a big recent one, with a 2nd user msg between
cm2.add_assistant_message("call", tool_calls=None)
big_old = "OLD_OUTPUT"   # small content; we force token_count below
cm2.add_tool_message("call_old", "read_file", big_old)
cm2.add_user_message("second")
big_recent = "RECENT_OUTPUT"
cm2.add_tool_message("call_recent", "read_file", big_recent)
# manually force token_counts large & deterministic
for m in cm2._messages:
    if m.role == "tool":
        m.token_count = 30_000  # each 30k; protect=40k so newest(30k) kept, older(30k) pruned>40k cumulative
pruned = cm2.prune_tool_outputs()
old_msg = next(m for m in cm2._messages if m.tool_call_id == "call_old")
recent_msg = next(m for m in cm2._messages if m.tool_call_id == "call_recent")
check("prune: returned count == 1", pruned == 1)
check("prune: old output cleared", old_msg.content == "[Old tool result content cleared]")
check("prune: recent output protected", recent_msg.content == big_recent)
check("prune: old marked pruned_at", old_msg.pruned_at is not None)

# ---- prune: below minimum reclaim -> no-op ----
cfg3 = Config()
cm3 = ContextManager(cfg3)
cm3.add_user_message("a"); cm3.add_user_message("b")
cm3.add_tool_message("c1", "read_file", "small")
for m in cm3._messages:
    if m.role == "tool":
        m.token_count = 100
check("prune: tiny outputs -> 0 pruned", cm3.prune_tool_outputs() == 0)

# ---- replace_with_summary collapses history ----
cfg4 = Config()
cm4 = ContextManager(cfg4)
for i in range(6):
    cm4.add_user_message(f"msg {i}")
cm4.replace_with_summary("## ORIGINAL GOAL\nbuild X\n## COMPLETED ACTIONS\n- did Y")
check("summary: history collapsed to 3 stub messages", cm4.message_count == 3)
check("summary: contains restoration header", "Context Restoration" in cm4._messages[0].content)

# ---- ChatCompactor with a fake client ----
class FakeClient:
    async def chat_completion(self, messages, stream=True):
        yield StreamEvent(
            type=StreamEventType.MESSAGE_COMPLETE,
            text_delta=TextDelta(content="SUMMARY: did stuff"),
            usage=TokenUsage(total_tokens=50),
        )

async def run_compact():
    cfg5 = Config()
    cm5 = ContextManager(cfg5)
    cm5.add_user_message("do a thing")
    cm5.add_assistant_message("working on it")
    cm5.add_user_message("continue")
    comp = ChatCompactor(FakeClient())
    summary, usage = await comp.compress(cm5)
    return summary, usage

summary, usage = asyncio.run(run_compact())
check("compactor: returns summary text", summary == "SUMMARY: did stuff")
check("compactor: returns usage", usage is not None and usage.total_tokens == 50)

print("\n=== SUMMARY ===")
failed = [l for l, ok in results if not ok]
print(f"{len(results)-len(failed)}/{len(results)} passed")
sys.exit(1 if failed else 0)
