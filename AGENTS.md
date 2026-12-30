# Reglas del proyecto — custodio-lan

Estas reglas son obligatorias para todo el código, documentación y decisiones del proyecto. Si una petición o un atajo entra en conflicto con ellas, detenerse y preguntar antes de continuar.

## 1. Resumen del producto

- Aplicación de escritorio para **Windows 10/11 y macOS 12+ (Intel y Apple Silicon)**, escrita en **Python 3.11+**. El instalador de Windows (`custodio-lan.cmd`) no requiere Python preinstalado: si no encuentra Python 3.11+ con Tkinter, descarga el instalador oficial de Python (URL fija y SHA-256 verificado) y lo instala en `.python-runtime` dentro del proyecto; después crea `.venv`, instala las dependencias aprobadas y arranca la app. El instalador de macOS (`custodio-lan-installer.command`) hace lo equivalente: usa Python 3.11+ con Tkinter si existe o instala el paquete oficial de python.org (SHA-256 verificado, con permiso de administrador), crea `.venv`, instala también `pyobjc-framework-Quartz==13.1` y arranca la app en la barra de menús.
- Se ejecuta en segundo plano desde la bandeja del sistema, con bajo consumo de CPU, memoria y disco.
- El usuario programa sus respaldos **semanalmente**.
- Los respaldos se copian desde carpetas locales elegidas por el usuario hacia una **carpeta compartida de red (NAS vía SMB/UNC)**. El acceso usa la sesión de Windows por defecto; el usuario puede indicar opcionalmente usuario y contraseña del NAS (si no hay contraseña se deja en blanco), protegidos con DPAPI y usados solo para rutas UNC.
- Se registra un **histórico de éxitos y fallos**. Ante un fallo se envía un **correo electrónico** al usuario.
- El tipo de respaldo es **diferencial clásico** (ver sección 3).
- La app funciona en **clúster de red local**: en la configuración se elige rol **main** o **user** (ver sección 13). El main también hace sus propios respaldos y además centraliza el estado de conexión y el historial de todos los equipos; cada user conserva su historial local y lo sincroniza con el main. El main puede asignar **apodos** a los equipos (persistidos como eventos append-only en su historial de clúster).
- La app puede **actualizarse desde su repositorio Git** cuando el usuario lo confirma (ver sección 14): comprueba cambios nuevos al arrancar y cada 6 horas, muestra el aviso y aplica `git pull --ff-only origin <rama>` con árbol limpio; nunca instala dependencias.
- La carpeta de destino se compone de una **ruta base en el NAS** y un **nombre de carpeta de destino** por equipo.
- El acceso al NAS y la clave del clúster son opcionales/protegidos: la contraseña del NAS se deja en blanco si no existe o si la carpeta ya es accesible desde Windows.

## 2. Regla de oro: la aplicación nunca borra nada

La prohibición es absoluta para el código de producción y para cualquier script que opere sobre rutas reales del usuario o del NAS.

### Prohibido en código de producción

- Borrar archivos o carpetas por cualquier medio: `os.remove`, `os.unlink`, `os.rmdir`, `os.removedirs`, `Path.unlink`, `Path.rmdir`, `shutil.rmtree`, `send2trash` o equivalentes de terceros.
- Sobrescribir, truncar o reemplazar archivos existentes: `os.replace`, `Path.replace`, `os.truncate`, modos de apertura `"w"`, `"w+"`, `"wb"`, `"r+"`, `"a+"` sobre archivos existentes, o cualquier API que escriba sobre un destino ya existente.
- Mover archivos con `shutil.move` o renombrar pisando un destino existente.
- Rotar, purgar, comprimir y reemplazar, aplicar políticas de retención o hacer limpieza automática de logs, historial, manifiestos, respaldos o archivos `.partial`.
- Funciones de interfaz o API que ofrezcan "borrar", "limpiar", "vaciar", "purgar" o equivalentes.

### Cómo se hace en su lugar

