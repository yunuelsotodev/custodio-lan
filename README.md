# custodio-lan

Tray / menu-bar application for **Windows and macOS** that makes weekly NAS backups. The first run is a full initial backup; later runs are differential backups against that initial full. It never deletes or overwrites anything, keeps an append-only history, and emails you when a backup fails.

It can run alone as a **Main** node or as a **LAN cluster**: the Main also backs up its own files and shows every User computer, its connection state, and a consolidated history of all machines, including itself.

## Installation

Requirements: Windows 10/11 (64-bit) or macOS 12+ (Intel or Apple Silicon), an Internet connection for the first install, and administrator permission. **Python does not need to be installed beforehand.**

1. Clone the repository:

   ```bash
   git clone https://github.com/yunuelsotodev/custodio-lan.git
   cd custodio-lan
   ```

2. Install:

   **Windows:** in the project root, right-click **`custodio-lan.cmd`** → **Run as administrator** (or run `.\custodio-lan.cmd` from an elevated PowerShell/CMD). If no usable Python 3.11+ with Tkinter exists, it downloads the official Python 3.14.11 installer from python.org (SHA-256 verified), installs a private runtime in `.python-runtime`, creates `.venv`, installs the dependencies (`pystray`, `Pillow`, `six`), adds the firewall rule `custodio-lan` and starts the app.

   **macOS:** in the project root, double-click **`custodio-lan-installer.command`** (or run `./custodio-lan-installer.command` in Terminal). If no usable Python 3.11+ with Tkinter exists, it downloads the official Python 3.14.11 macOS package from python.org (SHA-256 verified) and installs it (macOS asks for your administrator password), creates `.venv`, installs the dependencies (`pystray`, `Pillow`, `six`, `pyobjc-framework-Quartz`) and starts the app in the menu bar.

## Where it runs

- It runs in the background with no console window and a single instance.
  - **Windows:** system tray icon.
  - **macOS:** menu bar icon (the Terminal window used by the installer can be closed).
- Start it later:
  - **Windows:** double-click `custodio-lan.pyw` in the project root.
  - **macOS:** double-click `custodio-lan.command` (or run `.venv/bin/python custodio-lan.pyw`).
- The autostart checkbox (*Iniciar automáticamente…*) starts it when you sign in (checked by default).
- Data, history and logs:
  - **Windows:** `%LOCALAPPDATA%\custodio-lan\`
  - **macOS:** `~/Library/Application Support/custodio-lan/`
- Secrets (SMTP, NAS, cluster key) are protected with **DPAPI** on Windows and the **macOS Keychain** on macOS.
- A Main node listens on TCP port `8765` (configurable) and UDP port `8766` for LAN auto-discovery.
- **NAS on macOS:** mount the SMB share first in Finder (*Go → Connect to Server…*, `smb://server/share`), then use a base path such as `/Volumes/Share/Backups`. The optional NAS username/password fields are only shown on Windows.
- **Fast backups:** files are copied in parallel (4 workers) in 4 MiB blocks and verified with SHA-256. Rebuildable or system folders/files are skipped to avoid copying tens of thousands of dependency files: `node_modules`, `.git`, `.hg`, `.svn`, `.venv`, `venv`, `__pycache__`, `.cache`, `.next`, `.nuxt`, `.pytest_cache`, `.mypy_cache`, `.ruff_cache`, `.turbo`, `.parcel-cache`, `.pnpm-store`, `.yarn`, `bower_components`, `$RECYCLE.BIN`, `System Volume Information`, plus `.DS_Store`, `Thumbs.db` and `desktop.ini`. If the NAS connection is lost during a run, the backup stops quickly with a clear error instead of trying the remaining files one by one.
- **Updates:** if the app folder is a Git clone and Git is installed, the app checks the remote repository at startup and every 6 hours (also via *Buscar actualizaciones*). It also compares the code on disk with the state loaded at startup, so local commits, local edits or a manual `git pull` are detected too. When new commits or local code changes exist, the menu-bar/tray notification and the top bar of the configuration window show it and enable **Actualizar ahora**: the app runs `git pull --ff-only origin <branch>` when the tree is clean and restarts to sync. If there are local changes and new commits in `origin` that cannot be combined safely, it refuses to pull instead of overwriting local work. If the update changed `pyproject.toml` or the installers, the app warns that you may need to run the installer again; it never installs dependencies by itself. Configuration, history, logs and NAS backups are never touched.

