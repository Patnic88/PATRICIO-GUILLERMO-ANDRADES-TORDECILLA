#!/usr/bin/env python3
"""Liquidaciones de sueldo del mes, resumen de nómina, asiento de centralización y
cuadro de control contra Previred y el LRE.

Entradas:
  --trabajadores  CSV con una fila por trabajador (ver assets/ejemplos/trabajadores_ejemplo.csv)
  --indicadores   JSON con los valores del período (UF, UTM, ingreso mínimo, topes en UF,
                  tasa de cada AFP, SIS, mutual). Se obtienen de Previred y del SII; nunca
                  se fijan en el skill (ver assets/ejemplos/indicadores_periodo_ejemplo.json).
  --periodo       AAAA-MM de las remuneraciones.
La estructura legal estable (tramos del impuesto único, 7% de salud, AFC, gratificación,
cotización del empleador de la Ley 21.735) se lee de parametros/remuneraciones.json.

El script solo calcula: no declara en Previred, no carga el LRE ni presenta el F29.
"""
from __future__ import annotations

import argparse
import calendar
import json
from decimal import Decimal
from pathlib import Path

import comunes as c

AREA = "remuneraciones"

# Cuentas del plan de cuentas del skill (assets/plan_de_cuentas.csv).
CUENTAS = {
    "gasto_remuneraciones": "5201",
    "gasto_leyes_sociales": "5202",
    "cotizaciones_por_pagar": "2104",
    "impuesto_unico": "2106",
    "anticipos": "1111",
    "otros_descuentos": "2111",
    "remuneraciones_por_pagar": "2103",
}

CONTRATOS = {
    "indefinido": "indefinido",
    "plazo_fijo": "plazo_fijo", "plazo": "plazo_fijo", "fijo": "plazo_fijo",
    "obra": "plazo_fijo", "faena": "plazo_fijo", "obra_o_faena": "plazo_fijo",
    "por_obra": "plazo_fijo", "por_obra_o_faena": "plazo_fijo",
}

CAMPOS_LIQUIDACION = [
    "periodo", "rut", "nombre", "tipo_contrato", "afp", "salud", "dias_trabajados",
    "sueldo", "horas_extra", "bonos_imponibles", "gratificacion", "total_imponible",
    "colacion", "movilizacion", "otros_no_imponibles", "total_no_imponible",
    "asignacion_familiar", "total_haberes",
    "base_afp_salud", "base_afc",
    "afp_trabajador", "salud_7", "salud_adicional", "afc_trabajador", "apv",
    "base_tributable", "impuesto_unico", "anticipos", "otros_descuentos",
    "total_descuentos", "liquido",
    "sis", "afc_empleador", "mutual", "empleador_cuenta_individual",
    "empleador_seguro_social", "total_aportes_empleador", "costo_empleador",
    "observaciones",
]


def D(x) -> Decimal:
    return x if isinstance(x, Decimal) else Decimal(str(x))


def es_si(valor: str, defecto: bool = True) -> bool:
    v = c.normalizar(valor)
    if v == "":
        return defecto
    return v in ("s", "si", "1", "x", "true", "verdadero", "y", "yes")


# ---------------------------------------------------------------- indicadores del período
def cargar_indicadores(ruta, periodo: str) -> dict:
    try:
        ind = json.loads(c.leer_texto(ruta))
    except json.JSONDecodeError as e:
        raise c.ErrorDatos(f"El archivo de indicadores no es JSON válido: {e}") from e
    per = ind.get("periodo")
    if not per:
        raise c.ErrorDatos("El archivo de indicadores no declara 'periodo'")
    a, m = c.parse_periodo(per)
    if f"{a:04d}-{m:02d}" != periodo:
        raise c.ErrorDatos(f"Los indicadores son del período {a:04d}-{m:02d} y se pidió {periodo}: "
                           "use los indicadores del mes de las remuneraciones")
    salida = {"fuente": ind.get("fuente", ""), "periodo": periodo}
    for clave in ("uf", "utm", "sueldo_minimo", "tope_imponible_afp_uf", "tope_imponible_afc_uf",
                  "tasa_mutual"):
        if ind.get(clave) in (None, ""):
            raise c.ErrorDatos(f"Falta '{clave}' en el archivo de indicadores del período")
        salida[clave] = c.parse_monto(ind[clave])
        if salida[clave] <= 0:
            raise c.ErrorDatos(f"Indicador '{clave}' debe ser mayor que cero")
    salida["tasa_sis"] = None if ind.get("tasa_sis") in (None, "") else c.parse_monto(ind["tasa_sis"])
    tasas = ind.get("tasas_afp")
    if not isinstance(tasas, dict) or not tasas:
        raise c.ErrorDatos("Falta 'tasas_afp' (tasa total de cargo del trabajador por AFP) en los indicadores")
    salida["tasas_afp"] = {}
    for k, v in tasas.items():
        if clave_afp(k) in salida["tasas_afp"]:
            raise c.ErrorDatos(f"'tasas_afp' repite la AFP {k!r} en los indicadores")
        salida["tasas_afp"][clave_afp(k)] = c.parse_monto(v)
    for k, v in list(salida["tasas_afp"].items()) + [("tasa_mutual", salida["tasa_mutual"])]:
        if not Decimal(0) < v < Decimal(1):
            raise c.ErrorDatos(f"La tasa '{k}' debe expresarse como proporción (0,1144 y no 11,44)")
    if salida["tasa_sis"] is not None and not Decimal(0) <= salida["tasa_sis"] < Decimal(1):
        raise c.ErrorDatos("'tasa_sis' debe expresarse como proporción")
    salida["cotizacion_empleador"] = ind.get("cotizacion_empleador")
    return salida