- **"Mover" al NAS significa copiar**: los archivos de origen se abren en solo lectura y nunca se mueven, renombran, modifican ni borran.
- Todo archivo nuevo se crea con modo exclusivo (`x`/`xb`). Si el destino ya existe, se elige una ruta versionada nueva (por ejecución/fecha) o la ejecución falla; nunca se sobrescribe.
- Las copias se escriben primero como `.partial` y solo se finalizan cuando están verificadas. Para finalizar se permite renombrar un `.partial` creado por la misma ejecución hacia un nombre que **no exista**; jamás se usa un renombrado que reemplace un archivo existente.
- Si una ejecución falla, los `.partial` y la carpeta de esa ejecución se dejan intactos; la carpeta se identifica con un archivo nuevo `FALLO.txt` y no se limpia. El historial registra el fallo.
- El historial y los logs son **append-only** (solo se añaden líneas nuevas). Los manifiestos se crean como archivos nuevos.
- La configuración se guarda como versiones nuevas; nunca se sobrescribe la versión anterior.
- No existe retención automática ni borrado de respaldos antiguos. El espacio en el NAS es responsabilidad del usuario.

### Excepciones autorizadas

**Pruebas:** las pruebas unitarias pueden usar directorios temporales aislados y desechables bajo el directorio temporal del sistema, administrados por el propio test. Esas rutas nunca deben ser configurables ni apuntar a rutas reales del usuario o del NAS.

**Desinstalador (autorizado explícitamente por el usuario):** la acción *Desinstalar custodio-lan* del menú de bandeja/barra de menús, tras confirmación del usuario, puede eliminar únicamente los componentes instalados de la aplicación: la carpeta del programa (código, lanzadores, documentación, `.venv` y `.python-runtime` si existe), los accesos directos estándar con nombre `custodio-lan.lnk`, el valor de autoarranque propio (`custodio-lan`), el LaunchAgent propio de macOS (`com.custodiolan.app.plist`) y la regla de firewall propia (`custodio-lan`). La eliminación vive exclusivamente en los scripts externos `custodio-lan-uninstall.cmd` (Windows) y `custodio-lan-uninstall.command` (macOS); el código Python de `src/` sigue sin operaciones de borrado (el slice `uninstall` solo copia el script a TEMP y lo lanza). Los desinstaladores **nunca** eliminan la configuración, el historial, los logs (`%LOCALAPPDATA%\custodio-lan` en Windows o `~/Library/Application Support/custodio-lan` en macOS), los respaldos del NAS ni datos del usuario.

**Errores al copiar un archivo (autorizado explícitamente por el usuario):** si la copia verificada de un archivo falla por permisos u otro error de copia (`BackupError` u `OSError`), el ejecutor lo registra como archivo fallido (ruta, ruta relativa, tipo y mensaje de error), deja su `.partial` intacto y **continúa con el siguiente archivo** hasta intentar todos. Si hubo al menos un archivo fallido, la ejecución termina como **Fallo** (nunca como éxito, no crea manifiesto ni avanza la línea base), escribe la lista en `FALLO.txt`, en el historial (`files_failed` / `failed_files`) y en el correo de fallo, y se muestra en el detalle como «Archivos con error» y «Archivos que no se pudieron copiar».

**Integración propia de macOS:** el adaptador de inicio automático (`slices/autostart/api.py::MacAutostart`) es el único código Python autorizado para escribir o retirar su propio LaunchAgent `~/Library/LaunchAgents/com.custodiolan.app.plist`; nunca toca otros LaunchAgents ni archivos del usuario. El archivo de bloqueo de instancia única (`instance.lock`) es append-only y nunca se borra.

**Actualizador de la app (autorizado explícitamente por el usuario):** el slice `updater` puede consultar el remoto automáticamente (`git fetch`, solo lectura) al arrancar y cada 6 horas, comparar el estado del código en disco con el estado que cargó la app al arrancar (`git status`, `git diff`, `git rev-parse`) y actualizar o reiniciar la app con el **código del programa** desde su propio repositorio Git (`git rev-list`, `git log` y `git pull --ff-only origin <rama>`) solo tras confirmación del usuario en la interfaz. Se exige un árbol de trabajo limpio para ejecutar `git pull`; los cambios locales detectados desde el arranque pueden cargarse reiniciando la app sin `git pull` si el remoto no tiene commits nuevos, y si hay cambios locales más commits nuevos en `origin` se rechaza sin sobrescribir nada. Nunca se usa `reset --hard`, `clean`, `stash` ni se borran archivos, y jamás se tocan la configuración, el historial, los logs o los respaldos del NAS. El actualizador **no instala ni actualiza dependencias**: si cambian `pyproject.toml` o los instaladores, avisa de que puede haber que volver a ejecutar el instalador. Esta es la única excepción autorizada a "no descargar ni ejecutar código en tiempo de ejecución" y se limita al repositorio Git propio de la app.

