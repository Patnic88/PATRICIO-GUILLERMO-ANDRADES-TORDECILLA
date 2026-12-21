# Régimen de transparencia tributaria (art. 14 D N° 8 LIR): libro de caja y base imponible

Guía operativa de `scripts/propyme_transparente.py`. Regla de lectura: **(ok)** = confirmado
el 2026-12-21 en extractos de sii.cl devueltos por el buscador (ningún PDF se abrió
completo); `[VERIFICAR: ...]` = no confirmado, revisar antes de usarlo frente a un cliente.

## 1. Qué hace este script y qué hacen los otros skills

| Necesidad | Dónde |
|---|---|
| Armar el libro de caja y el borrador de base desde archivos (RCV, pagos, otros movimientos) | `scripts/propyme_transparente.py` (esta guía) |
| Digitar y cuadrar el registro dentro del programa Notrasnoches | skill `registro-propyme-transparente-notrasnoches` |
| Descargar los RCV del año | skill `descargar-sii-rcv` |
| Presentar DJ 1947 y F22, revisar la propuesta del SII | skill `contador-experto-chile` (decide y ejecuta el usuario) |
| Tasas de PPM, requisitos del régimen, plazos | `references/renta-regimenes-dj.md`, `parametros/renta.json` |

El script no reemplaza al otro skill: produce las cifras de control (cobros, pagos, base por
mes) contra las que se cuadra lo digitado en el programa contable.

## 2. Marco confirmado

- La empresa del N° 8 no paga IDPC; sus propietarios tributan cada año con impuestos finales
  sobre la base que se les asigna (ok, SII). Detalle en `renta-regimenes-dj.md`, sección 3.
- Base: diferencia entre ingresos percibidos y egresos efectivamente pagados del ejercicio,
  sin reajuste (ok, SII, Operación Renta 2026).
- Activo fijo físico depreciable y existencias, insumos y servicios se rebajan como egreso
  solo cuando están **pagados** (ok, SII). Los bienes no depreciables no son egreso al
  comprarlos: su costo se rebaja al venderlos (ok, SII).
- También son egreso las pérdidas de ejercicios anteriores y los créditos incobrables
  (ok, extracto de la Circular SII N° 62 de 2020) `[VERIFICAR: requisitos de cada uno y si la
  pérdida se reajusta, en la Circular 62 de 2020 y en el art. 14 letra D N° 3 letra f) LIR]`.
- Libro de Caja obligatorio, formato de la Res. Ex. SII N° 14 de 2021, Anexo 4 (ok); la
  Res. Ex. SII N° 31 de 2021 admite un formato resumido por día (ok). Quien no está obligado
  al registro de compras y ventas lleva además Libro de Ingresos y Egresos (Anexo 2) (ok).
  `[VERIFICAR: que no existan resoluciones posteriores que las modifiquen, en sii.cl]`
- Columnas del Libro de Caja (ok): C1 correlativo; C2 tipo de operación (0 saldo inicial,
  1 ingreso, 2 egreso); C3 número y C4 tipo de documento; C5 RUT emisor; C6 fecha; C7 glosa;
  C8 monto total del flujo; C9 monto que afecta la base imponible (el neto de una factura
  con IVA; cero si el flujo no afecta la base, como un préstamo). Totales: C10 ingresos más
  saldo inicial; C11 egresos; C12 saldo; C13 y C14 sumas de C9 de ingresos y de egresos.
  C15 `[VERIFICAR: instrucción en el Anexo 4; el script lo calcula como C13 − C14]`.
  Tabla de códigos de C4 `[VERIFICAR: Anexo 4]`.
- Operaciones con relacionadas, ingresos devengados no percibidos, rentas de capitales
  mobiliarios y enajenación de bienes no depreciables tienen reglas propias
  `[VERIFICAR: art. 14 letra D N° 3 letra f) y N° 8 letra a) LIR, y Circular SII N° 62 de 2020]`.
  El script no las aplica: el usuario las refleja en `--otros`.

## 3. Insumos que pedir

1. RCV de ventas y de compras de todos los meses del ejercicio (CSV de detalle del SII), y
   los de años anteriores que tengan documentos cobrados o pagados este año.
2. `pagos.csv`: `fecha;registro;tipo_doc;folio;rut;monto;medio;glosa`.
   `registro` = `venta` o `compra`; `rut` identifica al proveedor (recomendado en compras);
   `monto` siempre positivo. Una devolución de dinero se anota contra la nota de crédito.
   `medio = compensacion` indica aplicación de una nota de crédito sin movimiento de caja:
   va una línea contra la factura y otra, por el mismo monto, contra la nota de crédito.
   Sale de la cartola conciliada (`conciliacion_bancaria.py`) o del control de cobranza.
