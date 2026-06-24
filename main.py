from ui.tui import TUI, get_console
from agent.agent import Agent
from agent.events import AgentEventType
import asyncio
import click
import sys

console = get_console()


class CLI:
    def __init__(self):
        self.agent: Agent | None = None
        self.tui = TUI(console=console)

    async def run_single(self, message: str) -> str | None:
        async with Agent() as agent:
            self.agent = agent
            await self._process_message(message)

    async def _process_message(self, message: str) -> str | None:
        if not self.agent:
            return None

        assistant_stream = False
        final_response: str | None = None

        async for event in self.agent.run(message):
            if event.type == AgentEventType.TEXT_DELTA:
                content = event.data.get("content", "")
                if not assistant_stream:
                    self.tui.begin_assistant()
                    assistant_stream = True
                self.tui.stream_assistant_delta(content)
            elif event.type == AgentEventType.TEXT_COMPLETE:
                final_response = event.data.get("text_complete")
                if assistant_stream:
                    self.tui.end_assistant()
                    assistant_stream = False
            elif event.type == AgentEventType.AGENT_ERROR:
                error = event.data.get("error", "Unknown Error")
                details = event.data.get("details", {})
                console.print(f"\n[error]Error: {error}\n")
                if details:
                    console.print(f"[details]Details: {details}\n")

        return final_response


@click.command()
@click.argument("prompt", required=False)
def main(prompt: str | None):
    cli = CLI()
    if prompt:
        result = asyncio.run(cli.run_single(prompt))
        if result is None:
            sys.exit(1)


main()
