# Conciliación bancaria

Flujo para conciliar la cartola de una cuenta corriente contra el libro banco (o contra la
cuenta Banco del libro diario) con `scripts/conciliacion_bancaria.py`. El script solo lee y
calcula: los asientos que entrega son **propuestos**; contabilizarlos, corregir el libro o
contactar al banco o al cliente queda a decisión del usuario.

No es materia tributaria con tasas ni plazos legales propios: aquí no hay parámetros
normativos. La conciliación es un control interno que respalda el saldo de Banco del
balance y permite detectar ingresos y gastos omitidos antes de cerrar el IVA y la renta.

## 1. Insumos que hay que pedir

| Insumo | Detalle |
|---|---|
| Cartola del período en CSV | Descargada del portal del banco (si viene en Excel, guardarla como CSV sin editar). Debe cubrir el período completo, con saldo inicial y final. |
| Libro banco en CSV | `fecha;glosa;documento;debe;haber` (opcional `saldo`). Alternativa: el libro diario del skill (`fecha;comprobante;cuenta;glosa;debe;haber`) con `--diario` y `--cuenta`. |
| Saldo inicial o final del libro | Obligatorio si el libro no trae columna `saldo`. El script **no supone** saldos: sin ellos se detiene con error. |
| Pendientes de la conciliación anterior | `pendientes_libro.csv` y `pendientes_banco.csv` del mes previo. Sin ellos, un cheque de octubre cobrado en noviembre aparece como diferencia. |
| Reglas de glosa (opcional) | JSON con patrón de texto y cuenta contable, por cliente. |

Preguntar siempre: ¿la cuenta tiene línea de crédito? (el saldo de la cartola puede ser el
de la línea y no el contable), ¿hay más de una cuenta corriente en la misma cuenta
contable? (conciliar cada cartola contra su propio auxiliar) y ¿la moneda es pesos?

## 2. Ejecución

```bash
python3 scripts/conciliacion_bancaria.py \
  --cartola cartola_2026-11.csv --libro libro_banco_2026-11.csv \
  --saldo-inicial-libro 5.000.000 \
  --pendientes-anteriores 2026-10/pendientes_libro.csv \
  --pendientes-banco-anteriores 2026-10/pendientes_banco.csv \
  --reglas reglas_cliente.json --desde 2026-11-01 --hasta 2026-11-30 \
  --salida 2026-11/
```

Desde el libro diario: `--diario diario.csv --cuenta 1102` en vez de `--libro`.
Ejemplo completo y probado: `assets/ejemplos/cartola_ejemplo.csv` y
`assets/ejemplos/libro_banco_ejemplo.csv` (saldo inicial del libro 5.000.000).

### Formatos de cartola admitidos

- Separador `;`, `,`, tabulador o `|`; UTF-8 o Windows-1252; encabezados con tildes.
- **Preámbulo** antes del encabezado (banco, titular, período) y filas de totales al
  final: se saltan solas. Las filas omitidas se informan en `advertencias`.
- Columnas de cargo y abono separadas, o un solo `monto` con signo (positivo = abono), o
  `monto` más una columna `tipo` con C/A (cargo/abono). Si la columna `tipo` trae D y C, se
  lee como débito/crédito (C = abono) y queda una advertencia; revisarla.
- Cargos impresos en negativo en toda la columna: se toman como cargos. Si una columna
  mezcla signos, el valor de signo contrario se trata como **reverso** (un cargo negativo
  es un abono) y queda una advertencia.
- Fechas `DD/MM/AAAA`, `DD-MM-AAAA`, `AAAA-MM-DD`, `DD/MM/AA`; si vienen como `DD/MM`,
  pasar `--anio 2026` (una cartola `DD/MM` que cruza de diciembre a enero hay que
  separarla por año).
- Cartolas ordenadas de la más nueva a la más antigua: se reordenan.

Si el script responde que no encuentra los encabezados, crear un mapa y pasarlo con `--mapa`:

```json
{"cartola": {"fecha": "Día", "descripcion": "Detalle Mov.", "documento": "Nro Oper",
             "monto": "Valor $", "saldo": "Saldo $", "anio": 2026,
             "monto_positivo_es": "abono"},
 "libro":   {"fecha": "Fecha", "descripcion": "Concepto", "debe": "Ingresos", "haber": "Egresos"}}
```

