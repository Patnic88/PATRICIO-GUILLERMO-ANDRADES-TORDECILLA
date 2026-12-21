# Renta anual, regímenes, PPM, declaraciones juradas y control de plazos

Guía operativa. Los números (tasas, topes, fechas) viven en `parametros/renta.json` y
`parametros/calendario.json` con su estado; aquí solo se explica cómo trabajar.
Regla de lectura: lo marcado **(ok)** se confirmó (revisión del 2026-12-21) en extractos de
sii.cl, bcn.cl, spensiones.cl o dt.gob.cl devueltos por el buscador; ningún documento se
pudo abrir completo. Todo lo que lleva `[VERIFICAR: ...]` no se confirmó y debe revisarse
antes de usarlo frente a un cliente.

## 1. Qué hace este skill y qué hacen los otros

| Necesidad | Dónde se resuelve |
|---|---|
| Calendario de vencimientos de la cartera (CSV, .ics, próximos N días) | `scripts/calendario_obligaciones.py` (esta guía, sección 2) |
| Descargar RCV y PDF de DTE desde sii.cl | skill `descargar-sii-rcv` |
| Cruce RCV contra F29, dashboard e informe PDF | skills `informes-financieros-sii` e `informe-cliente` |
| Asientos de remuneraciones desde el LRE y conciliación Previred | skill `asientos-remuneraciones-lre-dt` |
| Navegar sii.cl: presentar F22, F29, DJ, cambio de régimen, término de giro | skill `contador-experto-chile` |
| Registro de ingresos y egresos del 14 D N° 8 en Notrasnoches | skill `registro-propyme-transparente-notrasnoches` |
| Libro de caja y borrador de base del 14 D N° 8 desde RCV, pagos y otros movimientos | `scripts/propyme_transparente.py` (`references/regimen-transparente-14d8.md`) |
| Existencias, capital propio, patente municipal, término de giro | `references/otras-areas.md` |
| Elegir régimen, armar el cierre anual, saber qué DJ corresponde, cuadrar F29, DJ y F22 | esta guía, secciones 3 a 7 |

Reservado al usuario, siempre: decidir el régimen, presentar o rectificar F22, F29 y DJ,
pagar, enviar certificados a terceros y responder al SII. Claude prepara, cuadra y avisa.

## 2. Control de plazos: `calendario_obligaciones.py`

**Insumos que pedir**

1. Cartera en CSV (modelo: `assets/ejemplos/clientes_ejemplo.csv`):
   `rut;razon_social;regimen` son obligatorias. Opcionales si/no (vacío = no):
   `tiene_trabajadores;paga_honorarios;declara_iva;facturador_electronico;hace_retiros;declara_f29`;
   `pago_electronico_previred` (vacío = si); `propietarios` = `personas_naturales`
   (por defecto) o `con_personas_juridicas`. `regimen` ∈ `14A, 14D3, 14D8, PRESUNTA, SEGUNDA, OTRO`
   (acepta alias como "Pro Pyme General" o "transparente"). Un profesional de segunda
   categoría que emite boleta electrónica y paga el F29 por internet se marca con
   `facturador_electronico = si` y `declara_f29 = si`.
2. Feriados del rango en CSV (`fecha;nombre`). No se incluyen en el skill: pedirlos o
   tomarlos de la ley de feriados vigente. Sin este archivo el script solo corre sábados y
   domingos y lo advierte.
3. Rango de fechas de vencimiento.

**Comando**

```
python3 scripts/calendario_obligaciones.py --clientes cartera.csv --desde 2027-01-01 \
    --hasta 2027-06-30 --feriados feriados_2027.csv --aviso-dias 3 --proximos 15 --salida out/
```

Otras opciones: `--ics agrupado` (por defecto: un evento por obligación y fecha, con la
lista de clientes en la descripción) o `--ics por_cliente`; `--hoy AAAA-MM-DD` para fijar
la fecha de referencia del resumen; `--aviso-dias 0` sin alarma.

