from ui.demo import run_demo
from pathlib import Path
from config.loader import load_config
from config.config import Config
from ui.tui import TUI, get_console
from agent.agent import Agent
from agent.events import AgentEventType
import asyncio
import click
import signal
import sys

console = get_console()


class CLI:
    def __init__(self, config: Config):
        self.config = config
        self.agent: Agent | None = None
        self.tui = TUI(console=console)
        self._current_task: asyncio.Task | None = None
        self._prev_sigint = None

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
            installed = self._install_sigint(asyncio.get_running_loop())
            interrupt_armed = False
            try:
                while True:
                    try:
                        user_input = await self.tui.read_input()
                    except KeyboardInterrupt:
                        # First ^C on an empty line arms exit; a second quits.
                        if interrupt_armed:
                            break
                        interrupt_armed = True
                        self.tui.set_notice("press ctrl+c again to exit")
                        continue
                    except EOFError:
                        break
                    if interrupt_armed:
                        interrupt_armed = False
                        self.tui.clear_notice()
                    if not user_input:
                        continue
                    if user_input in ("/exit", "/quit"):
                        break
                    # Run the request as a cancellable task so a single ^C
                    # (delivered as SIGINT while processing) can stop it.
                    self._current_task = asyncio.create_task(
                        self._process_message(user_input)
                    )
                    try:
                        await self._current_task
                    except asyncio.CancelledError:
                        self.agent.reconcile_interrupt()
                        self.tui.handle_interrupt()
                    finally:
                        self._current_task = None
            finally:
                self._restore_sigint(installed)
                self.tui.stop()
                console.print("[dim]Goodbye![/dim]")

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
