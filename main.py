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

console = get_console()


class CLI:
    def __init__(self, config: Config):
        self.config = config
        self.agent: Agent | None = None
        self.tui = TUI(console=console)
        self._current_task: asyncio.Task | None = None
        self._prev_sigint = None
        self._msg_queue: asyncio.Queue = asyncio.Queue()

    async def run_single(self, message: str) -> str | None:
        async with Agent(self.config) as agent:
            self.agent = agent
            self._init_status(agent)
            final = await self._process_message(message)
            # Single-shot: no Live was started, so flush the rich transcript to
            # the terminal so it persists in scrollback.
            if self.tui.is_tty:
                self.tui.print_blocks()
            return final

    async def run_interactive(self) -> None:
        async with Agent(self.config) as agent:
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
                interrupt_armed = False
                self.tui.clear_notice()
                line = payload.strip()
                if not line:
                    continue
                if line in ("/exit", "/quit"):
                    break
                if line == "/mcp":
                    self._show_mcp()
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
            if not user_input:
                continue
            if user_input in ("/exit", "/quit"):
                break
            if user_input.strip() == "/mcp":
                self._show_mcp()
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
def main(prompt: str | None, cwd: str | None, demo: bool):
    if demo:
        run_demo()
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