def clave_afp(nombre: str) -> str:
    """'AFP Plan Vital', 'PlanVital' y 'plan_vital' dan la misma clave ('planvital')."""
    k = c.normalizar(nombre)
    k = k[4:] if k.startswith("afp_") else k
    return k.replace("_", "")


# ---------------------------------------------------------------- parámetros legales
def cargar_legales(periodo: str, ind: dict, adv: list, directorio=None) -> dict:
    par = c.cargar_parametros(AREA, directorio)
    leg = {"_par": par}
    leg["tasa_salud"] = D(c.parametro(par, "tasa_cotizacion_salud", adv))
    leg["afc"] = {k: {p: D(v) for p, v in t.items()} for k, t in c.parametro(par, "afc_tasas", adv).items()}
    leg["grat_pct"] = D(c.parametro(par, "gratificacion_art50_porcentaje", adv))
    leg["grat_tope_imm"] = D(c.parametro(par, "gratificacion_art50_tope_imm", adv))
    vh = c.parametro(par, "valor_hora_ordinaria", adv)
    leg["hora_dias_mes"], leg["hora_dias_periodo"], leg["hora_semanas"] = (
        D(vh["dias_mes"]), D(vh["dias_periodo"]), D(vh["semanas_periodo"]))
    leg["tramos"] = validar_tramos(c.parametro(par, "impuesto_unico_tramos_utm", adv))
    leg["cot_empleador"] = cotizacion_empleador(par, periodo, ind, adv)
    return leg


def validar_tramos(tramos: list) -> list:
    """Convierte a Decimal y exige continuidad: en cada límite ambos tramos dan el mismo impuesto."""
    salida = []
    for t in tramos:
        salida.append({"hasta": None if t["hasta_utm"] is None else D(t["hasta_utm"]),
                       "factor": D(t["factor"]), "rebaja": D(t["rebaja_utm"])})
    for ant, sig in zip(salida, salida[1:]):
        if ant["hasta"] is None:
            raise c.ErrorDatos("Tramos del impuesto único: solo el último puede carecer de límite")
        esperado = ant["rebaja"] + ant["hasta"] * (sig["factor"] - ant["factor"])
        if abs(esperado - sig["rebaja"]) > Decimal("0.005"):
            raise c.ErrorDatos(f"Tramos del impuesto único inconsistentes en {ant['hasta']} UTM: "
                               f"rebaja {sig['rebaja']} y se esperaba {esperado}")
    if salida[-1]["hasta"] is not None:
        raise c.ErrorDatos("Tramos del impuesto único: el último tramo no debe tener límite")
    return salida


def cotizacion_empleador(par: dict, periodo: str, ind: dict, adv: list) -> dict:
    """Cotización de cargo del empleador de la Ley 21.735 vigente en el período."""
    manual = ind.get("cotizacion_empleador")
    if manual:
        try:
            fila = {"cuenta_individual": D(c.parse_monto(manual["cuenta_individual"])),
                    "seguro_social": D(c.parse_monto(manual["seguro_social"])),
                    "incluye_sis": manual["incluye_sis"] if isinstance(manual["incluye_sis"], bool)
                    else es_si(str(manual["incluye_sis"]), defecto=False)}
        except (KeyError, TypeError) as e:
            raise c.ErrorDatos("'cotizacion_empleador' en indicadores requiere cuenta_individual, "
                               "seguro_social e incluye_sis") from e
        adv.append("La cotización del empleador (Ley 21.735) se tomó del archivo de indicadores, "
                   "no de parametros/remuneraciones.json")
        fila["origen"] = "indicadores"
        return fila
    tramos = c.parametro(par, "cotizacion_empleador_ley_21735", adv)
    inicio = min(t["desde"] for t in tramos)
    if periodo < inicio:
        return {"cuenta_individual": D(0), "seguro_social": D(0), "incluye_sis": False, "origen": "anterior a la Ley 21.735"}

    def buscar(lista):
        for t in lista:
            if t["desde"] <= periodo and (t.get("hasta") is None or periodo <= t["hasta"]):
                return t
        return None

    t = buscar(tramos)
    if t is None:
        futuros = par["parametros"]["cotizacion_empleador_ley_21735_futuro"]["valor"] or []
        t = buscar(futuros)
        if t is None:
            raise c.ErrorDatos(f"[VERIFICAR: no hay tramo de la cotización del empleador (Ley 21.735) cargado para {periodo}; "
                               "confirme la tasa en spensiones.cl o Previred y agréguela a parametros/remuneraciones.json "
                               "o al bloque 'cotizacion_empleador' del archivo de indicadores]")
        c.parametro(par, "cotizacion_empleador_ley_21735_futuro", adv)
    return {"cuenta_individual": D(t["cuenta_individual"]), "seguro_social": D(t["seguro_social"]),
            "incluye_sis": bool(t["incluye_sis"]), "origen": f"tramo {t['desde']} a {t.get('hasta') or 'indefinido'}"}


