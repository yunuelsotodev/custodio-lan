# custodio-lan

Windows tray application for weekly NAS backups. The first run is a full initial backup; later runs are differential backups against that initial full. It never deletes or overwrites anything, keeps an append-only history, and emails you when a backup fails.

It can run alone as a **Main** node or as a **LAN cluster**: the Main also backs up its own files and shows every User computer, its connection state, and a consolidated history of all machines, including itself.

## Installation

Requirements: Windows 10/11 (64-bit) and an Internet connection for the first install. Python does **not** need to be installed beforehand.

1. Clone the repository:

   ```powershell
   git clone https://github.com/yunuelsotodev/custodio-lan.git
   cd custodio-lan
   ```

2. Run the installer **as administrator**. It is located in the project root at `custodio-lan\custodio-lan.cmd`:
   - In File Explorer, open the project root, right-click **`custodio-lan.cmd`** and choose **Run as administrator**.
   - Or from an elevated PowerShell/CMD: `.\custodio-lan.cmd`

   The installer needs no previous Python installation: if no usable Python 3.11+ with Tkinter is found, it downloads the official Python 3.14.11 installer from python.org (SHA-256 verified), installs a private runtime in `.python-runtime` inside the project, creates `.venv`, installs the dependencies (`pystray`, `Pillow`, `six`), adds the Windows Firewall rule `custodio-lan` for private networks, and starts the app.

## Where it runs

- It runs in the background in the Windows system tray, with no console window and a single instance.
- To start it later, double-click **`custodio-lan.pyw`** in the project root (or run `.venv\Scripts\pythonw.exe custodio-lan.pyw`).
- The *Iniciar automáticamente con Windows* checkbox starts it when you sign in (checked by default).
- Config, history, cluster data and logs are stored in `%LOCALAPPDATA%\custodio-lan\`.
- A Main node listens on TCP port `8765` (configurable) and UDP port `8766` for LAN auto-discovery.

## How to use it

1. **Open the configuration window.** It opens automatically on first launch (on the *Conexión* tab). Later, click the tray icon → *Abrir configuración*.
2. **Connection tab (*Conexión*):**
   - **Main:** select *Main*, keep the port (`8765`), click *Generar clave* and copy the connection key. Share the key and one of the shown local IPs with your Users.
   - **User:** select *Usuario*, enter the same key, and optionally the Main IP/host and port. Leave the address empty to find the Main automatically on the LAN.
3. **Backup tab (*Respaldo*):**
   - Add the local folders to back up.
   - Enter the NAS base path (e.g. `\\NAS\Backups`) and a destination folder name (e.g. `PC-Sergio`). Optional NAS username/password can stay blank if Windows already has access or the NAS has no password.
   - Choose the weekly day and time (`HH:MM`).
   - Configure SMTP (server, port, security, username, password, sender, recipient). Gmail example: `smtp.gmail.com`, STARTTLS, port `587`, app password.
   - Click **Guardar configuración**.
4. **Test it:** click **Respaldar ahora**. Check the *Historial* tab; the run should appear as **Completo / Éxito**. On the NAS you will find `<base>\<folder>\YYYYMMDD_HHMMSS_completo\manifest.json` and `data\`.
5. **Let it run:** keep the app in the tray. Backups run weekly; if the PC was off at the scheduled time, the backup runs on the next start and the history records the reason. Failed runs send an email and stay recorded. If the initial full backup (its manifest) is missing from the NAS, the next run automatically creates a new **full recovery backup** and uses it as the new baseline.
6. **Cluster view (Main):** open *Historial* to see the *Equipos del clúster* panel (computer, Windows user, connection state, last backup) and filter the consolidated history by computer or *Todos los equipos*.
7. **Exit:** right-click the tray icon → *Salir*. If a backup is running, wait until it finishes.

The tray menu also offers *Ver historial* and *Ejecutar respaldo ahora*.

## Uninstall

Right-click the tray icon → **Desinstalar custodio-lan** and confirm. It elevates to administrator, removes the program folder (including `.venv`), autostart, firewall rule and standard shortcuts, and keeps `%LOCALAPPDATA%\custodio-lan\` (settings, history, logs) and all NAS backups. You can also run `custodio-lan-uninstall.cmd` as administrator from the project root.