**Rendimiento y red (autorizado explícitamente por el usuario):** el respaldo copia hasta 4 archivos en paralelo con bloques de 4 MiB para acelerar NAS y OneDrive. El escaneo omite por defecto carpetas y archivos reconstruibles o del sistema (`node_modules`, `.git`, `.hg`, `.svn`, `.venv`, `venv`, `__pycache__`, `.cache`, `.next`, `.nuxt`, `.pytest_cache`, `.mypy_cache`, `.ruff_cache`, `.turbo`, `.parcel-cache`, `.pnpm-store`, `.yarn`, `bower_components`, `$RECYCLE.BIN`, `System Volume Information`, `.DS_Store`, `Thumbs.db`, `desktop.ini`); si el usuario elige como origen una carpeta con uno de esos nombres, su contenido sí se respalda. Si durante la copia se pierde la conexión con el destino (errores de red de Windows/errno como WinError 53/64/121, `ENETUNREACH`, `ECONNRESET`, etc.), la ejecución se detiene de inmediato con `BackupNetworkError` en lugar de seguir intentando el resto de archivos; se conservan los parciales y se registra el fallo en el historial.

### Verificación obligatoria

Debe existir una prueba automatizada de arquitectura que inspeccione estáticamente `src/` y falle si aparecen las operaciones prohibidas. También debe existir una prueba de integración que confirme que archivos centinela en origen y destino permanecen intactos tras un respaldo fallido y tras uno exitoso.

## 3. Respaldo diferencial clásico

- Un trabajo de respaldo cubre una o más carpetas elegidas por el usuario y se dirige a una carpeta destino del NAS compuesta por ruta base + nombre de carpeta de destino (se valida el nombre y se rechazan rutas inseguras o nombres reservados de Windows).
- El **primer respaldo** de un trabajo es **completo** y se convierte en la **única línea base**.
- **Solo existe el completo inicial**: no hay completos periódicos ni renovaciones programadas. Todos los respaldos siguientes son diferenciales contra esa línea base.
- **Excepción única — completo de recuperación**: si el manifiesto del completo inicial (o su carpeta) ya no está disponible o es ilegible en el NAS, la siguiente ejecución crea automáticamente un **completo de recuperación** nuevo, sin borrar nada, y lo convierte en la nueva línea base para los siguientes diferenciales. El historial registra el motivo (`Completo de recuperación: ...`). Un completo de recuperación fallido no sustituye la línea base; se reintenta como completo en la siguiente ejecución.
- Cada **respaldo diferencial** copia todos los archivos **nuevos o modificados desde el completo inicial exitoso** (no desde el diferencial anterior). Los archivos sin cambios no se vuelven a copiar.
- Los archivos modificados se copian completos en la carpeta de la nueva ejecución. Nunca se modifica ni se sobrescribe una ejecución anterior.
- Los archivos eliminados en origen **no se eliminan del NAS** ni se propaga ninguna sincronización destructiva.
- Cada ejecución crea su propia carpeta nueva e inmutable con fecha/hora y tipo (`completo` o `diferencial`). Restaurar = último completo exitoso + último diferencial exitoso.
- Solo una ejecución **completamente copiada y verificada** se marca como exitosa. Un fallo nunca actualiza la línea base ni los manifiestos de éxito. Si falla la copia de un archivo, se registra el error y se continúa con los demás hasta intentarlos todos; si queda al menos un archivo fallido, la ejecución completa se cierra como **Fallo** con la lista de archivos y errores en el historial, `FALLO.txt` y el correo.
- La verificación de cada archivo copiado (al menos tamaño y huella de integridad) es requisito para marcarlo como exitoso.
- El completo inicial nunca se borra ni se reemplaza. Si el completo inicial falla, el siguiente intento seguirá siendo completo hasta lograr la línea base; hasta entonces no se ejecutan diferenciales. Si un completo de recuperación falla, tampoco se avanza la línea base y el siguiente intento vuelve a ser completo.

## 4. Programación, segundo plano y recursos

