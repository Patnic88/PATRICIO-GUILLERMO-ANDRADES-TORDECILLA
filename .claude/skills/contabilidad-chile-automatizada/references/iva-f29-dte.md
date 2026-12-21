# IVA mensual, RCV, DTE y Formulario 29

Guía operativa para cerrar el IVA de un cliente de punta a punta. El resultado es siempre un
**borrador** cuadrado para que el usuario decida: Claude no declara, no paga ni envía nada.

Estado de las citas: lo que no lleva marcador se confirmó el 2026-12-20, en dos pasadas
independientes, en extractos de búsqueda de sii.cl o bcn.cl (no se abrieron los textos completos;
el entorno bloquea el acceso directo). Lo que lleva `[VERIFICAR: ...]` no se pudo confirmar y debe
revisarse en la fuente indicada antes de afirmarlo ante un cliente o usarlo en un escrito.

## 1. Qué hace este skill y qué hacen los otros

| Necesidad | Dónde se resuelve |
|---|---|
| Bajar el RCV (CSV) y los PDF de los DTE desde sii.cl | skill `descargar-sii-rcv` |
| Centralizar el RCV, determinar el IVA, borrador de F29, asientos, anomalías | **`scripts/rcv_centralizacion.py`** (esta guía) |
| Cruce RCV contra F29 ya declarados, dashboard e informe PDF | skills `informes-financieros-sii` e `informe-cliente` |
| Navegar sii.cl para declarar, rectificar, pagar, cambiar de régimen | skill `contador-experto-chile`, solo con instrucción expresa |
| Remuneraciones (impuesto único, cotizaciones) que también van al F29 | skill `asientos-remuneraciones-lre-dt` |
| Registro de ingresos y egresos del régimen transparente | skill `registro-propyme-transparente-notrasnoches` |

## 2. Flujo mensual

1. **Insumos.** RUT del cliente, período `AAAA-MM`, y desde el F29 del mes anterior el remanente
   de crédito fiscal. Preguntar además: ¿hay ventas con boleta o con tarjeta?, ¿hay ventas exentas
   junto con afectas (proporcionalidad)?, ¿hay facturas de compra o cambio de sujeto?
2. **Descargar** el RCV con `descargar-sii-rcv`. Entrega `base/RUT/AAAA-MM/rcv/rcv_compra_AAAA-MM.csv`
   y `rcv_venta_AAAA-MM.csv`. Antes de descargar conviene que el cliente haya caracterizado sus
   compras en el Registro de Compras (del giro, supermercados, activo fijo, uso común, sin derecho
   a crédito): el script respeta esa caracterización, no la corrige.
3. **Centralizar** con el script (sección 3).
4. **Revisar anomalías** (`anomalias.csv`) y resolver las de gravedad `error` con el cliente.
5. **Cuadrar contra la propuesta de F29 del SII** (sección 5), línea por línea.
6. **Entregar** al usuario: borrador, diferencias explicadas, asientos y lista de pendientes.
7. **Decisión del usuario**: declarar, pagar, postergar o rectificar. Solo con instrucción expresa
   se pasa a `contador-experto-chile`.

## 3. El script

```bash
python scripts/rcv_centralizacion.py --periodo 2026-11 \
    --ventas  base/RUT/2026-11/rcv/rcv_venta_2026-11.csv \
    --compras base/RUT/2026-11/rcv/rcv_compra_2026-11.csv \
    --remanente-anterior 0 --salida salida/RUT/2026-11
```

Argumentos: `--periodo` y `--salida` obligatorios; `--ventas` y `--compras`, al menos uno.
Opcionales: `--remanente-anterior` (pesos, ya reajustado), `--factor-proporcionalidad` (0 a 1;
obligatorio si hay IVA de uso común), `--boletas-bruto` y `--vouchers-bruto` (totales con IVA),
`--cuenta-compras`, `--cuenta-ventas`, `--cuenta-clientes`, `--cuenta-proveedores`,
`--cuenta-activo-fijo`, `--cuenta-caja`, `--plan`, `--tolerancia`. Prueba rápida con
`assets/ejemplos/rcv_ventas_ejemplo.csv` y `rcv_compras_ejemplo.csv`.

Salidas en `--salida`:

