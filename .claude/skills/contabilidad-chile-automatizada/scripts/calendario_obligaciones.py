#!/usr/bin/env python3
"""Calendario de obligaciones tributarias, previsionales y laborales de una cartera.

Lee la cartera de clientes (CSV) y las reglas de parametros/calendario.json, y genera:
  - calendario.csv   un vencimiento por cliente y obligación
  - calendario.ics   importable en Google Calendar / Outlook, con alarma previa
  - proximos.csv     vencimientos de los próximos N días
  - resultado.json   resumen, advertencias y faltantes [VERIFICAR]

Ningún día de vencimiento está en este código: todos salen de parametros/calendario.json.
Las fechas que el SII fija cada año por resolución (declaraciones juradas, Operación
Renta) solo se incluyen si están cargadas para ese año; si faltan, se informa un
[VERIFICAR] por cada una y el proceso termina con código 1 (calendario incompleto).

Columnas del CSV de clientes (encabezados tolerantes a tildes y mayúsculas):
  rut; razon_social; regimen                      obligatorias
  tiene_trabajadores; paga_honorarios; declara_iva; facturador_electronico;
  hace_retiros; declara_f29                       si/no (vacío = no)
  pago_electronico_previred                       si/no (vacío = si)
  propietarios                                    personas_naturales | con_personas_juridicas
                                                  (vacío = personas_naturales)
  regimen: 14A, 14D3, 14D8, PRESUNTA, SEGUNDA u OTRO (acepta alias, ver calendario.json)

Uso:
  python3 calendario_obligaciones.py --clientes clientes.csv --desde 2027-01-01 \
      --hasta 2027-04-30 --feriados feriados.csv --aviso-dias 3 --proximos 15 --salida out/
"""
from __future__ import annotations

import argparse
import calendar
import hashlib
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import comunes as c

CAMPOS_CSV = ["fecha", "cliente", "rut", "obligación", "organismo", "norma",
              "estado_verificación", "período", "fecha_nominal", "corrida", "id_obligación", "nota"]
BOOLEANOS = {"tiene_trabajadores": "no", "paga_honorarios": "no", "declara_iva": "no",
             "facturador_electronico": "no", "hace_retiros": "no", "declara_f29": "no",
             "pago_electronico_previred": "si"}
VALORES_SI = {"si", "s", "1", "x", "true", "verdadero", "yes", "y"}
VALORES_NO = {"no", "n", "0", "", "false", "falso"}
PROPIETARIOS = {"personas_naturales": {"", "personas_naturales", "pn", "naturales", "persona_natural"},
                "con_personas_juridicas": {"con_personas_juridicas", "pj", "juridicas", "mixto",
                                           "personas_juridicas", "persona_juridica"}}


# ---------------------------------------------------------------- insumos
def leer_feriados(ruta) -> set[date]:
    """CSV con columna 'fecha' (y opcionalmente 'nombre')."""
    feriados = set()
    for i, fila in enumerate(c.leer_csv(ruta), start=2):
        valor = c.columna(fila, "fecha", "dia", "feriado")
        try:
            feriados.add(c.parse_fecha(valor))
        except c.ErrorDatos as e:
            raise c.ErrorDatos(f"Feriados, fila {i}: {e}") from e
    return feriados


def _booleano(valor: str, defecto: str, donde: str) -> str:
    v = c.normalizar(valor)
    if v == "":
        return defecto
    if v in VALORES_SI:
        return "si"
    if v in VALORES_NO:
        return "no"
    raise c.ErrorDatos(f"{donde}: se esperaba si/no y viene {valor!r}")


