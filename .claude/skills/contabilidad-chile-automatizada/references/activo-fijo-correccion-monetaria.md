# Activo fijo, depreciación y corrección monetaria

Flujo para llevar el registro de activo fijo de un cliente con `scripts/activo_fijo.py`:
cuadro de depreciación mensual y anual, saldos por activo, asiento de depreciación y, para
quienes están obligados, corrección monetaria del art. 41 N° 2 de la Ley sobre Impuesto a
la Renta (LIR, DL 824 de 1974, art. 1°). El script solo calcula; elegir el régimen de
depreciación, contabilizar y declarar queda a decisión del usuario.

Estado de las fuentes: lo marcado **(verificado)** se confirmó el 2026-12-20 en documentos
de sii.cl (resoluciones, circulares, oficios, preguntas frecuentes), no en el texto
consolidado de la LIR en bcn.cl, que no se pudo abrir; el resto lleva `[VERIFICAR: ...]`.
El detalle está en `parametros/activo_fijo.json`, y el script repite en `advertencias`
cada parámetro no confirmado que usó.

[VERIFICAR: la Ley 21.850 (D.O. 17.10.2026, vigente desde el 01.11.2026) modificó la LIR.
Los resúmenes consultados no mencionan cambios en depreciación ni en corrección monetaria,
pero su texto no se leyó: antes de un cierre anual, revisar en bcn.cl si tocó los arts. 31
N° 5 y 5 bis, 14 D y 41, o si creó un régimen transitorio de depreciación]

## 1. Primero: el régimen tributario del cliente

| Régimen | Depreciación tributaria | Corrección monetaria | Cómo correr el script |
|---|---|---|---|
| General, art. 14 A LIR (renta efectiva con contabilidad completa) | Normal o acelerada, art. 31 N° 5; opción del N° 5 bis si cumple el tope de ingresos | Obligado, art. 41 | `--regimen general_14a` con `--ipc` o `--factores` al cierre |
| Pro Pyme general, art. 14 D N° 3 | Instantánea e íntegra en el ejercicio de adquisición o fabricación **(verificado)** | Liberado **(verificado)** | `--regimen propyme_14d3`, método `instantanea_propyme`, sin IPC |
| Pro Pyme transparente, art. 14 D N° 8 | Tributa sobre ingresos percibidos y egresos pagados: el bien pagado se rebaja como egreso (la guía de renta del SII lo describe como depreciación instantánea) [VERIFICAR: texto del art. 14 D N° 8 en bcn.cl] | No aplica | `--regimen propyme_14d8`; el cuadro es solo control extracontable |

Notas:

- La liberación de corrección monetaria está en la letra c) del N° 3 de la letra D) del
  art. 14, según la Circular SII N° 62 de 2020 **(verificado)**. El Oficio SII N° 1996 de
  29.06.2022 trata la aplicación de corrección monetaria en el régimen Pro Pyme
  [VERIFICAR: su conclusión, en especial si la liberación es obligatoria; solo se vio en
  el índice de jurisprudencia del SII]. El script rechaza `--ipc` con `--regimen
  propyme_14d3` o `propyme_14d8`.
- En el régimen Pro Pyme el activo fijo se rebaja cuando está **pagado** (criterio de la
  Circular SII N° 62 de 2020): el script no controla el pago; revisarlo con el usuario.
- [VERIFICAR: letra exacta del art. 14 D N° 3 sobre depreciación instantánea, y que no
  haya cambiado con las leyes de 2025 y 2026; fuente: LIR vigente en bcn.cl]
- Para saber en qué régimen está el cliente y sus trámites en sii.cl, usar el skill
  `contador-experto-chile`; para el registro del régimen transparente,
  `registro-propyme-transparente-notrasnoches`.

## 2. Insumos que hay que pedir

1. **Registro de activos** en CSV (ver columnas abajo), con la factura de cada bien.
2. **Vida útil de cada bien**, tomada de la tabla vigente del SII: Resolución Exenta SII
   N° 43 de 26.12.2002, vigente desde el 01.01.2003 **(verificado)**, modificada entre
   otras por la Res. Ex. SII N° 56 de 09.06.2021, que agregó los vehículos eléctricos o
   híbridos con recarga exterior **(verificado)**. La tabla está en
   `sii.cl/valores_y_fechas/tabla_vida_util_activo_inmovilizado.html` y trae la vida
   normal y la acelerada. **El skill no reproduce la tabla ni supone vidas útiles**: sin
   vida útil el script se detiene. [VERIFICAR: modificaciones a la tabla posteriores a 2021, y
   criterio del SII para bienes que no figuran en ella (asimilación al más parecido)]
