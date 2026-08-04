from ui.demo import run_demo
from pathlib import Path
from config.loader import load_config
from config.config import Config
from ui.tui import TUI, get_console
from agent.agent import Agent
from agent.events import AgentEventType
import asyncio
import click
import contextlib
import signal
import sys

# Sentinel pushed onto the message queue to tell the processor loop to stop.
_SHUTDOWN = object()

# On-screen approval diff cap — intentionally separate from FileDiff.MAX_LINES
# (400, the model-facing cap): this one bounds a small on-screen element, not
# scrollback the user is expected to page through.
_APPROVAL_DIFF_MAX_LINES = 60


def _cap_preview_lines(lines: list[str], limit: int) -> list[str]:
    """Cap a diff's on-screen line count for the approval card.

    Independent of and smaller than FileDiff.MAX_LINES (400), which caps what the
    model sees in ToolResult.output — the approval card is a small on-screen element,
    not scrollback the user is expected to page through.
    """
    if len(lines) <= limit:
        return lines
    extra = len(lines) - limit
    return lines[:limit] + [f"... [{extra} more lines, full diff in the tool result]"]


console = get_console()


class CLI:
    def __init__(self, config: Config):
        self.config = config
        self.agent: Agent | None = None
        self.tui = TUI(console=console)
        self._current_task: asyncio.Task | None = None
        self._prev_sigint = None
        self._msg_queue: asyncio.Queue = asyncio.Queue()
        self._approval_future: asyncio.Future | None = None
        self._model_options: list[str] | None = None  # pending /model picker
        self._pm = None  # lazily-created PersistenceManager

    async def run_single(self, message: str) -> str | None:
        async with Agent(self.config, confirmation_callback=self._confirm) as agent:
            self.agent = agent
            self._init_status(agent)
            final = await self._process_message(message)
            # Single-shot: no Live was started, so flush the rich transcript to
            # the terminal so it persists in scrollback.
            if self.tui.is_tty:
                self.tui.print_blocks()
            return final

    async def run_interactive(self) -> None:
        async with Agent(self.config, confirmation_callback=self._confirm) as agent:
            self.agent = agent
            self._init_status(agent)
            self.tui.start()
            try:
                if self.tui.is_tty:
                    await self._interactive_tty()
                else:
                    await self._interactive_plain()
            finally:
                self.tui.stop()
                console.print("[dim]Goodbye![/dim]")

    async def _interactive_tty(self) -> None:
        """Interactive REPL where input is read continuously.

        A background reader (in the TUI) posts input events while a separate
        processor drains submitted messages one turn at a time. Because the two
        run concurrently, the user can keep typing — and queue the next
        message — while the current turn (or a subagent) is still working.
        """
        self.tui.start_input_reader()
        installed = self._install_sigint(asyncio.get_running_loop())
        processor = asyncio.create_task(self._processor_loop())
        interrupt_armed = False
        try:
            while True:
                kind, payload = await self.tui.next_input()

                if kind == "eof":
                    break

                if kind == "interrupt":
                    # A pending approval is denied by ^C rather than cancelling.
                    if self._approval_future is not None and not self._approval_future.done():
                        self._approval_future.set_result(False)
                        continue
                    task = self._current_task
                    if task is not None and not task.done():
                        # Stop the running turn and drop anything queued behind
                        # it — the user is aborting, not redirecting.
                        self._drain_queue()
                        task.cancel()
                        interrupt_armed = False
                        continue
                    # Nothing running: first ^C arms exit, a second quits.
                    if interrupt_armed:
                        break
                    interrupt_armed = True
                    self.tui.set_notice("press ctrl+c again to exit")
                    continue

                # kind == "submit"
                # If a tool is awaiting approval, this keystroke is the answer.
                if self._approval_future is not None and not self._approval_future.done():
                    self._resolve_approval(payload)
                    continue

                interrupt_armed = False
                self.tui.clear_notice()
                line = payload.strip()
                # A pending /model picker consumes the next submitted line.
                if self._model_options is not None and self._handle_model_pick(line):
                    continue
                if not line:
                    continue
                if line in ("/exit", "/quit"):
                    break
                if line.startswith("/") and await self._handle_command(line):
                    continue
                if self._current_task is not None and not self._current_task.done():
                    # Busy: keep the current turn running and line up this one.
                    self.tui.show_queued(line)
                self._msg_queue.put_nowait(line)
        finally:
            # Stop the running turn (if any), drop anything still queued, and
            # tell the processor to exit.
            task = self._current_task
            if task is not None and not task.done():
                task.cancel()
            self._drain_queue()
            self._msg_queue.put_nowait(_SHUTDOWN)
            with contextlib.suppress(asyncio.CancelledError):
                await processor
            self._restore_sigint(installed)

    async def _processor_loop(self) -> None:
        """Process queued messages sequentially, one full turn at a time."""
        while True:
            message = await self._msg_queue.get()
            if message is _SHUTDOWN:
                return
            task = asyncio.create_task(self._process_message(message))
            self._current_task = task
            try:
                await task
            except asyncio.CancelledError:
                # The turn was interrupted (^C); reconcile and stay alive.
                if self.agent:
                    self.agent.reconcile_interrupt()
                self.tui.handle_interrupt()
            finally:
                self._current_task = None

    def _drain_queue(self) -> None:
        while True:
            try:
                self._msg_queue.get_nowait()
            except asyncio.QueueEmpty:
                break

    async def _interactive_plain(self) -> None:
        """Sequential REPL for non-TTY input (pipes/CI) — no concurrent reader."""
        while True:
            user_input = await self.tui.read_input()
            if self._model_options is not None and self._handle_model_pick(user_input):
                continue
            if not user_input:
                continue
            if user_input in ("/exit", "/quit"):
                break
            if user_input.startswith("/") and await self._handle_command(user_input):
                continue
            self._current_task = asyncio.create_task(self._process_message(user_input))
            try:
                await self._current_task
            except asyncio.CancelledError:
                if self.agent:
                    self.agent.reconcile_interrupt()
                self.tui.handle_interrupt()
            finally:
                self._current_task = None

    def _install_sigint(self, loop: asyncio.AbstractEventLoop) -> bool:
        """Route SIGINT (^C during processing) to cancelling the active request.

        While reading input, readchar holds the console in raw mode and ^C
        arrives as a key (handled there), so this only fires during a run.
        """

        def handler(signum, frame):
            task = self._current_task
            if task is not None and not task.done():
                loop.call_soon_threadsafe(task.cancel)

        try:
            self._prev_sigint = signal.getsignal(signal.SIGINT)
            signal.signal(signal.SIGINT, handler)
            return True
        except (ValueError, OSError):
            return False  # not the main thread / platform unsupported

    def _restore_sigint(self, installed: bool) -> None:
        if not installed:
            return
        try:
            signal.signal(signal.SIGINT, self._prev_sigint)
        except (ValueError, OSError):
            pass

    def _init_status(self, agent: Agent) -> None:
        session = getattr(agent, "session", None)
        self.tui.set_status(
            model=self.config.model_name,
            session_id=getattr(session, "session_id", "") if session else "",
            ctx_total=self.config.context_window,
            cwd=str(getattr(self.config, "cwd", "") or Path.cwd()),
            approval=self.config.approval_policy.value,
            temperature=self.config.temperature,
            max_turns=self.config.max_turns,
        )
        # Reflect real MCP connectivity in the header badge (and a startup note).
        servers = self._mcp_servers()
        if servers:
            connected = sum(1 for s in servers if s.get("status") == "connected")
            self.tui.set_mcp(connected, len(servers))
            self.tui.show_mcp_badge(connected, len(servers))

    def _mcp_servers(self) -> list[dict]:
        session = getattr(self.agent, "session", None)
        manager = getattr(session, "mcp_manager", None)
        if manager is None:
            return []
        return manager.get_all_servers()

    def _show_mcp(self) -> None:
        self.tui.show_mcp_servers(self._mcp_servers())

    # ── approval ────────────────────────────────────────────────────────────
    def _approval_view(self, confirmation) -> tuple[str, list[str] | None]:
        name = confirmation.tool_name
        params = confirmation.params or {}
        if name == "shell":
            return f"run shell command: {params.get('command', '')}", None
        path = params.get("path") or params.get("file_path") or ""
        label = f"{name} → {path}"
        if confirmation.diff is not None:
            lines = _cap_preview_lines(
                confirmation.diff.to_diff().splitlines(), limit=_APPROVAL_DIFF_MAX_LINES
            )
            return label, lines
        return label, None

    async def _confirm(self, confirmation) -> bool:
        """Confirmation callback handed to the ApprovalManager.

        In the interactive TTY the decision is resolved by the input loop
        (type ``a`` to allow, ``d`` to deny). Elsewhere (one-shot / piped) fall
        back to a blocking prompt.
        """
        label, diff = self._approval_view(confirmation)

        if self.tui.is_tty and self.tui._reader_started:
            loop = asyncio.get_running_loop()
            self._approval_future = loop.create_future()
            self.tui.show_approval(label, diff)
            self.tui.set_notice("approve?  a = allow · d = deny")
            try:
                allowed = await self._approval_future
                # Rewrite the card so the chosen action stays highlighted.
                self.tui.resolve_approval(allowed)
                return allowed
            finally:
                self._approval_future = None
                self.tui.clear_notice()

        if diff:
            for ln in diff:
                print(ln)
        try:
            ans = (
                await asyncio.to_thread(input, f"Allow {label}? [a/d]: ")
            ).strip().lower()
        except (EOFError, KeyboardInterrupt):
            return False
        return ans in ("a", "y", "yes", "allow", "")

    def _resolve_approval(self, payload: str) -> None:
        if self._approval_future is not None and not self._approval_future.done():
            allow = payload.strip().lower() in ("a", "y", "yes", "allow", "")
            self._approval_future.set_result(allow)

    # ── slash commands ──────────────────────────────────────────────────────
    async def _handle_command(self, line: str) -> bool:
        """Handle a local slash command. Returns True if it was one."""
        if not line.startswith("/"):
            return False
        parts = line.split()
        cmd = parts[0]
        arg = line[len(cmd):].strip()
        session = getattr(self.agent, "session", None)

        if cmd == "/help":
            self.tui.show_help()
        elif cmd == "/mcp":
            self._show_mcp()
        elif cmd == "/tools":
            self.tui.show_tools(session.tool_registry.get_tools() if session else [])
        elif cmd == "/clear":
            if session:
                session.context_manager.clear()
                session.loop_detector.clear()
            self.tui.clear_transcript()  # back to the splash
            self.tui.set_notice("conversation cleared")
        elif cmd == "/stats":
            self.tui.show_stats(
                turns=getattr(session, "_turn_count", 0) if session else 0,
                usage=getattr(session, "_total_usage", None) if session else None,
            )
        elif cmd == "/context":
            n = session.context_manager.message_count if session else 0
            self.tui.show_system(f"context · {n} message(s) in history")
        elif cmd == "/model":
            if arg:
                self.config.model_name = arg
                self.tui.set_status(model=arg)
                self.tui.show_system(f"model set to {arg}")
            else:
                self._model_options = self._model_choices()
                self.tui.show_model_picker(self._model_options, self.config.model_name)
                self.tui.set_notice("type a number to select a model")
        elif cmd == "/approval":
            self._set_approval(arg, session)
        elif cmd == "/config":
            self.tui.show_config(
                [
                    ("MODEL_ID", self.config.model_name),
                    ("TEMPERATURE", f"{self.config.temperature:g}"),
                    ("CONTEXT_WINDOW", f"{self.config.context_window:,} TOKENS"),
                    ("MAX_TURNS", str(self.config.max_turns)),
                    ("SAFETY_POLICY", self.config.approval_policy.value.upper()),
                ]
            )
        elif cmd == "/compact":
            await self._force_compact(session)
        elif cmd == "/save":
            if session:
                self._persistence().save_session(self._snapshot(session))
                self.tui.show_system(f"session saved · {session.session_id}")
        elif cmd == "/sessions":
            self.tui.show_saved(self._persistence().list_sessions(), "saved sessions")
        elif cmd == "/resume":
            await self._restore(arg, kind="session")
        elif cmd == "/checkpoint":
            if session:
                cid = self._persistence().save_checkpoint(
                    self._snapshot(session), arg or None
                )
                self.tui.show_system(f"checkpoint created · {cid}")
        elif cmd == "/checkpoints":
            self.tui.show_saved(self._persistence().list_checkpoints(), "checkpoints")
        elif cmd == "/restore":
            await self._restore(arg, kind="checkpoint")
        else:
            self.tui.show_system(f"unknown command: {cmd} · try /help")
        return True

    # ── model picker ────────────────────────────────────────────────────────
    _MODEL_CHOICES = [
        "anthropic/claude-sonnet-4.5",
        "anthropic/claude-opus-4.1",
        "openai/gpt-5",
        "openai/gpt-5-mini",
        "google/gemini-2.5-pro",
        "google/gemini-2.5-flash",
        "qwen/qwen3-coder",
        "deepseek/deepseek-chat-v3.1",
        "moonshotai/kimi-k2",
        "mistralai/mistral-large",
    ]

    def _model_choices(self) -> list[str]:
        choices = list(self._MODEL_CHOICES)
        current = self.config.model_name
        if current and current not in choices:
            choices.insert(0, current)
        return choices

    def _handle_model_pick(self, line: str) -> bool:
        """Resolve a pending /model picker. Returns True if the line was
        consumed; a non-numeric line cancels the picker and is processed
        normally by the caller."""
        options, self._model_options = self._model_options, None
        self.tui.clear_notice()
        if line.isdigit() and 1 <= int(line) <= len(options):
            name = options[int(line) - 1]
            self.config.model_name = name
            self.tui.set_status(model=name)
            self.tui.show_system(f"model set to {name}")
            return True
        if not line:
            self.tui.show_system("model selection cancelled")
            return True
        return False

    # ── persistence ─────────────────────────────────────────────────────────
    def _persistence(self):
        if self._pm is None:
            from agent.persistence import PersistenceManager

            self._pm = PersistenceManager()
        return self._pm

    def _snapshot(self, session):
        from agent.persistence import SessionSnapshot

        return SessionSnapshot(
            session_id=session.session_id,
            created_at=session.created_at,
            updated_at=session.updated_at,
            turn_count=session._turn_count,
            messages=session.context_manager.export_messages(),
            total_usage=session.context_manager.total_usage,
        )

    async def _restore(self, arg: str, kind: str) -> None:
        verb = "resume" if kind == "session" else "restore"
        if not arg:
            self.tui.show_system(f"usage: /{verb} <id>")
            return
        pm = self._persistence()
        snap = pm.load_session(arg) if kind == "session" else pm.load_checkpoint(arg)
        if snap is None:
            self.tui.show_system(f"{kind} not found: {arg}")
            return
        await self._rebuild_session(snap)
        self.tui.show_system(
            f"restored {kind}: {arg} · {snap.turn_count} turns "
            f"({snap.session_id})"
        )

    async def _rebuild_session(self, snapshot) -> None:
        from agent.session import Session

        new = Session(self.config)
        new.approval_manager.confirmation_callback = self._confirm
        await new.initialize()
        new.session_id = snapshot.session_id
        new.created_at = snapshot.created_at
        new.updated_at = snapshot.updated_at
        new._turn_count = snapshot.turn_count
        new.context_manager.total_usage = snapshot.total_usage
        new.context_manager.import_messages(snapshot.messages)

        old = self.agent.session
        self.agent.session = new
        if old is not None:
            await old.client.close()
            await old.mcp_manager.shutdown()
        self._init_status(self.agent)

    def _set_approval(self, arg: str, session) -> None:
        from config.config import ApprovalPolicy

        try:
            policy = ApprovalPolicy(arg)
        except ValueError:
            valid = ", ".join(p.value for p in ApprovalPolicy)
            self.tui.show_system(f"invalid approval mode · options: {valid}")
            return
        self.config.approval_policy = policy
        if session:
            session.approval_manager.approval_policy = policy
        self.tui.set_status(approval=policy.value)
        self.tui.show_system(f"approval policy set to {policy.value}")

    async def _force_compact(self, session) -> None:
        if not session:
            return
        cm = session.context_manager
        self.tui.begin_activity("COMPACTING CONTEXT")
        try:
            summary, usage = await session.chat_compactor.compress(cm)
        finally:
            self.tui.end_activity()
        if summary:
            cm.replace_with_summary(summary)
            if usage:
                cm.set_latest_usage(usage)
                cm.add_usage(usage)
            self.tui.show_compaction("context compacted on request", summary)
        else:
            self.tui.show_system("nothing to compact yet")

    async def _process_message(self, message: str) -> str | None:
        if not self.agent:
            return None

        final_response: str | None = None
        async for event in self.agent.run(message):
            self.tui.handle_event(event)
            if event.type == AgentEventType.TEXT_COMPLETE:
                final_response = event.data.get("text_complete")

        return final_response


@click.command()
@click.argument("prompt", required=False)
@click.option(
    "--cwd",
    "-c",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
    help="Current working directory",
)
@click.option(
    "--demo", is_flag=True, help="Preview the terminal UI with sample content"
)
@click.option(
    "--showcase",
    is_flag=True,
    help="Run the self-playing demo reel (scripted brain, real tools) for recording",
)
def main(prompt: str | None, cwd: str | None, demo: bool, showcase: bool):
    if demo:
        run_demo()
        return

    if showcase:
        from demo.runner import run_showcase

        run_showcase()
        return

    try:
        config = load_config(cwd)
    except Exception as e:
        console.print(f"[error]Configuration Error: {e}[/error]")
        sys.exit(1)

    errors = config.validate()

    if errors:
        for error in errors:
            console.print(f"[error]{error}[/error]")

        sys.exit(1)

    cli = CLI(config)

    if prompt:
        result = asyncio.run(cli.run_single(prompt))
        if result is None:
            sys.exit(1)
    else:
        asyncio.run(cli.run_interactive())


if __name__ == "__main__":
    main()
