#!/usr/bin/env python3
"""Centralización del Registro de Compras y Ventas (RCV) del SII y borrador de F29.

Lee los CSV de detalle del RCV (los que descarga el skill descargar-sii-rcv), valida
RUT y folios, resume por tipo de documento, determina débito fiscal, crédito fiscal,
IVA no recuperable, IVA de activo fijo, IVA de uso común y el IVA determinado o
remanente del mes, propone un BORRADOR de F29 para contrastar con la propuesta del
SII y genera los asientos de centralización de ventas y de compras.

Solo lee y calcula: no declara, no paga ni modifica nada en el SII. Tasas, códigos de
documento y códigos del F29 se leen de parametros/iva.json (nada normativo en el código).

Ejemplo:
  python scripts/rcv_centralizacion.py --periodo 2026-11 \
      --ventas rcv_venta_2026-11.csv --compras rcv_compra_2026-11.csv \
      --remanente-anterior 0 --salida salida/2026-11
"""
from __future__ import annotations

import argparse
import calendar
import sys
from collections import Counter
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import comunes as c  # noqa: E402

ROTULO = ("BORRADOR NO DECLARADO: propuesta de trabajo para contrastar con la propuesta de "
          "F29 del SII. Declarar y pagar es decisión exclusiva del usuario.")
CERO = Decimal(0)

# Alias de columnas del CSV de detalle del RCV (se comparan ya normalizados).
COL = {
    "tipo": ("Tipo Doc", "Tipo DTE", "Tipo Documento"),
    "folio": ("Folio",),
    "fecha": ("Fecha Docto", "Fecha Documento", "Fecha Emision"),
    "razon": ("Razon Social",),
    "exento": ("Monto Exento",),
    "neto": ("Monto Neto",),
    "total": ("Monto Total",),
    "otro_imp": ("Valor Otro Impuesto", "Valor Otro Imp"),
    "nota_fc": ("NCE o NDE sobre Fact. de Compra",),
    "iva_no_retenido": ("IVA No Retenido",),
    # ventas
    "rut_venta": ("Rut cliente", "RUT Receptor"),
    "iva_venta": ("Monto IVA",),
    "ret_total": ("IVA Retenido Total",),
    "ret_parcial": ("IVA Retenido Parcial",),
    "reclamo": ("Fecha Reclamo",),
    # compras
    "rut_compra": ("RUT Proveedor", "RUT Emisor"),
    "tipo_compra": ("Tipo Compra",),
    "iva_rec": ("Monto IVA Recuperable", "Monto IVA"),
    "iva_no_rec": ("Monto IVA No Recuperable",),
    "cod_no_rec": ("Codigo IVA No Rec.", "Codigo IVA No Recuperable"),
    "neto_af": ("Monto Neto Activo Fijo",),
    "iva_af": ("IVA Activo Fijo",),
    "iva_uc": ("IVA uso Comun",),
    "sin_derecho": ("Impto. Sin Derecho a Credito",),
    "tabacos": ("Tabacos Puros", "Tabacos Cigarrillos", "Tabacos Elaborados"),
}
# Palabras con que el CSV describe el "Tipo Compra" cuando viene como texto.
TEXTO_TIPO_COMPRA = (("uso_comun", "uso_comun"), ("activo_fijo", "activo_fijo"),
                     ("supermercado", "supermercados"), ("raices", "bienes_raices"),
                     ("no_corresp", "no_incluir"), ("no_incluir", "no_incluir"),
                     ("no_recuperable", "sin_derecho"), ("sin_derecho", "sin_derecho"),
                     ("giro", "giro"))
CLASES_SIN_RUT = ("boleta_afecta", "boleta_exenta", "comprobante_pago_electronico", "importacion")
CAMPOS_ANOMALIA = ["registro", "gravedad", "codigo", "tipo_doc", "rut", "razon_social",
                   "folio", "fecha", "detalle"]
CAMPOS_DIARIO = ["fecha", "comprobante", "cuenta", "glosa", "debe", "haber", "nombre_cuenta"]
OBLIGATORIAS = {"ventas": ("tipo", "folio", "fecha", "rut_venta", "neto", "iva_venta", "total"),
                "compras": ("tipo", "folio", "fecha", "rut_compra", "neto", "iva_rec", "total")}


def val(fila, clave, obligatorio=False):
    return c.columna(fila, *COL[clave], obligatorio=obligatorio, defecto="")


def monto(fila, clave, obligatorio=False):
    return c.parse_monto(val(fila, clave, obligatorio))


def leer_rcv(ruta, registro):
    """Lee un CSV del RCV y exige el encabezado mínimo. Un archivo ilegible, vacío o sin las
    columnas obligatorias es un error de datos (salida 2), no una fila anómala."""
    try:
        texto = c.leer_texto(ruta)
    except OSError as e:
        raise c.ErrorDatos(f"No se pudo leer el RCV de {registro} ({ruta}): {e}") from e
    if not texto.strip():
        raise c.ErrorDatos(f"El RCV de {registro} ({ruta}) está vacío: ni siquiera trae encabezado. "
                           "Revise la descarga antes de asumir que el período no tiene movimiento.")
    filas = c.leer_csv(ruta)
    if filas:
        for clave in OBLIGATORIAS[registro]:
            try:
                c.columna(filas[0], *COL[clave])
            except c.ErrorDatos as e:
                raise c.ErrorDatos(f"RCV de {registro} ({ruta}): {e}") from e
    return filas


