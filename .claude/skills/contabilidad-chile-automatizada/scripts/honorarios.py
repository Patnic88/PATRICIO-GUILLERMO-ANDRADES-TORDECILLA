#!/usr/bin/env python3
"""Boletas de honorarios: retención según la tasa vigente a la fecha de cada boleta,
conversión bruto <-> líquido, anuladas, resumen por mes y por prestador, total de
retenciones a declarar en el F29 y asiento contable.

Entrada: CSV de boletas recibidas o emitidas. Acepta el formato de la plantilla del skill
informes-financieros-sii (fecha, periodo, rut_emisor, nombre_emisor, bruto, retencion,
liquido, estado) y los encabezados habituales del informe del SII (N°, Estado, Fecha, Rut,
Nombre o Razón Social, Soc. Prof., Brutos, Retenido, Pagado). Basta con el bruto o con el
líquido: lo que falta se calcula con la tasa del año de la boleta.

La tabla de tasas por año (Ley 21.133) se lee de parametros/honorarios.json.
El script solo calcula: no declara ni paga el F29.
"""
from __future__ import annotations

import argparse
import calendar
import json
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

import comunes as c

AREA = "honorarios"
TOLERANCIA = 1  # peso de diferencia admitida por redondeo

CUENTAS = {
    "gasto_honorarios": "5203",
    "retencion_por_pagar": "2107",
    "honorarios_por_pagar": "2102",
    "clientes": "1103",
    "retencion_por_recuperar": "1112",
    "ingresos_por_servicios": "4103",
}

CAMPOS_BOLETA = ["periodo", "fecha", "folio", "rut", "nombre", "estado", "tasa", "bruto",
                 "retencion", "liquido", "retencion_esperada", "diferencia_retencion",
                 "origen_montos", "observaciones"]


def D(x) -> Decimal:
    return x if isinstance(x, Decimal) else Decimal(str(x))


def tasa_para(anio: int, tabla: dict) -> Decimal:
    """Tasa de retención del año calendario de la boleta."""
    anios = sorted(int(k) for k in tabla if k.isdigit())
    if not anios:
        raise c.ErrorDatos("La tabla de tasas de retención no tiene años")
    if anio < anios[0]:
        if "hasta_" + str(anios[0] - 1) not in tabla:
            raise c.ErrorDatos(f"[VERIFICAR: no hay tasa de retención cargada para {anio}]")
        return D(tabla["hasta_" + str(anios[0] - 1)])
    if anio > anios[-1]:
        return D(tabla[str(anios[-1])])   # régimen definitivo: última tasa de la gradualidad
    if str(anio) not in tabla:
        raise c.ErrorDatos(f"[VERIFICAR: no hay tasa de retención cargada para {anio}]")
    return D(tabla[str(anio)])


def fecha_valida(texto: str):
    """comunes.parse_fecha deja pasar ValueError con fechas imposibles (29-02 de un año no
    bisiesto, 31-11): aquí se convierte en ErrorDatos para salir con código 2."""
    try:
        return c.parse_fecha(texto)
    except ValueError as e:
        raise c.ErrorDatos(f"Fecha inexistente en el calendario: {texto!r}") from e


def bruto_desde_liquido(liquido, tasa) -> int:
    return c.pesos(D(liquido) / (1 - D(tasa)))


def es_anulada(estado: str) -> bool:
    e = c.normalizar(estado)
    return e.startswith("anul") or e.startswith("nul") or e == "rechazada"


def estado_reconocido(estado: str) -> bool:
    e = c.normalizar(estado)
    return e == "" or es_anulada(estado) or e.startswith("vig") or e in ("ok", "emitida", "aceptada", "valida")


