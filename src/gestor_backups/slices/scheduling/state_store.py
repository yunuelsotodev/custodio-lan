"""Estado append-only del planificador: ocurrencias ya atendidas."""

from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path

from gestor_backups.shared.file_ops import append_json_line, iter_json_lines
from gestor_backups.shared.time_utils import parse_iso, to_iso, to_utc
from gestor_backups.slices.scheduling.models import HandledOccurrence

logger = logging.getLogger(__name__)


class ScheduleStateStore:
    """Registra qué ocurrencias semanales ya fueron enviadas a ejecución."""

    def __init__(self, path: Path) -> None:
        self._path = path

    @property
    def path(self) -> Path:
        return self._path

    def record_handled(
        self,
        job_id: str,
        scheduled_for: datetime,
        trigger_reason: str,
        handled_at_utc: datetime,
    ) -> None:
        scheduled_for_utc = to_utc(scheduled_for)
        event = {
            "event": "occurrence_handled",
            "job_id": job_id,
            "scheduled_for_utc": to_iso(scheduled_for_utc),
            "scheduled_for_local": to_iso(scheduled_for),
            "trigger_reason": trigger_reason,
            "handled_at_utc": to_iso(to_utc(handled_at_utc)),
        }
        append_json_line(self._path, event)

    def last_handled(self, job_id: str) -> HandledOccurrence | None:
        latest: HandledOccurrence | None = None
        for event in iter_json_lines(self._path):
            if event.get("event") != "occurrence_handled" or event.get("job_id") != job_id:
                continue
            try:
                scheduled_utc = to_utc(parse_iso(str(event["scheduled_for_utc"])))
                handled_at = to_utc(parse_iso(str(event["handled_at_utc"])))
                reason = str(event.get("trigger_reason", ""))
            except (KeyError, ValueError) as exc:
                logger.warning("Evento de planificador inválido; se ignora: %s", exc)
                continue
            candidate = HandledOccurrence(
                job_id=job_id,
                scheduled_for_utc=scheduled_utc,
                trigger_reason=reason,
                handled_at_utc=handled_at,
            )
            if latest is None or candidate.scheduled_for_utc > latest.scheduled_for_utc:
                latest = candidate
        return latest

    def last_handled_utc(self, job_id: str) -> datetime | None:
        occurrence = self.last_handled(job_id)
        return occurrence.scheduled_for_utc if occurrence is not None else None