## How to use it

1. **Open the configuration window.** It opens automatically on first launch (on the *Conexión* tab). Later, click the tray/menu-bar icon → *Abrir configuración*.
2. **Connection tab (*Conexión*):**
   - **Main:** select *Main*, keep the port (`8765`), click *Generar clave* and copy the connection key. Share the key and one of the shown local IPs with your Users. Allow Python through the system firewall if prompted.
   - **User:** select *Usuario*, enter the same key, and optionally the Main IP/host and port. Leave the address empty to find the Main automatically on the LAN.
3. **Backup tab (*Respaldo*):**
   - Add the local folders to back up.
   - Enter the NAS base path (e.g. `\\NAS\Backups` on Windows or `/Volumes/Share/Backups` on macOS) and a destination folder name (e.g. `PC-Sergio`).
   - Choose the weekly day and time (`HH:MM`).
   - Configure SMTP (server, port, security, username, password, sender, recipient). Gmail example: `smtp.gmail.com`, STARTTLS, port `587`, app password.
   - Click **Guardar configuración**.
4. **Test it:** click **Respaldar ahora**. Check the *Historial* tab; the run should appear as **Completo / Éxito**. On the NAS you will find `<base>/<folder>/YYYYMMDD_HHMMSS_completo/manifest.json` and `data/`.
5. **Let it run:** keep the app running. Backups run weekly; if the computer was off or asleep at the scheduled time, the backup runs on the next start and the history records the reason. While a backup is running you can stop it with **Detener respaldo** (or the tray/menu-bar menu); partial files are kept and the run is recorded as **Fallo** with a cancelled message (no failure email is sent). If a file cannot be copied (for example, due to permissions), the error is recorded and the backup continues with the next file until all are attempted; the run then finishes as **Fallo**, shows the failed files and errors in the history detail, and `FALLO.txt` lists them in the run folder. Failed runs send an email and stay recorded. If the initial full backup (its manifest) is missing from the NAS, the next run automatically creates a new **full recovery backup** and uses it as the new baseline.
6. **History and cluster view:** open *Historial*; on a Main node it also shows the *Equipos del clúster* panel (alias, computer, user, connection state, last backup) and lets you filter the consolidated history by computer or *Todos los equipos*. Colored status lights show the state at a glance: green for success/online, amber for running/in progress, red for failure and gray for offline. Drag the divider bar under the panel to make it taller or shorter; the history area below takes the remaining space. Select a computer and click **Editar apodo…** (or double-click it) to give it a friendly alias; leave it empty to restore the real computer name. Aliases are stored in the append-only cluster history and used in the filter and consolidated history. Select any run and click **Copiar detalle** to copy its full details to the clipboard. Use **Filtrar por fecha…** to limit the history to a date range (clear it with **Quitar filtro de fecha**), the **Estatus** selector to show only *Éxito*, *En curso* or *Fallo* runs, and **Exportar Excel…** to save the filtered history (computer, date and status filters applied) as an `.xlsx` file.
7. **Update the app:** check the bar at the top of the window. If a new version or local code changes are detected, click **Actualizar ahora** and confirm; the app pulls from `origin` when applicable and restarts to sync with the current code. If the update warns that it changed dependencies or installers, run the installer again if the app does not start or something fails.
8. **Exit:** click the tray/menu-bar icon and choose *Salir*. If a backup is running, wait until it finishes.

The tray/menu-bar menu also offers *Ver historial*, *Ejecutar respaldo ahora*, *Buscar actualizaciones* and *Desinstalar custodio-lan*.

## Uninstall

Click the tray/menu-bar icon → **Desinstalar custodio-lan** and confirm.

- **Windows:** elevates to administrator, removes the program folder (including `.venv` and `.python-runtime`), autostart, the firewall rule and standard shortcuts.
- **macOS:** removes the program folder (including `.venv`), the LaunchAgent and the temporary launcher. If the installer had to add the Python.org framework, that shared framework is left installed.

Both platforms keep `custodio-lan` configuration/history/logs and **all NAS backups** intact. Manual alternatives: `custodio-lan-uninstall.cmd` (as administrator) on Windows, or `custodio-lan-uninstall.command` on macOS.
