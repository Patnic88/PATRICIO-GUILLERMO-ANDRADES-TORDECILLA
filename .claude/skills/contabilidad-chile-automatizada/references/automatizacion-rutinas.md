# Automatización: rutinas programadas

Cómo dejar el trabajo recurrente funcionando solo. Base: `scripts/cierre_mensual.py`
(`references/cierre-mensual.md`) y `scripts/calendario_obligaciones.py`
(`references/renta-regimenes-dj.md`, sección 2).

**Límite que ninguna rutina cruza.** Los scripts preparan y verifican. Declarar, pagar,
firmar, cargar en un portal y enviar a terceros (incluido el cliente) requiere instrucción
expresa del usuario en el momento, aunque la rutina esté programada. Una rutina termina en
un informe y una lista de decisiones pendientes, nunca en una acción ante el SII, Previred,
la Dirección del Trabajo o un banco. El ingreso a sii.cl con clave lo hace el usuario.

## 1. Rutinas recomendadas

Rutas: `SKILL` = carpeta del skill; `CARTERA` = carpeta con una subcarpeta por cliente
(`assets/estructura_carpeta_cliente.md`), fuera del skill.

### 1.1 Cierre mensual de la cartera

| | |
|---|---|
| Disparador | Una vez al mes, pasados los primeros días (cuando ya hay cartolas y RCV del mes anterior). Repetir cuando lleguen insumos atrasados: es idempotente. |
| Insumos | Los de `CLIENTE/AAAA-MM/insumos/` de cada cliente. |
| Comando | `python3 SKILL/scripts/cierre_mensual.py --cartera CARTERA --periodo AAAA-MM` |
| Resultado | `CARTERA/_tablero/AAAA-MM/tablero_cierre.html` y `.csv`; por cliente, `informe_cierre.html` y `estado_cierre.json`. Código 0 solo si todos los clientes quedan `cuadrado`. |
| Decisión humana | Revisar cada informe; aceptar asientos propuestos del banco; contrastar el borrador de F29 con la propuesta del SII; declarar y pagar. |

### 1.2 Recordatorio de vencimientos

| | |
|---|---|
| Disparador | Semanal (lunes) y además al inicio de cada mes. |
| Insumos | Cartera en CSV (modelo `assets/ejemplos/clientes_ejemplo.csv`) y archivo de feriados del año, que mantiene el usuario. |
| Comando | `python3 SKILL/scripts/calendario_obligaciones.py --clientes CARTERA/clientes.csv --desde AAAA-MM-DD --hasta AAAA-MM-DD --feriados CARTERA/feriados_AAAA.csv --proximos 15 --hoy AAAA-MM-DD --salida CARTERA/_calendario` |
| Resultado | `proximos.csv` (vencimientos de los próximos días por cliente), `calendario.csv` y `calendario.ics` para importar al calendario. |
| Decisión humana | Las fechas con `estado_verificación` distinto de verificado y los `faltantes` se confirman en la fuente oficial antes de confiar en ellas. Importar el `.ics` o avisar a clientes lo decide el usuario. |

### 1.3 Conciliación semanal

| | |
|---|---|
| Disparador | Semanal, para clientes con mucho movimiento bancario. |
| Insumos | Cartola parcial del mes en `insumos/` (reemplazar el archivo, no agregar otro) y diario manual al día. |
| Comando | El mismo cierre, sobre el mes en curso: `python3 SKILL/scripts/cierre_mensual.py --cliente CARTERA/cliente --periodo AAAA-MM`. Solo banco: `conciliacion_bancaria.py` (`references/conciliacion-bancaria.md`). |
| Resultado | Sección 5 del informe: cuadro de conciliación y partidas pendientes. |
| Decisión humana | Qué movimientos de cartola se contabilizan y con qué cuenta; qué reglas de glosa se agregan a `reglas_banco.json`. |

### 1.4 Control de cotizaciones

| | |
|---|---|
| Disparador | Mensual, antes del vencimiento que indique el calendario (1.2), para clientes con trabajadores. |
| Insumos | `trabajadores.csv` e `indicadores.json` del período (valores de Previred y sii.cl, con fuente). |
| Comando | Parte del cierre (paso `remuneraciones`), o directo: `python3 SKILL/scripts/remuneraciones.py --trabajadores ... --indicadores ... --periodo AAAA-MM --salida ...` |
| Resultado | `control_previred_lre.csv` y `total_a_pagar_previred` para contrastar con la planilla de Previred; `impuesto_unico_f29`. |
| Decisión humana | Declarar y pagar en Previred, cargar el LRE. Si los asientos se construyen desde el LRE, usar el skill `asientos-remuneraciones-lre-dt` y comparar totales. |