def leer_clientes(ruta, regimenes: dict, advertencias: list) -> list[dict]:
    alias = {}
    for codigo, nombres in regimenes.items():
        alias[c.normalizar(codigo)] = codigo
        for n in nombres:
            alias[c.normalizar(n)] = codigo
    filas = c.leer_csv(ruta)
    if not filas:
        raise c.ErrorDatos(f"El archivo de clientes {ruta} no tiene filas")
    ausentes = [k for k in list(BOOLEANOS) + ["propietarios"] if k not in filas[0]]
    if ausentes:
        advertencias.append("Columnas ausentes en clientes, se usó el valor por defecto: "
                            + ", ".join(f"{k}={BOOLEANOS.get(k, 'personas_naturales')}" for k in ausentes))
    clientes, vistos = [], set()
    for i, fila in enumerate(filas, start=2):
        rut = c.columna(fila, "rut", "rut_cliente", "rut_empresa")
        if not c.validar_rut(rut):
            raise c.ErrorDatos(f"Clientes, fila {i}: RUT inválido {rut!r}")
        rut = c.formatear_rut(rut)
        if rut in vistos:
            raise c.ErrorDatos(f"Clientes, fila {i}: RUT repetido {rut}")
        vistos.add(rut)
        nombre = c.columna(fila, "razon_social", "nombre", "cliente")
        if not nombre:
            raise c.ErrorDatos(f"Clientes, fila {i}: falta la razón social")
        reg = c.normalizar(c.columna(fila, "regimen", "regimen_tributario"))
        if reg not in alias:
            raise c.ErrorDatos(f"Clientes, fila {i}: régimen no reconocido {fila.get('regimen')!r}. "
                               f"Use uno de: {', '.join(regimenes)}")
        cli = {"rut": rut, "razon_social": nombre, "regimen": alias[reg]}
        for campo, defecto in BOOLEANOS.items():
            cli[campo] = _booleano(fila.get(campo, ""), defecto, f"Clientes, fila {i}, columna {campo}")
        prop = c.normalizar(fila.get("propietarios", ""))
        for codigo, validos in PROPIETARIOS.items():
            if prop in validos:
                cli["propietarios"] = codigo
                break
        else:
            raise c.ErrorDatos(f"Clientes, fila {i}: 'propietarios' debe ser personas_naturales o "
                               f"con_personas_juridicas y viene {fila.get('propietarios')!r}")
        clientes.append(cli)
    return clientes


# ---------------------------------------------------------------- reglas
def cumple(cliente: dict, condicion: dict | None) -> bool:
    """'todas' = todas las cláusulas (Y); 'alguna' = al menos una (O). Vacío = aplica siempre."""
    condicion = condicion or {}

    def ok(cl):
        return str(cliente.get(cl["campo"], "")) in [str(v) for v in cl["en"]]

    if not all(ok(cl) for cl in condicion.get("todas", [])):
        return False
    alguna = condicion.get("alguna", [])
    return not alguna or any(ok(cl) for cl in alguna)


def es_inhabil(d: date, feriados: set[date], extra_mm_dd=()) -> bool:
    """Sábado, domingo, feriado del archivo o día fijo 'MM-DD' declarado inhábil en calendario.json."""
    return d.weekday() >= 5 or d in feriados or f"{d:%m-%d}" in extra_mm_dd


def correr(d: date, feriados: set[date], modo: str, extra_mm_dd=()) -> date:
    """'habil_siguiente': sábado, domingo, feriado o día de 'extra_mm_dd' pasan al día hábil siguiente."""
    if modo == "ninguno":
        return d
    if modo != "habil_siguiente":
        raise c.ErrorDatos(f"Modo de corrimiento desconocido en calendario.json: {modo!r}")
    while es_inhabil(d, feriados, extra_mm_dd):
        d += timedelta(days=1)
    return d


CAMPOS_CLIENTE = set(BOOLEANOS) | {"regimen", "propietarios", "rut", "razon_social"}
CLAVES_REGLA = ("id", "nombre", "organismo", "norma", "periodicidad")


def validar_reglas(datos: dict) -> None:
    """Detecta errores de edición de calendario.json antes de calcular (salida 2, no un calendario mudo)."""
    ids = Counter()
    for n, regla in enumerate(datos.get("obligaciones", []), start=1):
        faltan = [k for k in CLAVES_REGLA if not regla.get(k)]
        if faltan:
            raise c.ErrorDatos(f"calendario.json, obligación N° {n} ({regla.get('id', 'sin id')}): "
                               f"faltan las claves {', '.join(faltan)}")
        ids[regla["id"]] += 1
        cond = regla.get("condicion") or {}
        for cl in cond.get("todas", []) + cond.get("alguna", []):
            if cl.get("campo") not in CAMPOS_CLIENTE or not isinstance(cl.get("en"), list):
                raise c.ErrorDatos(f"calendario.json, obligación {regla['id']}: cláusula inválida {cl!r}; "
                                   f"'campo' debe ser uno de {', '.join(sorted(CAMPOS_CLIENTE))} y 'en' una lista")
        if regla["periodicidad"] == "mensual" and not regla.get("parametro_dia"):
            raise c.ErrorDatos(f"calendario.json, obligación {regla['id']}: falta 'parametro_dia'")
    repetidos = [i for i, k in ids.items() if k > 1]
    if repetidos:
        raise c.ErrorDatos(f"calendario.json: id de obligación repetido: {', '.join(repetidos)}")


