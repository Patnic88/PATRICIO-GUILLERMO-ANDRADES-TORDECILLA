#!/usr/bin/env python3
"""Libros contables: validación del libro diario, libro mayor, balance de 8 columnas,
estados financieros, cierre/apertura y comparación de balances.

Uso (cada subcomando tiene su propio --help):

  python libros_contables.py validar  DIARIO.csv [OTRO.csv ...] --ejercicio 2026 --salida out/
  python libros_contables.py mayor    DIARIO.csv [...] [--desde F] [--hasta F] --salida out/
  python libros_contables.py balance  DIARIO.csv [...] [--desde F] [--hasta F] --salida out/
  python libros_contables.py estados  DIARIO.csv [...] [--desde F] [--hasta F] --empresa "X SpA" --salida out/
  python libros_contables.py cierre   DIARIO.csv [...] --ejercicio 2026 [--traspasar-resultado] --salida out/
  python libros_contables.py comparar BALANCE_BASE.csv BALANCE_ACTUAL.csv [--umbral-pct 10] --salida out/

Entradas: libro diario en CSV `fecha;comprobante;cuenta;glosa;debe;haber` (ver
references/convenciones.md) y plan de cuentas `codigo;nombre;tipo;naturaleza`.
Salidas: CSV (y HTML en `estados`) más un JSON con la cuadratura explícita.
Códigos de salida: 0 cuadrado, 1 con descuadres o partidas sin resolver, 2 error de datos.

El script solo lee y calcula; no contiene datos normativos (la fecha legal de cierre se
lee de parametros/contabilidad.json) ni ajusta descuadres.
"""
from __future__ import annotations

import argparse
import html
import re
from collections import OrderedDict, defaultdict
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import comunes as c

PLAN_POR_DEFECTO = c.RAIZ_SKILL / "assets" / "plan_de_cuentas.csv"
TIPOS_BALANCE = ("activo", "pasivo", "patrimonio")
TIPOS_RESULTADO = ("ingreso", "gasto")
CERO = Decimal(0)

# Problemas que impiden calcular (los demás se informan y el cálculo continúa).
ESTRUCTURALES = ("fecha_invalida", "monto_invalido", "cuenta_vacia", "comprobante_vacio")

ALIAS = {
    "fecha": ("fecha", "fecha_comprobante", "fecha_asiento"),
    "comprobante": ("comprobante", "n_comprobante", "nro_comprobante", "numero_comprobante",
                    "num_comprobante", "asiento", "n_asiento", "numero"),
    "cuenta": ("cuenta", "codigo_cuenta", "cod_cuenta", "codigo"),
    "glosa": ("glosa", "descripcion", "detalle", "concepto"),
    "debe": ("debe", "debito", "debitos", "cargo", "cargos"),
    "haber": ("haber", "credito", "creditos", "abono", "abonos"),
}
OPCIONALES = ("nombre_cuenta", "rut", "documento", "centro_costo")
# Sinónimos habituales del tipo de cuenta en planes exportados de otros sistemas.
SINONIMOS_TIPO = {"activos": "activo", "pasivos": "pasivo", "capital": "patrimonio",
                  "ingresos": "ingreso", "ganancia": "ingreso", "ganancias": "ingreso",
                  "gastos": "gasto", "perdida": "gasto", "perdidas": "gasto",
                  "egreso": "gasto", "egresos": "gasto", "costo": "gasto", "costos": "gasto"}


# ---------------------------------------------------------------- utilidades
def num(d):
    """Decimal -> int si es entero; si no, texto decimal sin notación científica."""
    d = Decimal(d)
    return int(d) if d == d.to_integral_value() else format(d.normalize(), "f")


def _col(fila: dict, campo: str, obligatorio: bool = True):
    return c.columna(fila, *ALIAS[campo], obligatorio=obligatorio, defecto="")


def cargar_plan(ruta) -> "OrderedDict[str, dict]":
    filas = c.leer_csv(ruta)
    if not filas:
        raise c.ErrorDatos(f"El plan de cuentas {ruta} está vacío")
    plan: "OrderedDict[str, dict]" = OrderedDict()
    for f in filas:
        cod = c.columna(f, "codigo", "cuenta", "codigo_cuenta").strip()
        if not cod:
            continue
        tipo = c.normalizar(c.columna(f, "tipo"))
        tipo = SINONIMOS_TIPO.get(tipo, tipo)
        nat = c.normalizar(c.columna(f, "naturaleza", obligatorio=False, defecto=""))
        if tipo not in TIPOS_BALANCE + TIPOS_RESULTADO:
            raise c.ErrorDatos(f"Plan de cuentas: la cuenta {cod} tiene tipo {tipo!r}; "
                               f"debe ser activo, pasivo, patrimonio, ingreso o gasto")
        if nat not in ("deudora", "acreedora"):
            nat = "deudora" if tipo in ("activo", "gasto") else "acreedora"
        if cod in plan:
            raise c.ErrorDatos(f"Plan de cuentas: código duplicado {cod}")
        plan[cod] = {"nombre": c.columna(f, "nombre", "nombre_cuenta", obligatorio=False),
                     "tipo": tipo, "naturaleza": nat}
    return plan


def cargar_configuracion(directorio=None) -> tuple[dict, dict]:
    datos = c.cargar_parametros("contabilidad", directorio)
    conf = datos.get("configuracion")
    if not isinstance(conf, dict):
        raise c.ErrorDatos("parametros/contabilidad.json no trae el bloque 'configuracion'")
    return datos, conf


def rango_ejercicio(anio: int, datos: dict, advertencias: list) -> tuple[date, date]:
    """Inicio y término del ejercicio comercial según la fecha legal de cierre."""
    dia = int(c.parametro(datos, "dia_cierre_ejercicio", advertencias))
    mes = int(c.parametro(datos, "mes_cierre_ejercicio", advertencias))
    try:
        fin = date(anio, mes, dia)
        inicio = date(anio - 1, mes, dia) + timedelta(days=1)
    except ValueError as e:
        raise c.ErrorDatos(f"Fecha de cierre inválida en parámetros ({dia}/{mes}): {e}") from e
    return inicio, fin


# ---------------------------------------------------------------- lectura del diario
def cargar_diarios(rutas) -> tuple[list[dict], list[dict], list[str]]:
    """Lee uno o más libros diario. Devuelve (líneas, problemas, advertencias).

    Cada línea: archivo, fila, fecha, comprobante, clave (archivo, comprobante), cuenta,
    glosa, debe, haber y columnas opcionales. No descarta nada en silencio: lo que no
    se puede interpretar queda en `problemas`.
    """
    lineas, problemas, advertencias = [], [], []
    vistos: dict[str, str] = {}
    for ruta in rutas:
        ruta = Path(ruta)
        if not ruta.exists():
            raise c.ErrorDatos(f"No existe el archivo {ruta}")
        filas = c.leer_csv(ruta)
        archivo = ruta.name
        if not filas:
            advertencias.append(f"{archivo}: sin líneas de datos")
            continue
        for campo in ("fecha", "comprobante", "cuenta", "debe", "haber"):
            _col(filas[0], campo)      # levanta ErrorDatos si falta la columna
        fecha_comp: dict[str, date] = {}
        heredadas = omitidas = con_decimales = 0
        for i, f in enumerate(filas, start=1):
            comp = _col(f, "comprobante").strip()
            cuenta = _col(f, "cuenta").strip()
            t_fecha, t_debe, t_haber = _col(f, "fecha"), _col(f, "debe"), _col(f, "haber")

            def problema(tipo, detalle):
                problemas.append({"tipo": tipo, "archivo": archivo, "fila": i,
                                  "comprobante": comp, "cuenta": cuenta, "detalle": detalle})

            if not comp and not cuenta:
                omitidas += 1          # fila de totales o de separación
                continue
            fecha = None
            if t_fecha.strip():
                try:
                    fecha = c.parse_fecha(t_fecha)
                except (c.ErrorDatos, ValueError):
                    problema("fecha_invalida", f"fecha no reconocida: {t_fecha!r}")
            elif comp in fecha_comp:
                fecha, heredadas = fecha_comp[comp], heredadas + 1
            else:
                problema("fecha_invalida", "línea sin fecha")
            if fecha and comp:
                fecha_comp.setdefault(comp, fecha)
            try:
                debe, haber = c.parse_monto(t_debe), c.parse_monto(t_haber)
            except c.ErrorDatos as e:
                problema("monto_invalido", str(e))
                debe = haber = CERO
            if debe != debe.to_integral_value() or haber != haber.to_integral_value():
                con_decimales += 1
            if not cuenta:
                problema("cuenta_vacia", "línea sin código de cuenta")
            if not comp:
                problema("comprobante_vacio", "línea sin número de comprobante")
            linea = {"archivo": archivo, "fila": i, "fecha": fecha, "comprobante": comp,
                     "clave": (archivo, comp), "cuenta": cuenta,
                     "glosa": _col(f, "glosa", obligatorio=False), "debe": debe, "haber": haber}
            for op in OPCIONALES:
                linea[op] = f.get(op, "")
            lineas.append(linea)
        if heredadas:
            advertencias.append(f"{archivo}: {heredadas} línea(s) sin fecha tomaron la fecha de "
                                f"la primera línea de su comprobante")
        if con_decimales:
            advertencias.append(f"{archivo}: {con_decimales} línea(s) con montos con decimales; la "
                                f"contabilidad en pesos no lleva fracciones: revise el separador "
                                f"decimal o de miles del archivo de origen")
        if omitidas:
            advertencias.append(f"{archivo}: se omitieron {omitidas} fila(s) sin comprobante ni "
                                f"cuenta (totales o separadores)")
        for comp in fecha_comp:
            if comp in vistos and vistos[comp] != archivo:
                advertencias.append(f"El comprobante {comp!r} aparece en {vistos[comp]} y en "
                                    f"{archivo}; se tratan como comprobantes distintos")
            vistos.setdefault(comp, archivo)
    return lineas, problemas, advertencias


