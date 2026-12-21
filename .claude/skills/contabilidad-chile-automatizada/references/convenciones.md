# Convenciones del skill (obligatorias para scripts, parámetros y referencias)

## 1. Veracidad: ningún dato normativo en el código

- Tasas, topes, tramos, factores, plazos y códigos de formulario **no se escriben en los
  scripts**. Viven en `parametros/<area>.json` y se leen con `comunes.cargar_parametros()`
  y `comunes.parametro()`.
- Cada parámetro declara su respaldo:

  ```json
  {
    "area": "iva",
    "actualizado_el": "AAAA-MM-DD",
    "parametros": {
      "tasa_iva": {
        "valor": 0.19,
        "unidad": "proporción",
        "norma": "DL 825 de 1974, art. 14",
        "fuente_url": "https://www.bcn.cl/leychile/navegar?idNorma=6369",
        "verificado_el": "AAAA-MM-DD",
        "estado": "verificado",
        "vigencia_desde": "2003-10-01",
        "nota": ""
      }
    }
  }
  ```

- `estado` solo admite `verificado` (confirmado en esta fecha contra fuente oficial: BCN/
  LeyChile, SII, DT, Previred, Superintendencia de Pensiones, Diario Oficial, CMF, Banco
  Central) o `por_verificar`. Un dato recordado de memoria o tomado de una fuente
  secundaria es `por_verificar`. Si no se conoce el valor, `valor: null`: el script se
  detiene con `[VERIFICAR: ...]` en vez de calcular con un número inventado.
- Los valores que cambian mes a mes o año a año (UF, UTM, UTA, IPC, sueldo mínimo, topes
  imponibles, tasas AFP, tabla del impuesto único en pesos) **nunca se fijan** en el skill:
  se piden como argumento o como archivo de entrada del período y se anota de dónde salieron.
- En las referencias (`references/*.md`), toda cita legal indica cuerpo normativo y
  artículo. Lo que no se pudo comprobar contra la fuente oficial lleva el marcador visible
  `[VERIFICAR: antecedente pendiente y fuente necesaria]`. No se citan circulares,
  resoluciones, oficios ni sentencias que no se hayan abierto y leído.

## 2. Scripts

- Python 3.9+, **solo biblioteca estándar** (deben correr sin `pip install` en Windows,
  macOS, Linux y en la nube). Importan `comunes` desde la misma carpeta.
- Interfaz: `argparse`, con `--salida <carpeta>` para los archivos generados y `--help` útil.
- Entradas en CSV (se leen con `comunes.leer_csv`, que tolera `;`/`,`/tab, BOM y
  Windows-1252, y normaliza encabezados). Montos con `comunes.parse_monto`, RUT con
  `comunes.validar_rut`.
- Salidas: CSV con `comunes.escribir_csv` (abre directo en Excel) y un JSON de resultado
  con `comunes.emitir()`, que siempre incluye `ok`, `advertencias` y `archivos`.
- Códigos de salida: `0` correcto y cuadrado; `1` terminó con descuadres o partidas sin
  resolver (se detallan en el JSON); `2` error de uso o de datos.
- Cálculo en `Decimal`; pesos con `comunes.pesos()` (redondeo aritmético).
- Todo script **verifica su propia cuadratura** (debe = haber, total = suma de partes,
  saldo final = saldo inicial + movimientos) y la informa en el JSON. Un descuadre nunca
  se "ajusta" en silencio.
- Los scripts solo leen y calculan. No declaran, no pagan, no envían ni modifican nada en
  portales: eso exige instrucción expresa del usuario.

## 3. Pruebas

- `tests/test_<script>.py` con `unittest` (biblioteca estándar). Se corren con
  `python -m unittest discover -s tests` desde la carpeta del skill.
- Los datos de prueba son sintéticos, con RUT de dígito verificador válido y nombres
  ficticios. Los resultados esperados se calculan a mano en el test, no con el propio script.

## 4. Plan de cuentas

- `assets/plan_de_cuentas.csv` (`codigo;nombre;tipo;naturaleza`): `tipo` ∈ activo, pasivo,
  patrimonio, ingreso (ganancia), gasto (pérdida); `naturaleza` ∈ deudora, acreedora.
- Los scripts que generan asientos usan los códigos de este plan y aceptan `--plan` para
  sustituirlo por el del cliente.

## 5. Formato del libro diario (intercambio entre scripts)

CSV `fecha;comprobante;cuenta;glosa;debe;haber` más columnas opcionales `nombre_cuenta`,
`rut`, `documento`, `centro_costo`. Un comprobante es el conjunto de líneas que comparten
`comprobante`; cada comprobante debe cuadrar.
