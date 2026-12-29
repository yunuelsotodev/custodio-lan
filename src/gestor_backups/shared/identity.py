"""Identidad visible del equipo para el clúster (nombre de equipo y usuario)."""

from __future__ import annotations

import getpass
import os
import platform
import socket


def computer_identity() -> tuple[str, str]:
    """Devuelve (nombre del equipo, usuario de Windows) con valores de respaldo."""
    try:
        computer_name = socket.gethostname().strip() or platform.node().strip()
    except OSError:
        computer_name = platform.node().strip()
    if not computer_name:
        computer_name = "equipo"
    try:
        username = getpass.getuser().strip()
    except Exception:
        username = ""
    if not username:
        username = os.environ.get("USERNAME") or os.environ.get("USER") or "usuario"
    return computer_name, username