def revisar_lineas(lineas, plan) -> list[dict]:
    """Controles línea a línea y por comprobante que no impiden calcular."""
    problemas = []

    def problema(tipo, l, detalle):
        problemas.append({"tipo": tipo, "archivo": l["archivo"], "fila": l["fila"],
                          "comprobante": l["comprobante"], "cuenta": l["cuenta"],
                          "detalle": detalle})

    for l in lineas:
        if l["debe"] < 0 or l["haber"] < 0:
            problema("monto_negativo", l, "monto negativo: registre el movimiento en la "
                     "columna contraria (p. ej. notas de crédito como reverso)")
        if l["debe"] != 0 and l["haber"] != 0:
            problema("debe_y_haber", l, f"línea con debe ({num(l['debe'])}) y haber "
                     f"({num(l['haber'])}) simultáneos")
        if l["debe"] == 0 and l["haber"] == 0:
            problema("linea_en_cero", l, "línea con debe y haber en cero")
        if l["cuenta"] and l["cuenta"] not in plan:
            problema("cuenta_inexistente", l, f"la cuenta {l['cuenta']} no está en el plan")
    for clave, ls in agrupar(lineas).items():
        debe, haber = sum(x["debe"] for x in ls), sum(x["haber"] for x in ls)
        if debe != haber:
            problema("comprobante_descuadrado", ls[0],
                     f"debe {num(debe)} ≠ haber {num(haber)} (diferencia {num(debe - haber)})")
        if len(ls) < 2:
            problema("comprobante_una_linea", ls[0], "comprobante con una sola línea")
    return problemas


def agrupar(lineas) -> "OrderedDict[tuple, list]":
    grupos: "OrderedDict[tuple, list]" = OrderedDict()
    for l in lineas:
        grupos.setdefault(l["clave"], []).append(l)
    return grupos


def revisar_correlatividad(lineas) -> list[dict]:
    """Saltos, comprobantes partidos y desorden cronológico, por archivo y serie.

    Una serie es el prefijo no numérico del comprobante ('V-0012' -> serie 'V-').
    """
    obs = []
    por_archivo: "OrderedDict[str, list]" = OrderedDict()
    for l in lineas:
        if l["comprobante"]:
            por_archivo.setdefault(l["archivo"], []).append(l)
    for archivo, ls in por_archivo.items():
        orden, anterior = [], None
        for l in ls:                      # comprobantes en orden de aparición
            if l["comprobante"] != anterior:
                orden.append(l)
                anterior = l["comprobante"]
        vistos = set()
        for l in orden:
            if l["comprobante"] in vistos:
                obs.append({"tipo": "comprobante_no_contiguo", "archivo": archivo,
                            "fila": l["fila"], "comprobante": l["comprobante"], "cuenta": "",
                            "detalle": "las líneas del comprobante no están juntas"})
            vistos.add(l["comprobante"])
        series: dict[str, dict[int, dict]] = defaultdict(dict)
        for l in orden:
            m = re.fullmatch(r"(.*?)(\d+)", l["comprobante"])
            if m:
                series[m[1]].setdefault(int(m[2]), l)
        for prefijo, numeros in series.items():
            ordenados = sorted(numeros)
            for a, b in zip(ordenados, ordenados[1:]):
                if b - a > 1:
                    faltan = f"{prefijo}{a + 1}" if b - a == 2 else f"{prefijo}{a + 1} a {prefijo}{b - 1}"
                    obs.append({"tipo": "salto_correlativo", "archivo": archivo,
                                "fila": numeros[b]["fila"], "comprobante": numeros[b]["comprobante"],
                                "cuenta": "", "detalle": f"falta(n) comprobante(s) {faltan}"})
                fa, fb = numeros[a]["fecha"], numeros[b]["fecha"]
                if fa and fb and fb < fa:
                    obs.append({"tipo": "orden_cronologico", "archivo": archivo,
                                "fila": numeros[b]["fila"], "comprobante": numeros[b]["comprobante"],
                                "cuenta": "", "detalle": f"fecha {fb} anterior a la del comprobante "
                                f"{numeros[a]['comprobante']} ({fa})"})
    for clave, ls in agrupar(lineas).items():
        fechas = sorted({l["fecha"] for l in ls if l["fecha"]})
        if len(fechas) > 1:
            obs.append({"tipo": "fechas_distintas", "archivo": clave[0], "fila": ls[0]["fila"],
                        "comprobante": clave[1], "cuenta": "",
                        "detalle": f"el comprobante tiene líneas entre {fechas[0]} y {fechas[-1]}"})
    return obs


def filtrar(lineas, desde=None, hasta=None):
    return [l for l in lineas
            if (desde is None or l["fecha"] >= desde) and (hasta is None or l["fecha"] <= hasta)]


def saldos_por_cuenta(lineas) -> dict[str, list]:
    s: dict[str, list] = {}
    for l in lineas:
        par = s.setdefault(l["cuenta"], [CERO, CERO])
        par[0] += l["debe"]
        par[1] += l["haber"]
    return s


def orden_cuentas(cuentas, plan) -> list[str]:
    posicion = {cod: i for i, cod in enumerate(plan)}
    return sorted(cuentas, key=lambda x: (0, posicion[x], x) if x in posicion else (1, 0, x))


def preparar(args, advertencias) -> tuple[list[dict], dict, list[dict]]:
    """Carga común de mayor/balance/estados/cierre: detiene si hay errores estructurales
    y devuelve (líneas, plan, problemas no estructurales)."""
    plan = cargar_plan(args.plan)
    lineas, problemas, adv = cargar_diarios(args.diarios)
    advertencias.extend(adv)
    graves = [p for p in problemas if p["tipo"] in ESTRUCTURALES]
    if graves:
        muestra = "; ".join(f"{p['archivo']} fila {p['fila']}: {p['detalle']}" for p in graves[:5])
        raise c.ErrorDatos(f"El diario tiene {len(graves)} línea(s) que no se pueden interpretar "
                           f"({muestra}). Ejecute primero el subcomando 'validar'.")
    if not lineas:
        raise c.ErrorDatos("No hay líneas de diario que procesar")
    otros = revisar_lineas(lineas, plan)
    if otros:
        conteo = defaultdict(int)
        for p in otros:
            conteo[p["tipo"]] += 1
        advertencias.append("El diario tiene observaciones (" + ", ".join(
            f"{k}: {v}" for k, v in sorted(conteo.items())) + "). Revise con 'validar'.")
    return lineas, plan, otros


