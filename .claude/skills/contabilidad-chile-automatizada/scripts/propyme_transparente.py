#!/usr/bin/env python3
"""Libro de Caja y borrador de base imponible del régimen de transparencia tributaria
(LIR art. 14 letra D N° 8): ingresos percibidos menos egresos pagados.

Lee los CSV de detalle del RCV (ventas y compras, de uno o varios meses), un archivo de
cobros y pagos de esos documentos y un archivo de otros movimientos de caja
(remuneraciones, honorarios, boletas, préstamos, retiros, etc.). Con eso arma el Libro
de Caja en las columnas C1 a C15 de la resolución cargada en
parametros/propyme_transparente.json, el resumen mensual, los documentos pendientes de
cobro y de pago, y la asignación de la base a los propietarios según los porcentajes que
informe el usuario.

Solo lee y calcula. No decide qué movimientos afectan la base: en --otros el usuario lo
declara línea a línea. No presenta nada en el SII. Nada normativo en el código.

Ejemplo:
  python scripts/propyme_transparente.py --ejercicio 2026 --rut 76543210-3 \
      --ventas rcv_venta_2026-*.csv --compras rcv_compra_2026-*.csv \
      --pagos pagos_2026.csv --otros otros_2026.csv --saldo-inicial 1500000 \
      --propietarios propietarios.csv --salida salida/transparente_2026
"""
from __future__ import annotations

import argparse
import glob
import sys
from collections import defaultdict
from datetime import date
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import comunes as c  # noqa: E402
import rcv_centralizacion as rcv  # noqa: E402

ROTULO = ("BORRADOR: papel de trabajo para contrastar con la propuesta del SII. Determinar la "
          "base imponible, presentar declaraciones juradas y el F22 es decisión del usuario.")
CERO = Decimal(0)
# Anomalías del lector del RCV que dependen del período mensual del F29 y aquí no aplican.
ANOMALIAS_DE_PERIODO = {"FECHA_FUERA_PERIODO", "FECHA_POSTERIOR_AL_PERIODO",
                        "CREDITO_FUERA_DE_PLAZO", "DOCUMENTO_PERIODO_ANTERIOR"}
# Anomalías que dejan documentos fuera o en duda: impiden dar el libro por cuadrado.
ANOMALIAS_GRAVES = {"FILA_NO_INTERPRETABLE", "TIPO_DOC_DESCONOCIDO", "LIQUIDACION_FACTURA",
                    "FOLIO_DUPLICADO", "TOTAL_NO_CUADRA", "MONTO_NEGATIVO", "FECHA_INVALIDA"}
CAMPOS_LIBRO = ["c1_correlativo", "c2_tipo_operacion", "c3_numero_documento", "c4_tipo_documento",
                "c5_rut_emisor", "c6_fecha", "c7_glosa", "c8_monto_flujo", "c9_monto_base", "origen"]
CAMPOS_PENDIENTE = ["registro", "tipo_doc", "folio", "rut", "razon_social", "fecha", "total",
                    "pagado_en_caja", "compensado", "pendiente"]
MEDIOS_SIN_FLUJO = ("compensacion", "aplicacion_nc", "nota_de_credito")


def folio_norm(texto) -> str:
    t = str(texto or "").strip()
    return str(int(t)) if t.isdigit() else t.upper()


def tipo_norm(texto) -> str:
    t = str(texto or "").strip()
    return str(int(t)) if t.isdigit() else c.normalizar(t)


def fecha_de(texto, donde) -> date:
    try:
        return c.parse_fecha(texto)
    except (c.ErrorDatos, ValueError) as e:
        raise c.ErrorDatos(f"{donde}: fecha no válida {texto!r}") from e


def si_no(texto, donde):
    t = c.normalizar(texto)
    if t in ("si", "s", "1", "true", "x"):
        return True
    if t in ("no", "n", "0", "false"):
        return False
    raise c.ErrorDatos(f"{donde}: 'afecta_base' debe ser si o no (viene {texto!r}); "
                       "el script no decide qué movimientos afectan la base imponible.")


