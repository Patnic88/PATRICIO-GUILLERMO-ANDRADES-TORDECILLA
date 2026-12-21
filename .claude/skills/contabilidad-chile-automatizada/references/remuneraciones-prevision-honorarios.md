# Remuneraciones, previsión, impuesto único y honorarios

Guía operativa. Los datos normativos viven en `parametros/remuneraciones.json` y
`parametros/honorarios.json` (cada uno con fuente y estado); aquí solo se explica cómo
trabajar. Verificación de fuentes: 2026-12-21, con resultados de búsqueda de sitios oficiales
(no se abrió cada página). Lo no confirmado lleva `[VERIFICAR: ...]`.

## 1. Qué cubre este skill y qué se deriva a otros

| Necesidad | Dónde |
|---|---|
| Calcular la nómina del mes desde cero (liquidaciones, centralización, control) | `scripts/remuneraciones.py` (este skill) |
| Asientos a partir de un LRE **ya declarado** en Mi DT, conciliación con planillas Previred, Excel A&A | skill `asientos-remuneraciones-lre-dt` |
| Retención, resumen y asiento de boletas de honorarios | `scripts/honorarios.py` (este skill) |
| Volcar honorarios y remuneraciones al informe financiero o dashboard del cliente | skills `informes-financieros-sii` / `informe-cliente` (misma plantilla de honorarios) |
| Navegar sii.cl para declarar F29, F22 o declaraciones juradas | skill `contador-experto-chile` |
| Contratos, despidos, cálculo laboral del finiquito, demandas | skill `derecho-laboral-chile` |

Regla de reparto: si el cliente ya declaró el LRE, se parte del LRE (skill
`asientos-remuneraciones-lre-dt`) y `remuneraciones.py` sirve solo como recálculo de
control. Si aún no hay liquidaciones, se parte de `remuneraciones.py`.

## 2. Ciclo mensual automatizado

```
nómina (CSV) + indicadores del mes (JSON)
   └─► remuneraciones.py ─► liquidaciones.csv · resumen_nomina.csv
                            asiento_remuneraciones.csv · control_previred_lre.csv
          ├─► Previred: declarar y pagar cotizaciones      (lo hace el usuario)
          ├─► Mi DT: cargar el LRE del mes                  (lo hace el usuario)
          ├─► F29: impuesto único (cód. 48) + retención de honorarios (cód. 151)
          │        (emisor de boletas sin retención: PPM propio, cód. 152)
          └─► libro diario: asiento REM-AAAA-MM y HON-AAAA-MM
boletas de honorarios (CSV) ─► honorarios.py ─► retención F29 · asiento · resúmenes
```

Claude calcula, cuadra y deja los archivos listos. **Declarar, pagar, enviar o cargar en
Previred, Mi DT o sii.cl requiere instrucción expresa del usuario** y, cuando se haga,
se sigue el skill que corresponda.

### 2.1 Insumos que hay que pedir

1. **Nómina del mes** en CSV (modelo: `assets/ejemplos/trabajadores_ejemplo.csv`). Una
   fila por trabajador. Columnas (los encabezados toleran tildes, mayúsculas y espacios):

   | Columna | Contenido |
   |---|---|
   | `rut`, `nombre` | RUT con dígito verificador válido |
   | `sueldo_base` | Sueldo mensual pactado |
   | `dias_trabajados` | Vacío o 30 = mes completo; de 0 a 30 prorratea el sueldo sobre 30 (31 se rechaza) |
   | `horas_extra` + `jornada_semanal` | Cantidad de horas y jornada pactada; o bien `monto_horas_extra` ya calculado |
   | `bonos_imponibles` | Bonos, comisiones y demás haberes imponibles y tributables |
   | `gratificacion` | `art50` (25 % con tope), `no`, o un monto fijo |
   | `colacion`, `movilizacion`, `otros_no_imponibles` | Haberes no imponibles ni tributables |
   | `asignacion_familiar` | Monto pagado (se compensa en Previred; no es gasto) |
   | `tipo_contrato` | `indefinido`, `plazo fijo` u `obra o faena` |
   | `afp` | Nombre de la AFP (con o sin "AFP", espacios o tildes); `cotiza_afp` = N si no cotiza |
   | `salud` + `plan_isapre_uf` | `Fonasa` o nombre de la isapre con el plan pactado en UF |
   | `afc` | N para excluir del seguro de cesantía |
   | `apv` + `apv_regimen` | Monto descontado por planilla y régimen A o B |
   | `anticipos`, `otros_descuentos` | Descuentos no previsionales |

