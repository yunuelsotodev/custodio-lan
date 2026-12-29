"""Actualización de custodio-lan desde su repositorio Git.

Solo se actualiza el código del programa: se comprueba el remoto con
`git fetch`, se aplica `git pull --ff-only origin <rama>` cuando el árbol de
trabajo está limpio y se comparan los cambios locales en disco con el estado
que cargó la aplicación al arrancar para poder reiniciarla y sincronizarla.
Nunca se usa `reset --hard`, `clean` ni `stash`, y no se tocan la
configuración, el historial, los logs o los respaldos del NAS. Tampoco se
instalan dependencias: si la actualización cambia `pyproject.toml` o los
instaladores, la interfaz avisa de que puede haber que volver a ejecutar el
instalador.
"""

from __future__ import annotations

import hashlib
import os
import re
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from custodio_lan.shared.errors import AppError

_DEPENDENCY_FILES = (
    "pyproject.toml",
    "custodio-lan.cmd",
    "custodio-lan-installer.command",
)
_URL_CREDENTIALS = re.compile(r"(https?://)[^/@\s]+@")
PopenCallable = Callable[..., Any]
RunCallable = Callable[..., "subprocess.CompletedProcess[str]"]


class UpdateError(AppError):
    """No se pudo comprobar o aplicar una actualización."""


@dataclass(frozen=True)
class CodeState:
    """Estado del código en disco: revisión, cambios locales y huella."""

    revision: str
    dirty: bool
    fingerprint: str


@dataclass(frozen=True)
class UpdateInfo:
    update_available: bool
    current_revision: str
    latest_revision: str
    pending_count: int
    commits: tuple[str, ...]
    branch: str
    upstream: str
    dependencies_changed: bool = False
    local_changes: bool = False
    working_tree_dirty: bool = False


@dataclass(frozen=True)
class UpdateResult:
    updated: bool
    previous_revision: str
    new_revision: str
    dependencies_changed: bool
    local_changes: bool = False


