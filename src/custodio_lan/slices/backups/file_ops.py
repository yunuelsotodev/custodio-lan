"""Escaneo de origen y copia verificada sin sobrescritura ni borrado."""

from __future__ import annotations

import hashlib
import os
import stat
from collections.abc import Callable
from pathlib import Path

from custodio_lan.shared.file_ops import ensure_directory, finalize_partial
from custodio_lan.slices.backups.errors import (
    BackupCancelledError,
    BackupCopyError,
    BackupIntegrityError,
    BackupScanError,
    DestinationExistsError,
    SourceChangedError,
)
from custodio_lan.slices.backups.models import (
    CopyOutcome,
    ScannedFile,
    ScanResult,
    SourceSpec,
)

DEFAULT_CHUNK_SIZE = 4 * 1024 * 1024  # 4 MiB

# Carpetas y archivos reconstruibles, dependencias o metadatos del sistema que
# no aportan valor al respaldo y multiplican el número de archivos pequeños.
IGNORED_DIR_NAMES: frozenset[str] = frozenset(
    {
        "node_modules",
        "__pycache__",
        ".git",
        ".hg",
        ".svn",
        ".venv",
        "venv",
        ".cache",
        ".next",
        ".nuxt",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        ".turbo",
        ".parcel-cache",
        ".pnpm-store",
        ".yarn",
        "bower_components",
        "$RECYCLE.BIN",
        "System Volume Information",
    }
)
IGNORED_FILE_NAMES: frozenset[str] = frozenset(
    {".ds_store", "thumbs.db", "desktop.ini"}
)
_IGNORED_DIRS_CASEFOLD = frozenset(name.casefold() for name in IGNORED_DIR_NAMES)


def _is_link_like(path: Path) -> bool:
    """Detecta enlaces simbólicos y junctions de Windows."""
    try:
        if path.is_symlink():
            return True
        is_junction = getattr(path, "is_junction", None)
        if callable(is_junction):
            if is_junction():
                return True
        elif os.name == "nt":
            # Python 3.11 no tiene Path.is_junction: se detecta el punto de
            # reanálisis de directorios de Windows mediante lstat.
            metadata = os.lstat(path)
            reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
            if getattr(metadata, "st_file_attributes", 0) & reparse_flag and path.is_dir():
                return True
    except OSError:
        return False
    return False


def _raise_walk_error(error: OSError) -> None:
    raise error


def scan_source(source: SourceSpec) -> ScanResult:
    """Recorre una carpeta de origen sin seguir enlaces ni modificar nada."""
    base = source.path
    if not base.is_dir():
        raise BackupScanError(f"La carpeta de origen no existe o no es accesible: {base}")

    files: list[ScannedFile] = []
    skipped_links = 0
    skipped_ignored = 0
    try:
        for dirpath, dirnames, filenames in os.walk(
            base, topdown=True, onerror=_raise_walk_error, followlinks=False
        ):
            current = Path(dirpath)
            allowed_dirs: list[str] = []
            for dirname in sorted(dirnames):
                if dirname.casefold() in _IGNORED_DIRS_CASEFOLD:
                    skipped_ignored += 1
                elif _is_link_like(current / dirname):
                    skipped_links += 1
                else:
                    allowed_dirs.append(dirname)
            dirnames[:] = allowed_dirs

            for filename in sorted(filenames):
                if filename.casefold() in IGNORED_FILE_NAMES:
                    skipped_ignored += 1
                    continue
                full_path = current / filename
                if _is_link_like(full_path):
                    skipped_links += 1
                    continue
                try:
                    metadata = full_path.stat()
                except OSError as exc:
                    raise BackupScanError(
                        f"No se pudo leer la información de {full_path}: {exc}"
                    ) from exc
                if not stat.S_ISREG(metadata.st_mode):
                    skipped_links += 1
                    continue
                relative_path = full_path.relative_to(base).as_posix()
                files.append(
                    ScannedFile(
                        source_id=source.source_id,
                        origin_path=str(base),
                        relative_path=relative_path,
                        absolute_path=full_path,
                        size=metadata.st_size,
                        mtime_ns=metadata.st_mtime_ns,
                    )
                )
    except BackupScanError:
        raise
    except OSError as exc:
        raise BackupScanError(f"No se pudo recorrer la carpeta de origen {base}: {exc}") from exc

    files.sort(key=lambda item: (item.source_id, item.relative_path))
    return ScanResult(
        files=tuple(files),
        skipped_links=skipped_links,
        skipped_ignored=skipped_ignored,
    )