**Salidas**: `calendario.csv` (`fecha;cliente;rut;obligación;organismo;norma;estado_verificación`
más `período;fecha_nominal;corrida;id_obligación;nota`), `calendario.ics`, `proximos.csv`
y `resultado.json`.

**Cómo leer el resultado**

- Código `0`: calendario completo y cuadrado. Código `1`: faltan fechas anuales (cada una
  aparece en `faltantes` como `[VERIFICAR: no está cargada la fecha AAAA de ...]`) o hay
  descuadre (`descuadre = true`). Código `2`: error en los datos (RUT inválido o repetido,
  régimen desconocido, si/no ilegible) o en `calendario.json` (día fuera de 1 a 31, fecha
  anual de otro año, regla incompleta o repetida, campo de condición mal escrito).
- **Hoy el código será `1`** para toda cartera con un cliente 14 A, o 14 A / 14 D N° 3 con
  retiros y propietarios personas jurídicas, si el rango toca febrero a julio de 2027: faltan
  las fechas de las DJ 1847, 1926 y 1948 (otros propietarios). El resto del calendario es utilizable.
- `estado_verificación = por_verificar` (y el prefijo `[VERIFICAR]` en el título del evento)
  significa que el día o la fecha no están confirmados: confirmar antes de informar al cliente.
- `corrida = si`: el vencimiento nominal cayó en día inhábil y se movió al hábil siguiente.
- `cuadratura`: total de vencimientos = filas releídas de `calendario.csv` = suma por
  obligación = suma por cliente; ninguna fecha fuera del rango; eventos del .ics = los
  esperados; sin duplicados cliente-obligación-período.
- `proximos` solo mira dentro del rango generado: si `--hoy` más `--proximos` se sale de
  `--desde`/`--hasta`, el script lo advierte y el resumen puede estar incompleto. Para
  rangos futuros, pasar siempre `--hoy`.
- Revisar la advertencia "Clientes sin ningún vencimiento": casi siempre es una ficha mal llenada.

**Reglas cargadas hoy** (`parametros/calendario.json`)

| Obligación | Vence | Aplica si | Estado |
|---|---|---|---|
| F29 (IVA, PPM, retenciones) | día 12 del mes siguiente | no facturador electrónico y (IVA, trabajadores, honorarios, régimen con PPM o `declara_f29`) | (ok) SII. Pago con mandato (PEC) puede vencer antes `[VERIFICAR: calendario tributario en misiir.sii.cl]` |
| F29 por internet, facturador electrónico | día 20 | `facturador_electronico = si` y declara y paga por internet | (ok) SII; `[VERIFICAR: número del decreto]` |
| Cotizaciones, plazo general | día 10, con corrimiento | trabajadores, sin pago electrónico | (ok) Superintendencia de Pensiones |
| Cotizaciones, pago electrónico | día 13, **sin corrimiento** | trabajadores, pago electrónico | (ok) Superintendencia de Pensiones |
| LRE en Mi DT | día 15 del mes siguiente al pago, **sin corrimiento** | trabajadores | (ok) Guía LRE de la DT; `[VERIFICAR: en dt.gob.cl si hay prórroga por día inhábil y si obliga con menos de cinco trabajadores (art. 62 del Código del Trabajo)]` |
| F22 | fecha cargada por año | todos | AT 2027 cargado como 30-04-2027 (regla general del SII: 30 de abril) `[VERIFICAR: calendario Operación Renta 2027 del SII]` |
| DJ 1887, 1879, 1943; DJ 1947 y 1948 con propietarios personas naturales | fecha cargada por año | ver sección 5 | AT 2027: 29-03-2027 `[VERIFICAR: cuadro de la Res. Ex. SII N° 135 de 02-10-2026; los extractos oficiales no muestran esa fila, la fecha consta solo en fuentes secundarias]` |
| DJ 1947 y 1948 con propietarios personas jurídicas; DJ 1847; DJ 1926 | sin fecha | ver sección 5 | `[VERIFICAR: fecha en la Res. Ex. SII N° 135 de 2026]` |