def descuadres_de(problemas) -> list[dict]:
    return [p for p in problemas if p["tipo"] == "comprobante_descuadrado"]


def fecha_arg(valor):
    return c.parse_fecha(valor) if valor else None


# ---------------------------------------------------------------- validar
def cmd_validar(args) -> int:
    advertencias: list[str] = []
    plan = cargar_plan(args.plan)
    lineas, problemas, adv = cargar_diarios(args.diarios)
    advertencias.extend(adv)
    if not lineas:
        raise c.ErrorDatos("No hay líneas de diario que validar (archivo vacío o solo con "
                           "encabezados): " + ", ".join(Path(r).name for r in args.diarios))
    desde, hasta = fecha_arg(args.desde), fecha_arg(args.hasta)
    if args.ejercicio:
        datos, _ = cargar_configuracion(args.parametros_dir)
        ini, fin = rango_ejercicio(args.ejercicio, datos, advertencias)
        desde, hasta = desde or ini, hasta or fin
    problemas += revisar_lineas(lineas, plan)
    if desde or hasta:
        for l in lineas:
            if l["fecha"] and ((desde and l["fecha"] < desde) or (hasta and l["fecha"] > hasta)):
                problemas.append({"tipo": "fuera_de_ejercicio", "archivo": l["archivo"],
                                  "fila": l["fila"], "comprobante": l["comprobante"],
                                  "cuenta": l["cuenta"],
                                  "detalle": f"fecha {l['fecha']} fuera del rango "
                                             f"{desde or '...'} a {hasta or '...'}"})
    else:
        advertencias.append("No se indicó --ejercicio ni --desde/--hasta: no se revisó que las "
                            "fechas estén dentro del ejercicio")
    observaciones = revisar_correlatividad(lineas)
    if args.estricto:
        problemas += observaciones
        observaciones = []
    problemas.sort(key=lambda p: (p["archivo"], p["fila"], p["tipo"]))
    total_debe, total_haber = sum(l["debe"] for l in lineas), sum(l["haber"] for l in lineas)
    conteo: dict[str, int] = defaultdict(int)
    for p in problemas:
        conteo[p["tipo"]] += 1
    conteo_obs: dict[str, int] = defaultdict(int)
    for o in observaciones:
        conteo_obs[o["tipo"]] += 1
    if observaciones:
        advertencias.append("Correlatividad: " + ", ".join(
            f"{k}: {v}" for k, v in sorted(conteo_obs.items())) + " (ver observaciones)")
    archivos = []
    if args.salida:
        campos = ["severidad", "tipo", "archivo", "fila", "comprobante", "cuenta", "detalle"]
        filas = [dict(p, severidad="error") for p in problemas] + \
                [dict(o, severidad="observacion") for o in observaciones]
        archivos.append(str(c.escribir_csv(Path(args.salida) / "validacion_diario.csv", filas, campos)))
    resultado = {
        "ok": not problemas,
        "subcomando": "validar",
        "rango_revisado": {"desde": desde, "hasta": hasta},
        "lineas": len(lineas),
        "comprobantes": len(agrupar(lineas)),
        "cuadratura": {"total_debe": num(total_debe), "total_haber": num(total_haber),
                       "diferencia": num(total_debe - total_haber),
                       "cuadra": total_debe == total_haber},
        "errores_por_tipo": dict(sorted(conteo.items())),
        "errores": problemas,
        "observaciones": observaciones,
        "advertencias": advertencias,
        "archivos": archivos,
    }
    return c.emitir(resultado, args.salida, "resultado_validar.json")


# ---------------------------------------------------------------- mayor
def cmd_mayor(args) -> int:
    advertencias: list[str] = []
    lineas, plan, problemas = preparar(args, advertencias)
    desde, hasta = fecha_arg(args.desde), fecha_arg(args.hasta)
    previas = [l for l in lineas if desde and l["fecha"] < desde]
    periodo = filtrar(lineas, desde, hasta)
    iniciales = {k: v[0] - v[1] for k, v in saldos_por_cuenta(previas).items()}
    por_cuenta: dict[str, list] = defaultdict(list)
    for pos, l in enumerate(periodo):
        por_cuenta[l["cuenta"]].append((l["fecha"], pos, l))
    filas, resumen = [], []
    total_debe = total_haber = CERO
    for cuenta in orden_cuentas(set(por_cuenta) | {k for k, v in iniciales.items() if v}, plan):
        nombre = plan.get(cuenta, {}).get("nombre", "")
        saldo = inicial = iniciales.get(cuenta, CERO)
        if desde:
            filas.append({"cuenta": cuenta, "nombre_cuenta": nombre, "fecha": desde,
                          "comprobante": "", "glosa": "Saldo anterior", "debe": "", "haber": "",
                          "saldo": num(abs(saldo)), "tipo_saldo": tipo_saldo(saldo)})
        debe = haber = CERO
        for _, _, l in sorted(por_cuenta.get(cuenta, []), key=lambda t: (t[0], t[1])):
            saldo += l["debe"] - l["haber"]
            debe, haber = debe + l["debe"], haber + l["haber"]
            filas.append({"cuenta": cuenta, "nombre_cuenta": nombre, "fecha": l["fecha"],
                          "comprobante": l["comprobante"], "glosa": l["glosa"],
                          "debe": num(l["debe"]), "haber": num(l["haber"]),
                          "saldo": num(abs(saldo)), "tipo_saldo": tipo_saldo(saldo),
                          "documento": l.get("documento", ""), "rut": l.get("rut", "")})
        total_debe, total_haber = total_debe + debe, total_haber + haber
        resumen.append({"cuenta": cuenta, "nombre": nombre, "saldo_anterior": num(inicial),
                        "debe": num(debe), "haber": num(haber), "saldo": num(saldo),
                        "tipo_saldo": tipo_saldo(saldo), "movimientos": len(por_cuenta.get(cuenta, []))})
    diario_debe, diario_haber = sum(l["debe"] for l in periodo), sum(l["haber"] for l in periodo)
    suma_saldos = sum(Decimal(r["saldo"]) for r in resumen)
    suma_iniciales = sum(iniciales.values(), CERO)
    cuadratura = {
        "total_debe_mayor": num(total_debe), "total_haber_mayor": num(total_haber),
        "total_debe_diario": num(diario_debe), "total_haber_diario": num(diario_haber),
        "mayor_igual_diario": total_debe == diario_debe and total_haber == diario_haber,
        "debe_igual_haber": total_debe == total_haber,
        "suma_saldos_finales": num(suma_saldos),
        "saldo_final_igual_inicial_mas_movimientos":
            suma_saldos == suma_iniciales + total_debe - total_haber,
    }
    archivos = []
    if args.salida:
        campos = ["cuenta", "nombre_cuenta", "fecha", "comprobante", "glosa", "debe", "haber",
                  "saldo", "tipo_saldo", "documento", "rut"]
        archivos.append(str(c.escribir_csv(Path(args.salida) / "libro_mayor.csv", filas, campos)))
    descuadres = descuadres_de(problemas)
    resultado = {
        "ok": (cuadratura["mayor_igual_diario"] and cuadratura["debe_igual_haber"]
               and cuadratura["saldo_final_igual_inicial_mas_movimientos"] and not descuadres),
        "subcomando": "mayor", "rango": {"desde": desde, "hasta": hasta},
        "cuadratura": cuadratura, "comprobantes_descuadrados": descuadres,
        "cuentas": resumen, "advertencias": advertencias, "archivos": archivos,
    }
    return c.emitir(resultado, args.salida, "resultado_mayor.json")


def tipo_saldo(saldo) -> str:
    return "deudor" if saldo > 0 else "acreedor" if saldo < 0 else "saldado"


