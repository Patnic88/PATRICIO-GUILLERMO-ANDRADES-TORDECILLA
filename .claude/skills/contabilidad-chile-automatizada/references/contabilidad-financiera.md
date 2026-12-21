# Contabilidad financiera: diario, mayor, balance de 8 columnas, estados, cierre

Guía operativa para `scripts/libros_contables.py`. Lea antes `references/convenciones.md`.
Estado de las citas: lo marcado `[VERIFICAR: ...]` no se confirmó contra la fuente oficial
el 2026-12-20 y **no debe citarse en un informe o escrito sin abrir antes la norma**.

## 1. Qué hace el skill aquí y qué no

| Necesidad | Dónde se resuelve |
|---|---|
| Descargar RCV y PDF de DTE desde sii.cl | skill `descargar-sii-rcv` |
| Dashboard / informe PDF del cliente, cruce RCV contra F29 | skills `informes-financieros-sii`, `informe-cliente` |
| Asientos de remuneraciones desde el LRE de Mi DT | skill `asientos-remuneraciones-lre-dt` |
| Trámites y navegación en sii.cl (F22, F29, regímenes, término de giro) | skill `contador-experto-chile` |
| Registro de ingresos y egresos 14 D N° 8 (transparente) | skill `registro-propyme-transparente-notrasnoches`; libro de caja y base desde archivos: `scripts/propyme_transparente.py` |
| Asientos de centralización de compras/ventas, honorarios, remuneraciones calculadas | `scripts/rcv_centralizacion.py`, `honorarios.py`, `remuneraciones.py` |
| Conciliación bancaria | `scripts/conciliacion_bancaria.py` |
| **Validar el diario, mayor, balance de 8 columnas, estados, cierre/apertura, comparar** | **`scripts/libros_contables.py` (esta guía)** |

El script solo lee y calcula; firmar, entregar, declarar o destinar el resultado es del usuario.

## 2. Obligación de llevar contabilidad (marco legal)

- **Código de Comercio, arts. 25 y siguientes.** El art. 25 obliga a todo comerciante a
  llevar para su contabilidad y correspondencia: libro diario, libro mayor o de cuentas
  corrientes, libro de balances y libro copiador de cartas. El art. 44 ordena conservar los
  libros hasta que termine de todo punto la liquidación de los negocios. Ambos vistos el
  2026-12-20 solo en transcripciones del Código, no en LeyChile.
  `[VERIFICAR: texto vigente de los arts. 25 y 44 y contenido de los arts. 26 a 43 (forma
  de los asientos, prohibiciones de alterar, valor probatorio) en bcn.cl/leychile]`
- **Código Tributario (DL 830, LeyChile idNorma 6374), art. 16.** Confirmado en textos
  publicados en sii.cl: los
  balances deben comprender doce meses, salvo término de giro, primer ejercicio o cambio de
  fecha autorizado, y **practicarse al 31 de diciembre**; el Director Regional puede
  autorizar en casos particulares el balance al 30 de junio. `[VERIFICAR: incisos del
  art. 16 sobre sistemas contables y autorización para cambiarlos, en LeyChile]`
- **Art. 17.** Quien deba acreditar renta efectiva lo hace mediante contabilidad fidedigna,
  salvo norma en contrario. Los libros y la documentación de respaldo se conservan
  **mientras esté pendiente el plazo que tiene el SII para revisar las declaraciones**
  (confirmado en pronunciamientos publicados en sii.cl). El Director Regional puede
  autorizar la sustitución de los libros y registros auxiliares por hojas sueltas o por
  aplicaciones informáticas o sistemas tecnológicos (confirmado en sii.cl).
  `[VERIFICAR: demás incisos del art. 17 (libros auxiliares que puede exigir el SII) y
  arts. 18 (moneda de la contabilidad) y 21 (carga de probar con documentos y libros la
  verdad de las declaraciones), en LeyChile]`
- **Plazo de conservación.** Depende del art. 200 del Código Tributario: revisión dentro de
  tres años desde la expiración del plazo de pago, ampliable a seis años para impuestos
  sujetos a declaración cuando no se presentó o la presentada fuere maliciosamente falsa.
  `[VERIFICAR: texto vigente del art. 200 y sus aumentos de plazo en LeyChile, y si la Ley
  21.713 de 2024 lo modificó; en parametros/contabilidad.json ambos plazos están como
  por_verificar]`. Criterio prudente: no eliminar libros ni respaldos sin instrucción del
  usuario; los que sustentan pérdidas, remanentes o activos vigentes se conservan mientras
  produzcan efectos.
