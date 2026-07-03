from tools.mcp.mcp_manager import MCPManager
from tools.discovery import ToolDiscoveryManager
from datetime import datetime
import uuid
from config.config import Config
from client.llm_client import LLMClient
from context.manager import ContextManager
from context.compaction import ChatCompactor
from context.loop_detector import LoopDetector
from safety.approval import ApprovalManager
from hooks.hook_system import HookSystem
from tools.registry import create_default_registry
from tools.builtin.memory import load_user_memory_text
from client.response import TokenUsage


class Session:
    def __init__(self, config: Config):
        self.config = config

        self.client = LLMClient(config)

        self.tool_registry = create_default_registry(config)

        self.discovery_manager = ToolDiscoveryManager(
            config=config,
            registry=self.tool_registry,
        )

        self.context_manager: ContextManager | None = None

        self.mcp_manager = MCPManager(self.config)

        self.chat_compactor = ChatCompactor(self.client)
        self.loop_detector = LoopDetector()
        self.approval_manager = ApprovalManager(config.approval_policy, config.cwd)
        self.hook_system = HookSystem(config)

        self._total_usage: TokenUsage | None = None
        self.session_id: str = str(uuid.uuid4())
        self.created_at: datetime = datetime.now()
        self.updated_at: datetime = datetime.now()

        self._turn_count: int = 0

    async def initialize(self) -> None:
        await self.mcp_manager.initialize()
        self.mcp_manager.register_tools(self.tool_registry)

        self.discovery_manager.discovery_all()
        self.context_manager = ContextManager(
            config=self.config,
            user_memory=load_user_memory_text(),
            tools=self.tool_registry.get_tools(),
        )

    def increment_count(self) -> int:
        self._turn_count += 1
        self.updated_at = datetime.now()
        return self._turn_count
