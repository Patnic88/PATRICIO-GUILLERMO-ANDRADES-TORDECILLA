#!/usr/bin/env python3
"""Cierre mensual de un cliente (o de toda la cartera): orquesta los scripts del skill.

  python cierre_mensual.py --cliente CARPETA_CLIENTE --periodo AAAA-MM
  python cierre_mensual.py --cartera CARPETA_CON_CLIENTES --periodo AAAA-MM [--salida DIR]
  python cierre_mensual.py --cliente CARPETA_CLIENTE --periodo AAAA-MM --iniciar

Estructura de carpeta (detalle en assets/estructura_carpeta_cliente.md):

  CLIENTE/cliente.json            RUT, razón social, régimen y configuración
  CLIENTE/AAAA-MM/insumos/        archivos del período (nunca se modifican)
  CLIENTE/AAAA-MM/salidas/        se REGENERA completa en cada corrida

Detecta los insumos presentes, ejecuta en orden rcv_centralizacion, remuneraciones,
honorarios, activo_fijo, reúne los asientos generados con el diario manual, corre
libros_contables (validar, mayor, balance, estados) y conciliacion_bancaria, y escribe
informe_cierre.md, informe_cierre.html y estado_cierre.json. Un paso que falla no detiene
a los demás: queda informado. Cada script corre como proceso aparte (sys.executable).

Solo lee y calcula: no declara, no paga, no envía ni contabiliza nada por su cuenta.
Códigos de salida: 0 cierre cuadrado; 1 con observaciones, pasos fallidos o insumos
esperados faltantes; 2 error de uso o de datos (carpeta, cliente.json, período).
"""
from __future__ import annotations

import argparse
import calendar
import html
import json
import os
import shutil
import subprocess
import sys
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import comunes as c  # noqa: E402

DIR_SCRIPTS = Path(__file__).resolve().parent
PLAN_SKILL = c.RAIZ_SKILL / "assets" / "plan_de_cuentas.csv"
TIEMPO_MAXIMO = 900  # segundos por paso

# Insumo -> (carpeta donde se busca, patrones de nombre). 'cliente' = raíz del cliente.
INSUMOS = {
    "rcv_ventas": ("insumos", ("rcv_venta*.csv",)),
    "rcv_compras": ("insumos", ("rcv_compra*.csv",)),
    "trabajadores": ("insumos", ("trabajadores*.csv", "nomina*.csv")),
    "indicadores": ("insumos", ("indicadores*.json",)),
    "honorarios_recibidas": ("insumos", ("boletas_honorarios_recibidas*.csv", "boletas_honorarios*.csv",
                                         "honorarios_recibid*.csv")),
    "honorarios_emitidas": ("insumos", ("boletas_honorarios_emitidas*.csv", "honorarios_emitid*.csv")),
    "activos": ("insumos+cliente", ("activos*.csv",)),
    "diario_manual": ("insumos", ("diario*.csv",)),
    "cartola": ("insumos", ("cartola*.csv",)),
    "libro_banco": ("insumos", ("libro_banco*.csv",)),
    "datos_periodo": ("insumos", ("periodo.json",)),
}
REGIMEN_ACTIVO_FIJO = {"14a": "general_14a", "14d3": "propyme_14d3", "14d8": "propyme_14d8"}
ASIENTOS = {  # paso -> archivo de asiento que deja el script
    "rcv": "libro_diario_centralizacion.csv",
    "remuneraciones": "asiento_remuneraciones.csv",
    "honorarios": "asiento_honorarios.csv",
    "honorarios_emitidas": "asiento_honorarios.csv",
    "activo_fijo": "asiento_depreciacion.csv",
}
CAMPOS_DIARIO = ["fecha", "comprobante", "cuenta", "glosa", "debe", "haber", "nombre_cuenta",
                 "rut", "documento", "centro_costo", "origen"]
ALIAS_DIARIO = {
    "fecha": ("fecha", "fecha_comprobante", "fecha_asiento"),
    "comprobante": ("comprobante", "n_comprobante", "nro_comprobante", "numero_comprobante",
                    "num_comprobante", "asiento", "n_asiento", "numero"),
    "cuenta": ("cuenta", "codigo_cuenta", "cod_cuenta", "codigo"),
    "glosa": ("glosa", "descripcion", "detalle", "concepto"),
    "debe": ("debe", "debito", "debitos", "cargo", "cargos"),
    "haber": ("haber", "credito", "creditos", "abono", "abonos"),
}
DECISION_F29 = ("Declarar y pagar el F29: el borrador de este informe se contrasta con la propuesta del "
                "SII; presentar la declaración es decisión del usuario. El PPM del período no lo calcula "
                "este cierre: determinarlo con la tasa vigente del cliente.")
DECISION_PREVIRED = "Declarar y pagar las cotizaciones en Previred y cargar el LRE en Mi DT."
DECISIONES_FIJAS = [
    "Contabilizar la liquidación de impuestos del mes y los pagos, una vez declarados.",
    "Enviar el informe o cualquier antecedente al cliente o a terceros.",
]


# ---------------------------------------------------------------- utilidades
def ultimo_dia(anio: int, mes: int) -> date:
    return date(anio, mes, calendar.monthrange(anio, mes)[1])


def periodo_txt(anio: int, mes: int) -> str:
    return f"{anio:04d}-{mes:02d}"


def periodo_anterior(anio: int, mes: int) -> tuple[int, int]:
    return (anio - 1, 12) if mes == 1 else (anio, mes - 1)


def leer_json(ruta: Path, que: str) -> dict:
    try:
        datos = json.loads(c.leer_texto(ruta))
    except (OSError, ValueError) as e:
        raise c.ErrorDatos(f"No se pudo leer {que} ({ruta}): {e}") from e
    if not isinstance(datos, dict):
        raise c.ErrorDatos(f"{que} ({ruta}) debe ser un objeto JSON")
    return datos


def rel(ruta, base: Path) -> str:
    """Ruta relativa a la carpeta del cliente (con '/'), para que el informe sea portable."""
    try:
        return Path(ruta).resolve().relative_to(base.resolve()).as_posix()
    except ValueError:
        return str(ruta)


def cargar_cliente(carpeta: Path) -> dict:
    if not carpeta.is_dir():
        raise c.ErrorDatos(f"No existe la carpeta del cliente: {carpeta}")
    ruta = carpeta / "cliente.json"
    if not ruta.exists():
        raise c.ErrorDatos(f"Falta {ruta}. Créelo con --iniciar o copie el de "
                           f"assets/ejemplos/cliente_demo/cliente.json")
    cli = leer_json(ruta, "cliente.json")
    if not c.validar_rut(str(cli.get("rut", ""))):
        raise c.ErrorDatos(f"cliente.json: RUT inválido o ausente ({cli.get('rut')!r}) en {ruta}")
    if not str(cli.get("razon_social", "")).strip():
        raise c.ErrorDatos(f"cliente.json: falta 'razon_social' en {ruta}")
    cli["rut"] = c.formatear_rut(cli["rut"])
    for clave in ("cuentas", "rcv", "asientos_automaticos"):
        if not isinstance(cli.get(clave, {}), dict):
            raise c.ErrorDatos(f"cliente.json: '{clave}' debe ser un objeto")
    esperados = cli.get("insumos_esperados", [])
    if not isinstance(esperados, list) or any(e not in INSUMOS for e in esperados):
        raise c.ErrorDatos("cliente.json: 'insumos_esperados' debe ser una lista con nombres de: "
                           + ", ".join(INSUMOS))
    return cli


