#!/usr/bin/env python3
"""Activo fijo: cuadro de depreciación, saldos por activo, asiento de depreciación y
corrección monetaria (art. 41 N° 2 LIR) a una fecha de corte.

Entrada: registro de activos CSV. Columnas (los encabezados admiten tildes y alias):
  codigo; descripcion; cuenta; fecha_adquisicion; [fecha_inicio_uso]; valor_adquisicion;
  vida_util_anios o vida_util_meses; [valor_residual]; [metodo]; [condicion];
  [vida_util_acelerada_anios]; [fecha_baja];
  [fecha_saldo; valor_bruto_saldo; dep_acumulada_saldo; vida_restante_meses_saldo]

Métodos (columna metodo): lineal (defecto) | acelerada (art. 31 N° 5) | 31_5_bis |
instantanea_propyme (art. 14 D N° 3) | instantanea_transitoria (desactivada) | no_deprecia.

La vida útil la entrega el usuario por activo (tabla del SII). Los requisitos y topes de
cada régimen se leen de parametros/activo_fijo.json. El IPC o los porcentajes de
corrección monetaria se reciben como archivo (--ipc / --factores); nunca están fijos.

Dos modos:
  * sin --ipc/--factores: valores históricos, cuadro MENSUAL y anual, asiento mensual.
  * con --ipc/--factores: corrección monetaria y depreciación por EJERCICIO (cierres al
    31 de diciembre y a la fecha de corte), con el asiento de cierre.
"""
from __future__ import annotations

import argparse
import calendar
from datetime import date, timedelta
from decimal import ROUND_DOWN, Decimal
from pathlib import Path

import comunes as c

AREA = "activo_fijo"
ALIAS = {
    "codigo": ["codigo", "cod", "id", "codigo_activo", "codigo_del_activo", "n"],
    "descripcion": ["descripcion", "nombre", "detalle", "bien", "descripcion_del_bien"],
    "cuenta": ["cuenta", "cuenta_activo", "codigo_cuenta", "cuenta_contable"],
    "fecha_adquisicion": ["fecha_adquisicion", "fecha_de_adquisicion", "fecha_compra",
                          "fecha_de_compra", "f_adquisicion", "fecha_factura", "fecha"],
    "fecha_inicio_uso": ["fecha_inicio_uso", "fecha_de_inicio_de_uso", "fecha_puesta_en_uso",
                         "fecha_uso", "inicio_uso"],
    "valor_adquisicion": ["valor_adquisicion", "valor_de_adquisicion", "costo", "costo_adquisicion",
                          "costo_de_adquisicion", "valor_compra", "valor_neto", "valor"],
    "vida_util_anios": ["vida_util_anios", "vida_util_anos", "vida_util_en_anos", "vida_util",
                        "anos_vida_util", "vida_anos", "vida_util_normal_anos", "vida_util_normal"],
    "vida_util_meses": ["vida_util_meses", "vida_util_en_meses", "meses_vida_util", "vida_meses"],
    "valor_residual": ["valor_residual", "residual", "valor_de_desecho"],
    "metodo": ["metodo", "metodo_depreciacion", "metodo_de_depreciacion", "tipo_depreciacion"],
    "condicion": ["condicion", "nuevo_usado", "estado_del_bien", "estado"],
    "vida_util_acelerada": ["vida_util_acelerada_anios", "vida_util_acelerada_anos",
                            "vida_util_acelerada", "vida_acelerada_anos", "vida_acelerada"],
    "fecha_baja": ["fecha_baja", "fecha_de_baja", "fecha_venta", "fecha_de_venta", "baja"],
    "fecha_saldo": ["fecha_saldo", "fecha_saldo_inicial", "fecha_de_saldo"],
    "valor_bruto_saldo": ["valor_bruto_saldo", "valor_actualizado_saldo", "valor_bruto_inicial"],
    "dep_acumulada_saldo": ["dep_acumulada_saldo", "depreciacion_acumulada_saldo",
                            "depreciacion_acumulada_inicial", "dep_acumulada_inicial"],
    "vida_restante_saldo": ["vida_restante_meses_saldo", "vida_util_restante_meses",
                            "meses_restantes_saldo", "vida_restante_meses"],
}
METODOS = {
    "": "lineal", "lineal": "lineal", "normal": "lineal", "linea_recta": "lineal",
    "acelerada": "acelerada", "depreciacion_acelerada": "acelerada", "31_5": "acelerada",
    "31_5_bis": "bis", "5_bis": "bis", "bis": "bis", "31_n_5_bis": "bis",
    "instantanea_propyme": "instantanea_propyme", "instantanea_14d": "instantanea_propyme",
    "instantanea_14d3": "instantanea_propyme", "propyme": "instantanea_propyme",
    "instantanea_transitoria": "instantanea_transitoria",
    "no_deprecia": "no_deprecia", "sin_depreciacion": "no_deprecia", "terreno": "no_deprecia",
}
REGIMENES = ("general_14a", "propyme_14d3", "propyme_14d8")
MESES = {"capital_inicial": 0, "saldo_inicial": 0, "enero": 1, "febrero": 2, "marzo": 3,
         "abril": 4, "mayo": 5, "junio": 6, "julio": 7, "agosto": 8, "septiembre": 9,
         "setiembre": 9, "octubre": 10, "noviembre": 11, "diciembre": 12}


