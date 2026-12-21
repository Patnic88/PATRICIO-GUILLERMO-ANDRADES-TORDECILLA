#!/usr/bin/env python3
"""Utilidades compartidas del skill contabilidad-chile-automatizada.

Solo biblioteca estándar de Python 3.9+ (funciona igual en Linux, macOS y Windows).
Ningún script del skill contiene tasas, topes ni fechas legales en el código: todo
dato normativo se lee de parametros/<area>.json mediante cargar_parametros().
"""
from __future__ import annotations

import csv
import io
import json
import re
import sys
import unicodedata
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path

RAIZ_SKILL = Path(__file__).resolve().parent.parent
DIR_PARAMETROS = RAIZ_SKILL / "parametros"

ESTADOS_PARAMETRO = ("verificado", "por_verificar")

# Códigos de salida comunes a todos los scripts.
SALIDA_OK = 0             # proceso correcto y cuadrado
SALIDA_INCONSISTENCIA = 1  # terminó, pero hay descuadres o partidas sin resolver
SALIDA_ERROR = 2           # error de uso o de datos de entrada


class ErrorDatos(Exception):
    """Dato de entrada inválido o faltante. Nunca se sustituye por un valor inventado."""


# ---------------------------------------------------------------- RUT
def limpiar_rut(rut: str) -> str:
    return re.sub(r"[^0-9kK]", "", str(rut or "")).upper()


def digito_verificador(cuerpo: int | str) -> str:
    """Dígito verificador por módulo 11."""
    cuerpo = str(cuerpo)
    if not cuerpo.isdigit():
        raise ErrorDatos(f"Cuerpo de RUT no numérico: {cuerpo!r}")
    suma, factor = 0, 2
    for d in reversed(cuerpo):
        suma += int(d) * factor
        factor = 2 if factor == 7 else factor + 1
    resto = 11 - (suma % 11)
    return "0" if resto == 11 else "K" if resto == 10 else str(resto)


def validar_rut(rut: str) -> bool:
    r = limpiar_rut(rut)
    if len(r) < 2 or not r[:-1].isdigit():
        return False
    return digito_verificador(r[:-1]) == r[-1]


def formatear_rut(rut: str, puntos: bool = False) -> str:
    """'76123456K' -> '76123456-K' (o '76.123.456-K' con puntos=True)."""
    r = limpiar_rut(rut)
    if len(r) < 2:
        raise ErrorDatos(f"RUT inválido: {rut!r}")
    cuerpo, dv = r[:-1].lstrip("0") or "0", r[-1]
    if puntos:
        cuerpo = f"{int(cuerpo):,}".replace(",", ".")
    return f"{cuerpo}-{dv}"


# ---------------------------------------------------------------- montos
def parse_monto(valor, vacio_es_cero: bool = True) -> Decimal:
    """Convierte montos chilenos a Decimal.

    Acepta '1.234.567', '$ 1.234.567', '-1.234', '(1.234)', '1.234,56', '1234.56',
    '1,234,567.89' y números nativos. Un texto que no es monto levanta ErrorDatos.
    """
    if valor is None:
        valor = ""
    if isinstance(valor, Decimal):
        return valor
    if isinstance(valor, (int, float)):
        return Decimal(str(valor))
    s = str(valor).strip().replace("\u00a0", "").replace(" ", "").replace("$", "")
    if s in ("", "-"):
        if vacio_es_cero:
            return Decimal(0)
        raise ErrorDatos("Monto vacío")
    negativo = False
    if s.startswith("(") and s.endswith(")"):
        negativo, s = True, s[1:-1]
    if s.endswith("-"):
        negativo, s = True, s[:-1]
    if s.startswith("-"):
        negativo, s = not negativo, s[1:]
    elif s.startswith("+"):
        s = s[1:]
    if "," in s and "." in s:
        # El último separador que aparece es el decimal.
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        partes = s.split(",")
        if len(partes) == 2 and len(partes[1]) != 3:
            s = s.replace(",", ".")          # coma decimal
        else:
            s = s.replace(",", "")           # coma de miles
    elif "." in s:
        partes = s.split(".")
        if len(partes) > 2 or len(partes[1]) == 3:
            s = s.replace(".", "")           # punto de miles (formato chileno)
    try:
        d = Decimal(s)
    except InvalidOperation as e:
        raise ErrorDatos(f"No es un monto: {valor!r}") from e
    return -d if negativo else d


