#!/usr/bin/env python3
"""Conciliación bancaria: cartola CSV contra libro banco (o cuenta Banco del libro diario).

Calza en pasadas deterministas, de la más estricta a la más laxa, y deja escrita la regla
que calzó cada partida:

  1. monto_documento  mismo monto y mismo número de documento
  2. monto_fecha      mismo monto y misma fecha
  3. monto_ventana    mismo monto y fechas a no más de --ventana días (la más cercana)
  4. muchos_a_uno     varios movimientos del libro suman un movimiento de la cartola
  5. uno_a_muchos     varios movimientos de la cartola suman un movimiento del libro
     (4 y 5 solo si la combinación es única dentro de los límites configurados)

Convención de signo interna: monto > 0 entra dinero a la cuenta (abono en cartola, debe en
el libro); monto < 0 sale dinero (cargo en cartola, haber en el libro).

El script solo lee y calcula: los asientos que genera son PROPUESTOS.
"""
from __future__ import annotations

import argparse
import csv
import io
import itertools
import json
import re
import unicodedata
from datetime import date
from decimal import Decimal
from pathlib import Path

import comunes as c

# Alias de encabezados (ya normalizados con comunes.normalizar). Son nombres de columnas
# de archivos, no datos normativos.
ALIAS_COMUN = {
    "fecha": ["fecha", "fecha_movimiento", "fecha_mov", "fecha_transaccion", "fecha_contable",
              "fecha_operacion", "fecha_de_movimiento", "dia", "fecha_valor"],
    "descripcion": ["descripcion", "glosa", "detalle", "movimiento", "descripcion_movimiento",
                    "descripcion_del_movimiento", "concepto", "detalle_movimiento", "referencia"],
    "documento": ["documento", "n_documento", "no_documento", "nro_documento", "num_documento",
                  "numero_documento", "numero_de_documento", "n_doc", "no_doc", "nro_doc",
                  "n_operacion", "no_operacion", "numero_operacion", "nro_operacion",
                  "docto", "n_docto", "no_docto", "folio", "serie", "cheque", "n_cheque",
                  "no_cheque"],
    "monto": ["monto", "importe", "valor", "monto_clp", "monto_movimiento"],
    "tipo": ["tipo", "cargo_abono", "tipo_movimiento", "c_a", "d_h", "debe_haber"],
    "saldo": ["saldo", "saldo_diario", "saldo_contable", "saldo_disponible", "saldo_clp",
              "saldo_final"],
    "cuenta": ["cuenta", "codigo_cuenta", "cod_cuenta", "codigo"],
}
ALIAS = {
    # En la cartola, "cargo" es salida de dinero y "abono" es entrada.
    "cartola": {"salida": ["cargo", "cargos", "cargos_clp", "cheques_y_otros_cargos", "giros",
                           "giros_o_cargos", "giros_y_cargos", "debitos", "debito", "egresos",
                           "monto_cargo", "cargo_clp"],
                "entrada": ["abono", "abonos", "abonos_clp", "depositos_y_abonos", "depositos",
                            "depositos_o_abonos", "creditos", "credito", "ingresos",
                            "monto_abono", "abono_clp"]},
    # En el libro banco (cuenta de activo), el debe es entrada y el haber es salida.
    "libro": {"entrada": ["debe", "cargo", "cargos", "ingreso", "ingresos", "entrada",
                          "entradas", "deposito", "depositos", "debitos"],
              "salida": ["haber", "abono", "abonos", "egreso", "egresos", "salida", "salidas",
                         "giro", "giros", "creditos"]},
}
# Nombres que el usuario escribe en --mapa -> clave interna.
MAPA_CLAVES = {"cartola": {"cargo": "salida", "abono": "entrada"},
               "libro": {"debe": "entrada", "haber": "salida"}}
TIPO_SALIDA = {"cartola": {"c", "cargo", "d", "debito", "giro", "egreso"},
               "libro": {"h", "haber", "a", "abono", "egreso", "salida"}}
TIPO_ENTRADA = {"cartola": {"a", "abono", "h", "credito", "deposito", "ingreso"},
                "libro": {"d", "debe", "c", "cargo", "ingreso", "entrada"}}

EXPLICACION_REGLAS = {
    "monto_documento": "Mismo monto y mismo número de documento (sin ceros a la izquierda).",
    "monto_fecha": "Mismo monto y misma fecha, sin exigir documento.",
    "monto_ventana": "Mismo monto y fechas a no más de la ventana de días; se toma la fecha "
                     "más cercana y, en empate, el orden del archivo.",
    "muchos_a_uno": "Varios movimientos del libro, del mismo signo y dentro de la ventana, "
                    "suman exactamente un movimiento de la cartola; solo si la combinación es única.",
    "uno_a_muchos": "Varios movimientos de la cartola, del mismo signo y dentro de la ventana, "
                    "suman exactamente un movimiento del libro; solo si la combinación es única.",
}


# ---------------------------------------------------------------- lectura
def sin_tildes_mayus(texto: str) -> str:
    t = unicodedata.normalize("NFKD", str(texto or ""))
    return "".join(ch for ch in t if not unicodedata.combining(ch)).upper()


