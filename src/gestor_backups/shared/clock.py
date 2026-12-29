"""Reloj y zona horaria local inyectables.

La zona horaria del sistema se obtiene a través del sistema operativo para que
los cálculos semanales respeten los cambios de horario de verano de Windows.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Protocol
from zoneinfo import ZoneInfo


class LocalZone(Protocol):
    """Zona horaria local capaz de convertir horas de pared y UTC."""

    def now(self) -> datetime:
        """Devuelve la hora local actual con zona horaria."""

    def localize(self, naive: datetime) -> datetime:
        """Convierte una hora local de pared en un datetime con zona horaria."""

    def to_local(self, moment_utc: datetime) -> datetime:
        """Convierte un instante UTC a la hora local de esta zona."""


class SystemLocalZone:
    """Zona horaria local configurada en el sistema operativo."""

    def now(self) -> datetime:
        return datetime.now().astimezone()

    def localize(self, naive: datetime) -> datetime:
        return naive.astimezone()

    def to_local(self, moment_utc: datetime) -> datetime:
        return moment_utc.astimezone()


class ZoneInfoLocalZone:
    """Zona horaria IANA explícita (útil en pruebas y escenarios con DST)."""

    def __init__(self, key: str) -> None:
        self._zone = ZoneInfo(key)

    def now(self) -> datetime:
        return datetime.now(timezone.utc).astimezone(self._zone)

    def localize(self, naive: datetime) -> datetime:
        # fold=0 elige la primera ocurrencia en horas ambiguas de otoño.
        return naive.replace(tzinfo=self._zone, fold=0)

    def to_local(self, moment_utc: datetime) -> datetime:
        return moment_utc.astimezone(self._zone)


class Clock(Protocol):
    """Fuente de tiempo inyectable."""

    @property
    def local_zone(self) -> LocalZone:
        """Zona horaria local usada por la aplicación."""

    def now_utc(self) -> datetime:
        """Instante actual en UTC con zona horaria."""

    def now_local(self) -> datetime:
        """Instante actual en la zona horaria local con zona horaria."""


class SystemClock:
    """Reloj real del sistema."""

    def __init__(self, local_zone: LocalZone | None = None) -> None:
        self._local_zone = local_zone or SystemLocalZone()

    @property
    def local_zone(self) -> LocalZone:
        return self._local_zone

    def now_utc(self) -> datetime:
        return datetime.now(timezone.utc)

    def now_local(self) -> datetime:
        return self._local_zone.now()