Corrimiento por día inhábil (ok): Código Tributario, art. 36 inciso 3°: el plazo de
declaración y pago que vence en feriado, sábado o 31 de diciembre pasa al primer día hábil
siguiente (el 31 de diciembre está declarado en `calendario.json`, solo para el SII). La
regla es para declaraciones con pago: las DJ no se corren, la resolución anual ya trae la
fecha exacta. La DJ 1948 de sociedades anónimas abiertas (16-03-2027 según el extracto
oficial) no está modelada.

**Mantención anual (cada octubre a diciembre)**: cuando el SII publique la resolución de
plazos de DJ y el calendario de la Operación Renta, agregar en `calendario.json` un
parámetro por fecha (por ejemplo `dj_1887_at2028`, con `fuente_url`, `verificado_el` y
`estado`) y enlazarlo en `fechas_por_anio` de la obligación. Nunca completar una fecha
"por analogía con el año anterior": cambian de un año a otro.

**No cubierto por el calendario** (agregar como reglas si la cartera lo requiere, previa
verificación): patentes municipales, contribuciones de bienes raíces, F50, declaración
de la cotización de independientes, DJ de operaciones internacionales, plazos de
rectificatorias y de respuesta a notificaciones del SII. Al importar el .ics, comprobar
que el calendario de destino conserve la alarma; si no, configurar el aviso allí.

## 3. Comparación operativa de regímenes

Año comercial (AC) = año del ejercicio; año tributario (AT) = AC + 1.

| | 14 A (general, semi integrado) | 14 D N° 3 (Pro Pyme General) | 14 D N° 8 (Pro Pyme Transparente) | Renta presunta (art. 34 LIR) | Segunda categoría (art. 42 N° 2) |
|---|---|---|---|---|---|
| Requisitos | Régimen por defecto de quien lleva contabilidad completa | Capital efectivo inicial hasta 85.000 UF; promedio de ingresos de tres ejercicios hasta 75.000 UF, sin que uno solo supere 85.000 UF; rentas pasivas hasta 35% de los ingresos (ok, SII) | Los del Pro Pyme y, además, propietarios exclusivamente contribuyentes de impuestos finales (ok) | Solo agrícola, transporte y minería, bajo topes de ventas en UF (en `renta.json`) y con restricciones de tipo de dueño `[VERIFICAR: art. 34 LIR vigente en LeyChile]` | Profesionales y ocupaciones lucrativas, sociedades de profesionales |
| IDPC AC 2026 | 27% (ok) | 12,5% (ok), condicionada; si no, 25% | No paga IDPC (ok) | Tasa general sobre la presunción `[VERIFICAR]` | No aplica; tributa con IGC |
| IDPC AC 2027 | 25,5% (ok, Ley 21.850) | 12,5% (ok), condicionada | No paga IDPC | Ídem | No aplica |
| Base | Renta líquida imponible (arts. 29 a 33 LIR), devengado | Ingresos percibidos menos egresos pagados, con reglas especiales `[VERIFICAR: detalle en art. 14 D N° 3]` | Igual base de caja; se asigna a los propietarios en el mismo ejercicio (ok) | Presunción legal según actividad `[VERIFICAR]` | Honorarios menos gastos efectivos o presuntos `[VERIFICAR: art. 50 LIR]` |
| Tributación del dueño | Al retiro o distribución, con crédito parcial | Al retiro o distribución, con crédito total `[VERIFICAR]` | Cada año, sobre la base asignada, haya o no retiros (ok) | En el mismo ejercicio `[VERIFICAR]` | Directa |
| Contabilidad | Completa | Completa, con opción de simplificada `[VERIFICAR]` | Simplificada: libro de caja, y libro de ingresos y egresos si no lleva registro de compras y ventas (ok, Res. Ex. SII N° 14 de 2021; ver `regimen-transparente-14d8.md`) | Liberada de contabilidad para la renta `[VERIFICAR]` | Registro de honorarios |
| Registros empresariales | RAI, DDAN, REX, SAC `[VERIFICAR: art. 14 A N° 2 y resolución vigente]` | Los mismos, con liberaciones `[VERIFICAR]` | No lleva (ok en lo esencial; confirmar) | No lleva `[VERIFICAR]` | No aplica |
| PPM | Tasa variable según resultado del año anterior `[VERIFICAR: art. 84 letra a) LIR]` | Permanente 0,25% (ok) o 0,5% `[VERIFICAR]` según ingresos de 50.000 UF; transitoria 0,125% o 0,25% para ingresos de agosto de 2025 a diciembre de 2027 (ok) | 0,2% o 0,5% (ok) `[VERIFICAR: si la rebaja transitoria le alcanza]` | `[VERIFICAR]` | Retención en boleta o PPM propio; la tasa cambia cada año: pedirla |

