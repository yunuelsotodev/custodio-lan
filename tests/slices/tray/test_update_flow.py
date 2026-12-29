"""Pruebas del flujo de actualización de la bandeja (sin Tkinter real)."""

from __future__ import annotations

import sys
import time
import unittest

from custodio_lan.slices.updater.api import (
    UpdateError,
    UpdateInfo,
    UpdateResult,
)

try:
    import tkinter  # noqa: F401
except ImportError:  # pragma: no cover - depende del Python del sistema
    _HAS_TKINTER = False
    TrayApplication = object  # type: ignore[assignment,misc]
else:
    _HAS_TKINTER = True
    from custodio_lan.slices.tray.app import TrayApplication


def _info(
    *,
    available: bool = True,
    current: str = "abc1234",
    latest: str = "def5678",
    pending: int = 2,
    commits: tuple[str, ...] = ("def5678 Add feature", "abc1234 Previous"),
    deps: bool = False,
    local_changes: bool = False,
    dirty: bool = False,
) -> UpdateInfo:
    return UpdateInfo(
        update_available=available,
        current_revision=current,
        latest_revision=latest,
        pending_count=pending,
        commits=commits,
        branch="main",
        upstream="origin/main",
        dependencies_changed=deps,
        local_changes=local_changes,
        working_tree_dirty=dirty,
    )


class FakeService:
    def __init__(self) -> None:
        self.available = True
        self.info: UpdateInfo | None = None
        self.check_error: Exception | None = None
        self.result: UpdateResult | None = None
        self.apply_error: Exception | None = None
        self.check_calls = 0
        self.apply_calls = 0

    def is_available(self) -> bool:
        return self.available

    def check_for_updates(self) -> UpdateInfo:
        self.check_calls += 1
        if self.check_error is not None:
            raise self.check_error
        assert self.info is not None
        return self.info

    def apply_update(self) -> UpdateResult:
        self.apply_calls += 1
        if self.apply_error is not None:
            raise self.apply_error
        assert self.result is not None
        return self.result


class FakeWindow:
    def __init__(self) -> None:
        self.states: list[tuple[str, bool, bool]] = []
        self.infos: list[tuple[str, str]] = []
        self.warnings: list[tuple[str, str]] = []
        self.errors: list[tuple[str, str]] = []
        self.shown: list[str] = []
        self.confirmations: list[tuple[str, str]] = []
        self.answer = True

    def set_update_state(
        self, message: str, *, available: bool = False, busy: bool = False
    ) -> None:
        self.states.append((message, available, busy))

    def show(self, tab: str = "config") -> None:
        self.shown.append(tab)

    def show_info(self, title: str, message: str) -> None:
        self.infos.append((title, message))

    def show_warning(self, title: str, message: str) -> None:
        self.warnings.append((title, message))

    def show_error(self, title: str, message: str) -> None:
        self.errors.append((title, message))

    def ask_yes_no(self, title: str, message: str) -> bool:
        self.confirmations.append((title, message))
        return self.answer


class FakeDispatcher:
    def __init__(self) -> None:
        self.callbacks: list[object] = []

    def post(self, callback: object) -> None:
        self.callbacks.append(callback)

    def wait_and_drain(self, timeout: float = 3.0) -> None:
        deadline = time.monotonic() + timeout
        while not self.callbacks and time.monotonic() < deadline:
            time.sleep(0.01)
        if not self.callbacks:
            raise AssertionError("El hilo de trabajo no publicó ningún callback")
        while self.callbacks:
            callback = self.callbacks.pop(0)
            assert callable(callback)
            callback()


class FakeScheduler:
    def __init__(self) -> None:
        self.start_calls = 0
        self.stop_calls = 0

    def start(self) -> None:
        self.start_calls += 1

    def stop(self) -> None:
        self.stop_calls += 1


class FakeCoordinator:
    def __init__(self) -> None:
        self.is_busy = False


