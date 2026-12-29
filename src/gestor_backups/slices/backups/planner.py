"""Planificación pura de archivos a copiar (completo inicial o diferencial clásico)."""

from __future__ import annotations

from collections.abc import Sequence

from gestor_backups.slices.backups.models import (
    FilePlan,
    RunManifest,
    ScannedFile,
)


def plan_files(
    scanned_files: Sequence[ScannedFile],
    baseline: RunManifest | None,
) -> FilePlan:
    """Selecciona archivos nuevos o modificados respecto a la línea base.

    - Sin línea base (completo inicial): se copian todos los archivos.
    - Con línea base (diferencial clásico): se copian los archivos que no
      existían en el completo inicial o cuyo tamaño/fecha de modificación
      cambiaron respecto al completo inicial. Los diferenciales anteriores no
      se usan como referencia.
    """
    if baseline is None:
        return FilePlan(
            to_copy=tuple(scanned_files),
            new_files=len(scanned_files),
            modified_files=0,
            unchanged_files=0,
        )
    baseline_index = {
        (entry.source_id, entry.relative_path): entry for entry in baseline.entries
    }
    to_copy: list[ScannedFile] = []
    new_files = 0
    modified_files = 0
    unchanged_files = 0
    for scanned in scanned_files:
        original = baseline_index.get((scanned.source_id, scanned.relative_path))
        if original is None:
            new_files += 1
            to_copy.append(scanned)
        elif original.size != scanned.size or original.mtime_ns != scanned.mtime_ns:
            modified_files += 1
            to_copy.append(scanned)
        else:
            unchanged_files += 1
    return FilePlan(
        to_copy=tuple(to_copy),
        new_files=new_files,
        modified_files=modified_files,
        unchanged_files=unchanged_files,
    )
