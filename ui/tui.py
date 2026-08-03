from __future__ import annotations

import asyncio
import random
import threading
import time
from typing import TYPE_CHECKING, Any

from rich import box
from rich.align import Align
from rich.console import Console, Group, RenderableType
from rich.layout import Layout
from rich.live import Live
from rich.padding import Padding
from rich.panel import Panel
from rich.rule import Rule
from rich.segment import Segment
from rich.spinner import Spinner
from rich.table import Table
from rich.text import Text
from rich.theme import Theme

if TYPE_CHECKING:
    from agent.events import AgentEvent


# ── palette (Material-derived dark teal / neon cyan) ─────────────────────────
PALETTE = {
    "bg": "#0D1515",        # surface-dim
    "panel": "#151D1D",     # surface-container-low
    "card": "#192121",      # surface-container
    "raised": "#232B2C",    # surface-container-high
    "border": "#204A4B",    # teal box border
    "border2": "#3A494A",   # outline-variant
    "ink": "#DCE4E4",       # on-surface
    "dim": "#849495",       # outline
    "faint": "#576768",     # between outline and outline-variant
    "cyan": "#00F5FF",      # primary-container (brand accent)
    "cyan2": "#00DCE5",     # primary-fixed-dim
    "mint": "#63F7A5",      # success / diff additions
    "yellow": "#FFDB3F",    # tertiary-container (caution / approvals)
    "yellow2": "#E7C427",   # tertiary-fixed-dim
    "magenta": "#ECB1FF",   # secondary (subagents / memory)
    "magenta2": "#D05BFF",  # secondary-container
    "red": "#FFB4AB",       # error
}

AGENT_THEME = Theme(
    {
        # General
        "info": PALETTE["cyan2"],
        "warning": PALETTE["yellow2"],
        "error": f"bold {PALETTE['red']}",
        "success": PALETTE["mint"],
        "dim": PALETTE["dim"],
        "faint": PALETTE["faint"],
        "muted": PALETTE["faint"],
        "ink": PALETTE["ink"],
        "border": PALETTE["border"],
        "border2": PALETTE["border2"],
        "details": PALETTE["dim"],
        "highlight": f"bold {PALETTE['cyan']}",
        # Roles
        "user": f"bold {PALETTE['ink']}",
        "assistant": PALETTE["ink"],
        # Accents (legacy names kept so existing markup keeps working)
        "amber": PALETTE["yellow"],
        "amber2": PALETTE["yellow2"],
        "cyan": PALETTE["cyan"],
        "cyan2": PALETTE["cyan2"],
        "green": PALETTE["mint"],
        "mint": PALETTE["mint"],
        "blue": PALETTE["cyan2"],
        "red": PALETTE["red"],
        "yellow": PALETTE["yellow"],
        "yellow2": PALETTE["yellow2"],
        "magenta": PALETTE["magenta"],
        "magenta2": PALETTE["magenta2"],
        # Bold variants — compound strings like "bold mint" bypass theme lookup
        # (Rich parses them as raw colors), so register them explicitly.
        "bold ink": f"bold {PALETTE['ink']}",
        "bold cyan": f"bold {PALETTE['cyan']}",
        "bold cyan2": f"bold {PALETTE['cyan2']}",
        "bold mint": f"bold {PALETTE['mint']}",
        "bold yellow": f"bold {PALETTE['yellow']}",
        "bold yellow2": f"bold {PALETTE['yellow2']}",
        "bold red": f"bold {PALETTE['red']}",
        "bold magenta": f"bold {PALETTE['magenta']}",
        "bold magenta2": f"bold {PALETTE['magenta2']}",
        # Tools (accent by kind)
        "tool": f"bold {PALETTE['cyan']}",
        "tool.read": PALETTE["cyan2"],
        "tool.write": PALETTE["yellow"],
        "tool.shell": PALETTE["mint"],
        "tool.network": PALETTE["cyan2"],
        "tool.memory": PALETTE["magenta"],
        "tool.mcp": PALETTE["cyan2"],
        "code": PALETTE["ink"],
        # Status tags ([DONE] / [EXEC] / [FAIL] …)
        "tag.run": f"bold {PALETTE['yellow2']}",
        "tag.ok": f"bold {PALETTE['cyan']}",
        "tag.fail": f"bold {PALETTE['red']}",
        "tag.halt": f"bold {PALETTE['yellow2']}",
        "tag.sys": PALETTE["faint"],
        "tag.warn": f"bold {PALETTE['yellow']}",
        # Chrome
        "label": PALETTE["dim"],
    }
)

# Map tool name -> theme accent style (TUI has no registry reference).
_TOOL_ACCENT = {
    "read_file": "tool.read",
    "list_dir": "tool.read",
    "grep": "tool.read",
    "glob": "tool.read",
    "write_file": "tool.write",
    "edit": "tool.write",
    "shell": "tool.shell",
    "web_search": "tool.network",
    "web_fetch": "tool.network",
    "todos": "tool.memory",
    "memory": "tool.memory",
}

# Short, fixed-width display labels so compact tool rows stay column-aligned.
_TOOL_LABEL = {
    "read_file": "READ",
    "write_file": "WRITE",
    "edit": "EDIT",
    "shell": "SHELL",
    "list_dir": "LIST",
    "grep": "GREP",
    "glob": "GLOB",
    "web_search": "WEB",
    "web_fetch": "FETCH",
    "todos": "TODO",
    "memory": "MEM",
}

# Fixed-width status tags echoing the boot screen's [DONE] markers.
_TAGS = {
    "run": ("[EXEC]", "tag.run"),
    "ok": ("[DONE]", "tag.ok"),
    "fail": ("[FAIL]", "tag.fail"),
    "halt": ("[HALT]", "tag.halt"),
    "wait": ("[WAIT]", "tag.warn"),
    "warn": ("[WARN]", "tag.warn"),
}

# Animated activity indicator.
_SPIN_FRAMES = ["⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏"]
_THINK_VERBS = [
    "PROCESSING",
    "ANALYZING",
    "REASONING",
    "COMPILING",
    "SYNTHESIZING",
    "EVALUATING",
]

_LOGO = [
    " ██████╗ ██████╗ ███████╗███╗   ██╗██████╗ ███████╗██╗   ██╗",
    "██╔═══██╗██╔══██╗██╔════╝████╗  ██║██╔══██╗██╔════╝██║   ██║",
    "██║   ██║██████╔╝█████╗  ██╔██╗ ██║██║  ██║█████╗  ██║   ██║",
    "██║   ██║██╔═══╝ ██╔══╝  ██║╚██╗██║██║  ██║██╔══╝  ╚██╗ ██╔╝",
    "╚██████╔╝██║     ███████╗██║ ╚████║██████╔╝███████╗ ╚████╔╝ ",
    " ╚═════╝ ╚═╝     ╚══════╝╚═╝  ╚═══╝╚═════╝ ╚══════╝  ╚═══╝  ",
]

# Cap stored tool output so a huge read can't bloat the transcript state.
_MAX_BODY_CHARS = 8000
_MAX_BODY_LINES = 20

_console: Console | None = None


def get_console() -> Console:
    global _console
    if _console is None:
        # Ensure UTF-8 output so the UI's box/braille/glyph characters survive
        # even when stdout is redirected on Windows (defaults to cp1252).
        import sys

        for stream in (sys.stdout, sys.stderr):
            try:
                stream.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
            except (AttributeError, ValueError):
                pass
        _console = Console(theme=AGENT_THEME, highlight=False)
    return _console


def _accent(name: str) -> str:
    if name.startswith("subagent_"):
        return "magenta2"
    return _TOOL_ACCENT.get(name, "cyan2")


