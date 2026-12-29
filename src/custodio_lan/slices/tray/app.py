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

logger = logging.getLogger(__name__)

_ICON_PATH = Path(__file__).resolve().parents[2] / "assets" / "icon.png"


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
        status = self._coordinator.submit_manual()
        if status is ManualRunStatus.ACEPTADO:
            self._notify("Respaldo iniciado en segundo plano.")
        elif status is ManualRunStatus.OCUPADO:
            self._notify("Ya hay un respaldo en curso. Espera a que termine.")
        else:
            self._notify("Configura primero el respaldo antes de ejecutarlo.")
            self._dispatcher.post(lambda: self._window.show("config"))

    def _tray_uninstall(self, _icon: object = None, _item: object = None) -> None:
        self._dispatcher.post(self._request_uninstall)

    def _tray_exit(self, _icon: object = None, _item: object = None) -> None:
        self._dispatcher.post(self._request_exit)

    # ------------------------------------------------------------------
    # Hilo de interfaz (Tkinter)
    # ------------------------------------------------------------------
    def _request_exit(self) -> None:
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
        self._root.mainloop()

    def shutdown(self) -> None:
        if self._closing:
            return
        self._closing = True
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
