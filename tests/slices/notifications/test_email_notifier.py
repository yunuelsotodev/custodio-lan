"""Pruebas del correo de fallo y del transporte SMTP (sin red real)."""

from __future__ import annotations

import smtplib
import ssl
import unittest
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from unittest.mock import MagicMock, patch

from custodio_lan.slices.history.api import FileFailure
from custodio_lan.slices.notifications.api import (
    EmailSendError,
    FailureReport,
    SmtpConfig,
    SmtpFailureNotifier,
    SmtplibTransport,
    build_failure_email,
)


def _config(**overrides: object) -> SmtpConfig:
    values: dict[str, object] = {
        "host": "smtp.ejemplo.com",
        "port": 587,
        "security": "starttls",
        "username": "usuario",
        "password": "SECRETO-SMTP-123",
        "from_address": "avisos@ejemplo.com",
        "to_address": "destino@ejemplo.com",
        "timeout_seconds": 10,
    }
    values.update(overrides)
    return SmtpConfig(**values)  # type: ignore[arg-type]


def _report() -> FailureReport:
    tz = timezone(timedelta(hours=1))
    started = datetime(2027, 1, 4, 20, 0, 5, tzinfo=tz)
    return FailureReport(
        job_id="respaldo-semanal",
        run_type="diferencial",
        started_at=started,
        finished_at=started + timedelta(seconds=12),
        scheduled_for=datetime(2027, 1, 4, 20, 0, tzinfo=tz),
        reason_detail="La aplicación no estaba en ejecución a la hora programada.",
        destination_root="\\\\NAS\\Respaldos",
        sources=("C:\\Datos", "D:\\Fotos"),
        error_type="BackupCopyError",
        error_message="No se pudo copiar el archivo",
        run_dir="\\\\NAS\\Respaldos\\20270104_200005_diferencial",
    )


class _RecordingTransport:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.calls: list[tuple[SmtpConfig, EmailMessage]] = []

    def send(self, config: SmtpConfig, message: EmailMessage) -> None:
        if self.error is not None:
            raise self.error
        self.calls.append((config, message))


class EmailMessageTests(unittest.TestCase):
    def test_failure_email_contains_context_and_no_secret(self) -> None:
        config = _config()
        report = _report()
        message = build_failure_email(config, report)
        self.assertEqual(message["From"], "avisos@ejemplo.com")
        self.assertEqual(message["To"], "destino@ejemplo.com")
        self.assertIn("Falló el respaldo diferencial", message["Subject"])
        self.assertIn("04/01/2027 20:00", message["Subject"])
        body = message.get_content()
        self.assertIn('El respaldo "respaldo-semanal" ha fallado.', body)
        self.assertIn("Tipo de respaldo: diferencial", body)
        self.assertIn("Hora programada original: 04/01/2027 20:00:00 +0100", body)
        self.assertIn("Detalle del motivo de inicio: La aplicación no estaba en ejecución", body)
        self.assertIn("Causa: BackupCopyError: No se pudo copiar el archivo", body)
        self.assertIn("C:\\Datos", body)
        self.assertIn("D:\\Fotos", body)
        self.assertIn("\\\\NAS\\Respaldos", body)
        self.assertIn("20270104_200005_diferencial", body)
        self.assertNotIn("SECRETO-SMTP-123", body)
        self.assertNotIn("SECRETO-SMTP-123", message["Subject"])

    def test_failure_email_lists_files_that_could_not_be_copied(self) -> None:
        from dataclasses import replace

        failure = FileFailure(
            source_path="C:\\Datos\\bloqueado.txt",
            relative_path="bloqueado.txt",
            error_type="BackupCopyError",
            error_message="Permiso denegado",
        )
        message = build_failure_email(
            _config(), replace(_report(), failed_files=(failure,))
        )
        body = message.get_content()
        self.assertIn("Archivos que no se pudieron copiar (1):", body)
        self.assertIn(
            "  - C:\\Datos\\bloqueado.txt: BackupCopyError: Permiso denegado", body
        )

    def test_notifier_delivers_message_to_transport(self) -> None:
        transport = _RecordingTransport()
        notifier = SmtpFailureNotifier(transport)
        config = _config()
        notifier.send_failure(config, _report())
        self.assertEqual(len(transport.calls), 1)
        sent_config, message = transport.calls[0]
        self.assertEqual(sent_config, config)
        self.assertEqual(message["To"], "destino@ejemplo.com")

    def test_notifier_propagates_transport_error(self) -> None:
        transport = _RecordingTransport(EmailSendError("SMTP caído"))
        notifier = SmtpFailureNotifier(transport)
        with self.assertRaises(EmailSendError):
            notifier.send_failure(_config(), _report())