class Proceso:
    """Estado de una corrida: parámetros, anomalías y advertencias."""

    def __init__(self, periodo, params, tolerancia):
        self.anio, self.mes = periodo
        self.periodo = f"{self.anio:04d}-{self.mes:02d}"
        self.params = params
        self.advertencias: list[str] = []
        self.anomalias: list[dict] = []
        self.tasa = Decimal(str(c.parametro(params, "tasa_iva", self.advertencias)))
        self.plazo_credito = int(c.parametro(params, "periodos_credito_extemporaneo", self.advertencias))
        self.norma_plazo = params["parametros"]["periodos_credito_extemporaneo"].get("norma", "")
        self.tolerancia = Decimal(tolerancia)
        self.tipos = {}
        for nombre in ("tipos_documento_dte", "tipos_documento_otros"):
            p = params["parametros"][nombre]
            for cod, d in p["valor"].items():
                self.tipos[cod] = dict(d, verificado=p["estado"] == "verificado")
        self.tipos_compra = c.parametro(params, "tipos_compra_rcv", self.advertencias)
        self.tipos_no_verificados = Counter()

    def anomalia(self, registro, gravedad, codigo, doc, detalle):
        self.anomalias.append({
            "registro": registro, "gravedad": gravedad, "codigo": codigo,
            "tipo_doc": doc.get("tipo", ""), "rut": doc.get("rut", ""),
            "razon_social": doc.get("razon", ""), "folio": doc.get("folio", ""),
            "fecha": doc.get("fecha") or doc.get("fecha_txt", ""), "detalle": detalle})

    def meses_atras(self, fecha):
        return (self.anio * 12 + self.mes) - (fecha.year * 12 + fecha.month)

    def clave_tipo_compra(self, texto):
        t = str(texto or "").strip()
        if not t:
            return "giro"
        if t in self.tipos_compra:
            return self.tipos_compra[t]["clave"]
        n = c.normalizar(t)
        for palabra, clave in TEXTO_TIPO_COMPRA:
            if palabra in n:
                return clave
        return ""


def leer_comun(pr: Proceso, fila, registro, n_fila):
    """Campos comunes a compras y ventas. Devuelve None si la fila no es un documento."""
    tipo_txt = str(val(fila, "tipo", True)).strip()
    doc = {"tipo": tipo_txt, "folio": str(val(fila, "folio", True)).strip(),
           "razon": val(fila, "razon"), "fecha_txt": val(fila, "fecha", True),
           "rut": str(val(fila, "rut_venta" if registro == "ventas" else "rut_compra", True)).strip()}
    try:
        cod = str(int(Decimal(tipo_txt)))
    except Exception:
        pr.anomalia(registro, "error", "FILA_NO_INTERPRETABLE", doc,
                    f"Fila {n_fila}: tipo de documento no numérico; fila excluida.")
        return None
    doc["tipo"] = cod
    info = pr.tipos.get(cod)
    if info is None:
        pr.anomalia(registro, "error", "TIPO_DOC_DESCONOCIDO", doc,
                    f"Fila {n_fila}: tipo {cod} no está en parametros/iva.json; fila excluida. "
                    "No se le asigna signo por deducción.")
        return None
    if not info["verificado"]:
        pr.tipos_no_verificados[cod] += 1
    doc.update(nombre_tipo=info["nombre"], signo=info["signo"], clase=info["clase"])
    try:
        for k in ("exento", "neto", "total", "otro_imp"):
            doc[k] = monto(fila, k, obligatorio=k in ("neto", "total"))
    except c.ErrorDatos as e:
        pr.anomalia(registro, "error", "FILA_NO_INTERPRETABLE", doc, f"Fila {n_fila}: {e}; fila excluida.")
        return None
    try:
        f = c.parse_fecha(doc["fecha_txt"])
        doc["fecha"] = f.isoformat()
        doc["meses_atras"] = pr.meses_atras(f)
    except c.ErrorDatos:
        doc["fecha"], doc["meses_atras"] = "", None
        pr.anomalia(registro, "error", "FECHA_INVALIDA", doc, f"Fila {n_fila}: fecha no reconocida.")
    if doc["clase"] in CLASES_SIN_RUT and not c.limpiar_rut(doc["rut"]):
        pass
    elif not c.validar_rut(doc["rut"]):
        pr.anomalia(registro, "error", "RUT_INVALIDO", doc,
                    f"Fila {n_fila}: el dígito verificador no corresponde.")
    doc["nota_fc"] = str(val(fila, "nota_fc")).strip() not in ("", "0")
    if doc["nota_fc"]:
        pr.anomalia(registro, "error", "NOTA_SOBRE_FACTURA_COMPRA", doc,
                    "Nota de crédito o débito sobre factura de compra: el IVA retenido se ajusta a mano.")
    return doc


def magnitudes(pr, registro, doc, claves):
    """Las notas de crédito restan por su signo; si el archivo ya las trae negativas se usa el valor
    absoluto. Un monto negativo en un documento que suma no se corrige: se informa como error."""
    if doc["signo"] < 0:
        for k in claves:
            doc[k] = abs(doc[k])
    elif any(doc[k] < 0 for k in claves):
        pr.anomalia(registro, "error", "MONTO_NEGATIVO", doc,
                    "Documento que suma con montos negativos; se usó el valor tal como viene: revisar el documento.")


def duplicados(pr: Proceso, docs, registro, con_rut):
    vistos = {}
    for d in docs:
        clave = (d["tipo"], c.limpiar_rut(d["rut"]) if con_rut else "", d["folio"])
        if clave in vistos:
            pr.anomalia(registro, "error", "FOLIO_DUPLICADO", d,
                        "Mismo tipo" + (", RUT" if con_rut else "") + " y folio que otra fila; "
                        "ambas quedaron sumadas: revisar doble conteo.")
        vistos[clave] = True


