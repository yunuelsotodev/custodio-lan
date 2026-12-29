"""Aplicación de bandeja del sistema (pystray) + ventana Tkinter."""

from __future__ import annotations

import logging
import sys
import threading
import tkinter as tk
from pathlib import Path

import pystray
from PIL import Image
from tkinter import messagebox

from custodio_lan.shared.paths import default_data_dir
from custodio_lan.slices.autostart.api import AutostartController
from custodio_lan.slices.backups.api import (
    BackupCoordinator,
    ManualRunStatus,
    RunResult,
)
from custodio_lan.slices.cluster.api import ClusterService
from custodio_lan.slices.history.api import HistoryService
from custodio_lan.slices.scheduling.api import SchedulerService
from custodio_lan.slices.settings.api import AppSettings, SettingsService
from custodio_lan.slices.uninstall.api import UninstallLauncher
from custodio_lan.slices.tray.dispatcher import UiDispatcher
from custodio_lan.slices.tray.window import SettingsWindow
from custodio_lan.slices.updater.api import (
    UpdateError,
    UpdateInfo,
    UpdateResult,
    UpdateService,
)

logger = logging.getLogger(__name__)

_ICON_PATH = Path(__file__).resolve().parents[2] / "assets" / "icon.png"
_UPDATE_INITIAL_DELAY_MS = 5000
_UPDATE_INTERVAL_MS = 6 * 60 * 60 * 1000