class UpdateService:
    """Comprueba y aplica actualizaciones del repositorio Git del proyecto."""

    def __init__(
        self,
        project_root: Path,
        git_executable: str = "git",
        timeout_seconds: float = 45.0,
        runner: RunCallable | None = None,
    ) -> None:
        self._project_root = project_root
        self._git_executable = git_executable
        self._timeout = timeout_seconds
        self._runner: RunCallable = runner or subprocess.run
        self._running_state: CodeState | None = None

    @property
    def project_root(self) -> Path:
        return self._project_root

    def is_available(self) -> bool:
        return (self._project_root / ".git").exists()

    def _require_repo(self) -> None:
        if not self.is_available():
            raise UpdateError(
                "La carpeta del programa no es un repositorio Git; "
                "no se puede actualizar automáticamente."
            )

    def capture_running_state(self) -> None:
        """Registra el estado del código que está cargando la aplicación.

        Se llama al arrancar: si después cambian archivos locales o la revisión
        en disco (por ejemplo, tras un `git pull` manual), la comprobación lo
        detecta y permite reiniciar la app para sincronizarla.
        """
        self._require_repo()
        self._running_state = self._read_code_state()

    def _git(
        self, *args: str, timeout: float | None = None
    ) -> subprocess.CompletedProcess[str]:
        self._require_repo()
        env = os.environ.copy()
        env["GIT_TERMINAL_PROMPT"] = "0"
        env["GCM_INTERACTIVE"] = "never"
        kwargs: dict[str, Any] = {"shell": False}
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            return self._runner(
                [self._git_executable, *args],
                cwd=str(self._project_root),
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout or self._timeout,
                check=False,
                **kwargs,
            )
        except FileNotFoundError as exc:
            raise UpdateError(
                "No se encontró el comando git. Instala Git para poder actualizar la app."
            ) from exc
        except subprocess.TimeoutExpired as exc:
            raise UpdateError(
                "La comprobación de actualizaciones tardó demasiado. "
                "Revisa la conexión e inténtalo de nuevo."
            ) from exc
        except OSError as exc:
            raise UpdateError(f"No se pudo ejecutar git: {exc}") from exc

    @staticmethod
    def _error(context: str, completed: subprocess.CompletedProcess[str]) -> str:
        raw = (completed.stderr or completed.stdout or "").strip()
        lines = [line.strip() for line in raw.splitlines() if line.strip()][:2]
        detail = " ".join(lines) or f"git terminó con código {completed.returncode}"
        detail = _URL_CREDENTIALS.sub(r"\1***@", detail)
        return f"{context}: {detail[:400]}"

    def _stdout(self, context: str, *args: str, timeout: float | None = None) -> str:
        completed = self._git(*args, timeout=timeout)
        if completed.returncode != 0:
            raise UpdateError(self._error(context, completed))
        return completed.stdout.strip()

    def _branch(self) -> str:
        branch = self._stdout(
            "No se pudo leer la rama actual", "rev-parse", "--abbrev-ref", "HEAD"
        )
        if not branch or branch == "HEAD":
            raise UpdateError("La rama actual no es válida para actualizar la app.")
        return branch

    def _upstream(self) -> str:
        upstream_result = self._git(
            "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}"
        )
        if upstream_result.returncode != 0 or not upstream_result.stdout.strip():
            raise UpdateError(
                "La rama actual no tiene un remoto configurado (upstream) para actualizar."
            )
        return upstream_result.stdout.strip()

    def _pending_upstream_count(self, upstream: str) -> int:
        count_text = self._stdout(
            "No se pudieron contar los cambios nuevos",
            "rev-list",
            "--count",
            f"HEAD..{upstream}",
        )
        try:
            return int(count_text or "0")
        except ValueError as exc:
            raise UpdateError("git devolvió un conteo de cambios inválido") from exc

    def _read_code_state(self) -> CodeState:
        revision = self._stdout("No se pudo leer la versión actual", "rev-parse", "HEAD")
        status = self._stdout(
            "No se pudo comprobar el estado del repositorio", "status", "--porcelain"
        )
        diff = self._stdout(
            "No se pudieron leer los cambios locales del código",
            "diff",
            "--binary",
            "HEAD",
        )
        digest = hashlib.sha256()
        digest.update(status.encode("utf-8", errors="replace"))
        digest.update(b"\0")
        digest.update(diff.encode("utf-8", errors="replace"))
        return CodeState(
            revision=revision,
            dirty=bool(status.strip()),
            fingerprint=digest.hexdigest(),
        )

    def _dependency_changes(self, old_revision: str, new_revision: str) -> bool:
        completed = self._git(
            "diff", "--name-only", old_revision, new_revision, "--", *_DEPENDENCY_FILES
        )
        return completed.returncode == 0 and bool(completed.stdout.strip())

    def check_for_updates(self) -> UpdateInfo:
        """Consulta el remoto y detecta también cambios locales sin aplicar."""
        self._require_repo()
        fetch = self._git("fetch", "--quiet", "origin")
        if fetch.returncode != 0:
            raise UpdateError(
                self._error("No se pudieron consultar los cambios nuevos", fetch)
            )

        branch = self._branch()
        upstream = self._upstream()
        current_sha = self._stdout("No se pudo leer la versión actual", "rev-parse", "HEAD")
        latest_sha = self._stdout(
            "No se pudo leer la versión remota", "rev-parse", upstream
        )
        pending = self._pending_upstream_count(upstream)
        log_output = self._stdout(
            "No se pudo leer la lista de cambios nuevos",
            "log",
            "--format=%h %s",
            "-n",
            "10",
            f"HEAD..{upstream}",
        )
        commits = tuple(line.strip() for line in log_output.splitlines() if line.strip())
        dependencies_changed = (
            self._dependency_changes(current_sha, latest_sha)
            if current_sha != latest_sha
            else False
        )
        current_state = self._read_code_state()
        if self._running_state is None:
            self._running_state = current_state
        local_changes = current_state != self._running_state
        return UpdateInfo(
            update_available=pending > 0 or local_changes,
            current_revision=current_sha[:7],
            latest_revision=latest_sha[:7],
            pending_count=pending,
            commits=commits,
            branch=branch,
            upstream=upstream,
            dependencies_changed=dependencies_changed,
            local_changes=local_changes,
            working_tree_dirty=current_state.dirty,
        )

    def apply_update(self) -> UpdateResult:
        """Aplica cambios del remoto o locales y deja el estado sincronizado.

        Con árbol limpio ejecuta `git pull --ff-only origin <rama>`. Si hay
        cambios locales detectados desde el arranque y el remoto no tiene
        commits nuevos, no hace `git pull` (no puede sobrescribir archivos
        locales): solo reinicia la app para cargar el código local. Si hay
        cambios locales y también commits nuevos en origin, falla sin tocar
        nada para no sobrescribir el trabajo local.
        """
        self._require_repo()
        before_state = self._read_code_state()
        before = before_state.revision
        local_pending = bool(
            self._running_state is not None and before_state != self._running_state
        )
        if before_state.dirty:
            if not local_pending:
                raise UpdateError(
                    "Hay cambios locales sin confirmar en la carpeta del programa; "
                    "no se actualizó automáticamente."
                )
            upstream = self._upstream()
            fetch = self._git("fetch", "--quiet", "origin")
            if fetch.returncode != 0:
                raise UpdateError(
                    self._error("No se pudieron consultar los cambios nuevos", fetch)
                )
            if self._pending_upstream_count(upstream) > 0:
                raise UpdateError(
                    "Hay cambios locales sin confirmar en el código y además cambios "
                    "nuevos en origin; guarda o confirma los cambios locales antes de actualizar."
                )
            self._running_state = before_state
            return UpdateResult(
                updated=True,
                previous_revision=before[:7],
                new_revision=before[:7],
                dependencies_changed=False,
                local_changes=True,
            )
        branch = self._branch()
        # `git pull origin <rama>` en modo fast-forward: baja los cambios del
        # remoto sin crear fusiones ni sobrescribir trabajo local.
        pull = self._git(
            "pull", "--ff-only", "--quiet", "origin", branch,
            timeout=max(self._timeout, 90.0),
        )
        if pull.returncode != 0:
            raise UpdateError(self._error("No se pudo aplicar la actualización", pull))
        after_state = self._read_code_state()
        after = after_state.revision
        updated = before != after or local_pending
        dependencies_changed = (
            self._dependency_changes(before, after) if before != after else False
        )
        self._running_state = after_state
        return UpdateResult(
            updated=updated,
            previous_revision=before[:7],
            new_revision=after[:7],
            dependencies_changed=dependencies_changed,
            local_changes=local_pending,
        )