def norm_doc(valor: str) -> str:
    """'N° 0001002' y 'CH-1002' -> '1002'. Si hay dígitos se comparan solo los dígitos;
    vacío o solo ceros no identifica un documento."""
    texto = str(valor or "")
    digitos = re.sub(r"\D", "", texto)
    if digitos:
        return digitos.lstrip("0")
    return re.sub(r"[^A-Za-z]", "", texto).upper()


def parse_fecha_flexible(valor: str, anio: int | None) -> date:
    s = str(valor or "").strip().split(" ")[0]
    m = re.fullmatch(r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{2})", s)
    if m:
        return date(2000 + int(m[3]), int(m[2]), int(m[1]))
    m = re.fullmatch(r"(\d{1,2})[-/.](\d{1,2})", s)
    if m:
        if not anio:
            raise c.ErrorDatos(f"La fecha {valor!r} no trae año: indique --anio (o 'anio' en --mapa).")
        return date(int(anio), int(m[2]), int(m[1]))
    return c.parse_fecha(s)


def _resolver_columnas(encabezados: list[str], origen: str, mapa: dict) -> dict:
    """Devuelve {clave_interna: encabezado_normalizado} para las columnas presentes."""
    cols = {}
    claves = list(ALIAS_COMUN) + ["salida", "entrada"]
    traduccion = MAPA_CLAVES[origen]
    explicitas = {traduccion.get(k, k): c.normalizar(v) for k, v in mapa.items()
                  if isinstance(v, str) and k not in ("monto_positivo_es", "anio")}
    for clave in claves:
        if clave in explicitas:
            if explicitas[clave] in encabezados:
                cols[clave] = explicitas[clave]
            continue
        candidatos = ALIAS_COMUN.get(clave) or ALIAS[origen][clave]
        for a in candidatos:
            if a in encabezados:
                cols[clave] = a
                break
    return cols


def leer_tabla(ruta, origen: str, mapa: dict) -> tuple[list[dict], dict]:
    """Lee un CSV tolerando preámbulo (nombre del banco, cuenta, período) antes del
    encabezado real y filas de totales al final. Devuelve (filas, columnas resueltas)."""
    texto = c.leer_texto(ruta)
    lineas = [l for l in texto.splitlines() if l.strip()]
    for i, linea in enumerate(lineas[:60]):
        delim = max(";,\t|", key=linea.count)
        if linea.count(delim) == 0:
            continue
        celdas = [c.normalizar(x) for x in next(csv.reader([linea], delimiter=delim))]
        cols = _resolver_columnas(celdas, origen, mapa)
        if "fecha" in cols and ({"monto", "salida", "entrada"} & set(cols)):
            faltan = [v for k, v in mapa.items() if isinstance(v, str)
                      and k not in ("monto_positivo_es", "anio") and c.normalizar(v) not in celdas]
            if faltan:
                raise c.ErrorDatos(f"{ruta}: el mapa nombra columnas que no están en el encabezado: "
                                   f"{', '.join(faltan)}. Columnas presentes: {', '.join(x for x in celdas if x)}")
            lector = csv.reader(io.StringIO("\n".join(lineas[i + 1:])), delimiter=delim)
            filas = []
            for n, f in enumerate(lector, start=i + 2):
                if not any(x.strip() for x in f):
                    continue
                f = f + [""] * (len(celdas) - len(f))
                fila = {h: f[j].strip() for j, h in enumerate(celdas) if h}
                fila["_fila"] = n
                filas.append(fila)
            return filas, cols
    raise c.ErrorDatos(
        f"No se encontró en {ruta} una fila de encabezados con columna de fecha y de monto "
        f"(o cargo/abono, debe/haber). Indique las columnas con --mapa.")


