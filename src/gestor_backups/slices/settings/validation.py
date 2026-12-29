"""Validación y normalización de la configuración."""

from __future__ import annotations

import os
import re
from dataclasses import replace
from datetime import time

from gestor_backups.shared.paths import (
    is_unc_path,
    normalize_unc_path,
    split_destination_path,
    unc_share_root,
)
from gestor_backups.slices.settings.models import (
    SCHEMA_VERSION,
    AppSettings,
    ClusterSettings,
    NasSettings,
    NodeRole,
    ScheduleSettings,
    SettingsValidationError,
    SmtpSecurity,
    SmtpSettings,
    SourceFolder,
)

_TIME_PATTERN = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")
_INVALID_FOLDER_CHARS = set('<>:"/\\|?*')
_RESERVED_FOLDER_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{index}" for index in range(1, 10)),
    *(f"LPT{index}" for index in range(1, 10)),
}


def validate_destination_folder_name(name: str) -> str | None:
    """Devuelve un mensaje de error si el nombre de carpeta no es seguro en Windows."""
    if not name:
        return "El nombre de la carpeta de destino no puede estar vacío"
    if name in (".", ".."):
        return "El nombre de la carpeta de destino no es válido"
    if len(name) > 100:
        return "El nombre de la carpeta de destino no puede superar 100 caracteres"
    if any(character in _INVALID_FOLDER_CHARS or ord(character) < 32 for character in name):
        return (
            "El nombre de la carpeta de destino contiene caracteres no permitidos "
            "(< > : \" / \\ | ? *)"
        )
    if name.endswith(" ") or name.endswith("."):
        return "El nombre de la carpeta de destino no puede terminar en espacio ni en punto"
    if name.split(".", 1)[0].upper() in _RESERVED_FOLDER_NAMES:
        return f"El nombre «{name}» está reservado por Windows"
    return None


def normalize_time(value: str) -> str:
    """Normaliza una hora `HH:MM` de 24 horas o lanza ValueError."""
    match = _TIME_PATTERN.match(value.strip())
    if not match:
        raise ValueError("La hora debe tener el formato HH:MM (24 horas)")
    return f"{int(match.group(1)):02d}:{match.group(2)}"


def parse_clock_time(value: str) -> time:
    """Convierte `HH:MM` normalizado en un objeto `time`."""
    normalized = normalize_time(value)
    hours, minutes = normalized.split(":")
    return time(hour=int(hours), minute=int(minutes))


def _is_valid_email(value: str) -> bool:
    if not value or any(character.isspace() for character in value):
        return False
    if any(character in ",;<>" for character in value):
        return False
    if value.count("@") != 1:
        return False
    local, domain = value.split("@")
    return (
        bool(local)
        and bool(domain)
        and "." in domain
        and not domain.startswith(".")
        and not domain.endswith(".")
    )


def _canonical_path(path_text: str) -> str:
    if is_unc_path(path_text):
        # Las rutas UNC se normalizan sin pasarlas por abspath (que las
        # alteraría en sistemas que no son Windows, como en las pruebas).
        return normalize_unc_path(path_text)
    try:
        return os.path.normpath(os.path.abspath(path_text))
    except OSError:
        return path_text


def _normalized_abs(path_text: str) -> str:
    return os.path.normcase(_canonical_path(path_text))


def _is_within(child: str, parent: str) -> bool:
    if not child or not parent:
        return False
    try:
        common = os.path.commonpath([child, parent])
    except ValueError:
        # Rutas en unidades distintas de Windows.
        return False
    normalized_common = os.path.normcase(common)
    normalized_parent = os.path.normcase(parent)
    normalized_child = os.path.normcase(child)
    return normalized_common == normalized_parent and normalized_child != normalized_parent


