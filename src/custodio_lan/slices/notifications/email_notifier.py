"""Construcción y envío del correo de aviso ante fallos."""

from __future__ import annotations

import logging
import smtplib
import ssl
from datetime import datetime
from email.message import EmailMessage
from typing import Protocol

from custodio_lan.slices.notifications.models import (
    EmailSendError,
    FailureReport,
    SmtpConfig,
)

logger = logging.getLogger(__name__)
_RUN_TYPE_LABELS = {"completo": "completo", "diferencial": "diferencial"}


def _format_moment(moment: datetime | None) -> str:
    if moment is None:
        return "No disponible"
    return moment.strftime("%d/%m/%Y %H:%M:%S %z")


def build_failure_email(config: SmtpConfig, report: FailureReport) -> EmailMessage:
    """Construye el correo en español sin incluir secretos."""
    type_label = _RUN_TYPE_LABELS.get(report.run_type, report.run_type)
    subject_date = report.started_at.strftime("%d/%m/%Y %H:%M")
    message = EmailMessage()
    message["Subject"] = (
        f"[custodio-lan] Falló el respaldo {type_label} — {subject_date}"
    )
    message["From"] = config.from_address
    message["To"] = config.to_address

    sources_text = "\n".join(f"  - {path}" for path in report.sources) or "  - (sin orígenes)"
    lines = [
        "Hola,",
        "",
        f'El respaldo "{report.job_id}" ha fallado.',
        "",
        f"Tipo de respaldo: {type_label}",
        f"Inicio: {_format_moment(report.started_at)}",
        f"Fin: {_format_moment(report.finished_at)}",
    ]
    if report.scheduled_for is not None:
        lines.append(f"Hora programada original: {_format_moment(report.scheduled_for)}")
    lines.extend(
        [
            f"Detalle del motivo de inicio: {report.reason_detail}",
            f"Destino: {report.destination_root}",
            "Carpetas de origen:",
            sources_text,
            "",
            f"Causa: {report.error_type}: {report.error_message}",
        ]
    )
    if report.failed_files:
        lines.extend(
            [
                "",
                f"Archivos que no se pudieron copiar ({len(report.failed_files)}):",
            ]
        )
        lines.extend(
            f"  - {failure.source_path}: {failure.error_type}: {failure.error_message}"
            for failure in report.failed_files
        )
    if report.run_dir:
        lines.append(f"Carpeta de la ejecución fallida (no se borra): {report.run_dir}")
    lines.extend(
        [
            "",
            "Los archivos parciales de la ejecución fallida se conservan sin borrar.",
            "Revisa el historial en la aplicación para más detalles.",
            "",
            "— custodio-lan",
        ]
    )
    message.set_content("\n".join(lines), charset="utf-8")
    return message


class EmailTransport(Protocol):
    """Transporte de envío inyectable."""

    def send(self, config: SmtpConfig, message: EmailMessage) -> None:
        """Envía el mensaje o lanza EmailSendError."""


class SmtplibTransport:
    """Transporte SMTP real con STARTTLS, SSL o sin cifrado y timeouts."""

    def send(self, config: SmtpConfig, message: EmailMessage) -> None:
        client: smtplib.SMTP | None = None
        try:
            context = ssl.create_default_context()
            if config.security == "ssl":
                client = smtplib.SMTP_SSL(
                    config.host,
                    config.port,
                    timeout=config.timeout_seconds,
                    context=context,
                )
            elif config.security in ("starttls", "none"):
                client = smtplib.SMTP(
                    config.host,
                    config.port,
                    timeout=config.timeout_seconds,
                )
                if config.security == "starttls":
                    client.ehlo()
                    client.starttls(context=context)
                    client.ehlo()
            else:
                raise EmailSendError(f"Modo de seguridad SMTP no soportado: {config.security}")

            if config.username:
                client.login(config.username, config.password or "")
            client.send_message(
                message,
                from_addr=config.from_address,
                to_addrs=[config.to_address],
            )
        except EmailSendError:
            raise
        except (smtplib.SMTPException, OSError, ssl.SSLError, TimeoutError) as exc:
            detail = str(exc).replace("\n", " ").strip() or type(exc).__name__
            if config.password:
                detail = detail.replace(config.password, "***")
            raise EmailSendError(f"No se pudo enviar el correo: {detail[:500]}") from exc
        finally:
            if client is not None:
                try:
                    client.quit()
                except Exception:
                    try:
                        client.close()
                    except Exception:
                        pass


class SmtpFailureNotifier:
    """Notificador de fallos por correo electrónico."""

    def __init__(self, transport: EmailTransport | None = None) -> None:
        self._transport = transport or SmtplibTransport()

    def send_failure(self, config: SmtpConfig, report: FailureReport) -> None:
        message = build_failure_email(config, report)
        self._transport.send(config, message)
        logger.info(
            "Correo de fallo enviado para la ejecución %s (%s)",
            report.job_id,
            report.run_type,
        )