- La app vive en la bandeja del sistema, sin ventana de consola, y solo admite una instancia en ejecución.
- La programación semanal es configurable por el usuario (día y hora), usando la zona horaria local de Windows.
- **Ejecuciones perdidas**: si la hora semanal programada pasa mientras el equipo está apagado, la app no está en ejecución o el respaldo no pudo iniciarse, el trabajo se ejecuta **en cuanto sea posible** (al iniciar la app o al desaparecer el impedimento). Se ejecuta una sola vez por recuperación, sin encadenar varias ejecuciones por semanas perdidas; después se recalcula la próxima semana.
- El historial registra siempre la **razón de inicio** de cada ejecución: `programada`, `recuperada_por_omision` (con la fecha/hora programada original y el motivo del retraso, por ejemplo equipo apagado o app no iniciada) o `manual` (solicitada por el usuario).
- Nunca debe haber dos respaldos del mismo trabajo ejecutándose a la vez.
- Bajo consumo: espera dirigida por eventos (sin bucles de sondeo activo), un respaldo a la vez, E/S en streaming por bloques (nunca cargar archivos completos en memoria), sin frameworks pesados.
- El proceso en reposo debe consumir CPU prácticamente nula y mantenerse ligero en memoria.
- Toda ejecución debe quedar registrada. Si el proceso se interrumpe a mitad de un respaldo, al siguiente arranque debe detectarse y registrarse como fallida.

## 5. Historial y notificaciones

- El historial es append-only y registra cada ejecución: trabajo, tipo, inicio, fin, duración, resultado (éxito/fallo), razón de inicio y detalle del motivo, archivos copiados/omitidos, bytes, destino y detalle del error si lo hubo.
- Ante un fallo de respaldo se envía un correo al email configurado por el usuario con un resumen claro (trabajo, fecha, origen, destino y causa). Los éxitos no envían correo por defecto.
- Si el envío del correo falla, se registra también ese fallo sin alterar el registro del respaldo.
- Las credenciales (SMTP, NAS y clave del clúster) nunca se guardan en texto plano ni se escriben en logs, historial o correos. En Windows se protegen con DPAPI o el almacén seguro del sistema. La contraseña del NAS solo se usa para conexiones SMB a rutas UNC y puede quedar vacía si no existe o no se necesita.
- El tráfico del clúster es HTTP solo para LAN de confianza (sin TLS); la clave compartida es obligatoria y se envía en la cabecera `X-Cluster-Key`. Nunca se expone el puerto del main a Internet.
- Los mensajes de error y logs nunca exponen contraseñas, tokens ni rutas con credenciales embebidas.

## 6. Arquitectura: Vertical Slice Architecture

El código se organiza por **funcionalidades (slices)**, no por capas técnicas globales.

```text
custodio-lan/
  AGENTS.md
  docs/
  pyproject.toml
  src/custodio_lan/
    bootstrap/            # composition root: arranque y cableado de dependencias
    slices/
      backups/            # completos, diferenciales, copia y verificación
      scheduling/         # programación semanal y cálculo de próxima ejecución
      history/            # registro append-only de ejecuciones
      notifications/      # correo de fallos por SMTP
      settings/           # configuración versionada del usuario
      cluster/            # rol main/user, HTTP/UDP LAN, estado e historial consolidado
      tray/               # bandeja del sistema y ventana de configuración
      autostart/          # inicio automático en Windows y macOS
      uninstall/          # lanzador del desinstalador externo (no borra en Python)
      updater/            # comprobación y actualización del código desde Git
    shared/               # utilidades transversales sin lógica de negocio
  tests/
    slices/
    shared/
    architecture/
```

Reglas de dependencia:

- Cada slice es dueño de su lógica, modelos, puertos y adaptadores. Su superficie pública vive en `api.py` (comandos, consultas y DTOs); todo lo demás es interno.
- Está prohibido importar módulos internos de otro slice. La integración entre slices se hace por su API pública o por eventos/contratos explícitos.
- `shared/` solo contiene utilidades genéricas y estables (tiempo, rutas, logging, errores comunes). No contiene lógica de negocio ni se usa como cajón de sastre.
- `bootstrap/` es el único lugar que conoce e instancia adaptadores concretos (sistema de archivos, reloj, SMTP, bandeja, DPAPI) y los inyecta en los slices.
- La UI y el sistema operativo quedan detrás de puertos pequeños para poder probar los slices sin NAS, sin SMTP y sin Windows.
- No crear carpetas globales tipo `models/`, `services/` o `utils/`.

## 7. Reutilización de código

- Antes de escribir algo nuevo, buscar una implementación existente en el mismo slice, en `shared/` o en la biblioteca estándar.
- Si una lógica se necesita en dos slices, se reutiliza a través de la API pública del slice dueño o se extrae a `shared/` solo si es genérica y sin conocimiento de negocio.
- No duplicar copia de archivos, verificación, manejo de errores, logging, fechas ni validación de configuración.
- Preferir la biblioteca estándar antes que reinventar utilidades o añadir dependencias.
- Refactorizar en cuanto aparezca duplicación real; no crear abstracciones prematuras para usos hipotéticos.

