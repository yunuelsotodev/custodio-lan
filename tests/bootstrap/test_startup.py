"""Pruebas del arranque: primera ejecución si falta configuración o rol."""

from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from tests.support import FakeClock, FakeSecretProtector
from gestor_backups.bootstrap.app import _first_run
from gestor_backups.slices.settings.api import (
    AppSettings,
    ClusterSettings,
    NodeRole,
    ScheduleSettings,
    SettingsService,
    SmtpSettings,
    SourceFolder,
    VersionedConfigRepository,
)


class FirstRunTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.root = Path(self._temp.name)
        self.source = self.root / "Datos"
        self.source.mkdir()
        (self.root / "NAS").mkdir()
        clock = FakeClock(datetime(2027, 1, 4, 19, 0, tzinfo=timezone.utc))
        self.settings = SettingsService(
            VersionedConfigRepository(self.root / "config"), FakeSecretProtector(), clock
        )

    def _candidate(self, role: NodeRole | None) -> AppSettings:
        return AppSettings(
            sources=(SourceFolder("src-1", str(self.source)),),
            nas_base_path=str(self.root / "NAS"),
            destination_folder_name="PC-1",
            schedule=ScheduleSettings(weekday=0, at_time="20:00"),
            smtp=SmtpSettings(
                host="smtp.ejemplo.com",
                from_address="avisos@ejemplo.com",
                to_address="destino@ejemplo.com",
            ),
            cluster=ClusterSettings(role=role, port=8765),
        )

    def test_first_run_without_config_or_role(self) -> None:
        self.assertTrue(_first_run(self.settings))
        self.settings.save(
            self._candidate(NodeRole.USER), new_cluster_key="clave-1"
        )
        self.assertFalse(_first_run(self.settings))

    def test_saved_config_without_cluster_role_requires_asking_again(self) -> None:
        self.settings.save(self._candidate(NodeRole.MAIN), new_cluster_key="clave-1")
        config_file = self.root / "config" / "config-v0001.json"
        payload = json.loads(config_file.read_text(encoding="utf-8"))
        payload["settings"].pop("cluster", None)
        config_file.write_text(json.dumps(payload), encoding="utf-8")
        self.assertTrue(_first_run(self.settings))


if __name__ == "__main__":
    unittest.main()