# ---------------------------------------------------------------- balance de 8 columnas
COLUMNAS_8 = ("debitos", "creditos", "saldo_deudor", "saldo_acreedor",
              "activo", "pasivo", "perdida", "ganancia")


def construir_balance(saldos: dict, plan: dict) -> dict:
    """Balance de comprobación y de saldos (8 columnas) a partir de débitos y créditos
    por cuenta. No lee archivos: es la función que prueban los tests."""
    filas, sin_plan = [], []
    tot = {k: CERO for k in COLUMNAS_8}
    for cuenta in orden_cuentas(saldos, plan):
        debe, haber = saldos[cuenta]
        fila = {k: CERO for k in COLUMNAS_8}
        fila["debitos"], fila["creditos"] = debe, haber
        fila["saldo_deudor"] = max(debe - haber, CERO)
        fila["saldo_acreedor"] = max(haber - debe, CERO)
        info = plan.get(cuenta)
        if info is None:
            sin_plan.append(cuenta)
        elif info["tipo"] in TIPOS_BALANCE:
            fila["activo"], fila["pasivo"] = fila["saldo_deudor"], fila["saldo_acreedor"]
        else:
            fila["perdida"], fila["ganancia"] = fila["saldo_deudor"], fila["saldo_acreedor"]
        for k in COLUMNAS_8:
            tot[k] += fila[k]
        filas.append(dict(fila, cuenta=cuenta, nombre=(info or {}).get("nombre", ""),
                          tipo=(info or {}).get("tipo", "")))
    resultado = tot["ganancia"] - tot["perdida"]          # > 0 utilidad, < 0 pérdida
    resultado_inventario = tot["activo"] - tot["pasivo"]
    fila_res = {k: CERO for k in COLUMNAS_8}
    if resultado > 0:
        fila_res["perdida"] = resultado
    else:
        fila_res["ganancia"] = -resultado
    if resultado_inventario > 0:
        fila_res["pasivo"] = resultado_inventario
    else:
        fila_res["activo"] = -resultado_inventario
    iguales = {k: tot[k] + fila_res[k] for k in COLUMNAS_8}
    igualdades = {
        "1_debitos_igual_creditos": tot["debitos"] == tot["creditos"],
        "2_saldos_deudores_igual_acreedores": tot["saldo_deudor"] == tot["saldo_acreedor"],
        "3_resultado_inventario_igual_resultado_perdidas_y_ganancias":
            resultado_inventario == resultado,
        "4_sumas_iguales_activo_pasivo_y_perdida_ganancia":
            iguales["activo"] == iguales["pasivo"] and iguales["perdida"] == iguales["ganancia"]
            and resultado_inventario == resultado,
    }
    return {"filas": filas, "sumas": tot, "fila_resultado": fila_res, "sumas_iguales": iguales,
            "resultado": resultado, "resultado_inventario": resultado_inventario,
            "igualdades": igualdades, "cuentas_sin_plan": sin_plan,
            "cuadra": all(igualdades.values()) and not sin_plan}


def filas_csv_balance(b: dict) -> list[dict]:
    filas = [dict({k: num(f[k]) for k in COLUMNAS_8}, cuenta=f["cuenta"], nombre=f["nombre"])
             for f in b["filas"]]
    etiqueta = "UTILIDAD DEL EJERCICIO" if b["resultado"] > 0 else \
        "PÉRDIDA DEL EJERCICIO" if b["resultado"] < 0 else "RESULTADO DEL EJERCICIO"
    filas.append(dict({k: num(b["sumas"][k]) for k in COLUMNAS_8}, cuenta="", nombre="SUMAS"))
    filas.append(dict({k: num(b["fila_resultado"][k]) for k in COLUMNAS_8}, cuenta="", nombre=etiqueta))
    filas.append(dict({k: num(b["sumas_iguales"][k]) for k in COLUMNAS_8}, cuenta="",
                      nombre="SUMAS IGUALES"))
    return filas


def cmd_balance(args) -> int:
    advertencias: list[str] = []
    lineas, plan, problemas = preparar(args, advertencias)
    desde, hasta = fecha_arg(args.desde), fecha_arg(args.hasta)
    if desde:
        advertencias.append("Con --desde el balance muestra solo los movimientos del rango: las "
                            "columnas de activo y pasivo no incluyen saldos anteriores a esa fecha")
    periodo = filtrar(lineas, desde, hasta)
    if not periodo:
        raise c.ErrorDatos("No hay movimientos en el rango indicado")
    b = construir_balance(saldos_por_cuenta(periodo), plan)
    if b["cuentas_sin_plan"]:
        advertencias.append("Cuentas con movimiento que no están en el plan (no se pudieron "
                            "clasificar): " + ", ".join(b["cuentas_sin_plan"]))
    archivos = []
    if args.salida:
        campos = ["cuenta", "nombre"] + list(COLUMNAS_8)
        archivos.append(str(c.escribir_csv(Path(args.salida) / "balance_8_columnas.csv",
                                           filas_csv_balance(b), campos)))
    descuadres = descuadres_de(problemas)
    resultado = {
        "ok": b["cuadra"] and not descuadres,
        "subcomando": "balance", "rango": {"desde": desde, "hasta": hasta},
        "cuentas": len(b["filas"]),
        "sumas": {k: num(v) for k, v in b["sumas"].items()},
        "resultado_del_ejercicio": num(b["resultado"]),
        "tipo_resultado": "utilidad" if b["resultado"] > 0 else "pérdida" if b["resultado"] < 0 else "cero",
        "sumas_iguales": {k: num(v) for k, v in b["sumas_iguales"].items()},
        "cuadratura": dict(b["igualdades"],
                           resultado_por_inventario=num(b["resultado_inventario"]),
                           resultado_por_perdidas_y_ganancias=num(b["resultado"])),
        "cuentas_sin_plan": b["cuentas_sin_plan"],
        "comprobantes_descuadrados": descuadres,
        "advertencias": advertencias, "archivos": archivos,
    }
    return c.emitir(resultado, args.salida, "resultado_balance.json")


# ---------------------------------------------------------------- estados financieros
SECCIONES_BALANCE = OrderedDict([
    ("activo_corriente", "Activo corriente"), ("activo_no_corriente", "Activo no corriente"),
    ("pasivo_corriente", "Pasivo corriente"), ("pasivo_no_corriente", "Pasivo no corriente"),
    ("patrimonio", "Patrimonio")])
SECCIONES_RESULTADO = OrderedDict([
    ("ingresos_explotacion", "Ingresos de explotación"),
    ("costos_explotacion", "Costos de explotación"),
    ("gastos_administracion_ventas", "Gastos de administración y ventas"),
    ("otros_ingresos", "Otros ingresos"), ("otros_egresos", "Otros egresos"),
    ("impuesto_renta", "Impuesto a la renta")])
# Sección supletoria cuando ningún prefijo de la configuración calza con la cuenta.
SUPLETORIA = {"activo": "activo_corriente", "pasivo": "pasivo_corriente", "patrimonio": "patrimonio",
              "ingreso": "otros_ingresos", "gasto": "otros_egresos"}


def seccion_de(cuenta: str, tipo: str, reglas: list, validas, advertencias: list) -> str:
    mejor = None
    for r in reglas:
        p = str(r.get("prefijo", ""))
        if p and cuenta.startswith(p) and (mejor is None or len(p) > len(mejor[0])):
            mejor = (p, r.get("seccion"))
    grupo = "activo" if mejor and str(mejor[1]).startswith("activo") else \
        "pasivo_patrimonio" if mejor and mejor[1] in SECCIONES_BALANCE else None
    coherente = mejor and mejor[1] in validas and (
        tipo in TIPOS_RESULTADO or (grupo == "activo") == (tipo == "activo"))
    if coherente:
        return mejor[1]
    aviso = (f"La cuenta {cuenta} ({tipo}) no calza con ningún prefijo de clasificación "
             f"coherente con su tipo; se presenta en '{SUPLETORIA[tipo]}'. Revise "
             f"parametros/contabilidad.json")
    if aviso not in advertencias:
        advertencias.append(aviso)
    return SUPLETORIA[tipo]


