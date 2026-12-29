"""Superficie pública del slice de historial."""

from gestor_backups.slices.history.models import (
    BaselineReference,
    HistoryError,
    NotificationStatus,
    RunFinished,
    RunRecord,
    RunStarted,
    RunStatus,
    RunType,
    StartReason,
)
from gestor_backups.slices.history.service import HistoryService
from gestor_backups.slices.history.store import JsonlHistoryStore

__all__ = [
    "BaselineReference",
    "HistoryError",
    "HistoryService",
    "JsonlHistoryStore",
    "NotificationStatus",
    "RunFinished",
    "RunRecord",
    "RunStarted",
    "RunStatus",
    "RunType",
    "StartReason",
]