# ---------------------------------------------------------------- cálculo
def impuesto_unico(base_tributable, utm, tramos: list) -> int:
    base = D(base_tributable)
    if base <= 0:
        return 0
    base_utm = base / D(utm)
    for t in tramos:
        if t["hasta"] is None or base_utm <= t["hasta"]:
            return max(0, c.pesos(base * t["factor"] - t["rebaja"] * D(utm)))
    return 0


def calcular_liquidacion(fila: dict, ind: dict, leg: dict, periodo: str, adv: list) -> dict:
    par = leg["_par"]
    obs: list[str] = []
    rut_txt = c.columna(fila, "rut", "rut_trabajador", "run")
    nombre = c.columna(fila, "nombre", "trabajador", "nombre_trabajador", obligatorio=False)
    quien = nombre or rut_txt
    rut_ok = c.validar_rut(rut_txt)
    if not rut_ok:
        obs.append("RUT inválido")
    rut = c.formatear_rut(rut_txt) if rut_ok else rut_txt

    def monto(*alias) -> Decimal:
        try:
            v = c.parse_monto(c.columna(fila, *alias, obligatorio=False))
        except c.ErrorDatos as e:
            raise c.ErrorDatos(f"{quien}: columna {alias[0]}: {e}") from e
        if v < 0:
            raise c.ErrorDatos(f"{quien}: la columna {alias[0]} no admite valores negativos")
        return v

    uf, utm, imm = ind["uf"], ind["utm"], ind["sueldo_minimo"]

    # --- haberes
    sueldo_base = monto("sueldo_base", "sueldo", "sueldo_base_mensual")
    if sueldo_base <= 0:
        raise c.ErrorDatos(f"{quien}: falta el sueldo base")
    dias_txt = c.columna(fila, "dias_trabajados", "dias", obligatorio=False)
    dias = c.parse_monto(dias_txt) if dias_txt != "" else None
    dias_mes = D(c.parametro(par, "dias_base_mes"))
    if dias is None:
        sueldo = c.pesos(sueldo_base)
        dias_inf = ""
    else:
        if dias != dias_mes:
            c.parametro(par, "dias_base_mes", adv)   # deja el aviso solo si hay prorrateo
        if not 0 <= dias <= dias_mes:
            raise c.ErrorDatos(f"{quien}: días trabajados fuera de rango (0 a {dias_mes}): {dias_txt}")
        sueldo = c.pesos(sueldo_base * dias / dias_mes)
        dias_inf = str(dias.normalize()) if dias != dias.to_integral() else str(int(dias))

    he_monto = monto("monto_horas_extra", "horas_extra_monto", "sobresueldo")
    he_cant = monto("horas_extra", "horas_extras", "cantidad_horas_extra")
    if he_monto > 0:
        horas_extra = c.pesos(he_monto)
    elif he_cant > 0:
        jornada = monto("jornada_semanal", "jornada", "horas_semanales")
        if jornada <= 0:
            raise c.ErrorDatos(f"{quien}: tiene horas extra pero falta 'jornada_semanal' (horas pactadas por semana)")
        recargo = D(c.parametro(par, "recargo_horas_extra", adv))
        # Dirección del Trabajo: sueldo / 30 x 28 / (jornada semanal x 4)
        valor_hora = (sueldo_base / leg["hora_dias_mes"] * leg["hora_dias_periodo"]
                      / (jornada * leg["hora_semanas"]))
        horas_extra = c.pesos(valor_hora * (1 + recargo) * he_cant)
    else:
        horas_extra = 0
    bonos = c.pesos(monto("bonos_imponibles", "bonos", "otros_imponibles", "comisiones"))

    modo_grat = c.normalizar(c.columna(fila, "gratificacion", "gratificacion_legal", obligatorio=False))
    base_grat = sueldo + horas_extra + bonos
    if modo_grat in ("", "no", "n", "0", "sin", "art47", "art_47", "anual"):
        gratificacion = 0
    elif modo_grat in ("art50", "art_50", "50", "si", "s", "mensual", "legal"):
        tope = leg["grat_tope_imm"] * imm / 12
        gratificacion = c.pesos(min(D(base_grat) * leg["grat_pct"], tope))
    else:
        try:
            gratificacion = c.pesos(c.parse_monto(c.columna(fila, "gratificacion", "gratificacion_legal")))
        except c.ErrorDatos as e:
            raise c.ErrorDatos(f"{quien}: 'gratificacion' debe ser art50, no o un monto") from e
        if gratificacion < 0:
            raise c.ErrorDatos(f"{quien}: gratificación negativa")
    imponible = sueldo + horas_extra + bonos + gratificacion

    colacion = c.pesos(monto("colacion", "asignacion_colacion"))
    movilizacion = c.pesos(monto("movilizacion", "asignacion_movilizacion"))
    otros_ni = c.pesos(monto("otros_no_imponibles", "viaticos", "no_imponibles"))
    no_imponible = colacion + movilizacion + otros_ni
    asig_fam = c.pesos(monto("asignacion_familiar"))
    total_haberes = imponible + no_imponible + asig_fam

    # --- bases con tope
    tope_afp = ind["tope_imponible_afp_uf"] * uf
    tope_afc = ind["tope_imponible_afc_uf"] * uf
    base_afp = min(D(imponible), tope_afp)
    base_afc = min(D(imponible), tope_afc)

    # --- contrato
    contrato_txt = c.columna(fila, "tipo_contrato", "contrato")
    contrato = CONTRATOS.get(c.normalizar(contrato_txt))
    if contrato is None:
        raise c.ErrorDatos(f"{quien}: tipo de contrato no reconocido ({contrato_txt!r}); use indefinido, plazo fijo u obra o faena")

    # --- AFP
    afp_txt = c.columna(fila, "afp", obligatorio=False)
    cotiza_afp = es_si(c.columna(fila, "cotiza_afp", obligatorio=False)) and clave_afp(afp_txt) not in ("", "no", "sin", "sinafp", "ninguna")
    if cotiza_afp:
        k = clave_afp(afp_txt)
        if k not in ind["tasas_afp"]:
            raise c.ErrorDatos(f"{quien}: la AFP {afp_txt!r} no tiene tasa en los indicadores del período "
                               f"(disponibles: {', '.join(sorted(ind['tasas_afp']))})")
        afp_nombre = k
        afp_trab = c.pesos(base_afp * ind["tasas_afp"][k])
    else:
        afp_nombre, afp_trab = "sin_afp", 0
        obs.append("No cotiza AFP")
        adv.append(f"[VERIFICAR: {quien} no cotiza en AFP; confirme en Previred si corresponde SIS y la cotización "
                   "del empleador de la Ley 21.735 (el script calculó la cotización del empleador y no calculó SIS)]")

    # --- salud
    salud_txt = c.columna(fila, "salud", "sistema_salud", "institucion_salud")
    salud_k = c.normalizar(salud_txt)
    if not salud_k:
        raise c.ErrorDatos(f"{quien}: falta el sistema de salud (Fonasa o nombre de la isapre)")
    siete = c.pesos(base_afp * leg["tasa_salud"])
    plan_uf = monto("plan_isapre_uf", "plan_uf", "plan_salud_uf")
    plan_pesos = monto("plan_isapre_pesos", "plan_pesos")
    if salud_k == "fonasa":
        salud_nombre, salud_adic = "fonasa", 0
        if plan_uf > 0 or plan_pesos > 0:
            obs.append("Plan de isapre informado con Fonasa: ignorado")
    else:
        salud_nombre = salud_k[7:] if salud_k.startswith("isapre_") else salud_k
        pactado = c.pesos(plan_uf * uf + plan_pesos)
        if pactado == 0:
            obs.append("Isapre sin plan informado: se cotiza el 7%")
        salud_adic = max(0, pactado - siete)

    # --- AFC
    con_afc = es_si(c.columna(fila, "afc", "seguro_cesantia", obligatorio=False))
    if con_afc:
        afc_trab = c.pesos(base_afc * leg["afc"][contrato]["trabajador"])
        afc_emp = c.pesos(base_afc * leg["afc"][contrato]["empleador"])
    else:
        afc_trab = afc_emp = 0
        obs.append("Sin seguro de cesantía")

    # --- APV
    apv = c.pesos(monto("apv", "ahorro_previsional_voluntario"))
    regimen = c.normalizar(c.columna(fila, "apv_regimen", "regimen_apv", obligatorio=False)) or "b"
    if regimen not in ("a", "b"):
        raise c.ErrorDatos(f"{quien}: régimen de APV debe ser A o B")
    apv_rebaja = 0
    if apv > 0 and regimen == "b":
        tope_apv = D(c.parametro(par, "apv_tope_mensual_uf", adv)) * uf
        apv_rebaja = c.pesos(min(D(apv), tope_apv))

    # --- impuesto único
    salud_total = siete + salud_adic
    if salud_adic > 0:
        tope_salud = D(c.parametro(par, "rebaja_salud_tope_proporcion", adv)) * tope_afp
        salud_rebaja = c.pesos(min(D(salud_total), tope_salud))
    else:
        salud_rebaja = siete
    base_trib = max(0, imponible - afp_trab - salud_rebaja - afc_trab - apv_rebaja)
    impuesto = impuesto_unico(base_trib, utm, leg["tramos"])

    # --- otros descuentos y líquido
    anticipos = c.pesos(monto("anticipos", "anticipo"))
    otros_desc = c.pesos(monto("otros_descuentos", "descuentos_varios"))
    total_desc = afp_trab + salud_total + afc_trab + apv + impuesto + anticipos + otros_desc
    liquido = total_haberes - total_desc
    if liquido < 0:
        obs.append("Líquido negativo")

    # --- aportes del empleador
    ce = leg["cot_empleador"]
    sis = 0
    if cotiza_afp and not ce["incluye_sis"]:
        if ind["tasa_sis"] is None:
            raise c.ErrorDatos("Falta 'tasa_sis' en los indicadores: en este período el SIS se paga aparte de la "
                               "cotización del empleador de la Ley 21.735")
        sis = c.pesos(base_afp * ind["tasa_sis"])
    mutual = c.pesos(base_afp * ind["tasa_mutual"])
    emp_ci = c.pesos(base_afp * ce["cuenta_individual"])
    emp_ss = c.pesos(base_afp * ce["seguro_social"])
    aportes = sis + afc_emp + mutual + emp_ci + emp_ss

    if dias in (None, dias_mes) and sueldo_base < imm:
        obs.append("Sueldo base inferior al ingreso mínimo informado (revisar jornada parcial o edad)")

    return {
        "periodo": periodo, "rut": rut, "nombre": nombre, "tipo_contrato": contrato,
        "afp": afp_nombre, "salud": salud_nombre, "dias_trabajados": dias_inf,
        "sueldo": sueldo, "horas_extra": horas_extra, "bonos_imponibles": bonos,
        "gratificacion": gratificacion, "total_imponible": imponible,
        "colacion": colacion, "movilizacion": movilizacion, "otros_no_imponibles": otros_ni,
        "total_no_imponible": no_imponible, "asignacion_familiar": asig_fam,
        "total_haberes": total_haberes,
        "base_afp_salud": c.pesos(base_afp), "base_afc": c.pesos(base_afc) if con_afc else 0,
        "afp_trabajador": afp_trab, "salud_7": siete, "salud_adicional": salud_adic,
        "afc_trabajador": afc_trab, "apv": apv, "base_tributable": base_trib,
        "impuesto_unico": impuesto, "anticipos": anticipos, "otros_descuentos": otros_desc,
        "total_descuentos": total_desc, "liquido": liquido,
        "sis": sis, "afc_empleador": afc_emp, "mutual": mutual,
        "empleador_cuenta_individual": emp_ci, "empleador_seguro_social": emp_ss,
        "total_aportes_empleador": aportes,
        "costo_empleador": imponible + no_imponible + aportes,
        "observaciones": "; ".join(obs), "_rut_ok": rut_ok,
    }


