"""Phase 3 — Session/checkpoint persistence + export/import round-trip."""
import os, sys, asyncio, tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
os.chdir(REPO)

import agent.persistence as P
_tmp = Path(tempfile.mkdtemp(prefix="opendev_data_"))
P.get_data_dir = lambda: _tmp  # redirect persistence to a temp dir

from config.config import Config
from context.manager import ContextManager
from client.response import ToolCall, TokenUsage
from agent.persistence import PersistenceManager, SessionSnapshot
from agent.agent import Agent
from main import CLI

results = []
def check(label, cond):
    results.append((label, bool(cond)))
    print(("PASS" if cond else "FAIL"), "-", label)


def build_cm():
    cm = ContextManager(Config())
    cm.add_user_message("write a hello script")
    cm.add_assistant_message("sure", tool_calls=[ToolCall(call_id="c1", name="write_file", arguments={"path": "h.py"})])
    cm.add_tool_message("c1", "write_file", "wrote h.py")
    cm.add_assistant_message("done")
    return cm


async def main():
    # ---- export/import round-trip ----
    cm = build_cm()
    exported = cm.export_messages()
    check("export excludes system prompt", all(m["role"] != "system" for m in exported))
    check("export has 4 messages", len(exported) == 4)

    cm2 = ContextManager(Config())
    cm2.import_messages(exported)
    check("import restores message count", cm2.message_count == 4)
    # the assistant tool_calls survived
    asst = cm2._messages[1]
    check("import restores assistant tool_calls", asst.tool_calls and asst.tool_calls[0]["function"]["name"] == "write_file")
    tool_msg = cm2._messages[2]
    check("import restores tool message", tool_msg.role == "tool" and tool_msg.tool_call_id == "c1")
    # re-export equals original export (stable round-trip)
    check("round-trip stable", cm2.export_messages() == exported)

    # ---- PersistenceManager sessions ----
    pm = PersistenceManager()
    snap = SessionSnapshot("sess-123", __import__("datetime").datetime.now(),
                           __import__("datetime").datetime.now(), 3, exported,
                           TokenUsage(total_tokens=42))
    pm.save_session(snap)
    listed = pm.list_sessions()
    check("session saved & listed", any(s["session_id"] == "sess-123" for s in listed))
    loaded = pm.load_session("sess-123")
    check("session loads back", loaded is not None and loaded.turn_count == 3)
    check("session usage preserved", loaded.total_usage.total_tokens == 42)
    check("session messages preserved", loaded.messages == exported)
    check("load missing session -> None", pm.load_session("nope") is None)

    # ---- checkpoints ----
    cid = pm.save_checkpoint(snap, name="milestone")
    check("checkpoint id has name suffix", cid.endswith("milestone"))
    check("checkpoint listed", any(c["id"] == cid for c in pm.list_checkpoints()))
    check("checkpoint loads", pm.load_checkpoint(cid) is not None)

    # ---- full CLI save -> resume round-trip ----
    cli = CLI(Config())
    async with Agent(cli.config, confirmation_callback=cli._confirm) as agent:
        cli.agent = agent
        s = agent.session
        s.context_manager.add_user_message("remember: build X")
        s.context_manager.add_assistant_message("will do")
        s.increment_count()
        saved_id = s.session_id

        await cli._handle_command("/save")
        check("CLI /save wrote a session file", cli._persistence().load_session(saved_id) is not None)

        # mutate then resume to prove it reloads the saved state
        s.context_manager.add_user_message("scratch this")
        await cli._handle_command(f"/resume {saved_id}")
        new_s = cli.agent.session
        check("resume swapped in the saved session id", new_s.session_id == saved_id)
        contents = [m.content for m in new_s.context_manager._messages]
        check("resume restored saved messages", "remember: build X" in contents and "will do" in contents)
        check("resume dropped post-save mutation", "scratch this" not in contents)

        # checkpoint round-trip via CLI
        await cli._handle_command("/checkpoint tag1")
        cps = cli._persistence().list_checkpoints()
        check("CLI /checkpoint created one", any("tag1" in c["id"] for c in cps))

    print("\n=== SUMMARY ===")
    failed = [l for l, ok in results if not ok]
    print(f"{len(results)-len(failed)}/{len(results)} passed")
    if failed:
        print("FAILED:", failed)
    return 1 if failed else 0


sys.exit(asyncio.run(main()))