- **Sanciones.** Art. 97 N° 7 del Código Tributario: no llevar la contabilidad o los libros
  auxiliares exigidos, o llevarlos atrasados o en forma distinta a la ordenada, se sanciona
  con multa de 1 UTM a 1 UTA si no se regulariza en el plazo que fije el SII (visto en
  textos publicados en sii.cl). `[VERIFICAR: texto vigente del art. 97 N° 7 (incluido el
  plazo mínimo para regularizar) y del N° 16 (pérdida o inutilización de libros: aviso y
  reconstitución) en LeyChile; la Ley 21.713 de 2024 modificó otros números del art. 97 y
  elevó sanciones: confirmar en sii.cl que el N° 7 no cambió]`
- **Timbraje, hojas sueltas y contabilidad electrónica.** El reemplazo de libros
  empastados por hojas sueltas computacionales se solicita al SII. La contabilidad
  electrónica (libros en formato digital fijado por el SII, que reemplazan a los legales
  para el contribuyente autorizado) se rige por la Res. Ex. SII N° 150 de 29-12-2005,
  modificada por la Res. Ex. N° 86 de 07-09-2017 (confirmado en sii.cl).
  `[VERIFICAR: norma vigente sobre timbraje de hojas sueltas, libros hoy admitidos en
  contabilidad electrónica y si el cliente está autorizado; fuente: sii.cl]`. El skill
  `contador-experto-chile` cubre la navegación del trámite.

### Contabilidad completa y simplificada

- Contabilidad completa: diario, mayor, inventarios y balances, más los auxiliares que
  exija la ley o el SII (compras y ventas hoy sustituido por el RCV, remuneraciones, etc.).
  `[VERIFICAR: enumeración de libros de la contabilidad completa y casos de contabilidad
  simplificada o de exención en el art. 68 de la Ley sobre Impuesto a la Renta, LeyChile]`
- Régimen Pro Pyme general (art. 14 D N° 3 LIR): según sii.cl, estas empresas **no aplican
  corrección monetaria** y deprecian instantáneamente el activo fijo (preguntas frecuentes
  del SII, consultadas el 2026-12-20). `[VERIFICAR: determinación del resultado tributario
  cuando se lleva contabilidad completa, opción de contabilidad simplificada y registros
  exigidos, en el art. 14 letra D LIR y en references/renta-regimenes-dj.md]`
- Régimen transparente (14 D N° 8): tributa sobre el registro de ingresos y egresos (skill
  `registro-propyme-transparente-notrasnoches`); un balance interno hecho con este script
  sirve igual para bancos y dueños. `[VERIFICAR: liberación de llevar contabilidad completa
  y confeccionar balances, en el art. 14 D N° 8 LIR y la Res. Ex. SII N° 14 de 2021]`

## 3. Marco normativo contable

- Normas profesionales del Colegio de Contadores de Chile A.G.: NIIF plenas para entidades
  con obligación pública de rendir cuentas y NIIF para las PYMES para las demás.
  `[VERIFICAR: boletines técnicos de adopción, vigencias y versión vigente de la NIIF para
  las PYMES, en el Colegio de Contadores de Chile y, para fiscalizadas, en la CMF]`
- Lo financiero y lo tributario se llevan separados. Diferencias habituales que deben
  quedar documentadas (y que el script **no** calcula):

| Materia | Criterio financiero (NIIF / NIIF PYMES) | Criterio tributario (LIR) |
|---|---|---|
| Depreciación | Vida útil económica y valor residual | Vida útil fijada por el SII; acelerada o instantánea según régimen |
| Corrección monetaria | No se aplica (economía no hiperinflacionaria) | Art. 41 LIR en régimen general; Pro Pyme liberado |
| Provisiones (vacaciones, incobrables, IAS) | Se reconocen al devengarse | En general se aceptan al pago o castigo efectivo |
| Existencias | Costo o valor neto realizable, el menor | Costo según LIR |
| Ingresos y gastos Pro Pyme | Devengado | Percibido / pagado, con excepciones |
| Impuestos diferidos | Se reconocen | No existen |

  `[VERIFICAR: cada fila contra el art. 31 (gastos), 30 (costo), 41 (corrección monetaria)
  y 14 D LIR antes de usarla en un informe]`. La conciliación entre resultado financiero y
  renta líquida imponible corresponde a `references/renta-regimenes-dj.md`.

