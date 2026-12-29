"""Focos de estado de un solo color dentro de columnas de ttk.Treeview.

ttk.Treeview solo permite imágenes en la columna de árbol (#0), no en celdas
concretas. Para colocar el foco dentro de la columna de estado se superpone una
tira estrecha de Canvas sobre la zona izquierda de esa columna, alineada con
las filas visibles, y el texto de estado se sangra unos espacios.
"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from tkinter import ttk

SOLID_COLORS: dict[str, str] = {
    "success": "#16a34a",
    "warning": "#f59e0b",
    "error": "#dc2626",
    "neutral": "#9ca3af",
}

_LIGHT_DIAMETER = 10
_STRIP_WIDTH = 16


class StatusLightOverlay:
    """Dibuja un círculo sólido en la columna indicada para cada fila."""

    def __init__(
        self,
        tree: ttk.Treeview,
        column_id: str,
        *,
        scrollbar: ttk.Scrollbar | None = None,
        on_double_click: Callable[[], None] | None = None,
    ) -> None:
        self._tree = tree
        self._column_id = column_id
        self._on_double_click = on_double_click
        self._style = ttk.Style(tree)
        self._tones: dict[str, str] = {}
        self._row_boxes: list[tuple[int, int, str]] = []
        self._scheduled = False
        self._canvas = tk.Canvas(
            tree,
            width=_STRIP_WIDTH,
            height=1,
            highlightthickness=0,
            bd=0,
            bg=self._resolve_color(
                self._style.lookup("Treeview", "background", ("!selected",)), "#ffffff"
            ),
        )
        self._canvas.bind("<Button-1>", self._on_click)
        self._canvas.bind("<Double-Button-1>", self._on_double_click_canvas)
        self._canvas.bind("<MouseWheel>", self._on_mousewheel)
        self._canvas.bind("<Button-4>", self._on_mousewheel)
        self._canvas.bind("<Button-5>", self._on_mousewheel)
        if scrollbar is not None:
            scrollbar.configure(command=self._scroll_command)
        for sequence in (
            "<<TreeviewSelect>>",
            "<Configure>",
            "<FocusIn>",
            "<FocusOut>",
            "<MouseWheel>",
            "<Button-4>",
            "<Button-5>",
            "<KeyRelease>",
            "<ButtonRelease-1>",
        ):
            tree.bind(sequence, self._schedule_event, add="+")

    # ------------------------------------------------------------------
    # API pública
    # ------------------------------------------------------------------
    def set_items(self, items: list[tuple[str, str]]) -> None:
        """Asigna un tono a cada iid visible y programa el redibujado."""
        self._tones = dict(items)
        self.schedule()

    def schedule(self) -> None:
        if self._scheduled:
            return
        try:
            self._scheduled = True
            self._tree.after_idle(self._run_scheduled)
        except tk.TclError:
            self._scheduled = False

    # ------------------------------------------------------------------
    # Eventos
    # ------------------------------------------------------------------
    def _schedule_event(self, _event: object = None) -> None:
        self.schedule()

    def _run_scheduled(self) -> None:
        self._scheduled = False
        self.reposition()

    def _scroll_command(self, *args: object) -> None:
        self._tree.yview(*args)
        self.schedule()

    def _on_mousewheel(self, event: tk.Event) -> str:
        num = getattr(event, "num", None)
        if num == 4:
            delta = -1
        elif num == 5:
            delta = 1
        else:
            delta = -1 if getattr(event, "delta", 0) > 0 else 1
        self._tree.yview_scroll(delta, "units")
        self.schedule()
        return "break"

    def _iid_at(self, y: int) -> str | None:
        for top, bottom, iid in self._row_boxes:
            if top <= y < bottom:
                return iid
        return None

    def _on_click(self, event: tk.Event) -> str:
        iid = self._iid_at(int(event.y))
        if iid is not None:
            self._tree.selection_set(iid)
            self._tree.focus(iid)
            self._tree.focus_set()
            self.schedule()
        return "break"

    def _on_double_click_canvas(self, event: tk.Event) -> str:
        iid = self._iid_at(int(event.y))
        if iid is not None:
            self._tree.selection_set(iid)
            self._tree.focus(iid)
            self._tree.focus_set()
        if self._on_double_click is not None:
            self._on_double_click()
        return "break"

    # ------------------------------------------------------------------
    # Dibujo y colores
    # ------------------------------------------------------------------
    def _resolve_color(self, color: object, fallback: str) -> str:
        if not isinstance(color, str) or not color:
            return fallback
        try:
            red, green, blue = self._tree.winfo_rgb(color)
        except tk.TclError:
            return fallback
        return f"#{red >> 8:02x}{green >> 8:02x}{blue >> 8:02x}"

    def _normal_bg(self) -> str:
        return self._resolve_color(
            self._style.lookup("Treeview", "background", ("!selected",)), "#ffffff"
        )

    def _selected_bg(self) -> str:
        if "focus" in self._tree.state():
            return self._resolve_color(
                self._style.lookup("Treeview", "background", ("selected",)),
                "#0078d4",
            )
        # En Windows, ttk usa un gris de selección inactiva cuando el árbol no
        # tiene el foco; el mapa de estilo lo expone como estado "background".
        for statespec, value in self._style.map("Treeview", "background"):
            if tuple(statespec) == ("background",) and value:
                return self._resolve_color(value, "#d9d9d9")
        return self._resolve_color(
            self._style.lookup("Treeview", "background", ("!selected",)),
            "#d9d9d9",
        )

    def reposition(self) -> None:
        if not self._tree.winfo_exists():
            return
        try:
            self._canvas.delete("all")
            self._row_boxes = []
            if not self._tones:
                self._canvas.place_forget()
                return
            rows: list[tuple[str, str, int, int, int]] = []
            for iid, tone in self._tones.items():
                if not self._tree.exists(iid):
                    continue
                bbox = self._tree.bbox(iid, self._column_id)
                if not bbox:
                    continue
                _x, y, _width, height = bbox
                rows.append((iid, tone, int(_x), int(y), int(height)))
            if not rows:
                self._canvas.place_forget()
                return
            column_x = rows[0][2]
            min_y = min(row[3] for row in rows)
            max_y = max(row[3] + row[4] for row in rows)
            normal_bg = self._normal_bg()
            selected_bg = self._selected_bg()
            self._canvas.configure(bg=normal_bg)
            self._canvas.place(
                x=column_x + 3,
                y=min_y,
                width=_STRIP_WIDTH,
                height=max_y - min_y,
            )
            self._canvas.tk.call("raise", self._canvas._w)
            selected = set(self._tree.selection())
            for iid, tone, _x, y, height in rows:
                top = y - min_y
                bottom = top + height
                self._row_boxes.append((top, bottom, iid))
                if iid in selected:
                    self._canvas.create_rectangle(
                        0,
                        top,
                        _STRIP_WIDTH,
                        bottom,
                        fill=selected_bg,
                        outline=selected_bg,
                    )
                radius = _LIGHT_DIAMETER / 2.0
                center_x = _STRIP_WIDTH / 2.0
                center_y = top + height / 2.0
                color = SOLID_COLORS.get(tone, SOLID_COLORS["neutral"])
                self._canvas.create_oval(
                    center_x - radius,
                    center_y - radius,
                    center_x + radius,
                    center_y + radius,
                    fill=color,
                    outline=color,
                )
        except tk.TclError:
            return