def leer_boletas(ruta, tabla: dict) -> list[dict]:
    boletas = []
    for i, f in enumerate(c.leer_csv(ruta), start=2):
        def col(*alias):
            return c.columna(f, *alias, obligatorio=False)

        fecha_txt = col("fecha", "fecha_emision", "fecha_boleta", "fecha_docto", "emision")
        bruto_txt = col("bruto", "brutos", "honorario_bruto", "monto_bruto", "honorarios_brutos")
        if not fecha_txt and c.normalizar(col("n", "folio", "nombre", "rut")).startswith("total"):
            continue
        if not fecha_txt:
            # Fila de totales o pie del informe: sin fecha y sin RUT no es una boleta.
            if not c.limpiar_rut(col("rut", "rut_emisor", "rut_receptor")):
                continue
            raise c.ErrorDatos(f"Fila {i}: boleta sin fecha")
        try:
            fecha = fecha_valida(fecha_txt)
            bruto = c.parse_monto(bruto_txt) if bruto_txt != "" else None
            ret_txt = col("retencion", "retenido", "retencion_impuesto", "monto_retenido", "impuesto_retenido")
            ret = c.parse_monto(ret_txt) if ret_txt != "" else None
            liq_txt = col("liquido", "pagado", "liquido_pagado", "monto_liquido", "honorario_liquido")
            liq = c.parse_monto(liq_txt) if liq_txt != "" else None
        except c.ErrorDatos as e:
            raise c.ErrorDatos(f"Fila {i}: {e}") from e
        rut_txt = col("rut", "rut_emisor", "rut_receptor", "rut_prestador", "rut_cliente")
        per_txt = col("periodo", "periodo_tributario")
        if per_txt:
            a, m = c.parse_periodo(per_txt)
        else:
            a, m = fecha.year, fecha.month
        obs = []
        rut_ok = c.validar_rut(rut_txt)
        if not rut_ok:
            obs.append("RUT inválido")
        anulada = es_anulada(col("estado", "estado_boleta"))
        if not estado_reconocido(col("estado", "estado_boleta")):
            obs.append(f"Estado no reconocido ({col('estado', 'estado_boleta')}): tratada como vigente")
        tasa = tasa_para(fecha.year, tabla)

        if bruto is None and liq is None:
            raise c.ErrorDatos(f"Fila {i}: la boleta no trae bruto ni líquido")
        if bruto is None:
            origen = "bruto calculado desde el líquido"
            if ret is not None:
                bruto = liq + ret
                origen = "bruto = líquido + retención"
            else:
                bruto = D(bruto_desde_liquido(liq, tasa))
                ret = bruto - liq
        elif ret is None and liq is None:
            origen = "retención y líquido calculados desde el bruto"
            ret = D(c.pesos(bruto * tasa))
            liq = bruto - ret
        elif ret is None:
            origen = "retención = bruto - líquido"
            ret = bruto - liq
        elif liq is None:
            origen = "líquido = bruto - retención"
            liq = bruto - ret
        else:
            origen = "archivo"
        bruto, ret, liq = c.pesos(bruto), c.pesos(ret), c.pesos(liq)
        esperada = c.pesos(D(bruto) * tasa)
        if c.normalizar(col("soc_prof", "sociedad_profesionales", "soc_profesional")) in ("si", "s", "x", "1"):
            obs.append("Sociedad de profesionales")
        boletas.append({
            "periodo": f"{a:04d}-{m:02d}", "fecha": fecha.isoformat(),
            "folio": col("folio", "n", "numero", "n_boleta", "nro", "numero_boleta"),
            "rut": c.formatear_rut(rut_txt) if rut_ok else rut_txt,
            "nombre": col("nombre", "nombre_emisor", "nombre_o_razon_social", "razon_social",
                          "nombre_receptor", "prestador", "cliente"),
            "estado": "anulada" if anulada else "vigente",
            "tasa": str(tasa), "bruto": bruto, "retencion": ret, "liquido": liq,
            "retencion_esperada": esperada, "diferencia_retencion": ret - esperada,
            "origen_montos": origen, "_obs": obs, "_rut_ok": rut_ok, "_fila": i,
        })
    return boletas


def clasificar(boletas: list[dict], tipo: str = "recibidas") -> tuple[list[str], list[str]]:
    """Marca observaciones por boleta y devuelve (partidas sin resolver, avisos)."""
    partidas, avisos = [], []
    vistos = {}
    sin_ret = 0
    for b in boletas:
        ident = f"fila {b['_fila']} (folio {b['folio'] or 's/n'}, {b['rut']})"
        # Recibidas: el folio es propio de cada emisor. Emitidas: el folio es del cliente
        # y no puede repetirse aunque cambie el receptor.
        if b["folio"] and (b["_rut_ok"] or tipo == "emitidas"):
            clave = b["folio"] if tipo == "emitidas" else (b["rut"], b["folio"])
            if clave in vistos:
                b["_obs"].append("Duplicada")
                partidas.append(f"Boleta duplicada: {ident} repite la fila {vistos[clave]}")
            vistos.setdefault(clave, b["_fila"])
        if b["estado"] == "anulada":
            b["_obs"].append("Anulada: excluida de totales")
        else:
            if not b["_rut_ok"]:
                partidas.append(f"RUT inválido: {ident}")
            if b["bruto"] <= 0:
                b["_obs"].append("Bruto no positivo")
                partidas.append(f"Monto bruto no positivo: {ident}")
            if abs(b["bruto"] - b["retencion"] - b["liquido"]) > TOLERANCIA:
                b["_obs"].append("Bruto - retención distinto del líquido")
                partidas.append(f"Bruto - retención no coincide con el líquido: {ident}")
            if b["retencion"] == 0 and b["bruto"] > 0:
                b["_obs"].append("Sin retención de terceros")
                sin_ret += 1
            elif abs(b["diferencia_retencion"]) > TOLERANCIA:
                b["_obs"].append(f"Retención distinta de la tasa del año ({b['tasa']})")
                partidas.append(f"Retención {c.fmt_clp(b['retencion'])} distinta de la esperada "
                                f"{c.fmt_clp(b['retencion_esperada'])}: {ident}")
        if any(o.startswith("Estado no reconocido") for o in b["_obs"]):
            partidas.append(f"Estado de boleta no reconocido, confirme si está vigente o anulada: {ident}")
        b["observaciones"] = "; ".join(b["_obs"])
    if sin_ret:
        avisos.append(f"{sin_ret} boleta(s) vigentes sin retención: confirme que el emisor retiene y paga por su cuenta "
                      "(o que el receptor no está obligado a retener) antes de cerrar el F29")
    return partidas, avisos