def construir_estados(lineas, plan, conf, desde, hasta, advertencias) -> dict:
    """Estado de resultados (movimientos desde..hasta) y balance clasificado (saldos
    acumulados hasta `hasta`)."""
    acumulado = saldos_por_cuenta(filtrar(lineas, None, hasta))
    periodo = saldos_por_cuenta(filtrar(lineas, desde, hasta))
    sin_plan = sorted(k for k in acumulado if k not in plan)

    def resultado_de(saldos):
        secciones = OrderedDict((k, []) for k in SECCIONES_RESULTADO)
        for cuenta in orden_cuentas(saldos, plan):
            info = plan.get(cuenta)
            if not info or info["tipo"] not in TIPOS_RESULTADO:
                continue
            debe, haber = saldos[cuenta]
            monto = haber - debe          # ingresos positivos, gastos negativos
            if monto == 0:
                continue
            sec = seccion_de(cuenta, info["tipo"], conf.get("clasificacion_resultados", []),
                             SECCIONES_RESULTADO, advertencias)
            secciones[sec].append({"cuenta": cuenta, "nombre": info["nombre"], "monto": monto})
        return secciones

    er = resultado_de(periodo)
    tot_er = {k: sum((x["monto"] for x in v), CERO) for k, v in er.items()}
    margen_bruto = tot_er["ingresos_explotacion"] + tot_er["costos_explotacion"]
    resultado_operacional = margen_bruto + tot_er["gastos_administracion_ventas"]
    antes_impuesto = resultado_operacional + tot_er["otros_ingresos"] + tot_er["otros_egresos"]
    resultado_periodo = antes_impuesto + tot_er["impuesto_renta"]
    resultado_acumulado = sum((v for v in (
        {k: sum((x["monto"] for x in s), CERO) for k, s in resultado_de(acumulado).items()}
    ).values()), CERO)

    bc = OrderedDict((k, []) for k in SECCIONES_BALANCE)
    contrarios = []
    for cuenta in orden_cuentas(acumulado, plan):
        info = plan.get(cuenta)
        if not info or info["tipo"] not in TIPOS_BALANCE:
            continue
        debe, haber = acumulado[cuenta]
        neto = debe - haber
        if neto == 0:
            continue
        sec = seccion_de(cuenta, info["tipo"], conf.get("clasificacion_balance", []),
                         SECCIONES_BALANCE, advertencias)
        monto = neto if info["tipo"] == "activo" else -neto
        bc[sec].append({"cuenta": cuenta, "nombre": info["nombre"], "monto": monto})
        if (neto > 0) != (info["naturaleza"] == "deudora"):
            contrarios.append({"cuenta": cuenta, "nombre": info["nombre"], "saldo": neto,
                               "naturaleza": info["naturaleza"]})
    if resultado_acumulado != 0:
        bc["patrimonio"].append({"cuenta": "", "monto": resultado_acumulado,
                                 "nombre": "Resultado del ejercicio (cuentas de resultado sin cerrar)"})
    tot_bc = {k: sum((x["monto"] for x in v), CERO) for k, v in bc.items()}
    total_activos = tot_bc["activo_corriente"] + tot_bc["activo_no_corriente"]
    total_pasivos = tot_bc["pasivo_corriente"] + tot_bc["pasivo_no_corriente"]
    total_pas_pat = total_pasivos + tot_bc["patrimonio"]

    ingresos = tot_er["ingresos_explotacion"]
    indicadores = OrderedDict()

    def indicador(nombre, numerador, denominador, formula, decimales, condicion, motivo):
        if condicion:
            indicadores[nombre] = {"valor": float(c.redondear(numerador / denominador, decimales)),
                                   "formula": formula}
        else:
            indicadores[nombre] = {"valor": None, "formula": formula, "motivo": motivo}

    indicador("liquidez_corriente", tot_bc["activo_corriente"], tot_bc["pasivo_corriente"],
              "activo corriente / pasivo corriente", 2, tot_bc["pasivo_corriente"] > 0,
              "no hay pasivo corriente positivo")
    indicador("endeudamiento", total_pasivos, tot_bc["patrimonio"],
              "pasivo exigible / patrimonio", 2, tot_bc["patrimonio"] > 0,
              "el patrimonio es cero o negativo")
    indicador("margen_bruto_pct", margen_bruto * 100, ingresos,
              "(ingresos de explotación − costos de explotación) / ingresos de explotación × 100",
              2, ingresos > 0 and tot_er["costos_explotacion"] != 0,
              "no hay ingresos de explotación o no hay costos de explotación registrados")
    indicador("margen_neto_pct", resultado_periodo * 100, ingresos,
              "resultado del período / ingresos de explotación × 100", 2, ingresos > 0,
              "no hay ingresos de explotación positivos")
    return {"er": er, "tot_er": tot_er, "margen_bruto": margen_bruto,
            "resultado_operacional": resultado_operacional, "antes_impuesto": antes_impuesto,
            "resultado_periodo": resultado_periodo, "resultado_acumulado": resultado_acumulado,
            "bc": bc, "tot_bc": tot_bc, "total_activos": total_activos,
            "total_pasivos": total_pasivos, "total_pasivo_patrimonio": total_pas_pat,
            "indicadores": indicadores, "saldos_contrarios": contrarios, "cuentas_sin_plan": sin_plan,
            "cuadra": total_activos == total_pas_pat and not sin_plan}


def filas_estado_resultados(e) -> list[dict]:
    filas = []

    def total(nombre, monto):
        filas.append({"seccion": "", "cuenta": "", "nombre": nombre, "monto": num(monto), "nivel": "total"})

    def seccion(clave):
        for x in e["er"][clave]:
            filas.append({"seccion": SECCIONES_RESULTADO[clave], "cuenta": x["cuenta"],
                          "nombre": x["nombre"], "monto": num(x["monto"]), "nivel": "cuenta"})
        filas.append({"seccion": SECCIONES_RESULTADO[clave], "cuenta": "",
                      "nombre": f"Total {SECCIONES_RESULTADO[clave].lower()}",
                      "monto": num(e["tot_er"][clave]), "nivel": "subtotal"})

    seccion("ingresos_explotacion")
    seccion("costos_explotacion")
    total("MARGEN BRUTO", e["margen_bruto"])
    seccion("gastos_administracion_ventas")
    total("RESULTADO OPERACIONAL", e["resultado_operacional"])
    seccion("otros_ingresos")
    seccion("otros_egresos")
    total("RESULTADO ANTES DE IMPUESTO", e["antes_impuesto"])
    seccion("impuesto_renta")
    total("RESULTADO DEL PERÍODO", e["resultado_periodo"])
    return filas


def filas_balance_clasificado(e) -> list[dict]:
    filas = []

    def total(nombre, monto):
        filas.append({"seccion": "", "cuenta": "", "nombre": nombre, "monto": num(monto), "nivel": "total"})

    for clave, titulo in SECCIONES_BALANCE.items():
        for x in e["bc"][clave]:
            filas.append({"seccion": titulo, "cuenta": x["cuenta"], "nombre": x["nombre"],
                          "monto": num(x["monto"]), "nivel": "cuenta"})
        filas.append({"seccion": titulo, "cuenta": "", "nombre": f"Total {titulo.lower()}",
                      "monto": num(e["tot_bc"][clave]), "nivel": "subtotal"})
        if clave == "activo_no_corriente":
            total("TOTAL ACTIVOS", e["total_activos"])
        if clave == "pasivo_no_corriente":
            total("TOTAL PASIVOS", e["total_pasivos"])
    total("TOTAL PASIVOS Y PATRIMONIO", e["total_pasivo_patrimonio"])
    return filas