## 8. Buenas prácticas de Python

- Python 3.11+; estilo PEP 8; identificadores, módulos y tipos en inglés; interfaz, documentación y mensajes al usuario en español.
- Tipado estático en todo el código; `dataclasses` para modelos, `Enum` para estados y tipos, `pathlib.Path` para rutas.
- Fechas y horas siempre con zona horaria (`datetime` aware, `zoneinfo`); nunca fechas ingenuas.
- Funciones pequeñas, con una sola responsabilidad; separar lógica pura de E/S; inyectar dependencias por constructor; evitar estado global mutable.
- Excepciones explícitas y propias del dominio; nunca `except:` desnudo ni silenciar errores.
- `logging` con UTF-8 para diagnóstico; nada de `print` en `src/`; nunca registrar secretos.
- Uso de `with` para recursos; E/S en streaming; timeout en todas las operaciones de red.
- Seguridad: sin `eval`, `exec`, `pickle` sobre datos externos, ni `subprocess` con `shell=True`; validar rutas y entradas; no descargar ni ejecutar código en tiempo de ejecución.
- `subprocess` solo se permite en `slices/settings/adapters/keychain.py` (invoca `/usr/bin/security` con lista de argumentos), `slices/uninstall/api.py` (lanza el desinstalador temporal de macOS con lista de argumentos y `start_new_session=True`) y `slices/updater/api.py` (ejecuta `git` con subcomandos y argumentos fijos, y relanza la app tras actualizar), siempre con `shell=False` y sin `executable` personalizado; la guardia estática lo verifica. Los errores de Git se muestran sin credenciales embebidas en URLs.
- Secretos: DPAPI en Windows (`DpapiSecretProtector`) y Llavero de macOS (`MacKeychainSecretProtector`) en macOS; nunca texto plano.
- macOS: `pystray` se ejecuta con `run_detached()` integrándose con el runloop de Cocoa de Tkinter en el hilo principal; el inicio automático usa un LaunchAgent propio.
- En Windows: rutas UNC y rutas largas deben manejarse correctamente; la app no muestra consola (`pythonw` o subsistema GUI). En macOS el lanzador `.command` usa `nohup`/`disown` para dejar la app en segundo plano.

## 9. Dependencias: permiso obligatorio

- Está prohibido instalar o añadir cualquier paquete o herramienta sin autorización explícita previa del usuario: `pip install`, `uv add`, `winget`, `choco`, `PyInstaller`, `pytest`, `ruff`, `mypy`, `pystray`, `Pillow`, etc.
- Antes de pedir permiso hay que explicar: qué se quiere instalar, para qué, qué alternativa existe con la biblioteca estándar, si es dependencia de ejecución o de desarrollo y qué impacto tiene.
- Una autorización cubre únicamente lo enumerado en esa petición; cualquier paquete adicional se consulta de nuevo.
- Las dependencias aprobadas se registran en `docs/dependencias.md` con fecha, paquete, motivo y ámbito.
- La aplicación en ejecución nunca instala, actualiza ni descarga dependencias.
- Las pruebas nunca descargan paquetes ni dependen de servicios externos.

## 10. Calidad y pruebas