def detectar_insumos(carpeta: Path, dir_insumos: Path) -> tuple[dict, list[str]]:
    """Devuelve ({insumo: Path | None}, problemas). Si un insumo calza con más de un
    archivo no se elige ninguno: se informa (no se adivina)."""
    encontrados, problemas = {}, []
    for nombre, (donde, patrones) in INSUMOS.items():
        carpetas = [dir_insumos] + ([carpeta] if "cliente" in donde else [])
        hallado = None
        for d in carpetas:
            if not d.is_dir():
                continue
            vistos = []
            for arch in sorted(d.iterdir()):
                if not arch.is_file() or arch.name.startswith(("~", ".")):
                    continue
                bajo = arch.name.lower()
                if any(Path(bajo).match(p) for p in patrones) and arch not in vistos:
                    vistos.append(arch)
            if nombre == "honorarios_recibidas":      # 'boletas_honorarios*' también calza emitidas
                vistos = [a for a in vistos if "emitid" not in a.name.lower()]
            if nombre == "diario_manual":
                vistos = [a for a in vistos if not a.name.lower().startswith("diario_acum")]
            if len(vistos) > 1:
                problemas.append(f"Insumo '{nombre}': hay {len(vistos)} archivos que calzan en {d.name}/ "
                                 f"({', '.join(a.name for a in vistos)}); deje uno solo. No se procesó.")
                hallado = None
                break
            if vistos:
                hallado = vistos[0]
                break
        encontrados[nombre] = hallado
    return encontrados, problemas


# ---------------------------------------------------------------- ejecución de pasos
def correr(paso: str, script: str, argumentos: list, dir_salida: Path, nombre_json: str) -> dict:
    """Ejecuta un script del skill como proceso aparte y lee su JSON de resultado."""
    orden = [sys.executable, str(DIR_SCRIPTS / script)] + [str(a) for a in argumentos]
    entorno = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    info = {"paso": paso, "script": script, "comando": " ".join(orden[1:]), "codigo_salida": None,
            "estado": "fallo", "mensaje": "", "resultado": None}
    try:
        p = subprocess.run(orden, capture_output=True, timeout=TIEMPO_MAXIMO, env=entorno)
    except subprocess.TimeoutExpired:
        info["mensaje"] = f"El paso superó {TIEMPO_MAXIMO} segundos y se interrumpió."
        return info
    except OSError as e:
        info["mensaje"] = f"No se pudo ejecutar {script}: {e}"
        return info
    info["codigo_salida"] = p.returncode
    salida = p.stdout.decode("utf-8", errors="replace")
    resultado, ruta_json = None, dir_salida / nombre_json
    if ruta_json.exists():
        try:
            resultado = json.loads(ruta_json.read_text(encoding="utf-8"))
        except ValueError:
            resultado = None
    if resultado is None:
        try:
            resultado = json.loads(salida)
        except ValueError:
            resultado = None
    info["resultado"] = resultado if isinstance(resultado, dict) else None
    if p.returncode == c.SALIDA_OK and info["resultado"] is not None:
        info["estado"] = "ok"
    elif p.returncode == c.SALIDA_INCONSISTENCIA and info["resultado"] is not None:
        info["estado"] = "con_observaciones"
        info["mensaje"] = ("Terminó con descuadres o partidas sin resolver. "
                           + detalle_observaciones(info["resultado"])).strip()
    elif p.returncode == c.SALIDA_ERROR:
        info["estado"] = "error"
        info["mensaje"] = str((info["resultado"] or {}).get("error") or salida.strip()[-600:]
                              or p.stderr.decode("utf-8", errors="replace").strip()[-600:])
    else:
        cola = p.stderr.decode("utf-8", errors="replace").strip().splitlines()
        info["mensaje"] = (f"Terminó con código {p.returncode} sin resultado legible. "
                           + (cola[-1] if cola else ""))
    return info


def detalle_observaciones(r: dict) -> str:
    """Resume, sin interpretar, lo que el propio script dejó como no resuelto."""
    partes = []
    sin_resolver = r.get("partidas_sin_resolver")
    if isinstance(sin_resolver, list) and sin_resolver:
        partes.append(f"{len(sin_resolver)} partida(s) sin resolver: "
                      + "; ".join(str(x) for x in sin_resolver[:3]))
    if isinstance(r.get("errores_por_tipo"), dict) and r["errores_por_tipo"]:
        partes.append("errores del diario: " + ", ".join(f"{k} {v}" for k, v in r["errores_por_tipo"].items()))
    anom = r.get("anomalias")
    if isinstance(anom, dict) and anom.get("errores"):
        partes.append(f"{anom['errores']} anomalía(s) de gravedad error: "
                      + ", ".join(f"{k} {v}" for k, v in (anom.get("por_codigo") or {}).items()))
    if isinstance(r.get("faltantes"), list) and r["faltantes"]:
        partes.append(f"{len(r['faltantes'])} dato(s) faltante(s)")
    return " | ".join(partes)[:700]


def omitido(paso: str, motivo: str) -> dict:
    return {"paso": paso, "script": "", "comando": "", "codigo_salida": None, "estado": "omitido",
            "mensaje": motivo, "resultado": None}


def cuadraturas_de(resultado: dict | None) -> list[dict]:
    """Aplana los controles de cuadratura que publica cada script."""
    if not resultado:
        return []
    filas = []
    for item in resultado.get("cuadraturas") or []:
        if isinstance(item, dict) and "cuadra" in item:
            filas.append({"control": item.get("control", ""), "cuadra": bool(item["cuadra"]),
                          "detalle": f"valor {item.get('valor')} / esperado {item.get('esperado')}"})
    cuad = resultado.get("cuadratura")
    if isinstance(cuad, dict):
        numeros = ", ".join(f"{k} = {v}" for k, v in cuad.items() if not isinstance(v, bool))
        for k, v in cuad.items():
            if isinstance(v, bool):
                filas.append({"control": k.replace("_", " "), "cuadra": v, "detalle": numeros})
    return filas