# ------------------------------------------------------------------ ventas
def procesar_ventas(pr: Proceso, filas):
    docs, liquidaciones = [], []
    for n, fila in enumerate(filas, start=2):
        d = leer_comun(pr, fila, "ventas", n)
        if d is None or d["signo"] == 0:
            continue
        try:
            d["iva"] = monto(fila, "iva_venta", True)
            retenido = monto(fila, "ret_total") + monto(fila, "ret_parcial")
        except c.ErrorDatos as e:
            pr.anomalia("ventas", "error", "FILA_NO_INTERPRETABLE", d, f"Fila {n}: {e}; fila excluida.")
            continue
        magnitudes(pr, "ventas", d, ("exento", "neto", "total", "otro_imp", "iva"))
        d["retenido"] = abs(retenido)
        d["iva_propio"] = d["iva"] - d["retenido"]
        if d["clase"] == "liquidacion_factura":
            pr.anomalia("ventas", "error", "LIQUIDACION_FACTURA", d,
                        "Liquidación-factura: quedó FUERA del débito y del asiento. Según quién la emite (mandante o "
                        "mandatario) suma o rebaja débito: determinar a mano con el F29 vigente.")
            liquidaciones.append(d)
            continue
        if d["retenido"] > 0 and d["retenido"] - abs(d["iva"]) > pr.tolerancia:
            pr.anomalia("ventas", "error", "RETENCION_MAYOR_QUE_IVA", d,
                        f"IVA retenido {c.fmt_clp(d['retenido'])} mayor que el IVA del documento {c.fmt_clp(d['iva'])}.")
        # En la factura de compra el total del documento viene rebajado del IVA retenido
        # (formato DTE del SII); se acepta también el total sin rebajar.
        partes = d["neto"] + d["exento"] + d["iva"] + d["otro_imp"]
        rebajado = d["retenido"] > 0 and abs(d["total"] - (partes - d["retenido"])) <= pr.tolerancia
        d["bruto"] = d["total"] + (d["retenido"] if rebajado else CERO)
        d["otros"] = d["bruto"] - d["neto"] - d["exento"] - d["iva"]
        if abs(d["otros"] - d["otro_imp"]) > pr.tolerancia:
            pr.anomalia("ventas", "error", "TOTAL_NO_CUADRA", d,
                        f"Total {c.fmt_clp(d['total'])} distinto de neto + exento + IVA + otros impuestos "
                        f"informados; diferencia {c.fmt_clp(d['otros'] - d['otro_imp'])}.")
        esperado = c.pesos(d["neto"] * pr.tasa)
        if abs(d["iva"] - esperado) > pr.tolerancia:
            pr.anomalia("ventas", "error", "IVA_NO_CORRESPONDE_TASA", d,
                        f"IVA {c.fmt_clp(d['iva'])}; la tasa sobre el neto da {c.fmt_clp(esperado)}.")
        if d["meses_atras"] not in (None, 0):
            pr.anomalia("ventas", "error", "FECHA_FUERA_PERIODO", d,
                        f"Fecha del documento fuera del período {pr.periodo}.")
        if str(val(fila, "reclamo")).strip():
            pr.anomalia("ventas", "error", "DOCUMENTO_RECLAMADO", d,
                        "El receptor reclamó el documento: revisar si corresponde nota de crédito.")
        docs.append(d)
    duplicados(pr, docs + liquidaciones, "ventas", con_rut=False)
    return docs, liquidaciones


# ------------------------------------------------------------------ compras
def procesar_compras(pr: Proceso, filas):
    docs, excluidos = [], []
    tol = pr.tolerancia
    for n, fila in enumerate(filas, start=2):
        d = leer_comun(pr, fila, "compras", n)
        if d is None or d["signo"] == 0:
            continue
        try:
            for k in ("iva_rec", "iva_no_rec", "neto_af", "iva_af", "iva_uc", "sin_derecho", "iva_no_retenido"):
                d[k] = monto(fila, k, obligatorio=k == "iva_rec")
            d["otro_imp"] += d["sin_derecho"] + sum(
                (c.parse_monto(c.columna(fila, a, obligatorio=False)) for a in COL["tabacos"]), CERO)
        except c.ErrorDatos as e:
            pr.anomalia("compras", "error", "FILA_NO_INTERPRETABLE", d, f"Fila {n}: {e}; fila excluida.")
            continue
        magnitudes(pr, "compras", d, ("exento", "neto", "total", "otro_imp", "iva_rec", "iva_no_rec", "neto_af",
                                      "iva_af", "iva_uc", "iva_no_retenido"))
        d["cod_no_rec"] = str(val(fila, "cod_no_rec")).strip()
        d["tipo_compra"] = pr.clave_tipo_compra(val(fila, "tipo_compra"))
        if not d["tipo_compra"]:
            pr.anomalia("compras", "error", "TIPO_COMPRA_DESCONOCIDO", d,
                        f"'Tipo Compra' = {val(fila, 'tipo_compra')!r} no reconocido; se trató como del giro.")
            d["tipo_compra"] = "giro"
        if d["tipo_compra"] == "no_incluir":
            excluidos.append(d)
            continue
        if d["clase"] == "liquidacion_factura":
            pr.anomalia("compras", "error", "LIQUIDACION_FACTURA", d,
                        "Liquidación-factura recibida: se trató como una factura; revisar a mano comisión e IVA.")
        if d["tipo_compra"] == "uso_comun" and d["iva_uc"] == 0 and d["iva_rec"] > 0:
            # Caracterizada de uso común pero con el IVA en la columna recuperable: nunca es crédito pleno.
            d["iva_uc"], d["iva_rec"] = d["iva_rec"], CERO
            pr.anomalia("compras", "aviso", "USO_COMUN_EN_IVA_RECUPERABLE", d,
                        "Compra de uso común con el IVA en 'Monto IVA Recuperable': se trató como IVA de uso común.")
        # El RCV informa el IVA de activo fijo dentro del IVA recuperable y el de uso común
        # aparte. Si el total del documento demuestra lo contrario, se sigue al total.
        # En la factura de compra el total del documento viene rebajado del IVA retenido
        # (formato DTE del SII); se acepta también el total sin rebajar.
        base = d["neto"] + d["exento"] + d["iva_rec"] + d["iva_no_rec"] + d["otro_imp"]
        candidatos = [(base + d["iva_uc"], False, False)]
        if d["iva_uc"]:
            candidatos.append((base, False, True))                     # uso común ya incluido
        if d["iva_af"]:
            candidatos.append((base + d["iva_uc"] + d["iva_af"], True, False))  # activo fijo aparte
        d["bruto"] = d["total"]
        cuadra = False
        for suma, af_aparte, uc_incluido in candidatos:
            variantes = [(suma, CERO)]
            if d["clase"] == "factura_compra":
                iva_c = d["iva_rec"] + d["iva_no_rec"] + (d["iva_af"] if af_aparte else CERO) \
                    + (CERO if uc_incluido else d["iva_uc"])
                ret_c = max(iva_c - d["iva_no_retenido"], CERO)
                if ret_c:
                    variantes.append((suma - ret_c, ret_c))            # total ya rebajado de la retención
            for valor, ret_c in variantes:
                if abs(d["total"] - valor) <= tol:
                    if af_aparte:
                        d["iva_rec"] += d["iva_af"]
                    if uc_incluido:
                        d["iva_rec"] -= d["iva_uc"]
                    d["bruto"] = d["total"] + ret_c
                    cuadra = True
                    break
            if cuadra:
                break
        if not cuadra:
            pr.anomalia("compras", "error", "TOTAL_NO_CUADRA", d,
                        f"Total {c.fmt_clp(d['total'])} distinto de neto + exento + IVA + otros impuestos "
                        f"informados; diferencia {c.fmt_clp(d['total'] - candidatos[0][0])} (queda en la cuenta de compras).")
        if d["tipo_compra"] == "activo_fijo" and d["neto_af"] == 0 and d["iva_af"] == 0 and d["neto"] > 0:
            d["neto_af"], d["iva_af"] = d["neto"], d["iva_rec"]
            pr.anomalia("compras", "aviso", "ACTIVO_FIJO_SIN_DETALLE", d,
                        "Compra caracterizada como activo fijo sin columnas de activo fijo: se tomó todo el neto "
                        "y el IVA recuperable del documento como activo fijo.")
        iva_doc = d["iva_rec"] + d["iva_no_rec"] + d["iva_uc"]
        esperado = c.pesos(d["neto"] * pr.tasa)
        if abs(iva_doc - esperado) > tol:
            pr.anomalia("compras", "error", "IVA_NO_CORRESPONDE_TASA", d,
                        f"IVA {c.fmt_clp(iva_doc)}; la tasa sobre el neto da {c.fmt_clp(esperado)}.")
        if d["iva_af"] - d["iva_rec"] > tol or d["neto_af"] - d["neto"] > tol:
            pr.anomalia("compras", "error", "ACTIVO_FIJO_INCONSISTENTE", d,
                        "Neto o IVA de activo fijo mayor que el neto o el IVA recuperable del documento.")
            d["neto_af"], d["iva_af"] = min(d["neto_af"], d["neto"]), min(d["iva_af"], d["iva_rec"])
        d["retenido"] = max(iva_doc - d["iva_no_retenido"], CERO) if d["clase"] == "factura_compra" else CERO
        d["retencion_parcial"] = d["retenido"] > 0 and d["iva_no_retenido"] > 0
        if d["clase"] == "factura_compra" and d["iva_no_retenido"] - iva_doc > tol:
            pr.anomalia("compras", "error", "RETENCION_MAYOR_QUE_IVA", d,
                        f"'IVA No Retenido' {c.fmt_clp(d['iva_no_retenido'])} mayor que el IVA del documento.")
        d["gasto"] = d["bruto"] - iva_doc - d["neto_af"]
        m = d["meses_atras"]
        if m is not None and m < 0:
            pr.anomalia("compras", "error", "FECHA_POSTERIOR_AL_PERIODO", d,
                        f"Fecha posterior al período {pr.periodo}.")
        elif m is not None and m > pr.plazo_credito and d["signo"] > 0 and d["iva_rec"] + d["iva_uc"] > 0:
            pr.anomalia("compras", "error", "CREDITO_FUERA_DE_PLAZO", d,
                        f"Documento de {m} períodos atrás con IVA recuperable; el plazo cargado es de "
                        f"{pr.plazo_credito} períodos siguientes al de emisión ({pr.norma_plazo}).")
        elif m:
            pr.anomalia("compras", "aviso", "DOCUMENTO_PERIODO_ANTERIOR", d,
                        f"Documento de {m} período(s) atrás registrado en {pr.periodo}.")
        docs.append(d)
    duplicados(pr, docs + excluidos, "compras", con_rut=True)
    return docs, excluidos