2. **Indicadores del período** en JSON (modelo:
   `assets/ejemplos/indicadores_periodo_ejemplo.json`, cuyos valores son **ficticios**).
   Se llenan con los *Indicadores Previsionales* de Previred del mes y la UTM del SII: UF
   del último día del mes, UTM, ingreso mínimo, tope imponible AFP/salud y tope AFC en UF,
   tasa total de cada AFP, tasa de mutual o ISL del empleador y, para períodos anteriores a
   agosto de 2026, tasa SIS. Las tasas van como proporción (0,1144, no 11,44). Anotar en
   `fuente` el documento y la fecha de consulta. Nunca reutilizar los del mes anterior.

3. Para honorarios: informe de boletas recibidas (o emitidas) del SII en CSV, o la
   plantilla `plantilla-honorarios.csv` del skill `informes-financieros-sii`. Si se
   necesita descargar desde sii.cl, seguir `contador-experto-chile`.

### 2.2 Ejecutar

```bash
python scripts/remuneraciones.py --trabajadores nomina.csv --indicadores indicadores.json \
       --periodo 2026-11 --salida salida/rem-2026-11 [--plan plan_cliente.csv] \
       [--cuentas '{"gasto_remuneraciones":"5202001"}']

python scripts/honorarios.py --boletas boletas.csv --tipo recibidas --periodo 2026-11 \
       --salida salida/hon-2026-11
python scripts/honorarios.py --boletas emitidas.csv --tipo emitidas --salida salida/hon-emitidas
python scripts/honorarios.py --convertir 500.000 --desde liquido --fecha 15/03/2027
```

`--cuentas` solo acepta códigos que existan en el plan en uso (el del skill o el de `--plan`).

Códigos de salida: `0` cuadrado; `1` hay partidas sin resolver (RUT inválido o repetido,
líquido negativo, retención distinta de la tasa, boleta duplicada, monto no positivo, estado
de boleta no reconocido); `2` error de datos (columna faltante, monto negativo, fecha
inexistente, AFP sin tasa, archivo vacío) o parámetro sin valor (`[VERIFICAR: ...]`). Con
salida 1 o 2 **no se entrega** el resultado como definitivo: se corrige el insumo o se
informa la partida al usuario.

### 2.3 Cómo calcula `remuneraciones.py`

- **Imponible** = sueldo (prorrateado por días) + horas extra + bonos + gratificación.
  Hora extra = sueldo / 30 × 28 / (jornada semanal × 4) × (1 + recargo de 50 %), fórmula
  de la Dirección del Trabajo para el art. 32 del Código del Trabajo; la jornada semanal
  pactada va en la nómina (42 horas como máximo ordinario desde el 26-04-2026 según la
  gradualidad de la ley de 40 horas `[VERIFICAR: Ley 21.561 en LeyChile]`). Gratificación
  `art50` = 25 % de lo devengado en el mes con tope mensual de 4,75 ingresos mínimos / 12
  (art. 50 del Código del Trabajo; el tope legal es anual y el script no lo prorratea por
  días ni lo reliquida, ver nota del parámetro).
- **Bases con tope**: AFP, salud y mutual sobre el menor entre el imponible y el tope en
  UF; AFC sobre su propio tope.
- **Descuentos legales**: AFP (tasa de la AFP del trabajador), salud 7 % (en isapre, además
  la diferencia hasta el plan pactado), AFC del trabajador según contrato.
- **Base tributable** = imponible sin tope − AFP − salud (hasta el 7 % del tope imponible
  `[VERIFICAR: art. 42 N°1 LIR]`) − AFC del trabajador − APV régimen B (hasta 50 UF al mes
  `[VERIFICAR: vigencia, art. 42 bis LIR]`; el límite anual de 600 UF no se controla).
  **Impuesto único** con la escala en UTM del art. 43 N°1 de la Ley sobre Impuesto a la
  Renta (contrastada con las tablas mensuales del SII), convertida con la UTM del mes.