def _valor_param(datos: dict, nombre: str, advertencias: list):
    """Como comunes.parametro(), pero devuelve None (sin detenerse) si el valor es null."""
    p = datos["parametros"].get(nombre)
    if p is None:
        raise c.ErrorDatos(f"calendario.json referencia un parámetro inexistente: {nombre}")
    if p["valor"] is None:
        return None, p
    return c.parametro(datos, nombre, advertencias), p


def _estado(regla: dict, p: dict) -> str:
    ambos = regla.get("estado") == "verificado" and p.get("estado") == "verificado"
    return "verificado" if ambos else "por_verificar"


def _meses(desde: date, hasta: date):
    """Meses (año, mes) desde el anterior a 'desde' hasta el de 'hasta'."""
    a, m = (desde.year, desde.month - 1) if desde.month > 1 else (desde.year - 1, 12)
    while (a, m) <= (hasta.year, hasta.month):
        yield a, m
        a, m = (a, m + 1) if m < 12 else (a + 1, 1)


def _en_ventana(regla: dict, anio: int, desde: date, hasta: date) -> bool:
    v = regla.get("ventana_busqueda")
    if not v:
        return True
    ini = date(anio, int(v["desde"][:2]), int(v["desde"][3:]))
    fin = date(anio, int(v["hasta"][:2]), int(v["hasta"][3:]))
    return ini <= hasta and fin >= desde


def generar(datos: dict, clientes: list[dict], desde: date, hasta: date,
            feriados: set[date], advertencias: list) -> tuple[list[dict], list[str]]:
    """Devuelve (eventos, faltantes). Cada faltante es un texto '[VERIFICAR: ...]'."""
    eventos, faltantes = [], []
    validar_reglas(datos)
    extra_org = (datos.get("corrimiento") or {}).get("inhabiles_mm_dd_por_organismo", {})
    for regla in datos.get("obligaciones", []):
        afectos = [cl for cl in clientes if cumple(cl, regla.get("condicion"))]
        if not afectos:
            continue
        fechas = []  # (fecha_nominal, período, parámetro)
        if regla["periodicidad"] == "mensual":
            dia, p = _valor_param(datos, regla["parametro_dia"], advertencias)
            if dia is None:
                faltantes.append(f"[VERIFICAR: falta el día de vencimiento de '{regla['nombre']}' "
                                 f"(parámetro {regla['parametro_dia']}); fuente: {p.get('norma')}]")
                continue
            if isinstance(dia, bool) or not isinstance(dia, int) or not 1 <= dia <= 31:
                raise c.ErrorDatos(f"calendario.json: el parámetro {regla['parametro_dia']} debe ser un día "
                                   f"entero entre 1 y 31 y viene {dia!r}")
            for a, m in _meses(desde, hasta):
                # Un día que el mes no tiene (30 en febrero) se lleva al último día del mes.
                nominal = date(a, m, min(dia, calendar.monthrange(a, m)[1]))
                pa, pm = (a, m - 1) if m > 1 else (a - 1, 12)
                fechas.append((nominal, f"{pa}-{pm:02d}", p))
        elif regla["periodicidad"] == "anual":
            # Se mira también el año anterior: una fecha de fines de diciembre puede correrse a enero.
            for anio in range(desde.year - 1, hasta.year + 1):
                nombre_p = regla.get("fechas_por_anio", {}).get(str(anio))
                if nombre_p is None and anio < desde.year:
                    continue
                valor, p = (None, {}) if nombre_p is None else _valor_param(datos, nombre_p, advertencias)
                if valor is None:
                    if anio >= desde.year and _en_ventana(regla, anio, desde, hasta):
                        fuente = p.get("norma") or regla.get("norma", "fuente oficial")
                        faltantes.append(
                            f"[VERIFICAR: no está cargada la fecha {anio} de '{regla['nombre']}' "
                            f"({len(afectos)} cliente(s) afecto(s)); cargarla en parametros/calendario.json "
                            f"desde: {fuente}]")
                    continue
                try:
                    nominal = c.parse_fecha(valor)
                except c.ErrorDatos as e:
                    raise c.ErrorDatos(f"calendario.json, parámetro {nombre_p}: {e}") from e
                if nominal.year != anio:
                    raise c.ErrorDatos(f"calendario.json: la obligación {regla['id']} enlaza el año {anio} con "
                                       f"{nombre_p} = {nominal.isoformat()}, que es de otro año")
                fechas.append((nominal, f"AT {anio}", p))
        else:
            raise c.ErrorDatos(f"Periodicidad desconocida en calendario.json: {regla['periodicidad']!r}")
        for nominal, periodo, p in fechas:
            efectiva = correr(nominal, feriados, regla.get("corrimiento", "habil_siguiente"),
                              tuple(extra_org.get(regla["organismo"], ())))
            if not desde <= efectiva <= hasta:
                continue
            for cl in afectos:
                eventos.append({
                    "fecha": efectiva.isoformat(), "cliente": cl["razon_social"], "rut": cl["rut"],
                    "obligación": regla["nombre"], "organismo": regla["organismo"],
                    "norma": regla["norma"], "estado_verificación": _estado(regla, p),
                    "período": periodo, "fecha_nominal": nominal.isoformat(),
                    "corrida": "si" if efectiva != nominal else "no",
                    "id_obligación": regla["id"], "nota": regla.get("nota", ""),
                })
    eventos.sort(key=lambda e: (e["fecha"], e["id_obligación"], e["cliente"]))
    return eventos, faltantes