| Archivo | Contenido |
|---|---|
| `resultado_rcv.json` | `ok`, `determinacion`, `cuadraturas`, conteo de anomalías, `liquidaciones_factura_excluidas`, `advertencias`, `archivos` |
| `resumen_por_tipo.csv` | Cantidad y montos con signo por registro y tipo de documento |
| `resumen_f29.csv` | Borrador de F29: concepto, código de cantidad, código de monto, valor (las notas de crédito van en positivo y restan, como en el formulario) |
| `libro_diario_centralizacion.csv` | Comprobantes `CV-AAAA-MM` (ventas) y `CC-AAAA-MM` (compras) |
| `anomalias.csv` | Documentos por revisar, con gravedad `error` o `aviso` |

Códigos de salida: `0` cuadrado y sin anomalías graves; `1` hay anomalías `error` o un control
descuadrado (el borrador se genera igual, pero no está listo); `2` error de uso o de datos
(archivo inexistente o vacío sin encabezado, falta una columna obligatoria, período mal escrito,
cuenta inexistente en el plan). Un CSV con encabezado y sin filas es un período sin movimiento:
sale `0` con advertencia.

Cómo lee el script cada documento:

- **Signo**: las notas de crédito restan (aunque vengan negativas); las de débito suman. Un tipo
  de documento que no está en `parametros/iva.json` se excluye y se informa.
- **Débito fiscal** = IVA de facturas y notas de débito, menos notas de crédito, menos el IVA
  retenido por el comprador en facturas de compra, más boletas y comprobantes de pago.
- **Crédito del mes** = columna "Monto IVA Recuperable" (incluye el IVA de activo fijo) más la
  parte aprovechable del IVA de uso común. El "IVA No Recuperable" va a gasto (cuenta 5209).
- **Facturas de compra (tipo 46)**: el total del documento viene rebajado del IVA retenido
  (formato DTE del SII); el script acepta el total rebajado o sin rebajar. Si "IVA No Retenido"
  viene vacío asume retención total y lo advierte. La retención se abona a 2114 y se suma al IVA
  a pagar sin compensarla con el remanente.
- **Resultado** = débitos − (crédito del mes + remanente anterior): si es positivo, IVA
  determinado; si es negativo, remanente para el mes siguiente.
- **Asientos**: ventas con cargo a Clientes (y Caja por boletas) y abono a ventas e IVA débito;
  compras con cargo a compras, activo fijo, IVA crédito e IVA no recuperable y abono a
  Proveedores. Otros impuestos recargados: en compras quedan en la cuenta de compras; en ventas, en 2114.

Limitaciones que hay que decir al usuario:

- El CSV de **detalle** de ventas normalmente no trae boletas ni comprobantes de pago
  electrónico (el RCV los lleva como totales del resumen): se toman del **resumen** en pantalla y
  se pasan con `--boletas-bruto` y `--vouchers-bruto` [VERIFICAR: comprobar en el archivo real del
  cliente si el detalle descargado incluye los tipos 39, 41 y 48].
- El encabezado de los archivos de ejemplo se escribió de memoria, sin un CSV real a la vista
  [VERIFICAR: correr el script con una descarga real de `descargar-sii-rcv` y revisar que no
  falten columnas ni aparezca `TOTAL_NO_CUADRA` en facturas de compra o de activo fijo].
- El asiento de compras carga todo el neto a una sola cuenta (`--cuenta-compras`); la apertura
  por naturaleza del gasto se hace después, por proveedor.
- **Liquidaciones-factura**: las del RCV de ventas quedan **fuera** del débito y del asiento
  (según quién la emite suman o rebajan débito); las recibidas se tratan como factura y se marcan.
  Ambas dejan la corrida en salida `1`. Las notas sobre facturas de compra también son manuales.
- El asiento de **liquidación del IVA** no se genera. Al declarar: cargo a 2105 IVA débito, abono
  a 1107 IVA crédito, y la diferencia a 2109 Impuestos por pagar o a 1109 Remanente crédito fiscal.

## 4. Anomalías y qué hacer