## 4. Insumos que pedir

1. Libro diario del período en CSV (`fecha;comprobante;cuenta;glosa;debe;haber`; admite
   `nombre_cuenta`, `rut`, `documento`, `centro_costo`). Ejemplo:
   `assets/ejemplos/libro_diario_ejemplo.csv`. Si el cliente usa otro sistema, exportar el
   diario; el lector tolera `;`/`,`/tab, Windows-1252, encabezados con tildes (`Débito`,
   `Crédito`, `N° Comprobante`, `Código Cuenta`), montos `$ 1.234.567`, filas de totales y
   fecha solo en la primera línea del comprobante.
2. Plan de cuentas del cliente (`codigo;nombre;tipo;naturaleza`) si no usa el del skill
   (`--plan`). Si sus códigos no siguen los prefijos 11/12/13/21/22/3 y 41/42/51/52/53/54,
   copie `parametros/contabilidad.json` a una carpeta del cliente, ajuste el bloque
   `configuracion` y pase `--parametros-dir`.
3. Asiento de apertura (saldos del balance anterior) dentro del diario del ejercicio.
4. Razón social y RUT para el encabezado de los estados.

## 5. Flujo mensual automatizado

Desde la carpeta del skill; `D=carpeta/del/cliente/2026-11`.

```bash
# 1. Asientos automáticos del mes (ver --help de cada script). Cada uno deja un CSV en
#    formato de diario; copie o reúna esos archivos en $D/asientos/:
#    rcv_centralizacion.py -> libro_diario_centralizacion.csv
#    remuneraciones.py     -> asiento_remuneraciones.csv (o el skill asientos-remuneraciones-lre-dt)
#    honorarios.py         -> asiento_honorarios.csv
#    activo_fijo.py        -> asiento_depreciacion.csv o asiento_cierre.csv (al cierre)
#    conciliacion_bancaria.py -> asientos_propuestos.csv (solo los que el usuario acepte)
# 2. Validar el diario acumulado del año junto con los asientos generados
python3 scripts/libros_contables.py validar $D/diario.csv $D/asientos/*.csv --ejercicio 2026 --salida $D/out
# 3. Mayor del mes (con saldo anterior) y balance acumulado
python3 scripts/libros_contables.py mayor   $D/diario.csv $D/asientos/*.csv --desde 2026-11-01 --hasta 2026-11-30 --salida $D/out
python3 scripts/libros_contables.py balance $D/diario.csv $D/asientos/*.csv --hasta 2026-11-30 --salida $D/out
# 4. Estados y comparación con el mes anterior
python3 scripts/libros_contables.py estados $D/diario.csv $D/asientos/*.csv --hasta 2026-11-30 --empresa "Cliente SpA" --rut 76123456-0 --salida $D/out
python3 scripts/libros_contables.py comparar carpeta/2026-10/out/balance_8_columnas.csv $D/out/balance_8_columnas.csv --umbral-pct 20 --umbral-monto 500000 --salida $D/out
```

El saldo anterior, el balance y los estados salen de **todos** los registros entregados:
pase el diario acumulado del ejercicio (con su apertura), no solo el mes. El script no
detecta un asiento cargado dos veces: no mezcle la centralización con el mismo movimiento
digitado a mano. Si la numeración de comprobantes se reinicia dentro de un mismo archivo
(por mes o por tipo), los comprobantes homónimos se funden y solo queda la observación
`fechas_distintas`: antepóngales una serie (`2026-11/15`) antes de validar.

### Cómo leer cada resultado

- **Código de salida**: `0` cuadrado; `1` terminó pero hay descuadres o partidas sin
  resolver (no entregar); `2` el archivo no se pudo interpretar (corregir el insumo).