- Cada slice tiene pruebas unitarias propias; NAS, SMTP, reloj, bandeja y sistema operativo se sustituyen por dobles en memoria.
- Casos obligatorios: lógica diferencial contra el último completo, un fallo no avanza la línea base, error de copia por permisos u otro motivo que se registra y salta al siguiente archivo hasta intentarlos todos (cerrando la ejecución como Fallo con la lista en historial, `FALLO.txt` y correo), copia en paralelo con orden determinista del manifiesto, exclusión de carpetas/archivos ignorados por defecto, aborto rápido ante pérdida de conexión con el NAS (`BackupNetworkError`, sin seguir intentando el resto), completo de recuperación cuando falta o está corrupto el completo inicial y vuelta a diferenciales contra él, historial append-only, correo ante fallo, cálculo semanal con cambio de horario, colisión de nombres sin sobrescritura, fallo a mitad de copia sin tocar archivos existentes, cancelación de un respaldo en curso (detiene la copia, conserva parciales, registra Fallo sin correo y no avanza línea base), sincronización de clúster con clave correcta/incorrecta y descubrimiento, exportación `.xlsx` del historial filtrado sin sobrescribir y guardia estática de no-borrado.
- Las pruebas nunca usan el NAS real, correo real ni rutas reales del usuario.
- El desinstalador externo debe tener pruebas que verifiquen que solo puede borrar la carpeta del programa y la integración propia, y nunca `%LOCALAPPDATA%\custodio-lan`, `~/Library/Application Support/custodio-lan` ni rutas del NAS.
- Adaptadores macOS (`MacAutostart`, `MacKeychainSecretProtector`, lanzador de desinstalación macOS, `data_dir_for`) y scripts `.command` deben tener pruebas con dobles o sandbox POSIX; los scripts `.command` se validan con `bash -n` y el desinstalador se ejecuta en un sandbox que preserva los datos.
- Actualizador (`slices/updater`): pruebas con repositorios Git locales temporales (sin red) para detectar cambios remotos y **cambios locales desde el arranque** (archivos modificados, commits locales o árbol sucio previo), aplicar `pull --ff-only`, reiniciar sin `git pull` cuando solo hay cambios locales, rechazar árbol sucio, cambios locales + remoto y ramas divergentes sin sobrescribir, detectar cambios en dependencias/instaladores y ocultar credenciales en errores; pruebas del flujo de bandeja con dobles (notificación única por revisión/estado, confirmación, reinicio y aviso de reinstalar instalador).
- Mientras el usuario no autorice herramientas de calidad, se usa `unittest` y utilidades de la biblioteca estándar. No se instalan `pytest`, `ruff`, `mypy` ni similares por iniciativa propia.
- Una tarea se considera terminada solo si las pruebas pasan, la guardia de no-borrado pasa y estas reglas se cumplen.

## 11. Publicación en GitHub: solo con instrucción explícita

- **Nunca ejecutar `git push`**, ni publicar cambios en GitHub, ni subir artefactos a ningún remoto, hasta que el usuario lo indique explícitamente (por ejemplo: «sube los cambios», «haz push»).
- La autorización para subir es puntual: un «sube los cambios» anterior no autoriza a subir cambios posteriores. Después de cada instrucción de subida, volver a esperar una nueva instrucción explícita.
- Se permite trabajar, probar y hacer commits locales para guardar el avance; si no hay instrucción de subida, dejar los cambios en local y avisar al usuario de que quedan pendientes de subir.
- Esta regla prevalece sobre cualquier rutina o costumbre de subir automáticamente al terminar una tarea.

## 12. Decisiones confirmadas

