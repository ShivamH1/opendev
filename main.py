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
            return await self._process_message(message)

    async def run_interactive(self) -> None:
        async with Agent(self.config) as agent:
            self.agent = agent

            while True:
                try:
                    user_input = console.input("\n[user]>[/user] ").strip()
                    if not user_input:
                        continue
                    if user_input == "/exit":
                        break
                    await self._process_message(user_input)
                except KeyboardInterrupt:
                    console.print("\n[dim]Use /exit to quit[/dim]")
                except EOFError:
                    break

            console.print("\n[dim]Goodbye![/dim]")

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
            elif event.type == AgentEventType.TOOL_CALL_START:
                if assistant_stream:
                    self.tui.end_assistant()
                    assistant_stream = False
                name = event.data.get("name", "")
                call_id = event.data.get("call_id", "")
                console.print(f"\n[tool]Tool Call Start: {name} ({call_id})[/tool]")
            elif event.type == AgentEventType.TOOL_CALL_DELTA:
                pass
            elif event.type == AgentEventType.TOOL_CALL_COMPLETE:
                tool_call = event.data.get("tool_call")
                if tool_call:
                    console.print(f"  [dim]Arguments: {tool_call.arguments}[/dim]")
            elif event.type == AgentEventType.TOOL_RUN_START:
                tool_call = event.data.get("tool_call")
                if tool_call:
                    console.print(f"[info]Executing tool: {tool_call.name}...[/info]")
            elif event.type == AgentEventType.TOOL_RUN_COMPLETE:
                tool_call = event.data.get("tool_call")
                result = event.data.get("result")
                if tool_call and result:
                    if result.success:
                        console.print(
                            f"[success]Tool completed successfully.[/success]"
                        )
                        console.print(
                            f"[dim]Output preview:\n{result.output[:1000]}[/dim]"
                        )
                        if len(result.output) > 1000:
                            console.print(
                                f"  [dim]... (truncated {len(result.output) - 1000} chars)[/dim]"
                            )
                    else:
                        console.print(
                            f"[error]Tool execution failed: {result.error}[/error]"
                        )
            elif event.type == AgentEventType.AGENT_ERROR:
                error = event.data.get("error", "Unknown Error")
                details = event.data.get("details", {})
                console.print(f"\n[error]Error: {error}\n")
                if details:
                    console.print(f"[details]Details: {details}\n")

        return final_response


@click.command()
@click.argument("prompt", required=False)
@click.option(
    "--cwd",
    "-c",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
    help="Current working directory",
)
def main(prompt: str | None, cwd: str | None):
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