def leer_movimientos(ruta, origen: str, mapa: dict | None = None, anio: int | None = None,
                     cuenta: str | None = None, etiqueta: str | None = None,
                     advertencias: list | None = None) -> list[dict]:
    mapa = mapa or {}
    advertencias = advertencias if advertencias is not None else []
    filas, cols = leer_tabla(ruta, origen, mapa)
    anio = mapa.get("anio") or anio
    positivo = c.normalizar(mapa.get("monto_positivo_es", ""))
    invertir = positivo in ("cargo", "salida") if origen == "cartola" else positivo in ("haber", "salida")
    if cuenta is not None and "cuenta" not in cols:
        raise c.ErrorDatos(f"{ruta}: se pidió filtrar por cuenta {cuenta} pero no hay columna 'cuenta'.")
    # Signo de las columnas separadas: algunos bancos imprimen los cargos en negativo (toda
    # la columna con un solo signo: se toma el valor absoluto); si una columna mezcla
    # signos, el valor de signo contrario es un reverso y se respeta.
    mixta = {}
    for clave in ("salida", "entrada"):
        signos = set()
        for fila in filas:
            if clave in cols and re.search(r"\d", fila.get(cols["fecha"], "")):
                try:
                    v = c.parse_monto(fila.get(cols[clave], ""))
                except c.ErrorDatos:
                    continue
                if v:
                    signos.add(v > 0)
        mixta[clave] = len(signos) == 2
    for clave, es in mixta.items():
        if es:
            advertencias.append(f"{Path(ruta).name}: la columna '{cols[clave]}' mezcla montos positivos y "
                                f"negativos; los negativos se tratan como reversos (signo contrario).")
    # Columna tipo: C/A es cargo/abono; si en el mismo archivo aparecen D y C, la
    # convención es débito/crédito y la C pasa al lado opuesto de la D.
    tipo_salida, tipo_entrada = set(TIPO_SALIDA[origen]), set(TIPO_ENTRADA[origen])
    if "tipo" in cols and "salida" not in cols and "entrada" not in cols:
        tipos = {c.normalizar(f.get(cols["tipo"], "")) for f in filas} - {""}
        if {"c", "d"} <= tipos:
            destino, otro = (tipo_entrada, tipo_salida) if origen == "cartola" else (tipo_salida, tipo_entrada)
            otro.discard("c")
            destino.add("c")
            advertencias.append(f"{Path(ruta).name}: la columna tipo trae D y C; se interpretó como "
                                f"débito/crédito (" + ("C = abono" if origen == "cartola" else "C = haber") + ").")
        elif tipos == {"c"}:
            advertencias.append(f"{Path(ruta).name}: la columna tipo solo trae 'C'; se interpretó como cargo"
                                + ("" if origen == "cartola" else " (debe)") + ". Si significa crédito, "
                                "indíquelo con 'monto_positivo_es' en --mapa o corrija la columna.")
    movs, sin_fecha, malas = [], 0, []
    for fila in filas:
        if cuenta is not None and fila.get(cols["cuenta"], "").strip() != str(cuenta).strip():
            continue
        txt_fecha = fila.get(cols["fecha"], "")
        if not re.search(r"\d", txt_fecha):   # vacía o texto ('Totales', 'Saldo final')
            sin_fecha += 1
            continue
        try:
            fecha = parse_fecha_flexible(txt_fecha, anio)
        except c.ErrorDatos as e:
            if "no trae año" in str(e):
                raise
            malas.append(fila["_fila"])
            continue
        if "salida" in cols or "entrada" in cols:
            sal = c.parse_monto(fila.get(cols.get("salida", ""), ""))
            ent = c.parse_monto(fila.get(cols.get("entrada", ""), ""))
            sal = sal if mixta["salida"] else abs(sal)
            ent = ent if mixta["entrada"] else abs(ent)
            if sal and ent:
                advertencias.append(f"{Path(ruta).name} fila {fila['_fila']}: trae entrada y "
                                    f"salida a la vez; se usa el neto.")
            monto = ent - sal
        else:
            monto = c.parse_monto(fila.get(cols["monto"], ""))
            tipo = c.normalizar(fila.get(cols.get("tipo", ""), ""))
            if tipo in tipo_salida:
                monto = -abs(monto)
            elif tipo in tipo_entrada:
                monto = abs(monto)
            elif tipo:
                raise c.ErrorDatos(f"{ruta} fila {fila['_fila']}: tipo de movimiento no reconocido {tipo!r}")
            elif invertir:
                monto = -monto
        if monto == 0:
            continue
        saldo = None
        if "saldo" in cols and fila.get(cols["saldo"], "") != "":
            saldo = c.parse_monto(fila[cols["saldo"]])
        doc = fila.get(cols.get("documento", ""), "")
        movs.append({"origen": etiqueta or origen, "fila": fila["_fila"], "fecha": fecha,
                     "descripcion": fila.get(cols.get("descripcion", ""), ""),
                     "documento": doc, "doc_norm": norm_doc(doc), "monto": monto,
                     "saldo": saldo, "calce": None})
    if malas:
        advertencias.append(f"{Path(ruta).name}: {len(malas)} fila(s) omitida(s) por fecha no "
                            f"reconocida (filas {', '.join(map(str, malas[:8]))}).")
    if sin_fecha:
        advertencias.append(f"{Path(ruta).name}: {sin_fecha} fila(s) sin fecha omitida(s) "
                            f"(totales o líneas informativas).")
    # Orden cronológico conservando el orden interno del archivo (cartolas descendentes).
    if len(movs) > 1 and movs[0]["fecha"] > movs[-1]["fecha"]:
        movs.reverse()
    for i, m in enumerate(movs):
        m["orden"] = i
    return movs


def saldos_de_columna(movs: list[dict], advertencias: list, nombre: str):
    """(saldo inicial, saldo final) deducidos de la columna saldo, o (None, None)."""
    con = [m for m in movs if m["saldo"] is not None]
    if not movs or len(con) != len(movs):
        return None, None
    quiebres = sum(1 for a, b in zip(movs, movs[1:]) if a["saldo"] + b["monto"] != b["saldo"])
    if quiebres:
        advertencias.append(f"{nombre}: la columna saldo no es continua en {quiebres} punto(s) "
                            f"(faltan movimientos o el orden dentro del día es distinto).")
    return movs[0]["saldo"] - movs[0]["monto"], movs[-1]["saldo"]


