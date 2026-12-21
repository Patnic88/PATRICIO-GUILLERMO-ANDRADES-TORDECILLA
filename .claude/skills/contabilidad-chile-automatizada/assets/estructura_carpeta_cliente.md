# Estructura de carpeta por cliente y período

La usa `scripts/cierre_mensual.py`. Modelo completo y probado:
`assets/ejemplos/cliente_demo/` (cliente ficticio, período 2026-11).

**La cartera vive fuera de la carpeta del skill** (por ejemplo en OneDrive o Documentos):
reinstalar o actualizar el skill reemplaza su carpeta completa. Una carpeta por cliente;
nunca se comparten archivos entre clientes.

```
CARTERA/
├── _tablero/AAAA-MM/              tablero de la cartera (lo crea --cartera)
├── cliente_uno/
│   ├── cliente.json               obligatorio
│   ├── plan_de_cuentas.csv        opcional: sustituye al plan del skill
│   ├── activos.csv                opcional: registro permanente de activo fijo
│   ├── apertura_AAAA.csv          opcional: saldos iniciales del ejercicio (formato diario)
│   ├── reglas_banco.json          opcional: glosa de cartola -> cuenta contable
│   ├── mapa_banco.json            opcional: columnas de la cartola del banco
│   └── AAAA-MM/
│       ├── insumos/               lo que entrega el cliente o se descarga; NUNCA se modifica
│       └── salidas/               se BORRA y REGENERA en cada corrida
└── cliente_dos/ ...
```

Crear la estructura de un período sin pisar nada existente:

```bash
python3 scripts/cierre_mensual.py --cliente CARTERA/cliente_uno --periodo 2027-01 --iniciar
```

## cliente.json

```json
{
  "rut": "76.543.210-3",
  "razon_social": "Comercial Demo SpA",
  "regimen": "14D3",
  "cuentas": {"banco": "1102"},
  "insumos_esperados": ["rcv_ventas", "rcv_compras", "cartola", "diario_manual"],
  "asientos_automaticos": {"rcv": true, "remuneraciones": true, "honorarios": true, "activo_fijo": true},
  "rcv": {"cuenta_compras": "5102"},
  "conciliacion": {"ventana": 5}
}
```

| Clave | Uso |
|---|---|
| `rut`, `razon_social` | Obligatorios. El RUT se valida (dígito verificador). |
| `regimen` | `14A`, `14D3`, `14D8`, `PRESUNTA`, `SEGUNDA` u `OTRO` (los mismos de `calendario_obligaciones.py`). Se pasa a `activo_fijo.py` cuando es 14A, 14D3 o 14D8. |
| `cuentas.banco` | Código de la cuenta Banco que se concilia. Sin él no hay conciliación. |
| `insumos_esperados` | Insumos que este cliente debe traer todos los meses. Si falta uno, el cierre queda `con_observaciones`. Los no listados que falten solo se informan como "no entregado". |
| `asientos_automaticos` | `false` en un área = el script calcula igual, pero su asiento NO entra al diario (por ejemplo, si las remuneraciones se contabilizan con el skill `asientos-remuneraciones-lre-dt` y vienen en el diario manual). |
| `rcv` | Opcional. Cuentas para `rcv_centralizacion.py`: `cuenta_compras`, `cuenta_ventas`, `cuenta_clientes`, `cuenta_proveedores`, `cuenta_activo_fijo`, `cuenta_caja`. |
| `conciliacion` | Opcional: `ventana` (días de tolerancia entre fechas) y `max_grupo`. |

Una sola cuenta corriente por cliente en el cierre automático; si hay más, conciliar las
demás a mano con `conciliacion_bancaria.py` (ver `references/conciliacion-bancaria.md`).

## Insumos del período (`AAAA-MM/insumos/`)

El script reconoce cada insumo por el nombre del archivo (sin distinguir mayúsculas). Si
dos archivos calzan con el mismo insumo, no elige: lo informa y omite el paso.