- **Empleador**: AFC, mutual o ISL, cotización de la Ley 21.735 (parte a la cuenta
  individual en la AFP y parte al Seguro Social) y SIS solo en los períodos en que se paga
  aparte. Gradualidad cargada: 1 % desde agosto de 2025; 3,5 % desde agosto de 2026;
  4,25 % desde agosto de 2027 hasta julio de 2028 (Superintendencia de Pensiones y
  Hacienda). Desde la remuneración de agosto de 2026 el SIS está incluido en la cotización
  del empleador al Seguro Social: el script no lo suma de nuevo.
- **Líquido** = haberes + asignación familiar − descuentos legales − impuesto − APV −
  anticipos − otros descuentos.

Límites conocidos (resolver a mano y avisar al usuario): licencias médicas y subsidios,
trabajadores de casa particular, pensionados, trabajo pesado, AFC después de 11 años de
relación laboral, préstamos de cajas de compensación, reliquidación anual y prorrateo del
tope de gratificación, impuesto único de quienes tienen más de un empleador, sueldo
empresarial, remuneraciones accesorias devengadas en más de un período, jornada parcial.
El impuesto se calcula con la escala en UTM; la tabla en pesos del SII puede diferir en $1.

## 3. Lectura del resultado y controles de cuadratura

`resultado.json` trae `cuadratura` (debe = haber; haberes − descuentos = líquido, en total
y por trabajador; costo empleador = haberes + aportes; total Previred = suma de
instituciones = saldo acreedor de la cuenta 2104), `partidas_sin_resolver` y `advertencias`. Controles que
Claude debe hacer siempre antes de entregar:

1. **Contra Previred** (`control_previred_lre.csv`, filas `Previred`): el total por
   institución (cada AFP, Seguro Social, Fonasa, cada isapre, AFC, mutual, APV) y el
   `Total a pagar en Previred` deben coincidir con el resumen de la planilla antes de pagar.
   Diferencias de $1 a $2 por trabajador son redondeo; cualquier otra se explica.
2. **Contra el LRE** (filas `LRE`): total haberes, descuentos, líquido y aportes del
   empleador contra los totales del archivo cargado en Mi DT. Los códigos de concepto son
   referenciales `[VERIFICAR: suplemento LRE de la Dirección del Trabajo]`. Atención a dos
   particularidades observadas por el usuario en su flujo LRE: el software de
   remuneraciones puede informar el 0,1 % del empleador dentro de la cotización AFP, y el
   SIS junto al Seguro Social en un solo concepto (ver `asientos-remuneraciones-lre-dt`).
3. **Contra el F29**: `impuesto_unico_f29` = código 48 (línea 60 en la versión del
   formulario citada por el SII); retención de honorarios del mismo período = código 151
   (`honorarios.py`). El cruce global RCV ↔ F29 es del skill
   `informes-financieros-sii`.
4. **Contra el banco**: suma de líquidos = transferencias de sueldos del mes (más
   anticipos ya pagados).
5. **Contra la contabilidad**: tras pagar, las cuentas 2103, 2104, 2106 y 2107 deben quedar
   en cero por el período; un saldo que persiste es una cotización o retención impaga.

### Asiento de centralización (comprobante `REM-AAAA-MM`, último día del mes)

Debe: 5201 Remuneraciones (haberes imponibles y no imponibles), 5202 Leyes sociales (aportes
del empleador) y 2104 por la asignación familiar pagada (se compensa en Previred). Haber:
2104 (cotizaciones del trabajador más aportes), 2106 (impuesto único), 1111 (anticipos
descontados), 2111 (otros descuentos de terceros) y 2103 (líquido). Los pagos posteriores
se registran con el banco; `asientos-remuneraciones-lre-dt` trae los cuatro asientos completos.

## 4. Plazos

- **Cotizaciones previsionales**: declaración y pago dentro de los 10 primeros días del mes
  siguiente al de las remuneraciones (prórroga al primer día hábil si el día 10 es sábado,
  domingo o festivo); con declaración y pago electrónicos, hasta el día 13 aunque sea
  inhábil (compendios de la Superintendencia de Pensiones y de SUSESO; DL 3.500, art. 19
  `[VERIFICAR: texto del artículo en LeyChile]`). Si no hay fondos, **declarar sin pagar
  dentro de plazo** reduce sanciones respecto de no declarar `[VERIFICAR: efectos y multas
  vigentes, DL 3.500 art. 19 y Ley 17.322]`.
