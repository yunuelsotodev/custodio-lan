"""Permite ejecutar la aplicación con `python -m gestor_backups`."""

from __future__ import annotations

from gestor_backups.bootstrap.app import main

if __name__ == "__main__":
    raise SystemExit(main())