# ------------------------------------------------------------------ resúmenes
def resumen_por_tipo(docs, registro, campos):
    grupos = {}
    for d in docs:
        g = grupos.setdefault(d["tipo"], {"registro": registro, "tipo_doc": d["tipo"],
                                          "nombre": d["nombre_tipo"], "signo": d["signo"], "cantidad": 0,
                                          **{k: CERO for k in campos}})
        g["cantidad"] += 1
        for k in campos:
            g[k] += d["signo"] * d[k]
    return [dict(g, **{k: c.pesos(g[k]) for k in campos}) for _, g in sorted(grupos.items(), key=lambda x: int(x[0]))]


def suma(docs, campo, filtro=None):
    return sum((d["signo"] * d[campo] for d in docs if filtro is None or filtro(d)), CERO)


def cuenta(docs, filtro):
    return sum(1 for d in docs if filtro(d))


def cubeta_compra(d):
    """Línea del borrador para un documento de compra. Las facturas de compra emitidas por el
    contribuyente retenedor van con las facturas recibidas (misma línea del F29)."""
    if d["clase"] == "importacion":
        return "f29_importaciones_activo_fijo" if d["tipo_compra"] == "activo_fijo" else "f29_importaciones_giro"
    if d["clase"] in ("factura_exenta", "boleta_exenta"):
        return "f29_internas_exentas_recibidas"
    if d["tipo_compra"] == "sin_derecho":       # incluye sus notas: la línea se informa por neto
        return "f29_sin_derecho_credito"
    if d["clase"] == "nota_credito":
        return "f29_notas_credito_recibidas"
    if d["clase"] == "nota_debito":
        return "f29_notas_debito_recibidas"
    return {"activo_fijo": "f29_facturas_activo_fijo", "supermercados": "f29_facturas_supermercados",
            "bienes_raices": "f29_facturas_bienes_raices"}.get(d["tipo_compra"], "f29_facturas_recibidas_giro")


def cubeta_venta(d):
    if d["clase"] == "factura_compra":          # el contribuyente es el vendedor retenido
        return ("f29_facturas_compra_recibidas_retencion" if d["iva_propio"] <= 0
                else "f29_facturas_compra_recibidas_retencion_parcial")
    return CUBETA_VENTA[d["clase"]]


CUBETA_VENTA = {"factura_afecta": "f29_facturas_emitidas", "factura_exenta": "f29_ventas_exentas",
                "boleta_exenta": "f29_ventas_exentas", "boleta_afecta": "f29_boletas",
                "comprobante_pago_electronico": "f29_comprobantes_pago_electronico",
                "nota_debito": "f29_notas_debito_emitidas", "nota_credito": "f29_notas_credito_emitidas",
                "exportacion": "f29_exportaciones"}
INFORMATIVAS_VENTA = {"f29_exportaciones": "exento", "f29_ventas_exentas": "exento",
                      "f29_facturas_compra_recibidas_retencion": "neto"}
ORDEN_DEBITOS = ["f29_facturas_emitidas", "f29_boletas", "f29_comprobantes_pago_electronico",
                 "f29_notas_debito_emitidas", "f29_notas_credito_emitidas",
                 "f29_facturas_compra_recibidas_retencion_parcial"]