- **LRE**: el libro auxiliar de remuneraciones es obligatorio para empleadores con cinco o
  más trabajadores (art. 62 del Código del Trabajo, según la Dirección del Trabajo) y hoy
  se lleva en Mi DT. Plazo mensual: `[VERIFICAR: resúmenes del Dictamen DT 877/006 de 2021
  dicen día 15 del mes calendario siguiente al pago de las remuneraciones; ChileAtiende
  dice 15 días hábiles; confirmar en el dictamen en dt.gob.cl]`.
- **F29**: impuesto único y retenciones de honorarios se declaran en el F29 del mes en que
  se pagaron las rentas; fecha de vencimiento según calendario del SII (ver
  `contador-experto-chile`) `[VERIFICAR: día de vencimiento aplicable al contribuyente,
  art. 78 LIR y calendario SII]`.
- **Declaraciones juradas anuales**: DJ 1887 (sueldos y otras rentas del art. 42 N°1) y
  DJ 1879 (retenciones sobre honorarios); han vencido a fines de marzo. Para el año
  tributario 2027 `[VERIFICAR: fecha exacta de cada formulario
  en la Resolución Exenta SII N° 135, de 2 de octubre de 2026, que fija los vencimientos
  de declaraciones juradas; no fue leída]`.

Antes de cada cierre, Claude lista los vencimientos del mes con su estado
(calculado / declarado / pagado) y deja en claro cuáles dependen del usuario.

## 5. Honorarios

- **Tasa de retención**: sube por año calendario según la Ley 21.133 hasta su tasa
  definitiva en 2028; la tabla completa está en `parametros/honorarios.json` (verificada en
  sii.cl y previsionsocial.gob.cl). `honorarios.py` aplica la tasa del **año de la fecha de
  la boleta**, de modo que una boleta de diciembre pagada en enero conserva su tasa.
- **Quién retiene**: el pagador obligado a llevar contabilidad retiene y entera en el F29
  (código 151) `[VERIFICAR: sujetos obligados, art. 74 N°2 LIR]`. Si la boleta se emitió
  sin retención de terceros, el emisor entera su pago provisional en el código 152 del
  F29, con la misma tasa del año (SII) `[VERIFICAR: art. 84 letra b) LIR]`. El script
  marca esas boletas como "Sin retención de terceros" (aviso, no error); con
  `--tipo emitidas` entrega además `ppm_estimado_por_periodo`. Boletas de sociedades de
  profesionales: solo se rotulan `[VERIFICAR: si procede retención]`.
- **Período del F29**: por defecto, el mes de la fecha de la boleta. Si la boleta se paga
  en un mes distinto, usar la columna `periodo` del CSV para llevarla al mes de pago
  `[VERIFICAR: momento en que nace la obligación de retener, art. 74 N°2 y art. 78 LIR]`.
- **Anuladas**: se informan y se excluyen de totales, F29 y asiento. Verificar en el SII
  que la anulación esté aceptada antes de omitir una retención ya declarada.
- **Controles**: bruto − retención = líquido por boleta (tolerancia $1); suma de meses y de
  prestadores = total; retención del archivo contra retención esperada por tasa; folio
  repetido para un mismo RUT (recibidas) o folio repetido a secas (emitidas); estado
  distinto de vigente o anulada; total del período contra el código 151 del F29 y, en marzo,
  contra la DJ 1879 (suma anual por prestador: `resumen_prestador.csv` corriendo el script
  sin `--periodo` sobre el año completo).
- **Asiento** (`HON-AAAA-MM`): recibidas → 5203 Honorarios (debe, bruto) contra 2107
  Retención honorarios y 2102 Honorarios por pagar. Emitidas → 1103 Clientes y 1112
  Impuestos por recuperar (debe) contra 4103 Ingresos por servicios.
- Honorarios no generan cotizaciones mensuales para el pagador: la cotización previsional
  del independiente se liquida en su declaración anual de renta con cargo a la retención
  `[VERIFICAR: Ley 21.133 y DL 3.500, arts. 89 y siguientes]`.

## 6. Finiquitos e indemnizaciones (solo lo contable y tributario)

