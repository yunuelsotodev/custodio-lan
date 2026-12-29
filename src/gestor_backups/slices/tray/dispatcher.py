"""Despacho de callbacks desde hilos de bandeja/trabajo al hilo de Tkinter."""

from __future__ import annotations

import logging
import queue
import tkinter as tk
from collections.abc import Callable

logger = logging.getLogger(__name__)


class UiDispatcher:
    """Cola thread-safe que se drena en el hilo principal de Tkinter.

    El sondeo es un temporizador de bajo costo (150 ms) que solo ejecuta
    callbacks cuando existen; no afecta al planificador, que es dirigido por
    eventos.
    """

    def __init__(self, root: tk.Tk, poll_interval_ms: int = 150) -> None:
        self._root = root
        self._poll_interval_ms = poll_interval_ms
        self._queue: queue.SimpleQueue[Callable[[], None]] = queue.SimpleQueue()
        self._after_id: str | None = None
        self._closed = False

    def start(self) -> None:
        if not self._closed and self._after_id is None:
            self._schedule()

    def post(self, callback: Callable[[], None]) -> None:
        if not self._closed:
            self._queue.put(callback)

    def stop(self) -> None:
        self._closed = True
        if self._after_id is not None:
            try:
                self._root.after_cancel(self._after_id)
            except tk.TclError:
                pass
            self._after_id = None

    def _schedule(self) -> None:
        if not self._closed:
            self._after_id = self._root.after(self._poll_interval_ms, self._drain)

    def _drain(self) -> None:
        self._after_id = None
        if self._closed:
            return
        while True:
            try:
                callback = self._queue.get_nowait()
            except queue.Empty:
                break
            try:
                callback()
            except Exception:
                logger.exception("Error ejecutando un callback de interfaz")
        self._schedule()
