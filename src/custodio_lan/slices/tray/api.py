"""Superficie pública del slice de bandeja y ventana."""

from custodio_lan.slices.tray.app import TrayApplication
from custodio_lan.slices.tray.presentation import (
    REASON_LABELS,
    STATUS_LABELS,
    TYPE_LABELS,
    WEEKDAY_LABELS,
    format_history_row,
    format_history_summary,
    format_run_detail,
)

__all__ = [
    "REASON_LABELS",
    "STATUS_LABELS",
    "TYPE_LABELS",
    "WEEKDAY_LABELS",
    "TrayApplication",
    "format_history_row",
    "format_history_summary",
    "format_run_detail",
]