| Insumo | Nombre de archivo | De dónde sale | Paso que lo usa |
|---|---|---|---|
| `rcv_ventas` | `rcv_venta*.csv` | skill `descargar-sii-rcv` | `rcv_centralizacion.py` |
| `rcv_compras` | `rcv_compra*.csv` | skill `descargar-sii-rcv` | `rcv_centralizacion.py` |
| `trabajadores` | `trabajadores*.csv` o `nomina*.csv` | cliente (modelo: `assets/ejemplos/trabajadores_ejemplo.csv`) | `remuneraciones.py` |
| `indicadores` | `indicadores*.json` | Previred y sii.cl del mes (modelo: `indicadores_periodo_ejemplo.json`) | `remuneraciones.py` |
| `honorarios_recibidas` | `boletas_honorarios*.csv` | informe de boletas recibidas del SII | `honorarios.py --tipo recibidas` |
| `honorarios_emitidas` | `boletas_honorarios_emitidas*.csv` | informe de boletas emitidas del SII | `honorarios.py --tipo emitidas` |
| `activos` | `activos*.csv` (en `insumos/`, o el permanente en la raíz del cliente) | registro del contador | `activo_fijo.py` |
| `diario_manual` | `diario*.csv` | asientos que no nacen de un script: pagos, cobros, apertura, ajustes | libros |
| `cartola` | `cartola*.csv` | banco | `conciliacion_bancaria.py` |
| `libro_banco` | `libro_banco*.csv` | opcional; si no está, se concilia contra la cuenta Banco del diario | `conciliacion_bancaria.py` |
| `datos_periodo` | `periodo.json` | el usuario | varios |

`periodo.json` (todas las claves son opcionales):

```json
{
  "remanente_anterior": 0,
  "factor_proporcionalidad": null,
  "boletas_bruto": null,
  "vouchers_bruto": null,
  "saldo_cartola": null,
  "saldo_inicial_cartola": null,
  "saldo_inicial_libro_banco": null
}
```

- `remanente_anterior`: remanente de crédito fiscal del F29 anterior, **ya reajustado**. Si
  falta, el script toma el del cierre del mes pasado sin reajuste y lo marca `[VERIFICAR]`.
- `saldo_inicial_libro_banco` solo se usa cuando se entrega `libro_banco`.

Reglas del diario manual:

- Formato de `references/convenciones.md` (`fecha;comprobante;cuenta;glosa;debe;haber`).
- No repetir en él los comprobantes que el cierre genera (`CV-`, `CC-`, `REM-`, `HON-`,
  `DEP-` seguidos de `AAAA-MM`): el script se detiene en el paso "diario" para no duplicar.
- Los saldos con que parte el año van en `apertura_AAAA.csv` (o en el diario de enero). Sin
  apertura ni meses anteriores cerrados, el balance solo refleja el mes y el informe lo dice.

## Salidas (`AAAA-MM/salidas/`)

| Archivo | Contenido |
|---|---|
| `informe_cierre.md` / `.html` | Qué se ejecutó, insumos, cuadraturas, borrador de F29, conciliación y partidas pendientes, `[VERIFICAR]`, advertencias y decisiones del usuario. |
| `estado_cierre.json` | Lo mismo, legible por máquina (lo usa el mes siguiente y el tablero). |
| `diario_AAAA-MM.csv` | Diario del período: diario manual más asientos generados, con columna `origen`. |
| `rcv/`, `remuneraciones/`, `honorarios/`, `honorarios_emitidas/`, `activo_fijo/`, `conciliacion/` | Salidas completas de cada script. |
| `libros/` | `validacion_diario.csv`, `libro_mayor.csv` (del mes), `balance_8_columnas.csv`, estados (acumulados del ejercicio). |

Estados del cierre: `cuadrado` (código 0), `con_observaciones`, `con_errores`,
`sin_insumos` (código 1). Error de carpeta, `cliente.json` o período: código 2.

Encadenamiento entre meses: el balance acumula `apertura_AAAA.csv` y los
`diario_AAAA-MM.csv` de los meses anteriores del mismo año; la conciliación arrastra las
partidas pendientes del mes anterior. **Si se rehace un mes ya cerrado, hay que volver a
correr los meses siguientes**, en orden.

No guardar notas propias dentro de `salidas/`: se borran en la próxima corrida.