Claves de `cartola`: `fecha`, `descripcion`, `documento`, `cargo`, `abono`, `monto`, `tipo`,
`saldo`, `anio`, `monto_positivo_es`. Claves de `libro`: las mismas, con `debe` y `haber` en
lugar de `cargo` y `abono`. Si el mapa nombra una columna que no existe, el script se
detiene. Guardar el mapa por banco para reutilizarlo.

## 3. Cómo calza (pasadas deterministas)

Cada partida conciliada lleva en `conciliados.csv` la regla que la calzó:

| Orden | Regla | Condición |
|---|---|---|
| 1 | `monto_documento` | Mismo monto y mismo número de documento (se comparan solo los dígitos, sin ceros a la izquierda). No exige cercanía de fechas: un cheque puede cobrarse semanas después. |
| 2 | `monto_fecha` | Mismo monto y misma fecha. |
| 3 | `monto_ventana` | Mismo monto y fechas a no más de `--ventana` días (defecto 5); se toma la más cercana y, en empate, el orden del archivo. |
| 4 | `muchos_a_uno` | Varios movimientos del libro (2 a `--max-grupo`, defecto 4), del mismo signo y dentro de la ventana, suman un movimiento de la cartola. Caso típico: un pago Previred contabilizado en tres líneas. |
| 5 | `uno_a_muchos` | Lo inverso: varios movimientos de la cartola suman uno del libro. |

Las pasadas 4 y 5 solo calzan si la combinación es **única**; si hay más de una posible o
se alcanza `--max-combinaciones`, la partida queda pendiente y se explica en
`combinaciones_no_resueltas`. Nunca se calza por aproximación de monto: una diferencia de
un peso deja ambas partidas pendientes.

Límite conocido: un pendiente del mes anterior **sin número de documento** que el banco
cursa más de `--ventana` días después no calza; queda a la vez como egreso no cobrado y
como cargo no contabilizado (el cuadro cuadra igual). Revisar esos pares antes de aceptar
el asiento propuesto, o repetir con una ventana mayor.

Ajustes útiles: `--ventana 0` (solo misma fecha), `--ventana 10` (depósitos con cheques de
otras plazas o fines de semana largos), `--max-grupo 1` (desactiva los grupos).

## 4. Salidas y cómo leerlas

| Archivo | Contenido |
|---|---|
| `conciliados.csv` | Pares y grupos calzados, con regla, días de diferencia y observación. |
| `pendientes_banco.csv` | En cartola y no en libros: comisiones, intereses, impuestos, transferencias no contabilizadas. Trae la cuenta propuesta. |
| `pendientes_libro.csv` | En libros y no en cartola: `egreso_girado_no_cobrado` y `deposito_en_transito`. **Guardarlo: es el insumo del mes siguiente.** |
| `cuadro_conciliacion.csv` | Saldo cartola ± partidas = saldo libro, con la diferencia no explicada. |
| `asientos_propuestos.csv` | Un comprobante `CB-nnn` por partida de banco, en el formato de libro diario del skill. |
| `resultado.json` | Resumen, saldos, cuadratura, alertas y advertencias. |

Cuadro que verifica el script:

```
  Saldo según cartola
+ Depósitos y abonos en tránsito            (en libro, no en cartola)
- Cheques y egresos girados y no cobrados   (en libro, no en cartola)
- Abonos en cartola no contabilizados
+ Cargos en cartola no contabilizados
= Saldo según libro calculado               -> debe ser igual al saldo del libro banco
```

Códigos de salida: `0` cuadra y todas las partidas de banco tienen cuenta propuesta; `1`
hay diferencia no explicada, partidas sin cuenta o saldos incoherentes entre fuentes; `2`
error de uso o de datos (falta un saldo, columnas no reconocidas, cuenta inexistente).

## 5. Reglas de glosa para los asientos propuestos

`--reglas` recibe una lista; gana la **primera** regla que coincide. El patrón es una
expresión regular, sin distinguir mayúsculas ni tildes. `tipo` limita la regla a cargos o
abonos. Las cuentas deben existir en el plan (`--plan`).

```json
[
  {"patron": "^IVA ",                   "cuenta": "1107", "tipo": "cargo", "glosa": "IVA comisión bancaria"},
  {"patron": "COMISION|MANTENCION",     "cuenta": "5208", "tipo": "cargo"},
  {"patron": "INTERES",                 "cuenta": "5208", "tipo": "cargo"},
  {"patron": "PREVIRED",                "cuenta": "2104", "tipo": "cargo"},
  {"patron": "TGR|TESORERIA",           "cuenta": "2109", "tipo": "cargo"},
  {"patron": "TRANSBANK|GETNET",        "cuenta": "1103", "tipo": "abono"}
]
```