# ------------------------------------------------------------------ documentos del RCV
def expandir(rutas):
    """Expande comodines (la consola de Windows no lo hace) y exige que cada archivo exista."""
    salida = []
    for r in rutas or []:
        halladas = sorted(glob.glob(r)) if glob.has_magic(r) else [r]
        if not halladas or not all(Path(h).is_file() for h in halladas):
            raise c.ErrorDatos(f"No se encontró el archivo de RCV {r!r}")
        salida.extend(halladas)
    return salida


def leer_documentos(rutas, registro, pr):
    """Devuelve {clave: documento} con total a cobrar o pagar y monto que afecta la base."""
    filas = []
    for ruta in expandir(rutas):
        filas.extend(rcv.leer_rcv(ruta, registro))
    if registro == "ventas":
        docs, _ = rcv.procesar_ventas(pr, filas)
    else:
        docs, excluidos = rcv.procesar_compras(pr, filas)
        if excluidos:
            pr.advertencias.append(f"{len(excluidos)} documento(s) de compra caracterizados como 'no incluir' "
                                   "quedaron fuera; si se pagaron y son gasto, agréguelos en --otros.")
    indice = {}
    for d in docs:
        if not d["fecha"]:
            continue
        s = d["signo"]
        if registro == "ventas":
            base = d["neto"] + d["exento"]
        else:
            base = d["bruto"] - d["iva_rec"] - d["iva_uc"]
            if d["iva_uc"]:
                pr.advertencias.append(
                    f"Compra {d['tipo']}-{d['folio']} ({d['rut']}): IVA de uso común {c.fmt_clp(d['iva_uc'])} "
                    "excluido completo del egreso; agregue en --otros la parte no recuperable.")
        if d["total"] == 0:
            pr.advertencias.append(f"Documento de {registro} {d['tipo']}-{d['folio']} con total 0: omitido.")
            continue
        rut = c.limpiar_rut(d["rut"])
        clave = (d["tipo"], folio_norm(d["folio"])) + ((rut,) if registro == "compras" else ())
        if clave in indice:
            continue  # el lector ya informó FOLIO_DUPLICADO
        indice[clave] = {
            "registro": registro, "tipo": d["tipo"], "folio": folio_norm(d["folio"]), "rut": d["rut"],
            "razon": d["razon"], "fecha": date.fromisoformat(d["fecha"]), "signo": s,
            "total": d["total"], "base": base, "nombre_tipo": d["nombre_tipo"],
            "caja": CERO, "compensado": CERO, "base_reconocida": 0, "pagos": 0}
    return indice


def leer_pagos(ruta):
    pagos = []
    if not ruta:
        return pagos
    for n, f in enumerate(c.leer_csv(ruta), start=2):
        donde = f"Pagos, fila {n}"
        reg = c.normalizar(c.columna(f, "registro", "libro"))
        reg = {"venta": "ventas", "ventas": "ventas", "compra": "compras", "compras": "compras"}.get(reg)
        if reg is None:
            raise c.ErrorDatos(f"{donde}: 'registro' debe ser venta o compra.")
        monto = c.parse_monto(c.columna(f, "monto"), vacio_es_cero=False)
        if monto <= 0:
            raise c.ErrorDatos(f"{donde}: el monto debe ser positivo (una devolución se anota contra la "
                               "nota de crédito, también en positivo).")
        pagos.append({
            "fila": n, "registro": reg, "fecha": fecha_de(c.columna(f, "fecha"), donde),
            "tipo": tipo_norm(c.columna(f, "tipo_doc", "tipo")), "folio": folio_norm(c.columna(f, "folio")),
            "rut": c.limpiar_rut(c.columna(f, "rut", obligatorio=False)), "monto": monto,
            "sin_flujo": c.normalizar(c.columna(f, "medio", obligatorio=False)) in MEDIOS_SIN_FLUJO,
            "glosa": c.columna(f, "glosa", obligatorio=False)})
    return pagos


