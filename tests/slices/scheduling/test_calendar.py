"""Pruebas de cálculo semanal, DST, recuperación de omitidas y estado."""

from __future__ import annotations

import tempfile
import threading
import time as time_module
import unittest
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

from tests.support import DstTestZone, FakeClock, FixedOffsetZone
from gestor_backups.slices.scheduling.api import (
    MISSED_APP_NOT_RUNNING_REASON,
    MISSED_DELAYED_REASON,
    ON_TIME_TOLERANCE_SECONDS,
    ScheduleStateStore,
    ScheduledTrigger,
    SchedulerJob,
    SchedulerService,
    WeeklySchedule,
    latest_due_occurrence,
    next_occurrence,
    previous_occurrence,
    resolve_occurrence,
)


def _utc(year: int, month: int, day: int, hour: int, minute: int = 0, second: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, second, tzinfo=timezone.utc)


class CalendarTests(unittest.TestCase):
    def setUp(self) -> None:
        self.zone = FixedOffsetZone(1, "CET")
        self.monday_20 = WeeklySchedule(weekday=0, at_time=time(20, 0))

    def test_next_occurrence_same_day_when_time_not_reached(self) -> None:
        # Lunes 2027-01-04 18:00 UTC = 19:00 local (CET).
        now_utc = _utc(2027, 1, 4, 18, 0)
        result = next_occurrence(self.monday_20, now_utc, self.zone)
        self.assertEqual(result, datetime(2027, 1, 4, 20, 0, tzinfo=self.zone._tz))

    def test_next_occurrence_is_strictly_after_now(self) -> None:
        now_utc = _utc(2027, 1, 4, 19, 0)  # lunes 20:00 local exacto
        result = next_occurrence(self.monday_20, now_utc, self.zone)
        self.assertEqual(result, datetime(2027, 1, 11, 20, 0, tzinfo=self.zone._tz))

    def test_next_occurrence_midweek_jumps_to_next_monday(self) -> None:
        now_utc = _utc(2027, 1, 5, 9, 0)  # martes
        result = next_occurrence(self.monday_20, now_utc, self.zone)
        self.assertEqual(result, datetime(2027, 1, 11, 20, 0, tzinfo=self.zone._tz))

    def test_previous_occurrence(self) -> None:
        now_utc = _utc(2027, 1, 4, 18, 0)  # lunes 19:00 local, aun no llega
        result = previous_occurrence(self.monday_20, now_utc, self.zone)
        self.assertEqual(result, datetime(2026, 12, 28, 20, 0, tzinfo=self.zone._tz))

    def test_activation_prevents_catch_up_before_programming(self) -> None:
        job = SchedulerJob(
            job_id="job",
            weekday=0,
            at_time=time(20, 0),
            activated_at=_utc(2026, 12, 29, 0, 0),
        )
        # Domingo 2027-01-03: la última ocurrencia (lunes 28 dic) es anterior a la activación.
        self.assertIsNone(latest_due_occurrence(job, _utc(2027, 1, 3, 12, 0), None, self.zone))
        # Lunes 2027-01-04 20:00 local (19:00 UTC): ya es posterior a la activación.
        due = latest_due_occurrence(job, _utc(2027, 1, 4, 19, 0, 1), None, self.zone)
        self.assertEqual(due, datetime(2027, 1, 4, 20, 0, tzinfo=self.zone._tz))

    def test_latest_due_ignores_handled_and_returns_only_latest_missed(self) -> None:
        job = SchedulerJob(
            job_id="job",
            weekday=0,
            at_time=time(20, 0),
            activated_at=_utc(2026, 12, 28, 0, 0),
        )
        # Tres lunes después: solo cuenta la ocurrencia más reciente (18 ene).
        now_utc = _utc(2027, 1, 19, 10, 0)
        due = latest_due_occurrence(job, now_utc, None, self.zone)
        self.assertEqual(due, datetime(2027, 1, 18, 20, 0, tzinfo=self.zone._tz))
        handled = _utc(2027, 1, 18, 19, 0)
        self.assertIsNone(latest_due_occurrence(job, now_utc, handled, self.zone))
        # Una ocurrencia manejada más antigua no satisface la más reciente.
        older = _utc(2027, 1, 11, 19, 0)
        self.assertEqual(latest_due_occurrence(job, now_utc, older, self.zone), due)

    def test_spring_forward_nonexistent_time_is_normalized(self) -> None:
        zone = DstTestZone()
        schedule = WeeklySchedule(weekday=6, at_time=time(2, 30))  # domingo 02:30
        occurrence = resolve_occurrence(date(2027, 3, 28), time(2, 30), zone)
        self.assertEqual(occurrence.hour, 3)
        self.assertEqual(occurrence.minute, 30)
        self.assertEqual(occurrence.utcoffset(), timedelta(hours=2))
        self.assertEqual(occurrence.astimezone(timezone.utc), _utc(2027, 3, 28, 1, 30))

        # A las 03:15 locales la ocurrencia normalizada (03:30) aún no llega:
        # la próxima es hoy 03:30 y la anterior es la semana pasada.
        now_utc = _utc(2027, 3, 28, 1, 15)
        upcoming = next_occurrence(schedule, now_utc, zone)
        self.assertEqual(upcoming.astimezone(timezone.utc), _utc(2027, 3, 28, 1, 30))
        previous = previous_occurrence(schedule, now_utc, zone)
        self.assertEqual(previous.astimezone(timezone.utc), _utc(2027, 3, 21, 1, 30))
        after = latest_due_occurrence(
            SchedulerJob("job", 6, time(2, 30), _utc(2027, 3, 20, 0, 0)),
            _utc(2027, 3, 28, 1, 31),
            None,
            zone,
        )
        self.assertIsNotNone(after)
        assert after is not None
        self.assertEqual(after.astimezone(timezone.utc), _utc(2027, 3, 28, 1, 30))

    def test_fall_back_ambiguous_time_uses_first_occurrence(self) -> None:
        zone = DstTestZone()
        schedule = WeeklySchedule(weekday=6, at_time=time(2, 30))
        occurrence = resolve_occurrence(date(2027, 10, 31), time(2, 30), zone)
        self.assertEqual(occurrence.utcoffset(), timedelta(hours=2))
        self.assertEqual(occurrence.astimezone(timezone.utc), _utc(2027, 10, 31, 0, 30))
        next_week = next_occurrence(schedule, _utc(2027, 10, 31, 0, 30), zone)
        self.assertEqual(next_week.astimezone(timezone.utc), _utc(2027, 11, 7, 1, 30))
        self.assertEqual(next_week.utcoffset(), timedelta(hours=1))


class ScheduleStateStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.path = Path(self._temp.name) / "scheduling" / "state.jsonl"
        self.store = ScheduleStateStore(self.path)

    def test_records_and_returns_latest_handled(self) -> None:
        self.assertIsNone(self.store.last_handled_utc("job"))
        self.store.record_handled("job", _utc(2027, 1, 4, 19, 0), "programada", _utc(2027, 1, 4, 19, 0))
        self.store.record_handled("job", _utc(2027, 1, 11, 19, 0), "programada", _utc(2027, 1, 11, 19, 0))
        self.store.record_handled("otro", _utc(2027, 2, 1, 19, 0), "programada", _utc(2027, 2, 1, 19, 0))
        self.assertEqual(self.store.last_handled_utc("job"), _utc(2027, 1, 11, 19, 0))
        last = self.store.last_handled("job")
        assert last is not None
        self.assertEqual(last.trigger_reason, "programada")
        content_before = self.path.read_text(encoding="utf-8")
        self.store.record_handled("job", _utc(2027, 1, 18, 19, 0), "programada", _utc(2027, 1, 18, 19, 0))
        self.assertTrue(self.path.read_text(encoding="utf-8").startswith(content_before))

    def test_malformed_lines_are_ignored(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text("{roto\n", encoding="utf-8")
        self.assertIsNone(self.store.last_handled_utc("job"))


class _TriggerCollector:
    def __init__(self) -> None:
        self.triggers: list[ScheduledTrigger] = []
        self.event = threading.Event()

    def __call__(self, trigger: ScheduledTrigger) -> None:
        self.triggers.append(trigger)
        self.event.set()


class SchedulerServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.store = ScheduleStateStore(Path(self._temp.name) / "scheduling" / "state.jsonl")
        self.zone = FixedOffsetZone(1, "CET")

    def test_catch_up_on_startup_is_recorded_as_overdue_once(self) -> None:
        now_utc = _utc(2027, 1, 6, 10, 0)  # miércoles; lunes 4 en la noche se perdió
        clock = FakeClock(now_utc, self.zone)
        job = SchedulerJob("job", 0, time(20, 0), activated_at=_utc(2027, 1, 1, 0, 0))
        collector = _TriggerCollector()
        scheduler = SchedulerService(lambda: job, self.store, clock, collector)
        scheduler.start()
        try:
            self.assertTrue(collector.event.wait(2.0))
        finally:
            scheduler.stop()
        self.assertEqual(len(collector.triggers), 1)
        trigger = collector.triggers[0]
        self.assertTrue(trigger.overdue)
        self.assertEqual(trigger.missed_reason, MISSED_APP_NOT_RUNNING_REASON)
        self.assertEqual(trigger.scheduled_for.astimezone(timezone.utc), _utc(2027, 1, 4, 19, 0))
        self.assertEqual(self.store.last_handled_utc("job"), _utc(2027, 1, 4, 19, 0))
        self.assertEqual(self.store.last_handled("job").trigger_reason, "recuperada_por_omision")

    def test_on_time_startup_triggers_as_scheduled(self) -> None:
        now_utc = _utc(2027, 1, 4, 19, 0)  # lunes 20:00 local exacto
        clock = FakeClock(now_utc, self.zone)
        job = SchedulerJob("job", 0, time(20, 0), activated_at=_utc(2027, 1, 1, 0, 0))
        collector = _TriggerCollector()
        scheduler = SchedulerService(lambda: job, self.store, clock, collector)
        scheduler.start()
        try:
            self.assertTrue(collector.event.wait(2.0))
        finally:
            scheduler.stop()
        self.assertEqual(len(collector.triggers), 1)
        trigger = collector.triggers[0]
        self.assertFalse(trigger.overdue)
        self.assertIsNone(trigger.missed_reason)
        self.assertEqual(self.store.last_handled("job").trigger_reason, "programada")

    def test_wake_after_suspension_triggers_overdue_with_delayed_reason(self) -> None:
        now_utc = _utc(2027, 1, 4, 18, 30)  # lunes 19:30 local, falta media hora
        clock = FakeClock(now_utc, self.zone)
        job = SchedulerJob("job", 0, time(20, 0), activated_at=_utc(2027, 1, 1, 0, 0))
        collector = _TriggerCollector()
        scheduler = SchedulerService(lambda: job, self.store, clock, collector)
        scheduler.start()
        try:
            time_module.sleep(0.15)  # deja que el hilo quede esperando
            self.assertEqual(collector.triggers, [])
            clock.advance(3600 + ON_TIME_TOLERANCE_SECONDS + 5)  # simula suspensión
            scheduler.notify()
            self.assertTrue(collector.event.wait(2.0))
        finally:
            scheduler.stop()
        self.assertEqual(len(collector.triggers), 1)
        trigger = collector.triggers[0]
        self.assertTrue(trigger.overdue)
        self.assertEqual(trigger.missed_reason, MISSED_DELAYED_REASON)

    def test_no_schedule_waits_without_triggering(self) -> None:
        clock = FakeClock(_utc(2027, 1, 4, 18, 0), self.zone)
        collector = _TriggerCollector()
        scheduler = SchedulerService(lambda: None, self.store, clock, collector)
        scheduler.start()
        try:
            time_module.sleep(0.15)
            self.assertEqual(collector.triggers, [])
        finally:
            scheduler.stop()
        self.assertFalse(scheduler._thread.is_alive())


if __name__ == "__main__":
    unittest.main()
