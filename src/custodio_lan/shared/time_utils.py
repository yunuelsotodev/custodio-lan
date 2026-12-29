"""Serialización estricta de fechas con zona horaria."""

from __future__ import annotations

from datetime import datetime, timezone


def to_iso(moment: datetime) -> str:
    """Serializa un datetime exigiendo que tenga zona horaria."""
    if moment.tzinfo is None or moment.utcoffset() is None:
        raise ValueError("Se requiere un datetime con zona horaria")
    return moment.isoformat()


def parse_iso(text: str) -> datetime:
    """Parsea un ISO-8601 exigiendo zona horaria."""
    moment = datetime.fromisoformat(text)
    if moment.tzinfo is None or moment.utcoffset() is None:
        raise ValueError("El datetime ISO debe incluir zona horaria")
    return moment


def to_utc(moment: datetime) -> datetime:
    """Convierte un datetime con zona horaria a UTC."""
    if moment.tzinfo is None or moment.utcoffset() is None:
        raise ValueError("Se requiere un datetime con zona horaria")
    return moment.astimezone(timezone.utc)


def utc_now_iso(moment: datetime) -> str:
    """Serializa un instante en UTC."""
    return to_utc(moment).isoformat()