def mi(d: date) -> int:
    """Índice de mes: año*12 + (mes-1)."""
    return d.year * 12 + d.month - 1


def periodo_de(indice: int) -> str:
    return f"{indice // 12:04d}-{indice % 12 + 1:02d}"


def fin_de_mes(indice: int) -> date:
    a, m = indice // 12, indice % 12 + 1
    return date(a, m, calendar.monthrange(a, m)[1])


def _col(fila, clave, obligatorio=False):
    return c.columna(fila, *ALIAS[clave], obligatorio=obligatorio, defecto="")


# ---------------------------------------------------------------- lectura del registro
def leer_activos(ruta) -> list[dict]:
    activos, vistos = [], set()
    for n, f in enumerate(c.leer_csv(ruta), start=2):
        cod = _col(f, "codigo", True)
        if not cod:
            raise c.ErrorDatos(f"{ruta} fila {n}: activo sin código.")
        if cod in vistos:
            raise c.ErrorDatos(f"{ruta}: código de activo repetido: {cod}")
        vistos.add(cod)
        met_txt = c.normalizar(_col(f, "metodo"))
        if met_txt not in METODOS:
            raise c.ErrorDatos(f"Activo {cod}: método no reconocido {_col(f, 'metodo')!r}. "
                               f"Use lineal, acelerada, 31_5_bis, instantanea_propyme o no_deprecia.")
        metodo = METODOS[met_txt]
        adq = c.parse_fecha(_col(f, "fecha_adquisicion", True))
        uso_txt, baja_txt, saldo_txt = _col(f, "fecha_inicio_uso"), _col(f, "fecha_baja"), _col(f, "fecha_saldo")
        uso = c.parse_fecha(uso_txt) if uso_txt else adq
        if uso < adq:
            raise c.ErrorDatos(f"Activo {cod}: la fecha de inicio de uso es anterior a la adquisición.")
        costo = c.parse_monto(_col(f, "valor_adquisicion", True), vacio_es_cero=False)
        if costo <= 0:
            raise c.ErrorDatos(f"Activo {cod}: valor de adquisición debe ser positivo.")
        meses_txt, anios_txt = _col(f, "vida_util_meses"), _col(f, "vida_util_anios")
        if meses_txt:
            vida = c.parse_monto(meses_txt)
        elif anios_txt:
            vida = c.parse_monto(anios_txt) * 12
        else:
            vida = None
        if metodo != "no_deprecia":
            if vida is None or vida <= 0 or vida != vida.to_integral_value():
                raise c.ErrorDatos(f"Activo {cod}: falta la vida útil (años o meses enteros). Tómela de la "
                                   f"tabla vigente del SII; el skill no la supone.")
        residual = c.parse_monto(_col(f, "valor_residual"))
        if residual < 0 or residual >= costo:
            raise c.ErrorDatos(f"Activo {cod}: valor residual fuera de rango.")
        a = {"codigo": cod, "descripcion": _col(f, "descripcion"), "cuenta": _col(f, "cuenta"),
             "adquisicion": adq, "inicio_uso": uso, "costo": costo,
             "vida_normal": int(vida) if vida else 0, "residual": residual, "metodo": metodo,
             "condicion": c.normalizar(_col(f, "condicion")),
             "vida_acelerada_txt": _col(f, "vida_util_acelerada"),
             "baja": c.parse_fecha(baja_txt) if baja_txt else None, "saldo": None}
        if a["baja"] and a["baja"] < adq:
            raise c.ErrorDatos(f"Activo {cod}: la fecha de baja es anterior a la adquisición.")
        if saldo_txt:
            fs = c.parse_fecha(saldo_txt)
            if fs != fin_de_mes(mi(fs)) or fs < adq:
                raise c.ErrorDatos(f"Activo {cod}: fecha_saldo debe ser un fin de mes posterior a la adquisición.")
            rest_txt = _col(f, "vida_restante_saldo")
            a["saldo"] = {"fecha": fs,
                          "bruto": c.parse_monto(_col(f, "valor_bruto_saldo", True), vacio_es_cero=False),
                          "dep": c.parse_monto(_col(f, "dep_acumulada_saldo", True)),
                          "restante": int(c.parse_monto(rest_txt)) if rest_txt else None}
        activos.append(a)
    if not activos:
        raise c.ErrorDatos(f"{ruta}: el registro de activos no tiene filas.")
    return activos