def html_estados(e, empresa, rut, desde, hasta, advertencias) -> str:
    esc = html.escape

    def tabla(titulo, filas):
        cuerpo = []
        for f in filas:
            clase = f["nivel"]
            cuerpo.append(f"<tr class='{clase}'><td>{esc(str(f['cuenta']))}</td>"
                          f"<td>{esc(f['nombre'])}</td>"
                          f"<td class='n'>{c.fmt_clp(Decimal(str(f['monto'])))}</td></tr>")
        return (f"<h2>{esc(titulo)}</h2><table><thead><tr><th>Cuenta</th><th>Concepto</th>"
                f"<th class='n'>$</th></tr></thead><tbody>{''.join(cuerpo)}</tbody></table>")

    ind = []
    for nombre, d in e["indicadores"].items():
        valor = "no calculable: " + d["motivo"] if d["valor"] is None else \
            f"{d['valor']:.2f}".replace(".", ",")
        ind.append(f"<tr><td>{esc(nombre.replace('_', ' '))}</td><td class='n'>{esc(valor)}</td>"
                   f"<td>{esc(d['formula'])}</td></tr>")
    periodo = f"{desde or 'inicio de los registros'} al {hasta or 'último registro'}"
    avisos = "".join(f"<li>{esc(a)}</li>" for a in advertencias)
    estado = "Cuadrado: total activos = total pasivos y patrimonio." if e["cuadra"] else \
        "DESCUADRADO: no entregar ni firmar. Ver resultado_estados.json."
    return f"""<!DOCTYPE html>
<html lang="es"><head><meta charset="utf-8"><title>Estados financieros {esc(empresa)}</title>
<style>
body{{font-family:Arial,Helvetica,sans-serif;font-size:11pt;color:#111;margin:2cm;}}
h1{{font-size:16pt;margin-bottom:0}} h2{{font-size:13pt;margin-top:1.4em;border-bottom:1px solid #444}}
table{{border-collapse:collapse;width:100%}} td,th{{padding:3px 6px;text-align:left}}
th{{border-bottom:1px solid #444}} .n{{text-align:right;white-space:nowrap}}
tr.subtotal td{{font-weight:bold;border-top:1px solid #999}}
tr.total td{{font-weight:bold;border-top:2px solid #111;border-bottom:1px solid #111}}
.aviso{{font-size:9pt;color:#444}} @media print{{body{{margin:1.5cm}} h2{{page-break-after:avoid}}}}
</style></head><body>
<h1>{esc(empresa)}</h1>
<p>{('RUT ' + esc(rut) + ' · ') if rut else ''}Estado de resultados: {esc(periodo)} · Balance al {esc(str(hasta or 'último registro'))} · Cifras en pesos</p>
{tabla('Estado de resultados', filas_estado_resultados(e))}
{tabla('Balance clasificado', filas_balance_clasificado(e))}
<h2>Análisis básico</h2>
<table><thead><tr><th>Indicador</th><th class='n'>Valor</th><th>Fórmula</th></tr></thead><tbody>{''.join(ind)}</tbody></table>
<p class="aviso">{esc(estado)}</p>
{('<h2>Advertencias</h2><ul class="aviso">' + avisos + '</ul>') if avisos else ''}
<p class="aviso">Borrador generado automáticamente desde el libro diario. Clasificación corriente / no corriente por prefijo de cuenta; requiere revisión profesional antes de su entrega o firma.</p>
</body></html>
"""


def cmd_estados(args) -> int:
    advertencias: list[str] = []
    lineas, plan, problemas = preparar(args, advertencias)
    _, conf = cargar_configuracion(args.parametros_dir)
    desde, hasta = fecha_arg(args.desde), fecha_arg(args.hasta)
    rut = ""
    if args.rut:
        if not c.validar_rut(args.rut):
            raise c.ErrorDatos(f"RUT inválido: {args.rut!r}")
        rut = c.formatear_rut(args.rut, puntos=True)
    e = construir_estados(lineas, plan, conf, desde, hasta, advertencias)
    for s in e["saldos_contrarios"]:
        advertencias.append(f"La cuenta {s['cuenta']} {s['nombre']} es de naturaleza "
                            f"{s['naturaleza']} y tiene saldo {tipo_saldo(s['saldo'])} de "
                            f"{c.fmt_clp(abs(s['saldo']))}: analizar o reclasificar")
    if e["cuentas_sin_plan"]:
        advertencias.append("Cuentas fuera del plan, no incluidas en los estados: "
                            + ", ".join(e["cuentas_sin_plan"]))
    if desde and e["resultado_acumulado"] != e["resultado_periodo"]:
        advertencias.append("El estado de resultados cubre solo el rango pedido; el balance "
                            "incluye el resultado acumulado de todos los registros hasta la "
                            "fecha de corte")
    archivos = []
    if args.salida:
        d = Path(args.salida)
        campos = ["seccion", "cuenta", "nombre", "monto", "nivel"]
        archivos.append(str(c.escribir_csv(d / "estado_resultados.csv", filas_estado_resultados(e), campos)))
        archivos.append(str(c.escribir_csv(d / "balance_clasificado.csv", filas_balance_clasificado(e), campos)))
        ruta_html = d / "estados_financieros.html"
        ruta_html.write_text(html_estados(e, args.empresa or "Empresa", rut, desde, hasta,
                                          advertencias), encoding="utf-8")
        archivos.append(str(ruta_html))
    descuadres = descuadres_de(problemas)
    resultado = {
        "ok": e["cuadra"] and not descuadres,
        "subcomando": "estados", "rango": {"desde": desde, "hasta": hasta},
        "estado_resultados": dict({k: num(v) for k, v in e["tot_er"].items()},
                                  margen_bruto=num(e["margen_bruto"]),
                                  resultado_operacional=num(e["resultado_operacional"]),
                                  resultado_antes_de_impuesto=num(e["antes_impuesto"]),
                                  resultado_del_periodo=num(e["resultado_periodo"])),
        "balance_clasificado": dict({k: num(v) for k, v in e["tot_bc"].items()},
                                    total_activos=num(e["total_activos"]),
                                    total_pasivos=num(e["total_pasivos"]),
                                    total_pasivos_y_patrimonio=num(e["total_pasivo_patrimonio"]),
                                    resultado_acumulado_incluido_en_patrimonio=num(e["resultado_acumulado"])),
        "cuadratura": {"total_activos": num(e["total_activos"]),
                       "total_pasivos_y_patrimonio": num(e["total_pasivo_patrimonio"]),
                       "diferencia": num(e["total_activos"] - e["total_pasivo_patrimonio"]),
                       "activo_igual_pasivo_mas_patrimonio":
                           e["total_activos"] == e["total_pasivo_patrimonio"]},
        "indicadores": e["indicadores"],
        "saldos_contrarios_a_su_naturaleza": [dict(s, saldo=num(s["saldo"])) for s in e["saldos_contrarios"]],
        "cuentas_sin_plan": e["cuentas_sin_plan"],
        "comprobantes_descuadrados": descuadres,
        "advertencias": advertencias, "archivos": archivos,
    }
    return c.emitir(resultado, args.salida, "resultado_estados.json")


# ---------------------------------------------------------------- cierre y apertura
def construir_cierre(saldos: dict, plan: dict, conf: dict, traspasar: bool) -> dict:
    """Líneas del asiento de cierre de cuentas de resultado y del asiento de apertura."""
    cta_res = str(conf["cuenta_resultado_ejercicio"])
    if cta_res not in plan:
        raise c.ErrorDatos(f"La cuenta de resultado del ejercicio {cta_res} no está en el plan; "
                           f"ajuste 'cuenta_resultado_ejercicio' en parametros/contabilidad.json")
    sin_plan = sorted(k for k in saldos if k not in plan)
    cierre, resultado = [], CERO
    for cuenta in orden_cuentas(saldos, plan):
        info = plan.get(cuenta)
        if not info or info["tipo"] not in TIPOS_RESULTADO:
            continue
        neto = saldos[cuenta][0] - saldos[cuenta][1]
        if neto == 0:
            continue
        resultado -= neto
        cierre.append({"cuenta": cuenta, "debe": max(-neto, CERO), "haber": max(neto, CERO)})
    cierre.sort(key=lambda x: x["haber"] > 0)        # primero los cargos (cuentas de ganancia)
    if resultado != 0:
        cierre.append({"cuenta": cta_res, "debe": max(-resultado, CERO), "haber": max(resultado, CERO)})

    finales: dict[str, Decimal] = {}
    for cuenta, (debe, haber) in saldos.items():
        info = plan.get(cuenta)
        if info and info["tipo"] in TIPOS_BALANCE:
            finales[cuenta] = debe - haber
    finales[cta_res] = finales.get(cta_res, CERO) - resultado
    destino = None
    if traspasar and finales[cta_res] != 0:
        clave = "cuenta_utilidades_acumuladas" if finales[cta_res] < 0 else "cuenta_perdidas_acumuladas"
        destino = str(conf[clave])
        if destino not in plan:
            raise c.ErrorDatos(f"La cuenta {destino} ({clave}) no está en el plan")
        finales[destino] = finales.get(destino, CERO) + finales[cta_res]
        finales[cta_res] = CERO
    apertura = [{"cuenta": k, "debe": max(finales[k], CERO), "haber": max(-finales[k], CERO)}
                for k in orden_cuentas(finales, plan) if finales[k] != 0]
    apertura.sort(key=lambda x: x["haber"] > 0)
    activos = sum((finales[k] for k in finales if plan[k]["tipo"] == "activo"), CERO)
    pas_pat = sum((-finales[k] for k in finales if plan[k]["tipo"] != "activo"), CERO)
    return {"cierre": cierre, "apertura": apertura, "resultado": resultado,
            "cuenta_resultado": cta_res, "cuenta_traspaso": destino, "cuentas_sin_plan": sin_plan,
            "activos": activos, "pasivo_patrimonio": pas_pat}


