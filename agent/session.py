from datetime import datetime
import uuid
from config.config import Config
from client.llm_client import LLMClient
from context.manager import ContextManager
from tools.registry import create_default_registry
from client.response import TokenUsage


class Session:
    def __init__(self, config: Config):
        self.config = config
        self.client = LLMClient(config)
        self.context_manager = ContextManager(config)
        self.tool_registry = create_default_registry(config)
        self._total_usage: TokenUsage | None = None
        self.session_id: str = str(uuid.uuid4())
        self.created_at: datetime = datetime.now()
        self.updated_at: datetime = datetime.now()

        self._turn_count: int = 0

    def increment_count(self) -> int:
        self._turn_count += 1
        self.updated_at = datetime.now()
        return self._turn_count