# ---------------------------------------------------------------- iCalendar (RFC 5545)
def _esc(texto: str) -> str:
    return (str(texto).replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
            .replace("\r\n", "\\n").replace("\n", "\\n"))


def _plegar(linea: str) -> str:
    """Líneas de máximo 75 octetos; las continuaciones empiezan con un espacio."""
    trozos, actual, largo = [], "", 0
    for ch in linea:
        n = len(ch.encode("utf-8"))
        if largo + n > (75 if not trozos else 74):
            trozos.append(actual)
            actual, largo = "", 0
        actual += ch
        largo += n
    trozos.append(actual)
    return "\r\n ".join(trozos)


def agrupar(eventos: list[dict]) -> list[dict]:
    """Un evento por (fecha, obligación, período) con la lista de clientes."""
    grupos: dict[tuple, dict] = {}
    for e in eventos:
        k = (e["fecha"], e["id_obligación"], e["período"])
        g = grupos.setdefault(k, {**e, "clientes": []})
        g["clientes"].append(f"{e['cliente']} ({e['rut']})")
    return list(grupos.values())


def construir_ics(eventos: list[dict], aviso_dias: int, modo: str, sello: str | None = None) -> tuple[str, int]:
    sello = sello or datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    items = agrupar(eventos) if modo == "agrupado" else [{**e, "clientes": [f"{e['cliente']} ({e['rut']})"]}
                                                         for e in eventos]
    lineas = ["BEGIN:VCALENDAR", "VERSION:2.0",
              "PRODID:-//contabilidad-chile-automatizada//calendario_obligaciones//ES",
              "CALSCALE:GREGORIAN", "METHOD:PUBLISH", "X-WR-CALNAME:Obligaciones cartera contable"]
    for it in items:
        d = date.fromisoformat(it["fecha"])
        marca = "" if it["estado_verificación"] == "verificado" else "[VERIFICAR] "
        if modo == "agrupado":
            titulo = f"{marca}{it['obligación']} · {it['período']} ({len(it['clientes'])} cliente(s))"
            clave = f"{it['id_obligación']}|{it['período']}|{it['fecha']}"
        else:
            titulo = f"{marca}{it['obligación']} · {it['cliente']} · {it['período']}"
            clave = f"{it['id_obligación']}|{it['período']}|{it['rut']}"
        desc = [f"Organismo: {it['organismo']}", f"Norma: {it['norma']}", f"Período: {it['período']}",
                f"Estado de verificación del plazo: {it['estado_verificación']}"]
        if it["corrida"] == "si":
            desc.append(f"Fecha nominal {it['fecha_nominal']}, corrida por día inhábil.")
        if it["nota"]:
            desc.append(f"Nota: {it['nota']}")
        desc.append("Clientes: " + "; ".join(it["clientes"]))
        uid = hashlib.sha1(clave.encode("utf-8")).hexdigest()[:24]
        lineas += ["BEGIN:VEVENT", f"UID:{uid}@contabilidad-chile-automatizada", f"DTSTAMP:{sello}",
                   f"DTSTART;VALUE=DATE:{d:%Y%m%d}", f"DTEND;VALUE=DATE:{d + timedelta(days=1):%Y%m%d}",
                   f"SUMMARY:{_esc(titulo)}", f"DESCRIPTION:{_esc(chr(10).join(desc))}",
                   f"CATEGORIES:{_esc(it['organismo'])}", "TRANSP:TRANSPARENT"]
        if aviso_dias > 0:
            lineas += ["BEGIN:VALARM", "ACTION:DISPLAY", f"DESCRIPTION:{_esc('Vence: ' + titulo)}",
                       f"TRIGGER:-P{aviso_dias}D", "END:VALARM"]
        lineas.append("END:VEVENT")
    lineas.append("END:VCALENDAR")
    return "\r\n".join(_plegar(l) for l in lineas) + "\r\n", len(items)