def _shorten(s: str, n: int) -> str:
    s = s.strip()
    return s if len(s) <= n else s[: n - 1] + "…"


def _tag(state: str) -> Text:
    label, style = _TAGS[state]
    return Text(label, style=style)


def _fmt_duration(seconds: float) -> str:
    if seconds < 10:
        return f"{seconds:.1f}s"
    if seconds < 90:
        return f"{int(seconds)}s"
    return f"{int(seconds) // 60}m{int(seconds) % 60:02d}s"


# ── assistant gutter ─────────────────────────────────────────────────────────
class _GutterBlock:
    """A labelled block with a colored gutter bar down its left edge, so the
    model's prose is unmistakably distinct from user input and tool chatter."""

    def __init__(
        self,
        inner: RenderableType,
        style: str = "cyan2",
        title: str = "◆ OPENDEV",
    ):
        self.inner = inner
        self.style = style
        self.title = title

    def __rich_console__(self, console: Console, options):
        width = options.max_width or console.width
        opts = options.update(width=max(10, width - 2))
        gutter_style = console.get_style(self.style)
        if self.title:
            yield Segment("▎ ", gutter_style)
            yield Segment(self.title, console.get_style("bold cyan2"))
            yield Segment.line()
        for line in console.render_lines(self.inner, opts, pad=False):
            yield Segment("▎ ", gutter_style)
            yield from line
            yield Segment.line()


# ── scrolling body ───────────────────────────────────────────────────────────
class _ScrollBody:
    """Renders a window into the growing transcript. Anchored to the bottom
    (newest content) by default; `tui._scroll_offset` lifts the window upward so
    the user can scroll back through history inside the fixed Layout region.
    When the transcript is empty the boot splash is rendered centered instead."""

    def __init__(self, tui: "TUI"):
        self.tui = tui

    def __rich_console__(self, console: Console, options):
        blocks = self.tui._render_blocks()
        spaced: list[RenderableType] = []
        for i, b in enumerate(blocks):
            if i:
                spaced.append(Text(""))
            spaced.append(b)
        group = Group(*spaced) if spaced else Text("")

        height = options.height or console.height
        lines = console.render_lines(group, options.update(height=None), pad=False)

        max_off = max(0, len(lines) - height)
        self.tui._max_scroll = max_off
        off = min(max(0, self.tui._scroll_offset), max_off)
        end = len(lines) - off
        start = max(0, end - height)
        visible = lines[start:end]

        pad = max(0, height - len(visible))
        # Splash sits vertically centered; the live transcript hugs the bottom.
        top = pad // 2 if self.tui._splash_shown else pad
        for _ in range(top):
            yield Segment.line()
        for line in visible:
            yield from line
            yield Segment.line()


# ── the screen renderable (rebuilt each refresh for live header/footer/body) ──
class _Screen:
    def __init__(self, tui: "TUI"):
        self.tui = tui

    def __rich_console__(self, console: Console, options):
        yield self.tui._compose()


