"""Composition root de custodio-lan."""

from __future__ import annotations

import logging
import sys
from pathlib import Path

from custodio_lan.bootstrap.single_instance import SingleInstanceGuard, show_message_box
from custodio_lan.shared.clock import SystemClock
from custodio_lan.shared.identity import computer_identity
from custodio_lan.shared.logging_setup import configure_logging
from custodio_lan.shared.paths import default_data_dir
from custodio_lan.shared.time_utils import parse_iso
from custodio_lan.slices.autostart.api import (
    AutostartController,
    MacAutostart,
    NoopAutostart,
    WindowsAutostart,
    build_autostart_command,
)
from custodio_lan.slices.backups.api import (
    BackupCoordinator,
    BackupJobSpec,
    BackupRunner,
    NasCredentials,
    SourceSpec,
    WindowsSmbAuthenticator,
)
from custodio_lan.slices.cluster.api import (
    DEFAULT_DISCOVERY_PORT,
    DEFAULT_HEARTBEAT_SECONDS,
    DEFAULT_OFFLINE_AFTER_SECONDS,
    ClusterConfig,
    ClusterRole,
    ClusterService,
    ClusterStore,
)
from custodio_lan.slices.history.api import HistoryService, JsonlHistoryStore
from custodio_lan.slices.notifications.api import SmtpConfig, SmtpFailureNotifier
from custodio_lan.slices.scheduling.api import (
    SchedulerJob,
    SchedulerService,
    ScheduleStateStore,
)
from custodio_lan.slices.settings.api import (
    AppSettings,
    NodeRole,
    SettingsError,
    SettingsService,
    VersionedConfigRepository,
    parse_clock_time,
)
from custodio_lan.slices.settings.adapters.dpapi import DpapiSecretProtector
from custodio_lan.slices.settings.adapters.keychain import MacKeychainSecretProtector
from custodio_lan.slices.settings.ports import SecretProtector
from custodio_lan.slices.uninstall.api import UninstallLauncher
from custodio_lan.slices.updater.api import UpdateError, UpdateService, launch_new_instance

logger = logging.getLogger(__name__)

_INSTANCE_MUTEX = "Local\\custodio-lanInstanciaUnica"


def _project_root() -> Path:
    return Path(__file__).resolve().parents[3]


def _windows_autostart_command() -> str:
    project_root = _project_root()
    launcher = project_root / "custodio-lan.pyw"
    executable = Path(sys.executable)
    if executable.name.lower() == "python.exe":
        candidate = executable.with_name("pythonw.exe")
        if candidate.is_file():
            executable = candidate
    return build_autostart_command(executable, launcher)


def _mac_launch_arguments() -> tuple[str, str]:
    project_root = _project_root()
    launcher = project_root / "custodio-lan.pyw"
    venv_python = project_root / ".venv" / "bin" / "python"
    executable = venv_python if venv_python.is_file() else Path(sys.executable)
    # No se resuelve el symlink de .venv/bin/python: resolverlo apuntaría al
    # Python base del framework y se perdería el entorno virtual.
    return str(executable.absolute()), str(launcher.absolute())


def _autostart_setup() -> tuple[AutostartController, str]:
    if sys.platform == "win32":
        return WindowsAutostart(), _windows_autostart_command()
    if sys.platform == "darwin":
        return MacAutostart(_mac_launch_arguments()), ""
    return NoopAutostart(), ""


def _secret_protector() -> SecretProtector:
    if sys.platform == "win32":
        return DpapiSecretProtector()
    if sys.platform == "darwin":
        return MacKeychainSecretProtector()
    raise SettingsError("custodio-lan solo está soportado en Windows 10/11 y macOS")


def _first_run(settings_service: SettingsService) -> bool:
    """La ventana se abre si no hay configuración o falta elegir rol main/user."""
    try:
        loaded = settings_service.load()
    except SettingsError:
        logger.exception("La configuración guardada no se pudo leer; se abrirá la ventana")
        return True
    return loaded.saved_at is None or loaded.cluster.role is None


