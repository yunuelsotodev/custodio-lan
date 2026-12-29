# Dependencias aprobadas

Todas las dependencias se instalan únicamente dentro de `.venv` en la raíz del proyecto. La aplicación en ejecución nunca instala ni actualiza paquetes.

| Fecha | Paquete | Versión | Ámbito | Motivo | Autorización |
| --- | --- | --- | --- | --- | --- |
| 2026-12-29 | `pystray` | 0.19.5 | Ejecución (Windows) | Icono y menú nativo de la bandeja del sistema | Aprobada explícitamente por el usuario |
| 2026-12-29 | `Pillow` | 13.0.0 | Ejecución (Windows) | Carga del icono PNG de la bandeja | Aprobada explícitamente por el usuario |
| 2026-12-29 | `six` | 1.17.0 | Ejecución (Windows) | Dependencia transitiva obligatoria de `pystray` | Aprobada explícitamente por el usuario |

## Biblioteca estándar

El resto de la aplicación usa solo la biblioteca estándar de Python 3.11+:

- `tkinter` / `ttk`: ventana de configuración e historial (incluida con Python en Windows).
- `smtplib` / `email`: envío del correo de fallo.
- `ctypes`: DPAPI para proteger la contraseña SMTP, instancia única y mensajes de error nativos.
- `winreg`: inicio automático con Windows (solo valor propio de la aplicación).
- `http.server`, `urllib.request`, `socket`, `hmac`, `secrets`: servidor HTTP y descubrimiento UDP del clúster main/user en la red local (sin dependencias externas).
- `mpr.dll` vía `ctypes`: conexión SMB temporal opcional con credenciales del NAS (`WNetAddConnection2W`).
- `unittest`: pruebas.
- `hashlib`, `os`, `pathlib`, `json`, `logging`, `threading`, `queue`: resto de la lógica. No se usa `shutil` en código de producción.

## No instalado

No se instalaron `pytest`, `ruff`, `mypy`, `PyInstaller` ni ninguna otra herramienta. Las pruebas se ejecutan con `unittest`.