class TUI:
    def __init__(self, console: Console | None = None):
        self.console = console or get_console()
        self._is_tty = self.console.is_terminal

        self._blocks: list[RenderableType] = []
        self._assistant: Text | None = None
        self._running: dict[str, int] = {}  # call_id -> block index
        self._running_calls: dict[str, Any] = {}  # call_id -> tool_call (for interrupt)
        self._tool_started: dict[str, float] = {}  # call_id -> start monotonic

        # Expandable result blocks (tools / subagents / compaction summaries).
        # TAB cycles the selection newest→oldest, ^O toggles the selected one.
        self._exp: dict[str, dict] = {}  # id -> captured data
        self._exp_order: list[str] = []  # ids in arrival order
        self._exp_idx: dict[str, int] = {}  # id -> block index
        self._expanded: set[str] = set()  # ids currently expanded
        self._selected: str | None = None  # id selected for inspection
        self._compact_seq = 0

        self._turn_had_output = False  # to flag an empty turn (no text/tools)
        self._approval_meta: dict | None = None  # pending approval panel state

        self._model = ""
        self._session_id = ""
        self._cwd = ""
        self._ctx_used = 0
        self._ctx_total = 0
        self._mcp_connected = 0
        self._mcp_total = 0
        self._approval = ""
        self._temperature: float | None = None
        self._max_turns: int | None = None
        self._busy = False
        self._splash_shown = False  # set on each render pass
        self._landing_blocks: list[RenderableType] | None = None  # custom landing page

        self._input_buffer = ""
        self._input_active = False
        self._notice: str | None = None  # transient footer hint (e.g. exit prompt)
        self._tick = 0

        # Persistent key reader (runs for the whole session so the user can type
        # while the agent is working). Posts ('submit'|'interrupt'|'eof', str)
        # events onto this queue for the main loop to consume.
        self._input_queue: asyncio.Queue[tuple[str, str]] | None = None
        self._reader_started = False

        self._thinking = False
        self._thinking_since = 0.0
        self._thinking_verb = _THINK_VERBS[0]

        self._scroll_offset = 0
        self._max_scroll = 0

        self._live: Live | None = None
        self._scroll = _ScrollBody(self)

    @property
    def is_tty(self) -> bool:
        return self._is_tty

    def print_blocks(self) -> None:
        """Flush the accumulated transcript to the console (single-shot mode)."""
        for i, block in enumerate(self._blocks):
            if i:
                self.console.print()
            self.console.print(block)

    # ── lifecycle ─────────────────────────────────────────────────────────
    def set_status(
        self,
        model: str | None = None,
        session_id: str | None = None,
        ctx_total: int | None = None,
        cwd: str | None = None,
        approval: str | None = None,
        temperature: float | None = None,
        max_turns: int | None = None,
    ) -> None:
        if model is not None:
            self._model = model
        if session_id is not None:
            self._session_id = session_id
        if ctx_total is not None:
            self._ctx_total = ctx_total
        if cwd is not None:
            self._cwd = cwd
        if approval is not None:
            self._approval = approval
        if temperature is not None:
            self._temperature = temperature
        if max_turns is not None:
            self._max_turns = max_turns

    def set_mcp(self, connected: int, total: int) -> None:
        """Record MCP server counts for the persistent header badge."""
        self._mcp_connected = connected
        self._mcp_total = total

    def set_notice(self, message: str | None) -> None:
        """Show a transient hint on the footer (e.g. 'press ctrl+c again to exit')."""
        self._notice = message
        self._refresh()

    def clear_notice(self) -> None:
        if self._notice is not None:
            self._notice = None
            self._refresh()

    def clear_transcript(self) -> None:
        """Wipe the visible conversation (used by /clear) — the splash returns."""
        self._blocks.clear()
        self._assistant = None
        self._running.clear()
        self._running_calls.clear()
        self._tool_started.clear()
        self._exp.clear()
        self._exp_order.clear()
        self._exp_idx.clear()
        self._expanded.clear()
        self._selected = None
        self._approval_meta = None
        self._turn_had_output = False
        self._scroll_offset = 0
        self._stop_thinking()
        self._refresh()

    def start(self) -> None:
        if not self._is_tty or self._live is not None:
            return
        self._live = Live(
            _Screen(self),
            console=self.console,
            screen=True,
            refresh_per_second=20,
            transient=False,
        )
        self._live.start()

    def stop(self) -> None:
        if self._live is not None:
            self._live.stop()
            self._live = None

    def __enter__(self) -> "TUI":
        self.start()
        return self

    def __exit__(self, *exc: Any) -> None:
        self.stop()

    def _refresh(self) -> None:
        if self._live is not None:
            self._live.refresh()

    # ── input ─────────────────────────────────────────────────────────────
    async def read_input(self) -> str:
        # Non-interactive / piped path only: plain blocking read, no Live.
        return await asyncio.to_thread(self._fallback_input)

    def _fallback_input(self) -> str:
        try:
            return input("❯ ").strip()
        except (EOFError, KeyboardInterrupt):
            return "/exit"

    def _page(self) -> int:
        return max(1, (self.console.size.height - 9) // 2)

    def start_input_reader(self) -> None:
        """Begin reading keystrokes on a daemon thread for the whole session.

        The reader runs continuously — including while the agent is working — so
        the user can type (and submit) at any time. Completed lines and control
        keys are handed to the event loop as ('submit'|'interrupt'|'eof', text)
        items; the caller consumes them with ``next_input``. Live's own
        auto-refresh repaints the echoed buffer, so the thread never touches the
        renderer directly.
        """
        if self._reader_started or not self._is_tty:
            return
        self._reader_started = True
        self._input_active = True
        self._input_queue = asyncio.Queue()
        loop = asyncio.get_running_loop()
        queue = self._input_queue

        def post(kind: str, payload: str = "") -> None:
            loop.call_soon_threadsafe(queue.put_nowait, (kind, payload))

        thread = threading.Thread(
            target=self._reader_loop, args=(post,), name="tui-input", daemon=True
        )
        thread.start()

    async def next_input(self) -> tuple[str, str]:
        """Await the next input event from the reader thread."""
        assert self._input_queue is not None, "start_input_reader() not called"
        return await self._input_queue.get()

    def _reader_loop(self, post) -> None:
        import readchar

        buf: list[str] = []

        def sync_buffer() -> None:
            # Only a plain string assignment — safe to read from the render
            # thread; the visible echo updates on the next auto-refresh.
            self._input_buffer = "".join(buf)

        while True:
            try:
                key = readchar.readkey()
            except KeyboardInterrupt:
                # Some platforms surface ^C as an exception even in raw mode.
                buf.clear()
                sync_buffer()
                post("interrupt")
                continue
            if key in (readchar.key.ENTER, "\r", "\n"):
                line = "".join(buf).strip()
                buf.clear()
                sync_buffer()
                self._scroll_offset = 0  # jump back to the latest on submit
                post("submit", line)
            elif key in (readchar.key.BACKSPACE, "\x7f", "\x08"):
                if buf:
                    buf.pop()
                sync_buffer()
            elif key == readchar.key.PAGE_UP:
                self._scroll_offset = min(
                    self._scroll_offset + self._page(), self._max_scroll
                )
            elif key == readchar.key.PAGE_DOWN:
                self._scroll_offset = max(0, self._scroll_offset - self._page())
            elif key == readchar.key.UP:
                self._scroll_offset = min(self._scroll_offset + 1, self._max_scroll)
            elif key == readchar.key.DOWN:
                self._scroll_offset = max(0, self._scroll_offset - 1)
            elif key == readchar.key.CTRL_C:
                if buf:
                    # First, ^C just cancels the line being typed.
                    buf.clear()
                    sync_buffer()
                else:
                    # Empty line: interrupt a running turn, or arm exit.
                    post("interrupt")
            elif key == readchar.key.CTRL_D:
                post("eof")
                return
            elif key == "\t":
                # Cycle inspection selection across expandable result blocks.
                self._select_next()
            elif key in ("\x0f", getattr(readchar.key, "CTRL_O", "\x0f")):
                # Expand/collapse the selected (or most recent) result block.
                self._toggle_selected()
            elif len(key) == 1 and key.isprintable():
                buf.append(key)
                self.clear_notice()  # any typing dismisses the exit hint
                sync_buffer()

    # ── event handling ──────────────────────────────────────────────────────
    def handle_event(self, event: "AgentEvent") -> None:
        from agent.events import AgentEventType as E

        t = event.type
        d = event.data

        if not self._is_tty:
            self._handle_event_plain(t, d)
            return

        if t == E.AGENT_START:
            self._busy = True
            self._assistant = None
            self._turn_had_output = False
            self._scroll_offset = 0  # follow the new turn
            if self._selected is not None:
                old, self._selected = self._selected, None
                self._rebuild(old)
            if self._blocks:
                self._add(self._turn_divider())
            self._add(self._user_block(d.get("message", "")))
            self._start_thinking()  # waiting on the first model response
        elif t == E.TEXT_DELTA:
            self._stop_thinking()  # tokens are streaming — that's the activity now
            if d.get("content"):
                self._turn_had_output = True
            self._append_assistant(d.get("content", ""))
        elif t == E.TEXT_COMPLETE:
            self._assistant = None  # close current paragraph
        elif t == E.TOOL_RUN_START:
            self._stop_thinking()  # the [EXEC] row is the activity now
            self._turn_had_output = True
            self._start_tool(d.get("tool_call"))
        elif t == E.TOOL_RUN_COMPLETE:
            self._finish_tool(d.get("tool_call"), d.get("result"))
            self._start_thinking()  # model is called again to decide the next step
        elif t == E.COMPACTING:
            self._start_thinking("COMPACTING CONTEXT")
        elif t == E.COMPACTED:
            self._stop_thinking()
            self.show_compaction(
                d.get("note", "context compacted"), d.get("summary")
            )
            if self._busy:
                self._start_thinking()
        elif t == E.LOOP_DETECTED:
            self.show_loop(f"loop detected — {d.get('reason', '')}")
        elif t == E.AGENT_ERROR:
            self._stop_thinking()
            self._assistant = None
            self._turn_had_output = True
            self._add(self._error_block(d.get("error", "Unknown error"), d.get("details")))
        elif t == E.AGENT_END:
            self._busy = False
            self._stop_thinking()
            if not self._turn_had_output:
                self._add(Text.assemble(("[SYS ] ", "tag.sys"), ("(no response)", "faint")))
            self._update_ctx(d.get("usage"))
        self._refresh()

    def _handle_event_plain(self, t, d) -> None:
        """Fallback renderer for non-TTY (pipes/CI) — no Live, plain prints."""
        from agent.events import AgentEventType as E

        c = self.console
        if t == E.AGENT_START:
            c.print(f"[cyan]❯[/cyan] [user]{d.get('message','')}[/user]")
        elif t == E.TEXT_DELTA:
            c.print(d.get("content", ""), end="", markup=False)
        elif t == E.TEXT_COMPLETE:
            c.print()
        elif t == E.TOOL_RUN_START:
            tc = d.get("tool_call")
            if tc:
                if tc.name.startswith("subagent_"):
                    c.print(
                        f"[magenta2]◈ subagent[/magenta2] "
                        f"[magenta]{tc.name[len('subagent_'):]}[/magenta]"
                    )
                c.print(f"[tag.run][EXEC][/tag.run] [dim]{tc.name}…[/dim]")
        elif t == E.TOOL_RUN_COMPLETE:
            tc, res = d.get("tool_call"), d.get("result")
            if tc and res:
                if res.success:
                    c.print(f"[tag.ok][DONE][/tag.ok] [dim]{tc.name}[/dim]")
                else:
                    c.print(f"[tag.fail][FAIL][/tag.fail] {tc.name}: {res.error}")
        elif t == E.COMPACTING:
            c.print("[tag.sys][SYS ][/tag.sys] [faint]compacting context…[/faint]")
        elif t == E.COMPACTED:
            c.print(f"[tag.sys][SYS ][/tag.sys] [faint]{d.get('note','context compacted')}[/faint]")
        elif t == E.LOOP_DETECTED:
            c.print(f"[tag.warn][LOOP][/tag.warn] [yellow2]{d.get('reason','')}[/yellow2]")
        elif t == E.AGENT_ERROR:
            c.print(f"[error]Error: {d.get('error','')}[/error]")

    def handle_interrupt(self) -> None:
        """Reset live state after the user cancels an in-flight request."""
        self._stop_thinking()
        self._busy = False
        self._assistant = None
        self.clear_notice()

        # Freeze any still-running tool rows into a static 'halted' state
        # so their spinners stop animating.
        for call_id, idx in list(self._running.items()):
            tc = self._running_calls.get(call_id)
            if tc is not None and 0 <= idx < len(self._blocks):
                arg = self._primary_arg(getattr(tc, "arguments", None))
                self._blocks[idx] = self._tool_row(
                    tc.name, arg, Text("interrupted", style="yellow2"),
                    status="halt",
                )
        self._running.clear()
        self._running_calls.clear()
        self._tool_started.clear()

        if self._is_tty:
            self._add(
                Text.assemble(("[HALT] ", "tag.halt"), ("execution interrupted", "yellow2"))
            )
            self._refresh()
        else:
            self.console.print("[tag.halt][HALT][/tag.halt] [yellow2]execution interrupted[/yellow2]")

    # ── thinking / activity indicator ────────────────────────────────────────
    def _start_thinking(self, verb: str | None = None) -> None:
        if verb is not None:
            self._thinking = True
            self._thinking_since = time.monotonic()
            self._thinking_verb = verb
            return
        if not self._thinking:
            self._thinking = True
            self._thinking_since = time.monotonic()
            self._thinking_verb = random.choice(_THINK_VERBS)

    def _stop_thinking(self) -> None:
        self._thinking = False

    def begin_activity(self, verb: str) -> None:
        """Public: show the animated activity line for a named operation."""
        self._start_thinking(verb)
        self._refresh()

    def end_activity(self) -> None:
        self._stop_thinking()
        self._refresh()

    def _thinking_line(self) -> RenderableType:
        frame = _SPIN_FRAMES[(self._tick // 2) % len(_SPIN_FRAMES)]
        elapsed = int(time.monotonic() - self._thinking_since)
        line = Text()
        line.append(f"{frame} ", style="cyan")
        line.append(f"{self._thinking_verb} ", style="bold cyan")
        line.append(f"· {elapsed}s ", style="dim")
        line.append("· [^C] interrupt", style="faint")
        return line

    def _render_blocks(self) -> list[RenderableType]:
        """Transcript blocks, plus the live thinking line while the model runs.
        With an empty transcript, the boot splash is shown instead."""
        if not self._blocks and not self._thinking:
            self._splash_shown = True
            return self._splash_blocks()
        self._splash_shown = False
        if self._thinking:
            return [*self._blocks, self._thinking_line()]
        return self._blocks

    # ── boot splash (empty transcript) ──────────────────────────────────────
    def _splash_blocks(self) -> list[RenderableType]:
        # Custom landing page (set by demo or other callers).
        if self._landing_blocks is not None:
            return self._landing_blocks

        width = self.console.size.width
        blocks: list[RenderableType] = []

        # ASCII wordmark (falls back to plain text on narrow terminals).
        if width >= len(_LOGO[0]) + 4:
            logo = Text("\n".join(_LOGO), style="cyan")
        else:
            logo = Text("◤ OPENDEV ◢", style="bold cyan")
        blocks.append(Align.center(logo))
        blocks.append(
            Align.center(Text("A G E N T I C   C O D I N G   I N T E R F A C E", style="dim"))
        )

        # SYSTEM READY banner.
        banner_w = min(width - 8, 74)
        banner = Text()
        banner.append(">>>  ", style="cyan")
        banner.append("S Y S T E M   R E A D Y", style="bold cyan")
        banner.append("  <<<", style="cyan")
        blocks.append(
            Align.center(
                Group(
                    Rule(style="border", characters="─"),
                    Align.center(banner),
                    Rule(style="border", characters="─"),
                ),
                width=banner_w,
            )
        )

        diag = self._splash_diagnostic()
        conf = self._splash_configuration()
        if width >= 100:
            grid = Table.grid(expand=False, padding=(0, 2))
            grid.add_column(width=46)
            grid.add_column(width=46)
            grid.add_row(diag, conf)
            blocks.append(Align.center(grid))
        else:
            blocks.append(Align.center(diag, width=min(width - 4, 60)))
            blocks.append(Align.center(conf, width=min(width - 4, 60)))

        blocks.append(
            Align.center(
                Text.assemble(
                    ("type an instruction below · ", "faint"),
                    ("[/]", "cyan2"),
                    (" commands · ", "faint"),
                    ("[^C][^C]", "cyan2"),
                    (" quit", "faint"),
                )
            )
        )
        return blocks

    def _splash_panel(self, body: RenderableType, index: str, title: str) -> Panel:
        heading = Text()
        heading.append(f"{index} · ", style="faint")
        heading.append(title, style="bold ink")
        return Panel(
            body,
            box=box.SQUARE,
            border_style="border",
            style=f"on {PALETTE['panel']}",
            title=heading,
            title_align="left",
            padding=(1, 2),
        )

    def _splash_diagnostic(self) -> Panel:
        body = Text()

        def row(state: str, label: str, value: str = "", last: bool = False) -> None:
            tag, style = _TAGS.get(state, ("[DONE]", "tag.ok"))
            body.append(tag, style=style)
            body.append(f" {label}", style="ink")
            if value:
                body.append(f" {value}", style="cyan2")
            if not last:
                body.append("\n")

        row("ok", "Model online", f"({self._model or 'unset'})")
        if self._mcp_total:
            state = "ok" if self._mcp_connected == self._mcp_total else (
                "warn" if self._mcp_connected else "fail"
            )
            row(state, "MCP servers", f"({self._mcp_connected}/{self._mcp_total})")
        else:
            body.append("[SKIP]", style="tag.sys")
            body.append(" No MCP servers configured\n", style="dim")
        row("ok", "Workspace", self._short_cwd() or "—")
        row("ok", "Session", self._short_session(), last=True)

        footer = Text()
        footer.append("✓ ", style="cyan")
        footer.append("All checks passed. Kernel stable.", style="dim")
        return self._splash_panel(
            Group(body, Rule(style="border2", characters="─"), footer),
            "01",
            "SYSTEM DIAGNOSTIC",
        )

    def _splash_configuration(self) -> Panel:
        grid = Table.grid(expand=True, padding=(0, 1))
        grid.add_column(justify="left", no_wrap=True)
        grid.add_column(justify="right", ratio=1, no_wrap=True, overflow="ellipsis")

        def kv(key: str, value: Text | str) -> None:
            if isinstance(value, str):
                value = Text(value, style="cyan2")
            grid.add_row(Text(key, style="dim"), value)

        kv("MODEL_ID", self._model or "unset")
        if self._temperature is not None:
            kv("TEMPERATURE", f"{self._temperature:g}")
        if self._ctx_total:
            kv("CONTEXT_WINDOW", f"{self._ctx_total:,} TOKENS")
        if self._max_turns is not None:
            kv("MAX_TURNS", str(self._max_turns))
        policy = Text(f" {(self._approval or 'on-request').upper()} ", style=f"bold {PALETTE['bg']} on {PALETTE['yellow2']}")
        kv("SAFETY_POLICY", policy)
        return self._splash_panel(grid, "02", "ACTIVE CONFIGURATION")

    def _short_session(self) -> str:
        sid = (self._session_id or "").replace("-", "")
        return f"0x{sid[:6].upper()}" if sid else "—"

    # ── block helpers ───────────────────────────────────────────────────────
    def _add(self, block: RenderableType) -> int:
        self._blocks.append(block)
        return len(self._blocks) - 1

    def _turn_divider(self) -> RenderableType:
        return Rule(
            title=Text(time.strftime("%H:%M"), style="faint"),
            characters="─",
            style="border2",
            align="right",
        )

    def _append_assistant(self, content: str) -> None:
        if not content:
            return
        if self._assistant is None:
            self._assistant = Text(style="assistant")
            self._add(_GutterBlock(self._assistant))
        self._assistant.append(content)

    def _user_block(self, message: str) -> RenderableType:
        return Text.assemble(("❯ ", "bold cyan"), (message, "user"))

    def _tool_row(
        self,
        name: str,
        arg: RenderableType | None,
        summary: RenderableType | None,
        *,
        status: str,
        selected: bool = False,
    ) -> RenderableType:
        """A single compact tool line: [TAG ] NAME  primary-arg … right-summary."""
        if name.startswith("subagent_"):
            label = "AGENT"
        else:
            label = _TOOL_LABEL.get(name, name[:6].upper())
        accent = _accent(name)
        grid = Table.grid(expand=True, padding=(0, 1))
        grid.add_column(width=6, no_wrap=True)  # status tag
        grid.add_column(width=6, no_wrap=True)  # tool label
        grid.add_column(ratio=1, no_wrap=True, overflow="ellipsis")  # primary arg
        grid.add_column(justify="right", no_wrap=True)  # summary
        grid.add_row(
            _tag(status),
            Text(label, style=f"bold {accent}" if not accent.startswith("tool") else accent),
            arg or Text(""),
            summary or Text(""),
        )
        if selected:
            grid.style = f"on {PALETTE['raised']}"
        return grid

    def _start_tool(self, tool_call) -> None:
        if tool_call is None:
            return
        self._assistant = None
        name = tool_call.name
        if name.startswith("subagent_"):
            self._add(self._subagent_marker(name[len("subagent_"):]))
        arg = self._primary_arg(getattr(tool_call, "arguments", None))
        spinner = Spinner("dots", text=Text(" running", style="dim"), style="cyan")
        row = self._tool_row(name, arg, spinner, status="run")
        idx = self._add(row)
        self._running[tool_call.call_id] = idx
        self._running_calls[tool_call.call_id] = tool_call
        self._tool_started[tool_call.call_id] = time.monotonic()

    def _finish_tool(self, tool_call, result) -> None:
        if tool_call is None or result is None:
            return
        name = tool_call.name
        ok = bool(result.success)
        arg = self._primary_arg(getattr(tool_call, "arguments", None))
        started = self._tool_started.pop(tool_call.call_id, None)
        duration = time.monotonic() - started if started is not None else None

        if name.startswith("subagent_"):
            self._finish_subagent(tool_call.call_id, arg, result, duration)
            return

        diff = getattr(result, "diff", None)
        summary = self._result_summary(name, result, diff)
        if duration is not None and summary is not None:
            summary.append(f" · {_fmt_duration(duration)}", style="faint")

        body = (result.output if ok else str(result.error or "")) or ""
        eid = str(tool_call.call_id)
        self._register_exp(
            eid,
            {
                "kind": "tool",
                "name": name,
                "arg": arg,
                "status": "ok" if ok else "fail",
                "summary": summary,
                "body": body[:_MAX_BODY_CHARS],
            },
            replace_idx=self._running.pop(tool_call.call_id, None),
        )
        self._running_calls.pop(tool_call.call_id, None)

        if diff is not None:
            self._add(self._diff_block(diff))
        elif name == "todos" and ok:
            self._add(self._todos_block(result.output))

    # ── expandable result blocks (TAB select · ^O expand) ───────────────────
    def _register_exp(self, eid: str, data: dict, replace_idx: int | None) -> None:
        prev_newest = self._exp_order[-1] if self._exp_order else None
        self._exp[eid] = data
        if eid not in self._exp_order:
            self._exp_order.append(eid)

        block = self._exp_block(eid)
        if replace_idx is not None and 0 <= replace_idx < len(self._blocks):
            self._blocks[replace_idx] = block
            self._exp_idx[eid] = replace_idx
        else:
            self._exp_idx[eid] = self._add(block)
        # The [^O] hint follows the newest block — refresh the previous holder.
        if prev_newest and prev_newest != eid:
            self._rebuild(prev_newest)

    def _rebuild(self, eid: str) -> None:
        idx = self._exp_idx.get(eid)
        if idx is not None and 0 <= idx < len(self._blocks) and eid in self._exp:
            self._blocks[idx] = self._exp_block(eid)

    def _select_next(self) -> None:
        """TAB: cycle inspection selection newest→oldest→(none)."""
        if not self._exp_order:
            return
        seq = list(reversed(self._exp_order))
        if self._selected is None:
            new = seq[0]
        else:
            try:
                i = seq.index(self._selected)
            except ValueError:
                i = -1
            new = seq[i + 1] if i + 1 < len(seq) else None
        old, self._selected = self._selected, new
        for eid in (old, new):
            if eid:
                self._rebuild(eid)
        self._refresh()

    def _toggle_selected(self) -> None:
        """^O: expand/collapse the selected (default: most recent) block."""
        target = self._selected or (self._exp_order[-1] if self._exp_order else None)
        if target is None:
            return
        if target in self._expanded:
            self._expanded.discard(target)
        else:
            self._expanded.add(target)
        self._rebuild(target)
        self._refresh()

    def _exp_block(self, eid: str) -> RenderableType:
        data = self._exp[eid]
        selected = eid == self._selected
        newest = bool(self._exp_order) and self._exp_order[-1] == eid
        expanded = eid in self._expanded
        show_hint = selected or (self._selected is None and newest)

        if data["kind"] == "compact":
            return self._compact_block(data, selected, expanded, show_hint)

        if data["kind"] == "subagent":
            n = len(data.get("steps") or [])
            summary = Text(f"{n} step{'' if n == 1 else 's'}", style="dim")
            if data.get("duration") is not None:
                summary.append(f" · {_fmt_duration(data['duration'])}", style="faint")
        else:
            src = data.get("summary")
            summary = src.copy() if isinstance(src, Text) else Text("done", style="dim")
        if show_hint:
            summary.append("  ")
            summary.append("▾" if expanded else "▸", style="cyan2")
            summary.append(" [^O]", style="cyan2")
        if selected:
            summary.append(" ◀", style="bold cyan")

        row = self._tool_row(
            data["name"] if data["kind"] == "tool" else "subagent_",
            data.get("arg"),
            summary,
            status=data.get("status", "ok"),
            selected=selected,
        )
        if not expanded:
            return row
        if data["kind"] == "subagent":
            return Group(row, self._subagent_nested(data))
        return Group(row, self._body_block(data.get("body", "")))

    def _compact_block(
        self, data: dict, selected: bool, expanded: bool, show_hint: bool
    ) -> RenderableType:
        line = Text()
        line.append("[SYS ] ", style="tag.sys")
        line.append("⟲ ", style="faint")
        line.append(data.get("note", "context compacted"), style="faint")
        if show_hint:
            line.append("  ")
            line.append("▾" if expanded else "▸", style="cyan2")
            line.append(" [^O] summary", style="cyan2")
        if selected:
            line.append(" ◀", style="bold cyan")
            line.stylize(f"on {PALETTE['raised']}")
        if not expanded:
            return line
        return Group(line, self._body_block(data.get("body", ""), style="dim"))

    def _body_block(self, raw: str, style: str = "dim") -> RenderableType:
        """Indented, gutter-prefixed preview of a result body (truncated)."""
        lines = (raw or "").splitlines() or ["(no output)"]
        shown = lines[:_MAX_BODY_LINES]
        text = Text()
        for ln in shown:
            text.append("│ ", style="border2")
            text.append(_shorten(ln, 200) + "\n", style=style)
        hidden = len(lines) - len(shown)
        if hidden > 0:
            text.append("│ ", style="border2")
            text.append(f"… (+{hidden} more lines)\n", style="faint")
        return Padding(text, (0, 0, 0, 7))

    # ── subagent activity ─────────────────────────────────────────────────
    def _finish_subagent(self, call_id: str, arg, result, duration=None) -> None:
        meta = getattr(result, "metadata", {}) or {}
        self._register_exp(
            str(call_id),
            {
                "kind": "subagent",
                "name": "subagent_",
                "arg": arg,
                "status": "ok" if result.success else "fail",
                "steps": meta.get("subagent_steps") or [],
                "final": meta.get("subagent_final") or "",
                "duration": duration,
            },
            replace_idx=self._running.pop(call_id, None),
        )
        self._running_calls.pop(call_id, None)

    def _subagent_nested(self, data: dict) -> RenderableType:
        steps = data.get("steps", [])
        text = Text()
        if not steps:
            text.append("│ ", style="border2")
            text.append("(no tool activity)\n", style="dim")
        for s in steps:
            nm = s.get("name", "") or ""
            label = _TOOL_LABEL.get(nm, nm[:6].upper() if nm else "?")
            text.append("│ ", style="border2")
            text.append(f"{label:<6} ", style="dim")
            arg = s.get("arg", "")
            if arg:
                text.append(_shorten(arg, 40), style="faint")
                text.append("  ")
            summ = s.get("summary", "")
            if summ:
                text.append(summ, style="dim")
            text.append("\n")
        final = data.get("final", "")
        if final:
            text.append("└⟩ ", style="magenta2")
            text.append(_shorten(" ".join(final.split()), 100) + "\n", style="dim")
        return Padding(text, (0, 0, 0, 7))

    # ── content formatting ────────────────────────────────────────────────
    def _primary_arg(self, arguments) -> Text | None:
        """The single most meaningful argument to show on a tool row."""
        if not isinstance(arguments, dict) or not arguments:
            return None
        for key in (
            "path", "file_path", "command", "query",
            "pattern", "url", "goal", "name", "key", "action",
        ):
            if arguments.get(key):
                val = str(arguments[key])
                break
        else:
            val = str(next(iter(arguments.values())))
        return Text(" ".join(val.split()), style="dim")

    def _diff_counts(self, file_diff) -> tuple[int, int]:
        adds = dels = 0
        for line in file_diff.to_diff().splitlines():
            if line.startswith("+") and not line.startswith("+++"):
                adds += 1
            elif line.startswith("-") and not line.startswith("---"):
                dels += 1
        return adds, dels

    def _result_summary(self, name: str, result, diff=None) -> Text:
        if not result.success:
            msg = (str(result.error or "failed").splitlines() or ["failed"])[0]
            return Text(msg[:40] + ("…" if len(msg) > 40 else ""), style="red")
        if diff is not None:
            adds, dels = self._diff_counts(diff)
            t = Text()
            t.append(f"+{adds}", style="mint")
            t.append(" ")
            t.append(f"-{dels}", style="red")
            return t
        if result.exit_code is not None:
            style = "mint" if result.exit_code == 0 else "red"
            return Text(f"exit {result.exit_code}", style=style)
        meta = getattr(result, "metadata", {}) or {}
        for key in ("lines", "entries", "matches", "results", "count", "replaced_count"):
            if key in meta:
                return Text(f"{meta[key]} {key}", style="dim")
        if name == "todos":
            items = [
                ln for ln in (result.output or "").splitlines()
                if ln.strip() and not ln.strip().lower().startswith("todos")
            ]
            return Text(f"{len(items)} items", style="dim")
        first = (result.output or "").strip().splitlines()
        if first:
            line = first[0]
            return Text(line[:48] + ("…" if len(line) > 48 else ""), style="dim")
        return Text("done", style="dim")

    def _diff_block(self, file_diff) -> RenderableType:
        text = Text()
        for line in file_diff.to_diff().splitlines():
            if line.startswith("+++") or line.startswith("---"):
                continue  # drop file headers — the tool row already names the file
            if line.startswith("@@"):
                style = "faint"
            elif line.startswith("+"):
                style = "mint"
            elif line.startswith("-"):
                style = "red"
            else:
                style = "dim"
            text.append("│ ", style="border2")
            text.append(line.rstrip("\n") + "\n", style=style)
        if not len(text):
            return Text("")
        return Padding(text, (0, 0, 0, 7))

    def _todos_block(self, output: str) -> RenderableType:
        text = Text()
        for ln in (output or "").splitlines():
            stripped = ln.strip()
            if not stripped or stripped.lower().startswith("todos"):
                continue
            content = stripped
            done = False
            if stripped.startswith("[") and "]" in stripped:
                status, content = stripped.split("]", 1)
                done = "x" in status.lower() or "✓" in status
                content = content.strip()
            if done:
                text.append("◆ ", style="mint")
                text.append(content + "\n", style="dim")
            else:
                text.append("◇ ", style="faint")
                text.append(content + "\n", style="ink")
        if not len(text):
            text = Text("(no todos)\n", style="dim")
        return Padding(text, (0, 0, 0, 7))

    def _error_block(self, error: str, details: dict | None) -> RenderableType:
        body = Text()
        lines = str(error).splitlines() or [str(error)]
        for i, line in enumerate(lines):
            body.append(line, style="red")
            if i < len(lines) - 1:
                body.append("\n")
        if details:
            body.append("\n")
            body.append(str(details), style="dim")
        return Panel(
            body,
            box=box.SQUARE,
            border_style="red",
            style=f"on {PALETTE['card']}",
            title=Text("✕ ERROR", style="bold red"),
            title_align="left",
            padding=(0, 2),
        )

    def _update_ctx(self, usage: dict | None) -> None:
        if isinstance(usage, dict):
            total = usage.get("total_tokens")
            if total is None:
                total = (usage.get("prompt_tokens") or 0) + (
                    usage.get("completion_tokens") or 0
                )
            if total:
                self._ctx_used = total

    # ── chrome (header / footer) ──────────────────────────────────────────
    def _short_cwd(self) -> str:
        import os

        p = self._cwd or ""
        if not p:
            return ""
        home = os.path.expanduser("~")
        if home and p.lower().startswith(home.lower()):
            p = "~" + p[len(home):]
        return p.replace("\\", "/")

    def _ctx_label(self) -> str:
        def k(n: int) -> str:
            return f"{n // 1000}K" if n >= 1000 else str(n)

        if self._ctx_total:
            return f"{k(self._ctx_used)}/{k(self._ctx_total)}"
        return k(self._ctx_used)

    def _header(self) -> RenderableType:
        left = Text()
        left.append("▣ ", style="cyan")
        left.append("OPENDEV", style="bold ink")
        if self._session_id:
            left.append("  ", style="")
            left.append(f"SES {self._short_session()}", style="faint")
        if self._model:
            left.append("  ·  ", style="faint")
            left.append(self._model, style="dim")
        cwd = self._short_cwd()
        if cwd:
            left.append("  ·  ", style="faint")
            left.append(cwd, style="faint")

        right = Text()
        if self._busy:
            pulse = (self._tick // 5) % 2 == 0
            right.append("● " if pulse else "○ ", style="yellow2")
            right.append("RUNNING", style="yellow2")
        else:
            right.append("● ", style="cyan")
            right.append("READY", style="cyan2")
        if self._mcp_total:
            ok = self._mcp_connected == self._mcp_total
            dot = "mint" if ok else ("yellow2" if self._mcp_connected else "red")
            right.append("   ", style="")
            right.append("● ", style=dot)
            right.append(f"MCP {self._mcp_connected}/{self._mcp_total}", style="dim")
        if self._ctx_total:
            pct = min(1.0, self._ctx_used / self._ctx_total)
            filled = int(pct * 10)
            right.append("   CTX ", style="faint")
            right.append("▰" * filled, style="cyan")
            right.append("▱" * (10 - filled), style="border2")
            right.append(f" {int(pct * 100)}%", style="dim")

        grid = Table.grid(expand=True, padding=(0, 1))
        grid.add_column(justify="left", ratio=1, no_wrap=True, overflow="ellipsis")
        grid.add_column(justify="right", no_wrap=True)
        grid.add_row(left, right)
        return Group(grid, Rule(style="border", characters="─"))

    def _slash_matches(self) -> list[str]:
        """Slash commands matching the current input prefix (autocomplete hint)."""
        buf = self._input_buffer
        if not buf.startswith("/"):
            return []
        prefix = buf.split()[0] if buf.split() else buf
        return [c for c, _ in self._COMMANDS if c.split()[0].startswith(prefix)]

    def _footer(self) -> RenderableType:
        label = Rule(
            title=Text("USER COMMAND", style="label"),
            align="left",
            characters="─",
            style="border",
        )

        prompt = Text()
        prompt.append("❯ ", style="bold cyan")
        # The cursor exists only while the user is actually typing ("focus" in
        # a terminal): it blinks when the agent is idle and stays steady while
        # a run is in progress. The empty placeholder shows no cursor at all.
        blink_on = (self._tick // 8) % 2 == 0
        if self._input_buffer:
            prompt.append(self._input_buffer, style="ink")
            if self._busy or blink_on:
                prompt.append("▊", style="cyan")
        elif self._busy:
            prompt.append("executing… ", style="dim")
            prompt.append("type to queue the next instruction", style="faint")
        else:
            prompt.append("type an instruction, or / for commands", style="faint")
        editor = Panel(
            prompt,
            box=box.SQUARE,
            border_style="border",
            style=f"on {PALETTE['raised']}",
            padding=(0, 1),
        )

        left = Text()
        matches = self._slash_matches()
        if matches:
            for m in matches[:5]:
                left.append(m.split()[0], style="cyan2")
                left.append("  ")
            if len(matches) > 5:
                left.append(f"+{len(matches) - 5}", style="faint")
        elif self._busy:
            left.append("[^C] INTERRUPT", style="faint")
            left.append("   [ENTER] QUEUE", style="faint")
            if self._exp_order:
                left.append("   [TAB·^O] INSPECT", style="faint")
        else:
            left.append("[ENTER] EXECUTE", style="faint")
            left.append("   [/] COMMANDS", style="faint")
            if self._exp_order:
                left.append("   [TAB·^O] INSPECT", style="faint")
            else:
                left.append("   [↑↓·PGUP] SCROLL", style="faint")
            left.append("   [^C][^C] QUIT", style="faint")

        right = Text()
        if self._notice:
            right.append("▲ ", style="yellow2")
            right.append(self._notice, style="yellow2")
        elif self._scroll_offset > 0:
            right.append("▲ SCROLLBACK · [PGDN] LIVE", style="yellow2")
        else:
            if self._approval:
                right.append(self._approval.upper(), style="dim")
                right.append(" · ", style="faint")
            right.append(self._ctx_label(), style="dim")
            right.append(" · UTF-8", style="faint")

        status = Table.grid(expand=True, padding=(0, 1))
        status.add_column(justify="left", ratio=1, no_wrap=True, overflow="ellipsis")
        status.add_column(justify="right", no_wrap=True)
        status.add_row(left, right)
        return Group(label, editor, status)

    def _compose(self) -> RenderableType:
        self._tick += 1
        layout = Layout()
        layout.split_column(
            Layout(self._header(), name="header", size=2),
            Layout(name="body", ratio=1),
            Layout(self._footer(), name="footer", size=5),
        )
        layout["body"].update(self._scroll)
        return layout

    # ── feature surfaces (approval, MCP, panels) ─────────────────────────────
    def _approval_panel(
        self, label: str, diff_lines: list[str] | None, decision: bool | None
    ) -> Panel:
        body = Text()
        body.append("AUTHORIZE ⟩ ", style="dim")
        body.append(label, style="bold ink")
        body.append("\n")
        if diff_lines:
            body.append("\n")
            for ln in diff_lines:
                if ln.startswith("---") or ln.startswith("+++") or ln.startswith("@@"):
                    style = "dim"
                elif ln.startswith("+"):
                    style = "mint"
                elif ln.startswith("-"):
                    style = "red"
                else:
                    style = "dim"
                body.append(ln + "\n", style=style)
        body.append("\n")

        allow_chip = f"bold {PALETTE['bg']} on {PALETTE['yellow']}"
        deny_chip = f"bold {PALETTE['bg']} on {PALETTE['red']}"
        if decision is None:
            body.append("[A]", style=allow_chip)
            body.append(" ALLOW ONCE", style="yellow")
            body.append("      ")
            body.append("[D]", style=deny_chip)
            body.append(" DENY", style="red")
        elif decision:
            body.append("[A] ALLOW ONCE ✓", style=f"bold {PALETTE['bg']} on {PALETTE['mint']}")
            body.append("      ")
            body.append("[D] DENY", style="faint")
        else:
            body.append("[A] ALLOW ONCE", style="faint")
            body.append("      ")
            body.append("[D] DENY ✓", style=deny_chip)

        if decision is None:
            title, border = Text("▲ APPROVAL REQUIRED", style="bold yellow"), "yellow"
        elif decision:
            title, border = Text("✔ APPROVAL · ALLOWED", style="bold mint"), "mint"
        else:
            title, border = Text("✕ APPROVAL · DENIED", style="bold red"), "red"
        return Panel(
            body,
            box=box.SQUARE,
            border_style=border,
            style=f"on {PALETTE['card']}",
            title=title,
            title_align="left",
            padding=(1, 2),
        )

    def show_approval(self, label: str, diff_lines: list[str] | None = None) -> None:
        idx = self._add(self._approval_panel(label, diff_lines, None))
        self._approval_meta = {"idx": idx, "label": label, "diff": diff_lines}
        self._refresh()

    def resolve_approval(self, allowed: bool) -> None:
        """Rewrite the pending approval card to show the user's decision."""
        meta, self._approval_meta = self._approval_meta, None
        if not meta:
            return
        idx = meta["idx"]
        if 0 <= idx < len(self._blocks):
            self._blocks[idx] = self._approval_panel(
                meta["label"], meta["diff"], allowed
            )
        self._refresh()

    def show_mcp_badge(self, connected: int, total: int) -> None:
        """One-line transcript note of MCP connectivity at startup."""
        if not total:
            return
        ok = connected == total
        dot = "mint" if ok else ("yellow2" if connected else "red")
        self._add(
            Text.assemble(
                ("[LINK] ", "tag.sys"),
                ("● ", dot),
                (f"mcp · {connected}/{total} server(s) connected", "dim"),
            )
        )
        self._refresh()

    def show_mcp_servers(self, servers: list[dict[str, Any]]) -> None:
        """Render the /mcp panel: one row per server with status + tool count."""
        if not servers:
            body: RenderableType = Text(
                "No MCP servers configured. Add [mcp_servers.<name>] to "
                ".opendev/config.toml.",
                style="dim",
            )
        else:
            body = Text()
            for i, s in enumerate(servers):
                status = str(s.get("status", "unknown"))
                ok = status == "connected"
                dot = "mint" if ok else "red"
                body.append("● ", style=dot)
                body.append(str(s.get("name", "")), style="ink")
                body.append(f"  {status.upper()}", style="mint" if ok else "red")
                body.append(f"  ·  {s.get('tools', 0)} tools", style="faint")
                if i < len(servers) - 1:
                    body.append("\n")
        self._emit_panel(body, "MCP SERVERS")

    def show_model_picker(self, models: list[str], current: str) -> None:
        """Numbered model list — the next submitted number selects one."""
        body = Text()
        for i, m in enumerate(models):
            body.append(f" {i + 1:>2} ", style="bold cyan2")
            if m == current:
                body.append("● ", style="cyan")
                body.append(m, style="bold ink")
                body.append("  (current)", style="faint")
            else:
                body.append("  ")
                body.append(m, style="ink")
            body.append("\n")
        body.append("\n")
        body.append(
            "type a number + [ENTER] to select · empty [ENTER] to cancel "
            "· or /model <name> for any other id",
            style="faint",
        )
        self._emit_panel(body, "SELECT MODEL")

    def show_system(self, message: str) -> None:
        """A [SYS] line in the transcript — feedback for slash commands."""
        line = Text.assemble(("[SYS ] ", "tag.sys"), (message, "dim"))
        if self._is_tty:
            self._add(line)
            self._refresh()
        else:
            self.console.print(line)

    def show_config(self, pairs: list[tuple[str, str]]) -> None:
        grid = Table.grid(expand=False, padding=(0, 4))
        grid.add_column(justify="left", no_wrap=True)
        grid.add_column(justify="left", no_wrap=True)
        for key, value in pairs:
            grid.add_row(Text(key, style="dim"), Text(value, style="cyan2"))
        self._emit_panel(grid, "ACTIVE CONFIGURATION")

    def _emit_panel(self, body: RenderableType, title: str) -> None:
        panel = Panel(
            body,
            box=box.SQUARE,
            border_style="border",
            style=f"on {PALETTE['card']}",
            title=Text(f":: {title.upper()}", style="cyan"),
            title_align="left",
            padding=(1, 2),
        )
        if self._is_tty:
            self._add(panel)
            self._refresh()
        else:
            self.console.print(panel)

    # Only advertise commands that are actually wired.
    _COMMANDS = [
        ("/help", "show this help"),
        ("/tools", "list available tools"),
        ("/mcp", "show MCP server status"),
        ("/clear", "clear the conversation"),
        ("/compact", "summarize & shrink the context now"),
        ("/context", "show message count in context"),
        ("/stats", "show token usage & turns"),
        ("/model [name]", "switch the model (no arg: pick from a list)"),
        ("/approval <mode>", "on-request | auto | auto-edit | never | yolo"),
        ("/config", "show current config"),
        ("/save", "save the current session"),
        ("/sessions", "list saved sessions"),
        ("/resume <id>", "resume a saved session"),
        ("/checkpoint [name]", "snapshot the conversation"),
        ("/checkpoints", "list checkpoints"),
        ("/restore <id>", "restore a checkpoint (conversation only)"),
        ("/exit", "quit"),
    ]

    def show_help(self) -> None:
        body = Text()
        for i, (cmd, desc) in enumerate(self._COMMANDS):
            body.append(cmd, style="cyan2")
            body.append(" " * max(2, 20 - len(cmd)), style="")
            body.append(desc, style="dim")
            if i < len(self._COMMANDS) - 1:
                body.append("\n")
        body.append("\n\n")
        body.append("keys: ", style="faint")
        body.append("[TAB]", style="cyan2")
        body.append(" select a result · ", style="faint")
        body.append("[^O]", style="cyan2")
        body.append(" expand/collapse it · ", style="faint")
        body.append("[↑↓·PGUP/PGDN]", style="cyan2")
        body.append(" scroll", style="faint")
        self._emit_panel(body, "COMMANDS")

    def show_tools(self, tools: list) -> None:
        if not tools:
            self._emit_panel(Text("No tools registered.", style="dim"), "TOOLS")
            return
        body = Text()
        ordered = sorted(tools, key=lambda t: t.name)
        for i, tool in enumerate(ordered):
            desc = (getattr(tool, "description", "") or "").split("\n")[0][:70]
            body.append("▪ ", style="cyan2")
            body.append(tool.name, style="ink")
            body.append(f"  {desc}", style="dim")
            if i < len(ordered) - 1:
                body.append("\n")
        self._emit_panel(body, f"TOOLS · {len(tools)}")

    def show_saved(self, items: list, title: str) -> None:
        if not items:
            self._emit_panel(Text(f"No {title}.", style="dim"), title)
            return
        body = Text()
        for i, it in enumerate(items):
            body.append("▪ ", style="cyan2")
            body.append(str(it.get("id", "")), style="ink")
            body.append(
                f"  TURNS {it.get('turn_count', 0)} · {it.get('updated_at', '')}",
                style="dim",
            )
            if i < len(items) - 1:
                body.append("\n")
        self._emit_panel(body, title)

    def show_stats(self, turns: int, usage) -> None:
        grid = Table.grid(expand=False, padding=(0, 4))
        grid.add_column(justify="left", no_wrap=True)
        grid.add_column(justify="right", no_wrap=True)

        def kv(key: str, value: str) -> None:
            grid.add_row(Text(key, style="dim"), Text(value, style="cyan2"))

        kv("TURNS", str(turns))
        if usage is not None:
            kv("TOKENS_TOTAL", f"{getattr(usage, 'total_tokens', 0):,}")
            kv("PROMPT", f"{getattr(usage, 'prompt_tokens', 0):,}")
            kv("COMPLETION", f"{getattr(usage, 'completion_tokens', 0):,}")
        else:
            kv("TOKENS", "n/a")
        self._emit_panel(grid, "SESSION STATS")

    def _subagent_marker(self, display_name: str) -> Text:
        return Text.assemble(
            ("◈ ", "magenta2"),
            ("SUBAGENT ⟩ ", "dim"),
            (display_name, "magenta"),
            ("  · isolated context", "faint"),
        )

    def show_subagent(self, name: str) -> None:
        self._add(self._subagent_marker(name))
        self._refresh()

    def show_queued(self, message: str) -> None:
        """Note a message the user submitted while the agent was still working."""
        line = Text.assemble(
            ("[QUEUE] ", "tag.warn"),
            (_shorten(" ".join(message.split()), 80), "dim"),
        )
        if self._is_tty:
            self._add(line)
            self._refresh()
        else:
            self.console.print(line)

    def show_compaction(self, note: str, summary: str | None = None) -> None:
        """Compaction note; with a summary it becomes an expandable block."""
        if summary:
            self._compact_seq += 1
            self._register_exp(
                f"compact-{self._compact_seq}",
                {"kind": "compact", "note": note, "body": summary[:_MAX_BODY_CHARS]},
                replace_idx=None,
            )
        else:
            self._add(Text.assemble(("[SYS ] ", "tag.sys"), ("⟲ ", "faint"), (note, "faint")))
        self._refresh()

    def show_loop(self, message: str) -> None:
        self._add(
            Panel(
                Text.assemble(("[LOOP] ", "tag.warn"), (message, "yellow2")),
                box=box.SQUARE,
                border_style="yellow2",
                style=f"on {PALETTE['card']}",
                padding=(0, 1),
            )
        )
        self._refresh()

    # ── legacy streaming API (kept for compatibility) ──────────────────────
    def begin_assistant(self) -> None:
        if not self._is_tty:
            self.console.print()

    def end_assistant(self) -> None:
        if not self._is_tty:
            self.console.print()

    def stream_assistant_delta(self, content: str) -> None:
        if not self._is_tty:
            self.console.print(content, end="", markup=False)
        else:
            self._append_assistant(content)
            self._refresh()