### 1.5 Preparación de Operación Renta

| | |
|---|---|
| Disparador | Enero (cierre del ejercicio), y semanal entre febrero y abril hasta presentar. |
| Insumos | Doce cierres mensuales cuadrados; factores o IPC del ejercicio; antecedentes de socios y retiros. |
| Comando | Secuencia de `references/cierre-mensual.md`, sección 5 (activo fijo al 31 de diciembre, `libros_contables.py cierre`, `honorarios.py` anual) y calendario con rango de enero a julio. |
| Resultado | Balance definitivo, asientos de cierre y apertura, resúmenes anuales para declaraciones juradas, lista de fechas por cliente. |
| Decisión humana | Base imponible y ajustes, destino del resultado, presentación de declaraciones juradas y F22 (trámite: skill `contador-experto-chile`). |

## 2. Tres formas de programarlas

Las funciones de programación de Claude cambian con frecuencia: antes de configurar,
revisar la documentación vigente en <https://code.claude.com/docs> (páginas de tareas
programadas en la nube, tareas programadas de la app de escritorio y `/loop`). Lo que
sigue es lo leído en esa documentación el 2026-12-21, descrito en términos generales.

### 2.1 Tareas programadas de Claude

- **En la app de escritorio (tarea local).** Corre en el computador del usuario, con
  acceso a sus carpetas, por lo que sirve para la cartera en disco u OneDrive. Solo se
  ejecuta con la app abierta y el equipo despierto; si se saltó una ejecución, al volver
  hace una sola de recuperación. Se crea desde la sección de tareas programadas de la app
  o pidiéndoselo a Claude en una sesión local. La primera vez conviene ejecutarla a mano y
  aprobar los permisos que pida, para que después no se detenga esperando respuesta.
- **En la nube.** Corre aunque el computador esté apagado, pero **no ve los archivos
  locales**: trabaja sobre un repositorio y los conectores configurados. Sirve para
  rutinas que no dependen de la carpeta de clientes (por ejemplo, el recordatorio de
  vencimientos si `clientes.csv` y los feriados están en el repositorio, o revisar el
  correo con el conector de Gmail). No subir antecedentes de clientes a un repositorio
  solo para poder usarla: decidirlo expresamente.
- **Dentro de una sesión (`/loop`).** Repite una instrucción mientras la sesión siga
  abierta; útil durante una jornada de cierre, no como rutina permanente.

Instrucción tipo para una tarea local (adaptar rutas):

```text
Usa el skill contabilidad-chile-automatizada. Ejecuta el cierre mensual de la cartera en
<CARTERA> para el mes anterior al actual. Lee el tablero y cada estado_cierre.json que no
esté "cuadrado". Entrégame un resumen por cliente: estado, insumos faltantes, diferencias
de conciliación, total del borrador de F29 y puntos [VERIFICAR]. No declares, no pagues,
no envíes correos ni mensajes y no modifiques la carpeta insumos de ningún cliente.
```

### 2.2 Programador del sistema operativo (sin Claude)

Los scripts son Python puro, así que el sistema puede ejecutarlos directamente. Queda el
informe en disco; Claude se usa después para leerlo y explicarlo.

**Windows (PowerShell).** Guardar como `C:\Contabilidad\cierre_cartera.ps1`:

```powershell
$env:PYTHONUTF8 = '1'
$Skill   = "$env:USERPROFILE\.claude\skills\contabilidad-chile-automatizada"
$Cartera = "$env:USERPROFILE\OneDrive\Contabilidad\Clientes"
$Periodo = (Get-Date).AddMonths(-1).ToString('yyyy-MM')
python "$Skill\scripts\cierre_mensual.py" --cartera $Cartera --periodo $Periodo *> "$Cartera\ultimo_cierre.log"
```

Registrar en el Programador de tareas (día 5 de cada mes, 08:00):

```powershell
schtasks /Create /TN "Contabilidad\CierreCartera" /SC MONTHLY /D 5 /ST 08:00 `
  /TR "powershell -NoProfile -ExecutionPolicy Bypass -File C:\Contabilidad\cierre_cartera.ps1"
```

Vencimientos, cada lunes (mismo esquema, con `/SC WEEKLY /D MON`):

```powershell
$Hoy = Get-Date
python "$Skill\scripts\calendario_obligaciones.py" --clientes "$Cartera\clientes.csv" `
  --desde $Hoy.ToString('yyyy-MM-dd') --hasta $Hoy.AddDays(45).ToString('yyyy-MM-dd') `
  --feriados "$Cartera\feriados_$($Hoy.Year).csv" --proximos 15 --hoy $Hoy.ToString('yyyy-MM-dd') `
  --salida "$Cartera\_calendario"
```