Criterios al proponer cuentas (son decisiones contables del usuario, no del script):

- Lo que no coincide con ninguna regla queda **sin cuenta** y el proceso termina en `1`.
  No asignar una cuenta "por descarte": preguntar al cliente qué es el movimiento.
- Un pago a proveedor o un cobro a cliente que aparece como pendiente de banco no es un
  gasto ni una venta nueva: se rebaja de Proveedores (2101) o Clientes (1103). Revisar
  primero si la factura está en el RCV (skill `descargar-sii-rcv`).
- Comisiones bancarias afectas a IVA: el crédito fiscal se respalda con la factura
  electrónica del banco, que llega por el RCV. Si ya se centralizó desde el RCV, el cargo
  de la cartola se imputa contra la cuenta por pagar y no otra vez contra gasto, para no
  duplicar. [VERIFICAR: en cada banco, qué cargos emiten factura afecta y cuáles van
  exentos; se comprueba en el RCV del cliente, no se presume]
- Pagos de remuneraciones y Previred se cruzan con los asientos del skill
  `asientos-remuneraciones-lre-dt`; pagos de F29 y F22 con lo declarado (skills
  `contador-experto-chile` e `informes-financieros-sii`).
- Abonos sin identificar: dejarlos en una cuenta puente de pasivo hasta aclararlos; no
  reconocer ingreso sin documento.

## 6. Controles de cuadratura (revisar siempre en `resultado.json`)

1. `cuadratura.diferencia_no_explicada` = 0.
2. `saldos.cartola.coherente` y `saldos.libro.coherente` verdaderos (argumento, saldo
   inicial más movimientos y columna saldo dicen lo mismo).
3. `calces.monto_calzado_cartola` = `calces.monto_calzado_libro`.
4. `cuadratura.asientos_cuadran` verdadero.
5. Saldo inicial de la cartola = saldo final de la cartola del mes anterior.
6. El saldo del libro usado es el del mayor de la cuenta Banco a la misma fecha.
7. `alertas`: mismo documento con monto distinto (dígitos invertidos, cheque mal
   registrado). Corregir el libro, no forzar el calce.

Si no cuadra, buscar en este orden: saldo inicial del libro equivocado; período distinto
entre cartola y libro (`--desde`, `--hasta`); falta el archivo de pendientes anteriores;
advertencia de columna saldo no continua (cartola incompleta); movimiento con signo
invertido en el libro (aparece pendiente en ambos lados por el mismo monto).

## 7. Riesgos que hay que informar al usuario

- **Cheques girados y no cobrados antiguos**: listar los que superen los plazos de
  presentación al cobro para decidir su reverso. [VERIFICAR: plazos de presentación del
  cheque y caducidad en el DFL N° 707 de 1982, Ley sobre Cuentas Corrientes Bancarias y
  Cheques, en bcn.cl; no citar plazos de memoria]
- **Depósitos en tránsito que no aparecen en la cartola siguiente**: posible ingreso mal
  registrado o dinero no depositado.
- **Abonos no contabilizados recurrentes**: ventas sin documento; riesgo de IVA y renta.
- **Cargos no contabilizados recurrentes**: gastos sin respaldo; no rebajan la renta sin
  documentación.
- **Movimientos entre cuentas propias o con socios**: no son ingreso ni gasto; tratarlos
  como traspasos, retiros o préstamos según corresponda, con decisión del usuario.
- **Contribuyentes Pro Pyme** (art. 14 D LIR), que tributan en base a ingresos percibidos
  y gastos pagados: la cartola es la evidencia principal del momento del pago o cobro.
  Para llenar su registro, usar `registro-propyme-transparente-notrasnoches`.

## 8. Qué queda reservado al usuario

Contabilizar los asientos propuestos; revertir cheques caducados; reclasificar partidas
sin cuenta; pedir antecedentes al cliente o al banco; cualquier ajuste al libro. Claude
entrega los archivos, explica cada pendiente y espera instrucción.

## 9. Pruebas

`tests/test_conciliacion_bancaria.py` cubre el ejemplo completo, cartola con monto con
signo y orden descendente, fechas sin año, mapa de columnas, modo diario, pendientes del
mes anterior, combinaciones ambiguas, uno a muchos, alertas de documento y casos borde:
saldo acreedor (sobregiro), reversos con cargo negativo, cargos impresos en negativo, tipo
débito/crédito, cartola sin movimientos, cheque de diciembre cobrado en enero y mapa con
columna inexistente.
