import asyncio
import fnmatch
import os
import signal
import sys

from pydantic import BaseModel, Field

from safety.commands import find_dangerous_pattern
from tools.base import Tool, ToolInvocation, ToolKind, ToolResult
from utils.paths import resolve_path

# Cap raw output before tokenization to avoid pathological cost on huge dumps.
MAX_OUTPUT_BYTES = 100 * 1024


class ShellParams(BaseModel):
    command: str = Field(..., description="The shell command to execute.")
    timeout: int = Field(
        120,
        ge=1,
        le=600,
        description="Maximum seconds to allow the command to run. Defaults to 120.",
    )
    cwd: str | None = Field(
        None,
        description="Working directory for the command (relative to the agent cwd or absolute). "
        "Defaults to the agent working directory.",
    )


class ShellTool(Tool):
    name = "shell"
    description = (
        "Execute a shell command and return its combined stdout/stderr and exit code. "
        "Use this for running system commands, scripts, and CLI tools. Commands run with "
        f"a default {120}s timeout. Destructive commands are blocked."
    )
    kind = ToolKind.SHELL
    schema = ShellParams

    async def execute(self, invocation: ToolInvocation) -> ToolResult:
        params = ShellParams(**invocation.params)
        command = params.command.strip()

        if not command:
            return ToolResult.error_result("Empty command.")

        blocked = find_dangerous_pattern(command)
        if blocked:
            return ToolResult.error_result(
                f"Refused to run a potentially destructive command (matched '{blocked}').",
                metadata={"blocked": True, "pattern": blocked},
            )

        # Resolve working directory.
        if params.cwd:
            run_cwd = resolve_path(invocation.cwd, params.cwd)
        else:
            run_cwd = invocation.cwd
        if not run_cwd.exists() or not run_cwd.is_dir():
            return ToolResult.error_result(
                f"Working directory does not exist: {run_cwd}"
            )

        if sys.platform == "win32":
            shell_cmd = ["cmd.exe", "/c", command]
            popen_kwargs = {}
        else:
            shell_cmd = ["/bin/bash", "-c", command]
            popen_kwargs = {"start_new_session": True}

        try:
            process = await asyncio.create_subprocess_exec(
                *shell_cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=str(run_cwd),
                env=self._build_environment(),
                **popen_kwargs,
            )
        except Exception as e:
            return ToolResult.error_result(f"Failed to start command: {e}")

        try:
            stdout_b, stderr_b = await asyncio.wait_for(
                process.communicate(), timeout=params.timeout
            )
        except asyncio.TimeoutError:
            self._kill(process)
            # Reap the process inside the loop so its transport closes cleanly
            # (avoids noisy ResourceWarnings on the Windows proactor loop).
            try:
                await asyncio.wait_for(process.wait(), timeout=5)
            except (asyncio.TimeoutError, ProcessLookupError):
                pass
            return ToolResult.error_result(
                f"Command timed out after {params.timeout}s.",
                metadata={"timed_out": True, "timeout": params.timeout},
            )

        stdout = stdout_b.decode("utf-8", errors="replace")
        stderr = stderr_b.decode("utf-8", errors="replace")
        exit_code = process.returncode

        output = stdout
        if stderr.strip():
            output = f"{output}\n--- stderr ---\n{stderr}" if output else stderr

        truncated = False
        if len(output) > MAX_OUTPUT_BYTES:
            output = output[:MAX_OUTPUT_BYTES] + "\n... [output truncated]"
            truncated = True

        if not output.strip():
            output = f"(no output, exit code {exit_code})"

        return ToolResult(
            success=exit_code == 0,
            output=output,
            error=None if exit_code == 0 else f"Command exited with code {exit_code}",
            truncated=truncated,
            exit_code=exit_code,
            metadata={"command": command},
        )

    def _build_environment(self) -> dict[str, str]:
        """Build the subprocess environment, stripping credential-shaped vars.

        Driven by config.shell_environment so the agent never leaks API keys,
        tokens, or secrets to commands it runs.
        """
        env = os.environ.copy()
        policy = self.config.shell_environment

        if not policy.ignore_default_excludes:
            for pattern in policy.exclude_patterns:
                for key in [
                    k for k in env if fnmatch.fnmatch(k.upper(), pattern.upper())
                ]:
                    del env[key]

        if policy.set_vars:
            env.update(policy.set_vars)

        return env

    def _kill(self, process: asyncio.subprocess.Process) -> None:
        try:
            if sys.platform == "win32":
                process.kill()
            else:
                os.killpg(os.getpgid(process.pid), signal.SIGKILL)
        except (ProcessLookupError, PermissionError, OSError):
            try:
                process.kill()
            except Exception:
                pass