- **validar** → `errores_por_tipo`: `comprobante_descuadrado`, `debe_y_haber`,
  `linea_en_cero`, `monto_negativo`, `cuenta_inexistente`, `fuera_de_ejercicio`,
  `comprobante_una_linea`, `fecha_invalida`, `monto_invalido`, `cuenta_vacia`,
  `comprobante_vacio` (estos cuatro últimos detienen los demás subcomandos con código 2,
  igual que un diario sin líneas). `observaciones` (no bloquean,
  salvo `--estricto`): `salto_correlativo`, `orden_cronologico`, `comprobante_no_contiguo`,
  `fechas_distintas`. El detalle fila a fila queda en `validacion_diario.csv`.
  Un salto de correlativo puede ser un comprobante anulado: pedir explicación, no renumerar.
- **mayor** → `libro_mayor.csv` (saldo acumulado y `tipo_saldo`); con `--desde` agrega la
  fila "Saldo anterior". Cuadratura: mayor = diario, debe = haber, saldo final = saldo
  inicial + movimientos.
- **balance** → `balance_8_columnas.csv` con filas SUMAS, UTILIDAD/PÉRDIDA DEL EJERCICIO y
  SUMAS IGUALES. `cuadratura` informa las cuatro igualdades: (1) débitos = créditos;
  (2) saldos deudores = acreedores; (3) activo − pasivo = ganancia − pérdida; (4) sumas
  iguales tras la fila de resultado. La utilidad se suma a pasivo y a pérdida; la pérdida,
  a activo y a ganancia. Con `--desde` solo hay movimientos del rango (sirve para revisar
  un mes, no como balance de saldos).
- **estados** → `estado_resultados.csv`, `balance_clasificado.csv`,
  `estados_financieros.html` (imprimible a PDF desde el navegador). El estado de resultados
  cubre `--desde/--hasta`; el balance acumula todo hasta `--hasta` e incluye en patrimonio
  el resultado de las cuentas sin cerrar. Indicadores con `valor: null` traen el `motivo`
  (no se calculan con denominador cero o negativo). `saldos_contrarios_a_su_naturaleza`
  lista, por ejemplo, un banco acreedor (sobregiro: reclasificar a pasivo) o un cliente
  acreedor (anticipo).
- **comparar** → `variaciones_balance.csv` y `variaciones_sobre_umbral` (saldo neto: deudor
  positivo, acreedor negativo; `situacion`: nueva, desaparece, cambia_de_signo, varia).
  Los umbrales son criterio de revisión, no norma: ajústelos al tamaño del cliente.

## 6. Asientos tipo (códigos del plan del skill)

| Operación | Debe | Haber |
|---|---|---|
| Venta afecta a crédito | 1103 Clientes | 4101 Ventas afectas; 2105 IVA débito fiscal |
| Nota de crédito emitida | 4101 Ventas; 2105 IVA débito | 1103 Clientes |
| Compra de mercaderías | 1106 Existencias (o 5102 Compras); 1107 IVA crédito | 2101 Proveedores |
| Costo de la venta | 5101 Costo de ventas | 1106 Existencias |
| Centralización de remuneraciones | 5201 Remuneraciones; 5202 Leyes sociales | 2103, 2104, 2106, 1111 |
| Boleta de honorarios recibida | 5203 Honorarios | 2107 Retención honorarios; 2102 Honorarios por pagar |
| Pago de F29 con IVA a pagar | 2105 IVA débito; 2108 PPM por pagar; retenciones | 1107 IVA crédito; 1102 Banco |
| PPM del mes | 1108 PPM por recuperar | 2108 PPM por pagar |
| Depreciación | 5207 Depreciación del ejercicio | 1290 Depreciación acumulada |
| Provisión de vacaciones | 5201 Remuneraciones | 2112 Provisión vacaciones |
| Provisión impuesto renta | 5401 Impuesto a la renta | 2113 Impuesto a la renta por pagar |

Las notas de crédito y anulaciones se registran como reverso (cuenta contraria), nunca con
montos negativos: el validador los marca como `monto_negativo`. Las tasas y los montos de
cada asiento salen de los scripts de su área, no de esta tabla.

## 7. Cierre anual

Orden de trabajo (cada ajuste es un comprobante en el diario, con respaldo):

1. Conciliaciones bancarias al 31-12 y análisis de cuentas (clientes, proveedores,
   anticipos, cuentas puente en cero).
2. IVA: saldos de 1107, 1109 y 2105 contra el F29 de diciembre; PPM (1108) contra los F29
   del año; retenciones contra F29 y declaraciones juradas.
