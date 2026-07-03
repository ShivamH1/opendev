from config.loader import get_config_dir
import inspect
from tools.base import Tool
import sys
import importlib
import importlib.util
import hashlib
import logging
from typing import Any
from tools.registry import ToolRegistry
from config.config import Config
from pathlib import Path

logger = logging.getLogger(__name__)


class ToolDiscoveryManager:
    def __init__(self, config: Config, registry: ToolRegistry):
        self.config = config
        self.registry = registry

    def _load_modules(self, file_path: Path) -> Any:
        # Namespace by a hash of the absolute path so two files sharing a stem
        # (e.g. a project and a global tool both named tools/foo.py) never
        # clobber each other in sys.modules.
        digest = hashlib.md5(str(file_path.resolve()).encode()).hexdigest()[:8]
        module_name = f"discovered_tool_{file_path.stem}_{digest}"
        spec = importlib.util.spec_from_file_location(module_name, file_path)

        if spec is None or spec.loader is None:
            raise ImportError(f"Could not load the spec from {file_path}")

        module = importlib.util.module_from_spec(spec)
        sys.modules[module_name] = module
        spec.loader.exec_module(module)

        return module

    def _find_tool_classes(self, module: Any) -> list[Tool]:
        tools: list[Tool] = []

        for name in dir(module):
            obj = getattr(module, name)
            if (
                inspect.isclass(obj)
                and issubclass(obj, Tool)
                and obj is not Tool
                and obj.__module__ == module.__name__
            ):
                tools.append(obj)

        return tools

    def _discover_from_tool_dir(self, tool_dir: Path) -> None:
        if not tool_dir.is_dir():
            return

        for py_file in tool_dir.glob("*.py"):
            if py_file.name.startswith("__"):
                continue
            try:
                module = self._load_modules(py_file)
                tool_classes = self._find_tool_classes(module)

                for tool_class in tool_classes:
                    tool = tool_class(self.config)
                    self.registry.register_tool(tool)
            except Exception:
                # Don't let one bad plugin file abort discovery — but make the
                # failure visible instead of silently dropping it.
                logger.warning("Failed to load discovered tool %s", py_file, exc_info=True)

    def discover_from_directory(self, directory: Path) -> None:
        """Discover tools under a project root's ``.opendev/tools`` directory."""
        self._discover_from_tool_dir(directory / ".opendev" / "tools")

    def discovery_all(self) -> None:
        # Project-local tools live under <cwd>/.opendev/tools; global tools live
        # directly under the opendev config dir (which is itself the .opendev
        # equivalent), matching how config.toml and agents are located.
        self.discover_from_directory(self.config.cwd)
        self._discover_from_tool_dir(get_config_dir() / "tools")
