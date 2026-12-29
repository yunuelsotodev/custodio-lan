"""Superficie pública del slice de programación."""

from gestor_backups.slices.scheduling.calendar import (
    MISSED_APP_NOT_RUNNING_REASON,
    MISSED_DELAYED_REASON,
    ON_TIME_TOLERANCE_SECONDS,
    latest_due_occurrence,
    next_occurrence,
    previous_occurrence,
    resolve_occurrence,
)
from gestor_backups.slices.scheduling.models import (
    HandledOccurrence,
    ScheduledTrigger,
    SchedulerJob,
    WeeklySchedule,
)
from gestor_backups.slices.scheduling.service import SchedulerService
from gestor_backups.slices.scheduling.state_store import ScheduleStateStore

__all__ = [
    "MISSED_APP_NOT_RUNNING_REASON",
    "MISSED_DELAYED_REASON",
    "ON_TIME_TOLERANCE_SECONDS",
    "HandledOccurrence",
    "ScheduleStateStore",
    "ScheduledTrigger",
    "SchedulerJob",
    "SchedulerService",
    "WeeklySchedule",
    "latest_due_occurrence",
    "next_occurrence",
    "previous_occurrence",
    "resolve_occurrence",
]