# ---------------------------------------------------------------- diario del período
def leer_lineas_diario(ruta: Path, origen: str) -> list[dict]:
    filas = c.leer_csv(ruta)
    if not filas:
        return []
    lineas = []
    for campo in ("fecha", "comprobante", "cuenta", "debe", "haber"):
        c.columna(filas[0], *ALIAS_DIARIO[campo])          # ErrorDatos si falta la columna
    for f in filas:
        linea = {k: c.columna(f, *alias, obligatorio=False) for k, alias in ALIAS_DIARIO.items()}
        for op in ("nombre_cuenta", "rut", "documento", "centro_costo"):
            linea[op] = f.get(op, "")
        linea["origen"] = origen
        lineas.append(linea)
    return lineas


def saldo_cuenta(rutas: list[Path], cuenta: str) -> Decimal:
    total = Decimal(0)
    for r in rutas:
        for l in leer_lineas_diario(r, ""):
            if l["cuenta"].strip() == cuenta:
                total += c.parse_monto(l["debe"]) - c.parse_monto(l["haber"])
    return total


def armar_diario(ctx: dict, pasos: dict) -> dict:
    """Reúne diario manual + asientos generados en salidas/diario_AAAA-MM.csv."""
    cli, per, salidas, insumos = ctx["cliente"], ctx["periodo"], ctx["salidas"], ctx["insumos"]
    adv, lineas, origenes = ctx["advertencias"], [], {}
    automaticos = cli.get("asientos_automaticos", {})
    generados = set()
    for paso, archivo in ASIENTOS.items():
        info = pasos.get(paso)
        if not info or info["estado"] not in ("ok", "con_observaciones"):
            continue
        clave = "honorarios" if paso == "honorarios_emitidas" else paso
        ruta = salidas / paso / archivo
        if not ruta.exists():
            continue
        if not automaticos.get(clave, True):
            adv.append(f"Asiento de '{paso}' NO incorporado al diario (cliente.json: "
                       f"asientos_automaticos.{clave} = false). Debe venir en el diario manual.")
            continue
        nuevas = leer_lineas_diario(ruta, paso)
        if not nuevas:
            continue
        if info["estado"] != "ok":
            adv.append(f"El asiento de '{paso}' proviene de un paso con observaciones: se incorporó "
                       f"al diario como BORRADOR; revíselo antes de dar por bueno el balance.")
        lineas += nuevas
        origenes[paso] = len(nuevas)
        generados |= {l["comprobante"] for l in nuevas}
    if insumos.get("diario_manual"):
        manual = leer_lineas_diario(insumos["diario_manual"], "diario_manual")
        repetidos = sorted({l["comprobante"] for l in manual} & generados)
        if repetidos:
            raise c.ErrorDatos("El diario manual usa comprobantes que este cierre genera "
                               f"automáticamente ({', '.join(repetidos)}): quítelos del diario manual "
                               "o desactive el asiento automático en cliente.json (asientos_automaticos).")
        fuera = 0
        for l in manual:
            try:
                f = c.parse_fecha(l["fecha"])
                fuera += (f.year, f.month) != per
            except (c.ErrorDatos, ValueError):
                pass
        if fuera:
            adv.append(f"El diario manual trae {fuera} línea(s) con fecha fuera de {periodo_txt(*per)}.")
        lineas = manual + lineas
        origenes["diario_manual"] = len(manual)
    if not lineas:
        return {"archivo": None, "lineas": 0, "por_origen": {}}
    ruta = c.escribir_csv(salidas / f"diario_{periodo_txt(*per)}.csv", lineas, CAMPOS_DIARIO)
    return {"archivo": ruta, "lineas": len(lineas), "por_origen": origenes}


def diarios_previos(ctx: dict) -> list[Path]:
    """Apertura del ejercicio y diarios ya cerrados de meses anteriores del mismo año."""
    carpeta, (anio, mes), adv = ctx["carpeta"], ctx["periodo"], ctx["advertencias"]
    rutas = []
    apertura = carpeta / f"apertura_{anio}.csv"
    if apertura.exists():
        rutas.append(apertura)
    sin_cerrar = []
    for m in range(1, mes):
        p = periodo_txt(anio, m)
        diario = carpeta / p / "salidas" / f"diario_{p}.csv"
        if diario.exists():
            rutas.append(diario)
        elif (carpeta / p / "insumos").is_dir() and any((carpeta / p / "insumos").iterdir()):
            sin_cerrar.append(p)
    if sin_cerrar:
        adv.append("Períodos anteriores con insumos y sin cierre (" + ", ".join(sin_cerrar) + "): los "
                   "saldos acumulados del balance están incompletos. Cierre esos meses primero.")
    if not rutas:
        adv.append(f"No hay apertura_{anio}.csv ni cierres anteriores del ejercicio: el balance solo "
                   f"refleja los movimientos de {periodo_txt(anio, mes)} (sin saldos iniciales).")
    return rutas


