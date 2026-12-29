"""Pruebas del slice de configuración versionada."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

from tests.support import FakeClock, FakeSecretProtector
from gestor_backups.slices.settings.api import (
    AppSettings,
    ClusterSettings,
    NasSettings,
    NodeRole,
    ScheduleSettings,
    SettingsError,
    SettingsService,
    SettingsValidationError,
    SmtpSecurity,
    SmtpSettings,
    SourceFolder,
    VersionedConfigRepository,
)
from gestor_backups.slices.settings.adapters.dpapi import DpapiSecretProtector


class SettingsServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.root = Path(self._temp.name)
        self.source_a = self.root / "Documentos"
        self.source_b = self.root / "Fotos"
        self.source_a.mkdir()
        self.source_b.mkdir()
        self.destination = self.root / "NAS" / "Respaldos"
        self.clock = FakeClock(datetime(2026, 12, 29, 10, 0, tzinfo=timezone.utc))
        self.service = SettingsService(
            VersionedConfigRepository(self.root / "config"),
            FakeSecretProtector(),
            self.clock,
        )

    def _candidate(self, **changes: object) -> AppSettings:
        base = AppSettings(
            job_id="respaldo-semanal",
            sources=(
                SourceFolder("src-aaaa", str(self.source_a)),
                SourceFolder("src-bbbb", str(self.source_b)),
            ),
            destination_root=str(self.destination),
            schedule=ScheduleSettings(weekday=0, at_time="20:00"),
            smtp=SmtpSettings(
                host="smtp.ejemplo.com",
                port=587,
                security=SmtpSecurity.STARTTLS,
                username="usuario",
                password_protected=None,
                from_address="avisos@ejemplo.com",
                to_address="usuario@ejemplo.com",
                timeout_seconds=30,
            ),
            cluster=ClusterSettings(
                role=NodeRole.USER,
                node_id="node-test",
                main_host="",
                port=8765,
                key_protected=FakeSecretProtector().protect("cluster-key"),
            ),
        )
        return replace(base, **changes)

    def test_first_save_creates_v0001_and_activates_schedule(self) -> None:
        saved = self.service.save(self._candidate(), new_smtp_password="secreto-smtp")
        self.assertIsNotNone(saved.saved_at)
        self.assertEqual(saved.schedule.activated_at, "2026-12-29T10:00:00+00:00")
        config_dir = self.root / "config"
        files = sorted(path.name for path in config_dir.iterdir())
        self.assertEqual(files, ["config-v0001.json"])
        payload = json.loads((config_dir / "config-v0001.json").read_text(encoding="utf-8"))
        self.assertEqual(payload["config_version"], 1)
        self.assertEqual(payload["settings"]["schedule"]["weekday"], 0)
        self.assertEqual(payload["settings"]["schedule"]["at_time"], "20:00")
        loaded = self.service.load()
        self.assertEqual(loaded.schedule.weekday, 0)
        self.assertEqual(
            self.service.reveal_smtp_password(loaded.smtp),
            "secreto-smtp",
        )

    def test_password_is_never_stored_in_plain_text(self) -> None:
        self.service.save(self._candidate(), new_smtp_password="ClaveSuperSecreta123")
        raw = (self.root / "config" / "config-v0001.json").read_text(encoding="utf-8")
        self.assertNotIn("ClaveSuperSecreta123", raw)
        loaded = self.service.load()
        self.assertTrue(loaded.smtp.password_protected.startswith("fake-protected:"))

    def test_second_save_creates_new_version_and_preserves_previous(self) -> None:
        saved = self.service.save(self._candidate(), new_smtp_password="uno")
        first_path = self.root / "config" / "config-v0001.json"
        first_bytes = first_path.read_bytes()
        self.clock.advance(3600)
        changed = replace(saved, destination_folder_name="otra")
        second = self.service.save(changed)
        self.assertEqual(
            sorted(path.name for path in (self.root / "config").iterdir()),
            ["config-v0001.json", "config-v0002.json"],
        )
        self.assertEqual(first_path.read_bytes(), first_bytes)
        self.assertEqual(
            self.service.load().destination_root,
            str(self.root / "NAS" / "otra"),
        )
        # Cambiar solo el destino no reinicia la activación de la programación.
        self.assertEqual(second.schedule.activated_at, "2026-12-29T10:00:00+00:00")
        self.assertNotEqual(second.saved_at, "2026-12-29T10:00:00+00:00")

    def test_existing_password_is_kept_when_blank(self) -> None:
        saved = self.service.save(self._candidate(), new_smtp_password="original")
        protected = saved.smtp.password_protected
        again = self.service.save(saved)
        self.assertEqual(again.smtp.password_protected, protected)
        self.assertEqual(self.service.reveal_smtp_password(again.smtp), "original")

    def test_new_password_replaces_previous_version(self) -> None:
        saved = self.service.save(self._candidate(), new_smtp_password="original")
        updated = self.service.save(saved, new_smtp_password="nueva-clave")
        self.assertNotEqual(updated.smtp.password_protected, saved.smtp.password_protected)
        self.assertEqual(self.service.reveal_smtp_password(updated.smtp), "nueva-clave")

    def test_schedule_change_renews_activation_only_when_time_or_day_changes(self) -> None:
        first = self.service.save(self._candidate(), new_smtp_password="x")
        activation = first.schedule.activated_at
        self.clock.advance(3600)

        same_schedule = replace(first, schedule=replace(first.schedule, at_time="20:00"))
        second = self.service.save(same_schedule)
        self.assertEqual(second.schedule.activated_at, activation)

        self.clock.advance(3600)
        new_time = replace(second, schedule=ScheduleSettings(weekday=0, at_time="21:30"))
        third = self.service.save(new_time)
        self.assertEqual(third.schedule.activated_at, "2026-12-29T12:00:00+00:00")

        self.clock.advance(60)
        new_day = replace(third, schedule=ScheduleSettings(weekday=2, at_time="21:30"))
        fourth = self.service.save(new_day)
        self.assertEqual(fourth.schedule.activated_at, "2026-12-29T12:01:00+00:00")

    def test_numeric_time_is_normalized_and_does_not_reset_activation(self) -> None:
        first = self.service.save(
            replace(self._candidate(), schedule=ScheduleSettings(weekday=0, at_time="9:05")),
            new_smtp_password="x",
        )
        self.assertEqual(first.schedule.at_time, "09:05")
        self.clock.advance(3600)
        second = self.service.save(
            replace(first, schedule=replace(first.schedule, at_time="09:05"))
        )
        self.assertEqual(second.schedule.activated_at, first.schedule.activated_at)

    def test_validation_errors_do_not_write_new_version(self) -> None:
        bad_cases = [
            replace(self._candidate(), sources=()),
            replace(self._candidate(), destination_root=""),
            replace(self._candidate(), schedule=ScheduleSettings(weekday=None, at_time="20:00")),
            replace(self._candidate(), schedule=ScheduleSettings(weekday=0, at_time="25:99")),
            replace(
                self._candidate(),
                smtp=replace(self._candidate().smtp, to_address="no-es-correo"),
            ),
            replace(
                self._candidate(),
                smtp=replace(self._candidate().smtp, host=""),
            ),
            replace(
                self._candidate(),
                # destino dentro de un origen
                nas_base_path=str(self.source_a),
                destination_folder_name="Respaldos",
            ),
            replace(
                self._candidate(),
                sources=(
                    SourceFolder("src-1", str(self.source_a)),
                    SourceFolder("src-2", str(self.source_a)),
                ),
            ),
        ]
        for candidate in bad_cases:
            with self.subTest(candidate=candidate):
                with self.assertRaises(SettingsValidationError):
                    self.service.save(candidate, new_smtp_password="x")
        self.assertFalse((self.root / "config").exists())

    def test_password_required_when_username_present(self) -> None:
        candidate = self._candidate()
        with self.assertRaises(SettingsValidationError) as ctx:
            self.service.save(candidate)
        self.assertTrue(any("contraseña" in message.lower() for message in ctx.exception.errors))
        self.assertFalse((self.root / "config").exists())

    def test_empty_username_clears_password(self) -> None:
        saved = self.service.save(self._candidate(), new_smtp_password="x")
        no_auth = replace(saved, smtp=replace(saved.smtp, username=""))
        updated = self.service.save(no_auth)
        self.assertIsNone(updated.smtp.password_protected)
        self.assertIsNone(self.service.reveal_smtp_password(updated.smtp))

    def test_missing_source_folder_is_rejected(self) -> None:
        candidate = replace(
            self._candidate(),
            sources=(SourceFolder("src-1", str(self.root / "no-existe")),),
        )
        with self.assertRaises(SettingsValidationError):
            self.service.save(candidate, new_smtp_password="x")

    def test_nas_credentials_are_optional_protected_and_preserved(self) -> None:
        unc_destination = r"\\NAS\Respaldos\GestorBackups"
        candidate = replace(
            self._candidate(),
            destination_root=unc_destination,
            nas=NasSettings(username="usuario-nas"),
        )
        saved = self.service.save(
            candidate,
            new_smtp_password="x",
            new_nas_password="ClaveNASSecreta456",
        )
        self.assertEqual(saved.destination_root, unc_destination)
        self.assertEqual(saved.nas.username, "usuario-nas")
        self.assertIsNotNone(saved.nas.password_protected)
        raw = (self.root / "config" / "config-v0001.json").read_text(encoding="utf-8")
        self.assertNotIn("ClaveNASSecreta456", raw)
        self.assertEqual(self.service.reveal_nas_password(saved.nas), "ClaveNASSecreta456")

        # Dejar la contraseña vacía conserva la protegida existente.
        self.clock.advance(60)
        kept = self.service.save(saved)
        self.assertEqual(kept.nas.password_protected, saved.nas.password_protected)
        self.assertEqual(self.service.reveal_nas_password(kept.nas), "ClaveNASSecreta456")

        # Vaciar el usuario del NAS elimina el secreto de la versión nueva.
        self.clock.advance(60)
        cleared = self.service.save(replace(kept, nas=NasSettings(username="")))
        self.assertIsNone(cleared.nas.password_protected)
        self.assertIsNone(self.service.reveal_nas_password(cleared.nas))

    def test_nas_without_password_uses_blank_secret(self) -> None:
        candidate = replace(
            self._candidate(),
            nas_base_path=r"\\NAS\Respaldos",
            destination_folder_name="Invitado",
            nas=NasSettings(username="invitado"),
        )
        saved = self.service.save(candidate, new_smtp_password="x")
        self.assertEqual(saved.destination_root, r"\\NAS\Respaldos\Invitado")
        self.assertEqual(saved.nas.username, "invitado")
        self.assertIsNone(saved.nas.password_protected)
        self.assertIsNone(self.service.reveal_nas_password(saved.nas))

    def test_nas_credentials_require_unc_destination(self) -> None:
        candidate = replace(
            self._candidate(),
            destination_root=str(self.destination),  # ruta local / unidad montada
            nas=NasSettings(username="usuario-nas"),
        )
        with self.assertRaises(SettingsValidationError) as ctx:
            self.service.save(candidate, new_nas_password="x")
        self.assertTrue(any("UNC" in message for message in ctx.exception.errors))
        self.assertFalse((self.root / "config").exists())

    def test_nas_password_without_username_is_rejected(self) -> None:
        candidate = replace(
            self._candidate(),
            nas_base_path=r"\\NAS\Respaldos",
            destination_folder_name="Invitado",
            nas=NasSettings(username=""),
        )
        with self.assertRaises(SettingsValidationError) as ctx:
            self.service.save(
                candidate, new_smtp_password="x", new_nas_password="clave-sin-usuario"
            )
        self.assertTrue(any("usuario del NAS" in message for message in ctx.exception.errors))
        self.assertFalse((self.root / "config").exists())

    def test_smtp_password_without_username_is_rejected(self) -> None:
        candidate = replace(
            self._candidate(),
            smtp=replace(self._candidate().smtp, username=""),
        )
        with self.assertRaises(SettingsValidationError) as ctx:
            self.service.save(candidate, new_smtp_password="clave-sin-usuario")
        self.assertTrue(any("usuario SMTP" in message for message in ctx.exception.errors))
        self.assertFalse((self.root / "config").exists())

    def test_invalid_unc_destination_is_rejected(self) -> None:
        candidate = replace(self._candidate(), destination_root=r"\\NAS")
        with self.assertRaises(SettingsValidationError) as ctx:
            self.service.save(candidate, new_smtp_password="x")
        self.assertTrue(any("UNC" in message for message in ctx.exception.errors))

    def test_legacy_config_without_nas_section_loads_blank_credentials(self) -> None:
        saved = self.service.save(self._candidate(), new_smtp_password="x")
        config_dir = self.root / "config"
        payload = json.loads((config_dir / "config-v0001.json").read_text(encoding="utf-8"))
        payload["settings"].pop("nas", None)
        (config_dir / "config-v0001.json").write_text(json.dumps(payload), encoding="utf-8")
        loaded = self.service.load()
        self.assertEqual(loaded.nas, NasSettings())
        self.assertEqual(loaded.destination_root, saved.destination_root)

    def test_destination_is_composed_from_base_path_and_folder_name(self) -> None:
        unc_candidate = replace(
            self._candidate(),
            nas_base_path=r"\\NAS\Respaldos",
            destination_folder_name="  PC-Sergio  ",
        )
        saved = self.service.save(unc_candidate, new_smtp_password="x")
        self.assertEqual(saved.nas_base_path, r"\\NAS\Respaldos")
        self.assertEqual(saved.destination_folder_name, "PC-Sergio")
        self.assertEqual(saved.destination_root, r"\\NAS\Respaldos\PC-Sergio")
        raw = (self.root / "config" / "config-v0001.json").read_text(encoding="utf-8")
        self.assertIn('"destination_folder_name": "PC-Sergio"', raw)

        local_candidate = replace(
            self._candidate(),
            nas_base_path=str(self.root / "NAS"),
            destination_folder_name="Equipo Local",
        )
        local_saved = self.service.save(local_candidate, new_smtp_password="x")
        self.assertEqual(
            local_saved.destination_root, str(self.root / "NAS" / "Equipo Local")
        )

    def test_invalid_destination_folder_names_are_rejected(self) -> None:
        for bad_name in ("", "..", "a/b", "a\\b", "CON", "nombre.", "a:b", "x" * 101):
            with self.subTest(bad_name=bad_name):
                candidate = replace(
                    self._candidate(),
                    nas_base_path=str(self.root / "NAS"),
                    destination_folder_name=bad_name,
                )
                with self.assertRaises(SettingsValidationError):
                    self.service.save(candidate, new_smtp_password="x")

    def test_legacy_single_field_destination_is_migrated(self) -> None:
        saved = self.service.save(self._candidate(), new_smtp_password="x")
        self.assertEqual(saved.nas_base_path, str(self.root / "NAS"))
        self.assertEqual(saved.destination_folder_name, "Respaldos")
        self.assertEqual(saved.destination_root, str(self.destination))

    def test_role_main_generates_key_and_clears_main_host(self) -> None:
        candidate = replace(
            self._candidate(),
            cluster=ClusterSettings(
                role=NodeRole.MAIN,
                node_id="",
                main_host="ignorado.ejemplo",
                port=8765,
            ),
        )
        saved = self.service.save(candidate, new_smtp_password="x", new_cluster_key="clave-main-123")
        self.assertEqual(saved.cluster.role, NodeRole.MAIN)
        self.assertEqual(saved.cluster.main_host, "")
        self.assertTrue(saved.cluster.node_id)
        self.assertEqual(self.service.reveal_cluster_key(saved.cluster), "clave-main-123")
        raw = (self.root / "config" / "config-v0001.json").read_text(encoding="utf-8")
        self.assertNotIn("clave-main-123", raw)

        second = self.service.save(saved)
        self.assertEqual(second.cluster.node_id, saved.cluster.node_id)
        self.assertEqual(second.cluster.key_protected, saved.cluster.key_protected)

    def test_user_role_requires_cluster_key_and_accepts_blank_or_valid_host(self) -> None:
        base = replace(self._candidate(), cluster=ClusterSettings(role=NodeRole.USER, port=8765))
        with self.assertRaises(SettingsValidationError) as ctx:
            self.service.save(base, new_smtp_password="x")
        self.assertTrue(any("clave de conexión" in message.lower() for message in ctx.exception.errors))

        saved = self.service.save(base, new_smtp_password="x", new_cluster_key="clave-user")
        self.assertEqual(saved.cluster.main_host, "")
        self.assertEqual(self.service.reveal_cluster_key(saved.cluster), "clave-user")

        bad_host = replace(
            saved,
            cluster=replace(saved.cluster, main_host="http://192.168.1.10"),
        )
        with self.assertRaises(SettingsValidationError) as ctx:
            self.service.save(bad_host)
        self.assertTrue(any("dirección del main" in message for message in ctx.exception.errors))

        good_host = replace(saved, cluster=replace(saved.cluster, main_host="192.168.1.50"))
        saved_host = self.service.save(good_host)
        self.assertEqual(saved_host.cluster.main_host, "192.168.1.50")
        self.assertEqual(self.service.reveal_cluster_key(saved_host.cluster), "clave-user")

    def test_missing_role_is_rejected(self) -> None:
        candidate = replace(self._candidate(), cluster=ClusterSettings())
        with self.assertRaises(SettingsValidationError) as ctx:
            self.service.save(candidate, new_smtp_password="x")
        self.assertTrue(any("main o usuario" in message for message in ctx.exception.errors))

    def test_legacy_config_without_cluster_section_loads_without_role(self) -> None:
        self.service.save(self._candidate(), new_smtp_password="x")
        config_dir = self.root / "config"
        payload = json.loads((config_dir / "config-v0001.json").read_text(encoding="utf-8"))
        payload["settings"].pop("cluster", None)
        (config_dir / "config-v0001.json").write_text(json.dumps(payload), encoding="utf-8")
        loaded = self.service.load()
        self.assertIsNone(loaded.cluster.role)
        self.assertEqual(loaded.cluster.port, 8765)

    def test_corrupt_latest_config_raises_settings_error(self) -> None:
        config_dir = self.root / "config"
        config_dir.mkdir()
        (config_dir / "config-v0001.json").write_text("{corrupto", encoding="utf-8")
        with self.assertRaises(SettingsError):
            self.service.load()

    def test_unsupported_schema_version_is_rejected(self) -> None:
        config_dir = self.root / "config"
        config_dir.mkdir()
        payload = {
            "config_version": 1,
            "settings": {
                "schema_version": 99,
                "job_id": "respaldo-semanal",
                "sources": [],
                "destination_root": "",
                "schedule": {},
                "smtp": {},
            },
        }
        (config_dir / "config-v0001.json").write_text(json.dumps(payload), encoding="utf-8")
        with self.assertRaises(SettingsError):
            self.service.load()


@unittest.skipUnless(sys.platform == "win32", "DPAPI solo existe en Windows")
class DpapiSecretProtectorTests(unittest.TestCase):
    def test_roundtrip_and_wrong_blob(self) -> None:
        protector = DpapiSecretProtector()
        protected = protector.protect("clave-smtp-ñ-123")
        self.assertNotIn("clave-smtp", protected)
        self.assertEqual(protector.unprotect(protected), "clave-smtp-ñ-123")
        with self.assertRaises(SettingsError):
            protector.unprotect("esto-no-es-base64-valido!!!")

    def test_empty_password_rejected(self) -> None:
        protector = DpapiSecretProtector()
        with self.assertRaises(SettingsError):
            protector.protect("")


if __name__ == "__main__":
    unittest.main()
