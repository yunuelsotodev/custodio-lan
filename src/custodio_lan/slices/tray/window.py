"""Ventana Tkinter: configuración de respaldo, conexión/clúster e historial."""

from __future__ import annotations

import logging
import os
import sys
import tkinter as tk
from collections.abc import Callable
from datetime import date, datetime
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk
from uuid import uuid4

from custodio_lan.shared.formatting import format_local_datetime
from custodio_lan.shared.paths import split_destination_path
from custodio_lan.slices.autostart.api import AutostartController
from custodio_lan.slices.backups.api import BackupCoordinator, ManualRunStatus
from custodio_lan.slices.cluster.api import (
    DEFAULT_DISCOVERY_PORT,
    ClusterClientView,
    ClusterRole,
    ClusterRunView,
    ClusterService,
    generate_cluster_key,
    local_ipv4_addresses,
)
from custodio_lan.slices.history.api import (
    HistoryExportError,
    HistoryService,
    RunRecord,
    RunStatus,
    write_history_xlsx,
)
from custodio_lan.slices.settings.api import (
    AppSettings,
    ClusterSettings,
    NasSettings,
    NodeRole,
    ScheduleSettings,
    SettingsError,
    SettingsService,
    SettingsValidationError,
    SmtpSecurity,
    SmtpSettings,
    SourceFolder,
)
from custodio_lan.slices.tray.presentation import (
    WEEKDAY_LABELS,
    build_cluster_history_export,
    build_local_history_export,
    client_status_tone,
    format_client_row,
    format_cluster_history_row,
    format_cluster_run_detail,
    format_history_row,
    format_history_summary,
    format_run_detail,
    history_status_tone,
    matches_local_date,
    matches_status_filter,
)
from custodio_lan.slices.tray.status_icons import StatusLightOverlay

logger = logging.getLogger(__name__)

_SECURITY_LABELS: dict[SmtpSecurity, str] = {
    SmtpSecurity.STARTTLS: "STARTTLS (recomendado, puerto 587)",
    SmtpSecurity.SSL: "SSL/TLS (puerto 465)",
    SmtpSecurity.NONE: "Sin cifrado (solo red interna)",
}
_LABEL_TO_SECURITY: dict[str, SmtpSecurity] = {
    label: security for security, label in _SECURITY_LABELS.items()
}
_DEFAULT_PORTS: dict[SmtpSecurity, int] = {
    SmtpSecurity.STARTTLS: 587,
    SmtpSecurity.SSL: 465,
    SmtpSecurity.NONE: 25,
}
_HISTORY_STATUS_FILTERS: dict[str, RunStatus | None] = {
    "Todos los estatus": None,
    "Éxito": RunStatus.EXITO,
    "En curso": RunStatus.EN_CURSO,
    "Fallo": RunStatus.FALLO,
}

# clave, encabezado, ancho, alineación, ¿se estira?
_HISTORY_COLUMNS = (
    ("equipo", "Equipo", 150, "w", False),
    ("inicio", "Inicio", 115, "w", False),
    ("tipo", "Tipo", 80, "center", False),
    ("resultado", "Resultado", 92, "w", False),
    ("razon", "Razón de inicio", 140, "w", False),
    ("duracion", "Duración", 75, "center", False),
    ("archivos", "Archivos", 155, "w", True),
    ("tamano", "Tamaño", 70, "e", False),
)
_CLIENT_COLUMNS = (
    ("apodo", "Apodo", 130, "w", False),
    ("equipo", "Equipo", 140, "w", True),
    ("usuario", "Usuario", 95, "w", False),
    ("estado", "Estado de conexión", 180, "w", False),
    ("conexion", "Última conexión", 115, "w", False),
    ("respaldo", "Último respaldo", 160, "w", False),
)