# ---------------------------------------------------------------- cierre de un cliente
def cerrar_cliente(carpeta: Path, periodo: str) -> dict:
    carpeta = Path(carpeta).resolve()
    anio, mes = c.parse_periodo(periodo)
    per = periodo_txt(anio, mes)
    cli = cargar_cliente(carpeta)
    dir_periodo = carpeta / per
    dir_insumos, salidas = dir_periodo / "insumos", dir_periodo / "salidas"
    if not dir_insumos.is_dir():
        raise c.ErrorDatos(f"No existe la carpeta de insumos {dir_insumos}. Use --iniciar para crearla.")
    if salidas.exists():                      # idempotencia: las salidas se regeneran completas
        try:
            shutil.rmtree(salidas)
        except OSError as e:
            raise c.ErrorDatos(f"No se pudo regenerar {salidas} (¿hay un archivo abierto en Excel?): {e}") from e
    salidas.mkdir(parents=True)

    adv: list[str] = []
    insumos, problemas_insumos = detectar_insumos(carpeta, dir_insumos)
    adv += problemas_insumos
    datos_periodo = leer_json(insumos["datos_periodo"], "periodo.json") if insumos["datos_periodo"] else {}
    plan = carpeta / "plan_de_cuentas.csv"
    plan = plan if plan.exists() else PLAN_SKILL
    ctx = {"carpeta": carpeta, "cliente": cli, "periodo": (anio, mes), "salidas": salidas,
           "insumos": insumos, "advertencias": adv}
    fin, inicio = ultimo_dia(anio, mes), date(anio, mes, 1)
    pasos: dict[str, dict] = {}

    # 1. IVA: centralización del RCV y borrador de F29
    if insumos["rcv_ventas"] or insumos["rcv_compras"]:
        a = ["--periodo", per, "--salida", salidas / "rcv", "--plan", plan]
        for clave, bandera in (("rcv_ventas", "--ventas"), ("rcv_compras", "--compras")):
            if insumos[clave]:
                a += [bandera, insumos[clave]]
            else:
                adv.append(f"RCV: no se entregó {clave}; el borrador de F29 considera solo el otro registro.")
        remanente = datos_periodo.get("remanente_anterior")
        if remanente is None:
            previo = carpeta / periodo_txt(*periodo_anterior(anio, mes)) / "salidas" / "estado_cierre.json"
            rem_previo = None
            if previo.exists():
                try:
                    rem_previo = (json.loads(previo.read_text(encoding="utf-8")).get("f29") or {}) \
                        .get("remanente_periodo_siguiente")
                except ValueError:
                    rem_previo = None
            if rem_previo:
                remanente = rem_previo
                adv.append(f"[VERIFICAR: remanente de crédito fiscal anterior = {rem_previo} tomado del "
                           "cierre del mes pasado SIN reajuste; informe el valor reajustado en "
                           "insumos/periodo.json (remanente_anterior) y vea references/iva-f29-dte.md]")
            elif rem_previo is None:
                adv.append("No se informó remanente de crédito fiscal anterior (insumos/periodo.json) ni "
                           "hay cierre del mes pasado: se calculó con remanente 0. Confirme con el F29 anterior.")
        if remanente is not None:
            a += ["--remanente-anterior", remanente]
        for clave, bandera in (("factor_proporcionalidad", "--factor-proporcionalidad"),
                               ("boletas_bruto", "--boletas-bruto"), ("vouchers_bruto", "--vouchers-bruto")):
            if datos_periodo.get(clave) is not None:
                a += [bandera, datos_periodo[clave]]
        for clave, valor in cli.get("rcv", {}).items():
            a += ["--" + clave.replace("_", "-"), valor]
        pasos["rcv"] = correr("rcv", "rcv_centralizacion.py", a, salidas / "rcv", "resultado_rcv.json")
    else:
        pasos["rcv"] = omitido("rcv", "No hay RCV de ventas ni de compras en insumos/.")

    # 2. Remuneraciones
    if insumos["trabajadores"] and insumos["indicadores"]:
        a = ["--trabajadores", insumos["trabajadores"], "--indicadores", insumos["indicadores"],
             "--periodo", per, "--salida", salidas / "remuneraciones", "--plan", plan]
        pasos["remuneraciones"] = correr("remuneraciones", "remuneraciones.py", a,
                                         salidas / "remuneraciones", "resultado.json")
    elif insumos["trabajadores"] or insumos["indicadores"]:
        falta = "indicadores (JSON del período)" if insumos["trabajadores"] else "trabajadores (nómina CSV)"
        pasos["remuneraciones"] = omitido("remuneraciones", f"Insumo incompleto: falta {falta}.")
        pasos["remuneraciones"]["estado"] = "error"
    else:
        pasos["remuneraciones"] = omitido("remuneraciones", "No hay nómina ni indicadores en insumos/.")

    # 3. Honorarios (recibidas y emitidas)
    for paso, clave, tipo in (("honorarios", "honorarios_recibidas", "recibidas"),
                              ("honorarios_emitidas", "honorarios_emitidas", "emitidas")):
        if insumos[clave]:
            a = ["--boletas", insumos[clave], "--tipo", tipo, "--periodo", per,
                 "--salida", salidas / paso, "--plan", plan]
            pasos[paso] = correr(paso, "honorarios.py", a, salidas / paso, "resultado.json")
        else:
            pasos[paso] = omitido(paso, f"No hay boletas de honorarios {tipo} en insumos/.")

    # 4. Activo fijo: depreciación del mes
    if insumos["activos"]:
        a = ["--activos", insumos["activos"], "--corte", fin.isoformat(),
             "--salida", salidas / "activo_fijo", "--plan", plan]
        regimen = REGIMEN_ACTIVO_FIJO.get(c.normalizar(cli.get("regimen", "")).replace("_", ""))
        if regimen:
            a += ["--regimen", regimen]
        pasos["activo_fijo"] = correr("activo_fijo", "activo_fijo.py", a, salidas / "activo_fijo",
                                      "resultado.json")
    else:
        pasos["activo_fijo"] = omitido("activo_fijo", "No hay registro de activos (activos.csv).")

    # 5. Diario del período (manual + asientos generados)
    try:
        diario = armar_diario(ctx, pasos)
        pasos["diario"] = {"paso": "diario", "script": "", "comando": "", "codigo_salida": None,
                           "estado": "ok" if diario["archivo"] else "omitido",
                           "mensaje": (f"{diario['lineas']} líneas: " + ", ".join(
                               f"{k} {v}" for k, v in diario["por_origen"].items()))
                           if diario["archivo"] else "No hay diario manual ni asientos generados.",
                           "resultado": None}
    except (c.ErrorDatos, OSError) as e:
        diario = {"archivo": None, "lineas": 0, "por_origen": {}}
        pasos["diario"] = dict(omitido("diario", str(e)), estado="error")

    # 6. Libros: validación, mayor, balance y estados (acumulado del ejercicio)
    previos = diarios_previos(ctx) if diario["archivo"] else []
    dir_libros = salidas / "libros"
    if diario["archivo"]:
        todos = previos + [diario["archivo"]]
        comun = ["--plan", plan, "--salida", dir_libros]
        pasos["validar"] = correr("validar", "libros_contables.py",
                                  ["validar"] + todos + ["--ejercicio", anio] + comun,
                                  dir_libros, "resultado_validar.json")
        pasos["mayor"] = correr("mayor", "libros_contables.py",
                                ["mayor"] + todos + ["--desde", inicio, "--hasta", fin] + comun,
                                dir_libros, "resultado_mayor.json")
        pasos["balance"] = correr("balance", "libros_contables.py",
                                  ["balance"] + todos + ["--hasta", fin] + comun,
                                  dir_libros, "resultado_balance.json")
        pasos["estados"] = correr("estados", "libros_contables.py",
                                  ["estados"] + todos + ["--hasta", fin, "--empresa", cli["razon_social"],
                                                         "--rut", cli["rut"]] + comun,
                                  dir_libros, "resultado_estados.json")
    else:
        for paso in ("validar", "mayor", "balance", "estados"):
            pasos[paso] = omitido(paso, "Sin diario del período no hay libros que generar.")

    # 7. Conciliación bancaria
    if insumos["cartola"]:
        cuenta_banco = str(cli.get("cuentas", {}).get("banco", "")).strip()
        a = ["--cartola", insumos["cartola"], "--desde", inicio, "--hasta", fin,
             "--plan", plan, "--salida", salidas / "conciliacion"]
        listo, motivo = True, ""
        if not cuenta_banco:
            listo, motivo = False, "cliente.json no indica cuentas.banco (código de la cuenta Banco)."
        elif insumos["libro_banco"]:
            a += ["--libro", insumos["libro_banco"], "--cuenta-banco", cuenta_banco]
            if datos_periodo.get("saldo_inicial_libro_banco") is not None:
                a += ["--saldo-inicial-libro", datos_periodo["saldo_inicial_libro_banco"]]
        elif diario["archivo"]:
            try:
                inicial = saldo_cuenta(previos, cuenta_banco)
            except c.ErrorDatos as e:
                listo, motivo = False, f"No se pudo calcular el saldo inicial del banco: {e}"
            else:
                a += ["--diario", diario["archivo"], "--cuenta", cuenta_banco,
                      "--saldo-inicial-libro", str(inicial)]
        else:
            listo, motivo = False, "Hay cartola, pero no hay libro banco ni diario contra el cual conciliar."
        for clave, bandera in (("saldo_cartola", "--saldo-cartola"),
                               ("saldo_inicial_cartola", "--saldo-inicial-cartola")):
            if datos_periodo.get(clave) is not None:
                a += [bandera, datos_periodo[clave]]
        dir_prev = carpeta / periodo_txt(*periodo_anterior(anio, mes)) / "salidas" / "conciliacion"
        for archivo, bandera in (("pendientes_libro.csv", "--pendientes-anteriores"),
                                 ("pendientes_banco.csv", "--pendientes-banco-anteriores")):
            if (dir_prev / archivo).exists() and c.leer_csv(dir_prev / archivo):
                a += [bandera, dir_prev / archivo]
        for archivo, bandera in (("reglas_banco.json", "--reglas"), ("mapa_banco.json", "--mapa")):
            if (carpeta / archivo).exists():
                a += [bandera, carpeta / archivo]
        conf = cli.get("conciliacion", {})
        for clave, bandera in (("ventana", "--ventana"), ("max_grupo", "--max-grupo")):
            if isinstance(conf, dict) and conf.get(clave) is not None:
                a += [bandera, conf[clave]]
        if listo:
            pasos["conciliacion"] = correr("conciliacion", "conciliacion_bancaria.py", a,
                                           salidas / "conciliacion", "resultado.json")
        else:
            pasos["conciliacion"] = dict(omitido("conciliacion", motivo), estado="error")
    else:
        pasos["conciliacion"] = omitido("conciliacion", "No hay cartola bancaria en insumos/.")

    return consolidar(ctx, pasos, diario, datos_periodo)


