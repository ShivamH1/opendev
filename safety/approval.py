"""Approval gate for mutating tool calls.

A policy engine decides, per mutating tool invocation, whether to auto-approve,
reject outright, or ask the user. "Ask" is delegated to a confirmation callback
(the TUI in interactive mode). Dangerous-command detection reuses
``safety.commands``.
"""

from __future__ import annotations
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Awaitable, Callable

from config.config import ApprovalPolicy
from safety.commands import is_dangerous_command, is_safe_command
from tools.base import ToolConfirmation


class ApprovalDecision(str, Enum):
    APPROVED = "approved"
    REJECTED = "rejected"
    NEEDS_CONFIRMATION = "needs_confirmation"


@dataclass
class ApprovalContext:
    tool_name: str
    params: dict[str, Any]
    is_mutating: bool
    affected_paths: list[Path] = field(default_factory=list)
    command: str | None = None
    is_dangerous: bool = False


# An async callback: given a ToolConfirmation, return True to allow.
ConfirmationCallback = Callable[[ToolConfirmation], Awaitable[bool]]


class ApprovalManager:
    def __init__(
        self,
        approval_policy: ApprovalPolicy,
        cwd: Path,
        confirmation_callback: ConfirmationCallback | None = None,
    ) -> None:
        self.approval_policy = approval_policy
        self.cwd = cwd
        self.confirmation_callback = confirmation_callback

    def _assess_command_safety(self, command: str) -> ApprovalDecision:
        if self.approval_policy == ApprovalPolicy.YOLO:
            return ApprovalDecision.APPROVED

        if is_dangerous_command(command):
            return ApprovalDecision.REJECTED

        if self.approval_policy == ApprovalPolicy.NEVER:
            if is_safe_command(command):
                return ApprovalDecision.APPROVED
            return ApprovalDecision.REJECTED

        if self.approval_policy in {ApprovalPolicy.AUTO, ApprovalPolicy.ON_FAILURE}:
            return ApprovalDecision.APPROVED

        if self.approval_policy == ApprovalPolicy.AUTO_EDIT:
            if is_safe_command(command):
                return ApprovalDecision.APPROVED
            return ApprovalDecision.NEEDS_CONFIRMATION

        if is_safe_command(command):
            return ApprovalDecision.APPROVED

        return ApprovalDecision.NEEDS_CONFIRMATION

    async def check_approval(self, context: ApprovalContext) -> ApprovalDecision:
        if not context.is_mutating:
            return ApprovalDecision.APPROVED

        if self.approval_policy == ApprovalPolicy.YOLO:
            return ApprovalDecision.APPROVED

        needs_confirmation = False

        # Command-bearing tools (shell): a dangerous command is a hard reject; a
        # safe/policy-approved one passes; anything else needs a human.
        # (Fix vs. reference, which dropped this NEEDS_CONFIRMATION and
        # auto-approved unknown commands.)
        if context.command:
            decision = self._assess_command_safety(context.command)
            if decision == ApprovalDecision.REJECTED:
                return ApprovalDecision.REJECTED
            if decision == ApprovalDecision.NEEDS_CONFIRMATION:
                needs_confirmation = True

        # Any write that lands outside the working directory always asks.
        for path in context.affected_paths:
            if not path.is_relative_to(self.cwd):
                needs_confirmation = True

        if needs_confirmation:
            return ApprovalDecision.NEEDS_CONFIRMATION

        return ApprovalDecision.APPROVED

    async def request_confirmation(self, confirmation: ToolConfirmation) -> bool:
        if self.confirmation_callback is not None:
            return await self.confirmation_callback(confirmation)
        # No interactive UI wired (headless/CI): allow, mirroring the reference.
        return True