ORDEN_CREDITOS = ["f29_facturas_recibidas_giro", "f29_facturas_supermercados", "f29_facturas_bienes_raices",
                  "f29_facturas_activo_fijo", "f29_notas_credito_recibidas", "f29_notas_debito_recibidas",
                  "f29_importaciones_giro", "f29_importaciones_activo_fijo"]
# Líneas que el formulario resta: se informan en positivo (el F29 no admite negativos en ellas).
LINEAS_QUE_RESTAN = ("f29_notas_credito_emitidas", "f29_notas_credito_recibidas")


def fila_f29(pr: Proceso, seccion, clave, cantidad, valor, nota="", concepto=None):
    p = pr.params["parametros"].get(clave) if clave else None
    v = p["valor"] if p else {}
    if clave and p is None:
        raise c.ErrorDatos(f"Parámetro inexistente: iva.{clave}")
    verificado = bool(p) and p["estado"] == "verificado"
    desde = (p or {}).get("vigencia_desde")
    vigente = not desde or pr.periodo >= str(desde)[:7]
    cod_c = v.get("cantidad") if verificado and vigente else None
    cod_m = v.get("monto") if verificado and vigente else None
    if clave and not verificado:
        nota = (nota + " " if nota else "") + "[VERIFICAR: código de línea en el F29 vigente del período]"
    elif clave and not vigente:
        nota = (nota + " " if nota else "") + f"Los códigos de esta línea rigen desde el período {str(desde)[:7]}."
    return {"estado": "BORRADOR", "seccion": seccion, "concepto": concepto or v.get("concepto", clave),
            "codigo_cantidad": cod_c or "", "cantidad": "" if cantidad is None else cantidad,
            "codigo_monto": cod_m or "", "monto": c.pesos(valor),
            "codigo_verificado": "sí" if verificado else ("no" if clave else ""), "nota": nota}


# ------------------------------------------------------------------ asientos
def cargar_plan(ruta):
    return {f["codigo"]: f for f in c.leer_csv(ruta)}


def comprobante(numero, fecha, plan, lineas):
    """lineas: (cuenta, monto con signo, 'debe'|'haber' natural, glosa). Un monto negativo cambia de lado."""
    salida = []
    for cta, valor, lado, glosa in lineas:
        valor = c.pesos(valor)
        if valor == 0:
            continue
        if valor < 0:
            lado, valor = ("haber" if lado == "debe" else "debe"), -valor
        if cta not in plan:
            raise c.ErrorDatos(f"La cuenta {cta} no existe en el plan de cuentas utilizado.")
        salida.append({"fecha": fecha, "comprobante": numero, "cuenta": cta, "glosa": glosa,
                       "debe": valor if lado == "debe" else 0, "haber": valor if lado == "haber" else 0,
                       "nombre_cuenta": plan[cta].get("nombre", "")})
    return salida


def bruto_a_neto_iva(bruto, tasa):
    neto = Decimal(c.pesos(Decimal(bruto) / (1 + tasa)))
    return neto, Decimal(bruto) - neto