class SettingsWindow:
    """Ventana principal oculta que se muestra desde la bandeja del sistema."""

    def __init__(
        self,
        root: tk.Tk,
        settings_service: SettingsService,
        history_service: HistoryService,
        coordinator: BackupCoordinator,
        cluster_service: ClusterService,
        autostart: AutostartController,
        autostart_command: str,
        on_saved: Callable[[AppSettings], None],
        on_check_updates: Callable[[], None] | None = None,
        on_apply_update: Callable[[], None] | None = None,
    ) -> None:
        self.root = root
        self._settings_service = settings_service
        self._history_service = history_service
        self._coordinator = coordinator
        self._cluster_service = cluster_service
        self._autostart = autostart
        self._autostart_command = autostart_command
        self._on_saved = on_saved
        self._on_check_updates = on_check_updates
        self._on_apply_update = on_apply_update

        self._loaded = AppSettings()
        self._sources: list[SourceFolder] = []
        self._run_details: dict[str, str] = {}
        self._filter_node_by_label: dict[str, str | None] = {}
        self._clients_by_iid: dict[str, ClusterClientView] = {}
        self._clients_panel_visible = False
        self._date_filter_from: date | None = None
        self._date_filter_to: date | None = None
        self._visible_local_runs: list[RunRecord] = []
        self._visible_cluster_views: list[ClusterRunView] = []
        self._auto_refresh_id: str | None = None

        # Respaldo
        self._destination_base_var = tk.StringVar()
        self._destination_folder_var = tk.StringVar()
        self._nas_user_var = tk.StringVar()
        self._nas_password_var = tk.StringVar()
        self._weekday_var = tk.StringVar()
        self._time_var = tk.StringVar()
        self._smtp_host_var = tk.StringVar()
        self._smtp_port_var = tk.StringVar()
        self._smtp_security_var = tk.StringVar()
        self._smtp_user_var = tk.StringVar()
        self._smtp_password_var = tk.StringVar()
        self._smtp_from_var = tk.StringVar()
        self._smtp_to_var = tk.StringVar()
        self._autostart_var = tk.BooleanVar(value=True)
        self._status_var = tk.StringVar()

        # Conexión / clúster
        self._role_var = tk.StringVar()
        self._cluster_port_var = tk.StringVar(value="8765")
        self._main_host_var = tk.StringVar()
        self._cluster_key_var = tk.StringVar()
        self._main_address_hint_var = tk.StringVar()
        self._connection_status_var = tk.StringVar()

        # Historial
        self._history_summary_var = tk.StringVar()
        self._history_filter_var = tk.StringVar(value="Todos los equipos")
        self._history_status_filter_var = tk.StringVar(value="Todos los estatus")
        self._date_filter_summary_var = tk.StringVar(value="Fechas: todas")

        # Actualizaciones
        self._update_status_var = tk.StringVar(
            value="Actualizaciones: pendiente de comprobar."
        )

        self._configure_root()
        self._build_ui()
        self._load_form()
        self.refresh_history()

    # ------------------------------------------------------------------
    # Construcción
    # ------------------------------------------------------------------
    def _configure_root(self) -> None:
        self.root.title("custodio-lan")
        screen_width = self.root.winfo_screenwidth()
        screen_height = self.root.winfo_screenheight()
        width = min(980, max(840, screen_width - 80))
        height = min(800, max(660, screen_height - 100))
        pos_x = max(0, (screen_width - width) // 2)
        pos_y = max(0, (screen_height - height) // 2 - 20)
        self.root.geometry(f"{width}x{height}+{pos_x}+{pos_y}")
        self.root.minsize(840, 640)
        try:
            style = ttk.Style(self.root)
            if "vista" in style.theme_names():
                style.theme_use("vista")
            style.configure("Hint.TLabel", foreground="#555555")
        except tk.TclError:
            logger.debug("No se pudo configurar el tema ttk", exc_info=True)
        self.root.protocol("WM_DELETE_WINDOW", self.hide)

    def _build_ui(self) -> None:
        container = ttk.Frame(self.root, padding=12)
        container.pack(fill="both", expand=True)

        actions = ttk.Frame(container)
        actions.pack(side="bottom", fill="x", pady=(8, 0))
        ttk.Button(actions, text="Guardar configuración", command=self._on_save).pack(
            side="left"
        )
        ttk.Button(actions, text="Respaldar ahora", command=self._on_run_now).pack(
            side="left", padx=(8, 0)
        )
        ttk.Button(
            actions, text="Detener respaldo", command=self.request_stop_backup
        ).pack(side="left", padx=(8, 0))
        self._status_label = ttk.Label(
            actions,
            textvariable=self._status_var,
            wraplength=520,
            justify="left",
        )
        self._status_label.pack(side="left", fill="x", expand=True, padx=(12, 0))

        update_frame = ttk.Frame(container)
        update_frame.pack(side="top", fill="x", pady=(0, 6))
        self._apply_update_button = ttk.Button(
            update_frame,
            text="Actualizar ahora",
            command=self._on_apply_update_clicked,
            state="disabled",
        )
        self._apply_update_button.pack(side="right")
        self._check_updates_button = ttk.Button(
            update_frame,
            text="Buscar actualizaciones",
            command=self._on_check_updates_clicked,
        )
        self._check_updates_button.pack(side="right", padx=(0, 6))
        if self._on_check_updates is None:
            self._check_updates_button.configure(state="disabled")
        ttk.Label(
            update_frame,
            textvariable=self._update_status_var,
            style="Hint.TLabel",
            wraplength=520,
            justify="left",
        ).pack(side="left", fill="x", expand=True, padx=(0, 8))

        self._notebook = ttk.Notebook(container)
        self._notebook.pack(side="top", fill="both", expand=True)

        self._config_tab = ttk.Frame(self._notebook, padding=12)
        self._connection_tab = ttk.Frame(self._notebook, padding=12)
        self._history_tab = ttk.Frame(self._notebook, padding=12)
        self._notebook.add(self._config_tab, text="Respaldo")
        self._notebook.add(self._connection_tab, text="Conexión")
        self._notebook.add(self._history_tab, text="Historial")

        self._build_config_tab()
        self._build_connection_tab()
        self._build_history_tab()
        self._notebook.bind("<<NotebookTabChanged>>", self._on_tab_changed)

    # -------------------------- Tab Respaldo --------------------------
    def _build_config_tab(self) -> None:
        parent = self._config_tab

        sources_frame = ttk.LabelFrame(
            parent, text="Carpetas que se van a respaldar", padding=8
        )
        sources_frame.pack(fill="x", pady=(0, 6))
        list_container = ttk.Frame(sources_frame)
        list_container.pack(side="left", fill="both", expand=True)
        self._sources_listbox = tk.Listbox(
            list_container,
            height=3,
            selectmode="extended",
            exportselection=False,
            activestyle="none",
        )
        sources_scroll = ttk.Scrollbar(
            list_container, orient="vertical", command=self._sources_listbox.yview
        )
        self._sources_listbox.configure(yscrollcommand=sources_scroll.set)
        self._sources_listbox.pack(side="left", fill="both", expand=True)
        sources_scroll.pack(side="right", fill="y")

        source_buttons = ttk.Frame(sources_frame)
        source_buttons.pack(side="left", fill="y", padx=(10, 0))
        ttk.Button(
            source_buttons, text="Añadir carpeta…", command=self._on_add_source
        ).pack(fill="x", pady=(0, 6))
        ttk.Button(
            source_buttons, text="Quitar de la lista", command=self._on_remove_source
        ).pack(fill="x")
        ttk.Label(
            source_buttons,
            text="Quitar de la lista no borra archivos.",
            style="Hint.TLabel",
        ).pack(fill="x", pady=(6, 0))

        dest_frame = ttk.LabelFrame(
            parent, text="Destino en el NAS (carpeta compartida SMB)", padding=8
        )
        dest_frame.pack(fill="x", pady=(0, 6))
        dest_row = ttk.Frame(dest_frame)
        dest_row.pack(fill="x")
        ttk.Label(dest_row, text="Carpeta base:").pack(side="left", padx=(0, 6))
        ttk.Entry(dest_row, textvariable=self._destination_base_var).pack(
            side="left", fill="x", expand=True
        )
        ttk.Button(
            dest_row, text="Examinar…", command=self._on_browse_destination
        ).pack(side="left", padx=(8, 0))
        folder_row = ttk.Frame(dest_frame)
        folder_row.pack(fill="x", pady=(4, 0))
        ttk.Label(folder_row, text="Nombre de la carpeta de destino:").pack(side="left")
        ttk.Entry(folder_row, textvariable=self._destination_folder_var, width=32).pack(
            side="left", padx=(6, 12)
        )
        ttk.Label(
            folder_row,
            text="Ej.: PC-Sergio → los respaldos van dentro de esa carpeta.",
            style="Hint.TLabel",
        ).pack(side="left")
        nas_row = ttk.Frame(dest_frame)
        if sys.platform != "darwin":
            nas_row.pack(fill="x", pady=(4, 0))
            ttk.Label(nas_row, text="Usuario del NAS (opcional):").pack(side="left")
            ttk.Entry(nas_row, textvariable=self._nas_user_var, width=20).pack(
                side="left", padx=(6, 14)
            )
            ttk.Label(nas_row, text="Contraseña del NAS (opcional):").pack(side="left")
            ttk.Entry(
                nas_row, textvariable=self._nas_password_var, show="*", width=20
            ).pack(side="left", padx=(6, 0))
        if sys.platform == "darwin":
            destination_hint = (
                "Ruta base: /Volumes/NAS/Respaldos. En macOS monta primero el recurso "
                "compartido en Finder (smb://servidor/recurso); las credenciales del NAS "
                "se gestionan en Finder y aquí se dejan en blanco."
            )
        else:
            destination_hint = (
                "Ruta base: \\\\NAS\\Respaldos. Usuario y contraseña del NAS son opcionales "
                "(en blanco = acceso de Windows o invitado). Solo se usan con rutas UNC; "
                "la contraseña del NAS se cifra con DPAPI (vacía = conservar la actual)."
            )
        ttk.Label(
            dest_frame,
            text=destination_hint,
            style="Hint.TLabel",
            wraplength=820,
            justify="left",
        ).pack(fill="x", pady=(4, 0))

        middle = ttk.Frame(parent)
        middle.pack(fill="x", pady=(0, 6))
        schedule_frame = ttk.LabelFrame(
            middle, text="Programación semanal (hora local del sistema)", padding=8
        )
        schedule_frame.pack(side="left", fill="both", expand=True, padx=(0, 8))
        schedule_row = ttk.Frame(schedule_frame)
        schedule_row.pack(fill="x")
        ttk.Label(schedule_row, text="Día:").pack(side="left")
        self._weekday_combo = ttk.Combobox(
            schedule_row,
            textvariable=self._weekday_var,
            values=WEEKDAY_LABELS,
            state="readonly",
            width=11,
        )
        self._weekday_combo.pack(side="left", padx=(4, 12))
        ttk.Label(schedule_row, text="Hora (HH:MM):").pack(side="left")
        ttk.Entry(schedule_row, textvariable=self._time_var, width=8).pack(
            side="left", padx=(4, 0)
        )
        ttk.Label(
            schedule_frame,
            text=(
                "Solo existe un completo inicial; el resto son diferenciales contra él. "
                "Si el equipo estaba apagado, se ejecuta al iniciar y el historial indica el motivo."
            ),
            style="Hint.TLabel",
            wraplength=480,
            justify="left",
        ).pack(fill="x", pady=(4, 0))

        autostart_frame = ttk.LabelFrame(middle, text="Segundo plano", padding=8)
        autostart_frame.pack(side="left", fill="both")
        autostart_text = (
            "Iniciar automáticamente al iniciar sesión"
            if sys.platform == "darwin"
            else "Iniciar automáticamente con Windows"
        )
        ttk.Checkbutton(
            autostart_frame,
            text=autostart_text,
            variable=self._autostart_var,
        ).pack(anchor="w")
        ttk.Label(
            autostart_frame,
            text=(
                "La app queda en la bandeja del sistema. Desmarcar solo quita su "
                "inicio automático; nunca borra archivos."
            ),
            style="Hint.TLabel",
            wraplength=270,
            justify="left",
        ).pack(fill="x", pady=(6, 0))

        smtp_frame = ttk.LabelFrame(
            parent, text="Correo de aviso cuando falle un respaldo (SMTP)", padding=8
        )
        smtp_frame.pack(fill="x", pady=(0, 4))
        smtp_frame.columnconfigure(1, weight=1)
        smtp_frame.columnconfigure(3, weight=1)

        ttk.Label(smtp_frame, text="Servidor SMTP:").grid(
            row=0, column=0, sticky="w", padx=(0, 6), pady=3
        )
        ttk.Entry(smtp_frame, textvariable=self._smtp_host_var).grid(
            row=0, column=1, sticky="ew", padx=(0, 12), pady=3
        )
        ttk.Label(smtp_frame, text="Puerto:").grid(
            row=0, column=2, sticky="w", padx=(0, 6), pady=3
        )
        ttk.Entry(smtp_frame, textvariable=self._smtp_port_var, width=10).grid(
            row=0, column=3, sticky="w", pady=3
        )

        ttk.Label(smtp_frame, text="Seguridad:").grid(
            row=1, column=0, sticky="w", padx=(0, 6), pady=3
        )
        self._security_combo = ttk.Combobox(
            smtp_frame,
            textvariable=self._smtp_security_var,
            values=list(_SECURITY_LABELS.values()),
            state="readonly",
        )
        self._security_combo.grid(row=1, column=1, sticky="ew", padx=(0, 12), pady=3)
        self._security_combo.bind("<<ComboboxSelected>>", self._on_security_selected)
        ttk.Label(smtp_frame, text="Usuario:").grid(
            row=1, column=2, sticky="w", padx=(0, 6), pady=3
        )
        ttk.Entry(smtp_frame, textvariable=self._smtp_user_var).grid(
            row=1, column=3, sticky="ew", pady=3
        )

        ttk.Label(smtp_frame, text="Contraseña:").grid(
            row=2, column=0, sticky="w", padx=(0, 6), pady=3
        )
        ttk.Entry(smtp_frame, textvariable=self._smtp_password_var, show="*").grid(
            row=2, column=1, sticky="ew", padx=(0, 12), pady=3
        )
        ttk.Label(smtp_frame, text="Remitente:").grid(
            row=2, column=2, sticky="w", padx=(0, 6), pady=3
        )
        ttk.Entry(smtp_frame, textvariable=self._smtp_from_var).grid(
            row=2, column=3, sticky="ew", pady=3
        )

        ttk.Label(smtp_frame, text="Destinatario:").grid(
            row=3, column=0, sticky="w", padx=(0, 6), pady=3
        )
        ttk.Entry(smtp_frame, textvariable=self._smtp_to_var).grid(
            row=3, column=1, sticky="ew", padx=(0, 12), pady=3
        )
        ttk.Label(
            smtp_frame,
            text=(
                "Contraseña cifrada con DPAPI. Vacía = conservar la actual. "
                "El correo solo se envía si falla un respaldo."
            ),
            style="Hint.TLabel",
            wraplength=360,
            justify="left",
        ).grid(row=3, column=2, columnspan=2, sticky="w", pady=3)

    # -------------------------- Tab Conexión --------------------------
    def _build_connection_tab(self) -> None:
        parent = self._connection_tab
        role_frame = ttk.LabelFrame(
            parent, text="¿Qué tipo de equipo es este?", padding=10
        )
        role_frame.pack(fill="x", pady=(0, 8))
        ttk.Radiobutton(
            role_frame,
            text="Main (equipo principal)",
            variable=self._role_var,
            value=NodeRole.MAIN.value,
            command=self._on_role_changed,
        ).pack(anchor="w")
        ttk.Label(
            role_frame,
            text=(
                "Hace sus propios respaldos y además centraliza el estado de conexión y "
                "el historial de todos los equipos user de la red local."
            ),
            style="Hint.TLabel",
            wraplength=800,
            justify="left",
        ).pack(anchor="w", padx=(24, 0), pady=(0, 6))
        ttk.Radiobutton(
            role_frame,
            text="Usuario (equipo cliente)",
            variable=self._role_var,
            value=NodeRole.USER.value,
            command=self._on_role_changed,
        ).pack(anchor="w")
        ttk.Label(
            role_frame,
            text=(
                "Hace sus propios respaldos, conserva su historial local y lo envía al "
                "equipo main cuando está conectado."
            ),
            style="Hint.TLabel",
            wraplength=800,
            justify="left",
        ).pack(anchor="w", padx=(24, 0))

        self._main_options = ttk.LabelFrame(parent, text="Datos del equipo main", padding=10)
        port_row = ttk.Frame(self._main_options)
        port_row.pack(fill="x")
        ttk.Label(port_row, text="Puerto de escucha del main:").pack(side="left")
        ttk.Entry(port_row, textvariable=self._cluster_port_var, width=8).pack(
            side="left", padx=(6, 0)
        )
        key_row = ttk.Frame(self._main_options)
        key_row.pack(fill="x", pady=(8, 0))
        ttk.Label(key_row, text="Clave de conexión del clúster:").pack(side="left")
        ttk.Entry(key_row, textvariable=self._cluster_key_var, width=32).pack(
            side="left", padx=(6, 8)
        )
        ttk.Button(
            key_row, text="Generar clave", command=self._generate_cluster_key
        ).pack(side="left")
        ttk.Label(
            self._main_options,
            textvariable=self._main_address_hint_var,
            style="Hint.TLabel",
            wraplength=820,
            justify="left",
        ).pack(fill="x", pady=(8, 0))

        self._user_options = ttk.LabelFrame(parent, text="Datos del equipo usuario", padding=10)
        user_row = ttk.Frame(self._user_options)
        user_row.pack(fill="x")
        ttk.Label(user_row, text="Dirección del main (IP o nombre, opcional):").pack(
            side="left"
        )
        ttk.Entry(user_row, textvariable=self._main_host_var, width=22).pack(
            side="left", padx=(6, 14)
        )
        ttk.Label(user_row, text="Puerto del main:").pack(side="left")
        ttk.Entry(user_row, textvariable=self._cluster_port_var, width=8).pack(
            side="left", padx=(6, 0)
        )
        user_key_row = ttk.Frame(self._user_options)
        user_key_row.pack(fill="x", pady=(8, 0))
        ttk.Label(user_key_row, text="Clave de conexión:").pack(side="left")
        ttk.Entry(
            user_key_row, textvariable=self._cluster_key_var, show="*", width=32
        ).pack(side="left", padx=(6, 0))
        ttk.Label(
            self._user_options,
            text=(
                "Si dejas la dirección vacía, la app buscará el main automáticamente en "
                "la red local (UDP 8766). Si la escribes, se intenta primero y se recurre "
                "al descubrimiento si no responde. La clave debe coincidir con la del "
                "main; si la dejas vacía al editar, se conserva la guardada."
            ),
            style="Hint.TLabel",
            wraplength=820,
            justify="left",
        ).pack(fill="x", pady=(8, 0))

        status_frame = ttk.LabelFrame(parent, text="Estado de la conexión", padding=10)
        status_frame.pack(fill="both", expand=True)
        ttk.Label(
            status_frame,
            textvariable=self._connection_status_var,
            style="Hint.TLabel",
            wraplength=840,
            justify="left",
            anchor="nw",
        ).pack(fill="x")
        ttk.Button(
            status_frame, text="Actualizar estado", command=self.refresh_connection_status
        ).pack(anchor="w", pady=(10, 0))

    # -------------------------- Tab Historial -------------------------
    def _build_history_tab(self) -> None:
        # Divisor vertical: arriba el panel de equipos del clúster (main) y
        # abajo el historial con su detalle. Arrastrar la barra reparte el
        # espacio entre ambos.
        self._history_split = tk.PanedWindow(
            self._history_tab,
            orient=tk.VERTICAL,
            sashrelief=tk.RAISED,
            sashwidth=8,
            sashcursor="sb_v_double_arrow",
            showhandle=False,
            opaqueresize=True,
            bd=0,
        )
        self._history_split.pack(fill="both", expand=True)
        self._history_bottom = ttk.Frame(self._history_split)

        self._clients_frame = ttk.LabelFrame(
            self._history_split, text="Equipos del clúster (main)", padding=6
        )
        clients_actions = ttk.Frame(self._clients_frame)
        clients_actions.pack(side="bottom", fill="x", pady=(4, 0))
        ttk.Button(
            clients_actions,
            text="Editar apodo…",
            command=self._on_edit_alias,
        ).pack(side="left")
        ttk.Label(
            clients_actions,
            text=(
                "Selecciona un equipo y pulsa «Editar apodo…» (o doble clic). "
                "Deja el apodo vacío para usar el nombre real. "
                "Arrastra la barra inferior para cambiar el tamaño."
            ),
            style="Hint.TLabel",
            wraplength=600,
            justify="left",
        ).pack(side="left", padx=(10, 0))
        clients_tree_frame = ttk.Frame(self._clients_frame)
        clients_tree_frame.pack(side="top", fill="both", expand=True)
        self._clients_tree = ttk.Treeview(
            clients_tree_frame,
            columns=[column[0] for column in _CLIENT_COLUMNS],
            show="headings",
            selectmode="browse",
            height=4,
        )
        for key, heading, width, anchor, stretch in _CLIENT_COLUMNS:
            self._clients_tree.heading(key, text=heading)
            self._clients_tree.column(
                key, width=width, minwidth=55, anchor=anchor, stretch=stretch
            )
        clients_scroll = ttk.Scrollbar(
            clients_tree_frame, orient="vertical", command=self._clients_tree.yview
        )
        self._clients_tree.configure(yscrollcommand=clients_scroll.set)
        self._clients_tree.pack(side="left", fill="both", expand=True)
        clients_scroll.pack(side="right", fill="y")
        self._clients_tree.bind("<Double-Button-1>", self._on_edit_alias)
        self._clients_lights = StatusLightOverlay(
            self._clients_tree,
            "estado",
            scrollbar=clients_scroll,
            on_double_click=self._on_edit_alias,
        )

        self._history_toolbar = ttk.Frame(self._history_bottom)
        self._history_toolbar.pack(fill="x", pady=(0, 8))
        ttk.Button(
            self._history_toolbar, text="Actualizar", command=self.refresh_history
        ).pack(side="left")
        self._filter_label = ttk.Label(self._history_toolbar, text="Equipo:")
        self._history_filter_combo = ttk.Combobox(
            self._history_toolbar,
            textvariable=self._history_filter_var,
            values=["Todos los equipos"],
            state="readonly",
            width=30,
        )
        self._history_filter_combo.bind("<<ComboboxSelected>>", self._on_filter_changed)
        self._filter_label.pack(side="left", padx=(16, 4))
        self._history_filter_combo.pack(side="left")
        self._history_summary_label = ttk.Label(
            self._history_toolbar,
            textvariable=self._history_summary_var,
            style="Hint.TLabel",
        )
        self._history_summary_label.pack(side="left", padx=(12, 0))
        ttk.Button(
            self._history_toolbar,
            text="Copiar detalle",
            command=self._on_copy_detail,
        ).pack(side="right")

        self._history_filter_row = ttk.Frame(self._history_bottom)
        self._history_filter_row.pack(fill="x", pady=(0, 6))
        ttk.Button(
            self._history_filter_row,
            text="Filtrar por fecha…",
            command=self._on_filter_by_date,
        ).pack(side="left")
        self._clear_date_filter_button = ttk.Button(
            self._history_filter_row,
            text="Quitar filtro de fecha",
            command=self._clear_date_filter,
            state="disabled",
        )
        self._clear_date_filter_button.pack(side="left", padx=(6, 0))
        ttk.Label(
            self._history_filter_row,
            textvariable=self._date_filter_summary_var,
            style="Hint.TLabel",
        ).pack(side="left", padx=(10, 0))
        ttk.Label(self._history_filter_row, text="Estatus:").pack(
            side="left", padx=(16, 4)
        )
        self._history_status_combo = ttk.Combobox(
            self._history_filter_row,
            textvariable=self._history_status_filter_var,
            values=list(_HISTORY_STATUS_FILTERS),
            state="readonly",
            width=16,
        )
        self._history_status_combo.bind(
            "<<ComboboxSelected>>", self._on_status_filter_changed
        )
        self._history_status_combo.pack(side="left")
        ttk.Button(
            self._history_filter_row,
            text="Exportar Excel…",
            command=self._on_export_history,
        ).pack(side="right")

        tree_frame = ttk.Frame(self._history_bottom)
        tree_frame.pack(fill="both", expand=True, pady=(0, 8))
        self._tree = ttk.Treeview(
            tree_frame,
            columns=[column[0] for column in _HISTORY_COLUMNS],
            show="headings",
            selectmode="browse",
            height=11,
        )
        for key, heading, width, anchor, stretch in _HISTORY_COLUMNS:
            self._tree.heading(key, text=heading)
            self._tree.column(
                key, width=width, minwidth=55, anchor=anchor, stretch=stretch
            )
        tree_scroll = ttk.Scrollbar(
            tree_frame, orient="vertical", command=self._tree.yview
        )
        self._tree.configure(yscrollcommand=tree_scroll.set)
        self._tree.pack(side="left", fill="both", expand=True)
        tree_scroll.pack(side="right", fill="y")
        self._tree.bind("<<TreeviewSelect>>", self._on_select_run)
        self._history_lights = StatusLightOverlay(
            self._tree, "resultado", scrollbar=tree_scroll
        )

        detail_frame = ttk.LabelFrame(
            self._history_bottom, text="Detalle de la ejecución seleccionada", padding=6
        )
        detail_frame.pack(fill="both", expand=True)
        self._detail_text = tk.Text(
            detail_frame, height=9, wrap="word", state="disabled", relief="flat"
        )
        detail_scroll = ttk.Scrollbar(
            detail_frame, orient="vertical", command=self._detail_text.yview
        )
        self._detail_text.configure(yscrollcommand=detail_scroll.set)
        self._detail_text.pack(side="left", fill="both", expand=True)
        detail_scroll.pack(side="right", fill="y")

        self._history_split.add(self._history_bottom, minsize=170, stretch="always")

    # ------------------------------------------------------------------
    # Formulario de respaldo
    # ------------------------------------------------------------------
    def _load_form(self) -> None:
        try:
            loaded = self._settings_service.load()
        except SettingsError as exc:
            logger.exception("No se pudo cargar la configuración")
            messagebox.showerror(
                "Configuración",
                f"No se pudo leer la configuración guardada:\n{exc}\n\n"
                "Se muestran valores vacíos; al guardar se creará una versión nueva.",
                parent=self.root,
            )
            loaded = AppSettings()
        self._apply_to_form(loaded)

    def _apply_to_form(self, settings: AppSettings) -> None:
        self._loaded = settings
        self._sources = list(settings.sources)
        self._refresh_sources_listbox()

        base_text = settings.nas_base_path
        folder_text = settings.destination_folder_name
        if not base_text and not folder_text and settings.destination_root:
            derived_base, derived_name = split_destination_path(settings.destination_root)
            if derived_base:
                base_text, folder_text = derived_base, derived_name
            else:
                base_text, folder_text = derived_name, ""
        self._destination_base_var.set(base_text)
        self._destination_folder_var.set(folder_text)
        if sys.platform == "darwin":
            self._nas_user_var.set("")
            self._nas_password_var.set("")
        else:
            self._nas_user_var.set(settings.nas.username)
            self._nas_password_var.set("")

        weekday = settings.schedule.weekday
        if weekday is None or not 0 <= weekday < len(WEEKDAY_LABELS):
            weekday = 0
        self._weekday_var.set(WEEKDAY_LABELS[weekday])
        self._time_var.set(settings.schedule.at_time or "20:00")

        self._smtp_host_var.set(settings.smtp.host)
        self._smtp_port_var.set(str(settings.smtp.port))
        self._smtp_security_var.set(
            _SECURITY_LABELS.get(settings.smtp.security, _SECURITY_LABELS[SmtpSecurity.STARTTLS])
        )
        self._smtp_user_var.set(settings.smtp.username)
        self._smtp_password_var.set("")
        self._smtp_from_var.set(settings.smtp.from_address)
        self._smtp_to_var.set(settings.smtp.to_address)

        cluster = settings.cluster
        role = cluster.role
        self._role_var.set(role.value if role is not None else "")
        self._cluster_port_var.set(str(cluster.port or 8765))
        self._main_host_var.set(cluster.main_host)
        if role is NodeRole.MAIN and cluster.key_protected:
            try:
                self._cluster_key_var.set(
                    self._settings_service.reveal_cluster_key(cluster) or ""
                )
            except Exception:
                logger.exception("No se pudo recuperar la clave del clúster")
                self._cluster_key_var.set("")
        else:
            self._cluster_key_var.set("")
        self._on_role_changed(reveal_key=False)

        if settings.saved_at is None:
            self._autostart_var.set(True)
        else:
            try:
                self._autostart_var.set(self._autostart.is_enabled())
            except Exception:
                logger.exception("No se pudo consultar el inicio automático")
                self._autostart_var.set(False)

    def _refresh_sources_listbox(self) -> None:
        self._sources_listbox.delete(0, "end")
        for source in self._sources:
            self._sources_listbox.insert("end", source.path)

    def _on_add_source(self) -> None:
        folder = filedialog.askdirectory(
            title="Selecciona una carpeta para respaldar", parent=self.root
        )
        if not folder:
            return
        comparison = folder.casefold()
        if any(source.path.casefold() == comparison for source in self._sources):
            messagebox.showinfo(
                "Carpeta duplicada", "Esa carpeta ya está en la lista.", parent=self.root
            )
            return
        self._sources.append(SourceFolder(source_id=f"src-{uuid4().hex[:8]}", path=folder))
        self._refresh_sources_listbox()
        self._set_status("Carpeta añadida a la lista. Pulsa «Guardar configuración» para aplicarla.")

    def _on_remove_source(self) -> None:
        selected = list(self._sources_listbox.curselection())
        if not selected:
            messagebox.showinfo(
                "Quitar de la lista",
                "Selecciona primero una o más carpetas de la lista.",
                parent=self.root,
            )
            return
        for index in reversed(selected):
            self._sources.pop(index)
        self._refresh_sources_listbox()
        self._set_status(
            "Carpeta(s) quitada(s) de la lista. No se ha borrado ningún archivo; "
            "pulsa «Guardar configuración» para aplicar el cambio."
        )

    def _on_browse_destination(self) -> None:
        current = self._destination_base_var.get().strip()
        initial = current if current and self._is_existing_dir(current) else None
        folder = filedialog.askdirectory(
            title="Selecciona la carpeta base en el NAS",
            initialdir=initial,
            parent=self.root,
            mustexist=False,
        )
        if folder:
            self._destination_base_var.set(folder)

    @staticmethod
    def _is_existing_dir(path_text: str) -> bool:
        return bool(path_text) and os.path.isdir(path_text)

    def _on_security_selected(self, _event: object = None) -> None:
        security = _LABEL_TO_SECURITY.get(
            self._smtp_security_var.get(), SmtpSecurity.STARTTLS
        )
        try:
            current_port = int(self._smtp_port_var.get().strip())
        except ValueError:
            current_port = -1
        if current_port in _DEFAULT_PORTS.values():
            self._smtp_port_var.set(str(_DEFAULT_PORTS[security]))

    def _set_status(self, message: str, *, error: bool = False) -> None:
        self._status_var.set(message)
        try:
            self._status_label.configure(foreground="#b02a37" if error else "#0f5132")
        except tk.TclError:
            pass

    # ------------------------------------------------------------------
    # Actualizaciones
    # ------------------------------------------------------------------
    def _on_check_updates_clicked(self) -> None:
        if self._on_check_updates is not None:
            self._on_check_updates()

    def _on_apply_update_clicked(self) -> None:
        if self._on_apply_update is not None:
            self._on_apply_update()

    def set_update_state(
        self, message: str, *, available: bool = False, busy: bool = False
    ) -> None:
        self._update_status_var.set(message)
        check_state = "disabled" if busy or self._on_check_updates is None else "normal"
        apply_state = (
            "normal"
            if available and not busy and self._on_apply_update is not None
            else "disabled"
        )
        try:
            self._check_updates_button.configure(state=check_state)
            self._apply_update_button.configure(state=apply_state)
        except tk.TclError:
            pass

    # ------------------------------------------------------------------
    # Conexión / clúster
    # ------------------------------------------------------------------
    def _selected_role(self) -> NodeRole | None:
        raw = self._role_var.get()
        if raw == NodeRole.MAIN.value:
            return NodeRole.MAIN
        if raw == NodeRole.USER.value:
            return NodeRole.USER
        return None

    def _on_role_changed(self, reveal_key: bool = True) -> None:
        role = self._selected_role()
        self._main_options.pack_forget()
        self._user_options.pack_forget()
        if role is NodeRole.MAIN:
            self._main_options.pack(fill="x", pady=(0, 8))
            if (
                reveal_key
                and not self._cluster_key_var.get().strip()
                and self._loaded.cluster.key_protected
            ):
                try:
                    existing = self._settings_service.reveal_cluster_key(
                        self._loaded.cluster
                    )
                    if existing:
                        self._cluster_key_var.set(existing)
                except Exception:
                    logger.exception("No se pudo recuperar la clave del clúster")
            self._update_main_address_hint()
        elif role is NodeRole.USER:
            self._user_options.pack(fill="x", pady=(0, 8))
        self.refresh_connection_status()

    def _generate_cluster_key(self) -> None:
        self._cluster_key_var.set(generate_cluster_key())
        self._set_status("Clave nueva generada en el formulario. Pulsa «Guardar configuración».")

    def _update_main_address_hint(self) -> None:
        try:
            port = int(self._cluster_port_var.get().strip())
        except ValueError:
            port = 8765
        addresses = ", ".join(local_ipv4_addresses())
        self._main_address_hint_var.set(
            f"IP(s) local(es) de este equipo: {addresses}\n"
            f"Puerto TCP del main: {port} · Descubrimiento automático UDP: {DEFAULT_DISCOVERY_PORT}\n"
            "En cada equipo user: elige «Usuario», escribe la misma clave y deja la "
            "dirección vacía (se buscará este equipo en la red) o escribe una de estas IP "
            "y el puerto. Si no conectan, permite Python en el firewall del sistema "
            "para la red local (Firewall de Windows o ajustes de Red de macOS)."
        )

    def refresh_connection_status(self) -> None:
        try:
            status = self._cluster_service.status()
        except Exception:
            logger.exception("No se pudo consultar el estado del clúster")
            self._connection_status_var.set("No se pudo consultar el estado del clúster.")
            return
        selected_role = self._selected_role()
        saved_role = self._loaded.cluster.role
        if selected_role is None:
            text = (
                "Elige si este equipo será «Main» o «Usuario» y pulsa «Guardar configuración».\n\n"
                "El main hace sus propios respaldos y además reúne el estado y el historial "
                "de todos los equipos user de la red local. El user hace sus respaldos y "
                "reporta al main."
            )
        elif selected_role is NodeRole.MAIN:
            lines: list[str] = []
            if saved_role is not NodeRole.MAIN:
                lines.append("Pulsa «Guardar configuración» para iniciar el servidor del main.")
            elif status.role is ClusterRole.MAIN and status.main_server_running:
                lines.append("Servidor del main activo.")
                if status.listen_addresses:
                    lines.append("Escuchando en: " + ", ".join(status.listen_addresses))
                lines.append(f"Descubrimiento automático UDP activo en el puerto {DEFAULT_DISCOVERY_PORT}.")
            elif status.main_error:
                lines.append("No se pudo iniciar el servidor del main: " + status.main_error)
            else:
                lines.append("Iniciando servidor del main…")
            if saved_role is NodeRole.MAIN and status.discovery_error:
                lines.append(
                    "Descubrimiento automático no disponible: "
                    + status.discovery_error
                    + " Los users aún pueden conectarse con tu IP y puerto."
                )
            if saved_role is NodeRole.MAIN and status.role is ClusterRole.MAIN:
                try:
                    clients = self._cluster_service.list_clients()
                except Exception:
                    clients = []
                remote = [client for client in clients if not client.is_self]
                online = sum(1 for client in remote if client.online)
                lines.append(
                    f"Equipos user conocidos: {len(remote)} · en línea ahora: {online}."
                )
            lines.append(
                "Comparte la clave con cada user. Si el descubrimiento automático no "
                "funciona en tu red, indica a los users esta IP y el puerto."
            )
            text = "\n".join(lines)
        else:
            lines = []
            if saved_role is not NodeRole.USER:
                lines.append("Pulsa «Guardar configuración» para conectarte al main.")
            elif status.role is ClusterRole.USER and status.connected:
                mode = (
                    "descubrimiento automático en la LAN"
                    if status.discovered
                    else "dirección manual"
                )
                lines.append(
                    f"Conectado al main: {status.main_label or 'main'} ({mode})."
                )
                if status.last_contact_at is not None:
                    lines.append(
                        "Último contacto: " + format_local_datetime(status.last_contact_at)
                    )
                if status.last_sync_at is not None:
                    lines.append(
                        "Historial sincronizado: "
                        + format_local_datetime(status.last_sync_at)
                    )
                else:
                    lines.append("Historial pendiente de sincronizar…")
                if status.last_error:
                    lines.append("Aviso: " + status.last_error)
            else:
                lines.append("Sin conexión con el main.")
                if status.last_error:
                    lines.append("Detalle: " + status.last_error)
                else:
                    lines.append("Buscando el main en la red local…")
                lines.append("Se reintentará automáticamente cada 15 segundos.")
            text = "\n".join(lines)
        self._connection_status_var.set(text)

    # ------------------------------------------------------------------
    # Guardar y acciones
    # ------------------------------------------------------------------
    def _on_save(self) -> None:
        try:
            smtp_port = int(self._smtp_port_var.get().strip())
        except ValueError:
            self._set_status("El puerto SMTP debe ser un número entero.", error=True)
            messagebox.showerror(
                "Puerto SMTP inválido",
                "El puerto SMTP debe ser un número entero entre 1 y 65535.",
                parent=self.root,
            )
            return
        try:
            cluster_port = int(self._cluster_port_var.get().strip())
        except ValueError:
            self._set_status("El puerto de red debe ser un número entero.", error=True)
            messagebox.showerror(
                "Puerto de red inválido",
                "El puerto del clúster debe ser un número entero entre 1 y 65535.",
                parent=self.root,
            )
            return
        try:
            weekday = WEEKDAY_LABELS.index(self._weekday_var.get())
        except ValueError:
            weekday = None
        security = _LABEL_TO_SECURITY.get(
            self._smtp_security_var.get(), SmtpSecurity.STARTTLS
        )
        role = self._selected_role()

        cluster_key_input = self._cluster_key_var.get().strip()
        if role is NodeRole.MAIN and not cluster_key_input:
            cluster_key_input = generate_cluster_key()
            self._cluster_key_var.set(cluster_key_input)
        new_cluster_key = cluster_key_input or None

        candidate = AppSettings(
            job_id=self._loaded.job_id,
            sources=tuple(self._sources),
            nas_base_path=self._destination_base_var.get(),
            destination_folder_name=self._destination_folder_var.get(),
            destination_root="",
            schedule=ScheduleSettings(
                weekday=weekday,
                at_time=self._time_var.get(),
            ),
            smtp=SmtpSettings(
                host=self._smtp_host_var.get(),
                port=smtp_port,
                security=security,
                username=self._smtp_user_var.get(),
                password_protected=self._loaded.smtp.password_protected,
                from_address=self._smtp_from_var.get(),
                to_address=self._smtp_to_var.get(),
                timeout_seconds=self._loaded.smtp.timeout_seconds,
            ),
            nas=NasSettings(
                username=self._nas_user_var.get(),
                password_protected=self._loaded.nas.password_protected,
            ),
            cluster=ClusterSettings(
                role=role,
                node_id=self._loaded.cluster.node_id,
                main_host=self._main_host_var.get() if role is NodeRole.USER else "",
                port=cluster_port,
                key_protected=self._loaded.cluster.key_protected,
            ),
        )
        new_smtp_password = self._smtp_password_var.get() or None
        new_nas_password = self._nas_password_var.get() or None
        try:
            saved = self._settings_service.save(
                candidate,
                new_smtp_password=new_smtp_password,
                new_nas_password=new_nas_password,
                new_cluster_key=new_cluster_key,
            )
        except SettingsValidationError as exc:
            details = "\n".join(f"• {message}" for message in exc.errors)
            self._set_status("Revisa los datos: la configuración no se guardó.", error=True)
            messagebox.showerror(
                "Configuración incompleta o inválida", details, parent=self.root
            )
            return
        except SettingsError as exc:
            logger.exception("No se pudo guardar la configuración")
            self._set_status("No se pudo guardar la configuración.", error=True)
            messagebox.showerror("No se pudo guardar", str(exc), parent=self.root)
            return

        autostart_warning = self._update_autostart()
        self._loaded = saved
        self._smtp_password_var.set("")
        self._nas_password_var.set("")
        self._destination_base_var.set(saved.nas_base_path)
        self._destination_folder_var.set(saved.destination_folder_name)
        self._nas_user_var.set(saved.nas.username)
        self._cluster_port_var.set(str(saved.cluster.port))
        self._main_host_var.set(saved.cluster.main_host)
        if saved.cluster.role is NodeRole.MAIN:
            try:
                self._cluster_key_var.set(
                    self._settings_service.reveal_cluster_key(saved.cluster) or ""
                )
            except Exception:
                logger.exception("No se pudo mostrar la clave guardada")
        else:
            self._cluster_key_var.set("")
        self._on_role_changed(reveal_key=False)
        self._on_saved(saved)
        self._set_status(
            "Configuración guardada."
            if not autostart_warning
            else f"Configuración guardada. Aviso: {autostart_warning}"
        )
        self.refresh_history()
        self.root.after(800, self._post_save_refresh)

    def _post_save_refresh(self) -> None:
        try:
            self.refresh_connection_status()
            self.refresh_history()
        except tk.TclError:
            pass

    def _update_autostart(self) -> str | None:
        want_enabled = bool(self._autostart_var.get())
        try:
            currently_enabled = self._autostart.is_enabled()
            if want_enabled:
                self._autostart.set_enabled(True, self._autostart_command)
            elif currently_enabled:
                self._autostart.set_enabled(False, self._autostart_command)
        except Exception as exc:
            logger.exception("No se pudo actualizar el inicio automático")
            return f"no se pudo actualizar el inicio automático ({exc})"
        return None

    def _on_run_now(self) -> None:
        status = self._coordinator.submit_manual()
        if status is ManualRunStatus.ACEPTADO:
            self._set_status(
                "Respaldo iniciado en segundo plano. El historial se actualizará al terminar."
            )
        elif status is ManualRunStatus.OCUPADO:
            messagebox.showinfo(
                "Respaldo en curso",
                "Ya hay un respaldo ejecutándose. Espera a que termine antes de iniciar otro.",
                parent=self.root,
            )
        else:
            self._set_status("Guarda primero una configuración válida.", error=True)
            messagebox.showwarning(
                "Configuración requerida",
                "Guarda primero una configuración válida antes de ejecutar un respaldo.",
                parent=self.root,
            )

    def request_stop_backup(self) -> None:
        if not self._coordinator.is_busy:
            messagebox.showinfo(
                "Detener respaldo",
                "No hay ningún respaldo en curso.",
                parent=self.root,
            )
            return
        if not messagebox.askyesno(
            "Detener respaldo",
            "¿Detener el respaldo en curso?\n\nSe conservarán los archivos parciales "
            "y la ejecución quedará registrada como detenida en el historial.",
            parent=self.root,
            icon="warning",
        ):
            return
        if self._coordinator.cancel_current():
            self._set_status(
                "Deteniendo respaldo… se conservarán los archivos parciales."
            )
        else:
            self._set_status(
                "El respaldo está terminando; ya no se pudo detener.", error=True
            )

    # ------------------------------------------------------------------
    # Historial (local o consolidado en el main)
    # ------------------------------------------------------------------
    def refresh_history(self) -> None:
        try:
            if self._loaded.cluster.role is NodeRole.MAIN:
                self._refresh_main_history()
            else:
                self._refresh_local_history()
        except Exception as exc:
            logger.exception("No se pudo leer el historial")
            self._history_summary_var.set(f"No se pudo leer el historial: {exc}")
        self._schedule_auto_refresh()

    def _prepare_history_columns(self, *, main_mode: bool) -> None:
        if main_mode:
            self._tree.configure(displaycolumns=[column[0] for column in _HISTORY_COLUMNS])
        else:
            self._tree.configure(
                displaycolumns=[column[0] for column in _HISTORY_COLUMNS if column[0] != "equipo"]
            )

    def _show_clients_panel(self) -> None:
        if self._clients_panel_visible:
            return
        panes = {str(pane) for pane in self._history_split.panes()}
        if str(self._history_bottom) in panes:
            self._history_split.forget(self._history_bottom)
        self._history_split.add(self._clients_frame, minsize=90, stretch="never")
        self._history_split.add(self._history_bottom, minsize=170, stretch="always")
        self._clients_panel_visible = True

    def _hide_clients_panel(self) -> None:
        if not self._clients_panel_visible:
            return
        panes = {str(pane) for pane in self._history_split.panes()}
        if str(self._clients_frame) in panes:
            self._history_split.forget(self._clients_frame)
        if str(self._history_bottom) not in panes:
            self._history_split.add(self._history_bottom, minsize=170, stretch="always")
        self._clients_panel_visible = False

    @staticmethod
    def _status_cell_text(label: str) -> str:
        # Deja espacio a la izquierda para el foco que dibuja StatusLightOverlay.
        return f"       {label}"

    def _refresh_local_history(self) -> None:
        self._hide_clients_panel()
        self._filter_label.pack_forget()
        self._history_filter_combo.pack_forget()
        self._prepare_history_columns(main_mode=False)
        status_filter = self._selected_status_filter()
        runs = [
            run
            for run in self._history_service.list_runs()
            if matches_local_date(
                run.started_at, self._date_filter_from, self._date_filter_to
            )
            and matches_status_filter(run.status, status_filter)
        ]
        self._visible_local_runs = list(runs)
        self._visible_cluster_views = []
        selected = self._tree.selection()
        self._run_details = {}
        self._tree.delete(*self._tree.get_children())
        light_items: list[tuple[str, str]] = []
        for run in runs:
            iid = f"local|{run.run_id}"
            values = list(format_history_row(run))
            values[2] = self._status_cell_text(values[2])
            self._tree.insert("", "end", iid=iid, values=values)
            self._run_details[iid] = format_run_detail(run)
            light_items.append((iid, history_status_tone(run.status)))
        self._history_lights.set_items(light_items)
        self._history_summary_var.set(format_history_summary(runs))
        if selected and selected[0] in self._run_details:
            self._tree.selection_set(selected[0])
            self._on_select_run()
        elif not runs:
            self._set_detail_text("")

    def _refresh_main_history(self) -> None:
        self._show_clients_panel()
        if not self._filter_label.winfo_manager():
            self._filter_label.pack(
                side="left", padx=(16, 4), before=self._history_summary_label
            )
        if not self._history_filter_combo.winfo_manager():
            self._history_filter_combo.pack(
                side="left", before=self._history_summary_label
            )
        self._prepare_history_columns(main_mode=True)

        clients = self._cluster_service.list_clients()
        all_views = self._cluster_service.global_runs()
        self._refresh_clients_panel(clients, all_views)

        previous_label = self._history_filter_var.get()
        options: list[tuple[str | None, str]] = [(None, "Todos los equipos")]
        used_labels: set[str] = set()

        def unique_label(base: str) -> str:
            label = base
            counter = 2
            while label in used_labels:
                label = f"{base} ({counter})"
                counter += 1
            used_labels.add(label)
            return label

        for client in clients:
            suffix = " [main]" if client.is_self else ""
            display_name = client.alias or client.computer_name
            options.append(
                (
                    client.node_id,
                    unique_label(f"{display_name} ({client.username}){suffix}"),
                )
            )
        known_nodes = {node_id for node_id, _label in options if node_id is not None}
        for view in all_views:
            if view.node_id not in known_nodes:
                display_name = view.alias or view.computer_name
                options.append(
                    (
                        view.node_id,
                        unique_label(f"{display_name} ({view.username})"),
                    )
                )
                known_nodes.add(view.node_id)
        labels = [label for _node_id, label in options]
        self._filter_node_by_label = {label: node_id for node_id, label in options}
        self._history_filter_combo["values"] = labels
        if previous_label not in self._filter_node_by_label:
            previous_label = labels[0]
            self._history_filter_var.set(previous_label)
        selected_node = self._filter_node_by_label.get(previous_label)

        status_filter = self._selected_status_filter()
        filtered_views = [
            view
            for view in all_views
            if (selected_node is None or view.node_id == selected_node)
            and matches_local_date(
                view.run.started_at, self._date_filter_from, self._date_filter_to
            )
            and matches_status_filter(view.run.status, status_filter)
        ]
        self._visible_cluster_views = list(filtered_views)
        self._visible_local_runs = []
        selected = self._tree.selection()
        self._run_details = {}
        self._tree.delete(*self._tree.get_children())
        light_items: list[tuple[str, str]] = []
        for view in filtered_views:
            iid = f"{view.node_id}|{view.run.run_id}"
            values = list(format_cluster_history_row(view))
            values[3] = self._status_cell_text(values[3])
            self._tree.insert("", "end", iid=iid, values=values)
            self._run_details[iid] = format_cluster_run_detail(view)
            light_items.append((iid, history_status_tone(view.run.status)))
        self._history_lights.set_items(light_items)
        self._history_summary_var.set(
            format_history_summary([view.run for view in filtered_views])
        )
        if selected and selected[0] in self._run_details:
            self._tree.selection_set(selected[0])
            self._on_select_run()
        elif not filtered_views:
            self._set_detail_text("")

    def _refresh_clients_panel(
        self,
        clients: list[ClusterClientView],
        views: list[ClusterRunView],
    ) -> None:
        last_run: dict[str, RunRecord] = {}
        for view in views:
            current = last_run.get(view.node_id)
            if current is None or view.run.started_at > current.started_at:
                last_run[view.node_id] = view.run
        selected = self._clients_tree.selection()
        self._clients_tree.delete(*self._clients_tree.get_children())
        self._clients_by_iid = {}
        light_items: list[tuple[str, str]] = []
        for client in clients:
            iid = f"client|{client.node_id}"
            self._clients_by_iid[iid] = client
            values = list(format_client_row(client, last_run.get(client.node_id)))
            values[3] = self._status_cell_text(values[3])
            self._clients_tree.insert("", "end", iid=iid, values=values)
            light_items.append((iid, client_status_tone(client)))
        self._clients_lights.set_items(light_items)
        if selected:
            existing = [
                iid for iid in selected if self._clients_tree.exists(iid)
            ]
            if existing:
                self._clients_tree.selection_set(existing)

    def _on_edit_alias(self, _event: object = None) -> None:
        if self._loaded.cluster.role is not NodeRole.MAIN:
            return
        selected = self._clients_tree.selection()
        client = self._clients_by_iid.get(selected[0]) if selected else None
        if client is None:
            messagebox.showinfo(
                "Apodo del equipo",
                "Selecciona primero un equipo en la lista *Equipos del clúster*.",
                parent=self.root,
            )
            return
        new_alias = simpledialog.askstring(
            "Apodo del equipo",
            (
                f"Apodo para {client.computer_name} ({client.username}):\n"
                "Déjalo vacío para usar el nombre real del equipo."
            ),
            initialvalue=client.alias or "",
            parent=self.root,
        )
        if new_alias is None:
            return
        try:
            saved_alias = self._cluster_service.set_client_alias(
                client.node_id, new_alias
            )
        except Exception as exc:
            logger.exception("No se pudo guardar el apodo del equipo")
            messagebox.showerror(
                "Apodo del equipo",
                f"No se pudo guardar el apodo:\n{exc}",
                parent=self.root,
            )
            return
        self._refresh_main_history()
        if saved_alias:
            self._set_status(f"Apodo guardado para {client.computer_name}: {saved_alias}")
        else:
            self._set_status(
                f"Apodo eliminado para {client.computer_name}; se usará su nombre real."
            )

    def _on_filter_changed(self, _event: object = None) -> None:
        if self._loaded.cluster.role is NodeRole.MAIN:
            self._refresh_main_history()

    def _selected_status_filter(self) -> RunStatus | None:
        return _HISTORY_STATUS_FILTERS.get(self._history_status_filter_var.get())

    def _on_status_filter_changed(self, _event: object = None) -> None:
        status_filter = self._selected_status_filter()
        self.refresh_history()
        if status_filter is None:
            self._set_status("Filtro de estatus quitado.")
        else:
            self._set_status(
                f"Historial filtrado por estatus: "
                f"{self._history_status_filter_var.get()}. La exportación a Excel "
                "respetará este filtro."
            )

    # ------------------------------------------------------------------
    # Filtro por fecha y exportación a Excel
    # ------------------------------------------------------------------
    def _update_date_filter_controls(self) -> None:
        if self._date_filter_from is None and self._date_filter_to is None:
            self._date_filter_summary_var.set("Fechas: todas")
            self._clear_date_filter_button.configure(state="disabled")
            return
        start = (
            self._date_filter_from.strftime("%d/%m/%Y")
            if self._date_filter_from is not None
            else "…"
        )
        end = (
            self._date_filter_to.strftime("%d/%m/%Y")
            if self._date_filter_to is not None
            else "…"
        )
        self._date_filter_summary_var.set(f"Fechas: {start} – {end}")
        self._clear_date_filter_button.configure(state="normal")

    def _clear_date_filter(self) -> None:
        if self._date_filter_from is None and self._date_filter_to is None:
            return
        self._date_filter_from = None
        self._date_filter_to = None
        self._update_date_filter_controls()
        self.refresh_history()
        self._set_status("Filtro de fecha quitado.")

    def _on_filter_by_date(self) -> None:
        selected = self._ask_date_range()
        if selected is None:
            return
        self._date_filter_from, self._date_filter_to = selected
        self._update_date_filter_controls()
        self.refresh_history()
        if self._date_filter_from is None and self._date_filter_to is None:
            self._set_status("Filtro de fecha quitado.")
        else:
            self._set_status(
                "Historial filtrado por fecha. La exportación a Excel respetará este filtro."
            )

    def _ask_date_range(self) -> tuple[date | None, date | None] | None:
        dialog = tk.Toplevel(self.root)
        dialog.title("Filtrar historial por fecha")
        dialog.transient(self.root)
        dialog.resizable(False, False)
        body = ttk.Frame(dialog, padding=12)
        body.pack(fill="both", expand=True)
        ttk.Label(
            body,
            text=(
                "Escribe las fechas en formato DD/MM/AAAA. Deja un campo vacío "
                "para no limitar ese extremo."
            ),
            style="Hint.TLabel",
            wraplength=360,
            justify="left",
        ).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 10))
        from_var = tk.StringVar(
            value=(
                self._date_filter_from.strftime("%d/%m/%Y")
                if self._date_filter_from is not None
                else ""
            )
        )
        to_var = tk.StringVar(
            value=(
                self._date_filter_to.strftime("%d/%m/%Y")
                if self._date_filter_to is not None
                else ""
            )
        )
        ttk.Label(body, text="Desde:").grid(row=1, column=0, sticky="w", pady=3)
        from_entry = ttk.Entry(body, textvariable=from_var, width=16)
        from_entry.grid(row=1, column=1, sticky="w", padx=(8, 0), pady=3)
        ttk.Label(body, text="Hasta:").grid(row=2, column=0, sticky="w", pady=3)
        to_entry = ttk.Entry(body, textvariable=to_var, width=16)
        to_entry.grid(row=2, column=1, sticky="w", padx=(8, 0), pady=3)
        outcome: list[tuple[date | None, date | None] | None] = [None]

        def parse_field(text: str, label: str) -> date | None:
            cleaned = text.strip()
            if not cleaned:
                return None
            try:
                return datetime.strptime(cleaned, "%d/%m/%Y").date()
            except ValueError as exc:
                raise ValueError(
                    f"La fecha «{label}» no es válida. Usa el formato DD/MM/AAAA."
                ) from exc

        def apply_filter() -> None:
            try:
                start = parse_field(from_var.get(), "Desde")
                end = parse_field(to_var.get(), "Hasta")
            except ValueError as exc:
                messagebox.showerror("Filtrar por fecha", str(exc), parent=dialog)
                return
            if start is not None and end is not None and start > end:
                messagebox.showerror(
                    "Filtrar por fecha",
                    "La fecha «Desde» no puede ser posterior a la fecha «Hasta».",
                    parent=dialog,
                )
                return
            outcome[0] = (start, end)
            dialog.destroy()

        def clear_filter() -> None:
            outcome[0] = (None, None)
            dialog.destroy()

        buttons = ttk.Frame(body)
        buttons.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(12, 0))
        ttk.Button(buttons, text="Aplicar", command=apply_filter).pack(side="left")
        ttk.Button(buttons, text="Quitar filtro", command=clear_filter).pack(
            side="left", padx=(6, 0)
        )
        ttk.Button(buttons, text="Cancelar", command=dialog.destroy).pack(
            side="right"
        )
        dialog.bind("<Return>", lambda _event: apply_filter())
        dialog.bind("<Escape>", lambda _event: dialog.destroy())
        dialog.protocol("WM_DELETE_WINDOW", dialog.destroy)
        dialog.update_idletasks()
        x = self.root.winfo_rootx() + max(
            0, (self.root.winfo_width() - dialog.winfo_reqwidth()) // 2
        )
        y = self.root.winfo_rooty() + max(
            0, (self.root.winfo_height() - dialog.winfo_reqheight()) // 2
        )
        dialog.geometry(f"+{x}+{y}")
        from_entry.focus_set()
        dialog.grab_set()
        dialog.wait_window()
        return outcome[0]

    def _on_export_history(self) -> None:
        self.refresh_history()
        if self._loaded.cluster.role is NodeRole.MAIN:
            headers, rows = build_cluster_history_export(self._visible_cluster_views)
        else:
            headers, rows = build_local_history_export(self._visible_local_runs)
        if not rows:
            messagebox.showinfo(
                "Exportar historial",
                "No hay ejecuciones en el historial con los filtros actuales.",
                parent=self.root,
            )
            return
        default_name = f"custodio-lan-historial-{datetime.now():%Y%m%d-%H%M}.xlsx"
        selected = filedialog.asksaveasfilename(
            title="Exportar historial a Excel",
            defaultextension=".xlsx",
            initialfile=default_name,
            filetypes=[("Libro de Excel", "*.xlsx"), ("Todos los archivos", "*.*")],
            parent=self.root,
        )
        if not selected:
            return
        path = Path(selected)
        if not path.suffix:
            path = path.with_suffix(".xlsx")
        try:
            write_history_xlsx(path, headers, rows)
        except HistoryExportError as exc:
            logger.exception("No se pudo exportar el historial a Excel")
            self._set_status("No se pudo exportar el historial a Excel.", error=True)
            messagebox.showerror(
                "Exportar historial",
                f"No se pudo exportar el archivo Excel:\n{exc}",
                parent=self.root,
            )
            return
        self._set_status(f"Historial exportado a Excel: {path}")
        messagebox.showinfo(
            "Exportar historial",
            f"Historial exportado correctamente:\n{path}",
            parent=self.root,
        )

    def _on_tab_changed(self, _event: object = None) -> None:
        try:
            current = self._notebook.select()
        except tk.TclError:
            return
        if current == str(self._history_tab):
            self.refresh_history()
        elif current == str(self._connection_tab):
            self._update_main_address_hint()
            self.refresh_connection_status()

    def _on_select_run(self, _event: object = None) -> None:
        selected = self._tree.selection()
        if not selected:
            return
        detail = self._run_details.get(selected[0])
        if detail is not None:
            self._set_detail_text(detail)

    def _on_copy_detail(self) -> None:
        selected = self._tree.selection()
        detail = self._run_details.get(selected[0]) if selected else None
        if detail is None:
            self._set_status(
                "Selecciona una ejecución del historial para copiar su detalle.",
                error=True,
            )
            messagebox.showinfo(
                "Copiar detalle",
                "Selecciona primero una ejecución en la lista del historial.",
                parent=self.root,
            )
            return
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(detail)
            self.root.update()
        except tk.TclError:
            logger.exception("No se pudo copiar el detalle al portapapeles")
            messagebox.showerror(
                "Copiar detalle",
                "No se pudo copiar el detalle al portapapeles.",
                parent=self.root,
            )
            return
        self._set_status("Detalle de la ejecución copiado al portapapeles.")

    def _set_detail_text(self, text: str) -> None:
        self._detail_text.configure(state="normal")
        self._detail_text.delete("1.0", "end")
        self._detail_text.insert("1.0", text)
        self._detail_text.configure(state="disabled")

    # ------------------------------------------------------------------
    # Visibilidad y refresco periódico
    # ------------------------------------------------------------------
    def _schedule_auto_refresh(self) -> None:
        if self._auto_refresh_id is None:
            self._auto_refresh_id = self.root.after(4000, self._auto_refresh_tick)

    def _cancel_auto_refresh(self) -> None:
        if self._auto_refresh_id is not None:
            try:
                self.root.after_cancel(self._auto_refresh_id)
            except tk.TclError:
                pass
            self._auto_refresh_id = None

    def _auto_refresh_tick(self) -> None:
        self._auto_refresh_id = None
        try:
            if self.root.winfo_viewable():
                current = self._notebook.select()
                if current == str(self._history_tab):
                    self.refresh_history()
                elif current == str(self._connection_tab):
                    self.refresh_connection_status()
                self._schedule_auto_refresh()
        except tk.TclError:
            pass

    def show(self, tab: str = "config") -> None:
        self.root.deiconify()
        self.root.lift()
        try:
            self.root.focus_force()
        except tk.TclError:
            pass
        target = {
            "history": self._history_tab,
            "connection": self._connection_tab,
        }.get(tab, self._config_tab)
        self._notebook.select(target)
        if tab == "history":
            self.refresh_history()
        elif tab == "connection":
            self._update_main_address_hint()
            self.refresh_connection_status()
        self._schedule_auto_refresh()

    def hide(self) -> None:
        self._cancel_auto_refresh()
        self.root.withdraw()

    def show_info(self, title: str, message: str) -> None:
        messagebox.showinfo(title, message, parent=self.root)

    def show_warning(self, title: str, message: str) -> None:
        messagebox.showwarning(title, message, parent=self.root)

    def show_error(self, title: str, message: str) -> None:
        messagebox.showerror(title, message, parent=self.root)

    def ask_yes_no(self, title: str, message: str) -> bool:
        return bool(messagebox.askyesno(title, message, parent=self.root, icon="warning"))