# ---------------------------------------------------------------- agregados
def suma(liqs: list, campo: str) -> int:
    return sum(l[campo] for l in liqs)


def resumen_nomina(liqs: list) -> list[dict]:
    conceptos = [
        ("Trabajadores", len(liqs)),
        ("Sueldos", suma(liqs, "sueldo")), ("Horas extra", suma(liqs, "horas_extra")),
        ("Bonos imponibles", suma(liqs, "bonos_imponibles")), ("Gratificación", suma(liqs, "gratificacion")),
        ("Total imponible", suma(liqs, "total_imponible")),
        ("Total no imponible", suma(liqs, "total_no_imponible")),
        ("Asignación familiar", suma(liqs, "asignacion_familiar")),
        ("Total haberes", suma(liqs, "total_haberes")),
        ("AFP trabajador", suma(liqs, "afp_trabajador")),
        ("Salud 7%", suma(liqs, "salud_7")), ("Salud adicional isapre", suma(liqs, "salud_adicional")),
        ("AFC trabajador", suma(liqs, "afc_trabajador")), ("APV", suma(liqs, "apv")),
        ("Impuesto único", suma(liqs, "impuesto_unico")),
        ("Anticipos", suma(liqs, "anticipos")), ("Otros descuentos", suma(liqs, "otros_descuentos")),
        ("Total descuentos", suma(liqs, "total_descuentos")),
        ("Líquido a pagar", suma(liqs, "liquido")),
        ("SIS", suma(liqs, "sis")), ("AFC empleador", suma(liqs, "afc_empleador")),
        ("Mutual o ISL", suma(liqs, "mutual")),
        ("Cotización empleador cuenta individual (Ley 21.735)", suma(liqs, "empleador_cuenta_individual")),
        ("Cotización empleador Seguro Social (Ley 21.735)", suma(liqs, "empleador_seguro_social")),
        ("Total aportes empleador", suma(liqs, "total_aportes_empleador")),
        ("Costo empleador", suma(liqs, "costo_empleador")),
    ]
    return [{"concepto": k, "monto": v} for k, v in conceptos]