# ---------------------------------------------------------------- vida útil aplicable
def vida_aplicable(a: dict, par: dict, args, adv: list) -> tuple[int, str]:
    """Meses de vida útil que corresponde aplicar según el método, validando requisitos
    con los parámetros de parametros/activo_fijo.json. Devuelve (meses, explicación)."""
    P = lambda nombre: c.parametro(par, nombre, adv)   # noqa: E731
    cod, metodo, normal = a["codigo"], a["metodo"], a["vida_normal"]
    if metodo == "no_deprecia":
        return 0, "No se deprecia"
    if metodo == "lineal":
        if args.regimen == "propyme_14d3" and P("propyme_depreciacion_instantanea"):
            _avisar(adv, f"Régimen Pro Pyme (art. 14 D N° 3): la depreciación tributaria es instantánea; "
                         f"el cuadro lineal del activo {cod} sirve solo como registro financiero.")
        return normal, "Lineal, vida útil normal informada"
    if metodo == "acelerada":
        if a["condicion"] == "usado":
            raise c.ErrorDatos(f"Activo {cod}: la depreciación acelerada del art. 31 N° 5 LIR es para "
                               f"bienes nuevos o internados; el registro dice 'usado'.")
        if not a["condicion"]:
            _avisar(adv, f"Activo {cod}: no se informó si el bien es nuevo o internado (requisito de la "
                         f"depreciación acelerada).")
        minimo = Decimal(str(P("acelerada_vida_util_minima_anios"))) * 12
        if normal < minimo:
            raise c.ErrorDatos(f"Activo {cod}: vida útil total de {normal} meses, inferior al mínimo de "
                               f"{minimo} meses para depreciación acelerada.")
        if a["vida_acelerada_txt"]:
            return int(c.parse_monto(a["vida_acelerada_txt"]) * 12), "Acelerada, vida útil informada (tabla SII)"
        divisor = Decimal(str(P("acelerada_divisor_vida_util")))
        anios = Decimal(normal) / 12 / divisor
        if P("acelerada_truncar_a_anios_enteros"):
            anios = anios.quantize(Decimal(1), rounding=ROUND_DOWN)
        meses = int((anios * 12).quantize(Decimal(1), rounding=ROUND_DOWN))
        _avisar(adv, f"Activo {cod}: vida útil acelerada calculada ({meses} meses = vida normal / {divisor}); "
                     f"confírmela con la columna de depreciación acelerada de la tabla del SII.")
        return meses, "Acelerada, vida útil calculada"
    if metodo == "bis":
        if args.promedio_ingresos_uf is None:
            raise c.ErrorDatos(f"Activo {cod}: el art. 31 N° 5 bis exige conocer el promedio anual de ingresos "
                               f"del giro de los 3 ejercicios anteriores: indique --promedio-ingresos-uf.")
        desde = c.parse_fecha(P("bis_vigencia_desde"))
        if a["adquisicion"] < desde:
            raise c.ErrorDatos(f"Activo {cod}: adquirido antes del {desde}, fuera de la vigencia del art. 31 N° 5 bis.")
        prom = args.promedio_ingresos_uf
        if prom <= Decimal(str(P("bis_tramo1_tope_ingresos_uf"))):
            if a["condicion"] == "usado" and not P("bis_tramo1_admite_bienes_usados"):
                raise c.ErrorDatos(f"Activo {cod}: bien usado no admitido en el art. 31 N° 5 bis.")
            return int(Decimal(str(P("bis_tramo1_vida_util_anios"))) * 12), "Art. 31 N° 5 bis, primer tramo"
        if prom <= Decimal(str(P("bis_tramo2_tope_ingresos_uf"))):
            if a["condicion"] == "usado":
                raise c.ErrorDatos(f"Activo {cod}: el segundo tramo del art. 31 N° 5 bis es para bienes "
                                   f"nuevos o importados; el registro dice 'usado'.")
            if not a["condicion"]:
                _avisar(adv, f"Activo {cod}: no se informó si el bien es nuevo o importado (art. 31 N° 5 bis).")
            anios = Decimal(normal) / 12 / Decimal(str(P("bis_tramo2_divisor_vida_util")))
            if P("bis_tramo2_truncar_a_anios_enteros"):
                anios = anios.quantize(Decimal(1), rounding=ROUND_DOWN)
            anios = max(anios, Decimal(str(P("bis_vida_util_minima_anios"))))
            return int((anios * 12).quantize(Decimal(1), rounding=ROUND_DOWN)), "Art. 31 N° 5 bis, segundo tramo"
        raise c.ErrorDatos(f"Activo {cod}: el promedio de ingresos ({prom} UF) supera el tope del art. 31 "
                           f"N° 5 bis; corresponde el régimen del N° 5.")
    if metodo == "instantanea_propyme":
        if args.regimen != "propyme_14d3":
            raise c.ErrorDatos(f"Activo {cod}: 'instantanea_propyme' exige --regimen propyme_14d3.")
        if not P("propyme_depreciacion_instantanea"):
            raise c.ErrorDatos("[VERIFICAR: depreciación instantánea Pro Pyme desactivada en parámetros]")
        return 1, "Instantánea e íntegra, art. 14 D N° 3"
    if metodo == "instantanea_transitoria":
        if not P("instantanea_transitoria_habilitada"):
            raise c.ErrorDatos(
                f"Activo {cod}: [VERIFICAR: régimen transitorio de depreciación instantánea no confirmado "
                f"como vigente; verifique ley, plazo de adquisición y requisitos en sii.cl y bcn.cl, y "
                f"habilite 'instantanea_transitoria_habilitada' en parametros/activo_fijo.json]")
        return 1, "Instantánea transitoria (habilitada por el usuario)"
    raise c.ErrorDatos(f"Método no implementado: {metodo}")


def _avisar(adv: list, texto: str) -> None:
    if texto not in adv:
        adv.append(texto)


# ---------------------------------------------------------------- IPC y factores
def _indice(texto: str) -> Decimal:
    """Índices, factores y porcentajes: un único separador (coma o punto) es SIEMPRE decimal.
    comunes.parse_monto leería '107,123' o '1.035' como miles, que es lo correcto para pesos
    pero no para un índice."""
    t = str(texto or "").strip().replace("%", "").replace(" ", "")
    if not t:
        raise c.ErrorDatos("Índice, factor o porcentaje vacío.")
    if t.count(",") + t.count(".") == 1:
        t = t.replace(",", ".")
        try:
            return Decimal(t)
        except ArithmeticError as e:
            raise c.ErrorDatos(f"No es un índice ni un porcentaje: {texto!r}") from e
    return c.parse_monto(t, vacio_es_cero=False)