def determinar_saldo(nombre, movs, saldo_final, saldo_inicial, advertencias):
    """Saldo final según prioridad: argumento, saldo inicial + movimientos, columna saldo.
    Nunca se supone un saldo. Las fuentes disponibles se contrastan entre sí."""
    suma = sum((m["monto"] for m in movs), Decimal(0))
    ini_col, fin_col = saldos_de_columna(movs, advertencias, nombre)
    candidatos = {}
    if saldo_final is not None:
        candidatos["argumento saldo final"] = saldo_final
    if saldo_inicial is not None:
        candidatos["saldo inicial + movimientos"] = saldo_inicial + suma
    if fin_col is not None:
        candidatos["columna saldo"] = fin_col
    if not candidatos:
        raise c.ErrorDatos(f"No se puede determinar el saldo de {nombre}: entregue el saldo "
                           f"final o el saldo inicial por argumento (el archivo no trae columna saldo).")
    valores = list(candidatos.values())
    coherente = all(v == valores[0] for v in valores)
    if not coherente:
        advertencias.append(f"Saldo de {nombre} inconsistente entre fuentes: " + "; ".join(
            f"{k} = {c.fmt_clp(v)}" for k, v in candidatos.items()))
    inicial = saldo_inicial if saldo_inicial is not None else (
        ini_col if ini_col is not None else valores[0] - suma)
    return {"inicial": inicial, "final": valores[0], "movimientos": suma,
            "fuente": list(candidatos)[0], "coherente": coherente}


# ---------------------------------------------------------------- calce
def _libres(movs):
    return [m for m in movs if m["calce"] is None]


def _registrar(calces, regla, m_cartola, m_libro, observacion=""):
    n = len(calces) + 1
    for m in m_cartola + m_libro:
        m["calce"] = n
    calces.append({"id": n, "regla": regla, "cartola": m_cartola, "libro": m_libro,
                   "observacion": observacion})


def _pasada_uno_a_uno(calces, cartola, libro, regla, ventana):
    for mc in _libres(cartola):
        if regla == "monto_documento" and not mc["doc_norm"]:
            continue
        cand = []
        for ml in _libres(libro):
            if ml["monto"] != mc["monto"]:
                continue
            dias = abs((ml["fecha"] - mc["fecha"]).days)
            if regla == "monto_documento" and ml["doc_norm"] != mc["doc_norm"]:
                continue
            if regla == "monto_fecha" and dias != 0:
                continue
            if regla == "monto_ventana" and dias > ventana:
                continue
            cand.append((dias, ml["orden"], ml))
        if cand:
            cand.sort(key=lambda t: t[:2])
            obs = f"{len(cand)} candidatos equivalentes; se tomó el más cercano" if len(cand) > 1 else ""
            _registrar(calces, regla, [mc], [cand[0][2]], obs)


def _buscar_combinacion(objetivo, candidatos, max_grupo, max_combinaciones):
    """Devuelve (subconjunto único | None, observación)."""
    soluciones, probadas = [], 0
    for r in range(2, min(max_grupo, len(candidatos)) + 1):
        for combo in itertools.combinations(candidatos, r):
            probadas += 1
            if probadas > max_combinaciones:
                return None, f"límite de {max_combinaciones} combinaciones alcanzado sin resolver"
            if sum(m["monto"] for m in combo) == objetivo["monto"]:
                soluciones.append(combo)
                if len(soluciones) > 1:
                    return None, "más de una combinación posible: se deja pendiente para revisión"
    if len(soluciones) == 1:
        return list(soluciones[0]), ""
    return None, ""


def _pasada_grupos(calces, unos, muchos, regla, ventana, max_grupo, max_candidatos,
                   max_combinaciones, notas):
    for mu in _libres(unos):
        signo = 1 if mu["monto"] > 0 else -1
        cand = [(abs((m["fecha"] - mu["fecha"]).days), m["orden"], m) for m in _libres(muchos)
                if m["monto"] * signo > 0 and abs(m["monto"]) < abs(mu["monto"])
                and abs((m["fecha"] - mu["fecha"]).days) <= ventana]
        cand.sort(key=lambda t: t[:2])
        cand = [t[2] for t in cand[:max_candidatos]]
        if len(cand) < 2:
            continue
        combo, obs = _buscar_combinacion(mu, cand, max_grupo, max_combinaciones)
        if combo:
            combo.sort(key=lambda m: m["orden"])
            if regla == "muchos_a_uno":
                _registrar(calces, regla, [mu], combo)
            else:
                _registrar(calces, regla, combo, [mu])
        elif obs:
            notas.append(f"{mu['origen']} {mu['fecha']} {c.fmt_clp(mu['monto'])} "
                         f"({mu['descripcion']}): {obs}")