def nombres_cuentas(ruta_plan) -> dict:
    ruta = Path(ruta_plan) if ruta_plan else c.RAIZ_SKILL / "assets" / "plan_de_cuentas.csv"
    if not ruta.exists():
        raise c.ErrorDatos(f"No existe el plan de cuentas {ruta}")
    return {f["codigo"]: f.get("nombre", "") for f in c.leer_csv(ruta) if f.get("codigo")}


def asiento_centralizacion(liqs: list, periodo: str, plan: dict, cuentas: dict) -> list[dict]:
    a, m = c.parse_periodo(periodo)
    fecha = f"{a:04d}-{m:02d}-{calendar.monthrange(a, m)[1]:02d}"
    comp = f"REM-{periodo}"
    cot_trab = sum(suma(liqs, k) for k in ("afp_trabajador", "salud_7", "salud_adicional", "afc_trabajador", "apv"))
    aportes = suma(liqs, "total_aportes_empleador")
    lineas = [
        ("gasto_remuneraciones", "Haberes imponibles y no imponibles del mes",
         suma(liqs, "total_imponible") + suma(liqs, "total_no_imponible"), 0),
        ("gasto_leyes_sociales", "Aportes del empleador (SIS, AFC, mutual, Ley 21.735)", aportes, 0),
        ("cotizaciones_por_pagar", "Asignación familiar pagada, a compensar en Previred",
         suma(liqs, "asignacion_familiar"), 0),
        ("cotizaciones_por_pagar", "Cotizaciones del trabajador y aportes del empleador", 0, cot_trab + aportes),
        ("impuesto_unico", "Impuesto único de segunda categoría retenido", 0, suma(liqs, "impuesto_unico")),
        ("anticipos", "Anticipos de remuneraciones descontados", 0, suma(liqs, "anticipos")),
        ("otros_descuentos", "Otros descuentos por cuenta de terceros", 0, suma(liqs, "otros_descuentos")),
        ("remuneraciones_por_pagar", "Líquido a pagar a trabajadores", 0, suma(liqs, "liquido")),
    ]
    filas = []
    for clave, glosa, debe, haber in lineas:
        if debe == 0 and haber == 0:
            continue
        cod = cuentas[clave]
        if cod not in plan:
            raise c.ErrorDatos(f"La cuenta {cod} ({clave}) no existe en el plan de cuentas entregado")
        filas.append({"fecha": fecha, "comprobante": comp, "cuenta": cod,
                      "glosa": f"{glosa} {periodo}", "debe": debe, "haber": haber,
                      "nombre_cuenta": plan[cod]})
    return filas