class Correccion:
    """Factores de corrección monetaria desde índices IPC (--ipc) y/o porcentajes
    publicados por ejercicio (--factores). Sin datos fijos en el código."""

    def __init__(self, ruta_ipc, ruta_factores, par, adv):
        self.ipc, self.tabla = {}, {}
        self.desfase = int(c.parametro(par, "cm_desfase_meses_ipc", adv))
        self.decimales = int(c.parametro(par, "cm_decimales_porcentaje", adv))
        self.neg_cero = bool(c.parametro(par, "cm_variacion_negativa_es_cero", adv))
        if ruta_ipc:
            for f in c.leer_csv(ruta_ipc):
                per = c.columna(f, "periodo", "mes", "fecha")
                try:
                    a, m = c.parse_periodo(per)
                except c.ErrorDatos:
                    d = c.parse_fecha(per)
                    a, m = d.year, d.month
                self.ipc[a * 12 + m - 1] = _indice(c.columna(f, "indice", "ipc", "indice_ipc", "valor"))
                if self.ipc[a * 12 + m - 1] <= 0:
                    raise c.ErrorDatos(f"{ruta_ipc}: índice no positivo en {per}.")
        if ruta_factores:
            for f in c.leer_csv(ruta_factores):
                ej = int(c.parse_monto(c.columna(f, "ejercicio", "anio", "ano", "ano_comercial")))
                mes_txt = c.normalizar(c.columna(f, "mes", "mes_adquisicion"))
                mes = MESES[mes_txt] if mes_txt in MESES else int(c.parse_monto(mes_txt))
                if "factor" in f and f["factor"] != "":
                    self.tabla[(ej, mes)] = _indice(f["factor"])
                else:
                    pct = _indice(c.columna(f, "porcentaje", "variacion", "porcentaje_actualizacion"))
                    self.tabla[(ej, mes)] = 1 + pct / 100
                if not Decimal("0.5") < self.tabla[(ej, mes)] < 3:
                    raise c.ErrorDatos(f"{ruta_factores}: factor fuera de rango para {ej}/{mes} "
                                       f"({self.tabla[(ej, mes)]}); revise si la columna es 'factor' "
                                       f"(1,035) o 'porcentaje' (3,5).")

    def factor(self, desde_mi: int, cierre: date, mes_tabla: int | None) -> Decimal:
        """Factor entre el mes 'desde_mi' (mes de adquisición o del cierre anterior) y el
        mes del cierre, aplicando el desfase legal. mes_tabla: fila de la tabla anual
        (0 capital inicial, 1-12 mes de adquisición) o None si no aplica."""
        es_dic = cierre.month == 12 and cierre.day == 31
        if es_dic and mes_tabla is not None and (cierre.year, mes_tabla) in self.tabla:
            return self.tabla[(cierre.year, mes_tabla)]
        ini, fin = desde_mi - self.desfase, mi(cierre) - self.desfase
        if fin <= ini:
            return Decimal(1)
        faltan = [periodo_de(x) for x in (ini, fin) if x not in self.ipc]
        if faltan:
            raise c.ErrorDatos(f"Falta el IPC de {', '.join(faltan)} (o el porcentaje del ejercicio "
                               f"{cierre.year} en --factores) para corregir al {cierre}.")
        var = (self.ipc[fin] / self.ipc[ini] - 1) * 100
        var = c.redondear(var, self.decimales)
        if var < 0 and self.neg_cero:
            var = Decimal(0)
        return 1 + var / 100


