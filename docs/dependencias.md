# Dependencias aprobadas

Las dependencias de Python se instalan únicamente dentro de `.venv` en la raíz del proyecto (Windows y macOS). La aplicación en ejecución nunca instala ni actualiza paquetes; los instaladores (`custodio-lan.cmd` y `custodio-lan-installer.command`) preparan el entorno y, si falta Python, descargan el instalador oficial indicado abajo con SHA-256 verificado.

| Fecha | Paquete | Versión | Ámbito | Motivo | Autorización |
| --- | --- | --- | --- | --- | --- |
| 2026-12-29 | `pystray` | 0.19.5 | Ejecución (Windows y macOS) | Icono y menú nativo de la bandeja / barra de menús | Aprobada explícitamente por el usuario |
| 2026-12-29 | `Pillow` | 13.0.0 | Ejecución (Windows y macOS) | Carga del icono PNG | Aprobada explícitamente por el usuario |
| 2026-12-29 | `six` | 1.17.0 | Ejecución (Windows y macOS) | Dependencia transitiva obligatoria de `pystray` | Aprobada explícitamente por el usuario |
| 2026-12-29 | `pyobjc-framework-Quartz` | 13.1 | Ejecución (solo macOS) | Backend de `pystray` en macOS (`AppKit`/Cocoa); instalado por `custodio-lan-installer.command` y declarado con marcador `sys_platform == 'darwin'` | Aprobada explícitamente por el usuario al pedir soporte macOS |
| 2026-12-29 | `pyobjc-core` | 13.1 | Ejecución (solo macOS) | Transitiva de `pyobjc-framework-Quartz` / `pyobjc-framework-Cocoa` (resuelta por pip) | Incluida en la autorización de PyObjC para macOS |
| 2026-12-29 | `pyobjc-framework-Cocoa` | 13.1 | Ejecución (solo macOS) | Transitiva de `pyobjc-framework-Quartz` (resuelta por pip) | Incluida en la autorización de PyObjC para macOS |

## Runtimes descargados por los instaladores

No son paquetes de Python del proyecto, sino el intérprete oficial de Python que el instalador descarga solo si el equipo no tiene Python 3.11+ con Tkinter:

- **Windows:** `https://www.python.org/ftp/python/3.14.11/python-3.14.11-amd64.exe` — SHA-256 `6151191bc5710e215e92edd214056313415330105e563c8028b78054539dabae`; instalación silenciosa privada en `.python-runtime` dentro del proyecto.
- **macOS:** `https://www.python.org/ftp/python/3.14.11/python-3.14.11-macos11.pkg` — SHA-256 `ce89b7aaf6567e80fb08ff2e99626c5779ebf40cba81bcae477060a4b7eefbf9`; instalación oficial con `sudo installer` (deja el framework Python.org instalado en el sistema).

## Biblioteca estándar y herramientas del sistema

- `tkinter` / `ttk`: ventana de configuración e historial (incluida con Python en Windows y con el instalador oficial de python.org en macOS).
- `smtplib` / `email`: envío del correo de fallo.
- `ctypes`: DPAPI en Windows, instancia única y mensajes nativos.
- `winreg`: inicio automático con Windows (solo valor propio `custodio-lan`).
- **macOS:** `/usr/bin/security` (Llavero/Keychain para secretos), `LaunchAgent` propio `~/Library/LaunchAgents/com.custodiolan.app.plist` (inicio automático), `fcntl.flock` (instancia única) y `osascript` interno de `pystray` para notificaciones.
- `http.server`, `urllib.request`, `socket`, `hmac`, `secrets`: servidor HTTP y descubrimiento UDP del clúster main/user.
- `zipfile`, `xml.sax.saxutils`, `xml.etree`: generación y verificación del archivo Excel `.xlsx` del historial (Open XML mínimo, sin dependencias externas) y pruebas del mismo.
- `tkinter.Canvas`: capa superpuesta que dibuja los focos sólidos de estado dentro de las columnas *Resultado* y *Estado de conexión* de las tablas.
- `mpr.dll` vía `ctypes`: conexión SMB temporal opcional con credenciales del NAS (`WNetAddConnection2W`, solo Windows).
- `subprocess` (solo en `slices/settings/adapters/keychain.py`, `slices/uninstall/api.py` y `slices/updater/api.py`, siempre con lista de argumentos y `shell=False`): Llavero de macOS, lanzamiento del desinstalador temporal y actualización desde el repositorio Git.
- **Git** (comando externo opcional del sistema, no es un paquete de Python): lo usa `slices/updater/api.py` para consultar cambios (`git fetch`), comprobar el estado y los cambios locales (`git status --porcelain`, `git diff --binary HEAD`), leer revisiones y aplicar `git pull --ff-only origin <rama>`. La consulta del remoto se hace al arrancar y periódicamente; el resto solo cuando el usuario pulsa *Buscar actualizaciones*, confirma *Actualizar ahora* o la app registra su estado inicial. Nunca instala dependencias ni usa `reset --hard`, `clean` o `stash`.
- `unittest`: pruebas.
- `hashlib`, `os`, `pathlib`, `json`, `logging`, `threading`, `queue`, `concurrent.futures` (`ThreadPoolExecutor`) y `errno`: resto de la lógica (incluida la copia en paralelo con 4 hilos). No se usa `shutil` en código de producción.

## No instalado

No se instalaron `pytest`, `ruff`, `mypy`, `PyInstaller` ni ninguna otra herramienta. Las pruebas se ejecutan con `unittest`.
