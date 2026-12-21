# Cierre mensual y cierre anual: checklist operativo

Guía para `scripts/cierre_mensual.py`, que encadena los demás scripts del skill sobre la
carpeta de un cliente. Estructura de carpetas, `cliente.json` y nombres de archivo:
`assets/estructura_carpeta_cliente.md`. Ejemplo completo: `assets/ejemplos/cliente_demo/`.

Este documento no fija plazos ni tasas: los vencimientos salen de
`calendario_obligaciones.py` y las normas están en la referencia de cada área. En Windows
el intérprete es `python`; en macOS y Linux, `python3`.

## 1. Comandos

```bash
# Un cliente
python3 scripts/cierre_mensual.py --cliente CARTERA/cliente_uno --periodo 2026-11
# Toda la cartera, con tablero resumen
python3 scripts/cierre_mensual.py --cartera CARTERA --periodo 2026-11
# Crear la carpeta del período y un cliente.json de plantilla (no pisa nada)
python3 scripts/cierre_mensual.py --cliente CARTERA/cliente_nuevo --periodo 2027-01 --iniciar
```

Salida: `CLIENTE/AAAA-MM/salidas/` con `informe_cierre.md`, `informe_cierre.html`,
`estado_cierre.json`, `diario_AAAA-MM.csv` y una subcarpeta por script. Con `--cartera`:
`CARTERA/_tablero/AAAA-MM/tablero_cierre.csv` y `.html`.

| Código | Significa | Qué hacer |
|---|---|---|
| 0 | `cuadrado`: todos los pasos ejecutados cuadran y no faltan insumos esperados | Revisar sección 8 del informe (decisiones) y los `[VERIFICAR]` |
| 1 | `con_observaciones`, `con_errores` o `sin_insumos` | Leer la sección 1 del informe: dice qué paso y por qué |
| 2 | Carpeta inexistente, `cliente.json` inválido, período mal escrito | Corregir y repetir |

Propiedades que se pueden dar por ciertas (están probadas en `tests/`):

- **Idempotente**: repetir la corrida regenera `salidas/` sin duplicar asientos.
- **No toca los insumos** ni nada fuera de `salidas/` del período.
- **Un paso que falla no detiene a los demás**: queda informado con su mensaje.
- **No mezcla clientes**: cada cliente se procesa solo con su carpeta; el tablero avisa si
  dos carpetas tienen el mismo RUT.
- **No decide**: los asientos propuestos por la conciliación no entran al diario; el F29 es
  un borrador; nada se declara, paga ni envía.

## 2. Checklist del cierre mensual

Marcar cada punto por cliente. "Script" indica el paso de `cierre_mensual.py` que lo cubre.

### A. Antes de correr: reunir insumos

- [ ] RCV de compras y de ventas del mes en `insumos/` (skill `descargar-sii-rcv`; el
      login en sii.cl lo hace el usuario). Referencia: `iva-f29-dte.md`.
- [ ] Cartola bancaria del mes completo en CSV. Referencia: `conciliacion-bancaria.md`.
- [ ] Nómina del mes (`trabajadores.csv`) e `indicadores.json` con los valores del período
      tomados de Previred y sii.cl, con la fuente anotada. Referencia:
      `remuneraciones-prevision-honorarios.md`.
- [ ] Informe de boletas de honorarios recibidas (y emitidas, si el cliente las emite).
- [ ] Altas y bajas de activo fijo anotadas en `activos.csv`. Referencia:
      `activo-fijo-correccion-monetaria.md`.
- [ ] Diario manual del mes: pagos, cobros, préstamos, retiros, ajustes.
- [ ] `periodo.json`: remanente de crédito fiscal anterior reajustado; boletas y
      comprobantes de pago electrónico si no vienen en el detalle del RCV; factor de
      proporcionalidad si hay IVA de uso común.

### B. Correr y leer el informe

- [ ] Ejecutar `cierre_mensual.py`. Abrir `informe_cierre.html`.
- [ ] Sección 1: ningún paso en `error` o `falló`. Un paso "no aplica / sin insumo" es
      correcto solo si el cliente realmente no tiene esa operación.
- [ ] Sección 2: no hay insumos esperados faltantes.
- [ ] Sección 3: todos los controles en "sí" y balance acumulado cuadrado.

### C. IVA y F29 (paso `rcv`)