3. **Régimen tributario** y, si se usará el art. 31 N° 5 bis, el promedio anual de
   ingresos del giro de los tres ejercicios anteriores, en UF.
4. Para corrección monetaria: **IPC mensual** (INE) o los **porcentajes de corrección
   monetaria** del ejercicio publicados por el SII en "Valores y fechas". Nunca se fijan en
   el skill.
5. Si el cliente ya tiene historia: **saldos de apertura** por activo (valor bruto
   actualizado y depreciación acumulada al último cierre), tomados del balance anterior.

### Columnas del registro

| Columna | Obligatoria | Detalle |
|---|---|---|
| `codigo`, `descripcion` | sí | Código único por bien. |
| `cuenta` | para asientos de corrección monetaria | Cuenta del activo en el plan (1201 a 1206). |
| `fecha_adquisicion` | sí | Fecha de la factura. |
| `fecha_inicio_uso` | no | Si el bien entró en uso después de comprarse; por defecto, la de adquisición. |
| `valor_adquisicion` | sí | Costo neto activable. El IVA solo integra el costo si no es recuperable. |
| `vida_util_anios` o `vida_util_meses` | sí, salvo `no_deprecia` | Vida útil **normal** de la tabla del SII. |
| `valor_residual` | no | Por defecto 0. |
| `metodo` | no | `lineal` (defecto), `acelerada`, `31_5_bis`, `instantanea_propyme`, `no_deprecia`. |
| `condicion` | para acelerada y 5 bis | `nuevo`, `importado` o `usado`. |
| `vida_util_acelerada_anios` | recomendable en `acelerada` | La de la tabla del SII. |
| `fecha_baja` | no | Venta, retiro o castigo. |
| `fecha_saldo`, `valor_bruto_saldo`, `dep_acumulada_saldo`, `vida_restante_meses_saldo` | no | Saldos de apertura a un fin de mes; el cálculo parte desde ahí. |

Los encabezados admiten tildes y alias (`Fecha adquisición`, `Vida útil años`, `Costo`).
Ejemplo: `assets/ejemplos/activos_ejemplo.csv`.

## 3. Ejecución

```bash
# Mensual, a valores históricos (asiento del mes):
python3 scripts/activo_fijo.py --activos activos.csv --corte 2026-11-30 --salida af/2026-11/

# Cierre anual con corrección monetaria (régimen general):
python3 scripts/activo_fijo.py --activos activos.csv --corte 2026-12-31 \
  --regimen general_14a --ipc ipc.csv --salida af/2026-cierre/

# Pro Pyme general, depreciación instantánea:
python3 scripts/activo_fijo.py --activos activos.csv --corte 2026-12-31 \
  --regimen propyme_14d3 --salida af/2026/

# Art. 31 N° 5 bis:
python3 scripts/activo_fijo.py --activos activos.csv --corte 2026-12-31 \
  --regimen general_14a --promedio-ingresos-uf 60000 --ipc ipc.csv --salida af/2026/
```

Archivos de índices:

- `--ipc`: CSV `periodo;indice` (`2026-11;107,12`), con el índice de cada mes necesario. Si
  falta un mes, el script dice cuál y se detiene.
- `--factores`: CSV `ejercicio;mes;porcentaje` (`2026;0;3,5`) o `ejercicio;mes;factor`
  (`2026;0;1,035`) con la tabla anual del SII. `mes` es el de adquisición (1 a 12 o su
  nombre) y `0` o `Capital inicial` para los saldos que vienen del cierre anterior. Solo
  se usa en cierres al 31 de diciembre, donde prevalece sobre `--ipc`.
- En ambos archivos la coma o el punto únicos son decimales (`107,123` no es 107.123).
  Un factor fuera de rango (por ejemplo, un porcentaje puesto en la columna `factor`)
  detiene el script.

Otras opciones: `--historia-completa` (cuadro mensual desde el origen), `--cuenta-gasto`
(5207), `--cuenta-acumulada` (1290), `--cuenta-cm-abono` (4203), `--cuenta-cm-cargo`
(5301), `--plan`.

## 4. Qué calcula

### Modo histórico (sin `--ipc` ni `--factores`)

- Depreciación lineal mensual: acumulada al mes k = redondeo(base × k / n), con base =
  valor bruto − valor residual; la cuota del mes es la diferencia, de modo que el total
  nunca excede la base y el último mes absorbe el redondeo.
