# custodio-lan

Windows tray application for weekly NAS backups. The first run is a full initial backup; every later run is a differential backup against that initial full. It never deletes or overwrites anything, keeps an append-only history, and sends an email when a backup fails.

It can run alone as a **Main** node or as a **LAN cluster**: the Main also backs up its own files and shows every User computer, its connection state, and a consolidated history of all machines, including itself.

## Installation

Requirements: Windows 10/11 and Python 3.11+.

This PC already has `.venv` with the approved dependencies (`pystray`, `Pillow`, `six`), so nothing needs to be installed. To set it up on another PC:

```powershell
cd C:\Users\SisVeo\Music\Personal_projects\gestor-backups
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install pystray==0.19.5 Pillow==13.0.0 six==1.17.0
```

## Where it runs

Double-click `GestorBackups.pyw`, or run:

```powershell
cd C:\Users\SisVeo\Music\Personal_projects\gestor-backups
.\.venv\Scripts\pythonw.exe .\GestorBackups.pyw
```

- It runs in the background in the Windows system tray, with no console window and a single instance.
- The optional "Iniciar automáticamente con Windows" checkbox starts it when you sign in (checked by default).
- Config, history, cluster data and logs are stored in `%LOCALAPPDATA%\GestorBackups\`.
- A Main node listens on TCP port `8765` (configurable) and UDP port `8766` for LAN auto-discovery.

## How to use it

1. **Open the configuration window.** It opens automatically on first launch (on the *Conexión* tab). Later, click the tray icon → *Abrir configuración*.
2. **Connection tab (*Conexión*):**
   - **Main:** select *Main*, keep the port (`8765`), click *Generar clave* and copy the connection key. Allow Python/`pythonw` through Windows Firewall on private networks. Share the key and one of the shown local IPs with your Users.
   - **User:** select *Usuario*, enter the same key, and optionally the Main IP/host and port. Leave the address empty to find the Main automatically on the LAN.
3. **Backup tab (*Respaldo*):**
   - Add the local folders to back up.
   - Enter the NAS base path (e.g. `\\NAS\Backups`) and a destination folder name (e.g. `PC-Sergio`). Optional NAS username/password can stay blank if Windows already has access or the NAS has no password.
   - Choose the weekly day and time (`HH:MM`).
   - Configure SMTP (server, port, security, username, password, sender, recipient). Gmail example: `smtp.gmail.com`, STARTTLS, port `587`, app password.
   - Click **Guardar configuración**.
4. **Test it:** click **Respaldar ahora**. Check the *Historial* tab; the run should appear as **Completo / Éxito**. On the NAS you will find `<base>\<folder>\YYYYMMDD_HHMMSS_completo\manifest.json` and `data\`.
5. **Let it run:** keep the app in the tray. Backups run weekly; if the PC was off at the scheduled time, the backup runs on the next start and the history records the reason. Failed runs send an email and stay recorded.
6. **Cluster view (Main):** open *Historial* to see the *Equipos del clúster* panel (computer, Windows user, connection state, last backup) and filter the consolidated history by computer or *Todos los equipos*.
7. **Exit:** right-click the tray icon → *Salir*. If a backup is running, wait until it finishes.

The tray menu also offers *Ver historial* and *Ejecutar respaldo ahora*.