def cmd_cierre(args) -> int:
    advertencias: list[str] = []
    lineas, plan, problemas = preparar(args, advertencias)
    datos, conf = cargar_configuracion(args.parametros_dir)
    desde = fecha_arg(args.desde)
    fecha_cierre = fecha_arg(args.fecha_cierre)
    if fecha_cierre is None:
        if not args.ejercicio:
            raise c.ErrorDatos("Indique --ejercicio AAAA o --fecha-cierre")
        ini, fecha_cierre = rango_ejercicio(args.ejercicio, datos, advertencias)
        desde = desde or ini
    fuera = [l for l in lineas if l["fecha"] > fecha_cierre or (desde and l["fecha"] < desde)]
    if fuera:
        advertencias.append(f"{len(fuera)} línea(s) quedan fuera del ejercicio que se cierra "
                            f"({desde or '...'} a {fecha_cierre}) y no se consideraron")
    if desde and any(l["fecha"] < desde for l in fuera):
        advertencias.append(f"Hay movimientos anteriores al {desde}: sus saldos de activo, pasivo "
                            f"y patrimonio no se arrastran. El diario del ejercicio debe partir "
                            f"con su asiento de apertura; si no lo tiene, use --desde con la "
                            f"fecha del primer registro")
    periodo = filtrar(lineas, desde, fecha_cierre)
    if not periodo:
        raise c.ErrorDatos("No hay movimientos en el ejercicio que se cierra")
    k = construir_cierre(saldos_por_cuenta(periodo), plan, conf, args.traspasar_resultado)
    fecha_apertura = fecha_cierre + timedelta(days=1)
    comp_c = args.comprobante_cierre or f"CIERRE-{fecha_cierre.year}"
    comp_a = args.comprobante_apertura or f"APERTURA-{fecha_apertura.year}"
    glosa_c = f"Cierre de cuentas de resultado al {fecha_cierre:%d-%m-%Y}"
    glosa_a = f"Apertura del ejercicio al {fecha_apertura:%d-%m-%Y}"

    def filas(asiento, fecha, comp, glosa):
        return [{"fecha": fecha.isoformat(), "comprobante": comp, "cuenta": x["cuenta"],
                 "nombre_cuenta": plan[x["cuenta"]]["nombre"], "glosa": glosa,
                 "debe": num(x["debe"]), "haber": num(x["haber"])} for x in asiento]

    def totales(asiento):
        return sum((x["debe"] for x in asiento), CERO), sum((x["haber"] for x in asiento), CERO)

    dc, hc = totales(k["cierre"])
    da, ha = totales(k["apertura"])
    if not k["cierre"]:
        advertencias.append("Las cuentas de resultado no tienen saldo: no se generó asiento de "
                            "cierre (¿el ejercicio ya está cerrado?)")
    if k["cuentas_sin_plan"]:
        advertencias.append("Cuentas fuera del plan, no incluidas en cierre ni apertura: "
                            + ", ".join(k["cuentas_sin_plan"]))
    if k["cuenta_traspaso"]:
        advertencias.append(f"El resultado se traspasó en la apertura a la cuenta "
                            f"{k['cuenta_traspaso']} {plan[k['cuenta_traspaso']]['nombre']}; "
                            f"confirme que corresponde a lo acordado por los socios o la junta")
    elif k["resultado"] != 0:
        advertencias.append(f"El resultado queda en la cuenta {k['cuenta_resultado']} en la "
                            f"apertura; su destino (resultados acumulados, retiros, dividendos) "
                            f"es decisión de los dueños. Use --traspasar-resultado si corresponde")
    archivos = []
    if args.salida:
        d = Path(args.salida)
        campos = ["fecha", "comprobante", "cuenta", "nombre_cuenta", "glosa", "debe", "haber"]
        if k["cierre"]:
            archivos.append(str(c.escribir_csv(d / "asiento_cierre.csv",
                                               filas(k["cierre"], fecha_cierre, comp_c, glosa_c), campos)))
        archivos.append(str(c.escribir_csv(d / "asiento_apertura.csv",
                                           filas(k["apertura"], fecha_apertura, comp_a, glosa_a), campos)))
    descuadres = descuadres_de(problemas)
    cuadratura = {
        "cierre_debe": num(dc), "cierre_haber": num(hc), "cierre_cuadra": dc == hc,
        "apertura_debe": num(da), "apertura_haber": num(ha), "apertura_cuadra": da == ha,
        "apertura_activo": num(k["activos"]), "apertura_pasivo_y_patrimonio": num(k["pasivo_patrimonio"]),
        "apertura_activo_igual_pasivo_mas_patrimonio": k["activos"] == k["pasivo_patrimonio"],
    }
    resultado = {
        "ok": (cuadratura["cierre_cuadra"] and cuadratura["apertura_cuadra"]
               and cuadratura["apertura_activo_igual_pasivo_mas_patrimonio"]
               and not descuadres and not k["cuentas_sin_plan"]),
        "subcomando": "cierre",
        "ejercicio": {"desde": desde, "fecha_cierre": fecha_cierre, "fecha_apertura": fecha_apertura},
        "resultado_del_ejercicio": num(k["resultado"]),
        "tipo_resultado": "utilidad" if k["resultado"] > 0 else "pérdida" if k["resultado"] < 0 else "cero",
        "asiento_cierre": filas(k["cierre"], fecha_cierre, comp_c, glosa_c),
        "asiento_apertura": filas(k["apertura"], fecha_apertura, comp_a, glosa_a),
        "cuadratura": cuadratura, "comprobantes_descuadrados": descuadres,
        "cuentas_sin_plan": k["cuentas_sin_plan"],
        "advertencias": advertencias, "archivos": archivos,
    }
    return c.emitir(resultado, args.salida, "resultado_cierre.json")


# ---------------------------------------------------------------- comparar
def leer_balance(ruta) -> "OrderedDict[str, dict]":
    filas = c.leer_csv(ruta)
    if not filas:
        raise c.ErrorDatos(f"El balance {ruta} está vacío")
    cuentas: "OrderedDict[str, dict]" = OrderedDict()
    for f in filas:
        cod = c.columna(f, "cuenta", "codigo", "codigo_cuenta").strip()
        if not cod:
            continue                     # filas de sumas y resultado
        neto = c.parse_monto(c.columna(f, "saldo_deudor", "deudor")) - \
            c.parse_monto(c.columna(f, "saldo_acreedor", "acreedor"))
        if cod in cuentas:
            raise c.ErrorDatos(f"{ruta}: la cuenta {cod} está repetida")
        cuentas[cod] = {"nombre": c.columna(f, "nombre", "nombre_cuenta", obligatorio=False),
                        "saldo": neto}
    return cuentas