def _run_application(data_dir: Path) -> tuple[int, bool]:
    clock = SystemClock()
    settings_service = SettingsService(
        VersionedConfigRepository(data_dir / "config"),
        _secret_protector(),
        clock,
    )
    history_service = HistoryService(
        JsonlHistoryStore(data_dir / "history" / "events.jsonl"),
        clock,
    )

    def job_provider() -> BackupJobSpec | None:
        try:
            settings = settings_service.load()
        except SettingsError:
            logger.exception("Configuración inválida; no se puede preparar el respaldo")
            return None
        if not settings.saved_at or not settings.sources or not settings.destination_root:
            return None
        nas_credentials = NasCredentials()
        if settings.nas.username:
            nas_credentials = NasCredentials(
                username=settings.nas.username,
                password=settings_service.reveal_nas_password(settings.nas),
            )
        return BackupJobSpec(
            job_id=settings.job_id,
            sources=tuple(
                SourceSpec(source.source_id, Path(source.path))
                for source in settings.sources
            ),
            destination_root=Path(settings.destination_root),
            nas_credentials=nas_credentials,
        )

    def email_config_provider() -> SmtpConfig | None:
        settings = settings_service.load()
        smtp = settings.smtp
        if not smtp.host or not smtp.from_address or not smtp.to_address:
            return None
        password = settings_service.reveal_smtp_password(smtp)
        return SmtpConfig(
            host=smtp.host,
            port=smtp.port,
            security=smtp.security.value,
            username=smtp.username,
            password=password,
            from_address=smtp.from_address,
            to_address=smtp.to_address,
            timeout_seconds=smtp.timeout_seconds,
        )

    def schedule_provider() -> SchedulerJob | None:
        try:
            settings: AppSettings = settings_service.load()
        except SettingsError:
            logger.exception("Configuración inválida; planificador en espera")
            return None
        schedule = settings.schedule
        if not settings.saved_at or not schedule.is_complete() or not schedule.activated_at:
            return None
        if schedule.weekday is None or schedule.at_time is None:
            return None
        try:
            at_time = parse_clock_time(schedule.at_time)
            activated_at = parse_iso(schedule.activated_at)
        except ValueError:
            logger.exception("Programación inválida en la configuración; planificador en espera")
            return None
        return SchedulerJob(
            job_id=settings.job_id,
            weekday=schedule.weekday,
            at_time=at_time,
            activated_at=activated_at,
        )

    def cluster_config_provider() -> ClusterConfig | None:
        try:
            settings = settings_service.load()
        except SettingsError:
            logger.exception("Configuración inválida; clúster en espera")
            return None
        cluster = settings.cluster
        if not settings.saved_at or cluster.role is None or not cluster.node_id:
            return None
        key = settings_service.reveal_cluster_key(cluster)
        if not key:
            return None
        computer_name, username = computer_identity()
        main_host = cluster.main_host if cluster.role is NodeRole.USER else ""
        return ClusterConfig(
            role=ClusterRole(cluster.role.value),
            node_id=cluster.node_id,
            computer_name=computer_name,
            username=username,
            key=key,
            main_host=main_host,
            port=cluster.port,
            heartbeat_seconds=DEFAULT_HEARTBEAT_SECONDS,
            offline_after_seconds=DEFAULT_OFFLINE_AFTER_SECONDS,
            discovery_port=DEFAULT_DISCOVERY_PORT,
        )

    coordinator = BackupCoordinator(
        runner=BackupRunner(
            history_service,
            clock,
            network=WindowsSmbAuthenticator() if sys.platform == "win32" else None,
        ),
        history=history_service,
        notifier=SmtpFailureNotifier(),
        job_provider=job_provider,
        email_config_provider=email_config_provider,
        clock=clock,
    )
    cluster_service = ClusterService(
        config_provider=cluster_config_provider,
        local_history_provider=history_service.list_runs,
        running_provider=lambda: coordinator.is_busy,
        store=ClusterStore(data_dir / "cluster" / "events.jsonl"),
        clock=clock,
    )
    scheduler = SchedulerService(
        schedule_provider=schedule_provider,
        state_store=ScheduleStateStore(data_dir / "scheduling" / "state.jsonl"),
        clock=clock,
        on_due=coordinator.submit_scheduled,
    )

    autostart, autostart_command = _autostart_setup()
    first_run = _first_run(settings_service)

    from custodio_lan.slices.tray.api import TrayApplication

    update_service = UpdateService(_project_root())
    try:
        update_service.capture_running_state()
    except UpdateError:
        logger.exception("No se pudo registrar el estado inicial del código para actualizar")

    application = TrayApplication(
        settings_service=settings_service,
        history_service=history_service,
        coordinator=coordinator,
        scheduler=scheduler,
        cluster_service=cluster_service,
        uninstall_launcher=UninstallLauncher(_project_root()),
        autostart=autostart,
        autostart_command=autostart_command,
        first_run=first_run,
        update_service=update_service,
    )
    cluster_service.start()
    coordinator.start()
    scheduler.start()
    try:
        application.run()
    finally:
        scheduler.stop()
        coordinator.shutdown(timeout=5.0)
        cluster_service.stop()
    return 0, application.restart_requested


def run_application(data_dir: Path | None = None) -> int:
    """Arranca la aplicación completa; devuelve un código de salida."""
    if sys.platform not in ("win32", "darwin"):
        logger.error("custodio-lan solo está soportado en Windows 10/11 y macOS")
        return 1
    directory = Path(data_dir) if data_dir is not None else default_data_dir()
    configure_logging(directory / "logs" / "app.log")
    guard = SingleInstanceGuard(
        _INSTANCE_MUTEX,
        lock_path=directory / "instance.lock" if sys.platform != "win32" else None,
    )
    exit_code = 0
    restart_requested = False
    try:
        if not guard.acquire():
            show_message_box(
                "custodio-lan",
                "custodio-lan ya está en ejecución. Búscalo en la bandeja del sistema.",
            )
            return 0
        try:
            exit_code, restart_requested = _run_application(directory)
        except Exception as exc:
            logger.exception("Error fatal en la aplicación")
            show_message_box(
                "custodio-lan",
                "No se pudo iniciar o continuar la aplicación:\n"
                f"{exc}\n\nRevisa el registro en:\n{directory / 'logs' / 'app.log'}",
                error=True,
            )
            exit_code, restart_requested = 1, False
    finally:
        guard.release()
    if restart_requested:
        try:
            launch_new_instance(_project_root())
        except UpdateError as exc:
            logger.exception("No se pudo reiniciar la aplicación tras actualizar")
            show_message_box(
                "custodio-lan",
                "La actualización se aplicó, pero no se pudo reiniciar automáticamente "
                f"la aplicación:\n{exc}\n\nAbre de nuevo custodio-lan manualmente.",
                error=True,
            )
    return exit_code


def main() -> int:
    return run_application()
