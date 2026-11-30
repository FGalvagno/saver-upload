# Recolector SAVERNET - Nodo PILAR

Lee los archivos que generan los instrumentos, los convierte a formato de InfluxDB y los envía a InfluxDB Cloud (plan gratuito).

## Requisitos
- Python 3.8 o superior (Windows 7: Python 3.8 es la última versión compatible).
- Sin paquetes extra: usa sólo la biblioteca estándar, así que no hace falta `pip install`.

## Instalación
1. Copiar esta carpeta a la PC, por ejemplo `C:\SAVER\recolector\`.
2. Crear el bucket `saver_pilar` en InfluxDB Cloud y generar un token de escritura.
3. Guardar el token como variable de entorno (una sola vez, en una consola):
   `setx INFLUX_TOKEN "pegá_tu_token_aca"`
   Después cerrar y volver a abrir la consola.
4. Editar `config.json`:
   - `influx.url`: la URL de la región de tu cuenta (la ves en la interfaz de InfluxDB Cloud).
   - `influx.bucket`: el nombre del bucket.
   - `instruments`: poner `"enabled": true` sólo en los instrumentos que quieras recolectar, y ajustar `path` (ruta a los archivos, admite comodines `*`).

## Uso
- Prueba sin enviar nada: `python collector.py --config config.json --dry-run`
  Muestra las líneas que enviaría. Conviene correrlo antes de activar el envío.
- Una pasada: `python collector.py --config config.json --once`
- Continuo: `python collector.py --config config.json` (repite cada `interval_seconds`).

Para correrlo solo cada 5 minutos, usar el Programador de tareas de Windows con `run_collector.bat` y disparador "cada 5 minutos".

## Cómo funciona
- Cada archivo se lee desde donde quedó la última vez (`estado/state.json`): ningún dato se manda dos veces, aunque el archivo siga creciendo.
- Una línea incompleta al final de un archivo se espera hasta que esté completa.
- Si InfluxDB no responde o devuelve error 429 (límite del plan gratuito), los datos quedan en `cola/` y se reenvían en la siguiente pasada.
- Los datos con más de `skip_older_than_days` (30 por defecto) se descartan: el plan gratuito no acepta escribir datos más viejos que 30 días.
- Los registros con errores se saltean y quedan en `logs/collector.log`.

## Límites del plan gratuito
- Escritura: 5 MB cada 5 minutos. Calcular cuántas filas por minuto generan los instrumentos antes de activar todo.
- Retención: 30 días.

## Antes de usar en producción
- Confirmar las columnas reales de cada instrumento. Los nombres de `GUV-2511`, `UPS` y los de los datos de la estación meteorológica en `config.json` son supuestos: hay que reemplazarlos por los encabezados reales de cada archivo.
- Probar la instalación de Python 3.8 y el envío en la PC de Pilar con Windows 7.
- La parte de envío a InfluxDB fue probada contra un servidor local que imita la API; falta probarla contra InfluxDB Cloud real.

## Opciones para instrumentos con formato particular
- `newest_files`: N. Lee sólo los N archivos más recientemente modificados de la ruta (p. ej. el CSV del día). Se usa 2 para no perder las últimas líneas al cambiar de archivo.
- `parser.skip_after_header`: N. Salta N líneas de metadatos entre el encabezado y los datos.
- `timestamp.ampm`: true. La hora viene en 12 horas con a.m./p.m. (se resuelve sin depender del idioma de Windows).
- `parser.encoding`: "cp1252" para archivos con µ, ² o ° guardados en Windows.

## Una configuración por PC
| Archivo | PC | Equipos |
|---|---|---|

**Un solo archivo de configuración (`config.json`) para todas las PC.** Las secciones `influx` y `collector` son comunes;
cada equipo lleva un campo `"pc"` (`pasivos1`, `pasivos2`, `lidar`) y cada instalación sólo corre los suyos.
La PC se decide por `--pc`, por el nombre de la PC de Windows, o se pregunta una vez y se recuerda (`ultima_pc.txt`).

| PC | Equipos (ruta) |
|---|---|
| pasivos1 | AWS (`C:\COR_PASIVOS\COR_AWS-DATOS\COR_AWS.dat`) y radiación (`C:\COR_PASIVOS\COR_PIRA-UVA-UVB-DATOS\COR_PIRA-UVA-UVB.dat`) |
| pasivos2 | GUV-2511 (`C:\GUV2511_154\*.csv`, el más nuevo) y disdrómetro (`C:\Disdrometro_DATOS\data.csv`) |
| lidar | LIDAR Licel (`C:\Users\LIDAR HSRL I\Documents\Data\<AAAAMMDD>\h*`) |

Una pasada desde la consola: `python collector.py --config config.json --pc pasivos1 --once`.
Los archivos de estado, cola y log llevan el nombre de la PC (`estado\state_pasivos1.json`, `cola_pasivos1`, …).
Probar la conexión con `--test`. Cada configuración fija `collector.pc_name`, que se guarda como tag `pc`.

## Estado de los equipos (para detectar caídas)
En cada pasada el recolector escribe, además de las mediciones:
- `estado_equipo` (una por instrumento, tags `instrumento` y `pc`): `ultimo_dato` (hora del último dato, en segundos desde 1970 UTC), `ultimo_dato_utc` (texto), `lineas_nuevas` y `archivos_encontrados`.
  - `ultimo_dato` toma la hora del dato mismo, no la del archivo, y se registra aunque el dato sea demasiado viejo para guardarse (más de 30 días).
  - `archivos_encontrados = 0` significa que la ruta del instrumento no tiene archivos.
- `estado_colector` (tag `pc`): `latido` = 1 y `version`. Si deja de llegar, el problema es la PC o el recolector, no un equipo.
La antigüedad del último dato se calcula en Grafana como `ahora - ultimo_dato`, así sigue creciendo aunque el recolector se detenga.

## Dataloggers Campbell (formato TOA5): AWS y radiación
- Ambos están en `config.json` (PC pasivos1): AWS (`COR_AWS.dat`, cada 10 min) y radiación (`COR_PIRA-UVA-UVB.dat`, cada 1 min).
- Se lee sólo el `.dat` activo; los `.backup` quedan afuera porque la ruta apunta al archivo exacto.
- Cuando el datalogger rota el archivo (lo renombra a `.backup` y empieza uno nuevo), el recolector lo detecta porque el archivo se achicó y lo lee desde el inicio, salteando el encabezado de 4 líneas.
- Radiación: los valores son **milivoltios crudos** (`piranometro_mv`, `uva_mv`, `uvb_mv`). Para pasarlos a W/m² hay que aplicar el factor de calibración de cada sensor.
- El primer envío sube los últimos 30 días. Con radiación (1 dato por minuto) son unos 5,5 MB, un poco más que el límite del plan gratuito (5 MB cada 5 minutos): el recolector deja el resto en cola y lo termina de enviar en la pasada siguiente. Es normal ver avisos de "HTTP 429" en ese momento.

## Aplicación de bandeja (`saver_app.py`)

Corre el recolector de forma continua y muestra su estado en un icono junto al reloj.
Sólo usa la biblioteca estándar (ctypes + tkinter): no hace falta instalar nada.

    run_saver.bat lidar        (usa pythonw: sin ventana de consola; el nombre de la PC es opcional)
    run_saver_debug.bat lidar  (con consola, para ver errores de arranque)

* **Colores del icono:** verde = todo bien · amarillo = advertencia (sin conexión con InfluxDB, o un equipo sin datos nuevos) ·
  rojo = error (falta el token, InfluxDB rechazó el token, falla del ciclo) · gris = en pausa · azul = iniciando.
  El texto emergente (al pasar el mouse) dice el motivo.
* **Click derecho:** Abrir · Ejecutar ahora · Pausar/Reanudar · Salir. Click izquierdo también abre la ventana.
* **Ventana:** estado de cada equipo (último dato, hace cuánto, si está al día) y la salida del programa.
  Cerrar la ventana (X) la oculta a la bandeja; para detener el recolector, Archivo > Salir.
* **Menú Archivo:** probar conexión con InfluxDB, configurar el token, iniciar con Windows, abrir carpeta/log/cola.
* **Token:** si no hay variable de entorno `INFLUX_TOKEN`, la aplicación lo pide y lo guarda en `token.txt`
  (junto a la configuración, ignorado por git). Hay que tratarlo como una contraseña.
* **Equipo sin datos nuevos:** se marca cuando el último dato es más viejo que `collector.stale_minutes`
  (por defecto 120); se puede fijar `stale_minutes` en cada instrumento.
* Una sola copia por PC (configuración + nombre de PC).
* Los errores graves de arranque se anotan en `saver_app_error.txt`.

## Ejecutable (Nuitka)

`build_exe.bat` compila `saver_app.py` (+ `collector.py` y `licel.py`) a `build\saver_app.dist\SAVER.exe`.

1. En una PC con Windows 10/11: instalar Python **3.8** de 32 o 64 bits según las PC de destino
   (marcar "Add Python to PATH"), copiar la carpeta del proyecto y ejecutar `build_exe.bat`.
   La primera vez Nuitka pide permiso para bajar el compilador MinGW64 (responder `yes`).
2. Copiar la carpeta `build\saver_app.dist` entera a la PC de destino (por ejemplo `C:\SAVER\`), y poner al lado
   el `config.json`.
3. Iniciar con `SAVER.exe`. La primera vez pregunta en qué PC está (pasivos1, pasivos2 o lidar) y lo recuerda; también se puede
   forzar con `SAVER.exe --pc lidar` (en un acceso directo, en "Destino").
   "Iniciar con Windows" del menú Archivo también funciona con el .exe.

Nuitka no da soporte oficial a Windows 7 (sólo la versión comercial): un .exe hecho con Python 3.8 normalmente corre
ahí porque Python 3.8 sí lo hace, pero hay que probarlo en la PC real. Si no funciona, queda siempre `run_saver.bat`.

## Configuración desde la ventana

En la ventana de SAVER: **Archivo > Configuración…** (o el botón). Edita el `config.json` (la parte común y los equipos de esta PC; los de las otras PC quedan intactos).

* **Envío (InfluxDB):** URL, bucket, organización y token, con un botón para probar la conexión sin guardar.
* **Recolección:** cada cuántos segundos recolecta, tamaño de lote, días máximos de antigüedad, nombre de la PC
  y cuánto tiempo sin datos se considera un equipo caído.
* **Equipos:** activar/desactivar, cambiar la ruta (con «Examinar»), parámetros de cada uno, **JSON avanzado**
  (columnas, formatos, campos). **Agregar desde archivo…** carga con el explorador de archivos un `.json` con un equipo
  (o una lista de equipos); **Guardar plantilla…** deja un ejemplo para completar.
* Al guardar se valida todo, se deja una copia `config.json.bak` y se aplica **sin reiniciar**.
  Las carpetas de estado, cola y log se cambian sólo en el .json (requieren reiniciar).

Con esta aplicación ya **no hace falta** el Programador de tareas ni `run_collector.bat`: el programa recolecta solo
cada `interval_seconds`. Alcanza con ponerlo en «Iniciar con Windows».

### Inicio sin argumentos

`SAVER.exe` (o `saver_app.py`) sin `--config` busca la configuración así: la última usada (`ultima_config.txt`); si no,
`config.json` junto al programa (o el único `config*.json`; si hay varios, pregunta cuál); si no hay ninguno, crea `config.json` con valores
por defecto y abre la ventana de Configuración para completarla (URL, bucket, token y equipos).