def comparar_balances(base: dict, actual: dict, umbral_pct: Decimal, umbral_monto: Decimal) -> list[dict]:
    """Variación del saldo neto (deudor positivo, acreedor negativo) por cuenta."""
    filas = []
    orden = list(base) + [k for k in actual if k not in base]
    for cuenta in sorted(orden):
        sb = base.get(cuenta, {}).get("saldo", CERO)
        sa = actual.get(cuenta, {}).get("saldo", CERO)
        var = sa - sb
        pct = None if sb == 0 else c.redondear(var * 100 / abs(sb), 2)
        if cuenta not in base:
            situacion = "nueva"
        elif cuenta not in actual:
            situacion = "desaparece"
        elif (sb > 0 > sa) or (sb < 0 < sa):
            situacion = "cambia_de_signo"
        else:
            situacion = "varia" if var != 0 else "sin_variacion"
        supera = var != 0 and abs(var) >= umbral_monto and (pct is None or abs(pct) >= umbral_pct)
        filas.append({"cuenta": cuenta,
                      "nombre": (actual.get(cuenta) or base.get(cuenta))["nombre"],
                      "saldo_base": sb, "saldo_actual": sa, "variacion": var,
                      "variacion_pct": pct, "situacion": situacion, "supera_umbral": supera})
    return filas


def cmd_comparar(args) -> int:
    advertencias: list[str] = []
    _, conf = cargar_configuracion(args.parametros_dir)
    umbral_pct = Decimal(str(args.umbral_pct if args.umbral_pct is not None
                             else conf.get("umbral_variacion_pct", 0)))
    umbral_monto = c.parse_monto(args.umbral_monto if args.umbral_monto is not None
                                 else conf.get("umbral_variacion_monto", 0))
    base, actual = leer_balance(args.balance_base), leer_balance(args.balance_actual)
    filas = comparar_balances(base, actual, umbral_pct, umbral_monto)
    suma_base = sum((v["saldo"] for v in base.values()), CERO)
    suma_actual = sum((v["saldo"] for v in actual.values()), CERO)
    suma_var = sum((f["variacion"] for f in filas), CERO)
    if suma_base != 0:
        advertencias.append(f"El balance base no cuadra: saldos deudores − acreedores = {num(suma_base)}")
    if suma_actual != 0:
        advertencias.append(f"El balance actual no cuadra: saldos deudores − acreedores = {num(suma_actual)}")

    def salida(f):
        return dict(f, saldo_base=num(f["saldo_base"]), saldo_actual=num(f["saldo_actual"]),
                    variacion=num(f["variacion"]),
                    variacion_pct="" if f["variacion_pct"] is None else format(f["variacion_pct"], "f"),
                    supera_umbral="SI" if f["supera_umbral"] else "")

    archivos = []
    if args.salida:
        campos = ["cuenta", "nombre", "saldo_base", "saldo_actual", "variacion", "variacion_pct",
                  "situacion", "supera_umbral"]
        archivos.append(str(c.escribir_csv(Path(args.salida) / "variaciones_balance.csv",
                                           [salida(f) for f in filas], campos)))
    destacadas = sorted((f for f in filas if f["supera_umbral"]),
                        key=lambda f: abs(f["variacion"]), reverse=True)
    resultado = {
        "ok": suma_base == 0 and suma_actual == 0 and suma_var == suma_actual - suma_base,
        "subcomando": "comparar",
        "convencion": "saldo neto por cuenta: deudor positivo, acreedor negativo",
        "umbrales": {"variacion_pct": num(umbral_pct), "variacion_monto": num(umbral_monto)},
        "cuentas_comparadas": len(filas),
        "variaciones_sobre_umbral": [dict(salida(f), supera_umbral=True) for f in destacadas],
        "cuadratura": {"suma_saldos_base": num(suma_base), "suma_saldos_actual": num(suma_actual),
                       "suma_variaciones": num(suma_var),
                       "balance_base_cuadra": suma_base == 0,
                       "balance_actual_cuadra": suma_actual == 0,
                       "variaciones_igual_diferencia_de_sumas": suma_var == suma_actual - suma_base},
        "advertencias": advertencias, "archivos": archivos,
    }
    return c.emitir(resultado, args.salida, "resultado_comparar.json")


# ---------------------------------------------------------------- CLI
def construir_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Libros contables desde el libro diario en CSV: validación, mayor, balance "
                    "de 8 columnas, estados financieros, cierre/apertura y comparación.",
        epilog="Códigos de salida: 0 cuadrado; 1 con descuadres o partidas sin resolver; "
               "2 error de uso o de datos.")
    sub = p.add_subparsers(dest="subcomando", required=True)

    def comun(sp, diarios=True):
        if diarios:
            sp.add_argument("diarios", nargs="+", metavar="DIARIO.csv",
                            help="uno o más libros diario (fecha;comprobante;cuenta;glosa;debe;haber)")
            sp.add_argument("--plan", default=str(PLAN_POR_DEFECTO),
                            help="plan de cuentas CSV (por defecto assets/plan_de_cuentas.csv)")
        sp.add_argument("--salida", help="carpeta donde se escriben los CSV/HTML y el JSON")
        sp.add_argument("--parametros-dir", help="carpeta alternativa con contabilidad.json")

    def rango(sp):
        sp.add_argument("--desde", help="fecha inicial inclusive (AAAA-MM-DD o DD-MM-AAAA)")
        sp.add_argument("--hasta", help="fecha final inclusive")

    sp = sub.add_parser("validar", help="revisa el libro diario antes de usarlo")
    comun(sp); rango(sp)
    sp.add_argument("--ejercicio", type=int, metavar="AAAA",
                    help="año comercial: fija el rango según la fecha legal de cierre")
    sp.add_argument("--estricto", action="store_true",
                    help="trata saltos de correlativo y desórdenes como errores")
    sp.set_defaults(func=cmd_validar)

    sp = sub.add_parser("mayor", help="libro mayor por cuenta con saldo acumulado")
    comun(sp); rango(sp)
    sp.set_defaults(func=cmd_mayor)

    sp = sub.add_parser("balance", help="balance de comprobación y de saldos (8 columnas)")
    comun(sp); rango(sp)
    sp.set_defaults(func=cmd_balance)

    sp = sub.add_parser("estados", help="estado de resultados y balance clasificado (CSV y HTML)")
    comun(sp); rango(sp)
    sp.add_argument("--empresa", help="razón social para el encabezado del HTML")
    sp.add_argument("--rut", help="RUT de la empresa (se valida el dígito verificador)")
    sp.set_defaults(func=cmd_estados)

    sp = sub.add_parser("cierre", help="asiento de cierre de resultados y asiento de apertura")
    comun(sp)
    sp.add_argument("--ejercicio", type=int, metavar="AAAA", help="año comercial que se cierra")
    sp.add_argument("--fecha-cierre", help="fecha de cierre distinta de la legal (término de giro, "
                                           "cambio de fecha autorizado)")
    sp.add_argument("--desde", help="inicio del ejercicio si no coincide con el legal")
    sp.add_argument("--traspasar-resultado", action="store_true",
                    help="en la apertura lleva el resultado a utilidades o pérdidas acumuladas")
    sp.add_argument("--comprobante-cierre", help="identificador del comprobante de cierre")
    sp.add_argument("--comprobante-apertura", help="identificador del comprobante de apertura")
    sp.set_defaults(func=cmd_cierre)

    sp = sub.add_parser("comparar", help="compara dos balances de 8 columnas generados por 'balance'")
    sp.add_argument("balance_base", metavar="BALANCE_BASE.csv", help="período anterior")
    sp.add_argument("balance_actual", metavar="BALANCE_ACTUAL.csv", help="período actual")
    comun(sp, diarios=False)
    sp.add_argument("--umbral-pct", type=float, help="variación porcentual mínima a listar "
                    "(por defecto, la de parametros/contabilidad.json)")
    sp.add_argument("--umbral-monto", help="variación absoluta mínima en pesos a listar")
    sp.set_defaults(func=cmd_comparar)
    return p


def main(argv=None) -> int:
    args = construir_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    c.ejecutar(main)