- Parte el mes de inicio de uso, contado como mes completo [VERIFICAR: criterio del SII de
  cuota proporcional a los meses de uso con toda fracción de mes como mes completo;
  parámetro `fraccion_de_mes_cuenta_como_mes_completo`].
- Salidas: `saldos_activos.csv`, `cuadro_mensual.csv` (año del corte), `cuadro_anual.csv`,
  `asiento_depreciacion.csv` (`DEP-AAAA-MM`: debe 5207, haber 1290) y `bajas.csv`.

### Modo corrección monetaria (art. 41 N° 2 LIR)

Por cada ejercicio, al 31 de diciembre y a la fecha de corte:

1. Valor bruto y depreciación acumulada de inicio se actualizan por la variación del IPC
   entre el último día del mes anterior al de adquisición y el último día del mes anterior
   al del balance **(verificado en el texto de la LIR publicado en sii.cl, art. 41 N° 2)**.
   Los saldos que vienen del cierre anterior usan el mes anterior a ese cierre (noviembre
   a noviembre) [VERIFICAR: art. 41 N° 1 inciso primero, al que remite el N° 2]. Un bien
   comprado en diciembre no se corrige en el cierre de ese año.
2. Depreciación del ejercicio = (valor bruto actualizado − depreciación acumulada
   actualizada − valor residual) × meses de uso del ejercicio / meses de vida restante.
3. La variación se redondea a un decimal y, si es negativa, se toma como cero.
   [VERIFICAR: ambos criterios en las instrucciones del SII; parámetros
   `cm_decimales_porcentaje` y `cm_variacion_negativa_es_cero`]
4. Los bienes totalmente depreciados no se corrigen; los terrenos (`no_deprecia`) sí.

Salidas: `cuadro_anual.csv` (con las columnas de corrección y el factor usado),
`saldos_activos.csv` y `asiento_cierre.csv` con dos comprobantes: `CM-AF-AAAA` (debe
cuenta del activo, haber 4203; debe 5301, haber 1290) y `DEP-AAAA` con la depreciación
**total del ejercicio**. Si durante el año se contabilizaron cuotas mensuales históricas,
el ajuste de cierre es la diferencia: rebajarlas antes de contabilizar.

## 5. Regímenes de depreciación (requisitos que valida el script)

- **Normal, art. 31 N° 5**: vida útil de la tabla del SII.
- **Acelerada, art. 31 N° 5**: un tercio de la vida útil normal, para bienes nuevos o
  internados **(verificado)**. No pueden acogerse los bienes con vida útil total inferior
  a 3 años **(verificado: Res. Ex. SII N° 43 de 2002 y Circular SII N° 6 de 2003; la Ley
  19.840 rebajó el umbral de 5 a 3 años)**. Si falta la vida acelerada del bien, el
  script divide por 3 y trunca a años enteros, como la tabla del SII (80 → 26, 7 → 2).
  El script rechaza bienes `usado` o bajo el mínimo y avisa si falta `condicion`.
  La diferencia entre depreciación acelerada y normal solo sirve para la primera
  categoría: para el art. 14 se considera la normal, y la diferencia se controla en el
  registro DDAN [VERIFICAR: redacción vigente del art. 31 N° 5 y norma del art. 14 letra
  A) que regula el registro DDAN; no se confirmó el numeral]. La columna
  `diferencia_con_depreciacion_normal` entrega ese dato por activo.
- **Art. 31 N° 5 bis** (bienes adquiridos o terminados de construir desde el 01.10.2014,
  **verificado**), según el promedio anual de ingresos del giro de los tres ejercicios
  anteriores:
  - hasta 25.000 UF: vida útil de 1 año, bienes nuevos o usados **(verificado: Circular
    SII N° 62 de 2014 y Oficio SII N° 3352 de 2016)**;
  - más de 25.000 y hasta 100.000 UF: un décimo de la vida útil, bienes nuevos o
    importados, sin considerar decimales y con mínimo de 1 año **(verificado, mismas
    fuentes)**;
  - sobre 100.000 UF no procede: rige el N° 5.
  La UF de conversión de los ingresos no la calcula el script: el usuario entrega el
  promedio en UF. [VERIFICAR: regla de conversión a UF, cómputo de relacionados y regla
  del capital efectivo para empresas sin operaciones en los ejercicios anteriores]