def _check_cancelled(cancel_check: Callable[[], bool] | None) -> None:
    if cancel_check is not None and cancel_check():
        raise BackupCancelledError("Respaldo detenido por el usuario.")


def _sha256_file(
    path: Path,
    chunk_size: int,
    cancel_check: Callable[[], bool] | None = None,
) -> tuple[str, int]:
    digest = hashlib.sha256()
    total = 0
    with path.open("rb") as handle:
        while True:
            _check_cancelled(cancel_check)
            chunk = handle.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
            total += len(chunk)
    return digest.hexdigest(), total


class ExclusiveFileCopier:
    """Copia en streaming a `.staging`, verifica y finaliza sin sobrescribir."""

    def __init__(self, chunk_size: int = DEFAULT_CHUNK_SIZE) -> None:
        if chunk_size < 1:
            raise ValueError("El tamaño de bloque debe ser positivo")
        self._chunk_size = chunk_size

    def copy_verified(
        self,
        source_path: Path,
        staging_path: Path,
        final_path: Path,
        *,
        cancel_check: Callable[[], bool] | None = None,
    ) -> CopyOutcome:
        _check_cancelled(cancel_check)
        try:
            before = source_path.stat()
        except OSError as exc:
            raise BackupCopyError(
                f"No se pudo acceder al archivo de origen {source_path}: {exc}"
            ) from exc

        ensure_directory(staging_path.parent)
        digest = hashlib.sha256()
        copied_bytes = 0
        try:
            with source_path.open("rb") as source_handle, staging_path.open("xb") as staging_handle:
                while True:
                    _check_cancelled(cancel_check)
                    chunk = source_handle.read(self._chunk_size)
                    if not chunk:
                        break
                    staging_handle.write(chunk)
                    digest.update(chunk)
                    copied_bytes += len(chunk)
                staging_handle.flush()
        except FileExistsError as exc:
            raise DestinationExistsError(
                f"El archivo parcial ya existe y no se sobrescribe: {staging_path}"
            ) from exc
        except OSError as exc:
            raise BackupCopyError(f"Error al copiar {source_path}: {exc}") from exc

        try:
            after = source_path.stat()
        except OSError as exc:
            raise BackupCopyError(
                f"No se pudo volver a leer el archivo de origen {source_path}: {exc}"
            ) from exc
        if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            raise SourceChangedError(f"El archivo cambió durante la copia: {source_path}")
        if copied_bytes != before.st_size:
            raise SourceChangedError(f"El archivo cambió durante la copia: {source_path}")

        expected_digest = digest.hexdigest()
        try:
            actual_digest, verified_size = _sha256_file(
                staging_path, self._chunk_size, cancel_check
            )
        except OSError as exc:
            raise BackupCopyError(
                f"No se pudo verificar la copia parcial {staging_path}: {exc}"
            ) from exc
        if verified_size != copied_bytes or actual_digest != expected_digest:
            raise BackupIntegrityError(
                f"La verificación de integridad falló para {source_path}"
            )
        _check_cancelled(cancel_check)

        if final_path.exists():
            raise DestinationExistsError(
                f"El destino ya existe y no se sobrescribe: {final_path}"
            )
        ensure_directory(final_path.parent)
        try:
            finalize_partial(staging_path, final_path)
        except FileExistsError as exc:
            raise DestinationExistsError(
                f"El destino ya existe y no se sobrescribe: {final_path}"
            ) from exc
        except OSError as exc:
            raise BackupCopyError(
                f"No se pudo finalizar la copia de {source_path}: {exc}"
            ) from exc

        return CopyOutcome(
            sha256=expected_digest,
            size=copied_bytes,
            mtime_ns=before.st_mtime_ns,
        )
