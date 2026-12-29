"""Cálculo puro de ocurrencias semanales con soporte de horario de verano."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta

from gestor_backups.shared.clock import LocalZone
from gestor_backups.shared.time_utils import to_utc
from gestor_backups.slices.scheduling.models import SchedulerJob, WeeklySchedule

# Margen de gracia para considerar una ejecución como "programada" y no como
# recuperada por omisión (retrasos mínimos del sistema operativo).
ON_TIME_TOLERANCE_SECONDS = 60.0

MISSED_APP_NOT_RUNNING_REASON = (
    "La aplicación no estaba en ejecución a la hora programada "
    "(equipo apagado o sesión cerrada)."
)
MISSED_DELAYED_REASON = (
    "El equipo estuvo suspendido o la ejecución no pudo iniciarse a la hora programada."
)


def resolve_occurrence(day: date, at_time: time, zone: LocalZone) -> datetime:
    """Resuelve la hora local de pared de un día concreto a un datetime aware.

    En el salto de primavera, una hora inexistente se normaliza a la hora válida
    equivalente (por ejemplo, 02:30 puede convertirse en 03:30). En el cambio de
    otoño, una hora ambigua usa su primera ocurrencia.
    """
    naive = datetime.combine(day, at_time)
    localized = zone.localize(naive)
    if localized.tzinfo is None or localized.utcoffset() is None:
        raise ValueError("La zona local devolvió un datetime sin zona horaria")
    # Ida y vuelta por UTC: normaliza huecos de DST (horas inexistentes).
    return zone.to_local(to_utc(localized))


def previous_occurrence(
    schedule: WeeklySchedule,
    now_utc: datetime,
    zone: LocalZone,
) -> datetime | None:
    """Ocurrencia semanal más reciente que ya haya llegado (<= now_utc)."""
    now_utc = to_utc(now_utc)
    now_local = zone.to_local(now_utc)
    for days_back in range(0, 8):
        day = now_local.date() - timedelta(days=days_back)
        if day.weekday() != schedule.weekday:
            continue
        occurrence = resolve_occurrence(day, schedule.at_time, zone)
        if to_utc(occurrence) <= now_utc:
            return occurrence
    return None


def next_occurrence(
    schedule: WeeklySchedule,
    after_utc: datetime,
    zone: LocalZone,
) -> datetime:
    """Siguiente ocurrencia estrictamente posterior a `after_utc`."""
    after_utc = to_utc(after_utc)
    after_local = zone.to_local(after_utc)
    for days_ahead in range(0, 8):
        day = after_local.date() + timedelta(days=days_ahead)
        if day.weekday() != schedule.weekday:
            continue
        occurrence = resolve_occurrence(day, schedule.at_time, zone)
        if to_utc(occurrence) > after_utc:
            return occurrence
    raise RuntimeError("No se pudo calcular la próxima ejecución semanal")


def latest_due_occurrence(
    job: SchedulerJob,
    now_utc: datetime,
    last_handled_scheduled_for_utc: datetime | None,
    zone: LocalZone,
) -> datetime | None:
    """Devuelve la ocurrencia pendiente más reciente, si existe.

    Solo cuentan las ocurrencias posteriores a la activación de la programación.
    Si se perdieron varias semanas, se devuelve únicamente la más reciente para
    ejecutar una sola recuperación.
    """
    now_utc = to_utc(now_utc)
    activation_utc = to_utc(job.activated_at)
    occurrence = previous_occurrence(job.weekly_schedule(), now_utc, zone)
    if occurrence is None:
        return None
    occurrence_utc = to_utc(occurrence)
    if occurrence_utc <= activation_utc:
        return None
    if last_handled_scheduled_for_utc is not None:
        if to_utc(last_handled_scheduled_for_utc) >= occurrence_utc:
            return None
    return occurrence