def cuadro_control(liqs: list, leg: dict, adv: list) -> list[dict]:
    cod = c.parametro(leg["_par"], "codigos_lre", adv)
    cod_f29 = c.parametro(leg["_par"], "codigo_f29_impuesto_unico", adv)
    filas = []

    def agregar(contra, destino, concepto, monto, referencia=""):
        if monto:
            filas.append({"contrastar_con": contra, "destino": destino, "concepto": concepto,
                          "monto": monto, "referencia": referencia})

    for afp in sorted({l["afp"] for l in liqs if l["afp"] != "sin_afp"}):
        grupo = [l for l in liqs if l["afp"] == afp]
        agregar("Previred", f"AFP {afp}", "Cotización obligatoria y comisión (trabajador)", suma(grupo, "afp_trabajador"))
        agregar("Previred", f"AFP {afp}", "SIS (empleador)", suma(grupo, "sis"))
        agregar("Previred", f"AFP {afp}", "Cotización empleador a cuenta individual (Ley 21.735)",
                suma(grupo, "empleador_cuenta_individual"))
    sin = [l for l in liqs if l["afp"] == "sin_afp"]
    agregar("Previred", "Sin AFP", "Cotización empleador a cuenta individual (Ley 21.735) [VERIFICAR destino]",
            suma(sin, "empleador_cuenta_individual"))
    agregar("Previred", "Seguro Social (FAPP)", "Cotización empleador Ley 21.735" +
            (" (incluye SIS)" if leg["cot_empleador"]["incluye_sis"] else ""), suma(liqs, "empleador_seguro_social"))
    for salud in sorted({l["salud"] for l in liqs}):
        grupo = [l for l in liqs if l["salud"] == salud]
        destino = "Fonasa" if salud == "fonasa" else f"Isapre {salud}"
        agregar("Previred", destino, "Cotización de salud 7%", suma(grupo, "salud_7"))
        agregar("Previred", destino, "Adicional pactado", suma(grupo, "salud_adicional"))
    agregar("Previred", "AFC", "Seguro de cesantía trabajador", suma(liqs, "afc_trabajador"))
    agregar("Previred", "AFC", "Seguro de cesantía empleador", suma(liqs, "afc_empleador"))
    agregar("Previred", "Mutual o ISL", "Seguro Ley 16.744 (tasa del empleador)", suma(liqs, "mutual"))
    agregar("Previred", "APV", "Ahorro previsional voluntario", suma(liqs, "apv"))
    bruto = sum(f["monto"] for f in filas)
    asig = suma(liqs, "asignacion_familiar")
    agregar("Previred", "Asignación familiar", "A compensar (resta del pago)", -asig)
    filas.append({"contrastar_con": "Previred", "destino": "TOTAL", "concepto": "Total a pagar en Previred",
                  "monto": bruto - asig, "referencia": ""})
    filas.append({"contrastar_con": "F29", "destino": "SII", "concepto": "Impuesto único de segunda categoría",
                  "monto": suma(liqs, "impuesto_unico"), "referencia": f"F29 código {cod_f29}"})
    lre = [
        ("Total haberes", suma(liqs, "total_haberes"), "total_haberes"),
        ("Total descuentos", suma(liqs, "total_descuentos"), "total_descuentos"),
        ("Líquido", suma(liqs, "liquido"), "liquido"),
        ("Total aportes empleador", suma(liqs, "total_aportes_empleador"), "total_aportes_empleador"),
        ("Cotización AFP trabajador", suma(liqs, "afp_trabajador"), "cotizacion_afp"),
        ("Salud 7%", suma(liqs, "salud_7"), "salud_7"),
        ("Salud adicional", suma(liqs, "salud_adicional"), "salud_adicional"),
        ("AFC trabajador", suma(liqs, "afc_trabajador"), "afc_trabajador"),
        ("Impuesto único", suma(liqs, "impuesto_unico"), "impuesto_unico"),
        ("AFC empleador", suma(liqs, "afc_empleador"), "afc_empleador"),
        ("Mutual o ISL", suma(liqs, "mutual"), "mutual"),
        ("SIS + Seguro Social + cuenta individual empleador",
         suma(liqs, "sis") + suma(liqs, "empleador_seguro_social") + suma(liqs, "empleador_cuenta_individual"),
         "sis_y_seguro_social"),
    ]
    for concepto, monto, clave in lre:
        filas.append({"contrastar_con": "LRE", "destino": "Mi DT", "concepto": concepto, "monto": monto,
                      "referencia": f"LRE código {cod[clave]} (referencial)"})
    return filas, bruto - asig