- **Completos**: solo existe el completo inicial por trabajo; no hay completos periódicos. Única excepción: si el completo inicial desaparece o queda ilegible en el NAS, se genera automáticamente un completo de recuperación como nueva línea base.
- **Ejecuciones perdidas**: se recuperan en cuanto sea posible y el historial registra la razón de inicio (`programada`, `recuperada_por_omision` o `manual`) con la fecha programada original y el motivo del retraso cuando aplique.
- **NAS**: la contraseña del NAS es opcional (en blanco si no existe o no se necesita); el destino se compone de ruta base + nombre de carpeta de destino.
- **Clúster**: roles main/user; conexión por IP/puerto manual y descubrimiento automático en la LAN (ambos); clave de conexión obligatoria; el main consolida el historial de todos incluido el propio y muestra equipo, usuario de Windows y estado de conexión.
- **Desinstalación**: opción *Desinstalar custodio-lan* en el menú de bandeja/barra de menús con confirmación; desinstalación completa segura (elimina programa, `.venv`/`.python-runtime`, autoarranque, regla de firewall y accesos directos estándar en Windows; programa, `.venv` y LaunchAgent en macOS; conserva la configuración/historial/logs y todos los respaldos del NAS). En Windows requiere permisos de administrador para la regla de firewall.
- **macOS**: soporte añadido con instalador propio `custodio-lan-installer.command` (Python oficial 3.14.11 con SHA-256 verificado si falta), lanzador `custodio-lan.command`, desinstalador `custodio-lan-uninstall.command`, secretos en el Llavero de macOS, inicio automático mediante LaunchAgent propio, NAS montado en Finder (`/Volumes/...`) y dependencia `pyobjc-framework-Quartz==13.1` (con transitivas de PyObjC) autorizada por el usuario.
- **Actualizaciones**: opción *Actualizar ahora* (y *Buscar actualizaciones* en bandeja/ventana) cuando se detectan commits nuevos en el remoto Git de la app o cambios locales en el código respecto al estado cargado al arrancar; comprobación al arrancar y cada 6 horas; `git pull --ff-only origin <rama>` solo con árbol limpio y confirmación, y reinicio automático para sincronizar la app con la versión nueva o los cambios locales. Si hay cambios locales y también commits nuevos en `origin`, no se ejecuta `git pull` para no sobrescribir el trabajo local. Si la actualización cambió dependencias o instaladores, se avisa de que puede haber que volver a ejecutar el instalador. El actualizador nunca toca configuración, historial, logs ni respaldos del NAS y nunca instala dependencias.
- **Apodos del clúster**: solo el main puede editar apodos (*Editar apodo…* o doble clic en *Equipos del clúster*); se guardan como eventos `client_alias` append-only en `cluster/events.jsonl`, se muestran junto al nombre real y se usan en el filtro y el historial consolidado. Vaciar el apodo restaura el nombre real.
- **Errores de copia por archivo**: al fallar la copia de un archivo (permisos u otro error no de red), se registra en el historial (`files_failed`, `failed_files`), en `FALLO.txt` y en el correo, se conserva su `.partial` y se continúa con el siguiente archivo hasta terminar todos. La ejecución se cierra como **Fallo** si hubo algún archivo fallido, sin manifiesto ni avance de línea base; el detalle muestra «Archivos con error» y la lista de archivos que no se pudieron copiar. Si el error indica pérdida de conexión con el destino, se aborta la ejecución con `BackupNetworkError` como se indica en la sección 2.
- **Copia rápida y exclusiones**: la copia usa 4 hilos con bloques de 4 MiB (`DEFAULT_COPY_WORKERS`, `DEFAULT_CHUNK_SIZE`); el manifiesto conserva el orden del plan. El escaneo omite `IGNORED_DIR_NAMES` e `IGNORED_FILE_NAMES` (dependencias, cachés, virtualenvs, `.git` y metadatos del sistema) y devuelve `skipped_ignored`; si una carpeta ignorada se elige explícitamente como origen, su contenido sí se copia.
- **Detener respaldo**: botón *Detener respaldo* en la ventana y opción en la bandeja/barra de menús; tras confirmación envía una señal de cancelación que se comprueba entre bloques de copia y verificación. La ejecución en curso se cierra como **Fallo** con `error_type="BackupCancelledError"`, conserva `.partial`, `FALLO.txt` y carpeta sin manifiesto, no avanza la línea base y **no envía correo** de fallo (el historial muestra «Aviso por correo: No aplica»). *Detener respaldo* sin ejecución en curso solo informa que no hay respaldo activo.
- **Focos de estado e historial filtrable**: las tablas de historial y equipos muestran un círculo sólido de un solo color dentro de la columna *Resultado* y *Estado de conexión* respectivamente (verde = éxito/en línea, ámbar = en curso/respaldo en curso, rojo = fallo, gris = sin conexión), sin halo ni degradado. Como `ttk.Treeview` no admite imágenes por celda, `slices/tray/status_icons.py` superpone un `Canvas` estrecho alineado con las filas visibles y el texto de estado lleva sangría; debe reposicionarse al hacer scroll, redimensionar, cambiar selección o refrescar. El historial permite filtrar por rango de fechas local (`Filtrar por fecha…` / `Quitar filtro de fecha`), por **estatus** (`Todos los estatus`, `Éxito`, `En curso`, `Fallo`) y, en el main, por equipo; los filtros se combinan entre sí, actualizan el resumen y se respetan al exportar a `.xlsx` (`Exportar Excel…`) todo el historial visible. El Excel se genera con `zipfile`/XML de la biblioteca estándar en modo exclusivo: nunca sobrescribe un archivo existente.

## 13. Clúster LAN main/user

