from __future__ import annotations
from enum import Enum
from typing import Any
from pathlib import Path
from pydantic import BaseModel, Field
from pydantic import model_validator
import os


class ApprovalPolicy(str, Enum):
    ON_REQUEST = "on-request"
    ON_FAILURE = "on-failure"
    AUTO = "auto"
    AUTO_EDIT = "auto-edit"
    NEVER = "never"
    YOLO = "yolo"


class HookTrigger(str, Enum):
    BEFORE_AGENT = "before_agent"
    AFTER_AGENT = "after_agent"
    BEFORE_TOOL = "before_tool"
    AFTER_TOOL = "after_tool"
    ON_ERROR = "on_error"


class HookConfig(BaseModel):
    name: str
    trigger: HookTrigger
    command: str | None = None  # e.g. "python3 scripts/lint.py"
    script: str | None = None  # inline shell script body
    timeout_sec: float = 30
    enabled: bool = True

    @model_validator(mode="after")
    def validate_hook(self) -> HookConfig:
        if not self.command and not self.script:
            raise ValueError("Hook must have either 'command' or 'script'")
        return self


class ModelConfig(BaseModel):
    # Resolved at construction time (after .env is loaded), not at import.
    name: str = Field(default_factory=lambda: os.getenv("MODEL_NAME", ""))
    temperature: float = Field(default=1.0, ge=0.0, le=2.0)
    context_window: int = Field(default=256_000, gt=0)


class ShellEnvironmentPolicy(BaseModel):
    """Controls which environment variables shell commands inherit.

    By default, variables matching credential-shaped patterns (keys, tokens,
    secrets) are stripped before a command runs so the agent never leaks them
    to subprocesses.
    """

    ignore_default_excludes: bool = False
    exclude_patterns: list[str] = Field(
        default_factory=lambda: ["*KEY*", "*TOKEN*", "*SECRET*", "*PASSWORD*"]
    )
    set_vars: dict[str, str] = Field(default_factory=dict)


class MCPServerConfig(BaseModel):
    enabled: bool
    startup_time: float = 10

    command: str | None = None
    args: list[str] = Field(default_factory=list)
    env: dict[str, str] = Field(default_factory=dict)
    cwd: Path | None = None

    url: str | None = None

    @model_validator(mode="after")
    def validate_transport(self) -> MCPServerConfig:
        has_command = self.command is not None
        has_url = self.url is not None

        if not has_command and not has_url:
            raise ValueError(
                "MCP server must have either a command (stdio) or a URL (https/sse)"
            )

        if has_command and has_url:
            raise ValueError("MCP Server cannot have both a command and a URL")

        return self


class Config(BaseModel):
    model: ModelConfig = Field(default_factory=ModelConfig)
    cwd: Path = Field(default_factory=Path.cwd)
    shell_environment: ShellEnvironmentPolicy = Field(
        default_factory=ShellEnvironmentPolicy
    )
    mcp_servers: dict[str, MCPServerConfig] = Field(default_factory=dict)
    approval_policy: ApprovalPolicy = Field(default=ApprovalPolicy.ON_REQUEST)
    hooks_enabled: bool = False
    hooks: list[HookConfig] = Field(default_factory=list)
    max_turns: int = Field(default=50, gt=0)
    max_tool_output: int = Field(default=50_000, gt=0)
    allowed_tools: list[str] | None = Field(
        None,
        description="If set, only these tools will be available to the agent",
    )

    developer_instructions: str | None = None
    user_instructions: str | None = None

    debug: bool = False

    @property
    def api_key(self) -> str | None:
        return os.environ.get("API_KEY")

    @property
    def base_url(self) -> str | None:
        return os.environ.get("BASE_URL")

    @property
    def model_name(self) -> str:
        return self.model.name

    @model_name.setter
    def model_name(self, value: str) -> None:
        self.model.name = value

    @property
    def temperature(self) -> float:
        return self.model.temperature

    @temperature.setter
    def temperature(self, value: float) -> None:
        self.model.temperature = value

    @property
    def context_window(self) -> int:
        return self.model.context_window

    @context_window.setter
    def context_window(self, value: int) -> None:
        self.model.context_window = value

    def validate(self) -> list[str]:
        errors: list[str] = []

        if not self.api_key:
            errors.append("API_KEY environment variable is not set")
        if not self.base_url:
            errors.append("BASE_URL environment variable is not set")
        if not self.model_name:
            errors.append("MODEL_NAME environment variable is not set")
        if not self.cwd.exists():
            errors.append(f"Working directory does not exist: {self.cwd}")
        if not self.cwd.is_dir():
            errors.append(f"Working directory is not a directory: {self.cwd}")
        if not self.cwd.is_absolute():
            errors.append(f"Working directory is not absolute: {self.cwd}")

        return errors

    def to_dict(self) -> dict[str, Any]:
        return self.model_dump(mode="json")
