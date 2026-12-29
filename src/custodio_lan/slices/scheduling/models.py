"""Modelos del slice de programación."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time


@dataclass(frozen=True)
class WeeklySchedule:
    """Día de la semana (0 = lunes) y hora local de pared."""

    weekday: int
    at_time: time

    def __post_init__(self) -> None:
        if isinstance(self.weekday, bool) or not 0 <= self.weekday <= 6:
            raise ValueError("El día de la semana debe estar entre 0 (lunes) y 6 (domingo)")


@dataclass(frozen=True)
class SchedulerJob:
    """Programación activa de un trabajo."""

    job_id: str
    weekday: int
    at_time: time
    activated_at: datetime  # aware (UTC o local)

    def weekly_schedule(self) -> WeeklySchedule:
        return WeeklySchedule(weekday=self.weekday, at_time=self.at_time)


@dataclass(frozen=True)
class ScheduledTrigger:
    """Aviso del planificador para iniciar un respaldo."""

    job_id: str
    scheduled_for: datetime  # aware, hora local de la ocurrencia
    detected_at: datetime  # aware UTC
    overdue: bool
    missed_reason: str | None


@dataclass(frozen=True)
class HandledOccurrence:
    """Ocurrencia semanal ya atendida (enviada a ejecutar)."""

    job_id: str
    scheduled_for_utc: datetime
    trigger_reason: str
    handled_at_utc: datetime
