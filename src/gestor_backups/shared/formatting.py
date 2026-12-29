"""Formato legible para interfaz, correo e historial."""

from __future__ import annotations

from datetime import datetime

_UNITS = ("B", "KB", "MB", "GB", "TB")


def format_bytes(size: int) -> str:
    """Convierte bytes a una cadena legible en español."""
    if size < 0:
        return "0 B"
    value = float(size)
    unit = _UNITS[0]
    for unit in _UNITS:
        if value < 1024.0 or unit == _UNITS[-1]:
            break
        value /= 1024.0
    if unit == "B":
        return f"{int(value)} B"
    return f"{value:.1f} {unit}".replace(".", ",")


def format_duration(seconds: float) -> str:
    """Convierte segundos a un texto breve de duración."""
    total = max(0, int(round(seconds)))
    if total < 60:
        return f"{total} s"
    minutes, remaining_seconds = divmod(total, 60)
    if minutes < 60:
        return f"{minutes} min {remaining_seconds} s"
    hours, remaining_minutes = divmod(minutes, 60)
    return f"{hours} h {remaining_minutes} min"


def format_local_datetime(moment: datetime) -> str:
    """Muestra un datetime con zona horaria en la hora local del sistema."""
    return moment.astimezone().strftime("%d/%m/%Y %H:%M:%S")


def format_local_short(moment: datetime) -> str:
    """Muestra fecha y hora local sin segundos."""
    return moment.astimezone().strftime("%d/%m/%Y %H:%M")