3. `otros.csv`: `fecha;tipo;glosa;monto;monto_base;afecta_base;concepto;documento;tipo_doc;rut`.
   Todo flujo de caja que no es un documento del RCV: boletas de venta y comprobantes de
   pago electrónico, remuneraciones y cotizaciones pagadas, honorarios pagados, impuestos,
   intereses, préstamos, aportes, retiros. Cada línea debe traer `monto_base` (monto que
   afecta la base) o `afecta_base` = si/no: **el script no lo decide**. Una partida sin flujo
   (pérdida de arrastre) se anota con `monto` 0 y su `monto_base`.
4. Saldo de caja y bancos al 1 de enero y al 31 de diciembre.
5. `propietarios.csv` (`rut;nombre;porcentaje`, suma 100), si se quiere la asignación.

Modelos en `assets/ejemplos/transparente_demo/`.

## 4. Ejecución

```
python3 scripts/propyme_transparente.py --ejercicio 2026 --rut 76543210-3 \
    --ventas CLIENTE/2026-*/insumos/rcv_venta_*.csv --compras CLIENTE/2026-*/insumos/rcv_compra_*.csv \
    --pagos pagos_2026.csv --otros otros_2026.csv \
    --saldo-inicial 500000 --saldo-final-caja 3796000 \
    --propietarios propietarios.csv --salida CLIENTE/2026-anual/transparente
```

- `--sin-pago pendiente` (defecto): un documento sin línea en `pagos.csv` no entra al libro y
  queda en `documentos_pendientes.csv`. `--sin-pago contado`: se trata como cobrado o pagado
  completo en su fecha de emisión; es un supuesto que el usuario debe autorizar y queda
  advertido en el resultado.
- Los comodines se expanden dentro del script (sirve igual en Windows).

## 5. Cómo calcula

- Ventas: flujo = monto cobrado; base = cobrado × (neto + exento) / total del documento.
- Compras: flujo = monto pagado; base = pagado × (total − IVA recuperable − IVA de uso común)
  / total. El IVA no recuperable y los otros impuestos quedan dentro del egreso. El IVA de
  uso común se excluye completo y se advierte: agregar en `--otros` la parte no recuperable.
- Pagos parciales: la base se reconoce en proporción y el redondeo se arrastra, de modo que
  al completar el pago la base reconocida es exactamente la del documento.
- Notas de crédito: su devolución en dinero es un flujo contrario (egreso en ventas, ingreso
  en compras) con su base; aplicada por compensación no genera flujo.
- Pagos de otros ejercicios cuentan para el saldo del documento, pero solo entran al libro
  los del ejercicio pedido.
- La proporción por documento es un criterio de trabajo del skill
  `[VERIFICAR: que el SII no exija otra imputación en pagos parciales]`.

## 6. Salidas y controles

`libro_caja.csv` (C1 a C9 más `origen`), `resumen_mensual.csv` (flujos y base por mes; sirve
para revisar el PPM mensual contra los ingresos percibidos), `base_por_origen.csv`,
`documentos_pendientes.csv`, `asignacion_propietarios.csv` y `resultado.json`.

Controles que informa `cuadraturas` (código 1 si alguno falla):

1. Libro releído del archivo: saldo inicial + ingresos − egresos = C12.
2. Base por origen = resultado mensual acumulado = C13 − C14.
3. Compensaciones: lo aplicado a facturas = lo aplicado a notas de crédito.
4. C12 = saldo real de caja y bancos (`--saldo-final-caja`). Es el control principal: si no
   cuadra, falta un movimiento en `--otros` o un cobro o pago. Sin el argumento, se advierte.
5. Base asignada a propietarios = resultado del libro.

También da código 1: pago contra un documento que no está en los RCV entregados, pago en
exceso, saldo de caja negativo, o filas del RCV excluidas (tipo desconocido, total que no
cuadra, folio duplicado, liquidación-factura). Código 2: archivo mal formado.

Controles manuales que siguen: base del ejercicio contra la propuesta del SII (Recuadro
N° 22 del F22) `[VERIFICAR: códigos del recuadro en el F22 del año]`; base asignada contra
la DJ 1947; suma de PPM del año contra los puestos a disposición de los propietarios.

## 7. Riesgos

- Sin `pagos.csv` completo el resultado no es la base del régimen: es una estimación.
- El resultado del libro no es la base definitiva: faltan los ajustes de la sección 2 que el
  usuario no haya puesto en `--otros`.
- Resultado negativo: no se asigna; tratamiento de la pérdida `[VERIFICAR]` (sección 2).
- Los porcentajes de asignación los informa el usuario `[VERIFICAR: forma de reparto que
  exige el art. 14 letra D N° 8 LIR: utilidades pactadas o participación en el capital]`.
- Un propietario que no sea contribuyente de impuestos finales saca a la empresa del régimen.

## 8. Reservado al usuario

Decidir qué movimientos afectan la base, aceptar el supuesto "contado", fijar la base
definitiva, presentar la DJ 1947 y el F22, emitir certificados a los propietarios.

## 9. Pruebas

`tests/test_propyme_transparente.py`: demo con cifras calculadas a mano (C12 3.796.000;
base 2.300.000; asignación 1.380.000 y 920.000), pagos parciales, compensación, devolución,
pagos de otro ejercicio, errores de uso.