def launch_new_instance(
    project_root: Path,
    popen: PopenCallable | None = None,
) -> None:
    """Lanza una instancia nueva de la app en segundo plano tras actualizar."""
    launcher = project_root / "custodio-lan.pyw"
    if not launcher.is_file():
        raise UpdateError(f"No se encontró el lanzador de la app: {launcher}")
    constructor = popen or subprocess.Popen
    common: dict[str, Any] = {
        "cwd": str(project_root),
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
        "shell": False,
    }
    try:
        if os.name == "nt":
            pythonw = project_root / ".venv" / "Scripts" / "pythonw.exe"
            executable = pythonw if pythonw.is_file() else Path(sys.executable)
            if executable.name.lower() == "python.exe":
                sibling = executable.with_name("pythonw.exe")
                if sibling.is_file():
                    executable = sibling
            flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(
                subprocess, "CREATE_NEW_PROCESS_GROUP", 0
            )
            constructor(
                [str(executable), str(launcher)],
                creationflags=flags,
                **common,
            )
            return
        python = project_root / ".venv" / "bin" / "python"
        executable = python if python.is_file() else Path(sys.executable)
        # No se resuelve el symlink: resolverlo apuntaría al Python base y se
        # perdería el entorno virtual.
        constructor(
            [str(executable.absolute()), str(launcher)],
            start_new_session=True,
            **common,
        )
    except OSError as exc:
        raise UpdateError(f"No se pudo iniciar la nueva versión de la app: {exc}") from exc
