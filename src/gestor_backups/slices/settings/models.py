"""Modelos de configuración de la aplicación."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from gestor_backups.shared.errors import AppError

SCHEMA_VERSION = 1
DEFAULT_JOB_ID = "respaldo-semanal"


class SettingsError(AppError):
    """Error al leer, validar o guardar la configuración."""


class SettingsValidationError(SettingsError):
    """La configuración candidata no cumple las reglas."""

    def __init__(self, errors: list[str] | tuple[str, ...]) -> None:
        self.errors = tuple(errors)
        super().__init__("; ".join(self.errors))


class SmtpSecurity(StrEnum):
    STARTTLS = "starttls"
    SSL = "ssl"
    NONE = "none"


class NodeRole(StrEnum):
    MAIN = "main"
    USER = "user"


@dataclass(frozen=True)
class SourceFolder:
    source_id: str
    path: str

    def to_dict(self) -> dict[str, str]:
        return {"source_id": self.source_id, "path": self.path}

    @classmethod
    def from_dict(cls, data: Any) -> "SourceFolder":
        if not isinstance(data, dict):
            raise SettingsError("Cada carpeta de origen debe ser un objeto")
        source_id = data.get("source_id")
        path = data.get("path")
        if not isinstance(source_id, str) or not source_id.strip():
            raise SettingsError("Carpeta de origen sin identificador válido")
        if not isinstance(path, str) or not path.strip():
            raise SettingsError("Carpeta de origen sin ruta válida")
        return cls(source_id=source_id.strip(), path=path.strip())


@dataclass(frozen=True)
class ScheduleSettings:
    weekday: int | None = None  # 0 = lunes ... 6 = domingo
    at_time: str | None = None  # "HH:MM" en hora local
    activated_at: str | None = None  # ISO UTC de activación de la programación

    def is_complete(self) -> bool:
        return self.weekday is not None and self.at_time is not None

    def to_dict(self) -> dict[str, Any]:
        return {
            "weekday": self.weekday,
            "at_time": self.at_time,
            "activated_at": self.activated_at,
        }

    @classmethod
    def from_dict(cls, data: Any) -> "ScheduleSettings":
        if data is None:
            return cls()
        if not isinstance(data, dict):
            raise SettingsError("La programación debe ser un objeto")
        weekday = data.get("weekday")
        if weekday is not None and (
            isinstance(weekday, bool) or not isinstance(weekday, int) or not 0 <= weekday <= 6
        ):
            raise SettingsError("Día de la semana inválido en la configuración")
        at_time = data.get("at_time")
        if at_time is not None and not isinstance(at_time, str):
            raise SettingsError("Hora de la programación inválida")
        activated_at = data.get("activated_at")
        if activated_at is not None and not isinstance(activated_at, str):
            raise SettingsError("Marca de activación inválida")
        return cls(weekday=weekday, at_time=at_time, activated_at=activated_at)


@dataclass(frozen=True)
class SmtpSettings:
    host: str = ""
    port: int = 587
    security: SmtpSecurity = SmtpSecurity.STARTTLS
    username: str = ""
    password_protected: str | None = None
    from_address: str = ""
    to_address: str = ""
    timeout_seconds: int = 30

    def to_dict(self) -> dict[str, Any]:
        return {
            "host": self.host,
            "port": self.port,
            "security": self.security.value,
            "username": self.username,
            "password_protected": self.password_protected,
            "from_address": self.from_address,
            "to_address": self.to_address,
            "timeout_seconds": self.timeout_seconds,
        }

    @classmethod
    def from_dict(cls, data: Any) -> "SmtpSettings":
        if data is None:
            return cls()
        if not isinstance(data, dict):
            raise SettingsError("La configuración SMTP debe ser un objeto")
        host = data.get("host", "")
        username = data.get("username", "")
        from_address = data.get("from_address", "")
        to_address = data.get("to_address", "")
        password_protected = data.get("password_protected")
        if not all(isinstance(value, str) for value in (host, username, from_address, to_address)):
            raise SettingsError("Campos SMTP inválidos en la configuración")
        if password_protected is not None and not isinstance(password_protected, str):
            raise SettingsError("Contraseña SMTP protegida inválida")
        port = data.get("port", 587)
        timeout_seconds = data.get("timeout_seconds", 30)
        if isinstance(port, bool) or not isinstance(port, int):
            raise SettingsError("Puerto SMTP inválido en la configuración")
        if isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, int):
            raise SettingsError("Tiempo de espera SMTP inválido en la configuración")
        try:
            security = SmtpSecurity(data.get("security", SmtpSecurity.STARTTLS.value))
        except ValueError as exc:
            raise SettingsError("Modo de seguridad SMTP inválido en la configuración") from exc
        return cls(
            host=host,
            port=port,
            security=security,
            username=username,
            password_protected=password_protected,
            from_address=from_address,
            to_address=to_address,
            timeout_seconds=timeout_seconds,
        )


@dataclass(frozen=True)
class NasSettings:
    """Acceso opcional al NAS; vacío significa usar la sesión de Windows."""

    username: str = ""
    password_protected: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "username": self.username,
            "password_protected": self.password_protected,
        }

    @classmethod
    def from_dict(cls, data: Any) -> "NasSettings":
        if data is None:
            return cls()
        if not isinstance(data, dict):
            raise SettingsError("La configuración de acceso al NAS debe ser un objeto")
        username = data.get("username", "")
        password_protected = data.get("password_protected")
        if not isinstance(username, str):
            raise SettingsError("Usuario del NAS inválido en la configuración")
        if password_protected is not None and not isinstance(password_protected, str):
            raise SettingsError("Contraseña del NAS protegida inválida")
        return cls(username=username, password_protected=password_protected)


@dataclass(frozen=True)
class ClusterSettings:
    """Rol del equipo en el clúster y datos de conexión con el main."""

    role: NodeRole | None = None
    node_id: str = ""
    main_host: str = ""  # solo user; vacío = autodescubrimiento en la LAN
    port: int = 8765  # puerto HTTP del main (escucha o destino)
    key_protected: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "role": self.role.value if self.role is not None else None,
            "node_id": self.node_id,
            "main_host": self.main_host,
            "port": self.port,
            "key_protected": self.key_protected,
        }

    @classmethod
    def from_dict(cls, data: Any) -> "ClusterSettings":
        if data is None:
            return cls()
        if not isinstance(data, dict):
            raise SettingsError("La configuración del clúster debe ser un objeto")
        raw_role = data.get("role")
        role: NodeRole | None
        if raw_role is None:
            role = None
        else:
            try:
                role = NodeRole(raw_role)
            except ValueError as exc:
                raise SettingsError("Rol de clúster inválido en la configuración") from exc
        node_id = data.get("node_id", "")
        main_host = data.get("main_host", "")
        port = data.get("port", 8765)
        key_protected = data.get("key_protected")
        if not isinstance(node_id, str) or not isinstance(main_host, str):
            raise SettingsError("Datos de clúster inválidos en la configuración")
        if isinstance(port, bool) or not isinstance(port, int):
            raise SettingsError("Puerto de clúster inválido en la configuración")
        if key_protected is not None and not isinstance(key_protected, str):
            raise SettingsError("Clave de clúster protegida inválida")
        return cls(
            role=role,
            node_id=node_id,
            main_host=main_host,
            port=port,
            key_protected=key_protected,
        )


@dataclass(frozen=True)
class AppSettings:
    schema_version: int = SCHEMA_VERSION
    job_id: str = DEFAULT_JOB_ID
    sources: tuple[SourceFolder, ...] = ()
    nas_base_path: str = ""
    destination_folder_name: str = ""
    destination_root: str = ""  # ruta efectiva: base + nombre de carpeta
    schedule: ScheduleSettings = field(default_factory=ScheduleSettings)
    smtp: SmtpSettings = field(default_factory=SmtpSettings)
    nas: NasSettings = field(default_factory=NasSettings)
    cluster: ClusterSettings = field(default_factory=ClusterSettings)
    saved_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "job_id": self.job_id,
            "sources": [source.to_dict() for source in self.sources],
            "nas_base_path": self.nas_base_path,
            "destination_folder_name": self.destination_folder_name,
            "destination_root": self.destination_root,
            "schedule": self.schedule.to_dict(),
            "smtp": self.smtp.to_dict(),
            "nas": self.nas.to_dict(),
            "cluster": self.cluster.to_dict(),
            "saved_at": self.saved_at,
        }

    @classmethod
    def from_dict(cls, data: Any) -> "AppSettings":
        if not isinstance(data, dict):
            raise SettingsError("La configuración debe ser un objeto JSON")
        schema_version = data.get("schema_version", SCHEMA_VERSION)
        if schema_version != SCHEMA_VERSION:
            raise SettingsError(f"Versión de configuración no soportada: {schema_version!r}")
        job_id = data.get("job_id", DEFAULT_JOB_ID)
        if not isinstance(job_id, str):
            raise SettingsError("Identificador de trabajo inválido")
        raw_sources = data.get("sources", [])
        if not isinstance(raw_sources, list):
            raise SettingsError("La lista de carpetas de origen es inválida")
        sources = tuple(SourceFolder.from_dict(item) for item in raw_sources)
        destination_root = data.get("destination_root", "")
        if not isinstance(destination_root, str):
            raise SettingsError("La ruta de destino es inválida")
        nas_base_path = data.get("nas_base_path", "")
        destination_folder_name = data.get("destination_folder_name", "")
        if not isinstance(nas_base_path, str) or not isinstance(destination_folder_name, str):
            raise SettingsError("Los datos de la carpeta de destino son inválidos")
        saved_at = data.get("saved_at")
        if saved_at is not None and not isinstance(saved_at, str):
            raise SettingsError("La marca saved_at es inválida")
        return cls(
            schema_version=SCHEMA_VERSION,
            job_id=job_id,
            sources=sources,
            nas_base_path=nas_base_path,
            destination_folder_name=destination_folder_name,
            destination_root=destination_root,
            schedule=ScheduleSettings.from_dict(data.get("schedule")),
            smtp=SmtpSettings.from_dict(data.get("smtp")),
            nas=NasSettings.from_dict(data.get("nas")),
            cluster=ClusterSettings.from_dict(data.get("cluster")),
            saved_at=saved_at,
        )