# ---------------------------------------------------------------- proceso
def procesar(ruta_trabajadores, ruta_indicadores, periodo_txt, salida=None, plan=None,
             parametros_dir=None) -> dict:
    a, m = c.parse_periodo(periodo_txt)
    periodo = f"{a:04d}-{m:02d}"
    adv: list[str] = []
    ind = cargar_indicadores(ruta_indicadores, periodo)
    leg = cargar_legales(periodo, ind, adv, parametros_dir)
    filas = c.leer_csv(ruta_trabajadores)
    if not filas:
        raise c.ErrorDatos("El archivo de trabajadores no tiene filas")
    liqs = [calcular_liquidacion(f, ind, leg, periodo, adv) for f in filas]

    partidas = []
    vistos = set()
    for l in liqs:
        if not l["_rut_ok"]:
            partidas.append(f"RUT inválido: {l['rut']} ({l['nombre']})")
        elif l["rut"] in vistos:
            partidas.append(f"RUT repetido en la nómina: {l['rut']}")
        vistos.add(l["rut"])
        if l["liquido"] < 0:
            partidas.append(f"Líquido negativo: {l['rut']} ({l['nombre']}) {c.fmt_clp(l['liquido'])}")

    plan_nombres = nombres_cuentas(plan)
    asiento = asiento_centralizacion(liqs, periodo, plan_nombres, CUENTAS)
    control, total_previred = cuadro_control(liqs, leg, adv)
    debe, haber = sum(f["debe"] for f in asiento), sum(f["haber"] for f in asiento)
    cuadratura = {
        "asiento_debe": debe, "asiento_haber": haber, "asiento_cuadra": debe == haber,
        "haberes_menos_descuentos_igual_liquido":
            suma(liqs, "total_haberes") - suma(liqs, "total_descuentos") == suma(liqs, "liquido"),
        "costo_empleador_cuadra":
            suma(liqs, "costo_empleador") == suma(liqs, "total_imponible") + suma(liqs, "total_no_imponible")
            + suma(liqs, "total_aportes_empleador"),
    }
    cod_cot = CUENTAS["cotizaciones_por_pagar"]
    saldo_cot = sum(f["haber"] - f["debe"] for f in asiento if f["cuenta"] == cod_cot)
    otras = {v for k, v in CUENTAS.items() if k != "cotizaciones_por_pagar"}
    if cod_cot not in otras:   # si el cliente no fusionó cuentas, el pasivo debe igualar el pago a Previred
        cuadratura["previred_igual_cotizaciones_por_pagar"] = saldo_cot == total_previred
    cuadratura["previred_igual_suma_de_instituciones"] = total_previred == sum(
        f["monto"] for f in control if f["contrastar_con"] == "Previred" and f["destino"] != "TOTAL")
    cuadratura["liquidaciones_cuadran_una_a_una"] = all(
        l["total_haberes"] - l["total_descuentos"] == l["liquido"]
        and l["total_imponible"] == l["sueldo"] + l["horas_extra"] + l["bonos_imponibles"] + l["gratificacion"]
        for l in liqs)
    cuadra = all(v for k, v in cuadratura.items() if isinstance(v, bool))
    if not cuadra:
        partidas.append("Descuadre interno: revise el bloque 'cuadratura'")

    archivos = []
    if salida:
        d = Path(salida)
        archivos = [
            str(c.escribir_csv(d / "liquidaciones.csv", liqs, CAMPOS_LIQUIDACION)),
            str(c.escribir_csv(d / "resumen_nomina.csv", resumen_nomina(liqs))),
            str(c.escribir_csv(d / "asiento_remuneraciones.csv", asiento,
                               ["fecha", "comprobante", "cuenta", "glosa", "debe", "haber", "nombre_cuenta"])),
            str(c.escribir_csv(d / "control_previred_lre.csv", control)),
        ]
    ce = leg["cot_empleador"]
    return {
        "ok": not partidas,
        "script": "remuneraciones",
        "periodo": periodo,
        "indicadores": {"fuente": ind["fuente"], "uf": str(ind["uf"]), "utm": str(ind["utm"]),
                        "sueldo_minimo": str(ind["sueldo_minimo"]),
                        "tope_afp_salud_pesos": c.pesos(ind["tope_imponible_afp_uf"] * ind["uf"]),
                        "tope_afc_pesos": c.pesos(ind["tope_imponible_afc_uf"] * ind["uf"])},
        "cotizacion_empleador_ley_21735": {"cuenta_individual": str(ce["cuenta_individual"]),
                                           "seguro_social": str(ce["seguro_social"]),
                                           "incluye_sis": ce["incluye_sis"], "origen": ce["origen"]},
        "trabajadores": len(liqs),
        "totales": {r["concepto"]: r["monto"] for r in resumen_nomina(liqs)[1:]},
        "total_a_pagar_previred": total_previred,
        "impuesto_unico_f29": suma(liqs, "impuesto_unico"),
        "cuadratura": cuadratura,
        "partidas_sin_resolver": partidas,
        "advertencias": adv,
        "archivos": archivos,
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="Calcula las liquidaciones del mes, el resumen de nómina, el asiento de centralización "
                    "y el cuadro de control contra Previred, el LRE y el F29. No declara ni paga nada.")
    ap.add_argument("--trabajadores", required=True, help="CSV con una fila por trabajador")
    ap.add_argument("--indicadores", required=True,
                    help="JSON con los indicadores del período (UF, UTM, ingreso mínimo, topes, tasas AFP, SIS, mutual)")
    ap.add_argument("--periodo", required=True, help="Período de las remuneraciones, AAAA-MM")
    ap.add_argument("--salida", required=True, help="Carpeta donde se escriben los CSV y resultado.json")
    ap.add_argument("--plan", help="Plan de cuentas del cliente (codigo;nombre;tipo;naturaleza)")
    ap.add_argument("--cuentas", help="JSON que sustituye códigos de cuenta, p. ej. "
                                      '\'{"gasto_remuneraciones": "5202001"}\'. Claves: ' + ", ".join(CUENTAS))
    ap.add_argument("--parametros-dir", help="Carpeta alternativa de parámetros (por defecto parametros/)")
    args = ap.parse_args(argv)
    if args.cuentas:
        try:
            nuevas = json.loads(args.cuentas)
        except json.JSONDecodeError as e:
            raise c.ErrorDatos(f"--cuentas no es JSON válido: {e}") from e
        desconocidas = set(nuevas) - set(CUENTAS)
        if desconocidas:
            raise c.ErrorDatos(f"Claves de cuenta desconocidas: {', '.join(sorted(desconocidas))}")
        CUENTAS.update({k: str(v) for k, v in nuevas.items()})
    resultado = procesar(args.trabajadores, args.indicadores, args.periodo, args.salida, args.plan,
                         args.parametros_dir)
    return c.emitir(resultado, args.salida)


if __name__ == "__main__":
    c.ejecutar(main)