3. Remuneraciones: 2103 y 2104 contra liquidaciones y Previred de diciembre; provisión de
   vacaciones si la política contable la contempla.
4. Inventario físico y ajuste de existencias / costo de ventas.
5. Depreciación del ejercicio según el cuadro de activo fijo (parámetros en
   `parametros/activo_fijo.json`; financiera y tributaria por separado).
6. Corrección monetaria solo si el régimen la exige (régimen general, art. 41 LIR); los
   factores se toman de la publicación del SII para el ejercicio, nunca de memoria.
7. Provisión de impuesto a la renta con la base y tasa determinadas según
   `references/renta-regimenes-dj.md`.
8. Balance de 8 columnas definitivo, estados y comparación con el ejercicio anterior.
9. Asientos de cierre y apertura:

```bash
python3 scripts/libros_contables.py cierre $D/diario_2026.csv $D/asientos_*.csv --ejercicio 2026 --salida $D/cierre
```

   Genera `asiento_cierre.csv` (salda cada cuenta de resultado contra 3106 Resultado del
   ejercicio, fechado al cierre) y `asiento_apertura.csv` (saldos de activo, pasivo y
   patrimonio al día siguiente), ambos en formato de diario. Con `--traspasar-resultado` la
   apertura lleva el resultado a 3103 Utilidades acumuladas o 3104 Pérdidas acumuladas; sin
   la opción queda en 3106 y el script lo advierte, porque el destino del resultado lo
   deciden los dueños. Para término de giro o ejercicio con fecha distinta use
   `--fecha-cierre` y `--desde`. Con `--ejercicio` solo entran los movimientos del año:
   si el diario trae años anteriores sin asiento de apertura, el script lo advierte y los
   saldos previos no pasan a la apertura.
   - El balance de 8 columnas que se entrega o se transcribe al libro de balances se emite
     **sin** el asiento de cierre (con él, pérdidas y ganancias quedan en cero).
   - Comprobación: `balance diario.csv asiento_cierre.csv` debe dar resultado 0, y
     `validar asiento_apertura.csv --ejercicio <año siguiente>` debe salir en 0.
   - `asiento_apertura.csv` es el primer comprobante del diario del año siguiente.

## 8. Controles de calidad antes de entregar o firmar un balance

Automáticos (deben estar todos en verde; adjuntar los JSON al papel de trabajo):

- [ ] `validar` con código 0 sobre **todos** los diarios usados y `--ejercicio` correcto.
- [ ] `balance`: las cuatro igualdades en `true`, `cuentas_sin_plan` vacío.
- [ ] `estados`: `activo_igual_pasivo_mas_patrimonio` en `true`; resultado igual al del
      balance de 8 columnas.
- [ ] `saldos_contrarios_a_su_naturaleza` vacío o explicado por escrito.
- [ ] `comparar` contra el período anterior: cada variación sobre umbral tiene explicación.
- [ ] Ninguna advertencia `[VERIFICAR: ...]` pendiente en los JSON.

De criterio profesional (el script no los resuelve):

- [ ] Saldos iniciales = saldos finales del balance anterior firmado o declarado.
- [ ] Banco = conciliación bancaria; caja con arqueo y nunca negativa (mayor de 1101).
- [ ] Clientes y proveedores analizados por RUT y antigüedad.
- [ ] 1107/1109/2105, 1108/2108, 2106, 2107 cuadrados con F29 y declaraciones juradas.
- [ ] 2103/2104 cuadrados con el libro de remuneraciones y Previred.
- [ ] Activo fijo = cuadro de activo fijo; depreciación acumulada no supera el costo.
- [ ] Capital y movimientos patrimoniales conforme a escrituras y registros tributarios.
- [ ] Ingresos coherentes con el RCV de ventas; gastos con respaldo y relación con el giro.
- [ ] Resultado financiero conciliado con la base tributaria del régimen del cliente.
- [ ] Hechos posteriores y contingencias (juicios, garantías, multas) evaluados.
- [ ] Razón social, RUT, período, moneda y firmantes (representante y contador) correctos.

Reservado al usuario: firmar, timbrar o cargar libros en el SII, entregar el balance a
terceros, declarar y pagar. Claude prepara, cuadra y deja a la vista lo pendiente.