**Tasas transitorias, lo confirmado y lo que no**

- Ley 21.755, art. 25: IDPC Pro Pyme (14 D N° 3) de 12,5% para los AC 2025, 2026 y 2027, y
  15% para el AC 2028 (ok: Circular SII N° 53 de 2025; el SII lo repite como 12,5% para los
  AT 2027 y 2028 y 15% para el AT 2029). La tasa permanente es 25% (ok, misma circular).
- La rebaja está **condicionada**: al cierre de cada ejercicio debe regir el porcentaje de
  cotización del artículo cuarto transitorio de la Ley 21.735: 1% (2025), 3,5% (2026),
  4,25% (2027) y 5% (2028) (ok, Circular SII N° 53 de 2025). Es una condición legal
  general, no el cumplimiento individual del empleador `[VERIFICAR: texto del art. 25 en LeyChile]`.
  `[VERIFICAR: que el 3,5% estaba vigente al 31-12-2026, en spensiones.cl o LeyChile]`.
  No aplicar el 12,5% del AC 2026 sin dejar constancia de esta verificación.
- PPM Pro Pyme a la mitad solo para quienes se benefician de la rebaja; no hay PPM rebajado
  para 2028 (ok, SII).
- Ley 21.850 (D.O. 17-10-2026), artículo sexto transitorio: el régimen general baja de 27%
  a 25,5% (AT 2028), 24% (AT 2029, rentas del AC 2028) y 23% (AT 2030, desde el AC 2029)
  (ok: página del SII y extracto de LeyChile para los dos últimos tramos). PPM Pro Pyme
  de 0,25% a 0,23% desde el 01-01-2029 (ok, SII).
- Tasa Pro Pyme desde el AC 2029 `[VERIFICAR: texto de la Ley 21.850; fuentes secundarias indican 23%]`:
  `tasa_idpc_14d3_ac2029` está en `null`.
- Las circulares del SII sobre la Ley 21.850 estaban en consulta pública en noviembre de
  2026. Antes de cada cierre, repetir la búsqueda en bcn.cl y sii.cl y actualizar
  `parametros/renta.json`.

## 4. Proceso anual automatizable

Orden de trabajo por cliente. Cada paso deja un archivo y un control; no avanzar con un
descuadre abierto.

1. **Cierre contable**: libro diario del año completo, balance de comprobación cuadrado
   (debe = haber), conciliaciones bancarias cerradas, centralización de remuneraciones
   (skill `asientos-remuneraciones-lre-dt`) y de compras y ventas contra el RCV
   (skill `descargar-sii-rcv`). Usar los scripts de libros y conciliación de este skill.
2. **Base imponible**
   - 14 A: resultado financiero más agregados menos deducciones (art. 33 LIR), corrección
     monetaria (art. 41 LIR) y depreciación tributaria. Pedir al usuario la lista de gastos
     rechazados (art. 21 LIR) y las diferencias temporales; no inferirlas.
   - 14 D N° 3 y N° 8: ingresos percibidos menos egresos pagados. Insumo natural: el
     registro de compras y ventas del SII más los movimientos sin documento (remuneraciones,
     honorarios, intereses, retiros). El SII ofrece una propuesta de base; se contrasta, no
     se copia. Para el 14 D N° 8: `scripts/propyme_transparente.py`.
   - Presunta y segunda categoría: aplicar la regla del régimen con los parámetros del año.