def redondear(valor, decimales: int = 0) -> Decimal:
    """Redondeo aritmético (medio hacia arriba), no el bancario de round()."""
    q = Decimal(1).scaleb(-decimales)
    return Decimal(valor).quantize(q, rounding=ROUND_HALF_UP)


def pesos(valor) -> int:
    return int(redondear(valor, 0))


def fmt_clp(valor) -> str:
    n = pesos(valor)
    s = f"{abs(n):,}".replace(",", ".")
    return f"-{s}" if n < 0 else s


# ---------------------------------------------------------------- fechas
def parse_fecha(valor) -> date:
    """Acepta AAAA-MM-DD, DD-MM-AAAA, DD/MM/AAAA, DD.MM.AAAA (con hora opcional)."""
    if isinstance(valor, date):
        return valor
    s = str(valor or "").strip().split(" ")[0].split("T")[0]
    m = re.fullmatch(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", s)
    partes = (int(m[1]), int(m[2]), int(m[3])) if m else None
    if not m:
        m = re.fullmatch(r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})", s)
        partes = (int(m[3]), int(m[2]), int(m[1])) if m else None
    if partes:
        try:
            return date(*partes)
        except ValueError as e:
            raise ErrorDatos(f"Fecha inexistente en el calendario: {valor!r}") from e
    raise ErrorDatos(f"Fecha no reconocida: {valor!r}")


def parse_periodo(valor: str) -> tuple[int, int]:
    """'2026-11', '202611' o '11-2026' -> (2026, 11)."""
    s = str(valor or "").strip()
    m = re.fullmatch(r"(\d{4})[-/]?(\d{2})", s) or None
    if m:
        a, mes = int(m[1]), int(m[2])
    else:
        m = re.fullmatch(r"(\d{1,2})[-/](\d{4})", s)
        if not m:
            raise ErrorDatos(f"Período no reconocido (use AAAA-MM): {valor!r}")
        a, mes = int(m[2]), int(m[1])
    if not 1 <= mes <= 12:
        raise ErrorDatos(f"Mes fuera de rango en período: {valor!r}")
    return a, mes


# ---------------------------------------------------------------- CSV
def normalizar(texto: str) -> str:
    """Minúsculas, sin tildes ni signos: 'Monto IVA Recuperable' -> 'monto_iva_recuperable'."""
    t = unicodedata.normalize("NFKD", str(texto or ""))
    t = "".join(c for c in t if not unicodedata.combining(c)).lower()
    return re.sub(r"[^a-z0-9]+", "_", t).strip("_")


def leer_texto(ruta) -> str:
    datos = Path(ruta).read_bytes()
    for cod in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return datos.decode(cod)
        except UnicodeDecodeError:
            continue
    raise ErrorDatos(f"No se pudo decodificar {ruta}")


def leer_csv(ruta, delimitador: str | None = None) -> list[dict]:
    """Lee un CSV (UTF-8 con o sin BOM, o Windows-1252) con ; , tab o | como separador.

    Devuelve filas como dict con los encabezados normalizados (ver normalizar()).
    Las filas completamente vacías se descartan.
    """
    texto = leer_texto(ruta)
    lineas = [l for l in texto.splitlines() if l.strip()]
    if not lineas:
        return []
    if delimitador is None:
        cab = lineas[0]
        delimitador = max(";,\t|", key=cab.count)
    lector = csv.reader(io.StringIO("\n".join(lineas)), delimiter=delimitador)
    filas = list(lector)
    encabezados = [normalizar(h) for h in filas[0]]
    salida = []
    for f in filas[1:]:
        if not any(c.strip() for c in f):
            continue
        f = f + [""] * (len(encabezados) - len(f))
        salida.append({h: f[i].strip() for i, h in enumerate(encabezados) if h})
    return salida