def validate_settings(candidate: AppSettings) -> AppSettings:
    """Valida y normaliza la configuración; devuelve una copia normalizada."""
    errors: list[str] = []

    job_id = candidate.job_id.strip() if isinstance(candidate.job_id, str) else ""
    if not job_id:
        errors.append("El identificador del trabajo no puede estar vacío")

    sources: list[SourceFolder] = []
    seen_ids: set[str] = set()
    seen_paths: set[str] = set()
    if not candidate.sources:
        errors.append("Debes añadir al menos una carpeta para respaldar")
    for index, source in enumerate(candidate.sources, start=1):
        source_id = source.source_id.strip()
        path_text = source.path.strip()
        if not source_id:
            errors.append(f"La carpeta de origen #{index} no tiene identificador")
            continue
        if source_id in seen_ids:
            errors.append(f"Identificador de origen duplicado: {source_id}")
        seen_ids.add(source_id)
        if not path_text:
            errors.append(f"La carpeta de origen #{index} no tiene ruta")
            continue
        canonical_path = _canonical_path(path_text)
        if not os.path.isdir(canonical_path):
            errors.append(f"La carpeta de origen no existe o no es accesible: {path_text}")
            continue
        comparison_path = _normalized_abs(canonical_path)
        if comparison_path in seen_paths:
            errors.append(f"Carpeta de origen duplicada: {path_text}")
            continue
        seen_paths.add(comparison_path)
        sources.append(SourceFolder(source_id=source_id, path=canonical_path))

    # La carpeta de destino se compone de una ruta base y un nombre de carpeta.
    # Si ambos faltan pero hay destination_root, se migra una configuración
    # antigua de un solo campo separándola en base + nombre.
    base_text = candidate.nas_base_path.strip()
    folder_name = candidate.destination_folder_name.strip()
    legacy_derived = False
    if not base_text and not folder_name and candidate.destination_root.strip():
        base_text, folder_name = (
            part.strip() for part in split_destination_path(candidate.destination_root)
        )
        legacy_derived = True

    destination_root = ""
    base_valid = True
    if not base_text:
        if legacy_derived:
            # La ruta antigua era solo el recurso compartido: se usa como base
            # y se pedirá un nombre de carpeta de destino.
            base_text = _canonical_path(candidate.destination_root.strip())
        else:
            errors.append("Debes indicar la carpeta base en el NAS")
            base_valid = False
    if base_valid and base_text:
        if is_unc_path(base_text):
            base_text = normalize_unc_path(base_text)
            if unc_share_root(base_text) is None:
                errors.append(
                    "La ruta base UNC del NAS debe incluir servidor y recurso compartido "
                    "(\\\\servidor\\recurso)"
                )
                base_valid = False
        else:
            base_text = _canonical_path(base_text)

    folder_valid = True
    if not folder_name:
        errors.append("Debes indicar el nombre de la carpeta de destino")
        folder_valid = False
    else:
        folder_error = validate_destination_folder_name(folder_name)
        if folder_error is not None:
            errors.append(folder_error)
            folder_valid = False

    if base_valid and folder_valid and base_text and folder_name:
        if is_unc_path(base_text):
            destination_root = f"{base_text}\\{folder_name}"
        else:
            destination_root = _canonical_path(os.path.join(base_text, folder_name))
        if seen_paths:
            normalized_destination = _normalized_abs(destination_root)
            for source in sources:
                normalized_source = _normalized_abs(source.path)
                if _is_within(normalized_destination, normalized_source):
                    errors.append(
                        "La carpeta de destino no puede estar dentro de una carpeta de origen "
                        f"({source.path})"
                    )
                    break
                if _is_within(normalized_source, normalized_destination):
                    errors.append(
                        "Una carpeta de origen no puede estar dentro de la carpeta de destino "
                        f"({source.path})"
                    )
                    break

    weekday = candidate.schedule.weekday
    if isinstance(weekday, bool) or not isinstance(weekday, int) or not 0 <= weekday <= 6:
        errors.append("Debes elegir un día de la semana válido")
        normalized_weekday: int | None = None
    else:
        normalized_weekday = weekday

    at_time_normalized: str | None = None
    if candidate.schedule.at_time is None:
        errors.append("Debes indicar la hora del respaldo semanal")
    else:
        try:
            at_time_normalized = normalize_time(candidate.schedule.at_time)
        except ValueError as exc:
            errors.append(str(exc))

    smtp = candidate.smtp
    host = smtp.host.strip()
    username = smtp.username.strip()
    from_address = smtp.from_address.strip()
    to_address = smtp.to_address.strip()
    password_protected = smtp.password_protected if smtp.password_protected else None

    if not host:
        errors.append("Debes indicar el servidor SMTP")
    if isinstance(smtp.port, bool) or not isinstance(smtp.port, int) or not 1 <= smtp.port <= 65535:
        errors.append("El puerto SMTP debe estar entre 1 y 65535")
    if not isinstance(smtp.security, SmtpSecurity):
        errors.append("Modo de seguridad SMTP inválido")
    if smtp.timeout_seconds < 1 or smtp.timeout_seconds > 300:
        errors.append("El tiempo de espera SMTP debe estar entre 1 y 300 segundos")
    if not _is_valid_email(from_address):
        errors.append("La dirección de correo remitente no es válida")
    if not _is_valid_email(to_address):
        errors.append("La dirección de correo destinataria no es válida")
    if username and password_protected is None:
        errors.append("La contraseña SMTP es obligatoria cuando se indica un usuario")
    if password_protected is not None and not username:
        errors.append("Indica el usuario SMTP si indicas una contraseña SMTP")

    nas_username = candidate.nas.username.strip()
    nas_password_protected = (
        candidate.nas.password_protected if candidate.nas.password_protected else None
    )
    if nas_password_protected is not None and not nas_username:
        errors.append("Indica el usuario del NAS si indicas una contraseña del NAS")
    if (nas_username or nas_password_protected is not None) and destination_root:
        if not is_unc_path(destination_root):
            errors.append(
                "Las credenciales del NAS solo se usan con una ruta UNC "
                "(\\\\servidor\\recurso\\carpeta); para una unidad montada o ruta local "
                "deja el usuario y la contraseña del NAS en blanco"
            )

    cluster = candidate.cluster
    role = cluster.role
    if not isinstance(role, NodeRole):
        errors.append("Elige si este equipo será main o usuario")
        normalized_role: NodeRole | None = None
    else:
        normalized_role = role
    cluster_port = cluster.port
    if (
        isinstance(cluster_port, bool)
        or not isinstance(cluster_port, int)
        or not 1 <= cluster_port <= 65535
    ):
        errors.append("El puerto de red debe estar entre 1 y 65535")
    main_host = cluster.main_host.strip()
    if normalized_role is NodeRole.MAIN:
        main_host = ""
    elif normalized_role is NodeRole.USER and main_host:
        if any(token in main_host for token in ("://", "/", "\\", " ")):
            errors.append(
                "La dirección del main debe ser una IP o un nombre de equipo, "
                "sin http:// ni rutas"
            )
    cluster_key_protected = cluster.key_protected or None
    if normalized_role is not None and cluster_key_protected is None:
        errors.append("La clave de conexión del clúster es obligatoria")
    node_id = cluster.node_id.strip()
    if not node_id:
        errors.append("El identificador del nodo no es válido")

    if errors:
        raise SettingsValidationError(errors)

    normalized_schedule = ScheduleSettings(
        weekday=normalized_weekday,
        at_time=at_time_normalized,
        activated_at=candidate.schedule.activated_at,
    )
    normalized_smtp = SmtpSettings(
        host=host,
        port=smtp.port,
        security=smtp.security,
        username=username,
        password_protected=password_protected,
        from_address=from_address,
        to_address=to_address,
        timeout_seconds=smtp.timeout_seconds,
    )
    normalized_nas = NasSettings(
        username=nas_username,
        password_protected=nas_password_protected,
    )
    normalized_cluster = ClusterSettings(
        role=normalized_role,
        node_id=node_id,
        main_host=main_host,
        port=cluster_port,
        key_protected=cluster_key_protected,
    )
    return replace(
        candidate,
        schema_version=SCHEMA_VERSION,
        job_id=job_id,
        sources=tuple(sources),
        nas_base_path=base_text,
        destination_folder_name=folder_name,
        destination_root=destination_root,
        schedule=normalized_schedule,
        smtp=normalized_smtp,
        nas=normalized_nas,
        cluster=normalized_cluster,
    )
