"""Servicio de configuración: carga, validación, secretos y activación."""

from __future__ import annotations

from dataclasses import replace
from uuid import uuid4

from gestor_backups.shared.clock import Clock
from gestor_backups.shared.time_utils import to_iso
from gestor_backups.slices.settings.models import (
    SCHEMA_VERSION,
    AppSettings,
    ClusterSettings,
    NasSettings,
    SmtpSettings,
)
from gestor_backups.slices.settings.ports import SecretProtector
from gestor_backups.slices.settings.repository import VersionedConfigRepository
from gestor_backups.slices.settings.validation import validate_settings


class SettingsService:
    """Punto de entrada público del slice de configuración."""

    def __init__(
        self,
        repository: VersionedConfigRepository,
        protector: SecretProtector,
        clock: Clock,
    ) -> None:
        self._repository = repository
        self._protector = protector
        self._clock = clock

    def has_saved_config(self) -> bool:
        return self._repository.load_latest() is not None

    def load(self) -> AppSettings:
        loaded = self._repository.load_latest()
        return loaded[1] if loaded is not None else AppSettings()

    def save(
        self,
        candidate: AppSettings,
        new_smtp_password: str | None = None,
        new_nas_password: str | None = None,
        new_cluster_key: str | None = None,
    ) -> AppSettings:
        """Valida y guarda una versión nueva de la configuración.

        La programación solo se activa (o reinicia su activación) cuando cambian
        el día o la hora; cambios en otros campos no alteran `activated_at`.
        Las contraseñas nuevas se cifran; si llegan vacías se conserva la
        versión protegida que ya estuviera en la configuración candidata.
        """
        previous = self.load()
        now = self._clock.now_utc()
        protected_password = candidate.smtp.password_protected or None
        if new_smtp_password:
            protected_password = self._protector.protect(new_smtp_password)
        elif not candidate.smtp.username.strip():
            # Vaciar el usuario sin escribir una contraseña nueva descarta el secreto.
            protected_password = None

        protected_nas_password = candidate.nas.password_protected or None
        if new_nas_password:
            protected_nas_password = self._protector.protect(new_nas_password)
        elif not candidate.nas.username.strip():
            protected_nas_password = None

        protected_cluster_key = candidate.cluster.key_protected or None
        if new_cluster_key:
            protected_cluster_key = self._protector.protect(new_cluster_key)
        node_id = candidate.cluster.node_id.strip() or uuid4().hex

        prepared = replace(
            candidate,
            schema_version=SCHEMA_VERSION,
            saved_at=to_iso(now),
            smtp=replace(candidate.smtp, password_protected=protected_password),
            nas=replace(candidate.nas, password_protected=protected_nas_password),
            cluster=replace(
                candidate.cluster,
                node_id=node_id,
                key_protected=protected_cluster_key,
            ),
        )
        normalized = validate_settings(prepared)

        schedule_changed = (
            previous.schedule.weekday != normalized.schedule.weekday
            or previous.schedule.at_time != normalized.schedule.at_time
            or previous.schedule.activated_at is None
        )
        activated_at = (
            to_iso(now) if schedule_changed else previous.schedule.activated_at
        )
        final = replace(
            normalized,
            schedule=replace(normalized.schedule, activated_at=activated_at),
        )
        self._repository.save_new(final)
        return final

    def reveal_smtp_password(self, smtp: SmtpSettings) -> str | None:
        """Descifra la contraseña SMTP solo para el envío de correo."""
        if not smtp.password_protected:
            return None
        return self._protector.unprotect(smtp.password_protected)

    def reveal_nas_password(self, nas: NasSettings) -> str | None:
        """Descifra la contraseña del NAS solo para autenticar el recurso SMB."""
        if not nas.password_protected:
            return None
        return self._protector.unprotect(nas.password_protected)

    def reveal_cluster_key(self, cluster: ClusterSettings) -> str | None:
        """Descifra la clave del clúster solo para la red local y la interfaz main."""
        if not cluster.key_protected:
            return None
        return self._protector.unprotect(cluster.key_protected)