| Código | Significado | Acción |
|---|---|---|
| `RUT_INVALIDO`, `FOLIO_DUPLICADO` | Dígito verificador errado; mismo tipo, RUT y folio en dos filas | Revisar el original; descartar doble conteo |
| `IVA_NO_CORRESPONDE_TASA`, `TOTAL_NO_CUADRA` | IVA distinto de la tasa sobre el neto; total distinto de la suma de sus partes (menos retención) | Revisar el DTE: impuestos específicos o error del emisor; la diferencia queda en compras o en 2114 |
| `MONTO_NEGATIVO`, `RETENCION_MAYOR_QUE_IVA` | Factura con montos negativos; retención mayor que el IVA | Revisar el documento; el script no cambia signos |
| `FECHA_FUERA_PERIODO`, `FECHA_POSTERIOR_AL_PERIODO` | Venta de otro mes; compra posterior al período | Archivo o período equivocado |
| `DOCUMENTO_PERIODO_ANTERIOR` (aviso) | Compra de meses anteriores | Normal dentro del plazo del art. 24; una nota de crédito antigua rebaja siempre |
| `CREDITO_FUERA_DE_PLAZO` | Factura de más de dos períodos atrás con IVA recuperable | Evaluar reclasificar como IVA no recuperable |
| `IVA_USO_COMUN_SIN_FACTOR` | Hay IVA de uso común y falta el factor | Calcular la proporción (sección 6) y repetir |
| `USO_COMUN_EN_IVA_RECUPERABLE`, `ACTIVO_FIJO_SIN_DETALLE` (avisos) | La caracterización no coincide con las columnas de montos | El script siguió la caracterización; confirmar |
| `ACTIVO_FIJO_INCONSISTENTE`, `CREDITO_EN_DOCUMENTO_SIN_DERECHO` | Activo fijo mayor que el documento; exenta o sin derecho con IVA recuperable | Corregir la caracterización en el Registro de Compras |
| `DOCUMENTO_RECLAMADO` | El receptor reclamó la factura | Emitir nota de crédito o regularizar |
| `TIPO_DOC_DESCONOCIDO`, `TIPO_COMPRA_DESCONOCIDO` | Código fuera de tabla | Agregar a `parametros/iva.json` solo tras verificarlo |
| `NOTA_SOBRE_FACTURA_COMPRA`, `LIQUIDACION_FACTURA` | Operación sin tratamiento automático | Calcular a mano |
| `POSIBLE_DOBLE_CONTEO` | Boletas en el CSV y además por argumento | Usar una sola fuente |
| `FILA_NO_INTERPRETABLE`, `FECHA_INVALIDA` | Fila que no es un documento legible | Revisar el archivo; la fila queda excluida o sin control de fecha |

## 5. Cuadrar contra la propuesta de F29 del SII

El SII propone el F29 esencialmente con la información del RCV. `resumen_f29.csv` usa los mismos
códigos para comparar. Códigos confirmados en instrucciones del F29 de sii.cl (cantidad / monto):

- **Débitos**: facturas emitidas 503 / 502; boletas 110 / 111; comprobantes de pago electrónico
  758 / 759; notas de débito emitidas 512 / 513; notas de crédito emitidas por facturas 509 / 510;
  total débitos 538. Informativos: ventas exentas 586 / 142 (neto); exportaciones 585 / 20 (neto);
  facturas de compra recibidas con retención total 515 / 587 (**neto**, no débito).
- **Créditos**: facturas recibidas del giro **y facturas de compra emitidas** 519 / 520;
  supermercados y comercios similares 761 / 762; activo fijo 524 / 525; notas de crédito
  recibidas 527 / 528; notas de débito recibidas 531 / 532; DIN del giro 534 / 535 y de activo
  fijo 536 / 553; remanente anterior 504; total créditos 537. Informativos: compras internas
  exentas 584 / 562; compras afectas sin derecho a crédito 564 / 521 (**neto**, no IVA).
- **Resultado**: IVA determinado 89; remanente para el período siguiente 77; IVA retenido a
  terceros por cambio de sujeto con retención total 39.
- **Fuera del IVA**: PPM, base 563, tasa 115, monto 62; retención de honorarios 151; PPM de
  segunda categoría 152.

Los valores del F29 van en positivo (solo 538, 537 y pocos más admiten negativo): el borrador
muestra las notas de crédito en positivo con la nota "resta". Sin código confirmado (código vacío
y `[VERIFICAR]`): bienes raíces (765 / 766 se describen para facturas anteriores a 2016),
retención parcial de cambio de sujeto, impuesto único de trabajadores y total a pagar
[VERIFICAR: instrucciones vigentes del F29 en sii.cl; la última vista es de noviembre de 2024].

Reglas de comparación:

1. Comparar primero 538 y 537. Si coinciden, las líneas intermedias son solo distribución.
2. Diferencia en débitos: boletas o vouchers no informados, documentos reclamados, liquidaciones.
3. Diferencia en créditos: caracterización de compras cambiada después de descargar el CSV,
   facturas aún no aceptadas, factor de proporcionalidad, documentos "no corresponde incluir".
4. Diferencia en 504: el remanente se arrastra reajustado; usar el que muestra la propuesta.
5. La línea numerada del formulario ha cambiado entre versiones; los códigos se han mantenido.
   Ante cualquier duda manda el formulario a la vista, no esta tabla.
6. Una diferencia nunca se "ajusta": se explica o queda como pendiente para el usuario.

