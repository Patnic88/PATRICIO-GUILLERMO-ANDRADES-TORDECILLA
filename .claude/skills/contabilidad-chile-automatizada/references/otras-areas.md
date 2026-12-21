# Áreas sin script propio: existencias, capital propio, patente municipal, término de giro

Guía breve para que Claude sepa qué pedir, qué controlar y a qué skill derivar. Regla de
lectura: **(ok)** = confirmado el 2026-12-21 en extractos de sii.cl o bcn.cl devueltos por
el buscador; `[VERIFICAR: ...]` = no confirmado. Ninguna cifra de esta guía está en los
scripts: si se automatiza un cálculo, cargar antes el parámetro en `parametros/`.

## 1. Existencias y costo de ventas

No hay script de inventario. El plan trae `1106 Existencias`, `5101 Costo de ventas` y
`5102 Compras`; `rcv_centralizacion.py` carga las compras a la cuenta que se le indique.

**Qué pedir**: inventario físico valorizado al cierre (unidades, costo unitario, total) y el
del cierre anterior; método de costeo que usa el cliente; mermas y castigos con su respaldo.

**Control de cierre (juego de inventarios)**:
costo de ventas = existencia inicial + compras netas del ejercicio − existencia final.

1. Sumar la cuenta de compras del mayor (`libros_contables.py mayor`) y contrastarla con el
   neto de compras del giro de los doce RCV.
2. Proponer el asiento de ajuste en `diario_manual.csv`: cargo a 5101 y abono a 5102 por las
   compras; ajuste de 1106 a la existencia final contra 5101. El usuario lo aprueba.
3. Revisar margen bruto por mes en `libros_contables.py estados`: un margen que salta suele
   ser un inventario mal tomado o compras de otro período.

**Tributario**:
- 14 A: costo directo y métodos de valorización `[VERIFICAR: art. 30 LIR]`; corrección
  monetaria de existencias `[VERIFICAR: art. 41 N° 3 LIR]`.
- 14 D N° 3 y N° 8: las existencias e insumos son egreso cuando se pagan, quede o no stock
  al cierre (ok, SII); no hay corrección monetaria (ver `activo-fijo-correccion-monetaria.md`).
  El inventario sigue siendo necesario para la gestión y para el balance financiero.

## 2. Capital propio tributario

- 14 A: capital propio tributario completo `[VERIFICAR: art. 41 N° 1 LIR e instrucciones del
  F22 del año]`. Insumo: balance de ocho columnas (`libros_contables.py balance`) más los
  ajustes tributarios que entregue el usuario.
- Pro Pyme: capital propio tributario simplificado. Lo determinan las empresas con ingresos
  del ejercicio superiores a 50.000 UF; las demás están liberadas (ok, SII). Fórmula según el
  extracto de la Circular SII N° 62 de 2020 (ok): capital aportado formalizado a valor
  histórico, más las bases imponibles de cada año y las rentas percibidas de participaciones
  en otras empresas; menos disminuciones de capital, pérdidas, partidas del art. 21 pagadas
  y retiros o distribuciones. `[VERIFICAR: redacción exacta en la Circular 62 de 2020 y
  recuadro y códigos del F22 del año; el F22 AT 2026 lo ubica en el Recuadro N° 19]`
- El SII propone el capital propio en su asistente de renta; se contrasta, no se copia.

**Control**: capital final del año anterior = capital inicial de este; movimiento del año
explicado por base imponible, aportes y retiros (cuenta 3105 del mayor).

## 3. Patente municipal

Norma: DL 3.063 de 1979 (Ley de Rentas Municipales), art. 24 (ok).

- Valor anual entre 2,5 y 5 por mil del capital propio, con mínimo de una UTM (ok). Tope
  máximo `[VERIFICAR: los extractos oficiales difieren entre 4.000 y 8.000 UTM; leer el art.
  24 vigente en bcn.cl]`. La tasa dentro del rango la fija cada municipalidad
  `[VERIFICAR: ordenanza de la comuna]`.
- Capital propio: el inicial declarado en actividades nuevas, o el del balance al 31 de
  diciembre anterior, con los ajustes de la LIR (ok).
- Período: 1 de julio a 30 de junio; se paga al contado o en dos cuotas iguales, en julio y
  en enero (ok).
- El contribuyente declara su capital propio; si no lo hace, la municipalidad lo estima. El
  SII informa a las municipalidades en mayo el capital propio declarado (ok). No declarar en
  plazo tiene multa de 50% del valor de la patente (ok) `[VERIFICAR: número del artículo]`.
- Con varias sucursales, el capital se distribuye entre comunas según trabajadores
  `[VERIFICAR: art. 25 DL 3.063 y fecha de la declaración de trabajadores por comuna]`.

**Qué hacer**: en abril, al cerrar el F22, anotar el capital propio declarado de cada
cliente; en junio, estimar la patente con la tasa de su comuna y el valor de la UTM que
entregue el usuario; registrar el gasto en `5213 Patentes y contribuciones`. Julio y enero
no están en `calendario_obligaciones.py`: agregarlos como regla en
`parametros/calendario.json` una vez verificado el plazo de la comuna.

## 4. Término de giro

Trámite y navegación: skill `contador-experto-chile`. Decide y firma el usuario.

- Aviso dentro de los dos meses siguientes al término de las actividades (Código Tributario,
  art. 69), por internet, Formulario 2121 (ok, SII). Fuera de plazo hay multa (ok).
- Pro Pyme General y Transparente tienen una vía de término de giro simplificado, con
  declaración de responsabilidad solidaria de los propietarios en escritura pública; el SII
  tiene un mes para girar (ok, preguntas frecuentes del SII)
  `[VERIFICAR: requisitos vigentes en sii.cl]`.
- Tributación de las rentas acumuladas al término `[VERIFICAR: art. 38 bis LIR, por régimen]`.

**Qué prepara Claude con este skill** (todo en borrador):
1. Balance a la fecha de término: `libros_contables.py balance` y `estados`.
2. Conciliación bancaria final y saldos de clientes y proveedores.
3. Activo fijo a la fecha: `activo_fijo.py --corte <fecha>`; existencias finales valorizadas.
4. F29 de los períodos pendientes (`rcv_centralizacion.py`) y remanente de crédito fiscal
   `[VERIFICAR: tratamiento del remanente y del IVA de existencias y activo fijo al término]`.
5. Finiquitos, cotizaciones y LRE del último mes (`remuneraciones.py`; para el cálculo de
   indemnizaciones, skill `derecho-laboral-chile`).
6. 14 D N° 8: libro de caja a la fecha con `propyme_transparente.py`.
7. Lista de documentos tributarios sin usar y de declaraciones juradas pendientes.

## 5. Otras materias fuera del alcance

Contribuciones de bienes raíces, F50, operaciones internacionales, precios de transferencia,
consolidación, NIIF completas, cotizaciones de independientes en la Operación Renta, y
cálculo de finiquitos. Para cada una: decirlo, pedir instrucción y no improvisar cifras.
