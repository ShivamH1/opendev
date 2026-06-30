from ui.demo import run_demo
from pathlib import Path
from config.loader import load_config
from config.config import Config
from ui.tui import TUI, get_console
from agent.agent import Agent
from agent.events import AgentEventType
import asyncio
import click
import sys

console = get_console()


class CLI:
    def __init__(self, config: Config):
        self.config = config
        self.agent: Agent | None = None
        self.tui = TUI(console=console)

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
                while True:
                    try:
                        user_input = await self.tui.read_input()
                    except KeyboardInterrupt:
                        continue  # ^C clears the current input line
                    except EOFError:
                        break
                    if not user_input:
                        continue
                    if user_input in ("/exit", "/quit"):
                        break
                    await self._process_message(user_input)
            finally:
                self.tui.stop()
                console.print("[dim]Goodbye![/dim]")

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
