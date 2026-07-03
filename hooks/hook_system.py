"""User-configurable lifecycle hooks.

Hooks are shell commands (or inline scripts) declared in config that fire around
agent and tool lifecycle events. Context is passed to each hook via ``AI_AGENT_*``
environment variables. Hooks are fire-and-forget: they run to completion (with a
timeout) but cannot veto a tool call.
"""

import asyncio
import json
import os
import signal
import sys
import tempfile
from typing import Any

from config.config import Config, HookConfig, HookTrigger
from tools.base import ToolResult

logger = __import__("logging").getLogger(__name__)


class HookSystem:
    def __init__(self, config: Config) -> None:
        self.config = config
        self.hooks: list[HookConfig] = []
        if self.config.hooks_enabled:
            self.hooks = [hook for hook in self.config.hooks if hook.enabled]

    def _has(self, trigger: HookTrigger) -> bool:
        return any(h.trigger == trigger for h in self.hooks)

    async def _run_hook(self, hook: HookConfig, env: dict[str, str]) -> None:
        try:
            if hook.command:
                await self._run_command(hook.command, hook.timeout_sec, env)
            else:
                # Windows shells can't run a bash script directly; use .cmd there.
                suffix = ".cmd" if sys.platform == "win32" else ".sh"
                with tempfile.NamedTemporaryFile(
                    mode="w", suffix=suffix, delete=False
                ) as f:
                    if sys.platform != "win32":
                        f.write("#!/bin/bash\n")
                    f.write(hook.script or "")
                    script_path = f.name
                try:
                    if sys.platform != "win32":
                        os.chmod(script_path, 0o755)
                    await self._run_command(script_path, hook.timeout_sec, env)
                finally:
                    os.unlink(script_path)
        except Exception:
            logger.warning("Hook %r failed", hook.name, exc_info=True)

    async def _run_command(
        self, command: str, timeout: float, env: dict[str, str]
    ) -> None:
        popen_kwargs: dict[str, Any] = {}
        if sys.platform != "win32":
            popen_kwargs["start_new_session"] = True

        process = await asyncio.create_subprocess_shell(
            command,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=self.config.cwd,
            env=env,
            **popen_kwargs,
        )

        try:
            await asyncio.wait_for(process.communicate(), timeout=timeout)
        except asyncio.TimeoutError:
            if sys.platform != "win32":
                try:
                    os.killpg(os.getpgid(process.pid), signal.SIGKILL)
                except (ProcessLookupError, PermissionError, OSError):
                    process.kill()
            else:
                process.kill()
            await process.wait()

    def _build_env(
        self,
        trigger: HookTrigger,
        tool_name: str | None = None,
        user_message: str | None = None,
        error: Exception | None = None,
    ) -> dict[str, str]:
        env = os.environ.copy()
        env["AI_AGENT_TRIGGER"] = trigger.value
        env["AI_AGENT_CWD"] = str(self.config.cwd)

        if tool_name:
            env["AI_AGENT_TOOL_NAME"] = tool_name
        if user_message:
            env["AI_AGENT_USER_MESSAGE"] = user_message
        if error:
            env["AI_AGENT_ERROR"] = str(error)

        return env

    async def _fire(self, trigger: HookTrigger, env: dict[str, str]) -> None:
        for hook in self.hooks:
            if hook.trigger == trigger:
                await self._run_hook(hook, env)

    async def trigger_before_agent(self, user_message: str) -> None:
        if not self._has(HookTrigger.BEFORE_AGENT):
            return
        env = self._build_env(HookTrigger.BEFORE_AGENT, user_message=user_message)
        await self._fire(HookTrigger.BEFORE_AGENT, env)

    async def trigger_after_agent(
        self, user_message: str, agent_response: str | None
    ) -> None:
        if not self._has(HookTrigger.AFTER_AGENT):
            return
        env = self._build_env(HookTrigger.AFTER_AGENT, user_message=user_message)
        env["AI_AGENT_RESPONSE"] = agent_response or ""
        await self._fire(HookTrigger.AFTER_AGENT, env)

    async def trigger_before_tool(
        self, tool_name: str, tool_params: dict[str, Any]
    ) -> None:
        if not self._has(HookTrigger.BEFORE_TOOL):
            return
        env = self._build_env(HookTrigger.BEFORE_TOOL, tool_name=tool_name)
        env["AI_AGENT_TOOL_PARAMS"] = json.dumps(tool_params)
        await self._fire(HookTrigger.BEFORE_TOOL, env)

    async def trigger_after_tool(
        self, tool_name: str, tool_params: dict[str, Any], tool_result: ToolResult
    ) -> None:
        if not self._has(HookTrigger.AFTER_TOOL):
            return
        env = self._build_env(HookTrigger.AFTER_TOOL, tool_name=tool_name)
        env["AI_AGENT_TOOL_PARAMS"] = json.dumps(tool_params)
        env["AI_AGENT_TOOL_RESULT"] = tool_result.output or tool_result.error or ""
        await self._fire(HookTrigger.AFTER_TOOL, env)

    async def trigger_on_error(self, error: Exception) -> None:
        if not self._has(HookTrigger.ON_ERROR):
            return
        env = self._build_env(HookTrigger.ON_ERROR, error=error)
        await self._fire(HookTrigger.ON_ERROR, env)
