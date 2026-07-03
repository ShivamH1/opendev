"""context/manager — message accumulation and OpenAI-shaped output."""
import os, sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
os.chdir(REPO)

from config.config import Config
from context.manager import ContextManager, MessageItem
from client.response import ToolCall

results = []
def check(label, cond):
    results.append((label, bool(cond)))
    print(("PASS" if cond else "FAIL"), "-", label)

cm = ContextManager(Config())

# ---- system prompt always leads get_messages ----
msgs = cm.get_messages()
check("first message is system", msgs and msgs[0]["role"] == "system")
check("system prompt non-empty", bool(msgs[0]["content"]))

# ---- user message ----
cm.add_user_message("hello")
msgs = cm.get_messages()
check("user message appended", msgs[-1] == {"role": "user", "content": "hello"})
check("message_count counts non-system", cm.message_count == 1)

# ---- assistant with tool_calls ----
cm.add_assistant_message("calling", tool_calls=[ToolCall(call_id="c1", name="grep", arguments={"pattern": "x"})])
asst = cm.get_messages()[-1]
check("assistant role", asst["role"] == "assistant")
check("assistant content preserved", asst["content"] == "calling")
check("assistant tool_calls formatted", asst["tool_calls"][0]["function"]["name"] == "grep")
check("assistant tool_call id", asst["tool_calls"][0]["id"] == "c1")

# ---- assistant with no content but tool calls -> content None ----
cm.add_assistant_message(None, tool_calls=[ToolCall(call_id="c2", name="ls", arguments={})])
asst2 = cm.get_messages()[-1]
check("assistant None content emitted as null", asst2.get("content", "sentinel") is None)

# ---- tool message ----
cm.add_tool_message(tool_call_id="c1", name="grep", content="3 matches")
tool = cm.get_messages()[-1]
check("tool role", tool["role"] == "tool")
check("tool call id", tool["tool_call_id"] == "c1")
check("tool message content", tool["content"] == "3 matches")
check("tool message omits name key", "name" not in tool)

# ---- token counts recorded per message ----
check("messages carry token_count", all(m.token_count is not None for m in cm._messages))

# ---- clear ----
cm.clear()
check("clear empties messages", cm.message_count == 0)
check("clear keeps system prompt", cm.get_messages()[0]["role"] == "system")

# ---- MessageItem.to_dict minimalism ----
item = MessageItem(role="user", content="hi")
check("user to_dict shape", item.to_dict() == {"role": "user", "content": "hi"})

print("\n=== SUMMARY ===")
failed = [l for l, ok in results if not ok]
print(f"{len(results)-len(failed)}/{len(results)} passed")
if failed:
    print("FAILED:", failed)
sys.exit(1 if failed else 0)