- [ ] `rcv/anomalias.csv` sin filas de gravedad error; revisar los avisos.
- [ ] Borrador de F29 (sección 4) contrastado línea a línea con la propuesta del SII.
      Diferencias: resolver con `iva-f29-dte.md`, sección "Cuadrar contra la propuesta".
- [ ] Impuesto único y retención de honorarios del borrador iguales a los de sus pasos.
- [ ] PPM: el cierre no lo calcula. Determinarlo con la tasa del cliente
      (`renta-regimenes-dj.md`, sección PPM) y agregarlo antes de declarar.
- [ ] Cliente 14 D N° 8: el registro de ingresos y egresos se lleva con el skill
      `registro-propyme-transparente-notrasnoches`; las cifras de control (libro de caja y
      base por mes) salen de `scripts/propyme_transparente.py`, que el cierre no ejecuta
      (`regimen-transparente-14d8.md`).

### D. Remuneraciones y honorarios (pasos `remuneraciones`, `honorarios`)

- [ ] `remuneraciones/control_previred_lre.csv` contra la planilla de Previred y el LRE.
      Si la nómina se centraliza desde el LRE con el skill `asientos-remuneraciones-lre-dt`,
      poner `asientos_automaticos.remuneraciones = false` y traer ese asiento en el diario
      manual, para no duplicar.
- [ ] Boletas sin retención o anuladas: revisar las advertencias del paso.

### E. Libros (pasos `diario`, `validar`, `mayor`, `balance`, `estados`)

- [ ] `libros/validacion_diario.csv` sin errores.
- [ ] Sin advertencia de "períodos anteriores sin cierre" ni de "sin saldos iniciales".
- [ ] Mayor del mes: cuentas puente en cero (remuneraciones por pagar, honorarios por
      pagar si se pagaron), caja nunca acreedora, saldos contrarios a su naturaleza
      explicados. Referencia: `contabilidad-financiera.md`, secciones 5 y 8.
- [ ] Comparar con el mes anterior:
      `libros_contables.py comparar <mes anterior>/salidas/libros/balance_8_columnas.csv <mes>/salidas/libros/balance_8_columnas.csv --salida <carpeta de trabajo>`.

### F. Banco (paso `conciliacion`)

- [ ] Diferencia no explicada = 0.
- [ ] Partidas "en cartola y no en el libro": el usuario decide cuáles se contabilizan. Las
      aceptadas se copian de `conciliacion/asientos_propuestos.csv` al diario manual (del
      mes si aún no se entrega, o del mes siguiente) y se vuelve a correr.
- [ ] Partidas "en el libro y no en cartola": cheques y depósitos en tránsito con
      antigüedad razonable; lo antiguo se investiga.

### G. Cierre del mes

- [ ] Todos los `[VERIFICAR]` de la sección 6 resueltos o anotados como pendiente conocido.
- [ ] Una vez que el usuario declaró y pagó: contabilizar en el diario manual del mes
      siguiente la liquidación de IVA, el pago del F29 y de Previred.
- [ ] Guardar junto a `salidas/` (no dentro) los comprobantes de declaración y pago.
- [ ] Si se corrigió un mes ya cerrado, volver a correr los meses posteriores en orden.

## 3. Cómo leer `estado_cierre.json`

| Clave | Contenido |
|---|---|
| `estado`, `ok` | Resultado global (`ok` solo si `cuadrado`). |
| `pasos[]` | `paso`, `estado` (`ok`, `con_observaciones`, `error`, `fallo`, `omitido`), `codigo_salida`, `mensaje`, `cuadraturas[]`. |
| `insumos`, `insumos_esperados_faltantes` | Archivo usado por insumo (ruta relativa al cliente) o `null`. |
| `diario` | Archivo, líneas y líneas por origen. |
| `f29` | `lineas[]` (sección, código, concepto, monto), `iva_determinado`, `iva_a_pagar_borrador`, `remanente_periodo_siguiente`, `impuesto_unico`, `retencion_honorarios`, `total_borrador_sin_ppm`. |
| `balance` | `cuadra`, `sumas` de las ocho columnas, `resultado_acumulado`, totales del balance clasificado. |
| `conciliacion`, `partidas_conciliacion_pendientes` | Saldos, diferencia, cuadro y detalle de pendientes. |
| `previred.total_a_pagar` | Total de cotizaciones calculado para contrastar con la planilla. |
| `verificar[]`, `advertencias[]`, `decisiones_usuario[]` | Lo que requiere revisión o decisión. |

