"""Lanzador sin ventana de consola para Windows.

Si se abre con el Python global, se relanza automáticamente con el Python del
entorno virtual del proyecto (que contiene pystray y Pillow).
"""

from __future__ import annotations

import os
import sys
from pathlib import Path


def _bootstrap() -> None:
    project_root = Path(__file__).resolve().parent
    venv_pythonw = project_root / ".venv" / "Scripts" / "pythonw.exe"
    if venv_pythonw.is_file():
        try:
            same = os.path.normcase(os.path.abspath(sys.executable)) == os.path.normcase(
                os.path.abspath(str(venv_pythonw))
            )
        except OSError:
            same = False
        if not same:
            try:
                os.execv(str(venv_pythonw), [str(venv_pythonw), str(Path(__file__).resolve())])
            except OSError:
                pass
    src = project_root / "src"
    if str(src) not in sys.path:
        sys.path.insert(0, str(src))


_bootstrap()

from gestor_backups.bootstrap.app import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