class SmtplibTransportTests(unittest.TestCase):
    def _message(self) -> EmailMessage:
        return build_failure_email(_config(), _report())

    def test_starttls_login_and_send(self) -> None:
        fake_client = MagicMock()
        with patch("custodio_lan.slices.notifications.email_notifier.smtplib.SMTP", return_value=fake_client) as smtp_cls:
            SmtplibTransport().send(_config(security="starttls"), self._message())
        smtp_cls.assert_called_once_with("smtp.ejemplo.com", 587, timeout=10)
        self.assertEqual(fake_client.ehlo.call_count, 2)
        fake_client.starttls.assert_called_once()
        fake_client.login.assert_called_once_with("usuario", "SECRETO-SMTP-123")
        fake_client.send_message.assert_called_once()
        args, kwargs = fake_client.send_message.call_args
        self.assertEqual(kwargs["from_addr"], "avisos@ejemplo.com")
        self.assertEqual(kwargs["to_addrs"], ["destino@ejemplo.com"])
        fake_client.quit.assert_called_once()

    def test_ssl_without_username_does_not_login(self) -> None:
        fake_client = MagicMock()
        with patch("custodio_lan.slices.notifications.email_notifier.smtplib.SMTP_SSL", return_value=fake_client) as smtp_cls:
            SmtplibTransport().send(_config(security="ssl", username="", password=None), self._message())
        smtp_cls.assert_called_once()
        kwargs = smtp_cls.call_args.kwargs
        self.assertEqual(kwargs["timeout"], 10)
        self.assertIsInstance(kwargs["context"], ssl.SSLContext)
        fake_client.login.assert_not_called()
        fake_client.starttls.assert_not_called()
        fake_client.send_message.assert_called_once()

    def test_plain_security(self) -> None:
        fake_client = MagicMock()
        with patch("custodio_lan.slices.notifications.email_notifier.smtplib.SMTP", return_value=fake_client) as smtp_cls:
            SmtplibTransport().send(_config(security="none"), self._message())
        smtp_cls.assert_called_once_with("smtp.ejemplo.com", 587, timeout=10)
        fake_client.starttls.assert_not_called()
        fake_client.send_message.assert_called_once()

    def test_smtp_error_is_wrapped_without_password(self) -> None:
        fake_client = MagicMock()
        fake_client.login.side_effect = smtplib.SMTPAuthenticationError(535, b"credenciales rechazadas")
        with patch("custodio_lan.slices.notifications.email_notifier.smtplib.SMTP", return_value=fake_client):
            with self.assertRaises(EmailSendError) as ctx:
                SmtplibTransport().send(_config(), self._message())
        self.assertIn("No se pudo enviar el correo", str(ctx.exception))
        self.assertNotIn("SECRETO-SMTP-123", str(ctx.exception))
        fake_client.quit.assert_called_once()

    def test_password_is_redacted_even_if_server_echoes_it(self) -> None:
        fake_client = MagicMock()
        fake_client.login.side_effect = smtplib.SMTPAuthenticationError(
            535, b"credencial SECRETO-SMTP-123 rechazada"
        )
        with patch("custodio_lan.slices.notifications.email_notifier.smtplib.SMTP", return_value=fake_client):
            with self.assertRaises(EmailSendError) as ctx:
                SmtplibTransport().send(_config(), self._message())
        self.assertNotIn("SECRETO-SMTP-123", str(ctx.exception))
        self.assertIn("***", str(ctx.exception))

    def test_connection_error_is_wrapped(self) -> None:
        with patch("custodio_lan.slices.notifications.email_notifier.smtplib.SMTP", side_effect=OSError("red inaccesible")):
            with self.assertRaises(EmailSendError) as ctx:
                SmtplibTransport().send(_config(), self._message())
        self.assertIn("red inaccesible", str(ctx.exception))

    def test_unknown_security_raises_before_connecting(self) -> None:
        with patch("custodio_lan.slices.notifications.email_notifier.smtplib.SMTP") as smtp_cls:
            with self.assertRaises(EmailSendError):
                SmtplibTransport().send(_config(security="raro"), self._message())
        smtp_cls.assert_not_called()


if __name__ == "__main__":
    unittest.main()
