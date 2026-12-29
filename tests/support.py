"""Dobles de prueba compartidos (reloj, zona DST, protector, notificador)."""

from __future__ import annotations

import base64
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

from custodio_lan.shared.clock import LocalZone
from custodio_lan.slices.backups.file_ops import ExclusiveFileCopier
from custodio_lan.slices.backups.models import CopyOutcome
from custodio_lan.slices.backups.errors import BackupCopyError
from custodio_lan.slices.notifications.api import (
    EmailSendError,
    FailureReport,
    SmtpConfig,
)
from custodio_lan.slices.settings.api import SettingsError


class FixedOffsetZone:
    """Zona de offset fijo para pruebas (sin depender de tzdata)."""

    def __init__(self, offset_hours: int = 0, name: str | None = None) -> None:
        self._tz = timezone(timedelta(hours=offset_hours), name)

    def now(self) -> datetime:
        return datetime.now(self._tz)

    def localize(self, naive: datetime) -> datetime:
        return naive.replace(tzinfo=self._tz)

    def to_local(self, moment_utc: datetime) -> datetime:
        return moment_utc.astimezone(self._tz)


class DstTestZone:
    """Zona tipo Europa/Madrid con transiciones DST fijas en 2027.

    - Primavera: 2027-03-28 01:00 UTC (02:00 local -> 03:00; hueco 02:00-03:00).
    - Otoño: 2027-10-31 01:00 UTC (03:00 local -> 02:00; ambiguo 02:00-03:00).
    """

    SPRING_DAY = date(2027, 3, 28)
    FALL_DAY = date(2027, 10, 31)

    def _offset_for_utc(self, moment_utc: datetime) -> int:
        spring_utc = datetime(2027, 3, 28, 1, 0, tzinfo=timezone.utc)
        fall_utc = datetime(2027, 10, 31, 1, 0, tzinfo=timezone.utc)
        return 2 if spring_utc <= moment_utc < fall_utc else 1

    def now(self) -> datetime:
        return self.to_local(datetime.now(timezone.utc))

    def to_local(self, moment_utc: datetime) -> datetime:
        utc_moment = moment_utc.astimezone(timezone.utc)
        offset = self._offset_for_utc(utc_moment)
        return utc_moment.astimezone(timezone(timedelta(hours=offset)))

    def localize(self, naive: datetime) -> datetime:
        day = naive.date()
        local_time = naive.time()
        if day < self.SPRING_DAY:
            offset = 1
        elif day == self.SPRING_DAY:
            if local_time < time(2, 0):
                offset = 1
            elif local_time < time(3, 0):
                offset = 1  # hora inexistente: se interpreta con offset de invierno
            else:
                offset = 2
        elif day < self.FALL_DAY:
            offset = 2
        elif day == self.FALL_DAY:
            offset = 2 if local_time < time(3, 0) else 1
        else:
            offset = 1
        return naive.replace(tzinfo=timezone(timedelta(hours=offset)))


UTC_ZONE = FixedOffsetZone(0, "UTC")


class FakeClock:
    """Reloj controlable en pruebas."""

    def __init__(self, current_utc: datetime, local_zone: LocalZone | None = None) -> None:
        if current_utc.tzinfo is None:
            raise ValueError("FakeClock requiere un datetime con zona horaria")
        self._now = current_utc.astimezone(timezone.utc)
        self._local_zone = local_zone or UTC_ZONE

    @property
    def local_zone(self) -> LocalZone:
        return self._local_zone

    def now_utc(self) -> datetime:
        return self._now

    def now_local(self) -> datetime:
        return self._local_zone.to_local(self._now)

    def set(self, moment_utc: datetime) -> None:
        self._now = moment_utc.astimezone(timezone.utc)

    def advance(self, seconds: float) -> None:
        self._now = self._now + timedelta(seconds=seconds)


class FakeSecretProtector:
    """Protector reversible para pruebas (nunca se usa en producción)."""

    PREFIX = "fake-protected:"

    def protect(self, plain_text: str) -> str:
        encoded = base64.b64encode(plain_text.encode("utf-8")).decode("ascii")
        return self.PREFIX + encoded

    def unprotect(self, protected_text: str) -> str:
        if not protected_text.startswith(self.PREFIX):
            raise SettingsError("Secreto protegido inválido")
        raw = protected_text[len(self.PREFIX) :]
        try:
            return base64.b64decode(raw.encode("ascii"), validate=True).decode("utf-8")
        except (ValueError, UnicodeDecodeError) as exc:
            raise SettingsError("Secreto protegido corrupto") from exc


class RecordingNotifier:
    """Notificador falso que registra los avisos de fallo."""

    def __init__(self) -> None:
        self.sent: list[tuple[SmtpConfig, FailureReport]] = []
        self.fail_with: Exception | None = None

    def send_failure(self, config: SmtpConfig, report: FailureReport) -> None:
        if self.fail_with is not None:
            raise self.fail_with
        self.sent.append((config, report))


class FailingCopier:
    """Envuelve al copiador real y falla al copiar un archivo concreto."""

    def __init__(self, fail_on_name: str | None = None) -> None:
        self._delegate = ExclusiveFileCopier()
        self._fail_on_name = fail_on_name

    def copy_verified(
        self,
        source_path: Path,
        staging_path: Path,
        final_path: Path,
        *,
        cancel_check: object = None,
    ) -> CopyOutcome:
        if self._fail_on_name is not None and source_path.name == self._fail_on_name:
            # Simula un fallo a mitad de copia: deja un .partial propio sin finalizar.
            staging_path.parent.mkdir(parents=True, exist_ok=True)
            with staging_path.open("xb") as handle:
                handle.write(source_path.read_bytes())
            raise BackupCopyError(f"Fallo simulado al copiar {source_path.name}")
        return self._delegate.copy_verified(
            source_path, staging_path, final_path, cancel_check=cancel_check  # type: ignore[arg-type]
        )


class FailingNotifierConfig:
    """Simula un fallo al construir la configuración SMTP."""

    def __init__(self, error: Exception) -> None:
        self._error = error

    def __call__(self) -> SmtpConfig | None:
        raise self._error


def write_sample(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


__all__ = [
    "DstTestZone",
    "EmailSendError",
    "FailingCopier",
    "FailingNotifierConfig",
    "FakeClock",
    "FakeSecretProtector",
    "FixedOffsetZone",
    "RecordingNotifier",
    "UTC_ZONE",
    "write_sample",
]