- **Rol**: la app debe preguntar si el equipo es `main` o `user`. Si no hay rol guardado, al arrancar se abre la pestaña *Conexión*; no se permiten respaldos programados hasta tener una configuración válida con rol.
- **Main**:
  - Realiza sus propios respaldos exactamente igual que un user (completo inicial + diferenciales, historial local, correo de fallos).
  - Ejecuta un servidor HTTP ligero con la biblioteca estándar (`ThreadingHTTPServer`) en TCP `8765` por defecto (puerto configurable) y un respondedor UDP de descubrimiento en `8766` (constante `DEFAULT_DISCOVERY_PORT`).
  - Expone `GET /api/v1/ping`, `POST /api/v1/heartbeat` y `POST /api/v1/history`; todas las rutas exigen la clave del clúster en `X-Cluster-Key` comparada en tiempo constante (`hmac.compare_digest`).
  - Mantiene el registro de equipos (nombre de computadora, usuario de Windows, IP, en línea/sin conexión, respaldo en curso, última conexión) y el historial consolidado de todos los equipos, incluido el propio.
  - La UI del main muestra el panel de equipos y el historial general con filtro por equipo.
- **User**:
  - Conserva su historial local sin cambios y lo envía al main cuando cambia su revisión.
  - Envía heartbeats cada 15 s por defecto; un equipo se considera sin conexión tras 45 s sin heartbeat.
  - Puede tener dirección manual del main (IP/nombre + puerto) y/o usar descubrimiento UDP. Si hay dirección manual se intenta primero y se recurre al descubrimiento si no responde; si está vacía, se usa el descubrimiento.
  - Sigue respaldando localmente si el main no está disponible y reintenta la sincronización.
- **Clave de conexión**: obligatoria en ambos roles; el main la genera o admite una elegida, la muestra en su pestaña *Conexión* para compartirla y los users deben introducir la misma. Se guarda cifrada con DPAPI. El descubrimiento UDP usa una huella SHA-256 de la clave, nunca la clave en claro.
- **Historial consolidado del main**: se persiste en un log append-only (`cluster/events.jsonl`) con eventos de información de cliente, conexión/desconexión y ejecuciones remotas. Nunca se borran ejecuciones recibidas. La deduplicación usa `node_id` + `run_id` + huella de la ejecución; reenviar el mismo historial no añade líneas.
- **Límites de seguridad**: HTTP sin TLS, solo LAN de confianza; sin dependencias externas nuevas (stdlib: `http.server`, `urllib.request`, `socket`). El main debe proteger su puerto; no se expone a Internet.
- **Pruebas obligatorias del clúster**: protocolo y validación de payloads, presencia/desconexión, sincronización incremental y deduplicación, persistencia append-only tras reinicio, integración real en localhost con descubrimiento UDP y dirección manual, rechazo por clave incorrecta, y apodos append-only (guardar, cambiar, vaciar, validar y persistir tras reinicio).

## 14. Actualizador Git

- **Detección**: al arrancar se guarda el estado del código en disco (`git rev-parse HEAD`, `git status --porcelain` y huella de `git diff --binary HEAD`). La app comprueba el remoto al arrancar (unos segundos después) y cada 6 horas, en segundo plano y sin bloquear la interfaz; también al pulsar *Buscar actualizaciones* (ventana o bandeja) que abre la ventana y consulta de inmediato. Si el estado actual en disco difiere del estado cargado al arrancar (commits locales, archivos modificados o un `git pull` manual), se marca `local_changes` y también hay actualización disponible.
- **Aviso**: si hay commits nuevos o cambios locales pendientes de sincronizar, la barra superior de la ventana muestra el aviso correspondiente, se habilita *Actualizar ahora* y se envía una notificación de bandeja una sola vez por revisión/estado.
- **Aplicar**: solo tras confirmación del usuario; se rechaza si hay un respaldo en curso o si la rama no tiene upstream. Con árbol limpio se ejecuta `git pull --ff-only origin <rama>` en segundo plano para bajar los cambios; nunca se usa `reset --hard`, `clean` ni `stash`. Si hay cambios locales detectados desde el arranque y `origin` no tiene commits nuevos, no se ejecuta `git pull`: solo se reinicia la app para cargar el código local. Si hay cambios locales y además commits nuevos en `origin`, se rechaza indicándolo para no sobrescribir el trabajo local.
- **Reinicio**: tras aplicar o cargar los cambios se cierra la app, se libera la instancia única y se lanza la nueva versión (salvo si hay un respaldo en curso, en cuyo caso se avisa de cerrar y reabrir al terminar). Si cambian dependencias o instaladores, se avisa de que puede haber que volver a ejecutar el instalador; nunca instala dependencias por sí sola.
- **Requisitos**: la carpeta debe ser un clon Git (`.git`) y `git` debe estar instalado; si no, la interfaz muestra el motivo sin fallar. Los errores de Git se muestran sin credenciales de URL.
