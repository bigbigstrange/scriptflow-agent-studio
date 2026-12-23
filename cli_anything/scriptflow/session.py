"""有状态会话与 Undo/Redo 管理器（遵循 CLI-Anything 有状态工作流规范）。"""

from __future__ import annotations

import json
import os
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any
from uuid import uuid4

MAX_HISTORY_DEPTH = 30


@dataclass
class DraftSnapshot:
    title: str
    body: str
    topic: str = ""
    architecture_id: str = "onion_four_layers"
    history_id: str = ""
    style_profile_id: str = "standard_balanced"
    note: str = ""


@dataclass
class SessionState:
    current: DraftSnapshot | None = None
    undo_stack: list[DraftSnapshot] = field(default_factory=list)
    redo_stack: list[DraftSnapshot] = field(default_factory=list)
    active_style: str = "standard_balanced"
    last_batch_job_id: str = ""
    last_hot_news_id: str = ""


def default_session_path() -> Path:
    custom = os.getenv("SCRIPTFLOW_SESSION_PATH", "").strip()
    if custom:
        return Path(custom)
    project_local = Path(__file__).resolve().parents[2] / ".local_data" / "cli_anything_session.json"
    return project_local


class SessionStore:
    """持久化当前编辑会话与改稿撤销/重做栈。"""

    def __init__(self, path: Path | None = None) -> None:
        self.path = Path(path) if path is not None else default_session_path()

    def load(self) -> SessionState:
        if not self.path.is_file():
            return SessionState()
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return SessionState()

        def _snap(data: Any) -> DraftSnapshot | None:
            if not isinstance(data, dict) or not data.get("body"):
                return None
            return DraftSnapshot(
                title=str(data.get("title") or ""),
                body=str(data.get("body") or ""),
                topic=str(data.get("topic") or ""),
                architecture_id=str(data.get("architecture_id") or "onion_four_layers"),
                history_id=str(data.get("history_id") or ""),
                style_profile_id=str(data.get("style_profile_id") or "standard_balanced"),
                note=str(data.get("note") or ""),
            )

        return SessionState(
            current=_snap(raw.get("current")),
            undo_stack=[s for item in (raw.get("undo_stack") or []) if (s := _snap(item)) is not None],
            redo_stack=[s for item in (raw.get("redo_stack") or []) if (s := _snap(item)) is not None],
            active_style=str(raw.get("active_style") or "standard_balanced"),
            last_batch_job_id=str(raw.get("last_batch_job_id") or ""),
            last_hot_news_id=str(raw.get("last_hot_news_id") or ""),
        )

    def save(self, state: SessionState) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(
            {
                "current": asdict(state.current) if state.current else None,
                "undo_stack": [asdict(s) for s in state.undo_stack[-MAX_HISTORY_DEPTH:]],
                "redo_stack": [asdict(s) for s in state.redo_stack[-MAX_HISTORY_DEPTH:]],
                "active_style": state.active_style,
                "last_batch_job_id": state.last_batch_job_id,
                "last_hot_news_id": state.last_hot_news_id,
            },
            ensure_ascii=False,
            indent=2,
        )
        tmp = self.path.with_name(f".{self.path.name}.{uuid4().hex[:8]}.tmp")
        tmp.write_text(payload, encoding="utf-8")
        for attempt in range(5):
            try:
                os.replace(tmp, self.path)
                return
            except PermissionError:
                time.sleep(0.02 * (attempt + 1))
        tmp.unlink(missing_ok=True)

    def set_draft(self, snapshot: DraftSnapshot) -> SessionState:
        state = self.load()
        if state.current is not None:
            state.undo_stack.append(state.current)
            state.undo_stack = state.undo_stack[-MAX_HISTORY_DEPTH:]
        state.current = snapshot
        state.redo_stack.clear()
        self.save(state)
        return state

    def undo(self) -> tuple[bool, SessionState]:
        state = self.load()
        if not state.undo_stack:
            return False, state
        if state.current is not None:
            state.redo_stack.append(state.current)
        state.current = state.undo_stack.pop()
        self.save(state)
        return True, state

    def redo(self) -> tuple[bool, SessionState]:
        state = self.load()
        if not state.redo_stack:
            return False, state
        if state.current is not None:
            state.undo_stack.append(state.current)
        state.current = state.redo_stack.pop()
        self.save(state)
        return True, state

    def clear(self) -> SessionState:
        state = SessionState()
        self.save(state)
        return state
