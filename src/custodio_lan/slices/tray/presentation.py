"""Funciones puras de presentación para la ventana de bandeja."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime

from custodio_lan.shared.formatting import (
    format_bytes,
    format_duration,
    format_local_datetime,
    format_local_short,
)
from custodio_lan.slices.cluster.api import ClusterClientView, ClusterRunView
from custodio_lan.slices.history.api import (
    NotificationStatus,
    RunRecord,
    RunStatus,
    RunType,
    StartReason,
)

WEEKDAY_LABELS: tuple[str, ...] = (
    "Lunes",
    "Martes",
    "Miércoles",
    "Jueves",
    "Viernes",
    "Sábado",
    "Domingo",
)

REASON_LABELS: dict[StartReason, str] = {
    StartReason.PROGRAMADA: "Programada",
    StartReason.RECUPERADA_POR_OMISION: "Recuperada por omisión",
    StartReason.MANUAL: "Manual",
}

TYPE_LABELS: dict[RunType, str] = {
    RunType.COMPLETO: "Completo",
    RunType.DIFERENCIAL: "Diferencial",
}

STATUS_LABELS: dict[RunStatus, str] = {
    RunStatus.EN_CURSO: "En curso",
    RunStatus.EXITO: "Éxito",
    RunStatus.FALLO: "Fallo",
}

NOTIFICATION_LABELS: dict[NotificationStatus, str] = {
    NotificationStatus.ENVIADO: "enviado",
    NotificationStatus.FALLIDO: "fallido",
    NotificationStatus.OMITIDO: "omitido",
}


def history_status_tone(status: RunStatus) -> str:
    """Tono del foco de estado para una ejecución del historial."""
    if status is RunStatus.EXITO:
        return "success"
    if status is RunStatus.FALLO:
        return "error"
    if status is RunStatus.EN_CURSO:
        return "warning"
    return "neutral"


def client_status_tone(view: ClusterClientView) -> str:
    """Tono del foco de estado para un equipo del clúster."""
    if view.running:
        return "warning"
    if view.online or view.is_self:
        return "success"
    return "neutral"


def matches_local_date(
    moment: datetime,
    date_from: date | None,
    date_to: date | None,
) -> bool:
    """Comprueba si la fecha local de `moment` está dentro del rango dado."""
    day = moment.astimezone().date()
    if date_from is not None and day < date_from:
        return False
    if date_to is not None and day > date_to:
        return False
    return True


def matches_status_filter(
    status: RunStatus,
    status_filter: RunStatus | None,
) -> bool:
    """Comprueba si el estado coincide con el filtro (None = todos)."""
    return status_filter is None or status is status_filter


def run_duration_seconds(run: RunRecord) -> float:
    if run.finished_at is None:
        return 0.0
    return max(0.0, (run.finished_at - run.started_at).total_seconds())


def format_history_row(run: RunRecord) -> tuple[str, ...]:
    files = f"{run.files_copied} copiados / {run.files_unchanged} sin cambios"
    if run.files_failed:
        files += f" / {run.files_failed} con error"
    return (
        format_local_short(run.started_at),
        TYPE_LABELS.get(run.run_type, run.run_type.value),
        STATUS_LABELS.get(run.status, run.status.value),
        REASON_LABELS.get(run.start_reason, run.start_reason.value),
        format_duration(run_duration_seconds(run)),
        files,
        format_bytes(run.bytes_copied),
    )


def format_history_summary(runs: Sequence[RunRecord]) -> str:
    successes = sum(1 for run in runs if run.status is RunStatus.EXITO)
    failures = sum(1 for run in runs if run.status is RunStatus.FALLO)
    running = sum(1 for run in runs if run.status is RunStatus.EN_CURSO)
    return (
        f"{len(runs)} ejecuciones: {successes} éxitos, {failures} fallos, {running} en curso."
    )


def format_notification(run: RunRecord) -> str:
    if run.notification_status is None:
        return "No aplica"
    label = NOTIFICATION_LABELS.get(run.notification_status, run.notification_status.value)
    if run.notification_error:
        return f"{label.capitalize()}: {run.notification_error}"
    return label.capitalize()


def format_run_detail(run: RunRecord) -> str:
    lines = [
        f"Trabajo: {run.job_id}",
        f"Ejecución: {run.run_id}",
        f"Tipo: {TYPE_LABELS.get(run.run_type, run.run_type.value)}",
        f"Estado: {STATUS_LABELS.get(run.status, run.status.value)}",
        f"Inicio: {format_local_datetime(run.started_at)}",
        "Fin: " + (format_local_datetime(run.finished_at) if run.finished_at else "En curso"),
        f"Duración: {format_duration(run_duration_seconds(run))}",
        f"Razón de inicio: {REASON_LABELS.get(run.start_reason, run.start_reason.value)}",
        f"Detalle del motivo: {run.reason_detail}",
    ]
    if run.scheduled_for is not None:
        lines.append(f"Hora programada original: {format_local_datetime(run.scheduled_for)}")
    lines.extend(
        [
            f"Destino: {run.destination_root}",
            "Carpetas de origen:",
        ]
    )
    if run.source_paths:
        lines.extend(f"  - {path}" for path in run.source_paths)
    else:
        lines.append("  - (sin orígenes registrados)")
    lines.extend(
        [
            f"Archivos copiados: {run.files_copied}",
            f"Archivos sin cambios: {run.files_unchanged}",
            f"Archivos con error: {run.files_failed}",
            f"Bytes copiados: {run.bytes_copied} ({format_bytes(run.bytes_copied)})",
            f"Carpeta de la ejecución: {run.run_dir or 'No disponible'}",
            f"Manifiesto: {run.manifest_path or 'No disponible'}",
        ]
    )
    if run.failed_files:
        lines.append("Archivos que no se pudieron copiar:")
        lines.extend(
            f"  - {failure.source_path}: {failure.error_type}: {failure.error_message}"
            for failure in run.failed_files
        )
    if run.error_type or run.error_message:
        lines.append(f"Error: {run.error_type or 'Error'}: {run.error_message or ''}".rstrip())
    if run.recovered:
        lines.append("Detectada como ejecución interrumpida en el siguiente arranque.")
    lines.append(f"Aviso por correo: {format_notification(run)}")
    return "\n".join(lines)


# ----------------------------------------------------------------------
# Clúster (main)
# ----------------------------------------------------------------------
def format_client_status(view: ClusterClientView) -> str:
    if view.is_self:
        return "En línea (main)" + (" · respaldo en curso" if view.running else "")
    if not view.online:
        return "Sin conexión"
    return "Respaldo en curso" if view.running else "En línea"


def format_client_row(
    view: ClusterClientView,
    last_run: RunRecord | None,
) -> tuple[str, ...]:
    alias = view.alias or "—"
    computer = view.computer_name + (" (main)" if view.is_self else "")
    if view.online and view.last_seen_at is not None and not view.running:
        connection = "Ahora" if view.is_self else format_local_short(view.last_seen_at)
    elif view.running:
        connection = "Ahora"
    elif view.last_seen_at is not None:
        connection = format_local_short(view.last_seen_at)
    else:
        connection = "—"
    if last_run is None:
        last_backup = "Sin respaldos"
    else:
        last_backup = (
            f"{format_local_short(last_run.started_at)} · "
            f"{STATUS_LABELS.get(last_run.status, last_run.status.value)}"
        )
    return (
        alias,
        computer,
        view.username,
        format_client_status(view),
        connection,
        last_backup,
    )


def format_cluster_history_row(view: ClusterRunView) -> tuple[str, ...]:
    display_name = view.alias or view.computer_name
    team = f"{display_name} ({view.username})" + (" [main]" if view.is_self else "")
    return (team, *format_history_row(view.run))


def format_cluster_run_detail(view: ClusterRunView) -> str:
    header = [
        f"Equipo: {view.computer_name}" + (" (main / este equipo)" if view.is_self else ""),
        f"Apodo: {view.alias or 'Sin apodo'}",
        f"Usuario de la computadora: {view.username}",
        f"ID del nodo: {view.node_id}",
        "",
    ]
    return "\n".join(header) + format_run_detail(view.run)


# ----------------------------------------------------------------------
# Exportación a Excel del historial (con los filtros aplicados)
# ----------------------------------------------------------------------
HISTORY_EXPORT_RUN_HEADERS: tuple[str, ...] = (
    "Inicio",
    "Fin",
    "Duración (s)",
    "Tipo",
    "Estado",
    "Razón de inicio",
    "Detalle del motivo",
    "Hora programada original",
    "Archivos copiados",
    "Archivos sin cambios",
    "Archivos con error",
    "Bytes copiados",
    "Destino",
    "Carpetas de origen",
    "Carpeta de la ejecución",
    "Manifiesto",
    "Error",
    "Archivos que no se pudieron copiar",
    "Aviso por correo",
    "Recuperada",
)
HISTORY_EXPORT_CLUSTER_HEADERS: tuple[str, ...] = (
    "Equipo",
    "Apodo",
    "Usuario",
    *HISTORY_EXPORT_RUN_HEADERS,
)


def _export_run_row(run: RunRecord) -> list[object]:
    error = ""
    if run.error_type or run.error_message:
        error = f"{run.error_type or 'Error'}: {run.error_message or ''}".strip().rstrip(":")
    failed_files = "\n".join(
        f"{failure.source_path}: {failure.error_type}: {failure.error_message}"
        for failure in run.failed_files
    )
    return [
        format_local_datetime(run.started_at),
        format_local_datetime(run.finished_at) if run.finished_at else "En curso",
        round(run_duration_seconds(run), 2),
        TYPE_LABELS.get(run.run_type, run.run_type.value),
        STATUS_LABELS.get(run.status, run.status.value),
        REASON_LABELS.get(run.start_reason, run.start_reason.value),
        run.reason_detail,
        format_local_datetime(run.scheduled_for) if run.scheduled_for else "",
        run.files_copied,
        run.files_unchanged,
        run.files_failed,
        run.bytes_copied,
        run.destination_root,
        "\n".join(run.source_paths),
        run.run_dir or "",
        run.manifest_path or "",
        error,
        failed_files,
        format_notification(run),
        "Sí" if run.recovered else "No",
    ]


def build_local_history_export(
    runs: Sequence[RunRecord],
) -> tuple[list[str], list[list[object]]]:
    headers = list(HISTORY_EXPORT_RUN_HEADERS)
    return headers, [_export_run_row(run) for run in runs]


def build_cluster_history_export(
    views: Sequence[ClusterRunView],
) -> tuple[list[str], list[list[object]]]:
    headers = list(HISTORY_EXPORT_CLUSTER_HEADERS)
    rows: list[list[object]] = []
    for view in views:
        rows.append(
            [
                view.computer_name,
                view.alias or "",
                view.username,
                *_export_run_row(view.run),
            ]
        )
    return headers, rows