## 6. Normas que sustentan cada control

**Tasa.** 19% sobre la base imponible (DL 825, art. 14). Vive en `parametros/iva.json`.

**Tipos de DTE** (formato DTE del SII): 33 factura; 34 factura exenta; 43 liquidación-factura;
46 factura de compra; 52 guía de despacho (no entra al cálculo); 56 nota de débito; 61 nota de
crédito; 110 a 112 documentos de exportación. Papel, boletas (39, 41), voucher (48) y DIN (914)
están como `por_verificar` [VERIFICAR: tabla de tipos de documento del RCV en sii.cl].

**Crédito fiscal** (DL 825, art. 23):

- Procede por compras y servicios del activo fijo o realizable y gastos generales (N° 1). No hay
  crédito por compras afectadas a hechos no gravados u operaciones exentas, o sin relación
  directa con la actividad (N° 2).
- **Uso común** (art. 23 N° 3 y art. 43 del Reglamento, DS 55 de 1977): si la compra sirve a
  operaciones gravadas y exentas, el crédito es proporcional: relación entre ventas netas
  gravadas y ventas netas totales, acumulada después del primer período. Se aplica solo al IVA
  de uso común. El script recibe la proporción ya calculada [VERIFICAR: texto del art. 43 del
  Reglamento en BCN antes de automatizar el cálculo acumulado].
- **Automóviles, station wagons y similares**: sin crédito, incluidos combustibles, repuestos y
  reparaciones, salvo excepciones [VERIFICAR: art. 23 N° 4 DL 825 en BCN, numeral y excepciones].
- **Supermercados**: el Registro de Compras y el F29 (761 / 762) los separan [VERIFICAR: norma
  y tope vigente, art. 23 DL 825 y art. 31 LIR].
- **Facturas falsas o no fidedignas** (art. 23 N° 5): no dan crédito, salvo los resguardos de
  pago que esa norma señala [VERIFICAR: texto vigente].
- **Acuse de recibo** (art. 23 N° 7 y Ley 19.983): el crédito nace con el acuse de recibo o al
  vencer el plazo legal para entender recibidas las mercaderías o servicios. El receptor tiene
  ocho días corridos desde la recepción de la factura en el SII para reclamar (Ley 19.983,
  modificada por la Ley 20.956) [VERIFICAR: artículos exactos de la Ley 19.983 en BCN].
- **Plazo** (art. 24): cuando las facturas o notas se reciben o registran con retraso, el
  crédito o el ajuste puede hacerse dentro de los dos períodos tributarios siguientes. De ahí
  `CREDITO_FUERA_DE_PLAZO`, que no se aplica a notas de crédito recibidas.

**IVA no recuperable.** Se registra en el Registro de Compras (tipo de compra 6) con un código:
1, compras destinadas a operaciones no gravadas o exentas; 2, facturas registradas fuera de
plazo; 3, gastos rechazados; 4, entregas gratuitas recibidas; 9, otros. Contablemente es mayor
costo o gasto (5209) [VERIFICAR: tratamiento en renta según el motivo, art. 31 LIR].

**Remanente.** El exceso de créditos sobre débitos se acumula a los créditos del período
siguiente (art. 26) y se arrastra reajustado en UTM (art. 27). El art. 27 bis permite imputar o
pedir devolución del remanente originado en activo fijo que se mantenga por **dos** períodos
tributarios consecutivos como mínimo (eran seis antes de la Ley 21.210) [VERIFICAR: requisitos,
restitución y procedimiento vigentes del art. 27 bis en BCN].

**Cambio de sujeto** (DL 825, art. 3°): el SII puede trasladar la obligación al comprador, que
emite factura de compra y retiene el IVA total o parcialmente según la resolución del rubro. El
comprador entera la retención completa aunque tenga remanente, y a la vez usa ese IVA como
crédito (519 / 520). El vendedor solo debita el IVA no retenido [VERIFICAR: inciso del art. 3° en
BCN y resolución aplicable al rubro del cliente en sii.cl, "Cambio de sujeto"].

## 7. Lo demás que va en el F29

El script solo determina IVA. El formulario incluye además:

- **PPM** de primera categoría: ingresos brutos del período en 563, tasa en 115, monto en 62.
  La tasa depende del régimen y del año: pedirla al usuario o tomarla de la propuesta
  [VERIFICAR: art. 84 LIR y tasa vigente del régimen del cliente; ver sección 9].
- **Retención de honorarios**, código 151. La tasa cambia por año calendario: no se fija aquí
  [VERIFICAR: art. 74 N° 2 LIR y tasa del año en sii.cl].