def leer_otros(ruta, ejercicio, adv):
    filas = []
    if not ruta:
        return filas
    for n, f in enumerate(c.leer_csv(ruta), start=2):
        donde = f"Otros movimientos, fila {n}"
        tipo = c.normalizar(c.columna(f, "tipo"))
        if tipo not in ("ingreso", "egreso"):
            raise c.ErrorDatos(f"{donde}: 'tipo' debe ser ingreso o egreso.")
        fecha = fecha_de(c.columna(f, "fecha"), donde)
        monto = c.parse_monto(c.columna(f, "monto"), vacio_es_cero=False)
        base_txt = str(c.columna(f, "monto_base", obligatorio=False)).strip()
        if base_txt:
            base = c.parse_monto(base_txt)
        else:
            base = monto if si_no(c.columna(f, "afecta_base", obligatorio=False), donde) else CERO
        if monto < 0 or base < 0:
            raise c.ErrorDatos(f"{donde}: monto y monto_base no pueden ser negativos; use el tipo contrario.")
        rut = str(c.columna(f, "rut", obligatorio=False)).strip()
        if rut and not c.validar_rut(rut):
            raise c.ErrorDatos(f"{donde}: RUT inválido {rut!r}")
        if fecha.year != ejercicio:
            adv.append(f"{donde}: fecha {fecha.isoformat()} fuera del ejercicio {ejercicio}; línea omitida.")
            continue
        filas.append({"fecha": fecha, "tipo": tipo, "monto": monto, "base": base,
                      "glosa": c.columna(f, "glosa"), "rut": rut,
                      "documento": c.columna(f, "documento", "folio", obligatorio=False),
                      "tipo_doc": c.columna(f, "tipo_doc", obligatorio=False),
                      "concepto": c.columna(f, "concepto", "categoria", obligatorio=False) or "sin concepto"})
    return filas


def leer_propietarios(ruta):
    props = []
    for n, f in enumerate(c.leer_csv(ruta), start=2):
        rut = c.columna(f, "rut")
        if not c.validar_rut(rut):
            raise c.ErrorDatos(f"Propietarios, fila {n}: RUT inválido {rut!r}")
        pct = c.parse_monto(str(c.columna(f, "porcentaje", "participacion")).replace("%", ""), vacio_es_cero=False)
        if pct <= 0:
            raise c.ErrorDatos(f"Propietarios, fila {n}: porcentaje debe ser mayor que cero.")
        props.append({"rut": c.formatear_rut(rut), "nombre": c.columna(f, "nombre", "razon_social", obligatorio=False),
                      "porcentaje": pct})
    if not props:
        raise c.ErrorDatos("El archivo de propietarios no tiene filas.")
    total = sum(p["porcentaje"] for p in props)
    if total != 100:
        raise c.ErrorDatos(f"Los porcentajes de los propietarios suman {total} y deben sumar 100.")
    if len({p["rut"] for p in props}) != len(props):
        raise c.ErrorDatos("Hay propietarios con RUT repetido.")
    return props


def repartir(monto: int, props):
    """Reparte en pesos enteros por porcentaje; el resto se asigna al mayor residuo."""
    exactos = [Decimal(monto) * p["porcentaje"] / 100 for p in props]
    enteros = [int(e) for e in exactos]
    orden = sorted(range(len(props)), key=lambda i: (enteros[i] - exactos[i], i))
    for i in orden[:monto - sum(enteros)]:
        enteros[i] += 1
    return enteros