3. **Capital propio tributario**: 14 A por el método completo; Pro Pyme por el método
   simplificado `[VERIFICAR: fórmula vigente en la resolución e instrucciones del F22]`
   (lo confirmado está en `otras-areas.md`, sección 2).
   Control: CPT final = CPT inicial + base imponible + aportes − retiros − partidas no
   deducibles, y explicar toda diferencia.
4. **Registros empresariales** (14 A y 14 D N° 3 cuando corresponda): RAI, DDAN, REX y SAC.
   Control: retiros y dividendos imputados = retiros contables del año = DJ 1948.
5. **Declaraciones juradas** (sección 5), en marzo. Emitir los certificados a trabajadores,
   prestadores y propietarios con los mismos totales.
6. **F22** en abril: IDPC o asignación a propietarios, créditos (PPM, crédito por activo
   fijo, capacitación), impuestos finales de los dueños. Contrastar con la propuesta del SII.
   La presentación y el pago los decide y ejecuta el usuario (skill `contador-experto-chile`).

Tasas para el cálculo: `comunes.parametro(cargar_parametros("renta"), "tasa_idpc_14d3_ac2026", advertencias)`.
Si el parámetro es `null` el cálculo se detiene: no sustituir por un valor recordado.
UF, UTM, UTA, escala del IGC y factores de corrección monetaria se piden del período.

## 5. Declaraciones juradas más comunes en una cartera pyme

| DJ | Contenido | A quién aplica | Estado |
|---|---|---|---|
| 1887 | Sueldos y rentas del art. 42 N° 1, impuesto único retenido | Todo empleador | (ok) SII; formato nuevo desde el AT 2027 (Res. Ex. SII N° 116 de 2026) `[VERIFICAR: instrucciones vigentes]` |
| 1879 | Honorarios pagados y retenciones (art. 42 N° 2) | Quien pagó honorarios con retención | `[VERIFICAR: instrucciones vigentes; la Res. Ex. SII N° 116 de 2026 reemplazó formato e instrucciones desde el AT 2027]` |
| 1947 | Base imponible, créditos y PPM puestos a disposición de los propietarios | Solo 14 D N° 8 (ok, SII). No se presenta si no hay base, créditos ni PPM que asignar ni retiros. Empresario individual: junto con el F22 `[VERIFICAR para el AT 2027]` | (ok) SII, AT 2025 |
| 1948 | Retiros, remesas y dividendos y sus créditos | 14 A y 14 D N° 3 con retiros o distribuciones en el año, o con retiros en exceso acumulados (ok) | (ok) instrucciones SII |
| 1943 | Rentas presuntas y contabilidad simplificada | Renta presunta y contribuyentes sin contabilidad completa | `[VERIFICAR: instrucciones vigentes de la DJ 1943 en sii.cl]` |
| 1847 | Balance de ocho columnas y otros antecedentes | Régimen 14 A con contabilidad completa | `[VERIFICAR: obligados y excepciones en el instructivo]` |
| 1926 | Base imponible de primera categoría y datos contables | 14 A | `[VERIFICAR: obligados; formato nuevo desde el AT 2027 por la Res. Ex. SII N° 116 de 2026]` |

Otras que pueden aparecer `[VERIFICAR: cada una en "Formularios y plazos" de sii.cl antes de asumir que aplica]`:
arriendos pagados (1835), compras y ventas de acciones, intereses y dividendos
informados por bancos y corredoras (los presenta la institución), donaciones, y las de
operaciones con el exterior.

Reglas prácticas: la DJ se arma desde los mismos archivos que el F29 y el libro de
remuneraciones, nunca digitando; antes de enviarla se cuadra contra el F29 acumulado
(sección 7); una DJ fuera de plazo o con errores genera multa por cada informado
`[VERIFICAR: art. 97 N° 1 y N° 15 del Código Tributario, monto vigente]`, por lo que se
agenda con holgura de una semana.

## 6. PPM

- Se declara y paga en el F29 del mes, sobre los ingresos brutos del período.
- Pro Pyme: la tasa depende de los ingresos del año anterior respecto del umbral en UF
  (`ppm_umbral_ingresos_uf`); cada enero, recalcular en qué tramo queda cada cliente y
  dejarlo anotado en su ficha. Para convertir a UF usar el valor que el usuario entregue
  y la regla de conversión de la norma `[VERIFICAR: UF de qué fecha se usa]`.