**macOS y Linux.** Guardar como `~/contabilidad/cierre_cartera.sh` y dar permiso de ejecución:

```bash
#!/bin/sh
SKILL="$HOME/.claude/skills/contabilidad-chile-automatizada"
CARTERA="$HOME/Contabilidad/Clientes"
# Mes anterior: GNU date (Linux) o BSD date (macOS)
PERIODO=$(date -d "last month" +%Y-%m 2>/dev/null || date -v-1m +%Y-%m)
python3 "$SKILL/scripts/cierre_mensual.py" --cartera "$CARTERA" --periodo "$PERIODO" \
  > "$CARTERA/ultimo_cierre.log" 2>&1
```

Con cron (`crontab -e`), día 5 de cada mes a las 08:00:

```cron
0 8 5 * * /bin/sh "$HOME/contabilidad/cierre_cartera.sh"
```

En macOS el equivalente nativo es launchd: un archivo `.plist` en `~/Library/LaunchAgents`
que llame al mismo script con `StartCalendarInterval`; cron también funciona, pero no
recupera ejecuciones perdidas con el equipo apagado.

Notas comunes: usar rutas absolutas; el equipo debe estar encendido a esa hora; una tarea
del sistema no avisa por sí sola (revisar el log o el tablero); el código de salida 1
significa "hay algo que mirar", no una falla de la tarea.

### 2.3 Combinación con los otros skills del usuario

Flujo mensual sugerido, con lo que hace cada uno:

1. `revisar-bandeja-gmail`: identificar los correos de clientes con cartolas, nóminas o
   boletas del mes. Guardar los adjuntos en `insumos/` de cada cliente es un paso aparte,
   que se hace a mano o con instrucción expresa.
2. `descargar-sii-rcv`: descargar el RCV de compras y ventas de cada cliente (el usuario
   inicia sesión en sii.cl) y dejar los CSV en `CLIENTE/AAAA-MM/insumos/` con sus nombres
   `rcv_compra_AAAA-MM.csv` y `rcv_venta_AAAA-MM.csv`.
3. `asientos-remuneraciones-lre-dt`: si el cliente ya cargó el LRE, construir desde ahí
   los asientos de remuneraciones y llevarlos al diario manual (desactivando el asiento
   automático de remuneraciones en `cliente.json`).
4. **Este skill**: `cierre_mensual.py --cartera` y revisión del tablero.
5. `informes-financieros-sii` e `informe-cliente`: dashboard e informe PDF del cliente a
   partir de los datos del SII; el balance y los estados de `salidas/libros/` sirven de
   contraste.
6. `contador-experto-chile`: navegación en sii.cl para presentar el F29 o el F22, cuando
   el usuario lo instruya.
7. `registro-propyme-transparente-notrasnoches`: registro de ingresos y egresos de los
   clientes del régimen 14 D N° 8.

Los pasos 1, 2 y 6 tocan portales o correo con credenciales del usuario: no se programan
para correr sin él.

## 3. Buenas prácticas de operación

- **Una carpeta por cliente, siempre.** No copiar insumos entre clientes; el tablero
  advierte RUT repetidos, pero no detecta un archivo puesto en la carpeta equivocada.
- **Insumos intactos.** Corregir un dato es reemplazar el archivo de `insumos/`, dejando
  el original aparte si hace falta trazabilidad; `salidas/` se regenera completa.
- **Valores del período con fuente.** UF, UTM, topes y tasas de AFP van en
  `indicadores.json` de cada mes, con la fuente anotada; nunca se reutilizan los del mes
  anterior sin confirmarlos.
- **Probar antes de programar.** Correr la rutina a mano con el cliente de demostración
  (`assets/ejemplos/cliente_demo`, copiado fuera del skill) y con un cliente real.
- **Verificación del skill.** Tras instalar o actualizar:
  `python3 -m unittest discover -s tests -q` desde la carpeta del skill.
- **Respaldo.** La carpeta de cartera contiene datos personales y tributarios de terceros:
  mantenerla en una ubicación con respaldo y acceso restringido.

## 4. Qué informar al usuario al terminar una rutina

1. Estado por cliente (`cuadrado`, `con_observaciones`, `con_errores`, `sin_insumos`).
2. Insumos esperados que faltan y a quién pedirlos.
3. Descuadres y partidas de conciliación pendientes, con montos.
4. Borrador de F29: total sin PPM y remanente; recordar que no está declarado.
5. Puntos `[VERIFICAR]` y próximos vencimientos del calendario.
6. Lista explícita de lo que queda para su decisión. Nada más: no ofrecer como hecho lo
   que solo está preparado.
