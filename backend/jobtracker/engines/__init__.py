"""Resume engine selection. Hermes is the only engine today."""

from __future__ import annotations

from .base import EngineError, EngineStatus, ResumeEngine, ResumeJob, RunState
from .hermes import HermesKanbanEngine

__all__ = [
    "EngineError",
    "EngineStatus",
    "HermesKanbanEngine",
    "ResumeEngine",
    "ResumeJob",
    "RunState",
    "default_engine",
]


def default_engine() -> ResumeEngine:
    return HermesKanbanEngine()