# ---------------------------------------------------------------- resumen
def resumen_proximos(eventos: list[dict], hoy: date, dias: int) -> list[dict]:
    limite = hoy + timedelta(days=dias)
    salida = []
    for g in agrupar([e for e in eventos if hoy <= date.fromisoformat(e["fecha"]) <= limite]):
        salida.append({"fecha": g["fecha"],
                       "días_restantes": (date.fromisoformat(g["fecha"]) - hoy).days,
                       "obligación": g["obligación"], "período": g["período"],
                       "organismo": g["organismo"], "estado_verificación": g["estado_verificación"],
                       "n_clientes": len(g["clientes"]), "clientes": "; ".join(g["clientes"])})
    return salida


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--clientes", required=True, help="CSV de la cartera (ver columnas arriba)")
    ap.add_argument("--desde", required=True, help="primera fecha de vencimiento a incluir (AAAA-MM-DD)")
    ap.add_argument("--hasta", required=True, help="última fecha de vencimiento a incluir (AAAA-MM-DD)")
    ap.add_argument("--feriados", help="CSV con columna 'fecha' de los feriados del rango (opcional)")
    ap.add_argument("--aviso-dias", type=int, default=3, help="días de anticipación de la alarma del .ics (0 = sin alarma)")
    ap.add_argument("--proximos", type=int, default=15, help="días hacia adelante del resumen de vencimientos")
    ap.add_argument("--hoy", help="fecha de referencia del resumen (por defecto, la fecha del sistema)")
    ap.add_argument("--ics", choices=("agrupado", "por_cliente"), default="agrupado",
                    help="un evento por obligación y fecha con la lista de clientes, o uno por cliente")
    ap.add_argument("--parametros", help="carpeta alternativa de parámetros (por defecto, la del skill)")
    ap.add_argument("--salida", required=True, help="carpeta de salida")
    args = ap.parse_args(argv)

    desde, hasta = c.parse_fecha(args.desde), c.parse_fecha(args.hasta)
    if hasta < desde:
        raise c.ErrorDatos("--hasta es anterior a --desde")
    if args.aviso_dias < 0 or args.proximos < 0:
        raise c.ErrorDatos("--aviso-dias y --proximos no pueden ser negativos")
    hoy = c.parse_fecha(args.hoy) if args.hoy else date.today()

    for etiqueta, ruta in (("--clientes", args.clientes), ("--feriados", args.feriados)):
        if ruta and not Path(ruta).is_file():
            raise c.ErrorDatos(f"No existe el archivo indicado en {etiqueta}: {ruta}")

    advertencias: list[str] = []
    try:
        datos = c.cargar_parametros("calendario", args.parametros)
    except ValueError as e:   # JSON mal formado tras una edición manual
        raise c.ErrorDatos(f"parametros/calendario.json no es un JSON válido: {e}") from e
    clientes = leer_clientes(args.clientes, datos.get("regimenes", {}), advertencias)
    if args.feriados:
        feriados = leer_feriados(args.feriados)
        sin = [a for a in range(desde.year, hasta.year + 1) if not any(f.year == a for f in feriados)]
        if sin:
            advertencias.append("El archivo de feriados no trae fechas de: " + ", ".join(map(str, sin))
                                + ". En esos años solo se corrieron sábados y domingos.")
    else:
        feriados = set()
        advertencias.append("No se entregó --feriados: NO se consideraron feriados; solo se corrieron sábados "
                            "y domingos. Un vencimiento que caiga en feriado puede figurar un día antes del real.")
    corr = datos.get("corrimiento", {})
    if corr.get("estado") != "verificado":
        advertencias.append(f"[VERIFICAR: regla de corrimiento por día inhábil no confirmada hoy: {corr.get('norma', 'sin norma')}]")

    eventos, faltantes = generar(datos, clientes, desde, hasta, feriados, advertencias)
    proximos = resumen_proximos(eventos, hoy, args.proximos)
    fin_resumen = hoy + timedelta(days=args.proximos)
    if hoy < desde or fin_resumen > hasta:
        advertencias.append(
            f"El resumen de próximos vencimientos ({hoy.isoformat()} a {fin_resumen.isoformat()}) no queda "
            f"completo dentro del rango generado ({desde.isoformat()} a {hasta.isoformat()}): puede omitir "
            "vencimientos. Ajuste --desde/--hasta o --hoy.")
    texto_ics, n_ics = construir_ics(eventos, args.aviso_dias, args.ics)

    salida = Path(args.salida)
    salida.mkdir(parents=True, exist_ok=True)
    ruta_csv = c.escribir_csv(salida / "calendario.csv", eventos, CAMPOS_CSV)
    ruta_ics = salida / "calendario.ics"
    ruta_ics.write_bytes(texto_ics.encode("utf-8"))
    ruta_prox = c.escribir_csv(salida / "proximos.csv", proximos,
                               ["fecha", "días_restantes", "obligación", "período", "organismo",
                                "estado_verificación", "n_clientes", "clientes"])

    por_obligacion = Counter(e["obligación"] for e in eventos)
    por_cliente = Counter(e["rut"] for e in eventos)
    esperados_ics = len(agrupar(eventos)) if args.ics == "agrupado" else len(eventos)
    claves = Counter((e["rut"], e["id_obligación"], e["período"]) for e in eventos)
    duplicados = [k for k, n in claves.items() if n > 1]
    releidas = c.leer_csv(ruta_csv)
    cuadratura = {
        "total_vencimientos": len(eventos),
        "filas_en_calendario_csv": len(releidas),
        "fechas_fuera_de_rango": sum(1 for f in releidas
                                     if not desde <= c.parse_fecha(f["fecha"]) <= hasta),
        "suma_por_obligacion": sum(por_obligacion.values()),
        "suma_por_cliente": sum(por_cliente.values()),
        "eventos_ics": n_ics, "eventos_ics_esperados": esperados_ics,
        "bloques_vevent_en_archivo": texto_ics.count("BEGIN:VEVENT"),
        "duplicados": len(duplicados),
    }
    cuadra = (len(eventos) == cuadratura["suma_por_obligacion"] == cuadratura["suma_por_cliente"]
              and len(releidas) == len(eventos) and cuadratura["fechas_fuera_de_rango"] == 0
              and n_ics == esperados_ics == cuadratura["bloques_vevent_en_archivo"] and not duplicados)
    sin_eventos = [f"{cl['razon_social']} ({cl['rut']})" for cl in clientes if cl["rut"] not in por_cliente]
    if sin_eventos:
        advertencias.append("Clientes sin ningún vencimiento en el rango: " + "; ".join(sin_eventos))
    n_pv = sum(1 for e in eventos if e["estado_verificación"] != "verificado")
    resultado = {
        "ok": cuadra and not faltantes,
        "descuadre": not cuadra,
        "completo": not faltantes,
        "rango": {"desde": desde.isoformat(), "hasta": hasta.isoformat()},
        "clientes": len(clientes),
        "feriados_considerados": len(feriados),
        "vencimientos": len(eventos),
        "vencimientos_con_plazo_por_verificar": n_pv,
        "por_obligacion": dict(sorted(por_obligacion.items())),
        "cuadratura": {**cuadratura, "cuadra": cuadra},
        "faltantes": faltantes,
        "proximos": {"hoy": hoy.isoformat(), "dias": args.proximos, "vencimientos": proximos},
        "advertencias": advertencias + faltantes,
        "archivos": [str(ruta_csv), str(ruta_ics), str(ruta_prox)],
    }
    return c.emitir(resultado, salida)


if __name__ == "__main__":
    c.ejecutar(main)