- **Impuesto único de segunda categoría** de los trabajadores: sale del libro de remuneraciones
  (skill `asientos-remuneraciones-lre-dt`) [VERIFICAR: código del F29 y art. 74 N° 1 LIR].
- **PPM de segunda categoría**, código 152, para quien declara sus propios honorarios.

## 8. Plazos, postergación y sanciones

- **Plazo general** (DL 825, art. 64): hasta el día 12 del mes siguiente.
- **Hasta el día 20**: emisores de documentos tributarios electrónicos, y de boletas de
  honorarios electrónicas, que declaran y pagan por internet [VERIFICAR: número del decreto
  supremo de Hacienda de 2006 que lo estableció].
- **Hasta el día 28**: declaraciones por internet sin pago o sin movimiento.
- Si el día es sábado, domingo o feriado, pasa al día hábil siguiente (así lo informa el SII)
  [VERIFICAR: art. 36 Código Tributario]. La fecha exacta de cada mes está en el calendario
  tributario del SII; ver también `scripts/calendario_obligaciones.py`.
- **Postergación del pago** (art. 64): hasta dos meses después del vencimiento, sin multas ni
  intereses, declarando dentro de plazo. Es del pago íntegro del IVA, no de la declaración; no
  cubre el IVA de importaciones y exige IVA determinado mayor que cero. Requisitos informados por
  el SII: régimen del art. 14 letra D) de la LIR o ingresos promedio del giro de hasta 100.000 UF
  en los tres últimos años, notificación por correo electrónico, sin morosidad reiterada y
  declaraciones presentadas [VERIFICAR: texto vigente del art. 64 en BCN; las páginas del SII
  consultadas son anteriores a la Ley 21.713].
- **Multa por atraso en impuestos de retención o recargo** (Código Tributario, art. 97 N° 11):
  10% del impuesto, más 2% por cada mes o fracción, con tope de 30%. Si la omisión la detecta el
  SII en una fiscalización, 20% y tope de 60%.
- **Declaración tardía sin impuesto a pagar** [VERIFICAR: art. 97 N° 2 Código Tributario].
- **Reajuste e intereses** (Código Tributario, art. 53): desde el 2025-01-01 (Ley 21.713) el
  interés penal es una tasa **diaria** que el SII fija por semestre, en junio y diciembre. No se
  calcula con un número fijo: tomar la tasa vigente el día del pago en sii.cl, "Valores y fechas",
  "Tasa de interés penal diario" (la de enero a junio de 2027 se publica en diciembre de 2026).

El script no calcula multas ni intereses: informar el riesgo y dejar el cálculo al giro del SII.

## 9. Novedades de 2025 y 2026

- **Liquidaciones-factura, códigos 817 (cantidad) y 818 (IVA)**: nueva línea 18 del recuadro de
  débitos, desde el período julio 2026 (Res. Ex. SII N° 38, de 2026-03-09). Según la guía del
  SII, quien emite liquidaciones-factura declara todos sus documentos en 502, 111 y 759 y la
  rebaja se hace en 818 [VERIFICAR: solo se vio en extractos de sii.cl; leer la resolución y la
  página "Liquidación Factura" antes de llenar la línea]. Por eso el script no las suma ni resta.
- **Ley 21.713** (cumplimiento tributario): desde el 2025-10-25 grava con IVA las compras remotas
  de bienes ubicados en el extranjero de hasta 500 dólares, con retención por las plataformas
  (DL 825, art. 3° bis). No cambia la centralización de un contribuyente nacional.
- **Ley 21.850** (Diario Oficial 2026-10-17, "Reconstrucción Nacional"): según prensa y BCN,
  exime de IVA la primera venta de viviendas nuevas entre el 2026-12-01 y el 2027-11-30 y rebaja
  la tasa de PPM del régimen pyme [VERIFICAR: texto en bcn.cl (idNorma 1229250) y circulares del
  SII: requisitos de la exención, fecha de la rebaja de PPM (las fuentes difieren entre noviembre
  de 2026 y enero de 2027) y si modifica el crédito fiscal o los plazos del DL 825]. Un cliente
  inmobiliario con ventas exentas y afectas cae en proporcionalidad (sección 6).

## 10. Reservado a decisión del usuario

Declarar o rectificar el F29; pagar o postergar; aceptar o reclamar facturas; cambiar la
caracterización de compras; decidir el destino de un IVA no recuperable; pedir la devolución del
art. 27 bis; fijar el factor de proporcionalidad; resolver liquidaciones-factura. Claude prepara,
cuadra y explica; la firma es del contador.
