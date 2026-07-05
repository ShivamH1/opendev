from __future__ import annotations
from dataclasses import dataclass
from datetime import datetime
import json
import os
from typing import Any
from client.response import TokenUsage
from config.loader import get_data_dir


@dataclass
class SessionSnapshot:
    """A serializable snapshot of a conversation's state (no filesystem state)."""

    session_id: str
    created_at: datetime
    updated_at: datetime
    turn_count: int
    messages: list[dict[str, Any]]
    total_usage: TokenUsage

    def to_dict(self) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
            "turn_count": self.turn_count,
            "messages": self.messages,
            "total_usage": self.total_usage.__dict__,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SessionSnapshot:
        return cls(
            session_id=data["session_id"],
            created_at=datetime.fromisoformat(data["created_at"]),
            updated_at=datetime.fromisoformat(data["updated_at"]),
            turn_count=data["turn_count"],
            messages=data["messages"],
            total_usage=TokenUsage(**data["total_usage"]),
        )


class PersistenceManager:
    """Saves/loads conversation snapshots (sessions and checkpoints) as JSON."""

    def __init__(self) -> None:
        self.data_dir = get_data_dir()
        self.sessions_dir = self.data_dir / "sessions"
        self.checkpoints_dir = self.data_dir / "checkpoints"
        self.sessions_dir.mkdir(parents=True, exist_ok=True)
        self.checkpoints_dir.mkdir(parents=True, exist_ok=True)
        # Best-effort restrictive perms (no-op on platforms without POSIX modes).
        try:
            os.chmod(self.sessions_dir, 0o700)
            os.chmod(self.checkpoints_dir, 0o700)
        except OSError:
            pass

    def _write(self, path, snapshot: SessionSnapshot) -> None:
        with open(path, "w", encoding="utf-8") as fp:
            json.dump(snapshot.to_dict(), fp, indent=2)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass

    def _read(self, path) -> SessionSnapshot | None:
        if not path.exists():
            return None
        with open(path, "r", encoding="utf-8") as fp:
            return SessionSnapshot.from_dict(json.load(fp))

    def save_session(self, snapshot: SessionSnapshot) -> None:
        self._write(self.sessions_dir / f"{snapshot.session_id}.json", snapshot)

    def load_session(self, session_id: str) -> SessionSnapshot | None:
        return self._read(self.sessions_dir / f"{session_id}.json")

    def list_sessions(self) -> list[dict[str, Any]]:
        return self._list(self.sessions_dir)

    def save_checkpoint(self, snapshot: SessionSnapshot, name: str | None = None) -> str:
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        suffix = f"_{name}" if name else ""
        checkpoint_id = f"{snapshot.session_id}_{timestamp}{suffix}"
        self._write(self.checkpoints_dir / f"{checkpoint_id}.json", snapshot)
        return checkpoint_id

    def load_checkpoint(self, checkpoint_id: str) -> SessionSnapshot | None:
        return self._read(self.checkpoints_dir / f"{checkpoint_id}.json")

    def list_checkpoints(self) -> list[dict[str, Any]]:
        return self._list(self.checkpoints_dir)

    def _list(self, directory) -> list[dict[str, Any]]:
        items = []
        for file_path in directory.glob("*.json"):
            try:
                with open(file_path, "r", encoding="utf-8") as fp:
                    data = json.load(fp)
            except (OSError, json.JSONDecodeError):
                continue
            items.append(
                {
                    "id": file_path.stem,
                    "session_id": data.get("session_id", ""),
                    "created_at": data.get("created_at", ""),
                    "updated_at": data.get("updated_at", ""),
                    "turn_count": data.get("turn_count", 0),
                }
            )
        items.sort(key=lambda x: x["updated_at"], reverse=True)
        return items