def columna(fila: dict, *alias: str, obligatorio: bool = True, defecto=""):
    """Busca la primera columna existente entre varios alias (ya normalizados o no)."""
    for a in alias:
        k = normalizar(a)
        if k in fila:
            return fila[k]
    if obligatorio:
        raise ErrorDatos(f"Falta la columna {alias[0]!r} (alias aceptados: {', '.join(alias)}). "
                         f"Columnas presentes: {', '.join(fila)}")
    return defecto


def escribir_csv(ruta, filas: list[dict], campos: list[str] | None = None) -> Path:
    """Escribe CSV con ';' y UTF-8 con BOM, que Excel en español abre directamente."""
    ruta = Path(ruta)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    if campos is None:
        campos = list(filas[0]) if filas else []
    with ruta.open("w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=campos, delimiter=";", extrasaction="ignore")
        w.writeheader()
        w.writerows(filas)
    return ruta


# ---------------------------------------------------------------- parámetros normativos
def cargar_parametros(area: str, directorio=None) -> dict:
    """Carga parametros/<area>.json validando su estructura.

    Cada parámetro es un objeto con: valor, norma, fuente_url, verificado_el, estado
    ('verificado' | 'por_verificar') y, opcionalmente, unidad, vigencia_desde,
    vigencia_hasta y nota.
    """
    ruta = Path(directorio or DIR_PARAMETROS) / f"{area}.json"
    if not ruta.exists():
        raise ErrorDatos(f"No existe el archivo de parámetros {ruta}")
    datos = json.loads(ruta.read_text(encoding="utf-8"))
    for nombre, p in datos.get("parametros", {}).items():
        if not isinstance(p, dict) or "valor" not in p:
            raise ErrorDatos(f"Parámetro {area}.{nombre}: falta 'valor'")
        if p.get("estado") not in ESTADOS_PARAMETRO:
            raise ErrorDatos(f"Parámetro {area}.{nombre}: 'estado' debe ser uno de {ESTADOS_PARAMETRO}")
    return datos


def parametro(datos: dict, nombre: str, advertencias: list | None = None):
    """Devuelve el valor de un parámetro. Si no está verificado, deja una advertencia
    '[VERIFICAR: ...]' en la lista entregada; si el valor es null, se detiene."""
    params = datos.get("parametros", {})
    if nombre not in params:
        raise ErrorDatos(f"Parámetro inexistente: {datos.get('area', '?')}.{nombre}")
    p = params[nombre]
    if p["valor"] is None:
        raise ErrorDatos(f"[VERIFICAR: {datos.get('area', '?')}.{nombre} no tiene valor cargado; "
                         f"fuente necesaria: {p.get('norma') or p.get('fuente_url') or 'fuente oficial'}]")
    if p["estado"] != "verificado" and advertencias is not None:
        muestra = str(p["valor"])
        if len(muestra) > 60:
            muestra = muestra[:57] + "..."
        aviso = (f"[VERIFICAR: parámetro {datos.get('area', '?')}.{nombre} = {muestra} "
                 f"no confirmado en fuente oficial ({p.get('norma', 'sin norma')})]")
        if aviso not in advertencias:
            advertencias.append(aviso)
    return p["valor"]


# ---------------------------------------------------------------- salida estándar
def emitir(resultado: dict, salida_dir=None, nombre: str = "resultado.json") -> int:
    """Imprime el JSON de resultado, lo guarda en <salida>/<nombre> y devuelve el código
    de salida: 0 si resultado['ok'] es verdadero, 1 en caso contrario."""
    resultado.setdefault("ok", True)
    resultado.setdefault("advertencias", [])
    texto = json.dumps(resultado, ensure_ascii=False, indent=2, default=str)
    if salida_dir:
        d = Path(salida_dir)
        d.mkdir(parents=True, exist_ok=True)
        (d / nombre).write_text(texto + "\n", encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8") if hasattr(sys.stdout, "reconfigure") else None
    print(texto)
    return SALIDA_OK if resultado["ok"] else SALIDA_INCONSISTENCIA


def ejecutar(main) -> None:
    """Envoltorio para `if __name__ == '__main__'`: convierte ErrorDatos en salida 2."""
    try:
        sys.exit(main())
    except ErrorDatos as e:
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8")
        print(json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False, indent=2))
        sys.exit(SALIDA_ERROR)