def resumir(vigentes: list[dict], clave) -> dict:
    acum = defaultdict(lambda: {"boletas": 0, "bruto": 0, "retencion": 0, "liquido": 0})
    for b in vigentes:
        r = acum[clave(b)]
        r["boletas"] += 1
        for k in ("bruto", "retencion", "liquido"):
            r[k] += b[k]
    return acum


def nombres_cuentas(ruta_plan) -> dict:
    ruta = Path(ruta_plan) if ruta_plan else c.RAIZ_SKILL / "assets" / "plan_de_cuentas.csv"
    if not ruta.exists():
        raise c.ErrorDatos(f"No existe el plan de cuentas {ruta}")
    return {f["codigo"]: f.get("nombre", "") for f in c.leer_csv(ruta) if f.get("codigo")}


def asientos(por_mes: dict, tipo: str, plan: dict, cuentas: dict) -> list[dict]:
    filas = []
    for periodo in sorted(por_mes):
        r = por_mes[periodo]
        a, m = c.parse_periodo(periodo)
        fecha = f"{a:04d}-{m:02d}-{calendar.monthrange(a, m)[1]:02d}"
        if tipo == "recibidas":
            lineas = [("gasto_honorarios", "Honorarios brutos del mes", r["bruto"], 0),
                      ("retencion_por_pagar", "Retención de honorarios por enterar en F29", 0, r["retencion"]),
                      ("honorarios_por_pagar", "Honorarios líquidos por pagar", 0, r["liquido"])]
        else:
            lineas = [("clientes", "Honorarios líquidos por cobrar", r["liquido"], 0),
                      ("retencion_por_recuperar", "Retención soportada, crédito contra impuesto anual", r["retencion"], 0),
                      ("ingresos_por_servicios", "Honorarios brutos emitidos", 0, r["bruto"])]
        for clave, glosa, debe, haber in lineas:
            if debe == 0 and haber == 0:
                continue
            cod = cuentas[clave]
            if cod not in plan:
                raise c.ErrorDatos(f"La cuenta {cod} ({clave}) no existe en el plan de cuentas entregado")
            filas.append({"fecha": fecha, "comprobante": f"HON-{periodo}", "cuenta": cod,
                          "glosa": f"{glosa} {periodo}", "debe": debe, "haber": haber,
                          "nombre_cuenta": plan[cod]})
    return filas