def calzar(cartola, libro, ventana=5, max_grupo=4, max_candidatos=12, max_combinaciones=5000):
    calces, notas = [], []
    for regla in ("monto_documento", "monto_fecha", "monto_ventana"):
        _pasada_uno_a_uno(calces, cartola, libro, regla, ventana)
    if max_grupo >= 2:
        _pasada_grupos(calces, cartola, libro, "muchos_a_uno", ventana, max_grupo,
                       max_candidatos, max_combinaciones, notas)
        _pasada_grupos(calces, libro, cartola, "uno_a_muchos", ventana, max_grupo,
                       max_candidatos, max_combinaciones, notas)
    return calces, notas


def alertas_documento(cartola, libro):
    """Mismo número de documento con monto distinto entre partidas pendientes."""
    alertas = []
    por_doc = {}
    for ml in _libres(libro):
        if ml["doc_norm"]:
            por_doc.setdefault(ml["doc_norm"], []).append(ml)
    for mc in _libres(cartola):
        for ml in por_doc.get(mc["doc_norm"], []) if mc["doc_norm"] else []:
            if (mc["monto"] > 0) == (ml["monto"] > 0):
                alertas.append(f"Documento {mc['documento']}: cartola {c.fmt_clp(mc['monto'])} "
                               f"({mc['fecha']}) y libro {c.fmt_clp(ml['monto'])} ({ml['fecha']}) "
                               f"difieren en {c.fmt_clp(mc['monto'] - ml['monto'])}; posible error de registro.")
    return alertas


# ---------------------------------------------------------------- reglas de glosa y asientos
def cargar_reglas(ruta, plan: dict) -> list[dict]:
    if not ruta:
        return []
    datos = json.loads(c.leer_texto(ruta))
    lista = datos.get("reglas", []) if isinstance(datos, dict) else datos
    reglas = []
    for i, r in enumerate(lista, 1):
        if not r.get("patron") or not r.get("cuenta"):
            raise c.ErrorDatos(f"Regla {i} de {ruta}: requiere 'patron' y 'cuenta'.")
        cuenta = str(r["cuenta"]).strip()
        if plan and cuenta not in plan:
            raise c.ErrorDatos(f"Regla {i} de {ruta}: la cuenta {cuenta} no existe en el plan de cuentas.")
        tipo = c.normalizar(r.get("tipo", ""))
        if tipo not in ("", "cargo", "abono"):
            raise c.ErrorDatos(f"Regla {i} de {ruta}: 'tipo' debe ser cargo o abono.")
        try:
            rx = re.compile(sin_tildes_mayus(r["patron"]), re.IGNORECASE)
        except re.error as e:
            raise c.ErrorDatos(f"Regla {i} de {ruta}: patrón inválido ({e}).") from e
        reglas.append({"n": i, "rx": rx, "patron": r["patron"], "cuenta": cuenta, "tipo": tipo,
                       "glosa": r.get("glosa", "")})
    return reglas


def regla_para(mov, reglas):
    tipo = "abono" if mov["monto"] > 0 else "cargo"
    texto = sin_tildes_mayus(mov["descripcion"])
    for r in reglas:
        if r["tipo"] and r["tipo"] != tipo:
            continue
        if r["rx"].search(texto):
            return r
    return None


def cargar_plan(ruta) -> dict:
    if not ruta or not Path(ruta).exists():
        return {}
    return {c.columna(f, "codigo"): c.columna(f, "nombre", obligatorio=False) for f in c.leer_csv(ruta)}