@unittest.skipUnless(_HAS_TKINTER, "tkinter no está disponible en este Python")
class TrayUpdateFlowTests(unittest.TestCase):
    def _make_app(self) -> tuple[TrayApplication, FakeService, FakeWindow, FakeDispatcher]:
        app = object.__new__(TrayApplication)
        service = FakeService()
        window = FakeWindow()
        dispatcher = FakeDispatcher()
        scheduler = FakeScheduler()
        coordinator = FakeCoordinator()
        notifications: list[str] = []
        app._update_service = service
        app._window = window
        app._dispatcher = dispatcher
        app._scheduler = scheduler
        app._coordinator = coordinator
        app._update_check_running = False
        app._update_apply_running = False
        app._latest_update = None
        app._notified_update_revision = None
        app._restart_requested = False
        app._closing = False
        app._update_timer_id = None
        app._notify = lambda message, title="custodio-lan": notifications.append(message)
        app.test_notifications = notifications  # type: ignore[attr-defined]
        app.test_shutdown_calls = 0  # type: ignore[attr-defined]
        app.test_scheduler = scheduler  # type: ignore[attr-defined]

        def fake_shutdown() -> None:
            app.test_shutdown_calls += 1  # type: ignore[attr-defined]

        app.shutdown = fake_shutdown  # type: ignore[method-assign]
        return app, service, window, dispatcher

    def test_background_check_detects_update_and_notifies_once_per_revision(self) -> None:
        app, service, window, dispatcher = self._make_app()
        service.info = _info()
        app._start_update_check(manual=False)
        dispatcher.wait_and_drain()
        self.assertFalse(app._update_check_running)
        message, available, busy = window.states[-1]
        self.assertTrue(available)
        self.assertFalse(busy)
        self.assertIn("Actualización disponible: 2 cambio(s) nuevo(s)", message)
        self.assertIn("abc1234 → def5678", message)
        self.assertIn("Add feature", message)
        self.assertEqual(len(app.test_notifications), 1)  # type: ignore[attr-defined]
        self.assertEqual(app._latest_update, service.info)

        # La misma revisión no vuelve a notificar.
        app._start_update_check(manual=False)
        dispatcher.wait_and_drain()
        self.assertEqual(len(app.test_notifications), 1)  # type: ignore[attr-defined]
        # Una revisión nueva sí notifica.
        service.info = _info(current="def5678", latest="9999999", pending=1)
        app._start_update_check(manual=False)
        dispatcher.wait_and_drain()
        self.assertEqual(len(app.test_notifications), 2)  # type: ignore[attr-defined]

        # Al quedar al día se desactiva el botón de actualizar.
        service.info = _info(
            available=False,
            current="9999999",
            latest="9999999",
            pending=0,
            commits=(),
        )
        app._start_update_check(manual=False)
        dispatcher.wait_and_drain()
        message, available, busy = window.states[-1]
        self.assertFalse(available)
        self.assertFalse(busy)
        self.assertIn("al día", message)
        self.assertIn("9999999", message)

    def test_local_changes_are_detected_and_can_restart_app_to_sync(self) -> None:
        app, service, window, dispatcher = self._make_app()
        service.info = _info(
            available=True,
            current="5882208",
            latest="5882208",
            pending=0,
            commits=(),
            local_changes=True,
            dirty=True,
        )
        app._start_update_check(manual=False)
        dispatcher.wait_and_drain()
        message, available, busy = window.states[-1]
        self.assertTrue(available)
        self.assertFalse(busy)
        self.assertIn("cambios locales en el código", message)
        self.assertIn("Actualizar ahora", message)
        self.assertEqual(len(app.test_notifications), 1)  # type: ignore[attr-defined]
        self.assertIn("cambios locales", app.test_notifications[0])  # type: ignore[attr-defined]

        service.result = UpdateResult(
            updated=True,
            previous_revision="5882208",
            new_revision="5882208",
            dependencies_changed=False,
            local_changes=True,
        )
        app._request_apply_update()
        self.assertEqual(len(window.confirmations), 1)
        confirmation = window.confirmations[0][1]
        self.assertIn("cambios locales", confirmation)
        self.assertIn("sin ejecutar git pull", confirmation)
        self.assertIn("No hay commits nuevos en origin", confirmation)
        dispatcher.wait_and_drain()
        self.assertTrue(app.restart_requested)
        self.assertEqual(app.test_shutdown_calls, 1)  # type: ignore[attr-defined]
        self.assertIn("Cambios locales cargados", window.infos[-1][1])

    def test_local_changes_plus_remote_changes_offer_sync(self) -> None:
        app, service, window, dispatcher = self._make_app()
        service.info = _info(local_changes=True, dirty=True)
        app._start_update_check(manual=True)
        dispatcher.wait_and_drain()
        message, available, _busy = window.states[-1]
        self.assertTrue(available)
        self.assertIn("cambios locales en el código", message)
        self.assertIn("en origin", message)

    def test_check_errors_are_quiet_in_background_and_warn_when_manual(self) -> None:
        app, service, window, dispatcher = self._make_app()
        service.check_error = UpdateError("sin conexión con el remoto")
        app._start_update_check(manual=False)
        dispatcher.wait_and_drain()
        self.assertEqual(window.warnings, [])
        self.assertIn("sin conexión con el remoto", window.states[-1][0])
        self.assertFalse(window.states[-1][1])

        app._start_update_check(manual=True)
        dispatcher.wait_and_drain()
        self.assertEqual(len(window.warnings), 1)
        self.assertIn("sin conexión con el remoto", window.warnings[0][1])

    def test_non_git_folder_is_reported_without_running_git(self) -> None:
        app, service, window, _dispatcher = self._make_app()
        service.available = False
        app._start_update_check(manual=True)
        self.assertEqual(service.check_calls, 0)
        self.assertIn("no es un repositorio Git", window.states[-1][0])
        self.assertFalse(window.states[-1][1])
        self.assertEqual(len(window.warnings), 1)

    def test_apply_without_pending_update_only_informs(self) -> None:
        app, service, window, _dispatcher = self._make_app()
        app._request_apply_update()
        self.assertEqual(service.apply_calls, 0)
        self.assertEqual(window.confirmations, [])
        self.assertIn("No hay ninguna actualización pendiente", window.infos[-1][1])

    def test_apply_blocked_while_backup_or_check_is_running(self) -> None:
        app, service, window, _dispatcher = self._make_app()
        app._latest_update = _info()
        service.result = UpdateResult(True, "abc1234", "def5678", False)
        app._coordinator.is_busy = True  # type: ignore[attr-defined]
        app._request_apply_update()
        self.assertEqual(service.apply_calls, 0)
        self.assertIn("Respaldo en curso", window.infos[-1][0])
        self.assertIn("history", window.shown)

        app._coordinator.is_busy = False  # type: ignore[attr-defined]
        app._update_check_running = True
        app._request_apply_update()
        self.assertEqual(service.apply_calls, 0)
        self.assertIn("Espera a que termine la comprobación", window.infos[-1][1])

    def test_cancelled_confirmation_does_not_stop_scheduler_or_apply(self) -> None:
        app, service, window, _dispatcher = self._make_app()
        app._latest_update = _info()
        service.result = UpdateResult(True, "abc1234", "def5678", False)
        window.answer = False
        app._request_apply_update()
        self.assertEqual(len(window.confirmations), 1)
        self.assertEqual(service.apply_calls, 0)
        self.assertEqual(app.test_scheduler.stop_calls, 0)  # type: ignore[attr-defined]
        self.assertFalse(app.test_shutdown_calls)  # type: ignore[attr-defined]

    def test_successful_update_requests_restart_and_shuts_down(self) -> None:
        app, service, window, dispatcher = self._make_app()
        app._latest_update = _info()
        service.result = UpdateResult(True, "abc1234", "def5678", False)
        app._request_apply_update()
        self.assertEqual(len(window.confirmations), 1)
        self.assertIn("Add feature", window.confirmations[0][1])
        self.assertIn("No se modificarán la configuración", window.confirmations[0][1])
        self.assertEqual(app.test_scheduler.stop_calls, 1)  # type: ignore[attr-defined]
        self.assertTrue(app._update_apply_running)
        self.assertEqual(window.states[-1][0], "Aplicando actualización…")
        self.assertTrue(window.states[-1][2])

        dispatcher.wait_and_drain()
        self.assertFalse(app._update_apply_running)
        self.assertTrue(app.restart_requested)
        self.assertEqual(app.test_shutdown_calls, 1)  # type: ignore[attr-defined]
        self.assertEqual(app.test_scheduler.start_calls, 0)  # type: ignore[attr-defined]
        self.assertIn("se reiniciará", window.infos[-1][1])
        self.assertIn("def5678", window.infos[-1][1])

    def test_dependency_change_update_restarts_and_recommends_installer(self) -> None:
        app, service, window, dispatcher = self._make_app()
        app._latest_update = _info(deps=True)
        service.result = UpdateResult(True, "abc1234", "def5678", True)
        app._request_apply_update()
        self.assertIn("modifica dependencias o instaladores", window.confirmations[0][1])
        dispatcher.wait_and_drain()
        self.assertTrue(app.restart_requested)
        self.assertEqual(app.test_shutdown_calls, 1)  # type: ignore[attr-defined]
        self.assertEqual(app.test_scheduler.start_calls, 0)  # type: ignore[attr-defined]
        installer = (
            "custodio-lan-installer.command"
            if sys.platform == "darwin"
            else "custodio-lan.cmd"
        )
        self.assertIn(installer, window.warnings[-1][1])
        self.assertIn("se reiniciará ahora", window.warnings[-1][1])
        self.assertFalse(window.states[-1][1])

    def test_update_does_not_interrupt_backup_started_while_applying(self) -> None:
        app, service, window, dispatcher = self._make_app()
        app._latest_update = _info()
        service.result = UpdateResult(True, "abc1234", "def5678", False)
        app._request_apply_update()
        app._coordinator.is_busy = True  # type: ignore[attr-defined]
        dispatcher.wait_and_drain()
        self.assertFalse(app.restart_requested)
        self.assertEqual(app.test_shutdown_calls, 0)  # type: ignore[attr-defined]
        self.assertEqual(app.test_scheduler.start_calls, 1)  # type: ignore[attr-defined]
        self.assertIn("respaldo en curso", window.warnings[-1][1])
        self.assertIn("vuelve a abrir", window.warnings[-1][1])

    def test_apply_error_restarts_scheduler_and_keeps_update_available(self) -> None:
        app, service, window, dispatcher = self._make_app()
        app._latest_update = _info()
        service.apply_error = UpdateError("Hay cambios locales sin confirmar")
        app._request_apply_update()
        dispatcher.wait_and_drain()
        self.assertFalse(app._update_apply_running)
        self.assertFalse(app.restart_requested)
        self.assertEqual(app.test_shutdown_calls, 0)  # type: ignore[attr-defined]
        self.assertEqual(app.test_scheduler.start_calls, 1)  # type: ignore[attr-defined]
        self.assertIn("cambios locales sin confirmar", window.errors[-1][1])
        self.assertTrue(window.states[-1][1])

    def test_apply_with_nothing_new_does_not_restart(self) -> None:
        app, service, window, dispatcher = self._make_app()
        app._latest_update = _info()
        service.result = UpdateResult(False, "def5678", "def5678", False)
        app._request_apply_update()
        dispatcher.wait_and_drain()
        self.assertFalse(app.restart_requested)
        self.assertEqual(app.test_scheduler.start_calls, 1)  # type: ignore[attr-defined]
        self.assertIn("ya estaba en la última versión", window.states[-1][0])

    def test_exit_is_blocked_while_applying_update(self) -> None:
        app, _service, window, _dispatcher = self._make_app()
        app._update_apply_running = True
        app._request_exit()
        self.assertIn("Hay una actualización en curso", window.warnings[-1][1])
        self.assertEqual(app.test_scheduler.stop_calls, 0)  # type: ignore[attr-defined]


if __name__ == "__main__":
    unittest.main()