El cálculo laboral (causal, base del art. 172 del Código del Trabajo con su tope de 90 UF
del último día del mes anterior al pago, según la Dirección del Trabajo; años computables,
feriado proporcional, formalidades y plazo de pago) es del skill `derecho-laboral-chile`.
Con el finiquito ya calculado:

- **Clasificar cada partida** antes de contabilizar:
  - Remuneraciones pendientes y horas extra: imponibles y tributables; van en la nómina
    del mes (`remuneraciones.py`).
  - Indemnización sustitutiva del aviso previo y por años de servicio legales: no
    imponibles; no constituyen renta dentro de los límites del art. 178 del Código del
    Trabajo y del art. 17 N°13 de la Ley sobre Impuesto a la Renta `[VERIFICAR: texto
    vigente de ambos artículos y tratamiento del exceso; según el SII, el tope de 90 UF
    sirve para distinguir la indemnización legal de la voluntaria]`.
  - Feriado legal y proporcional indemnizados `[VERIFICAR: carácter no imponible y
    tratamiento tributario, Dirección del Trabajo y SII]`.
  - Indemnizaciones voluntarias o pactadas: revisar el límite del art. 17 N°13 LIR antes
    de tratarlas como ingreso no renta.
- **Seguro de cesantía**: en despidos por necesidades de la empresa el aporte del empleador
  puede imputarse a la indemnización por años de servicio `[VERIFICAR: art. 13 de la Ley
  19.728 y certificado de la AFC]`. Pedir el certificado de saldo antes de cerrar.
- **Asiento**: 5215 Indemnizaciones (o 2202 si estaba provisionada) y 2112 por el feriado
  provisionado, contra 1102 Banco; las partidas tributables generan 2106. Respaldo:
  finiquito ratificado y comprobante de pago. Cotizaciones impagas afectan la validez del
  despido `[VERIFICAR: art. 162 del Código del Trabajo]`: revisar 2104 antes de firmar.
- **DJ 1887**: las rentas no gravadas pagadas al término de la relación laboral también se
  informan `[VERIFICAR: instrucciones vigentes del formulario 1887]`.

## 7. Cierre anual

1. `honorarios.py` sobre el año completo: `resumen_prestador.csv` contra la propuesta de
   DJ 1879 y la suma de los códigos 151 de los F29.
2. Suma anual de liquidaciones contra el LRE de los doce meses, los F29 (código 48) y la
   propuesta de DJ 1887.
3. Gratificación art. 50: revisar el tope anual con el ingreso mínimo vigente al 31 de
   diciembre y reliquidar si corresponde; art. 47: provisionar según la utilidad líquida
   `[VERIFICAR: arts. 47 a 49 del Código del Trabajo]`.
4. Provisión de vacaciones (2112) y, si está pactada, de indemnización (2202).
5. Cotizaciones declaradas y no pagadas: informar como contingencia (intereses, reajustes,
   multas, efectos en el despido).

## 8. Riesgos frecuentes

- Indicadores de otro mes (el script los rechaza) o UF de un día distinto del último del
  mes; tope imponible que no es un número entero de UF (en 2026 hay fuentes oficiales con
  90 y con 89,9 UF): usar siempre los Indicadores Previsionales de Previred del período.
- Tasa de mutual genérica en vez de la real del empleador (básica más adicional).
- Tipo de contrato equivocado: cambia quién paga el seguro de cesantía.
- Períodos desde agosto de 2028 sin cargar el tramo de la Ley 21.735 en
  `parametros/remuneraciones.json` (el script se detiene con `[VERIFICAR]`).
- Honorarios pagados por el líquido sin enterar la retención: 2107 queda impago y la
  DJ 1879 no calza.
- Honorarios con subordinación y dependencia: riesgo laboral y previsional que se informa
  al usuario (lo analiza `derecho-laboral-chile`).

## 9. Reservado a decisión del usuario

Declarar o pagar en Previred; cargar o rectificar el LRE en Mi DT; presentar o rectificar
F29, DJ 1887 y DJ 1879; pagar sueldos, honorarios o finiquitos; elegir la modalidad de
gratificación; calificar una indemnización como voluntaria; decidir "declarar y no pagar".
Claude prepara cifras, archivos y cuadros de control, y señala cada `[VERIFICAR]` abierto.