# ---------------------------------------------------------------- proceso principal
def conciliar(args) -> dict:
    adv: list[str] = []
    mapa = json.loads(c.leer_texto(args.mapa)) if args.mapa else {}
    plan = cargar_plan(args.plan)
    cuenta_banco = str(args.cuenta_banco or args.cuenta or "").strip()
    if not cuenta_banco:
        raise c.ErrorDatos("Indique la cuenta contable del banco con --cuenta-banco (o --cuenta).")
    if plan and cuenta_banco not in plan:
        raise c.ErrorDatos(f"La cuenta banco {cuenta_banco} no existe en el plan de cuentas.")
    reglas = cargar_reglas(args.reglas, plan)

    if bool(args.libro) == bool(args.diario):
        raise c.ErrorDatos("Entregue --libro (libro banco) o --diario con --cuenta, uno de los dos.")
    cartola = leer_movimientos(args.cartola, "cartola", mapa.get("cartola"), args.anio, advertencias=adv)
    if args.libro:
        libro = leer_movimientos(args.libro, "libro", mapa.get("libro"), args.anio, advertencias=adv)
    else:
        if not args.cuenta:
            raise c.ErrorDatos("Con --diario debe indicar --cuenta (código de la cuenta Banco).")
        libro = leer_movimientos(args.diario, "libro", mapa.get("libro"), args.anio,
                                 cuenta=args.cuenta, advertencias=adv)
    desde = c.parse_fecha(args.desde) if args.desde else None
    hasta = c.parse_fecha(args.hasta) if args.hasta else None

    def en_periodo(m):
        return (desde is None or m["fecha"] >= desde) and (hasta is None or m["fecha"] <= hasta)

    fuera = sum(1 for m in cartola + libro if not en_periodo(m))
    if fuera:
        adv.append(f"{fuera} movimiento(s) fuera del período {desde or ''}..{hasta or ''} se excluyeron.")
    cartola = [m for m in cartola if en_periodo(m)]
    libro = [m for m in libro if en_periodo(m)]

    s_cartola = determinar_saldo("la cartola", cartola, _monto_arg(args.saldo_cartola),
                                 _monto_arg(args.saldo_inicial_cartola), adv)
    s_libro = determinar_saldo("el libro", libro, _monto_arg(args.saldo_libro),
                               _monto_arg(args.saldo_inicial_libro), adv)

    # Partidas pendientes de la conciliación anterior: ya están dentro de los saldos
    # iniciales, pero pueden regularizarse en este período.
    ant_libro = leer_movimientos(args.pendientes_anteriores, "libro", {}, args.anio,
                                 etiqueta="libro_anterior", advertencias=adv) if args.pendientes_anteriores else []
    ant_banco = leer_movimientos(args.pendientes_banco_anteriores, "cartola", {}, args.anio,
                                 etiqueta="cartola_anterior", advertencias=adv) if args.pendientes_banco_anteriores else []
    pool_cartola = ant_banco + cartola
    pool_libro = ant_libro + libro
    for pool in (pool_cartola, pool_libro):
        pool.sort(key=lambda m: (m["fecha"], m["origen"], m["orden"]))
        for i, m in enumerate(pool):
            m["orden"] = i

    calces, notas = calzar(pool_cartola, pool_libro, args.ventana, args.max_grupo,
                           args.max_candidatos, args.max_combinaciones)
    pend_banco, pend_libro = _libres(pool_cartola), _libres(pool_libro)
    alertas = alertas_documento(pool_cartola, pool_libro)

    # ---- cuadro de conciliación
    dep_transito = sum((m["monto"] for m in pend_libro if m["monto"] > 0), Decimal(0))
    egr_no_cobrados = sum((-m["monto"] for m in pend_libro if m["monto"] < 0), Decimal(0))
    abonos_no_contab = sum((m["monto"] for m in pend_banco if m["monto"] > 0), Decimal(0))
    cargos_no_contab = sum((-m["monto"] for m in pend_banco if m["monto"] < 0), Decimal(0))
    libro_calculado = (s_cartola["final"] + dep_transito - egr_no_cobrados
                       - abonos_no_contab + cargos_no_contab)
    diferencia = libro_calculado - s_libro["final"]
    libro_ajustado = s_libro["final"] + abonos_no_contab - cargos_no_contab
    cuadro = [
        ("Saldo según cartola", s_cartola["final"]),
        ("(+) Depósitos y abonos en tránsito (en libro, no en cartola)", dep_transito),
        ("(-) Cheques y egresos girados y no cobrados (en libro, no en cartola)", -egr_no_cobrados),
        ("(-) Abonos en cartola no contabilizados", -abonos_no_contab),
        ("(+) Cargos en cartola no contabilizados", cargos_no_contab),
        ("(=) Saldo según libro calculado", libro_calculado),
        ("Saldo según libro banco", s_libro["final"]),
        ("Diferencia no explicada", diferencia),
        ("Saldo del libro una vez contabilizadas las partidas de banco", libro_ajustado),
    ]

    # ---- archivos
    salida = Path(args.salida)
    filas_conc = []
    for k in calces:
        n = max(len(k["cartola"]), len(k["libro"]))
        for i in range(n):
            mc = k["cartola"][i] if i < len(k["cartola"]) else None
            ml = k["libro"][i] if i < len(k["libro"]) else None
            uno = len(k["cartola"]) == 1 and len(k["libro"]) == 1
            filas_conc.append({
                "id_calce": k["id"], "regla": k["regla"],
                "fecha_cartola": mc["fecha"].isoformat() if mc else "",
                "descripcion_cartola": mc["descripcion"] if mc else "",
                "documento_cartola": mc["documento"] if mc else "",
                "monto_cartola": int(mc["monto"]) if mc and mc["monto"] == int(mc["monto"]) else (mc["monto"] if mc else ""),
                "fecha_libro": ml["fecha"].isoformat() if ml else "",
                "glosa_libro": ml["descripcion"] if ml else "",
                "documento_libro": ml["documento"] if ml else "",
                "monto_libro": int(ml["monto"]) if ml and ml["monto"] == int(ml["monto"]) else (ml["monto"] if ml else ""),
                "dias_diferencia": (ml["fecha"] - mc["fecha"]).days if uno else "",
                "origen_cartola": mc["origen"] if mc else "", "origen_libro": ml["origen"] if ml else "",
                "observacion": k["observacion"]})
    campos_conc = ["id_calce", "regla", "fecha_cartola", "descripcion_cartola", "documento_cartola",
                   "monto_cartola", "fecha_libro", "glosa_libro", "documento_libro", "monto_libro",
                   "dias_diferencia", "origen_cartola", "origen_libro", "observacion"]

    filas_pb, asientos, sin_cuenta = [], [], 0
    for n, m in enumerate(pend_banco, 1):
        r = regla_para(m, reglas)
        sin_cuenta += 0 if r else 1
        monto = abs(m["monto"])
        filas_pb.append({"fecha": m["fecha"].isoformat(), "descripcion": m["descripcion"],
                         "documento": m["documento"],
                         "cargo": _num(monto) if m["monto"] < 0 else 0,
                         "abono": _num(monto) if m["monto"] > 0 else 0,
                         "cuenta_propuesta": r["cuenta"] if r else "",
                         "regla_glosa": r["patron"] if r else "", "origen": m["origen"]})
        comp = f"CB-{n:03d}"
        glosa = (r["glosa"] if r and r["glosa"] else m["descripcion"]) or "Movimiento bancario"
        contra = r["cuenta"] if r else ""
        debe_cta, haber_cta = (cuenta_banco, contra) if m["monto"] > 0 else (contra, cuenta_banco)
        for cta, debe, haber in ((debe_cta, monto, 0), (haber_cta, 0, monto)):
            asientos.append({"fecha": m["fecha"].isoformat(), "comprobante": comp, "cuenta": cta,
                             "nombre_cuenta": plan.get(cta, "") if cta else "[SIN CUENTA: definir]",
                             "glosa": glosa, "debe": _num(debe), "haber": _num(haber),
                             "documento": m["documento"]})
    filas_pl = [{"fecha": m["fecha"].isoformat(), "glosa": m["descripcion"], "documento": m["documento"],
                 "debe": _num(m["monto"]) if m["monto"] > 0 else 0,
                 "haber": _num(-m["monto"]) if m["monto"] < 0 else 0,
                 "tipo": "deposito_en_transito" if m["monto"] > 0 else "egreso_girado_no_cobrado",
                 "origen": m["origen"]} for m in pend_libro]

    archivos = [
        c.escribir_csv(salida / "conciliados.csv", filas_conc, campos_conc),
        c.escribir_csv(salida / "pendientes_banco.csv", filas_pb,
                       ["fecha", "descripcion", "documento", "cargo", "abono", "cuenta_propuesta",
                        "regla_glosa", "origen"]),
        c.escribir_csv(salida / "pendientes_libro.csv", filas_pl,
                       ["fecha", "glosa", "documento", "debe", "haber", "tipo", "origen"]),
        c.escribir_csv(salida / "cuadro_conciliacion.csv",
                       [{"concepto": k, "monto": _num(v)} for k, v in cuadro], ["concepto", "monto"]),
        c.escribir_csv(salida / "asientos_propuestos.csv", asientos,
                       ["fecha", "comprobante", "cuenta", "nombre_cuenta", "glosa", "debe", "haber",
                        "documento"]),
    ]

    debe_as = sum(Decimal(str(a["debe"])) for a in asientos)
    haber_as = sum(Decimal(str(a["haber"])) for a in asientos)
    por_regla = {}
    for k in calces:
        por_regla[k["regla"]] = por_regla.get(k["regla"], 0) + 1
    calzado_cartola = sum((m["monto"] for k in calces for m in k["cartola"]), Decimal(0))
    calzado_libro = sum((m["monto"] for k in calces for m in k["libro"]), Decimal(0))
    cuadra = diferencia == 0
    if not cuadra:
        adv.append("La conciliación NO cuadra: revise saldos iniciales, período de ambos archivos "
                   "y partidas pendientes de conciliaciones anteriores (--pendientes-anteriores).")
    if sin_cuenta:
        adv.append(f"{sin_cuenta} partida(s) de banco no contabilizada(s) quedaron sin cuenta "
                   f"propuesta: defínalas o agregue reglas en --reglas.")
    return {
        "ok": cuadra and sin_cuenta == 0 and calzado_cartola == calzado_libro
              and debe_as == haber_as and s_cartola["coherente"] and s_libro["coherente"],
        "periodo": {"desde": desde, "hasta": hasta},
        "parametros_de_calce": {"ventana_dias": args.ventana, "max_grupo": args.max_grupo,
                                "max_candidatos": args.max_candidatos,
                                "max_combinaciones": args.max_combinaciones},
        "reglas_de_calce": EXPLICACION_REGLAS,
        "saldos": {"cartola": _saldo_json(s_cartola), "libro": _saldo_json(s_libro)},
        "movimientos": {"cartola": len(cartola), "libro": len(libro),
                        "pendientes_anteriores_libro": len(ant_libro),
                        "pendientes_anteriores_banco": len(ant_banco)},
        "calces": {"total": len(calces), "por_regla": por_regla,
                   "monto_calzado_cartola": _num(calzado_cartola),
                   "monto_calzado_libro": _num(calzado_libro)},
        "pendientes_banco": {"cantidad": len(pend_banco), "cargos_no_contabilizados": _num(cargos_no_contab),
                             "abonos_no_contabilizados": _num(abonos_no_contab), "sin_cuenta": sin_cuenta},
        "pendientes_libro": {"cantidad": len(pend_libro), "depositos_en_transito": _num(dep_transito),
                             "egresos_no_cobrados": _num(egr_no_cobrados)},
        "cuadro_conciliacion": [{"concepto": k, "monto": _num(v)} for k, v in cuadro],
        "cuadratura": {"saldo_libro_calculado": _num(libro_calculado), "saldo_libro": _num(s_libro["final"]),
                       "diferencia_no_explicada": _num(diferencia), "cuadra": cuadra,
                       "calces_suman_igual": calzado_cartola == calzado_libro,
                       "asientos_debe": _num(debe_as), "asientos_haber": _num(haber_as),
                       "asientos_cuadran": debe_as == haber_as},
        "asientos_propuestos": {"comprobantes": len(pend_banco), "sin_cuenta": sin_cuenta,
                                "nota": "Propuesta para revisión; no se ha contabilizado nada."},
        "alertas": alertas, "combinaciones_no_resueltas": notas,
        "advertencias": adv, "archivos": [str(a) for a in archivos],
    }