- 14 A: la tasa variable se recalcula tras cada F22 y rige desde las declaraciones
  posteriores `[VERIFICAR: art. 84 letra a) LIR, mes desde el que rige]`.
- Suspensión por pérdida y PPM voluntario: decisión del usuario `[VERIFICAR: art. 90 LIR]`.
- Control mensual: PPM declarado = ingresos del F29 × tasa del cliente (diferencia tolerada: $1
  por redondeo). Control anual: suma de PPM de los doce F29, reajustada, = crédito por PPM
  del F22 (o el informado en la DJ 1947 en el régimen transparente, donde los PPM se ponen
  a disposición de los propietarios).

## 7. Controles de coherencia F29 acumulado, DJ y F22

Hacerlos todos antes de proponer el envío de una DJ o del F22; cada diferencia se explica
por escrito o se corrige en el origen.

| # | Control | Fuente A | Fuente B |
|---|---|---|---|
| 1 | Ventas netas del año | Suma de bases de débito de los doce F29 | Ventas del RCV; ingresos del ejercicio en la base imponible o en el balance |
| 2 | Ingresos base de PPM | Suma de la base de PPM de los F29 | Ingresos del giro en el F22 (explicar ingresos no afectos a PPM) |
| 3 | PPM | Suma de PPM pagados en F29 | Crédito por PPM en F22, o PPM informados en DJ 1947 |
| 4 | Impuesto único retenido | Suma de retenciones de impuesto único en F29 | DJ 1887; libro de remuneraciones |
| 5 | Remuneraciones | Libro de remuneraciones (LRE) anual | DJ 1887; gasto en remuneraciones; base de cotizaciones pagadas |
| 6 | Retención de honorarios | Suma de retenciones de segunda categoría en F29 | DJ 1879; boletas de honorarios recibidas; cuenta 2107 |
| 7 | Retiros y dividendos | Cuenta de retiros o dividendos del mayor | DJ 1948; imputación en registros empresariales |
| 8 | Base imponible | Determinación de la sección 4 | F22 (recuadro de base del régimen); DJ 1947 o 1926 según régimen |
| 9 | Capital propio tributario | Determinación de la sección 4 | F22; CPT final del año anterior = inicial de este |
| 10 | Remanente de crédito fiscal IVA | Remanente del F29 de diciembre | Saldo de la cuenta 1109 al cierre |
| 11 | Certificados | Certificados emitidos a trabajadores, prestadores y socios | Totales de la DJ respectiva |

El cruce RCV contra F29 mes a mes ya lo hace el skill `informes-financieros-sii`; aquí se
agregan los cruces anuales. Los códigos de línea del F29 y del F22 cambian con los
formularios de cada año: tomarlos del formulario vigente, no de memoria
`[VERIFICAR: códigos del F29 y F22 del año en sii.cl]`.

## 8. Riesgos que revisar en cada cliente

- Permanencia en el régimen: cada enero, comprobar topes de ingresos (propios y de
  relacionadas) y composición de propietarios. Un socio persona jurídica saca a la
  empresa del régimen transparente. Las opciones de cambio de régimen tienen plazo
  `[VERIFICAR: plazo de aviso vigente, art. 14 D N° 7 LIR]`.
- Tasa de 12,5%: condicionada (sección 3). Calcular el IDPC con la tasa del año y dejar la
  fuente anotada en el papel de trabajo.
- Retiros en el régimen transparente: no determinan el impuesto del dueño (tributa por la
  base asignada), pero sí afectan caja y capital.
- Gastos sin respaldo o no pagados en regímenes de base caja: no se deducen.
- Beneficio del día 20 del F29: depende de la condición del contribuyente; si un mes se
  paga fuera de internet o se pierde la calidad, rige el día 12.
- Feriados regionales o decretados durante el año: actualizar el archivo de feriados y
  volver a generar el calendario.
