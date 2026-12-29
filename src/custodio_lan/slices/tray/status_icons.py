"""Indicadores luminosos (focos) de estado para las tablas de la ventana."""

from __future__ import annotations

import tkinter as tk

from PIL import Image, ImageColor, ImageDraw, ImageTk

# tono: (cuerpo, brillo exterior, anillo, luz interior)
_PALETTES: dict[str, tuple[str, str, str, str]] = {
    "success": ("#22c55e", "#86efac", "#14532d", "#dcfce7"),
    "warning": ("#f59e0b", "#fcd34d", "#78350f", "#fef3c7"),
    "error": ("#ef4444", "#fca5a5", "#7f1d1d", "#fee2e2"),
    "neutral": ("#9ca3af", "#e5e7eb", "#374151", "#f3f4f6"),
}
_ICON_SIZE = 16


def _rgba(color: str, alpha: int) -> tuple[int, int, int, int]:
    red, green, blue = ImageColor.getrgb(color)[:3]
    return (red, green, blue, alpha)


def render_status_icon(tone: str, size: int = _ICON_SIZE) -> Image.Image:
    """Dibuja un foco circular con halo, anillo, brillo y reflejo."""
    body, glow, ring, inner = _PALETTES.get(tone, _PALETTES["neutral"])
    scale = 4
    canvas = size * scale
    image = Image.new("RGBA", (canvas, canvas), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    center = canvas / 2.0

    # Halo exterior suave.
    for factor, alpha in ((0.48, 28), (0.43, 48), (0.38, 72)):
        radius = canvas * factor
        draw.ellipse(
            (center - radius, center - radius, center + radius, center + radius),
            fill=_rgba(glow, alpha),
        )

    # Anillo oscuro y cuerpo del foco.
    ring_radius = canvas * 0.35
    draw.ellipse(
        (
            center - ring_radius,
            center - ring_radius,
            center + ring_radius,
            center + ring_radius,
        ),
        fill=_rgba(ring, 255),
    )
    body_radius = canvas * 0.29
    draw.ellipse(
        (
            center - body_radius,
            center - body_radius,
            center + body_radius,
            center + body_radius,
        ),
        fill=_rgba(body, 255),
    )

    # Luz interior (parte superior izquierda) y reflejo blanco.
    inner_radius = body_radius * 0.72
    inner_cx = center - body_radius * 0.16
    inner_cy = center - body_radius * 0.2
    draw.ellipse(
        (
            inner_cx - inner_radius,
            inner_cy - inner_radius,
            inner_cx + inner_radius,
            inner_cy + inner_radius,
        ),
        fill=_rgba(inner, 190),
    )
    spec_radius = body_radius * 0.25
    spec_cx = center - body_radius * 0.33
    spec_cy = center - body_radius * 0.36
    draw.ellipse(
        (
            spec_cx - spec_radius,
            spec_cy - spec_radius,
            spec_cx + spec_radius,
            spec_cy + spec_radius,
        ),
        fill=(255, 255, 255, 235),
    )
    return image.resize((size, size), Image.Resampling.LANCZOS)


class StatusIconSet:
    """Caché de PhotoImage por tono; debe crearse después de la ventana Tk."""

    def __init__(self, master: tk.Misc, size: int = _ICON_SIZE) -> None:
        self._images: dict[str, ImageTk.PhotoImage] = {}
        for tone in _PALETTES:
            image = render_status_icon(tone, size)
            self._images[tone] = ImageTk.PhotoImage(image, master=master)

    def get(self, tone: str) -> ImageTk.PhotoImage:
        return self._images.get(tone, self._images["neutral"])