# ---------------------------------------------------------------- simulación
def simular(a: dict, vida: int, residual: Decimal, corte: date, cm: Correccion | None,
            mes_completo: bool = True) -> dict:
    """Devuelve {'mensual': [...], 'anual': [...], 'final': {...}} para un activo."""
    corte_mi = mi(corte)
    inicio = mi(a["adquisicion"]) if a["metodo"].startswith("instantanea") else mi(a["inicio_uso"])
    if not mes_completo and a["inicio_uso"].day > 1 and not a["metodo"].startswith("instantanea"):
        inicio += 1          # la fracción de mes no se cuenta: parte el mes siguiente
    baja_mi = mi(a["baja"]) if a["baja"] and a["baja"] <= corte else None
    fin = baja_mi if baja_mi is not None else corte_mi
    if a["saldo"]:
        s = a["saldo"]
        s_mi = mi(s["fecha"])
        bruto, dep = s["bruto"], s["dep"]
        usados = max(0, min(vida, s_mi - inicio + 1))
        rest = s["restante"] if s["restante"] is not None else vida - usados
        primero, desde_cm, origen_tabla = max(inicio, s_mi + 1), s_mi, None
        cierre_previo = s["fecha"]
    else:
        bruto, dep, rest, usados = a["costo"], Decimal(0), vida, 0
        primero, desde_cm, origen_tabla = inicio, mi(a["adquisicion"]), a["adquisicion"].month
        cierre_previo = None
    if bruto - residual - dep < 0:
        raise c.ErrorDatos(f"Activo {a['codigo']}: la depreciación acumulada supera el valor depreciable.")
    vida_total_efectiva = usados + rest
    mensual, anual = [], []

    if cm is None:
        base, dep0, n = bruto - residual - dep, dep, rest
        por_anio = {}
        k = 0
        for m in range(primero, fin + 1):
            k += 1
            nuevo = dep0 + (Decimal(c.pesos(base * min(k, n) / n)) if n else Decimal(0))
            cuota, dep = nuevo - dep, nuevo
            mensual.append({"codigo": a["codigo"], "periodo": periodo_de(m), "depreciacion_mes": cuota,
                            "depreciacion_acumulada": dep, "valor_neto": bruto - dep})
            fila = por_anio.setdefault(m // 12, {"dep": Decimal(0), "meses": 0, "ini": dep - cuota})
            fila["dep"] += cuota
            fila["meses"] += 1 if k <= n else 0
            fila["fin"] = dep
        for anio, f in sorted(por_anio.items()):
            cierre = min(date(anio, 12, 31), fin_de_mes(fin))
            anual.append(_fila_anual(a, anio, cierre, bruto, Decimal(0), bruto, f["ini"], Decimal(0),
                                     f["dep"], f["fin"], f["meses"], Decimal(1)))
        rest = max(0, n - k)
    else:
        anio = (cierre_previo + timedelta(days=1)).year if cierre_previo else a["adquisicion"].year
        fecha_fin = a["baja"] if baja_mi is not None else corte
        while True:
            cierre = min(date(anio, 12, 31), fecha_fin)
            if origen_tabla is None and cierre_previo and (cierre_previo.month, cierre_previo.day) == (12, 31) \
                    and cierre_previo.year == anio - 1:
                origen_tabla = 0
            agotado = rest == 0 and a["metodo"] != "no_deprecia"
            f = Decimal(1) if agotado else cm.factor(desde_cm, cierre, origen_tabla)
            bruto_act, dep_act = Decimal(c.pesos(bruto * f)), Decimal(c.pesos(dep * f))
            meses = max(0, min(rest, mi(cierre) - primero + 1))
            cuota = Decimal(c.pesos((bruto_act - dep_act - residual) * meses / rest)) if rest and meses else Decimal(0)
            anual.append(_fila_anual(a, anio, cierre, bruto, bruto_act - bruto, bruto_act, dep,
                                     dep_act - dep, cuota, dep_act + cuota, meses, f))
            bruto, dep, rest = bruto_act, dep_act + cuota, rest - meses
            primero, desde_cm, origen_tabla, cierre_previo = max(primero, mi(cierre) + 1), mi(cierre), None, cierre
            if cierre >= fecha_fin:
                break
            anio += 1

    ult = anual[-1] if anual else None
    en_ejercicio = ult is not None and ult["ejercicio"] == corte.year
    final = {"valor_bruto": bruto, "depreciacion_acumulada": dep, "valor_neto": bruto - dep,
             "meses_restantes": rest, "meses_usados": vida_total_efectiva - rest,
             # incluye la cuota del mes de la baja cuando la baja cae en el mes de corte:
             # esa cuota está en la depreciación acumulada de bajas.csv y debe contabilizarse.
             "depreciacion_mes_corte": mensual[-1]["depreciacion_mes"] if mensual
             and mensual[-1]["periodo"] == periodo_de(corte_mi) else Decimal(0),
             "depreciacion_ejercicio": ult["depreciacion_ejercicio"] if en_ejercicio else Decimal(0),
             "cm_valor_bruto": ult["cm_valor_bruto"] if en_ejercicio else Decimal(0),
             "cm_depreciacion_acumulada": ult["cm_depreciacion_acumulada"] if en_ejercicio else Decimal(0),
             "baja": None}
    if baja_mi is not None:
        final["baja"] = {"codigo": a["codigo"], "descripcion": a["descripcion"], "cuenta": a["cuenta"],
                         "fecha_baja": a["baja"].isoformat(), "valor_bruto": bruto,
                         "depreciacion_acumulada": dep, "valor_libro_a_la_baja": bruto - dep}
        final.update(valor_bruto=Decimal(0), depreciacion_acumulada=Decimal(0), valor_neto=Decimal(0))
    return {"mensual": mensual, "anual": anual, "final": final}


def _fila_anual(a, anio, cierre, bruto_ini, cm_bruto, bruto_fin, dep_ini, cm_dep, cuota, dep_fin, meses, f):
    return {"codigo": a["codigo"], "ejercicio": anio, "cierre": cierre.isoformat(),
            "valor_bruto_inicio": bruto_ini, "cm_valor_bruto": cm_bruto, "valor_bruto_cierre": bruto_fin,
            "depreciacion_acumulada_inicio": dep_ini, "cm_depreciacion_acumulada": cm_dep,
            "depreciacion_ejercicio": cuota, "depreciacion_acumulada_cierre": dep_fin,
            "valor_neto_cierre": bruto_fin - dep_fin, "meses_depreciados": meses, "factor_cm": f}


# ---------------------------------------------------------------- proceso principal
def procesar(args) -> dict:
    adv: list[str] = []
    par = c.cargar_parametros(AREA, args.parametros)
    P = lambda nombre: c.parametro(par, nombre, adv)   # noqa: E731
    corte = c.parse_fecha(args.corte)
    if args.regimen and args.regimen not in REGIMENES:
        raise c.ErrorDatos(f"--regimen debe ser uno de {', '.join(REGIMENES)}.")
    plan = {c.columna(f, "codigo"): c.columna(f, "nombre", obligatorio=False)
            for f in c.leer_csv(args.plan)} if args.plan and Path(args.plan).exists() else {}
    con_cm = bool(args.ipc or args.factores)
    if con_cm:
        if args.regimen == "propyme_14d3" and P("propyme_liberado_correccion_monetaria"):
            raise c.ErrorDatos("El régimen Pro Pyme del art. 14 D N° 3 LIR está liberado de corrección "
                               "monetaria: ejecute sin --ipc/--factores.")
        if args.regimen == "propyme_14d8" and P("transparente_liberado_correccion_y_depreciacion"):
            raise c.ErrorDatos("El régimen de transparencia del art. 14 D N° 8 LIR no aplica corrección "
                               "monetaria: ejecute sin --ipc/--factores.")
        if not args.regimen:
            _avisar(adv, "No se indicó --regimen: confirme que el contribuyente está obligado a corrección "
                         "monetaria (art. 41 LIR) antes de usar estos asientos.")
        cm = Correccion(args.ipc, args.factores, par, adv)
    else:
        cm = None
        if args.regimen == "general_14a":
            _avisar(adv, "Régimen general (art. 14 A): este cuadro está a valores históricos; para la "
                         "depreciación tributaria ejecute con --ipc o --factores (art. 41 N° 2 LIR).")
    if args.regimen == "propyme_14d8":
        P("transparente_liberado_correccion_y_depreciacion")
        _avisar(adv, "Régimen de transparencia (art. 14 D N° 8): tributa sobre ingresos percibidos y egresos "
                     "pagados; este cuadro sirve solo como control extracontable del activo fijo.")
    mes_completo = bool(P("fraccion_de_mes_cuenta_como_mes_completo"))
    residual_inst = Decimal(str(P("valor_registro_bien_depreciado_instantaneamente_pesos")))
    ref_tabla = par["parametros"]["tabla_vida_util_referencia"]["valor"]

    activos = leer_activos(args.activos)
    saldos, mensual, anual, bajas, posteriores = [], [], [], [], []
    for a in activos:
        if a["adquisicion"] > corte:
            posteriores.append(a["codigo"])
            continue
        vida, explicacion = vida_aplicable(a, par, args, adv)
        residual = a["residual"]
        if a["metodo"].startswith("instantanea"):
            residual = residual_inst
        if a["baja"] and a["baja"] <= corte and cm is not None:
            _avisar(adv, f"Activo {a['codigo']}: dado de baja en el ejercicio; se corrigió hasta el mes anterior "
                         f"a la baja. [VERIFICAR: tratamiento de la corrección monetaria del bien enajenado "
                         f"en el art. 41 LIR]")
        r = simular(a, vida, residual, corte, cm, mes_completo)
        fin = r["final"]
        dif_normal = ""
        if a["metodo"] in ("acelerada", "bis") and vida != a["vida_normal"]:
            normal = simular(a, a["vida_normal"], residual, corte, cm, mes_completo)["final"]
            dif_normal = (fin["depreciacion_acumulada"] if not fin["baja"] else fin["baja"]["depreciacion_acumulada"]) \
                - (normal["depreciacion_acumulada"] if not normal["baja"] else normal["baja"]["depreciacion_acumulada"])
        if fin["baja"]:
            bajas.append(fin["baja"])
        if not a["cuenta"]:
            _avisar(adv, f"Activo {a['codigo']}: sin cuenta contable en el registro.")
        elif plan and a["cuenta"] not in plan:
            raise c.ErrorDatos(f"Activo {a['codigo']}: la cuenta {a['cuenta']} no existe en el plan de cuentas.")
        saldos.append({"codigo": a["codigo"], "descripcion": a["descripcion"], "cuenta": a["cuenta"],
                       "fecha_adquisicion": a["adquisicion"].isoformat(), "metodo": a["metodo"],
                       "criterio": explicacion, "vida_util_normal_meses": a["vida_normal"],
                       "vida_util_aplicada_meses": vida, "valor_adquisicion": a["costo"],
                       "valor_residual": residual if a["metodo"] != "no_deprecia" else Decimal(0),
                       "valor_bruto": fin["valor_bruto"], "depreciacion_acumulada": fin["depreciacion_acumulada"],
                       "valor_neto": fin["valor_neto"], "meses_usados": fin["meses_usados"],
                       "meses_restantes": fin["meses_restantes"],
                       "depreciacion_mes_corte": fin["depreciacion_mes_corte"],
                       "depreciacion_ejercicio": fin["depreciacion_ejercicio"],
                       "cm_valor_bruto": fin["cm_valor_bruto"],
                       "cm_depreciacion_acumulada": fin["cm_depreciacion_acumulada"],
                       "diferencia_con_depreciacion_normal": dif_normal,
                       "estado": "dado de baja" if fin["baja"] else
                                 ("totalmente depreciado" if fin["meses_restantes"] == 0 and vida else "vigente")})
        mensual += r["mensual"] if args.historia_completa else \
            [x for x in r["mensual"] if x["periodo"].startswith(f"{corte.year:04d}-")]
        anual += r["anual"]
        # control: la suma mensual de cada ejercicio es la cuota anual
        if cm is None:
            for fila in r["anual"]:
                suma = sum(x["depreciacion_mes"] for x in r["mensual"]
                           if x["periodo"].startswith(f"{fila['ejercicio']:04d}-"))
                if suma != fila["depreciacion_ejercicio"]:
                    raise c.ErrorDatos(f"Descuadre interno en {a['codigo']} ejercicio {fila['ejercicio']}.")
    if posteriores:
        _avisar(adv, f"Activos adquiridos después del corte, excluidos: {', '.join(posteriores)}.")

    # ---- asientos
    TT = T = lambda campo: sum((s[campo] for s in saldos), Decimal(0))   # noqa: E731
    asientos, sin_cuenta = [], 0

    def linea(comp, cuenta, glosa, monto):
        """monto > 0 al debe; monto < 0 al haber."""
        nonlocal sin_cuenta
        if monto == 0:
            return
        if not cuenta or (plan and cuenta not in plan):
            sin_cuenta += 1
        asientos.append({"fecha": corte.isoformat() if cm else fin_de_mes(mi(corte)).isoformat(),
                         "comprobante": comp, "cuenta": cuenta,
                         "nombre_cuenta": plan.get(cuenta, "") if cuenta else "[SIN CUENTA: definir]",
                         "glosa": glosa, "debe": _n(monto) if monto > 0 else 0,
                         "haber": _n(-monto) if monto < 0 else 0})

    if cm is None:
        total = T("depreciacion_mes_corte")
        comp = f"DEP-{corte.year:04d}-{corte.month:02d}"
        glosa = f"Depreciación activo fijo {corte.month:02d}/{corte.year}"
        linea(comp, args.cuenta_gasto, glosa, total)
        linea(comp, args.cuenta_acumulada, glosa, -total)
        if total == 0:
            _avisar(adv, "No hay depreciación en el mes de corte: no se generó asiento.")
    else:
        comp = f"CM-AF-{corte.year:04d}"
        vigentes = [s for s in saldos if s["estado"] != "dado de baja"]
        T = lambda campo: sum((s[campo] for s in vigentes), Decimal(0))   # noqa: E731
        por_cuenta = {}
        for s in vigentes:
            por_cuenta[s["cuenta"]] = por_cuenta.get(s["cuenta"], Decimal(0)) + s["cm_valor_bruto"]
        for cuenta, monto in sorted(por_cuenta.items()):
            linea(comp, cuenta, f"Corrección monetaria activo fijo {corte.year}", monto)
        linea(comp, args.cuenta_cm_abono, f"Corrección monetaria activo fijo {corte.year}", -T("cm_valor_bruto"))
        linea(comp, args.cuenta_cm_cargo, f"Corrección monetaria depreciación acumulada {corte.year}",
              T("cm_depreciacion_acumulada"))
        linea(comp, args.cuenta_acumulada, f"Corrección monetaria depreciación acumulada {corte.year}",
              -T("cm_depreciacion_acumulada"))
        comp = f"DEP-{corte.year:04d}"
        glosa = f"Depreciación del ejercicio {corte.year} (total anual; rebaje lo ya contabilizado)"
        linea(comp, args.cuenta_gasto, glosa, T("depreciacion_ejercicio"))
        linea(comp, args.cuenta_acumulada, glosa, -T("depreciacion_ejercicio"))
        if bajas:
            _avisar(adv, "Hay bajas en el ejercicio: su corrección monetaria y depreciación están en "
                         "cuadro_anual.csv y bajas.csv, no en el asiento de cierre.")
    debe = sum(Decimal(str(x["debe"])) for x in asientos)
    haber = sum(Decimal(str(x["haber"])) for x in asientos)
    if sin_cuenta:
        _avisar(adv, f"{sin_cuenta} línea(s) del asiento sin cuenta válida: complete la columna 'cuenta'.")

    # ---- cuadratura
    ok_neto = all(s["valor_bruto"] - s["depreciacion_acumulada"] == s["valor_neto"] for s in saldos)
    ok_tope = all(s["depreciacion_acumulada"] <= s["valor_bruto"] - s["valor_residual"]
                  for s in saldos if s["estado"] != "dado de baja")
    ok_agotado = all(s["valor_neto"] == s["valor_residual"] for s in saldos if s["estado"] == "totalmente depreciado")
    ok_continuidad = True
    for cod in {f["codigo"] for f in anual}:
        filas = [f for f in anual if f["codigo"] == cod]
        for f in filas:
            ok_continuidad &= (f["depreciacion_acumulada_inicio"] + f["cm_depreciacion_acumulada"]
                               + f["depreciacion_ejercicio"] == f["depreciacion_acumulada_cierre"])
            ok_continuidad &= f["valor_bruto_inicio"] + f["cm_valor_bruto"] == f["valor_bruto_cierre"]
        for x, y in zip(filas, filas[1:]):
            ok_continuidad &= x["depreciacion_acumulada_cierre"] == y["depreciacion_acumulada_inicio"]
            ok_continuidad &= x["valor_bruto_cierre"] == y["valor_bruto_inicio"]
    cuadratura = {"valor_neto_igual_bruto_menos_depreciacion": ok_neto,
                  "depreciacion_no_supera_valor_depreciable": ok_tope,
                  "agotados_quedan_en_valor_residual": ok_agotado,
                  "continuidad_de_saldos_por_ejercicio": bool(ok_continuidad),
                  "asiento_debe": _n(debe), "asiento_haber": _n(haber), "asiento_cuadra": debe == haber}

    salida = Path(args.salida)
    num = lambda filas: [{k: _n(v) if isinstance(v, Decimal) else v for k, v in f.items()} for f in filas]  # noqa: E731
    archivos = [c.escribir_csv(salida / "saldos_activos.csv", num(saldos)),
                c.escribir_csv(salida / "cuadro_anual.csv", num(anual),
                               list(_fila_anual(activos[0], 0, corte, *[Decimal(0)] * 9)))]
    if cm is None:
        archivos.append(c.escribir_csv(salida / "cuadro_mensual.csv", num(mensual),
                                       ["codigo", "periodo", "depreciacion_mes", "depreciacion_acumulada",
                                        "valor_neto"]))
    archivos.append(c.escribir_csv(salida / ("asiento_cierre.csv" if cm else "asiento_depreciacion.csv"), asientos,
                                   ["fecha", "comprobante", "cuenta", "nombre_cuenta", "glosa", "debe", "haber"]))
    if bajas:
        archivos.append(c.escribir_csv(salida / "bajas.csv", num(bajas)))
        _avisar(adv, f"{len(bajas)} activo(s) dado(s) de baja: bajas.csv trae el valor libro; el asiento de "
                     f"baja o venta depende del precio y del documento, y no se propone.")

    ok = ok_neto and ok_tope and ok_agotado and bool(ok_continuidad) and debe == haber and sin_cuenta == 0
    return {
        "ok": ok, "corte": corte, "regimen": args.regimen, "modo": "corrección monetaria" if cm else "histórico",
        "vida_util_fuente": ref_tabla,
        "totales": {"activos": len(saldos), "valor_bruto": _n(TT("valor_bruto")),
                    "depreciacion_acumulada": _n(TT("depreciacion_acumulada")), "valor_neto": _n(TT("valor_neto")),
                    "depreciacion_mes_corte": _n(TT("depreciacion_mes_corte")),
                    "depreciacion_ejercicio": _n(TT("depreciacion_ejercicio")),
                    "cm_valor_bruto": _n(TT("cm_valor_bruto")),
                    "cm_depreciacion_acumulada": _n(TT("cm_depreciacion_acumulada")),
                    "diferencia_acelerada_menos_normal": _n(sum((s["diferencia_con_depreciacion_normal"]
                                                                 for s in saldos
                                                                 if s["diferencia_con_depreciacion_normal"] != ""),
                                                                Decimal(0)))},
        "activos": num(saldos), "bajas": num(bajas), "asientos": asientos, "cuadratura": cuadratura,
        "advertencias": adv, "archivos": [str(x) for x in archivos],
    }


def _n(v):
    v = Decimal(v)
    return int(v) if v == v.to_integral_value() else float(v)


def construir_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Cuadro de depreciación, saldos, asiento y corrección monetaria del activo fijo.",
        epilog="Ejemplo: activo_fijo.py --activos activos.csv --corte 2026-11-30 --salida salida/")
    p.add_argument("--activos", required=True, help="Registro de activos en CSV.")
    p.add_argument("--corte", required=True, help="Fecha de corte (AAAA-MM-DD o DD/MM/AAAA).")
    p.add_argument("--regimen", help=f"Régimen tributario: {', '.join(REGIMENES)}.")
    p.add_argument("--promedio-ingresos-uf", type=lambda v: c.parse_monto(v, vacio_es_cero=False),
                   help="Promedio anual de ingresos del giro (UF) de los 3 ejercicios anteriores; "
                        "obligatorio para el método 31_5_bis.")
    p.add_argument("--ipc", help="CSV periodo;indice con el IPC mensual (activa corrección monetaria).")
    p.add_argument("--factores", help="CSV ejercicio;mes;porcentaje (o ejercicio;mes;factor) con la "
                                      "corrección monetaria publicada para cierres al 31 de diciembre "
                                      "(mes 0 = capital inicial, 1-12 = mes de adquisición).")
    p.add_argument("--plan", default=str(c.RAIZ_SKILL / "assets" / "plan_de_cuentas.csv"))
    p.add_argument("--parametros", help="Carpeta alternativa de parámetros (defecto: parametros/ del skill).")
    p.add_argument("--cuenta-gasto", default="5207", help="Cuenta de gasto por depreciación.")
    p.add_argument("--cuenta-acumulada", default="1290", help="Cuenta de depreciación acumulada.")
    p.add_argument("--cuenta-cm-abono", default="4203", help="Cuenta de corrección monetaria (abono).")
    p.add_argument("--cuenta-cm-cargo", default="5301", help="Cuenta de corrección monetaria (cargo).")
    p.add_argument("--historia-completa", action="store_true",
                   help="Cuadro mensual desde el inicio de cada activo (defecto: solo el año del corte).")
    p.add_argument("--salida", default="salida_activo_fijo", help="Carpeta de salida.")
    return p


def main(argv=None) -> int:
    args = construir_parser().parse_args(argv)
    try:
        resultado = procesar(args)
    except OSError as e:           # archivo inexistente o ilegible: error de datos, no traza
        raise c.ErrorDatos(f"No se pudo leer o escribir un archivo: {e}") from e
    return c.emitir(resultado, args.salida)


if __name__ == "__main__":
    c.ejecutar(main)