# ------------------------------------------------------------------ construcción
def construir(args):
    ejercicio = int(args.ejercicio)
    if not c.validar_rut(args.rut):
        raise c.ErrorDatos(f"RUT de la empresa inválido: {args.rut!r}")
    rut_empresa = c.formatear_rut(args.rut)
    par = c.cargar_parametros("propyme_transparente", args.parametros)
    adv: list[str] = []
    norma = c.parametro(par, "libro_caja_norma", adv)
    tipos_op = c.parametro(par, "libro_caja_tipos_operacion", adv)
    columnas = c.parametro(par, "libro_caja_columnas", adv)
    totales_def = dict(c.parametro(par, "libro_caja_totales", adv))
    totales_def["C15"] = c.parametro(par, "libro_caja_total_c15", adv)
    adv.append("[VERIFICAR: la columna C4 lleva el código de documento del RCV o el texto del usuario, no "
               "la tabla de tipos de documento del Anexo 4 de la resolución (no cargada)]")

    pr = rcv.Proceso((ejercicio, 12), c.cargar_parametros("iva", args.parametros), c.parse_monto(args.tolerancia))
    docs = {"ventas": leer_documentos(args.ventas, "ventas", pr),
            "compras": leer_documentos(args.compras, "compras", pr)}
    adv.extend(a for a in pr.advertencias if a not in adv)
    anomalias = [a for a in pr.anomalias if a["codigo"] not in ANOMALIAS_DE_PERIODO]
    graves = [a for a in anomalias if a["codigo"] in ANOMALIAS_GRAVES]
    inconsistencias = [f"RCV {a['registro']}: {a['codigo']} en {a['tipo_doc']}-{a['folio']}: {a['detalle']}"
                       for a in graves]
    if len(anomalias) > len(graves):
        adv.append(f"{len(anomalias) - len(graves)} anomalía(s) de IVA o de datos en el RCV que no alteran el "
                   "libro de caja: revíselas con rcv_centralizacion.py.")

    fin = date(ejercicio, 12, 31)
    filas = []  # (fecha, orden, fila)

    def flujo(fecha, es_ingreso, monto, base, numero, tipo_doc, rut, glosa, origen):
        filas.append((fecha, len(filas), {
            "c2_tipo_operacion": tipos_op["ingreso"] if es_ingreso else tipos_op["egreso"],
            "c3_numero_documento": numero, "c4_tipo_documento": tipo_doc, "c5_rut_emisor": rut,
            "c6_fecha": fecha.isoformat(), "c7_glosa": glosa, "c8_monto_flujo": c.pesos(monto),
            "c9_monto_base": c.pesos(base), "origen": origen}))

    def aplicar(doc, fecha, monto, sin_flujo, glosa=""):
        doc["pagos"] += 1
        if sin_flujo:
            doc["compensado"] += monto
            return
        previa = doc["base_reconocida"]
        doc["caja"] += monto
        doc["base_reconocida"] = c.pesos(doc["caja"] * doc["base"] / doc["total"])
        if fecha.year != ejercicio:
            return
        venta = doc["registro"] == "ventas"
        es_ingreso = venta == (doc["signo"] > 0)
        accion = "Devolución" if doc["signo"] < 0 else "Cobro" if venta else "Pago"
        glosa = glosa or (f"{accion} {doc['nombre_tipo']}" + (f" - {doc['razon']}" if doc["razon"] else ""))
        flujo(fecha, es_ingreso, monto, doc["base_reconocida"] - previa, doc["folio"], doc["tipo"],
              rut_empresa if venta else c.formatear_rut(doc["rut"]), glosa, doc["registro"])

    pagos = sorted(leer_pagos(args.pagos), key=lambda p: (p["fecha"], p["fila"]))
    posteriores = 0
    for p in pagos:
        if p["fecha"] > fin:
            posteriores += 1
            continue
        indice = docs[p["registro"]]
        if p["registro"] == "compras" and p["rut"]:
            candidatos = [indice.get((p["tipo"], p["folio"], p["rut"]))]
        else:
            candidatos = [d for k, d in indice.items() if k[0] == p["tipo"] and k[1] == p["folio"]]
        candidatos = [d for d in candidatos if d]
        if len(candidatos) != 1:
            inconsistencias.append(
                f"Pagos, fila {p['fila']}: " + ("no existe" if not candidatos else "hay más de un")
                + f" documento de {p['registro']} tipo {p['tipo']} folio {p['folio']}"
                + (f" RUT {p['rut']}" if p["rut"] else "") + " en los RCV entregados; línea no aplicada.")
            continue
        doc = candidatos[0]
        if doc["caja"] + doc["compensado"] + p["monto"] > doc["total"]:
            inconsistencias.append(
                f"Pagos, fila {p['fila']}: el documento {doc['tipo']}-{doc['folio']} de {p['registro']} quedaría "
                f"pagado en exceso (total {c.fmt_clp(doc['total'])}); línea no aplicada.")
            continue
        aplicar(doc, p["fecha"], p["monto"], p["sin_flujo"], p["glosa"])
    if posteriores:
        adv.append(f"{posteriores} cobro(s) o pago(s) posteriores al {fin.isoformat()} no se consideraron.")

    if args.sin_pago == "contado":
        n = 0
        for reg in ("ventas", "compras"):
            for doc in docs[reg].values():
                if doc["pagos"] == 0 and doc["fecha"].year == ejercicio:
                    aplicar(doc, doc["fecha"], doc["total"], False)
                    n += 1
        if n:
            adv.append(f"--sin-pago contado: {n} documento(s) sin cobro ni pago informado se trataron como "
                       "pagados al contado en su fecha de emisión. Es un supuesto del usuario, no un hecho comprobado.")

    otros = leer_otros(args.otros, ejercicio, adv)
    for o in otros:
        flujo(o["fecha"], o["tipo"] == "ingreso", o["monto"], o["base"], o["documento"], o["tipo_doc"],
              c.formatear_rut(o["rut"]) if o["rut"] else "", o["glosa"], "otros: " + o["concepto"])

    if args.saldo_inicial is None:
        saldo_inicial = CERO
        adv.append("No se informó --saldo-inicial: se usó 0. Informe el saldo de caja y bancos al inicio del ejercicio.")
    else:
        saldo_inicial = c.parse_monto(args.saldo_inicial)

    # ---------------- libro de caja
    libro = [{"c1_correlativo": 1, "c2_tipo_operacion": tipos_op["saldo_inicial"], "c3_numero_documento": "",
              "c4_tipo_documento": "", "c5_rut_emisor": "", "c6_fecha": date(ejercicio, 1, 1).isoformat(),
              "c7_glosa": "Saldo inicial", "c8_monto_flujo": c.pesos(saldo_inicial), "c9_monto_base": 0,
              "origen": "saldo inicial"}]
    for _, _, fila in sorted(filas, key=lambda x: (x[0], x[1])):
        fila["c1_correlativo"] = len(libro) + 1
        libro.append(fila)

    ing = [f for f in libro if f["c2_tipo_operacion"] == tipos_op["ingreso"]]
    egr = [f for f in libro if f["c2_tipo_operacion"] == tipos_op["egreso"]]
    c10 = c.pesos(saldo_inicial) + sum(f["c8_monto_flujo"] for f in ing)
    c11 = sum(f["c8_monto_flujo"] for f in egr)
    c13 = sum(f["c9_monto_base"] for f in ing)
    c14 = sum(f["c9_monto_base"] for f in egr)
    totales = {"C10": c10, "C11": c11, "C12": c10 - c11, "C13": c13, "C14": c14, "C15": c13 - c14}

    mensual = defaultdict(lambda: {"ingresos_caja": 0, "egresos_caja": 0, "ingresos_base": 0, "egresos_base": 0})
    conceptos = defaultdict(lambda: {"flujo": 0, "base": 0})
    for f in ing + egr:
        lado = "ingresos" if f in ing else "egresos"
        m = mensual[f["c6_fecha"][:7]]
        m[lado + "_caja"] += f["c8_monto_flujo"]
        m[lado + "_base"] += f["c9_monto_base"]
        k = (lado, f["origen"])
        conceptos[k]["flujo"] += f["c8_monto_flujo"]
        conceptos[k]["base"] += f["c9_monto_base"]
    filas_mensual = [dict(mes=k, **v, resultado_base=v["ingresos_base"] - v["egresos_base"])
                     for k, v in sorted(mensual.items())]
    filas_conceptos = [{"lado": k[0], "origen": k[1], **v} for k, v in sorted(conceptos.items())]

    # ---------------- pendientes
    pendientes = []
    for reg in ("ventas", "compras"):
        for doc in docs[reg].values():
            if doc["fecha"] > fin:
                continue
            saldo = doc["total"] - doc["caja"] - doc["compensado"]
            if saldo:
                pendientes.append({
                    "registro": reg, "tipo_doc": doc["tipo"], "folio": doc["folio"], "rut": doc["rut"],
                    "razon_social": doc["razon"], "fecha": doc["fecha"].isoformat(),
                    "total": c.pesos(doc["total"] * doc["signo"]), "pagado_en_caja": c.pesos(doc["caja"] * doc["signo"]),
                    "compensado": c.pesos(doc["compensado"] * doc["signo"]), "pendiente": c.pesos(saldo * doc["signo"])})

    # ---------------- controles
    cuadraturas = []

    def control(nombre, a, b):
        cuadra = a == b
        cuadraturas.append({"control": nombre, "valor": a, "esperado": b, "cuadra": cuadra})
        if not cuadra:
            inconsistencias.append(f"Descuadre en '{nombre}': {c.fmt_clp(a)} contra {c.fmt_clp(b)}.")

    salida = Path(args.salida)
    ruta_libro = c.escribir_csv(salida / "libro_caja.csv", libro, CAMPOS_LIBRO)
    releido = c.leer_csv(ruta_libro)
    control("Libro de caja releído: saldo inicial + ingresos - egresos = C12",
            sum((1 if str(f["c2_tipo_operacion"]) != str(tipos_op["egreso"]) else -1) * c.pesos(c.parse_monto(f["c8_monto_flujo"]))
                for f in releido), totales["C12"])
    control("Base por origen = C13 - C14",
            sum(f["base"] if f["lado"] == "ingresos" else -f["base"] for f in filas_conceptos), totales["C15"])
    control("Resultado mensual acumulado = C13 - C14", sum(f["resultado_base"] for f in filas_mensual), totales["C15"])
    for reg in ("ventas", "compras"):
        comp_pos = sum(d["compensado"] for d in docs[reg].values() if d["signo"] > 0)
        comp_neg = sum(d["compensado"] for d in docs[reg].values() if d["signo"] < 0)
        control(f"Compensaciones de {reg}: aplicado a documentos = aplicado a notas de crédito",
                c.pesos(comp_pos), c.pesos(comp_neg))
    if args.saldo_final_caja is not None:
        control("Saldo final del libro (C12) = saldo real de caja y bancos informado",
                totales["C12"], c.pesos(c.parse_monto(args.saldo_final_caja)))
    else:
        adv.append("No se informó --saldo-final-caja: el saldo C12 no se contrastó con caja y bancos.")
    if totales["C12"] < 0:
        inconsistencias.append("El saldo de caja C12 es negativo: faltan ingresos o el saldo inicial.")

    base = totales["C15"]
    archivos = [str(ruta_libro),
                str(c.escribir_csv(salida / "resumen_mensual.csv", filas_mensual,
                                   ["mes", "ingresos_caja", "egresos_caja", "ingresos_base", "egresos_base", "resultado_base"])),
                str(c.escribir_csv(salida / "base_por_origen.csv", filas_conceptos, ["lado", "origen", "flujo", "base"])),
                str(c.escribir_csv(salida / "documentos_pendientes.csv", pendientes, CAMPOS_PENDIENTE))]
    asignacion = []
    if args.propietarios:
        props = leer_propietarios(args.propietarios)
        if base > 0:
            montos = repartir(base, props)
            asignacion = [{"rut": p["rut"], "nombre": p["nombre"], "porcentaje": str(p["porcentaje"]),
                           "base_asignada": m} for p, m in zip(props, montos)]
            control("Base asignada a propietarios = resultado del libro", sum(montos), base)
            archivos.append(str(c.escribir_csv(salida / "asignacion_propietarios.csv", asignacion,
                                               ["rut", "nombre", "porcentaje", "base_asignada"])))
            adv.append("[VERIFICAR: la asignación usa los porcentajes informados por el usuario; confirme que "
                       "corresponden a la forma de reparto que exige el art. 14 letra D N° 8 LIR para esta empresa]")
        else:
            adv.append("El resultado no es positivo: no se asigna base a los propietarios. [VERIFICAR: tratamiento "
                       "de la pérdida como egreso del ejercicio siguiente, art. 14 letra D N° 3 y N° 8 LIR]")

    resultado = {
        "ok": not inconsistencias, "borrador": True, "rotulo": ROTULO,
        "ejercicio": ejercicio, "rut": rut_empresa, "razon_social": args.razon_social or "",
        "norma_libro_caja": norma, "columnas": columnas, "definicion_totales": totales_def,
        "supuesto_sin_pago": args.sin_pago,
        "totales": totales,
        "resultado_libro_caja": base,
        "base_imponible_borrador": base,
        "documentos": {reg: len(docs[reg]) for reg in docs},
        "movimientos": {"ingresos": len(ing), "egresos": len(egr), "otros": len(otros)},
        "pendientes": {"por_cobrar": sum(p["pendiente"] for p in pendientes if p["registro"] == "ventas"),
                       "por_pagar": sum(p["pendiente"] for p in pendientes if p["registro"] == "compras"),
                       "documentos": len(pendientes)},
        "base_por_origen": filas_conceptos, "resumen_mensual": filas_mensual,
        "asignacion_propietarios": asignacion,
        "cuadraturas": cuadraturas, "inconsistencias": inconsistencias,
        "advertencias": adv, "archivos": archivos,
    }
    return resultado


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__.split("\n\n")[0],
        epilog="Archivos: --pagos fecha;registro(venta|compra);tipo_doc;folio;rut;monto;medio;glosa "
               "(medio 'compensacion' = aplicación de nota de crédito, sin flujo de caja). "
               "--otros fecha;tipo(ingreso|egreso);glosa;monto;monto_base o afecta_base(si|no);"
               "concepto;documento;tipo_doc;rut. --propietarios rut;nombre;porcentaje.")
    ap.add_argument("--ejercicio", required=True, type=int, help="Año comercial AAAA.")
    ap.add_argument("--rut", required=True, help="RUT de la empresa.")
    ap.add_argument("--razon-social", help="Razón social (solo para el resultado).")
    ap.add_argument("--ventas", nargs="*", default=[], help="CSV de detalle de ventas del RCV (uno o varios meses).")
    ap.add_argument("--compras", nargs="*", default=[], help="CSV de detalle de compras del RCV (uno o varios meses).")
    ap.add_argument("--pagos", help="CSV de cobros y pagos de los documentos del RCV.")
    ap.add_argument("--otros", help="CSV de otros movimientos de caja, con su efecto en la base declarado por el usuario.")
    ap.add_argument("--sin-pago", choices=("pendiente", "contado"), default="pendiente",
                    help="Documentos del ejercicio sin cobro ni pago informado: 'pendiente' (defecto, no entran al "
                         "libro) o 'contado' (se tratan como pagados en su fecha).")
    ap.add_argument("--saldo-inicial", default=None, help="Saldo de caja y bancos al inicio del ejercicio.")
    ap.add_argument("--saldo-final-caja", default=None, help="Saldo real de caja y bancos al cierre, para cuadrar C12.")
    ap.add_argument("--propietarios", help="CSV rut;nombre;porcentaje para asignar la base.")
    ap.add_argument("--tolerancia", default="0", help="Tolerancia en pesos para validar totales de los documentos.")
    ap.add_argument("--parametros", default=None, help="Carpeta alternativa de parámetros (pruebas).")
    ap.add_argument("--salida", required=True, help="Carpeta donde se escriben los archivos generados.")
    args = ap.parse_args(argv)
    if not (args.ventas or args.compras or args.otros):
        raise c.ErrorDatos("Entregue al menos un RCV (--ventas, --compras) o un archivo --otros.")
    return c.emitir(construir(args), args.salida)


if __name__ == "__main__":
    c.ejecutar(main)