def procesar(ruta_boletas, tipo: str = "recibidas", periodo_txt=None, salida=None, plan=None,
             parametros_dir=None) -> dict:
    if tipo not in ("recibidas", "emitidas"):
        raise c.ErrorDatos("--tipo debe ser recibidas o emitidas")
    adv: list[str] = []
    par = c.cargar_parametros(AREA, parametros_dir)
    tabla = c.parametro(par, "tasas_retencion", adv)
    codigo_f29 = c.parametro(par, "codigo_f29_retencion_honorarios", adv)
    codigo_ppm = par["parametros"].get("codigo_f29_ppm_segunda_categoria", {}).get("valor")
    boletas = leer_boletas(ruta_boletas, tabla)
    if not boletas:
        raise c.ErrorDatos("El archivo no contiene boletas")
    periodo = None
    if periodo_txt:
        a, m = c.parse_periodo(periodo_txt)
        periodo = f"{a:04d}-{m:02d}"
        fuera = [b for b in boletas if b["periodo"] != periodo]
        boletas = [b for b in boletas if b["periodo"] == periodo]
        if fuera:
            adv.append(f"{len(fuera)} boleta(s) de otros períodos quedaron fuera del proceso de {periodo}")
        if not boletas:
            raise c.ErrorDatos(f"No hay boletas del período {periodo} en el archivo")
    partidas, avisos = clasificar(boletas, tipo)
    adv.extend(avisos)
    vigentes = [b for b in boletas if b["estado"] == "vigente"]
    anuladas = [b for b in boletas if b["estado"] == "anulada"]

    por_mes = resumir(vigentes, lambda b: b["periodo"])
    por_prestador = resumir(vigentes, lambda b: (b["rut"], b["nombre"]))
    plan_nombres = nombres_cuentas(plan)
    libro = asientos(por_mes, tipo, plan_nombres, CUENTAS)

    total = {k: sum(b[k] for b in vigentes) for k in ("bruto", "retencion", "liquido")}
    comprobantes = defaultdict(lambda: [0, 0])
    for l in libro:
        comprobantes[l["comprobante"]][0] += l["debe"]
        comprobantes[l["comprobante"]][1] += l["haber"]
    cuadratura = {
        "bruto_menos_retencion_igual_liquido": total["bruto"] - total["retencion"] == total["liquido"],
        "suma_meses_igual_total": sum(r["bruto"] for r in por_mes.values()) == total["bruto"]
        and sum(r["retencion"] for r in por_mes.values()) == total["retencion"],
        "suma_prestadores_igual_total": sum(r["bruto"] for r in por_prestador.values()) == total["bruto"]
        and sum(r["retencion"] for r in por_prestador.values()) == total["retencion"],
        "asientos_cuadran": all(d == h for d, h in comprobantes.values()),
    }
    if not all(cuadratura.values()):
        partidas.append("Descuadre: revise el bloque 'cuadratura' y las boletas observadas")

    sin_ret_bruto = sum(b["bruto"] for b in vigentes if b["retencion"] == 0)
    if tipo == "recibidas":
        f29 = {"codigo": codigo_f29, "concepto": "Retención de honorarios (boletas recibidas vigentes)",
               "por_periodo": {p: por_mes[p]["retencion"] for p in sorted(por_mes)}}
        if periodo:
            f29["periodo"] = periodo
            f29["monto_a_declarar"] = por_mes[periodo]["retencion"] if periodo in por_mes else 0
    else:
        f29 = {"concepto": "Boletas emitidas: la retención la declara el pagador. El bruto sin retención de "
                           "terceros queda sujeto a pago provisional del emisor.",
               "bruto_sin_retencion_por_periodo": {
                   p: sum(b["bruto"] for b in vigentes if b["periodo"] == p and b["retencion"] == 0)
                   for p in sorted(por_mes)}}
        if sin_ret_bruto:
            if codigo_ppm is None:
                adv.append("[VERIFICAR: código del F29 del pago provisional de segunda categoría para el bruto emitido "
                           "sin retención; cárguelo en parametros/honorarios.json]")
            else:
                c.parametro(par, "codigo_f29_ppm_segunda_categoria", adv)
                f29["codigo_ppm"] = codigo_ppm
                f29["ppm_estimado_por_periodo"] = {
                    p: sum(c.pesos(D(b["bruto"]) * D(b["tasa"])) for b in vigentes
                           if b["periodo"] == p and b["retencion"] == 0)
                    for p in sorted(por_mes)}
                adv.append("Hay boletas emitidas sin retención de terceros: el emisor debe enterar el pago provisional "
                           f"en el F29 (código {codigo_ppm}); 'ppm_estimado_por_periodo' aplica la tasa del año de "
                           "cada boleta sobre el bruto. Confirme con el usuario antes de declarar.")

    archivos = []
    if salida:
        d = Path(salida)
        filas_mes = [{"periodo": p, **por_mes[p]} for p in sorted(por_mes)]
        filas_pre = sorted(({"rut": k[0], "nombre": k[1], **v} for k, v in por_prestador.items()),
                           key=lambda r: (-r["bruto"], r["rut"]))
        archivos = [
            str(c.escribir_csv(d / "boletas_procesadas.csv", boletas, CAMPOS_BOLETA)),
            str(c.escribir_csv(d / "resumen_mensual.csv", filas_mes,
                               ["periodo", "boletas", "bruto", "retencion", "liquido"])),
            str(c.escribir_csv(d / "resumen_prestador.csv", filas_pre,
                               ["rut", "nombre", "boletas", "bruto", "retencion", "liquido"])),
            str(c.escribir_csv(d / "asiento_honorarios.csv", libro,
                               ["fecha", "comprobante", "cuenta", "glosa", "debe", "haber", "nombre_cuenta"])),
        ]
    return {
        "ok": not partidas,
        "script": "honorarios",
        "tipo": tipo,
        "periodo": periodo or "todos los del archivo",
        "boletas_vigentes": len(vigentes),
        "boletas_anuladas": len(anuladas),
        "anuladas": [{"folio": b["folio"], "rut": b["rut"], "fecha": b["fecha"], "bruto": b["bruto"]} for b in anuladas],
        "totales": total,
        "por_periodo": {p: dict(por_mes[p]) for p in sorted(por_mes)},
        "f29": f29,
        "bruto_sin_retencion": sin_ret_bruto,
        "cuadratura": cuadratura,
        "partidas_sin_resolver": partidas,
        "advertencias": adv,
        "archivos": archivos,
    }