- **Instantánea Pro Pyme, art. 14 D N° 3**: 100 % en el ejercicio de adquisición o
  fabricación **(verificado)**. El script deja el bien en $1 [VERIFICAR: el valor de $1
  está confirmado en sii.cl solo para los regímenes transitorios de la Ley 21.210
  (Circular SII N° 11 de 2021); falta fuente para el régimen Pro Pyme. Parámetro
  `valor_registro_bien_depreciado_instantaneamente_pesos`].
- **Instantánea transitoria** (Ley 21.210, arts. 21 y 22 transitorios, y art. 22
  transitorio bis agregado por la Ley 21.256): según las preguntas frecuentes del SII,
  cubrieron adquisiciones desde el 01.10.2019 y terminaron entre fines de 2021 y fines de
  2022 según el régimen. **Opción desactivada**: no se confirmó un régimen vigente para
  adquisiciones de 2026. [VERIFICAR: fechas exactas de cada régimen y leyes posteriores,
  incluida la Ley 21.850 de 2026, que hayan repuesto la depreciación instantánea; fuente:
  sii.cl y bcn.cl] Para usarla hay que habilitar
  `instantanea_transitoria_habilitada` en el archivo de parámetros, tras verificar.

La elección entre normal, acelerada o 5 bis es una decisión tributaria del contribuyente
(afecta la renta líquida y los registros de rentas empresariales): Claude muestra el efecto
de cada alternativa, no elige.

## 6. Controles de cuadratura

El script verifica y reporta en `cuadratura`:

1. Valor neto = valor bruto − depreciación acumulada, por activo.
2. La depreciación acumulada no supera el valor depreciable.
3. Los bienes agotados quedan en su valor residual.
4. Continuidad: saldo inicial + corrección + depreciación = saldo final de cada ejercicio,
   y el cierre de un año es la apertura del siguiente.
5. Asiento con debe = haber y todas las líneas con cuenta válida del plan.

Controles manuales que debe hacer Claude con el usuario:

- Total de `valor_bruto` por cuenta = saldo de las cuentas 1201 a 1206 en el balance;
  total de `depreciacion_acumulada` = saldo de la 1290.
- Compras de activo fijo del RCV del período (skill `descargar-sii-rcv`) frente a las
  altas del registro: toda factura de activo fijo debe tener su fila.
- Depreciación del ejercicio del cuadro = cuenta 5207 del estado de resultados.
- Corrección monetaria de `--ipc` frente a los porcentajes publicados por el SII.

## 7. Bajas, mejoras y casos especiales

- **Baja o venta** (`fecha_baja`): se deprecia hasta el mes de la baja inclusive (criterio
  del script, coherente con contar la fracción de mes como mes completo); esa última
  cuota entra al asiento del mes de la baja. `bajas.csv` trae valor bruto, depreciación
  acumulada y valor libro. El asiento de venta depende del
  precio y de la factura (IVA de la venta de activo fijo): no se propone; lo define el
  usuario. Con corrección monetaria, el bien se actualiza hasta el mes anterior a la baja
  [VERIFICAR: regla del art. 41 LIR para bienes enajenados en el ejercicio].
- **Mejoras** que aumentan el valor o la vida útil: registrarlas como un activo nuevo con
  su propio código [VERIFICAR: criterio del SII sobre vida útil de las mejoras, pregunta
  frecuente 001_140_1396 en sii.cl].
- **Bienes en leasing**, intangibles, bienes de uso personal de socios y automóviles con
  restricción de gasto quedan fuera del script: requieren análisis del usuario.
- **Bien adquirido usado**: se registra a su valor de adquisición y se le asigna vida
  útil; no se registra en $1 [VERIFICAR: oficio del SII, visto en fuente secundaria].

## 8. Qué queda reservado al usuario

Elegir el método de depreciación; fijar la vida útil de bienes no listados; contabilizar
los asientos; llevar la diferencia de depreciación a la renta líquida imponible y a la
declaración anual (F22, vía `contador-experto-chile`); decidir el tratamiento de bajas.

## 9. Pruebas

`tests/test_activo_fijo.py`: ejemplo histórico completo, acelerada, 5 bis por tramo,
instantánea Pro Pyme, opción transitoria desactivada, saldo de apertura, corrección
monetaria en dos ejercicios con IPC y con porcentajes publicados, redondeo y variación
negativa, detención cuando un parámetro no tiene valor, y casos borde: baja en el mes de
corte, compra el 31 de diciembre, saldo de apertura en febrero bisiesto, corrección de un
bien comprado en diciembre, cierre con saldos de apertura y altas, índices con tres
decimales y registro vacío.