class TrayApplication:
    """Coordina la bandeja, la ventana Tkinter y el ciclo de vida de la app."""

    def __init__(
        self,
        settings_service: SettingsService,
        history_service: HistoryService,
        coordinator: BackupCoordinator,
        scheduler: SchedulerService,
        cluster_service: ClusterService,
        uninstall_launcher: UninstallLauncher,
        autostart: AutostartController,
        autostart_command: str,
        first_run: bool,
        update_service: UpdateService | None = None,
    ) -> None:
        self._settings_service = settings_service
        self._history_service = history_service
        self._coordinator = coordinator
        self._scheduler = scheduler
        self._cluster_service = cluster_service
        self._uninstall_launcher = uninstall_launcher
        self._autostart = autostart
        self._autostart_command = autostart_command
        self._first_run = first_run
        self._update_service = update_service
        self._update_check_running = False
        self._update_apply_running = False
        self._latest_update: UpdateInfo | None = None
        self._notified_update_revision: str | None = None
        self._restart_requested = False
        self._update_timer_id: str | None = None

        self._root = tk.Tk()
        self._root.withdraw()
        self._root.report_callback_exception = self._report_callback_exception
        self._dispatcher = UiDispatcher(self._root)
        self._window = SettingsWindow(
            root=self._root,
            settings_service=settings_service,
            history_service=history_service,
            coordinator=coordinator,
            cluster_service=cluster_service,
            autostart=autostart,
            autostart_command=autostart_command,
            on_saved=self._on_settings_saved,
            on_check_updates=self._request_update_check,
            on_apply_update=self._request_apply_update,
        )
        self._icon = self._build_icon()
        self._tray_thread: threading.Thread | None = None
        self._closing = False
        self._coordinator.add_listener(self._on_run_finished)

    # ------------------------------------------------------------------
    # Construcción de la bandeja
    # ------------------------------------------------------------------
    def _load_icon_image(self) -> Image.Image:
        try:
            with Image.open(_ICON_PATH) as image:
                return image.convert("RGBA").copy()
        except Exception:
            logger.exception("No se pudo cargar el icono %s; se usa un icono de respaldo", _ICON_PATH)
            fallback = Image.new("RGBA", (64, 64), (29, 78, 216, 255))
            return fallback

    def _build_icon(self) -> pystray.Icon:
        menu = pystray.Menu(
            pystray.MenuItem(
                "Abrir configuración", self._tray_open_config, default=True
            ),
            pystray.MenuItem("Ver historial", self._tray_open_history),
            pystray.MenuItem("Ejecutar respaldo ahora", self._tray_run_now),
            pystray.MenuItem("Detener respaldo", self._tray_stop_backup),
            pystray.MenuItem("Buscar actualizaciones", self._tray_check_updates),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Desinstalar custodio-lan", self._tray_uninstall),
            pystray.MenuItem("Salir", self._tray_exit),
        )
        return pystray.Icon(
            "custodio_lan",
            self._load_icon_image(),
            "custodio-lan",
            menu,
        )

    def _notify(self, message: str, title: str = "custodio-lan") -> None:
        try:
            self._icon.notify(message, title)
        except Exception:
            logger.debug("No se pudo mostrar la notificación de bandeja", exc_info=True)

    # ------------------------------------------------------------------
    # Callbacks de la bandeja (hilo pystray)
    # ------------------------------------------------------------------
    def _tray_open_config(self, _icon: object = None, _item: object = None) -> None:
        self._dispatcher.post(lambda: self._window.show("config"))

    def _tray_open_history(self, _icon: object = None, _item: object = None) -> None:
        self._dispatcher.post(lambda: self._window.show("history"))

    def _tray_run_now(self, _icon: object = None, _item: object = None) -> None:
        if self._update_apply_running:
            self._notify("Hay una actualización en curso. Espera a que termine.")
            return
        status = self._coordinator.submit_manual()
        if status is ManualRunStatus.ACEPTADO:
            self._notify("Respaldo iniciado en segundo plano.")
        elif status is ManualRunStatus.OCUPADO:
            self._notify("Ya hay un respaldo en curso. Espera a que termine.")
        else:
            self._notify("Configura primero el respaldo antes de ejecutarlo.")
            self._dispatcher.post(lambda: self._window.show("config"))

    def _tray_stop_backup(self, _icon: object = None, _item: object = None) -> None:
        self._dispatcher.post(self._window.request_stop_backup)

    def _tray_check_updates(self, _icon: object = None, _item: object = None) -> None:
        def open_and_check() -> None:
            self._window.show("config")
            self._request_update_check()

        self._dispatcher.post(open_and_check)

    def _tray_uninstall(self, _icon: object = None, _item: object = None) -> None:
        self._dispatcher.post(self._request_uninstall)

    def _tray_exit(self, _icon: object = None, _item: object = None) -> None:
        self._dispatcher.post(self._request_exit)

    @property
    def restart_requested(self) -> bool:
        """Indica si se cerró la app para reiniciarla tras una actualización."""
        return self._restart_requested

    # ------------------------------------------------------------------
    # Actualizaciones (hilo de interfaz + hilo de trabajo)
    # ------------------------------------------------------------------
    def _schedule_update_check(self, delay_ms: int) -> None:
        if self._closing:
            return
        try:
            self._update_timer_id = self._root.after(delay_ms, self._on_update_timer)
        except tk.TclError:
            self._update_timer_id = None

    def _on_update_timer(self) -> None:
        self._update_timer_id = None
        if self._closing:
            return
        self._start_update_check(manual=False)
        self._schedule_update_check(_UPDATE_INTERVAL_MS)

    def _request_update_check(self) -> None:
        if not self._closing:
            self._start_update_check(manual=True)

    def _start_update_check(self, *, manual: bool) -> None:
        service = self._update_service
        if service is None:
            self._window.set_update_state(
                "Actualizaciones no disponibles en esta instalación.",
                available=False,
                busy=False,
            )
            return
        if not service.is_available():
            message = (
                "No se puede actualizar automáticamente: la carpeta del programa "
                "no es un repositorio Git."
            )
            self._window.set_update_state(message, available=False, busy=False)
            if manual:
                self._window.show_warning("Buscar actualizaciones", message)
            return
        if self._update_apply_running:
            if manual:
                self._window.set_update_state(
                    "Aplicando actualización; espera a que termine…",
                    available=False,
                    busy=True,
                )
            return
        if self._update_check_running:
            if manual:
                self._window.set_update_state(
                    "Comprobando si hay cambios nuevos…",
                    available=False,
                    busy=True,
                )
            return
        self._update_check_running = True
        self._window.set_update_state(
            "Comprobando si hay cambios nuevos…", available=False, busy=True
        )

        def worker() -> None:
            info: UpdateInfo | None = None
            error: str | None = None
            try:
                info = service.check_for_updates()
            except UpdateError as exc:
                error = str(exc)
            except Exception as exc:
                logger.exception("Error inesperado comprobando actualizaciones")
                error = f"Error inesperado: {exc}"
            self._dispatcher.post(lambda: self._on_update_checked(info, error, manual))

        threading.Thread(
            target=worker, name="comprobar-actualizaciones", daemon=True
        ).start()

    def _on_update_checked(
        self,
        info: UpdateInfo | None,
        error: str | None,
        manual: bool,
    ) -> None:
        self._update_check_running = False
        if self._closing:
            return
        if error is not None or info is None:
            detail = error or "Respuesta vacía al comprobar actualizaciones"
            logger.warning("No se pudo comprobar actualizaciones: %s", detail)
            previous = self._latest_update
            still_available = bool(previous and previous.update_available)
            self._window.set_update_state(
                f"No se pudo comprobar si hay actualizaciones: {detail}",
                available=still_available,
                busy=False,
            )
            if manual:
                self._window.show_warning(
                    "Buscar actualizaciones",
                    f"No se pudo comprobar si hay actualizaciones:\n{detail}",
                )
            return
        self._latest_update = info
        if info.update_available:
            if info.local_changes and info.pending_count > 0:
                state_text = (
                    f"Hay {info.pending_count} cambio(s) nuevo(s) en origin y cambios "
                    "locales en el código sin aplicar. Pulsa «Actualizar ahora» para "
                    "sincronizar la aplicación."
                )
                notification = (
                    f"Hay una actualización disponible ({info.pending_count} cambios) y "
                    "cambios locales en el código. Abre la configuración para actualizar."
                )
            elif info.local_changes:
                state_text = (
                    "Hay cambios locales en el código sin aplicar en la aplicación en "
                    "ejecución. Pulsa «Actualizar ahora» para reiniciar la app y cargar "
                    "la versión actual."
                )
                notification = (
                    "Hay cambios locales en el código. Abre la configuración para reiniciar "
                    "la aplicación y cargarlos."
                )
            else:
                subject = f" — {info.commits[0]}" if info.commits else ""
                state_text = (
                    f"Actualización disponible: {info.pending_count} cambio(s) nuevo(s) "
                    f"({info.current_revision} → {info.latest_revision}){subject}."
                )
                notification = (
                    f"Hay una actualización disponible ({info.pending_count} cambios). "
                    "Abre la configuración para actualizarla."
                )
            self._window.set_update_state(state_text, available=True, busy=False)
            notification_key = (
                f"{info.latest_revision}|{info.current_revision}|"
                f"{'local' if info.local_changes else 'remote'}"
            )
            if self._notified_update_revision != notification_key:
                self._notified_update_revision = notification_key
                self._notify(notification)
            return
        self._notified_update_revision = None
        self._window.set_update_state(
            f"La aplicación está al día (versión {info.current_revision}).",
            available=False,
            busy=False,
        )

    def _request_apply_update(self) -> None:
        if self._closing or self._update_apply_running:
            return
        service = self._update_service
        if service is None or not service.is_available():
            self._window.show_warning(
                "Actualizar aplicación",
                "La carpeta del programa no es un repositorio Git; "
                "no se puede actualizar automáticamente.",
            )
            return
        if self._update_check_running:
            self._window.show_info(
                "Actualizar aplicación",
                "Espera a que termine la comprobación de cambios.",
            )
            return
        if self._coordinator.is_busy:
            self._window.show("history")
            self._window.show_info(
                "Respaldo en curso",
                "Hay un respaldo en curso. Espera a que termine antes de actualizar.",
            )
            return
        info = self._latest_update
        if info is None or not info.update_available:
            self._window.show_info(
                "Actualizar aplicación",
                "No hay ninguna actualización pendiente. "
                "Pulsa «Buscar actualizaciones» para comprobarlo.",
            )
            return
        installer = (
            "custodio-lan-installer.command"
            if sys.platform == "darwin"
            else "custodio-lan.cmd"
        )
        if info.pending_count > 0:
            commits_text = (
                "\n".join(f"• {commit}" for commit in info.commits) or "• (sin detalle)"
            )
            changes_block = (
                "Se aplicarán estos cambios nuevos del repositorio:\n\n"
                f"{commits_text}\n\n"
                f"Versión actual: {info.current_revision}\n"
                f"Versión nueva: {info.latest_revision}"
            )
        else:
            changes_block = (
                "No hay commits nuevos en origin.\n\n"
                f"Versión en disco: {info.current_revision}"
            )
        if info.local_changes and info.pending_count == 0:
            changes_block += (
                "\n\nSe detectaron cambios locales en el código: la aplicación se "
                "reiniciará para cargar la versión actual sin ejecutar git pull."
            )
        elif info.local_changes:
            changes_block += (
                "\n\nTambién se detectaron cambios locales en el código; la aplicación "
                "se reiniciará para cargarlos."
            )
        if info.dependencies_changed:
            dependency_note = (
                "Esta actualización modifica dependencias o instaladores. La aplicación "
                f"se reiniciará al terminar; si no arranca o falla algo, vuelve a ejecutar {installer}."
            )
        else:
            dependency_note = (
                "La aplicación se reiniciará automáticamente al terminar para usar la nueva versión."
            )
        message = (
            f"{changes_block}\n\n"
            f"{dependency_note}\n\n"
            "No se modificarán la configuración, el historial, los logs ni los "
            "respaldos del NAS."
        )
        if not self._window.ask_yes_no("Actualizar aplicación", message):
            return
        self._scheduler.stop()
        self._update_apply_running = True
        self._window.set_update_state(
            "Aplicando actualización…", available=False, busy=True
        )

        def worker() -> None:
            result: UpdateResult | None = None
            error: str | None = None
            try:
                result = service.apply_update()
            except UpdateError as exc:
                error = str(exc)
            except Exception as exc:
                logger.exception("Error inesperado aplicando la actualización")
                error = f"Error inesperado: {exc}"
            self._dispatcher.post(lambda: self._on_update_applied(result, error))

        threading.Thread(target=worker, name="aplicar-actualizacion", daemon=True).start()

    def _on_update_applied(
        self, result: UpdateResult | None, error: str | None
    ) -> None:
        self._update_apply_running = False
        if self._closing:
            return
        if error is not None or result is None:
            detail = error or "Respuesta vacía al aplicar la actualización"
            self._scheduler.start()
            logger.warning("No se pudo aplicar la actualización: %s", detail)
            still_available = bool(self._latest_update and self._latest_update.update_available)
            self._window.set_update_state(
                f"No se pudo aplicar la actualización: {detail}",
                available=still_available,
                busy=False,
            )
            self._window.show_error(
                "Actualizar aplicación",
                f"No se pudo aplicar la actualización:\n{detail}",
            )
            return
        if not result.updated:
            self._latest_update = None
            self._scheduler.start()
            self._window.set_update_state(
                f"La aplicación ya estaba en la última versión ({result.new_revision}).",
                available=False,
                busy=False,
            )
            return
        self._latest_update = None
        if self._coordinator.is_busy:
            self._scheduler.start()
            self._window.set_update_state(
                f"Actualización aplicada ({result.new_revision}); hay un respaldo en curso. "
                "Cuando termine, cierra y vuelve a abrir la app.",
                available=False,
                busy=False,
            )
            self._window.show_warning(
                "Actualizar aplicación",
                f"El código se actualizó a la versión {result.new_revision}, pero hay un "
                "respaldo en curso.\n\nCuando termine el respaldo, cierra y vuelve a abrir "
                "custodio-lan para usar la nueva versión.",
            )
            return
        self._restart_requested = True
        self._window.set_update_state(
            f"Actualización aplicada ({result.new_revision}). Reiniciando la aplicación…",
            available=False,
            busy=True,
        )
        local_only = (
            result.local_changes and result.previous_revision == result.new_revision
        )
        if result.dependencies_changed:
            installer = (
                "custodio-lan-installer.command"
                if sys.platform == "darwin"
                else "custodio-lan.cmd"
            )
            self._window.show_warning(
                "Actualizar aplicación",
                f"Actualización aplicada a la versión {result.new_revision}. "
                "Esta actualización modificó dependencias o instaladores.\n\n"
                f"Si la aplicación no arranca o falla algo, vuelve a ejecutar {installer}. "
                "La aplicación se reiniciará ahora para usar la nueva versión.",
            )
        elif local_only:
            self._window.show_info(
                "Actualizar aplicación",
                "Cambios locales cargados. La aplicación se reiniciará ahora para usar "
                "el código actual.",
            )
        else:
            self._window.show_info(
                "Actualizar aplicación",
                f"Actualización aplicada a la versión {result.new_revision}. "
                "La aplicación se reiniciará ahora para usar la nueva versión.",
            )
        self.shutdown()

    # ------------------------------------------------------------------
    # Hilo de interfaz (Tkinter)
    # ------------------------------------------------------------------
    def _request_exit(self) -> None:
        if self._update_apply_running:
            self._window.show_warning(
                "Actualización en curso",
                "Hay una actualización en curso. Espera a que termine para salir.",
            )
            return
        # Se detiene primero el planificador para que no pueda encolar un
        # respaldo nuevo justo después de comprobar si hay trabajo en curso.
        self._scheduler.stop()
        if self._coordinator.is_busy:
            self._scheduler.start()
            self._window.show("history")
            self._window.show_info(
                "Respaldo en curso",
                "Hay un respaldo en curso. Espera a que termine para salir; "
                "así se evita dejarlo interrumpido.",
            )
            return
        self.shutdown()

    def _request_uninstall(self) -> None:
        if self._update_apply_running:
            self._window.show_warning(
                "Actualización en curso",
                "Hay una actualización en curso. Espera a que termine antes de desinstalar.",
            )
            return
        if self._coordinator.is_busy:
            self._window.show("history")
            self._window.show_info(
                "Respaldo en curso",
                "Hay un respaldo en curso. Espera a que termine antes de desinstalar.",
            )
            return
        self._window.show("config")
        program_folder = str(self._uninstall_launcher.project_root)
        preserved_data = str(default_data_dir())
        if sys.platform == "darwin":
            removed_integration = "el inicio automático (LaunchAgent)"
            closing_note = (
                "La aplicación se cerrará y se eliminará la carpeta del programa. "
                "¿Quieres continuar?"
            )
        else:
            removed_integration = (
                "el inicio automático, la regla de firewall y los accesos directos estándar"
            )
            closing_note = (
                "La aplicación se cerrará y Windows pedirá permisos de administrador. "
                "¿Quieres continuar?"
            )
        message = (
            "Se eliminarán la carpeta del programa (incluido .venv, código y lanzadores) "
            f"y {removed_integration}:\n\n"
            f"{program_folder}\n\n"
            "Se conservarán intactos:\n"
            f"• La configuración, el historial y los logs en {preserved_data}\n"
            "• Todos los respaldos guardados en el NAS\n\n"
            f"{closing_note}"
        )
        if not self._window.ask_yes_no("Desinstalar custodio-lan", message):
            return
        try:
            self._uninstall_launcher.launch()
        except Exception as exc:
            logger.exception("No se pudo iniciar el desinstalador")
            self._window.show_error(
                "Desinstalar custodio-lan",
                f"No se pudo iniciar el desinstalador:\n{exc}",
            )
            return
        self.shutdown()

    def _on_settings_saved(self, _settings: AppSettings) -> None:
        self._scheduler.notify()
        self._cluster_service.notify()

    def _on_run_finished(self, result: RunResult) -> None:
        # Un user empuja su historial actualizado al main en cuanto termina.
        self._cluster_service.notify()

        def update() -> None:
            self._window.refresh_history()
            if result.succeeded:
                self._notify(
                    f"Respaldo {result.run_type.value} completado: "
                    f"{result.files_copied} archivos copiados."
                )
            elif result.error_type == "BackupCancelledError":
                self._notify(
                    "Respaldo detenido por el usuario. Se conservan los archivos parciales."
                )
            else:
                self._notify(
                    "El respaldo falló. Revisa el correo de aviso y el historial."
                )

        self._dispatcher.post(update)

    def _report_callback_exception(self, exc_type: object, exc_value: object, exc_tb: object) -> None:
        logger.error(
            "Error no controlado en la interfaz",
            exc_info=(exc_type, exc_value, exc_tb),  # type: ignore[arg-type]
        )
        try:
            messagebox.showerror(
                "custodio-lan",
                f"Ha ocurrido un error inesperado en la interfaz:\n{exc_value}",
                parent=self._root,
            )
        except tk.TclError:
            pass

    # ------------------------------------------------------------------
    # Ciclo de vida
    # ------------------------------------------------------------------
    def _post_tray_failure(self) -> None:
        if self._closing:
            return

        def recover() -> None:
            self._window.show("config")
            self._window.show_warning(
                "Bandeja del sistema",
                "No se pudo iniciar la bandeja del sistema. La ventana seguirá "
                "disponible, pero revisa el registro de la aplicación.",
            )

        self._dispatcher.post(recover)

    def _run_tray_loop(self) -> None:
        try:
            self._icon.run()
        except Exception:
            logger.exception("La bandeja del sistema se detuvo inesperadamente")
            self._post_tray_failure()

    def _post_startup(self) -> None:
        if self._first_run:
            # Lo primero que se pregunta es el rol: main o usuario.
            self._window.show("connection")

    def run(self) -> None:
        self._dispatcher.start()
        if sys.platform == "darwin":
            # En macOS pystray debe integrarse con el runloop de Cocoa que
            # conduce Tkinter en el hilo principal (run_detached).
            try:
                self._icon.run_detached()
            except Exception:
                logger.exception("No se pudo iniciar la bandeja de macOS")
                self._post_tray_failure()
        else:
            self._tray_thread = threading.Thread(
                target=self._run_tray_loop, name="bandeja-sistema", daemon=True
            )
            self._tray_thread.start()
        self._root.after(120, self._post_startup)
        self._schedule_update_check(_UPDATE_INITIAL_DELAY_MS)
        self._root.mainloop()

    def shutdown(self) -> None:
        if self._closing:
            return
        self._closing = True
        if self._update_timer_id is not None:
            try:
                self._root.after_cancel(self._update_timer_id)
            except tk.TclError:
                pass
            self._update_timer_id = None
        try:
            self._scheduler.stop()
        except Exception:
            logger.exception("Error deteniendo el planificador")
        try:
            self._coordinator.shutdown(timeout=5.0)
        except Exception:
            logger.exception("Error deteniendo el trabajador de respaldos")
        try:
            self._cluster_service.stop()
        except Exception:
            logger.exception("Error deteniendo el servicio de clúster")
        try:
            self._icon.stop()
        except Exception:
            logger.exception("Error deteniendo la bandeja")
        thread = self._tray_thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=2.0)
        self._dispatcher.stop()
        try:
            self._root.quit()
            self._root.destroy()
        except tk.TclError:
            pass