def convertir(monto_txt: str, desde: str, fecha_txt: str, parametros_dir=None) -> dict:
    """Conversión puntual bruto <-> líquido con la tasa del año de la fecha."""
    adv: list[str] = []
    par = c.cargar_parametros(AREA, parametros_dir)
    tasa = tasa_para(fecha_valida(fecha_txt).year, c.parametro(par, "tasas_retencion", adv))
    monto = c.parse_monto(monto_txt, vacio_es_cero=False)
    if monto <= 0:
        raise c.ErrorDatos("El monto a convertir debe ser positivo")
    if desde == "bruto":
        bruto = c.pesos(monto)
        ret = c.pesos(D(bruto) * tasa)
    else:
        bruto = bruto_desde_liquido(monto, tasa)
        ret = bruto - c.pesos(monto)
    return {"ok": True, "script": "honorarios", "modo": "conversion", "fecha": fecha_txt, "tasa": str(tasa),
            "bruto": bruto, "retencion": ret, "liquido": bruto - ret, "advertencias": adv, "archivos": []}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="Procesa boletas de honorarios: retención por tasa del año, anuladas, resúmenes, "
                    "retenciones para el F29 y asiento. No declara ni paga nada.")
    ap.add_argument("--boletas", help="CSV de boletas de honorarios (recibidas o emitidas)")
    ap.add_argument("--tipo", choices=["recibidas", "emitidas"], default="recibidas",
                    help="recibidas: el cliente paga honorarios y retiene; emitidas: el cliente es el prestador")
    ap.add_argument("--periodo", help="AAAA-MM. Limita el proceso al período que se declara en el F29")
    ap.add_argument("--salida", help="Carpeta donde se escriben los CSV y resultado.json")
    ap.add_argument("--plan", help="Plan de cuentas del cliente (codigo;nombre;tipo;naturaleza)")
    ap.add_argument("--cuentas", help="JSON que sustituye códigos de cuenta. Claves: " + ", ".join(CUENTAS))
    ap.add_argument("--parametros-dir", help="Carpeta alternativa de parámetros")
    ap.add_argument("--convertir", metavar="MONTO", help="Conversión puntual (sin archivo): monto a convertir")
    ap.add_argument("--desde", choices=["bruto", "liquido"], default="liquido",
                    help="Con --convertir: el monto entregado es bruto o líquido (por defecto líquido)")
    ap.add_argument("--fecha", help="Con --convertir: fecha de la boleta (define la tasa del año)")
    args = ap.parse_args(argv)
    if args.convertir:
        if not args.fecha:
            raise c.ErrorDatos("--convertir requiere --fecha (la tasa depende del año de la boleta)")
        return c.emitir(convertir(args.convertir, args.desde, args.fecha, args.parametros_dir), args.salida)
    if not args.boletas or not args.salida:
        raise c.ErrorDatos("Indique --boletas y --salida (o use --convertir MONTO --fecha FECHA)")
    if args.cuentas:
        try:
            nuevas = json.loads(args.cuentas)
        except json.JSONDecodeError as e:
            raise c.ErrorDatos(f"--cuentas no es JSON válido: {e}") from e
        desconocidas = set(nuevas) - set(CUENTAS)
        if desconocidas:
            raise c.ErrorDatos(f"Claves de cuenta desconocidas: {', '.join(sorted(desconocidas))}")
        CUENTAS.update({k: str(v) for k, v in nuevas.items()})
    return c.emitir(procesar(args.boletas, args.tipo, args.periodo, args.salida, args.plan, args.parametros_dir),
                    args.salida)


if __name__ == "__main__":
    c.ejecutar(main)