## 4. Problemas frecuentes

| Síntoma | Causa y solución |
|---|---|
| Paso `diario` en error por comprobante repetido | El diario manual trae un `CV-`, `CC-`, `REM-`, `HON-` o `DEP-` del período. Quitarlo o desactivar ese asiento automático. |
| Conciliación no cuadra el primer mes | Falta `apertura_AAAA.csv` con el saldo inicial del banco, o hay pendientes de antes de empezar: conciliar ese mes con `conciliacion_bancaria.py` y sus opciones de saldo inicial. |
| "Hay N archivos que calzan" | Dos archivos del mismo insumo en `insumos/`. Dejar uno. |
| Cartola que el script no entiende | Crear `mapa_banco.json` en la carpeta del cliente (`conciliacion-bancaria.md`, sección 2). |
| Remanente marcado `[VERIFICAR]` | Informar `remanente_anterior` reajustado en `periodo.json`. |
| `No se pudo regenerar salidas` | Un archivo de `salidas/` está abierto en Excel. Cerrarlo. |
| Balance correcto pero resultado extraño | Revisar `diario.por_origen`: un área con asiento automático desactivado y sin asiento manual, o al revés (duplicado). |

## 5. Cierre anual

El cierre anual parte de doce cierres mensuales cuadrados. Orden de trabajo:

1. **Diciembre cerrado** con `cierre_mensual.py` y checklist de la sección 2 completo.
2. **Análisis de cuentas** al 31 de diciembre (clientes, proveedores, anticipos, cuentas
   puente) y conciliación bancaria de diciembre sin diferencia.
   `contabilidad-financiera.md`, sección 7.
3. **Cuadratura de impuestos del año**: saldos de IVA, PPM y retenciones contra los doce
   F29 (suma de los `estado_cierre.json` contra lo declarado). `iva-f29-dte.md`,
   `renta-regimenes-dj.md` sección 7.
4. **Remuneraciones y honorarios anuales**: `honorarios.py` sobre el año completo y suma de
   liquidaciones contra LRE y F29. `remuneraciones-prevision-honorarios.md`, sección 7.
5. **Activo fijo**: `activo_fijo.py --corte AAAA-12-31` con `--regimen` y, si el régimen
   lo exige, `--ipc` o `--factores` del ejercicio (nunca de memoria).
   `activo-fijo-correccion-monetaria.md`. El asiento de cierre que genera va al diario
   manual de diciembre; revisar que no duplique las depreciaciones mensuales `DEP-`.
6. **Ajustes de cierre** en el diario manual de diciembre: inventario, provisiones,
   corrección monetaria si corresponde, provisión de impuesto a la renta. Volver a correr
   `cierre_mensual.py` de diciembre.
7. **Balance definitivo y estados** (los de `salidas/libros/` de diciembre) y comparación
   con el ejercicio anterior (`libros_contables.py comparar`).
8. **Asientos de cierre y apertura**:
   `libros_contables.py cierre CLIENTE/apertura_AAAA.csv CLIENTE/AAAA-*/salidas/diario_AAAA-*.csv --ejercicio AAAA --salida <carpeta de trabajo>`.
   Copiar `asiento_apertura.csv` como `CLIENTE/apertura_<AAAA+1>.csv`. El destino del
   resultado (`--traspasar-resultado`) lo deciden los dueños.
9. **Base imponible, capital propio, registros, declaraciones juradas y F22**:
   `renta-regimenes-dj.md`, sección 4. Fechas: `calendario_obligaciones.py`. Trámite en
   sii.cl: skill `contador-experto-chile`. Informe al cliente: skills
   `informes-financieros-sii` e `informe-cliente`.
10. **Controles antes de entregar o firmar**: `contabilidad-financiera.md`, sección 8.

## 6. Reservado a decisión del usuario

Declarar y pagar el F29 y el F22, presentar declaraciones juradas, pagar Previred, cargar
el LRE, aceptar asientos propuestos, definir el destino del resultado, firmar balances y
enviar cualquier documento al cliente o a terceros. El cierre deja todo preparado, cuadrado
y con lo pendiente a la vista; no ejecuta ninguna de esas acciones.