# ------------------------------------------------------------------ principal
def construir(args) -> tuple[dict, dict]:
    """Devuelve (resultado JSON, archivos a escribir como {nombre: (filas, campos)})."""
    if not args.compras and not args.ventas:
        raise c.ErrorDatos("Debe indicar al menos --compras o --ventas.")
    params = c.cargar_parametros("iva", args.parametros)
    cfg = params.get("configuracion", {})
    tolerancia = c.parse_monto(args.tolerancia if args.tolerancia is not None else cfg.get("tolerancia_iva_pesos", 0))
    if tolerancia < 0:
        raise c.ErrorDatos("--tolerancia no puede ser negativa.")
    pr = Proceso(c.parse_periodo(args.periodo), params, tolerancia)
    ctas = dict(cfg.get("cuentas", {}))
    for k in ("compras", "ventas_afectas", "clientes", "proveedores", "activo_fijo", "caja"):
        if getattr(args, "cuenta_" + k, None):
            ctas[k] = str(getattr(args, "cuenta_" + k))
    try:
        plan = cargar_plan(args.plan or c.RAIZ_SKILL / "assets" / "plan_de_cuentas.csv")
    except OSError as e:
        raise c.ErrorDatos(f"No se pudo leer el plan de cuentas: {e}") from e
    remanente_ant = Decimal(c.pesos(c.parse_monto(args.remanente_anterior)))
    if remanente_ant < 0:
        raise c.ErrorDatos("--remanente-anterior no puede ser negativo.")
    factor = None
    if args.factor_proporcionalidad is not None:
        factor = c.parse_monto(args.factor_proporcionalidad)
        if not CERO <= factor <= 1:
            raise c.ErrorDatos("--factor-proporcionalidad debe estar entre 0 y 1 (por ejemplo 0,8182).")
    boletas = Decimal(c.pesos(c.parse_monto(args.boletas_bruto)))
    vouchers = Decimal(c.pesos(c.parse_monto(args.vouchers_bruto)))
    if boletas < 0 or vouchers < 0:
        raise c.ErrorDatos("--boletas-bruto y --vouchers-bruto no pueden ser negativos.")

    filas_v = leer_rcv(args.ventas, "ventas") if args.ventas else []
    filas_c = leer_rcv(args.compras, "compras") if args.compras else []
    ventas, liquidaciones = procesar_ventas(pr, filas_v)
    compras, excluidos = procesar_compras(pr, filas_c)
    for nombre, ruta, filas in (("ventas", args.ventas, filas_v), ("compras", args.compras, filas_c)):
        if not ruta:
            pr.advertencias.append(f"No se entregó el RCV de {nombre}: el borrador omite ese lado del IVA.")
        elif not filas:
            pr.advertencias.append(f"El RCV de {nombre} no tiene documentos (confirmar que el período está sin movimiento).")
    for cod, n in sorted(pr.tipos_no_verificados.items()):
        pr.advertencias.append(f"[VERIFICAR: tipo de documento {cod} ({pr.tipos[cod]['nombre']}), {n} documento(s); "
                               "código y signo no confirmados en fuente oficial]")
    if liquidaciones:
        pr.advertencias.append(f"{len(liquidaciones)} liquidación(es)-factura del RCV de ventas con IVA por "
                               f"{c.fmt_clp(sum(d['signo'] * d['iva'] for d in liquidaciones))} quedaron fuera del "
                               "débito y del asiento: tratamiento manual.")
    if excluidos:
        pr.advertencias.append(f"{len(excluidos)} documento(s) de compra marcados 'no corresponde incluir' por "
                               f"{c.fmt_clp(sum(d['total'] for d in excluidos))} quedaron fuera del borrador y del asiento.")

    # ---- ventas
    neto_b, iva_b = bruto_a_neto_iva(boletas, pr.tasa)
    neto_vch, iva_vch = bruto_a_neto_iva(vouchers, pr.tasa)
    for nombre, valor, clase in (("--boletas-bruto", boletas, "boleta_afecta"),
                                 ("--vouchers-bruto", vouchers, "comprobante_pago_electronico")):
        if valor and any(d["clase"] == clase for d in ventas):
            pr.anomalia("ventas", "error", "POSIBLE_DOBLE_CONTEO", {},
                        f"Se entregó {nombre} y el CSV también trae documentos de esa clase.")
    deb = {}
    for d in ventas:
        k = cubeta_venta(d)
        g = deb.setdefault(k, {"cantidad": 0, "iva": CERO, "exento": CERO, "neto": CERO})
        g["cantidad"] += 1
        g["iva"] += d["signo"] * d["iva_propio"]
        g["neto"] += d["signo"] * d["neto"]
        g["exento"] += d["signo"] * (d["exento"] if d["clase"] != "exportacion" else d["total"])
    if boletas:
        g = deb.setdefault("f29_boletas", {"cantidad": 0, "iva": CERO, "exento": CERO, "neto": CERO})
        g["iva"] += iva_b
    if vouchers:
        g = deb.setdefault("f29_comprobantes_pago_electronico", {"cantidad": 0, "iva": CERO, "exento": CERO, "neto": CERO})
        g["iva"] += iva_vch
    debito = sum((deb[k]["iva"] for k in deb), CERO)
    retenido_ventas = suma(ventas, "retenido")

    # ---- compras
    cred = {}
    for d in compras:
        g = cred.setdefault(cubeta_compra(d), {"cantidad": 0, "iva": CERO, "exento": CERO, "neto": CERO})
        g["cantidad"] += 1
        g["iva"] += d["signo"] * d["iva_rec"]
        g["exento"] += d["signo"] * d["exento"]
        g["neto"] += d["signo"] * d["neto"]
    for k in ("f29_internas_exentas_recibidas", "f29_sin_derecho_credito"):
        if k in cred and cred[k]["iva"] != 0:
            pr.anomalia("compras", "error", "CREDITO_EN_DOCUMENTO_SIN_DERECHO", {},
                        f"Documentos exentos o sin derecho a crédito traen IVA recuperable por {c.fmt_clp(cred[k]['iva'])}: "
                        "corregir la caracterización en el Registro de Compras.")
    iva_rec = suma(compras, "iva_rec")
    iva_af = suma(compras, "iva_af")
    iva_uc = suma(compras, "iva_uc")
    iva_no_rec_docs = suma(compras, "iva_no_rec")
    uc_pendiente = iva_uc != 0 and factor is None
    credito_uc = Decimal(c.pesos(iva_uc * factor)) if factor is not None else CERO
    uc_no_aprovechable = CERO if uc_pendiente else iva_uc - credito_uc
    if uc_pendiente:
        pr.anomalia("compras", "error", "IVA_USO_COMUN_SIN_FACTOR", {},
                    f"Hay IVA de uso común por {c.fmt_clp(iva_uc)} y no se indicó --factor-proporcionalidad: "
                    "no se incluyó en el crédito fiscal.")
    credito_mes = iva_rec + credito_uc
    iva_no_recuperable = iva_no_rec_docs + uc_no_aprovechable
    retencion_cs = suma(compras, "retenido")
    retencion_parcial = suma(compras, "retenido", lambda d: d["retencion_parcial"])
    retencion_total = retencion_cs - retencion_parcial
    total_creditos = credito_mes + remanente_ant
    diferencia = debito - total_creditos
    iva_determinado = max(diferencia, CERO)
    remanente_sig = max(-diferencia, CERO)
    if remanente_ant:
        pr.advertencias.append("El remanente anterior se usó en pesos tal como se entregó: confirme que es el del código "
                               "de remanente del F29 anterior, reajustado, según la propuesta del SII.")
    if retencion_cs:
        pr.advertencias.append("Hay facturas de compra con IVA retenido (cambio de sujeto): la retención se entera "
                               "completa y no se compensa con el remanente. Si la columna 'IVA No Retenido' viene vacía "
                               "se asumió retención total: confirmar con la resolución del rubro.")

    # ---- borrador F29
    f29 = [fila_f29(pr, "AVISO", None, None, 0, ROTULO, concepto=f"Borrador F29 período {pr.periodo}")]
    for k, campo in INFORMATIVAS_VENTA.items():
        if k in deb:
            nota = "Informativo: no genera débito."
            if k == "f29_facturas_compra_recibidas_retencion":
                nota = "Informativo (monto neto): el comprador retuvo todo el IVA; no genera débito propio."
            f29.append(fila_f29(pr, "DÉBITOS", k, deb[k]["cantidad"], deb[k][campo], nota))
    for k in ORDEN_DEBITOS:
        if k in deb:
            nota = ""
            if k == "f29_boletas" and boletas:
                nota = "Monto calculado desde el total bruto entregado; la cantidad se toma del resumen del RCV."
            if k == "f29_comprobantes_pago_electronico" and vouchers:
                nota = "Monto calculado desde el total bruto entregado; la cantidad se toma del resumen del RCV."
            if k == "f29_facturas_compra_recibidas_retencion_parcial":
                nota = "Débito propio = IVA no retenido por el comprador."
            valor = deb[k]["iva"]
            if k in LINEAS_QUE_RESTAN:
                valor, nota = -valor, "Se informa en positivo y RESTA en el total de débitos."
            cant = deb[k]["cantidad"] or None
            f29.append(fila_f29(pr, "DÉBITOS", k, cant, valor, nota))
    f29.append(fila_f29(pr, "DÉBITOS", "f29_total_debitos", None, debito))
    if liquidaciones:
        f29.append(fila_f29(pr, "DÉBITOS", "f29_liquidaciones_factura", len(liquidaciones),
                            sum((d["signo"] * d["iva"] for d in liquidaciones), CERO),
                            "NO incluido en el total de débitos: IVA de liquidaciones-factura pendiente de tratamiento manual."))
    for k in ("f29_internas_exentas_recibidas", "f29_sin_derecho_credito"):
        if k in cred:
            valor = cred[k]["exento"] if k == "f29_internas_exentas_recibidas" else cred[k]["neto"]
            f29.append(fila_f29(pr, "CRÉDITOS", k, cred[k]["cantidad"], valor,
                                "Informativo (monto neto o exento): no genera crédito."))
    for k in ORDEN_CREDITOS:
        if k in cred:
            valor, nota = cred[k]["iva"], ""
            if k in LINEAS_QUE_RESTAN:
                valor, nota = -valor, "Se informa en positivo y RESTA en el total de créditos."
            f29.append(fila_f29(pr, "CRÉDITOS", k, cred[k]["cantidad"], valor, nota))
    if iva_uc:
        nota = ("PENDIENTE: falta el factor de proporcionalidad." if uc_pendiente else
                f"IVA de uso común {c.fmt_clp(iva_uc)} por factor {factor}. En el F29 se suma a las líneas de crédito "
                "según el tipo de documento.")
        f29.append(fila_f29(pr, "CRÉDITOS", None, cuenta(compras, lambda d: d["iva_uc"] != 0), credito_uc, nota,
                            concepto="Crédito proporcional por IVA de uso común"))
    f29.append(fila_f29(pr, "CRÉDITOS", "f29_remanente_anterior", None, remanente_ant))
    f29.append(fila_f29(pr, "CRÉDITOS", "f29_total_creditos", None, total_creditos))
    f29.append(fila_f29(pr, "RESULTADO", "f29_iva_determinado", None, iva_determinado))
    f29.append(fila_f29(pr, "RESULTADO", "f29_remanente_siguiente", None, remanente_sig))
    if retencion_total:
        f29.append(fila_f29(pr, "RESULTADO", "f29_iva_retenido_terceros", None, retencion_total))
    if retencion_parcial:
        f29.append(fila_f29(pr, "RESULTADO", "f29_iva_retenido_parcial_terceros", None, retencion_parcial))
    f29.append(fila_f29(pr, "RESULTADO", None, None, iva_determinado + retencion_cs,
                        "No incluye PPM, retenciones de honorarios ni impuesto único, que también van en el F29.",
                        concepto="IVA a pagar del período según este borrador"))
    f29.append(fila_f29(pr, "INFORMATIVO", None, None, iva_no_recuperable, "No es crédito fiscal: va a gasto o costo.",
                        concepto="IVA no recuperable del período"))
    f29.append(fila_f29(pr, "INFORMATIVO", None, None, iva_af, "Incluido en el crédito fiscal del mes.",
                        concepto="IVA de activo fijo (documentos nacionales e importaciones)"))

    # ---- asientos de centralización
    fecha = f"{pr.anio:04d}-{pr.mes:02d}-{calendar.monthrange(pr.anio, pr.mes)[1]:02d}"
    en_caja = lambda d: d["clase"] in ("boleta_afecta", "boleta_exenta", "comprobante_pago_electronico")  # noqa: E731
    cobrar = sum((d["signo"] * (d["bruto"] - d["retenido"]) for d in ventas if not en_caja(d)), CERO)
    caja = sum((d["signo"] * d["total"] for d in ventas if en_caja(d)), CERO) + boletas + vouchers
    g = f"Centralización ventas {pr.periodo}"
    asiento_v = comprobante(f"CV-{pr.periodo}", fecha, plan, [
        (ctas["clientes"], cobrar, "debe", g + " (facturas y notas)"),
        (ctas["caja"], caja, "debe", g + " (boletas y comprobantes de pago)"),
        (ctas["ventas_afectas"], suma(ventas, "neto") + neto_b + neto_vch, "haber", g + " (neto afecto)"),
        (ctas["ventas_exentas"], suma(ventas, "exento"), "haber", g + " (exento)"),
        (ctas["iva_debito"], debito, "haber", g + " (IVA débito fiscal)"),
        (ctas["otros_impuestos"], suma(ventas, "otros"), "haber", g + " (otros impuestos recargados)")])
    g = f"Centralización compras {pr.periodo}"
    asiento_c = comprobante(f"CC-{pr.periodo}", fecha, plan, [
        (ctas["compras"], suma(compras, "gasto"), "debe", g + " (neto, exento y otros impuestos)"),
        (ctas["activo_fijo"], suma(compras, "neto_af"), "debe", g + " (neto activo fijo)"),
        (ctas["iva_credito"], credito_mes, "debe", g + " (IVA crédito fiscal)"),
        (ctas["iva_credito"], iva_uc if uc_pendiente else CERO, "debe",
         g + " (IVA uso común PENDIENTE de proporcionalidad)"),
        (ctas["iva_no_recuperable"], iva_no_recuperable, "debe", g + " (IVA no recuperable)"),
        (ctas["proveedores"], suma(compras, "bruto") - retencion_cs, "haber", g + " (documentos recibidos)"),
        (ctas["otros_impuestos"], retencion_cs, "haber", g + " (IVA retenido por cambio de sujeto)")])
    diario = asiento_v + asiento_c

    # ---- cuadraturas
    def control(nombre, a, b):
        a, b = c.pesos(a), c.pesos(b)
        return {"control": nombre, "valor": a, "esperado": b, "diferencia": a - b, "cuadra": a == b}

    cuadraturas = [
        control("Asiento de ventas: debe = haber", sum(l["debe"] for l in asiento_v), sum(l["haber"] for l in asiento_v)),
        control("Asiento de compras: debe = haber", sum(l["debe"] for l in asiento_c), sum(l["haber"] for l in asiento_c)),
        control("Débito fiscal = IVA de documentos de venta menos retenido, más boletas y comprobantes",
                debito, suma(ventas, "iva") - retenido_ventas + iva_b + iva_vch),
        control("Crédito del mes = suma de líneas de crédito del borrador",
                credito_mes, sum((cred[k]["iva"] for k in cred), CERO) + credito_uc),
        control("IVA soportado en compras = crédito + no recuperable" + (" + uso común pendiente" if uc_pendiente else ""),
                suma(compras, "iva_rec") + suma(compras, "iva_no_rec") + iva_uc,
                credito_mes + iva_no_recuperable + (iva_uc if uc_pendiente else CERO)),
        control("Débitos - créditos = IVA determinado - remanente siguiente",
                debito - total_creditos, iva_determinado - remanente_sig),
    ]

    errores = [a for a in pr.anomalias if a["gravedad"] == "error"]
    resultado = {
        "ok": all(q["cuadra"] for q in cuadraturas) and not errores,
        "borrador": True, "rotulo": ROTULO, "periodo": pr.periodo,
        "entradas": {"ventas": {"archivo": str(args.ventas) if args.ventas else None, "filas": len(filas_v),
                                "documentos": len(ventas)},
                     "compras": {"archivo": str(args.compras) if args.compras else None, "filas": len(filas_c),
                                 "documentos": len(compras), "no_corresponde_incluir": len(excluidos)}},
        "parametros_usados": {"tasa_iva": str(pr.tasa), "tolerancia_pesos": str(pr.tolerancia),
                              "periodos_credito_extemporaneo": pr.plazo_credito,
                              "factor_proporcionalidad": None if factor is None else str(factor)},
        "determinacion": {
            "debito_fiscal": c.pesos(debito),
            "credito_fiscal_documentos": c.pesos(iva_rec),
            "iva_activo_fijo_incluido_en_credito": c.pesos(iva_af),
            "iva_uso_comun": c.pesos(iva_uc),
            "credito_uso_comun_aprovechable": c.pesos(credito_uc),
            "credito_fiscal_mes": c.pesos(credito_mes),
            "iva_no_recuperable": c.pesos(iva_no_recuperable),
            "remanente_anterior": c.pesos(remanente_ant),
            "total_creditos": c.pesos(total_creditos),
            "iva_determinado": c.pesos(iva_determinado),
            "remanente_periodo_siguiente": c.pesos(remanente_sig),
            "iva_retenido_cambio_sujeto": c.pesos(retencion_cs),
            "iva_retenido_cambio_sujeto_parcial": c.pesos(retencion_parcial),
            "iva_a_pagar_borrador": c.pesos(iva_determinado + retencion_cs)},
        "cuadraturas": cuadraturas,
        "anomalias": {"total": len(pr.anomalias), "errores": len(errores),
                      "por_codigo": dict(sorted(Counter(a["codigo"] for a in pr.anomalias).items()))},
        "advertencias": pr.advertencias,
    }
    campos_v = ["exento", "neto", "iva", "retenido", "total"]
    campos_c = ["exento", "neto", "iva_rec", "iva_no_rec", "iva_uc", "iva_af", "total"]
    por_tipo = resumen_por_tipo(ventas, "ventas", campos_v) + resumen_por_tipo(compras, "compras", campos_c)
    resultado["resumen_por_tipo"] = por_tipo
    resultado["liquidaciones_factura_excluidas"] = {
        "cantidad": len(liquidaciones),
        "iva": c.pesos(sum((d["signo"] * d["iva"] for d in liquidaciones), CERO)),
        "total": c.pesos(sum((d["signo"] * d["total"] for d in liquidaciones), CERO))}
    archivos = {
        "resumen_por_tipo.csv": (por_tipo, ["registro", "tipo_doc", "nombre", "signo", "cantidad", "exento", "neto",
                                            "iva", "retenido", "iva_rec", "iva_no_rec", "iva_uc", "iva_af", "total"]),
        "resumen_f29.csv": (f29, list(f29[0])),
        "libro_diario_centralizacion.csv": (diario, CAMPOS_DIARIO),
        "anomalias.csv": (pr.anomalias, CAMPOS_ANOMALIA),
    }
    return resultado, archivos


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="Centraliza el RCV del SII: resumen por tipo de documento, IVA del mes, BORRADOR de F29, "
                    "asientos de centralización y listado de anomalías. Solo lee y calcula.",
        epilog="Códigos de salida: 0 cuadrado y sin anomalías graves; 1 con descuadres o partidas por resolver "
               "(ver anomalias.csv); 2 error de uso o de datos.")
    ap.add_argument("--periodo", required=True, help="Período tributario AAAA-MM.")
    ap.add_argument("--compras", help="CSV de detalle de compras del RCV (rcv_compra_AAAA-MM.csv).")
    ap.add_argument("--ventas", help="CSV de detalle de ventas del RCV (rcv_venta_AAAA-MM.csv).")
    ap.add_argument("--salida", required=True, help="Carpeta donde se escriben los archivos generados.")
    ap.add_argument("--remanente-anterior", default="0",
                    help="Remanente de crédito fiscal del mes anterior, en pesos y ya reajustado. Por defecto 0.")
    ap.add_argument("--factor-proporcionalidad", default=None,
                    help="Proporción (0 a 1) del IVA de uso común que da derecho a crédito. Obligatorio si hay IVA de uso común.")
    ap.add_argument("--boletas-bruto", default="0",
                    help="Total con IVA de boletas afectas del mes (el detalle CSV del RCV no las trae). Por defecto 0.")
    ap.add_argument("--vouchers-bruto", default="0",
                    help="Total con IVA de comprobantes de pago electrónico (vouchers) del mes. Por defecto 0.")
    ap.add_argument("--cuenta-compras", help="Cuenta de cargo de las compras (por defecto, la de parametros/iva.json).")
    ap.add_argument("--cuenta-ventas", dest="cuenta_ventas_afectas", help="Cuenta de abono de las ventas afectas.")
    ap.add_argument("--cuenta-clientes", help="Cuenta de cargo de facturas emitidas.")
    ap.add_argument("--cuenta-proveedores", help="Cuenta de abono de documentos recibidos.")
    ap.add_argument("--cuenta-activo-fijo", help="Cuenta de cargo del neto de activo fijo.")
    ap.add_argument("--cuenta-caja", help="Cuenta de cargo de boletas y comprobantes de pago.")
    ap.add_argument("--plan", help="Plan de cuentas del cliente (codigo;nombre;tipo;naturaleza).")
    ap.add_argument("--tolerancia", default=None, help="Tolerancia en pesos para los controles de IVA y totales.")
    ap.add_argument("--parametros", default=None, help="Carpeta alternativa de parámetros (pruebas).")
    args = ap.parse_args(argv)

    resultado, archivos = construir(args)
    salida = Path(args.salida)
    resultado["archivos"] = [str(c.escribir_csv(salida / nombre, filas, campos))
                             for nombre, (filas, campos) in archivos.items()]
    return c.emitir(resultado, salida, "resultado_rcv.json")


if __name__ == "__main__":
    c.ejecutar(lambda: main())