# ---------------------------------------------------------------- consolidación e informe
def leer_filas(ruta: Path) -> list[dict]:
    try:
        return c.leer_csv(ruta) if ruta.exists() else []
    except (c.ErrorDatos, OSError):
        return []


def consolidar(ctx: dict, pasos: dict, diario: dict, datos_periodo: dict) -> dict:
    carpeta, cli, salidas, adv = ctx["carpeta"], ctx["cliente"], ctx["salidas"], ctx["advertencias"]
    per = periodo_txt(*ctx["periodo"])
    res = {k: (v["resultado"] or {}) for k, v in pasos.items()}

    # Advertencias y [VERIFICAR] de todos los pasos, sin repetir.
    todas = [("cierre", a) for a in adv]
    for paso, info in pasos.items():
        for a in (info["resultado"] or {}).get("advertencias") or []:
            todas.append((paso, str(a)))
    verificar, advertencias, vistos = [], [], set()
    for paso, texto in todas:
        if texto in vistos:
            continue
        vistos.add(texto)
        (verificar if "[VERIFICAR" in texto else advertencias).append({"paso": paso, "texto": texto})

    # Borrador de F29: IVA del RCV + impuesto único + retención de honorarios.
    f29 = {"estado": "BORRADOR NO DECLARADO", "lineas": [], "total_borrador_sin_ppm": None}
    det = res["rcv"].get("determinacion") or {}
    for f in leer_filas(salidas / "rcv" / "resumen_f29.csv"):
        monto = c.parse_monto(f.get("monto", "0"))
        if f.get("seccion") in ("AVISO",) or (monto == 0 and not f.get("cantidad")):
            continue
        f29["lineas"].append({"seccion": f.get("seccion", ""), "concepto": f.get("concepto", ""),
                              "codigo": f.get("codigo_monto", ""), "monto": c.pesos(monto),
                              "nota": f.get("nota", "")})
    total, hay = Decimal(0), False
    if det:
        hay = True
        total += Decimal(str(det.get("iva_a_pagar_borrador", 0)))
        f29.update(iva_determinado=det.get("iva_determinado"),
                   iva_a_pagar_borrador=det.get("iva_a_pagar_borrador"),
                   remanente_periodo_siguiente=det.get("remanente_periodo_siguiente"),
                   debito_fiscal=det.get("debito_fiscal"), credito_fiscal_mes=det.get("credito_fiscal_mes"))
    if res["remuneraciones"].get("impuesto_unico_f29") is not None:
        hay, monto = True, res["remuneraciones"]["impuesto_unico_f29"]
        total += Decimal(str(monto))
        codigo = ""
        try:
            codigo = c.parametro(c.cargar_parametros("remuneraciones"), "codigo_f29_impuesto_unico", [])
        except c.ErrorDatos:
            pass
        f29["impuesto_unico"] = monto
        f29["lineas"].append({"seccion": "RETENCIONES", "codigo": str(codigo), "monto": monto, "nota": "",
                              "concepto": "Impuesto único de segunda categoría retenido a trabajadores"})
    hon = res["honorarios"].get("f29") or {}
    if hon.get("monto_a_declarar") is not None:
        hay = True
        total += Decimal(str(hon["monto_a_declarar"]))
        f29["retencion_honorarios"] = hon["monto_a_declarar"]
        f29["lineas"].append({"seccion": "RETENCIONES", "codigo": str(hon.get("codigo", "")),
                              "monto": hon["monto_a_declarar"], "nota": "",
                              "concepto": hon.get("concepto", "Retención de honorarios")})
    if hay:
        f29["total_borrador_sin_ppm"] = c.pesos(total)

    balance = {}
    if res["balance"]:
        balance = {"cuadra": bool(res["balance"].get("ok")), "sumas": res["balance"].get("sumas"),
                   "resultado_acumulado": res["balance"].get("resultado_del_ejercicio"),
                   "tipo_resultado": res["balance"].get("tipo_resultado")}
    if res["estados"]:
        bc = res["estados"].get("balance_clasificado") or {}
        balance.update(total_activos=bc.get("total_activos"),
                       total_pasivos_y_patrimonio=bc.get("total_pasivos_y_patrimonio"))
    conciliacion = {}
    if res["conciliacion"].get("cuadratura"):
        rc = res["conciliacion"]
        conciliacion = {"cuadra": rc["cuadratura"].get("cuadra"),
                        "diferencia_no_explicada": rc["cuadratura"].get("diferencia_no_explicada"),
                        "saldo_cartola": rc["saldos"]["cartola"].get("final"),
                        "saldo_libro": rc["saldos"]["libro"].get("final"),
                        "pendientes_banco": rc["pendientes_banco"].get("cantidad"),
                        "pendientes_banco_sin_cuenta": rc["pendientes_banco"].get("sin_cuenta"),
                        "pendientes_libro": rc["pendientes_libro"].get("cantidad"),
                        "cuadro": rc.get("cuadro_conciliacion")}
    pend_banco = leer_filas(salidas / "conciliacion" / "pendientes_banco.csv")
    pend_libro = leer_filas(salidas / "conciliacion" / "pendientes_libro.csv")

    esperados = cli.get("insumos_esperados", [])
    faltantes = [e for e in esperados if not ctx["insumos"].get(e)]
    ejecutados = [p for p in pasos.values() if p["estado"] != "omitido"]
    malos = [p for p in ejecutados if p["estado"] != "ok"]
    if not ejecutados:
        estado = "sin_insumos"
    elif any(p["estado"] in ("error", "fallo") for p in malos):
        estado = "con_errores"
    elif malos or faltantes:
        estado = "con_observaciones"
    else:
        estado = "cuadrado"

    decisiones = []
    if pend_banco:
        decisiones.append(f"Contabilizar (o descartar) {len(pend_banco)} movimiento(s) de la cartola que no "
                          f"están en el libro: asientos PROPUESTOS en salidas/conciliacion/asientos_propuestos.csv.")
    if pend_libro:
        decisiones.append(f"Revisar {len(pend_libro)} partida(s) del libro que el banco aún no registra "
                          f"(cheques girados y no cobrados, depósitos en tránsito).")
    if faltantes:
        decisiones.append("Conseguir los insumos esperados que faltan: " + ", ".join(faltantes) + ".")
    if verificar:
        decisiones.append(f"Resolver {len(verificar)} punto(s) marcados [VERIFICAR] antes de usar las cifras.")
    for p in malos:
        decisiones.append(f"Revisar el paso '{p['paso']}' ({p['estado']}): {p['mensaje']}")
    if f29["lineas"]:
        decisiones.append(DECISION_F29)
    if res["remuneraciones"]:
        decisiones.append(DECISION_PREVIRED)
    decisiones += DECISIONES_FIJAS

    archivos = sorted(rel(a, carpeta) for a in salidas.rglob("*") if a.is_file())
    estado_cierre = {
        "ok": estado == "cuadrado",
        "estado": estado,
        "borrador": True,
        "cliente": {"rut": cli["rut"], "razon_social": cli["razon_social"],
                    "regimen": cli.get("regimen", ""), "carpeta": str(carpeta)},
        "periodo": per,
        "generado_el": datetime.now().isoformat(timespec="seconds"),
        "insumos": {k: (rel(v, carpeta) if v else None) for k, v in ctx["insumos"].items()},
        "insumos_esperados_faltantes": faltantes,
        "pasos": [{"paso": p["paso"], "estado": p["estado"], "codigo_salida": p["codigo_salida"],
                   "mensaje": p["mensaje"], "cuadraturas": cuadraturas_de(p["resultado"])}
                  for p in pasos.values()],
        "diario": {"archivo": rel(diario["archivo"], carpeta) if diario["archivo"] else None,
                   "lineas": diario["lineas"], "por_origen": diario["por_origen"]},
        "f29": f29,
        "balance": balance,
        "conciliacion": conciliacion,
        "partidas_conciliacion_pendientes": {"banco": pend_banco, "libro": pend_libro},
        "previred": {"total_a_pagar": res["remuneraciones"].get("total_a_pagar_previred")},
        "verificar": verificar,
        "advertencias": [f"{a['paso']}: {a['texto']}" for a in advertencias],
        "decisiones_usuario": decisiones,
        "datos_periodo": {k: v for k, v in datos_periodo.items() if not k.startswith("_")},
    }
    secciones = secciones_informe(estado_cierre)
    (salidas / "informe_cierre.md").write_text(a_markdown(secciones), encoding="utf-8")
    (salidas / "informe_cierre.html").write_text(a_html(secciones, f"Cierre {per} - {cli['razon_social']}"),
                                                 encoding="utf-8")
    estado_cierre["archivos"] = archivos + [rel(salidas / n, carpeta) for n in
                                            ("informe_cierre.md", "informe_cierre.html", "estado_cierre.json")]
    (salidas / "estado_cierre.json").write_text(
        json.dumps(estado_cierre, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
    return estado_cierre


ETIQUETA_ESTADO = {"cuadrado": "CUADRADO", "con_observaciones": "CON OBSERVACIONES",
                   "con_errores": "CON ERRORES", "sin_insumos": "SIN INSUMOS",
                   "ok": "correcto", "omitido": "no aplica / sin insumo", "error": "error",
                   "fallo": "falló"}


def secciones_informe(e: dict) -> list:
    """Informe como lista de (título, bloques); un bloque es ('p', texto), ('lista', [..])
    o ('tabla', encabezados, filas). Se convierte luego a Markdown y a HTML."""
    cli, f29, bal, con = e["cliente"], e["f29"], e["balance"], e["conciliacion"]
    m = c.fmt_clp
    s = [(f"Cierre mensual {e['periodo']}: {cli['razon_social']}", [
        ("p", f"RUT {cli['rut']} | Régimen {cli['regimen'] or 'no informado'} | Generado el {e['generado_el']}"),
        ("p", f"Estado del cierre: {ETIQUETA_ESTADO[e['estado']]}"),
        ("p", "BORRADOR DE TRABAJO. Este informe prepara y verifica; no se ha declarado, pagado, "
              "enviado ni contabilizado nada en ningún portal. Esas acciones requieren instrucción "
              "expresa del usuario."),
    ])]
    s.append(("1. Qué se ejecutó", [("tabla", ["Paso", "Estado", "Detalle"], [
        [p["paso"], ETIQUETA_ESTADO.get(p["estado"], p["estado"]), p["mensaje"]] for p in e["pasos"]])]))
    s.append(("2. Insumos", [
        ("tabla", ["Insumo", "Archivo"], [[k, v or "no entregado"] for k, v in e["insumos"].items()]),
        ("p", "Insumos esperados que faltan: " + (", ".join(e["insumos_esperados_faltantes"]) or "ninguno") + "."),
    ]))
    filas = [[p["paso"], q["control"], "sí" if q["cuadra"] else "NO"] for p in e["pasos"] for q in p["cuadraturas"]]
    bloques = [("tabla", ["Paso", "Control", "Cuadra"], filas)] if filas else [("p", "Sin controles ejecutados.")]
    if bal:
        bloques.append(("p", f"Balance acumulado: {'cuadra' if bal.get('cuadra') else 'NO CUADRA'}; "
                             f"resultado acumulado {m(bal.get('resultado_acumulado') or 0)} "
                             f"({bal.get('tipo_resultado')}); total activos {m(bal.get('total_activos') or 0)}; "
                             f"pasivos más patrimonio {m(bal.get('total_pasivos_y_patrimonio') or 0)}."))
    s.append(("3. Cuadraturas", bloques))
    if f29["lineas"]:
        bloques = [("tabla", ["Sección", "Código", "Concepto", "Monto", "Nota"],
                    [[l["seccion"], l["codigo"], l["concepto"], m(l["monto"]), l["nota"]] for l in f29["lineas"]]),
                   ("p", f"Total del borrador (IVA a pagar más retenciones, SIN PPM): "
                         f"{m(f29['total_borrador_sin_ppm'] or 0)}. Remanente para el período siguiente: "
                         f"{m(f29.get('remanente_periodo_siguiente') or 0)}."),
                   ("p", "Contrastar línea a línea con la propuesta de F29 del SII antes de declarar.")]
    else:
        bloques = [("p", "No hay antecedentes para un borrador de F29 (sin RCV, nómina ni honorarios).")]
    s.append(("4. Borrador de F29 (no declarado)", bloques))
    if con:
        bloques = [("tabla", ["Concepto", "Monto"], [[x["concepto"], m(x["monto"])] for x in con.get("cuadro") or []])]
        pend = e["partidas_conciliacion_pendientes"]
        if pend["banco"]:
            bloques.append(("p", "En cartola y no en el libro (asiento propuesto, sin contabilizar):"))
            bloques.append(("tabla", ["Fecha", "Descripción", "Cargo", "Abono", "Cuenta propuesta"],
                            [[x.get("fecha", ""), x.get("descripcion", ""), x.get("cargo", ""), x.get("abono", ""),
                              x.get("cuenta_propuesta", "") or "SIN CUENTA"] for x in pend["banco"]]))
        if pend["libro"]:
            bloques.append(("p", "En el libro y no en cartola:"))
            bloques.append(("tabla", ["Fecha", "Glosa", "Debe", "Haber", "Tipo"],
                            [[x.get("fecha", ""), x.get("glosa", ""), x.get("debe", ""), x.get("haber", ""),
                              x.get("tipo", "")] for x in pend["libro"]]))
    else:
        bloques = [("p", "No se ejecutó conciliación bancaria.")]
    s.append(("5. Conciliación bancaria y partidas pendientes", bloques))
    s.append(("6. Puntos [VERIFICAR]", [("lista", [f"{v['paso']}: {v['texto']}" for v in e["verificar"]])]
              if e["verificar"] else [("p", "Ninguno.")]))
    s.append(("7. Advertencias", [("lista", e["advertencias"])] if e["advertencias"] else [("p", "Ninguna.")]))
    s.append(("8. Requiere decisión del usuario", [("lista", e["decisiones_usuario"])]))
    return s


def a_markdown(secciones: list) -> str:
    def celda(v):
        return str(v).replace("|", "/").replace("\n", " ")
    out = []
    for i, (titulo, bloques) in enumerate(secciones):
        out.append(("# " if i == 0 else "## ") + titulo)
        out.append("")
        for b in bloques:
            if b[0] == "p":
                out.append(b[1])
            elif b[0] == "lista":
                out += [f"- {x}" for x in b[1]]
            else:
                out.append("| " + " | ".join(b[1]) + " |")
                out.append("|" + "|".join(" --- " for _ in b[1]) + "|")
                out += ["| " + " | ".join(celda(v) for v in fila) + " |" for fila in b[2]]
            out.append("")
    return "\n".join(out)


CSS = ("body{font-family:Segoe UI,Arial,sans-serif;margin:2em auto;max-width:1100px;padding:0 1em;color:#222}"
       "h1{font-size:1.5em}h2{font-size:1.15em;border-bottom:1px solid #999;margin-top:1.6em}"
       "table{border-collapse:collapse;width:100%;font-size:.9em}th,td{border:1px solid #bbb;padding:4px 8px;"
       "text-align:left;vertical-align:top}th{background:#eee}")


def a_html(secciones: list, titulo: str) -> str:
    x = html.escape
    out = [f"<!DOCTYPE html><html lang=\"es\"><head><meta charset=\"utf-8\"><title>{x(titulo)}</title>"
           f"<style>{CSS}</style></head><body>"]
    for i, (tit, bloques) in enumerate(secciones):
        out.append(f"<h{1 if i == 0 else 2}>{x(tit)}</h{1 if i == 0 else 2}>")
        for b in bloques:
            if b[0] == "p":
                out.append(f"<p>{x(b[1])}</p>")
            elif b[0] == "lista":
                out.append("<ul>" + "".join(f"<li>{x(str(v))}</li>" for v in b[1]) + "</ul>")
            else:
                out.append("<table><tr>" + "".join(f"<th>{x(h)}</th>" for h in b[1]) + "</tr>"
                           + "".join("<tr>" + "".join(f"<td>{x(str(v))}</td>" for v in fila) + "</tr>"
                                     for fila in b[2]) + "</table>")
    out.append("</body></html>")
    return "\n".join(out)


# ---------------------------------------------------------------- cartera
CAMPOS_TABLERO = ["carpeta", "rut", "razon_social", "regimen", "periodo", "estado", "pasos_ok",
                  "pasos_con_observaciones", "pasos_con_error", "insumos_faltantes", "iva_a_pagar_borrador",
                  "remanente_siguiente", "impuesto_unico", "retencion_honorarios", "total_f29_sin_ppm",
                  "previred_a_pagar", "resultado_acumulado", "balance_cuadra", "conciliacion_diferencia",
                  "pendientes_banco", "pendientes_libro", "puntos_verificar", "informe", "detalle"]


def fila_tablero(nombre: str, e: dict) -> dict:
    est = [p["estado"] for p in e["pasos"]]
    f29, bal, con = e["f29"], e["balance"], e["conciliacion"]
    return {"carpeta": nombre, "rut": e["cliente"]["rut"], "razon_social": e["cliente"]["razon_social"],
            "regimen": e["cliente"]["regimen"], "periodo": e["periodo"], "estado": e["estado"],
            "pasos_ok": est.count("ok"), "pasos_con_observaciones": est.count("con_observaciones"),
            "pasos_con_error": est.count("error") + est.count("fallo"),
            "insumos_faltantes": ", ".join(e["insumos_esperados_faltantes"]),
            "iva_a_pagar_borrador": f29.get("iva_a_pagar_borrador", ""),
            "remanente_siguiente": f29.get("remanente_periodo_siguiente", ""),
            "impuesto_unico": f29.get("impuesto_unico", ""),
            "retencion_honorarios": f29.get("retencion_honorarios", ""),
            "total_f29_sin_ppm": "" if f29.get("total_borrador_sin_ppm") is None else f29["total_borrador_sin_ppm"],
            "previred_a_pagar": e["previred"].get("total_a_pagar") or "",
            "resultado_acumulado": bal.get("resultado_acumulado", ""),
            "balance_cuadra": {True: "sí", False: "NO"}.get(bal.get("cuadra"), ""),
            "conciliacion_diferencia": con.get("diferencia_no_explicada", ""),
            "pendientes_banco": con.get("pendientes_banco", ""), "pendientes_libro": con.get("pendientes_libro", ""),
            "puntos_verificar": len(e["verificar"]),
            "informe": str(Path(e["cliente"]["carpeta"]) / e["periodo"] / "salidas" / "informe_cierre.html"),
            "detalle": ""}


def cerrar_cartera(cartera: Path, periodo: str, salida: Path | None) -> dict:
    cartera = Path(cartera).resolve()
    if not cartera.is_dir():
        raise c.ErrorDatos(f"No existe la carpeta de cartera: {cartera}")
    per = periodo_txt(*c.parse_periodo(periodo))
    carpetas = sorted(d for d in cartera.iterdir()
                      if d.is_dir() and not d.name.startswith(("_", ".")) and (d / "cliente.json").exists())
    if not carpetas:
        raise c.ErrorDatos(f"En {cartera} no hay subcarpetas de cliente (con cliente.json).")
    filas, adv, ruts = [], [], {}
    for d in carpetas:
        try:
            e = cerrar_cliente(d, per)
            fila = fila_tablero(d.name, e)
            if fila["rut"] in ruts:
                adv.append(f"El RUT {fila['rut']} está en dos carpetas ({ruts[fila['rut']]} y {d.name}): "
                           "revise que no se estén mezclando antecedentes de clientes.")
            ruts.setdefault(fila["rut"], d.name)
        except Exception as ex:                      # un cliente con problemas no detiene la cartera
            fila = dict.fromkeys(CAMPOS_TABLERO, "")
            fila.update(carpeta=d.name, periodo=per, estado="error_de_datos",
                        detalle=f"{type(ex).__name__}: {ex}")
        filas.append(fila)
    salida = Path(salida) if salida else cartera / "_tablero" / per
    ruta_csv = c.escribir_csv(salida / "tablero_cierre.csv", filas, CAMPOS_TABLERO)
    encabezados = ["Cliente", "RUT", "Estado", "IVA a pagar (borrador)", "Total F29 sin PPM", "Previred",
                   "Resultado acumulado", "Balance cuadra", "Dif. conciliación", "Pend. banco / libro",
                   "[VERIFICAR]", "Faltantes / detalle"]
    tabla = [[f["razon_social"] or f["carpeta"], f["rut"], ETIQUETA_ESTADO.get(f["estado"], f["estado"]),
              f["iva_a_pagar_borrador"], f["total_f29_sin_ppm"], f["previred_a_pagar"], f["resultado_acumulado"],
              f["balance_cuadra"], f["conciliacion_diferencia"], f"{f['pendientes_banco']} / {f['pendientes_libro']}",
              f["puntos_verificar"], f["insumos_faltantes"] or f["detalle"]] for f in filas]
    conteo = {}
    for f in filas:
        conteo[f["estado"]] = conteo.get(f["estado"], 0) + 1
    secciones = [(f"Tablero de cierre {per}", [
        ("p", f"Cartera: {cartera} | Generado el {datetime.now().isoformat(timespec='seconds')}"),
        ("p", "Resumen: " + ", ".join(f"{ETIQUETA_ESTADO.get(k, k)} {v}" for k, v in sorted(conteo.items()))),
        ("p", "BORRADOR DE TRABAJO: nada ha sido declarado, pagado ni enviado."),
        ("tabla", encabezados, tabla)] + ([("lista", adv)] if adv else []))]
    ruta_html = salida / "tablero_cierre.html"
    ruta_html.write_text(a_html(secciones, f"Tablero de cierre {per}"), encoding="utf-8")
    return {"ok": all(f["estado"] == "cuadrado" for f in filas), "modo": "cartera", "periodo": per,
            "clientes": len(filas), "por_estado": conteo, "tablero": filas, "advertencias": adv,
            "archivos": [str(ruta_csv), str(ruta_html)], "_salida": salida}


# ---------------------------------------------------------------- estructura inicial
def iniciar(carpeta: Path, periodo: str) -> dict:
    """Crea la carpeta del período y un cliente.json de plantilla. No pisa nada existente."""
    carpeta = Path(carpeta).resolve()
    per = periodo_txt(*c.parse_periodo(periodo))
    creados = []
    insumos = carpeta / per / "insumos"
    if not insumos.is_dir():
        insumos.mkdir(parents=True)
        creados.append(str(insumos))
    plantilla = {"rut": "", "razon_social": "", "regimen": "14D3", "cuentas": {"banco": "1102"},
                 "insumos_esperados": ["rcv_ventas", "rcv_compras", "cartola"],
                 "asientos_automaticos": {"rcv": True, "remuneraciones": True, "honorarios": True,
                                          "activo_fijo": True}}
    for ruta, contenido in ((carpeta / "cliente.json", plantilla),
                            (insumos / "periodo.json", {"remanente_anterior": None})):
        if not ruta.exists():
            ruta.write_text(json.dumps(contenido, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            creados.append(str(ruta))
    return {"ok": True, "modo": "iniciar", "periodo": per, "archivos": creados,
            "advertencias": ["Complete rut y razon_social en cliente.json y copie los insumos del período "
                             "(ver assets/estructura_carpeta_cliente.md)."] if creados else
                            ["La estructura ya existía: no se modificó nada."]}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Cierre mensual de un cliente o de la cartera completa. "
                                             "Solo prepara y verifica: no declara, no paga ni envía.")
    grupo = ap.add_mutually_exclusive_group(required=True)
    grupo.add_argument("--cliente", help="Carpeta del cliente (contiene cliente.json y AAAA-MM/insumos/).")
    grupo.add_argument("--cartera", help="Carpeta con una subcarpeta por cliente: cierra todos y emite un tablero.")
    ap.add_argument("--periodo", required=True, help="Período que se cierra, AAAA-MM.")
    ap.add_argument("--salida", help="Solo con --cartera: carpeta del tablero (por defecto CARTERA/_tablero/AAAA-MM).")
    ap.add_argument("--iniciar", action="store_true",
                    help="Solo con --cliente: crea AAAA-MM/insumos/ y un cliente.json de plantilla, sin cerrar.")
    args = ap.parse_args(argv)
    if args.cartera:
        if args.iniciar:
            raise c.ErrorDatos("--iniciar se usa con --cliente.")
        r = cerrar_cartera(Path(args.cartera), args.periodo, args.salida)
        return c.emitir(r, r.pop("_salida"), "resultado_cartera.json")
    if args.salida:
        raise c.ErrorDatos("--salida solo aplica con --cartera; las salidas del cliente van en "
                           "CLIENTE/AAAA-MM/salidas/.")
    if args.iniciar:
        return c.emitir(iniciar(Path(args.cliente), args.periodo))
    e = cerrar_cliente(Path(args.cliente), args.periodo)
    return c.emitir(e, Path(e["cliente"]["carpeta"]) / e["periodo"] / "salidas", "estado_cierre.json")


if __name__ == "__main__":
    c.ejecutar(main)