def _num(v):
    v = Decimal(v)
    return int(v) if v == v.to_integral_value() else float(v)


def _monto_arg(v):
    return None if v is None else c.parse_monto(v, vacio_es_cero=False)


def _saldo_json(s):
    return {"inicial": _num(s["inicial"]), "movimientos": _num(s["movimientos"]),
            "final": _num(s["final"]), "fuente": s["fuente"], "coherente": s["coherente"]}


def construir_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Concilia una cartola bancaria CSV contra el libro banco o la cuenta Banco del libro diario.",
        epilog="Ejemplo: conciliacion_bancaria.py --cartola cartola.csv --libro libro_banco.csv "
               "--reglas reglas.json --salida salida/")
    p.add_argument("--cartola", required=True, help="Cartola bancaria en CSV.")
    p.add_argument("--libro", help="Libro banco en CSV (fecha, glosa, documento, debe, haber[, saldo]).")
    p.add_argument("--diario", help="Libro diario en CSV; se usan las líneas de --cuenta.")
    p.add_argument("--cuenta", help="Código de la cuenta Banco dentro del diario.")
    p.add_argument("--cuenta-banco", help="Cuenta Banco para los asientos propuestos (por defecto --cuenta o 1102).")
    p.add_argument("--mapa", help="JSON con el mapeo de columnas: {\"cartola\": {\"fecha\": ..., \"cargo\": ..., "
                                  "\"abono\": ..., \"monto\": ..., \"documento\": ..., \"saldo\": ..., \"anio\": 2026, "
                                  "\"monto_positivo_es\": \"abono\"}, \"libro\": {\"debe\": ..., \"haber\": ...}}")
    p.add_argument("--reglas", help="JSON de reglas de glosa: [{\"patron\": regex, \"cuenta\": código, "
                                    "\"tipo\": cargo|abono (opcional), \"glosa\": texto (opcional)}]")
    p.add_argument("--plan", default=str(c.RAIZ_SKILL / "assets" / "plan_de_cuentas.csv"),
                   help="Plan de cuentas (codigo;nombre;...).")
    p.add_argument("--desde", help="Fecha inicial del período (inclusive).")
    p.add_argument("--hasta", help="Fecha final del período (inclusive).")
    p.add_argument("--anio", type=int, help="Año para cartolas cuya fecha viene como DD/MM.")
    p.add_argument("--saldo-cartola", help="Saldo final de la cartola (si no hay columna saldo).")
    p.add_argument("--saldo-inicial-cartola", help="Saldo inicial de la cartola.")
    p.add_argument("--saldo-libro", help="Saldo final del libro banco.")
    p.add_argument("--saldo-inicial-libro", help="Saldo inicial del libro banco.")
    p.add_argument("--pendientes-anteriores", help="pendientes_libro.csv de la conciliación anterior.")
    p.add_argument("--pendientes-banco-anteriores", help="pendientes_banco.csv de la conciliación anterior.")
    p.add_argument("--ventana", type=int, default=5, help="Días de tolerancia entre fechas (defecto 5).")
    p.add_argument("--max-grupo", type=int, default=4,
                   help="Máximo de movimientos que pueden sumar uno (defecto 4; 1 desactiva la pasada).")
    p.add_argument("--max-candidatos", type=int, default=12, help="Candidatos por partida en la pasada de grupos.")
    p.add_argument("--max-combinaciones", type=int, default=5000, help="Tope de combinaciones por partida.")
    p.add_argument("--salida", default="salida_conciliacion", help="Carpeta de salida.")
    return p


def main(argv=None) -> int:
    args = construir_parser().parse_args(argv)
    if args.cuenta_banco is None and args.cuenta is None:
        args.cuenta_banco = "1102"
    if args.ventana < 0:
        raise c.ErrorDatos("--ventana no puede ser negativa.")
    try:
        resultado = conciliar(args)
    except OSError as e:           # archivo inexistente o ilegible: error de datos, no traza
        raise c.ErrorDatos(f"No se pudo leer o escribir un archivo: {e}") from e
    except json.JSONDecodeError as e:
        raise c.ErrorDatos(f"JSON inválido en --mapa o --reglas: {e}") from e
    return c.emitir(resultado, args.salida)


if __name__ == "__main__":
    c.ejecutar(main)
