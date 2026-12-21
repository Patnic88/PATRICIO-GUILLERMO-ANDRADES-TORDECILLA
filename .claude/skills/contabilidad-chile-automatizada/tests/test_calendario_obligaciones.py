"""Pruebas de calendario_obligaciones.py.

Las fechas esperadas se calcularon a mano con el calendario de 2027:
1 de enero de 2027 = viernes; 10-01 domingo; 20-02 sábado; 12-06 sábado; 20-06 domingo;
29-03 lunes; 30-04 viernes. Los feriados usados son SINTÉTICOS (no son el calendario oficial).
Las reglas se prueban con un calendario.json propio de la prueba, para que no dependan
de los parámetros reales del skill.
"""
import contextlib, io, json, sys, tempfile, unittest
from datetime import date
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "scripts"))
import calendario_obligaciones as co
import comunes as c


def _p(valor, estado="verificado"):
    return {"valor": valor, "norma": "norma de prueba", "fuente_url": "", "verificado_el": None, "estado": estado}


def _cl(campo, *en):
    return {"campo": campo, "en": list(en)}


REGLAS = {
    "area": "calendario",
    "corrimiento": {"norma": "regla de prueba", "estado": "verificado"},
    "regimenes": {"14A": ["general"], "14D3": ["pro_pyme_general"], "14D8": ["transparente"],
                  "PRESUNTA": ["renta_presunta"], "SEGUNDA": []},
    "parametros": {
        "dia12": _p(12), "dia20": _p(20), "dia13": _p(13), "dia15": _p(15, "por_verificar"),
        "dj_a_2027": _p("2027-03-29"), "dj_b_2027": _p(None, "por_verificar"),
        "f22_2027": _p("2027-05-01", "por_verificar"),
    },
    "obligaciones": [
        {"id": "f29_12", "nombre": "F29 día 12", "organismo": "SII", "norma": "n", "periodicidad": "mensual",
         "parametro_dia": "dia12", "corrimiento": "habil_siguiente", "estado": "verificado",
         "condicion": {"todas": [_cl("facturador_electronico", "no")],
                       "alguna": [_cl("declara_iva", "si"), _cl("regimen", "14D3")]}},
        {"id": "f29_20", "nombre": "F29 día 20", "organismo": "SII", "norma": "n", "periodicidad": "mensual",
         "parametro_dia": "dia20", "corrimiento": "habil_siguiente", "estado": "verificado",
         "condicion": {"todas": [_cl("facturador_electronico", "si")]}},
        {"id": "cotiz", "nombre": "Cotizaciones día 13", "organismo": "Previred", "norma": "n",
         "periodicidad": "mensual", "parametro_dia": "dia13", "corrimiento": "ninguno", "estado": "verificado",
         "condicion": {"todas": [_cl("tiene_trabajadores", "si")]}},
        {"id": "lre", "nombre": "LRE", "organismo": "DT", "norma": "n", "periodicidad": "mensual",
         "parametro_dia": "dia15", "corrimiento": "habil_siguiente", "estado": "verificado",
         "condicion": {"todas": [_cl("tiene_trabajadores", "si")]}},
        {"id": "dj_a", "nombre": "DJ A", "organismo": "SII", "norma": "n", "periodicidad": "anual",
         "fechas_por_anio": {"2027": "dj_a_2027"}, "corrimiento": "ninguno", "estado": "verificado",
         "ventana_busqueda": {"desde": "02-01", "hasta": "07-31"},
         "condicion": {"todas": [_cl("tiene_trabajadores", "si")]}},
        {"id": "dj_b", "nombre": "DJ B", "organismo": "SII", "norma": "n", "periodicidad": "anual",
         "fechas_por_anio": {"2027": "dj_b_2027"}, "corrimiento": "ninguno", "estado": "por_verificar",
         "ventana_busqueda": {"desde": "02-01", "hasta": "07-31"},
         "condicion": {"todas": [_cl("regimen", "14A")]}},
        {"id": "f22", "nombre": "F22", "organismo": "SII", "norma": "n", "periodicidad": "anual",
         "fechas_por_anio": {"2027": "f22_2027"}, "corrimiento": "habil_siguiente", "estado": "verificado",
         "ventana_busqueda": {"desde": "04-01", "hasta": "05-31"}, "condicion": {}},
    ],
}

# RUT con dígito verificador válido (módulo 11) y nombres ficticios.
CLIENTES = (
    "RUT;Razón Social;Régimen;Tiene trabajadores;Declara IVA;Facturador electrónico\n"
    "76.543.210-3;Comercial Los Aromos SpA;Pro Pyme General;SI;si;Sí\n"      # A: F29 día 20, con trabajadores
    "15432876-9;Agrícola Pérez, Rojas y Cía.;renta presunta;no;si;no\n"       # B: F29 día 12, sin trabajadores
    ";;;;;\n"                                                                 # fila vacía: se descarta
    "76987654-5;Inversiones Cerro Alto S.A.;14A;no;no;no\n"                   # C: sin F29; DJ B sin fecha
)
FERIADOS = "fecha;nombre\n21/06/2027;Feriado sintético\n\n2027-05-03;Otro feriado sintético\n"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        (self.d / "param").mkdir()
        (self.d / "param" / "calendario.json").write_text(json.dumps(REGLAS, ensure_ascii=False), encoding="utf-8")
        (self.d / "clientes.csv").write_bytes(CLIENTES.encode("cp1252"))   # como lo exporta Excel en Windows
        (self.d / "feriados.csv").write_text(FERIADOS, encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def correr(self, *extra, clientes="clientes.csv"):
        args = ["--clientes", str(self.d / clientes), "--parametros", str(self.d / "param"),
                "--salida", str(self.d / "out"), *extra]
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            codigo = co.main(args)
        return codigo, json.loads(buf.getvalue())

    def filas(self):
        return c.leer_csv(self.d / "out" / "calendario.csv")


class TestCorrimiento(unittest.TestCase):
    def test_fin_de_semana_y_feriado(self):
        fer = {date(2027, 6, 21)}
        self.assertEqual(co.correr(date(2027, 6, 12), set(), "habil_siguiente"), date(2027, 6, 14))  # sábado -> lunes
        self.assertEqual(co.correr(date(2027, 6, 20), set(), "habil_siguiente"), date(2027, 6, 21))  # domingo -> lunes
        self.assertEqual(co.correr(date(2027, 6, 20), fer, "habil_siguiente"), date(2027, 6, 22))    # lunes feriado -> martes
        self.assertEqual(co.correr(date(2027, 6, 15), fer, "habil_siguiente"), date(2027, 6, 15))    # martes hábil
        self.assertEqual(co.correr(date(2027, 6, 13), fer, "ninguno"), date(2027, 6, 13))            # domingo, sin corrimiento
        with self.assertRaises(c.ErrorDatos):
            co.correr(date(2027, 6, 13), fer, "otro")

    def test_condiciones(self):
        cli = {"regimen": "14D3", "declara_iva": "no", "facturador_electronico": "no"}
        cond = {"todas": [_cl("facturador_electronico", "no")],
                "alguna": [_cl("declara_iva", "si"), _cl("regimen", "14D3")]}
        self.assertTrue(co.cumple(cli, cond))
        self.assertFalse(co.cumple({**cli, "regimen": "14A"}, cond))
        self.assertFalse(co.cumple({**cli, "facturador_electronico": "si"}, cond))
        self.assertTrue(co.cumple(cli, {}))


class TestCalendario(Base):
    def test_junio_con_feriados(self):
        # Rango 01-06 a 30-06-2027, período tributario 2027-05.
        #  A: F29 día 20 = domingo 20 -> lunes 21 feriado -> martes 22; cotizaciones 13 (domingo, NO se corre);
        #     LRE 15 (martes).   B: F29 día 12 = sábado -> lunes 14.
        #  C (14A): ningún vencimiento; su DJ B no tiene fecha cargada y junio está dentro de la ventana de
        #     búsqueda (febrero a julio) -> un faltante [VERIFICAR] y código de salida 1.
        codigo, r = self.correr("--desde", "2027-06-01", "--hasta", "2027-06-30",
                                "--feriados", str(self.d / "feriados.csv"), "--hoy", "2027-06-10", "--proximos", "5")
        self.assertEqual(codigo, 1)
        self.assertFalse(r["ok"])
        self.assertEqual(len(r["faltantes"]), 1)
        self.assertIn("'DJ B'", r["faltantes"][0])
        esperado = [("2027-06-13", "76543210-3", "Cotizaciones día 13", "no", "verificado"),
                    ("2027-06-14", "15432876-9", "F29 día 12", "si", "verificado"),
                    ("2027-06-15", "76543210-3", "LRE", "no", "por_verificar"),
                    ("2027-06-22", "76543210-3", "F29 día 20", "si", "verificado")]
        obtenido = [(f["fecha"], f["rut"], f["obligacion"], f["corrida"], f["estado_verificacion"]) for f in self.filas()]
        self.assertEqual(obtenido, esperado)
        self.assertEqual(self.filas()[1]["cliente"], "Agrícola Pérez, Rojas y Cía.")
        self.assertEqual({f["periodo"] for f in self.filas()}, {"2027-05"})
        self.assertEqual(r["cuadratura"]["total_vencimientos"], 4)
        self.assertTrue(r["cuadratura"]["cuadra"])
        # Próximos 5 días desde el jueves 10-06: hasta el 15-06 inclusive -> 13, 14 y 15.
        self.assertEqual([(v["fecha"], v["días_restantes"]) for v in r["proximos"]["vencimientos"]],
                         [("2027-06-13", 3), ("2027-06-14", 4), ("2027-06-15", 5)])
        # Cliente C no tiene vencimientos en junio: se avisa.
        self.assertTrue(any("Inversiones Cerro Alto" in a and "sin ningún vencimiento" in a for a in r["advertencias"]))
        # El parámetro por_verificar (día 15) deja su marca.
        self.assertTrue(any("calendario.dia15" in a for a in r["advertencias"]))

    def test_sin_feriados_advierte_y_no_corre_feriado(self):
        codigo, r = self.correr("--desde", "2027-06-01", "--hasta", "2027-06-30")
        self.assertEqual(codigo, 1)                        # por el faltante de DJ B, igual que arriba
        self.assertTrue(any("NO se consideraron feriados" in a for a in r["advertencias"]))
        f29 = [f for f in self.filas() if f["obligacion"] == "F29 día 20"]
        self.assertEqual(f29[0]["fecha"], "2027-06-21")   # sin el feriado, el domingo 20 pasa al lunes 21

    def test_anuales_y_faltantes(self):
        # Rango 22-03 a 31-05-2027.
        #  Mensuales de A: abril -> cotiz 13-04, LRE 15-04, F29 20-04; mayo -> cotiz 13-05, LRE 17-05 (15 es sábado),
        #                  F29 20-05. (Marzo: 13, 15 y 20->22... el F29 de marzo vence sábado 20 -> lunes 22: entra.)
        #  Mensuales de B: F29 12-04 y 12-05.
        #  Anuales: DJ A 29-03 (solo A, tiene trabajadores); F22 01-05 sábado -> lunes 03 feriado -> martes 04, para A, B y C.
        #  DJ B (cliente C, 14A): fecha null -> faltante y código 1.
        codigo, r = self.correr("--desde", "2027-03-22", "--hasta", "2027-05-31",
                                "--feriados", str(self.d / "feriados.csv"))
        self.assertEqual(codigo, 1)
        self.assertFalse(r["ok"])
        self.assertFalse(r["completo"])
        self.assertEqual(len(r["faltantes"]), 1)
        self.assertIn("[VERIFICAR: no está cargada la fecha 2027 de 'DJ B'", r["faltantes"][0])
        fechas = lambda nombre: sorted((f["fecha"], f["rut"]) for f in self.filas() if f["obligacion"] == nombre)
        self.assertEqual(fechas("DJ A"), [("2027-03-29", "76543210-3")])
        self.assertEqual(fechas("F22"), [("2027-05-04", "15432876-9"), ("2027-05-04", "76543210-3"),
                                         ("2027-05-04", "76987654-5")])
        self.assertEqual(fechas("F29 día 20"), [("2027-03-22", "76543210-3"), ("2027-04-20", "76543210-3"),
                                                ("2027-05-20", "76543210-3")])
        self.assertEqual(fechas("F29 día 12"), [("2027-04-12", "15432876-9"), ("2027-05-12", "15432876-9")])
        self.assertEqual(fechas("LRE"), [("2027-04-15", "76543210-3"), ("2027-05-17", "76543210-3")])
        self.assertEqual(fechas("Cotizaciones día 13"), [("2027-04-13", "76543210-3"), ("2027-05-13", "76543210-3")])
        # 1 + 3 + 3 + 2 + 2 + 2 = 13 vencimientos.
        self.assertEqual(r["vencimientos"], 13)
        self.assertEqual(sum(r["por_obligacion"].values()), 13)
        # F22 usa un parámetro por_verificar; DJ A está verificada.
        estados = {f["obligacion"]: f["estado_verificacion"] for f in self.filas()}
        self.assertEqual(estados["F22"], "por_verificar")
        self.assertEqual(estados["DJ A"], "verificado")
        self.assertEqual({f["periodo"] for f in self.filas() if f["obligacion"] == "F22"}, {"AT 2027"})

    def test_anio_sin_fechas_cargadas(self):
        # En 2028 no hay ninguna fecha anual cargada. Rango 01-03 a 30-04-2028: DJ A (A), DJ B (C) y F22 (todos)
        # caen en su ventana de búsqueda -> tres faltantes, ningún evento anual inventado.
        codigo, r = self.correr("--desde", "2028-03-01", "--hasta", "2028-04-30")
        self.assertEqual(codigo, 1)
        self.assertEqual(len(r["faltantes"]), 3)
        self.assertFalse([f for f in self.filas() if f["periodo"].startswith("AT")])
        # Fuera de la ventana de búsqueda (enero) no se reclama la fecha.
        codigo, r = self.correr("--desde", "2028-01-01", "--hasta", "2028-01-31")
        self.assertEqual(codigo, 0)
        self.assertEqual(r["faltantes"], [])

    def test_cambio_de_anio(self):
        # Enero de 2027, período 2026-12. A: cotiz miércoles 13, LRE viernes 15, F29 miércoles 20. B: F29 martes 12.
        codigo, r = self.correr("--desde", "2027-01-01", "--hasta", "2027-01-31")
        self.assertEqual(codigo, 0)
        self.assertEqual([(f["fecha"], f["obligacion"], f["periodo"]) for f in self.filas()],
                         [("2027-01-12", "F29 día 12", "2026-12"), ("2027-01-13", "Cotizaciones día 13", "2026-12"),
                          ("2027-01-15", "LRE", "2026-12"), ("2027-01-20", "F29 día 20", "2026-12")])


class TestCasosBorde(Base):
    """Casos borde agregados en la revisión. Fechas calculadas a mano:
    31-12-2026 jueves; 01-01-2027 viernes; 02 y 03-01-2027 sábado y domingo; 04-01-2027 lunes;
    28-02-2027 domingo; 01-03-2027 lunes; 2028 es bisiesto y el 29-02-2028 cae martes."""

    def _reglas(self, parametros, obligaciones, corrimiento=None):
        reglas = {**REGLAS, "parametros": {**REGLAS["parametros"], **parametros}, "obligaciones": obligaciones}
        if corrimiento:
            reglas["corrimiento"] = corrimiento
        (self.d / "param" / "calendario.json").write_text(json.dumps(reglas, ensure_ascii=False), encoding="utf-8")

    @staticmethod
    def _mensual(id_, param, organismo="SII", corrimiento="habil_siguiente"):
        return {"id": id_, "nombre": id_, "organismo": organismo, "norma": "n", "periodicidad": "mensual",
                "parametro_dia": param, "corrimiento": corrimiento, "estado": "verificado", "condicion": {}}

    def test_dia_inexistente_en_febrero_y_bisiesto(self):
        # Día 30: febrero no lo tiene -> último día del mes.
        #  2028 (bisiesto): 29-02-2028, martes, no se corre; período 2028-01. Tres clientes -> 3 filas.
        #  2027: 28-02-2027 es domingo -> lunes 01-03-2027 (corrida). El 30-03-2027 queda fuera del rango.
        #        El rango parte el 02-02 porque el sábado 30-01-2027 se corre al lunes 01-02-2027.
        self._reglas({"dia30": _p(30)}, [self._mensual("m30", "dia30")])
        codigo, r = self.correr("--desde", "2028-02-01", "--hasta", "2028-02-29", "--hoy", "2028-02-01", "--proximos", "5")
        self.assertEqual(codigo, 0)
        self.assertEqual({(f["fecha"], f["fecha_nominal"], f["corrida"], f["periodo"]) for f in self.filas()},
                         {("2028-02-29", "2028-02-29", "no", "2028-01")})
        self.assertEqual(r["vencimientos"], 3)
        codigo, r = self.correr("--desde", "2027-02-02", "--hasta", "2027-03-05", "--hoy", "2027-02-02", "--proximos", "5")
        self.assertEqual({(f["fecha"], f["fecha_nominal"], f["corrida"], f["periodo"]) for f in self.filas()},
                         {("2027-03-01", "2027-02-28", "si", "2027-01")})
        self.assertEqual(r["vencimientos"], 3)

    def test_31_de_diciembre_inhabil_solo_para_el_organismo_declarado(self):
        # Día 31, dos reglas iguales salvo el organismo. Con 12-31 inhábil para el SII y el 01-01-2027 feriado:
        #  SII: jueves 31-12-2026 -> viernes 01-01 (feriado) -> sábado 02 -> domingo 03 -> lunes 04-01-2027.
        #  DT : jueves 31-12-2026 es hábil, no se corre y queda fuera del rango 01-01 a 10-01-2027.
        # El vencimiento nominal de diciembre corresponde al período 2026-11. El 31-01-2027 queda fuera del rango.
        self._reglas({"dia31": _p(31)},
                     [self._mensual("sii31", "dia31"), self._mensual("dt31", "dia31", organismo="DT")],
                     {"norma": "regla de prueba", "estado": "verificado",
                      "inhabiles_mm_dd_por_organismo": {"SII": ["12-31"]}})
        (self.d / "f.csv").write_text("fecha\n2027-01-01\n", encoding="utf-8")
        codigo, r = self.correr("--desde", "2027-01-01", "--hasta", "2027-01-10", "--feriados", str(self.d / "f.csv"),
                                "--hoy", "2027-01-01", "--proximos", "3")
        self.assertEqual(codigo, 0)
        self.assertEqual({(f["fecha"], f["fecha_nominal"], f["id_obligacion"], f["periodo"], f["corrida"])
                          for f in self.filas()}, {("2027-01-04", "2026-12-31", "sii31", "2026-11", "si")})
        self.assertEqual(r["vencimientos"], 3)                      # tres clientes, una sola regla
        self.assertEqual(r["cuadratura"]["fechas_fuera_de_rango"], 0)
        self.assertEqual(r["cuadratura"]["filas_en_calendario_csv"], 3)
        # Próximos 3 días desde el 01-01: hasta el 04-01 inclusive -> un grupo con 3 clientes, a 3 días.
        self.assertEqual([(v["fecha"], v["días_restantes"], v["n_clientes"]) for v in r["proximos"]["vencimientos"]],
                         [("2027-01-04", 3, 3)])

    def test_fecha_anual_de_fin_de_anio_que_se_corre_a_enero(self):
        # Fecha anual 31-12-2026 (año 2026) del SII: se corre al viernes 01-01-2027 (sin archivo de feriados).
        # Con rango enero de 2027 debe aparecer, con período "AT 2026", y no debe reclamarse la fecha 2027
        # porque la ventana de búsqueda (diciembre) no toca enero.
        anual = {"id": "anual", "nombre": "Anual", "organismo": "SII", "norma": "n", "periodicidad": "anual",
                 "fechas_por_anio": {"2026": "fin2026"}, "corrimiento": "habil_siguiente", "estado": "verificado",
                 "ventana_busqueda": {"desde": "12-01", "hasta": "12-31"},
                 "condicion": {"todas": [_cl("regimen", "14A")]}}
        self._reglas({"fin2026": _p("2026-12-31")}, [anual],
                     {"norma": "n", "estado": "verificado", "inhabiles_mm_dd_por_organismo": {"SII": ["12-31"]}})
        codigo, r = self.correr("--desde", "2027-01-01", "--hasta", "2027-01-31", "--hoy", "2027-01-01", "--proximos", "1")
        self.assertEqual(codigo, 0)
        self.assertEqual([(f["fecha"], f["rut"], f["periodo"], f["fecha_nominal"]) for f in self.filas()],
                         [("2027-01-01", "76987654-5", "AT 2026", "2026-12-31")])
        self.assertEqual(r["faltantes"], [])

    def test_parametros_mal_editados_detienen_el_proceso(self):
        casos = [
            ({"dia30": _p(32)}, [self._mensual("m", "dia30")], "entre 1 y 31"),                 # día imposible
            ({"dia30": _p("12")}, [self._mensual("m", "dia30")], "entre 1 y 31"),               # texto en vez de número
            ({"mal": _p("2028-03-29")},                                                         # fecha de otro año
             [{"id": "a", "nombre": "A", "organismo": "SII", "norma": "n", "periodicidad": "anual",
               "fechas_por_anio": {"2027": "mal"}, "corrimiento": "ninguno", "estado": "verificado", "condicion": {}}],
             "otro año"),
            ({}, [self._mensual("m", "dia12"), self._mensual("m", "dia20")], "repetido"),       # id duplicado
            ({}, [{**self._mensual("m", "dia12"), "condicion": {"todas": [_cl("facturador", "si")]}}],
             "cláusula inválida"),                                                              # campo mal escrito
            ({}, [{k: v for k, v in self._mensual("m", "dia12").items() if k != "organismo"}], "faltan las claves"),
        ]
        for parametros, obligaciones, texto in casos:
            self._reglas(parametros, obligaciones)
            with self.assertRaises(c.ErrorDatos) as e:
                self.correr("--desde", "2027-01-01", "--hasta", "2027-12-31")
            self.assertIn(texto, str(e.exception))

    def test_resumen_de_proximos_fuera_del_rango_se_advierte(self):
        # Rango enero de 2027 (vencimientos: 12, 13, 15 y 20; ver test_cambio_de_anio).
        # Hoy 21-12-2026 + 15 días = 05-01-2027: ningún vencimiento y la ventana empieza antes del rango -> aviso.
        codigo, r = self.correr("--desde", "2027-01-01", "--hasta", "2027-01-31", "--hoy", "2026-12-21")
        self.assertEqual(codigo, 0)
        self.assertEqual(r["proximos"]["vencimientos"], [])
        self.assertTrue(any("no queda completo dentro del rango" in a for a in r["advertencias"]))
        # Hoy 10-01-2027 + 5 días = 15-01: dentro del rango -> sin aviso; vencen el 12 (2 días), 13 (3) y 15 (5).
        codigo, r = self.correr("--desde", "2027-01-01", "--hasta", "2027-01-31", "--hoy", "10-01-2027", "--proximos", "5")
        self.assertFalse(any("no queda completo dentro del rango" in a for a in r["advertencias"]))
        self.assertEqual([(v["fecha"], v["días_restantes"]) for v in r["proximos"]["vencimientos"]],
                         [("2027-01-12", 2), ("2027-01-13", 3), ("2027-01-15", 5)])

    def test_csv_con_comas_bom_y_rut_con_k(self):
        # Exportación con coma, BOM, encabezados con tildes y mayúsculas, nombre entre comillas con coma,
        # RUT con dígito K en minúscula. DV de 10.000.013 a mano: 3*2+1*3+0+0+0+0+0*2+1*3 = 12; 11 - (12 mod 11) = 10 -> K.
        texto = ('\ufeffRUT,Razón Social,RÉGIMEN,Declara IVA,Facturador Electrónico\r\n'
                 '10.000.013-k,"Soto, Vera y Cía. Ltda.",Transparente,X,NO\r\n'
                 ',,,,\r\n')
        (self.d / "comas.csv").write_text(texto, encoding="utf-8")
        codigo, r = self.correr("--desde", "2027-01-01", "--hasta", "2027-01-31", "--hoy", "2027-01-01",
                                clientes="comas.csv")
        self.assertEqual(codigo, 0)
        self.assertEqual(r["clientes"], 1)
        # 14D8 con IVA y sin facturación electrónica: F29 día 12 (martes 12-01-2027) y F22 fuera de rango.
        self.assertEqual([(f["fecha"], f["rut"], f["cliente"], f["obligacion"]) for f in self.filas()],
                         [("2027-01-12", "10000013-K", "Soto, Vera y Cía. Ltda.", "F29 día 12")])

    def test_rango_de_un_dia_y_sin_vencimientos(self):
        # Un solo día que sí tiene vencimiento (miércoles 13-01-2027, cotizaciones de A) y otro que no tiene.
        codigo, r = self.correr("--desde", "2027-01-13", "--hasta", "2027-01-13", "--hoy", "2027-01-13", "--proximos", "0")
        self.assertEqual(codigo, 0)
        self.assertEqual([(f["fecha"], f["obligacion"]) for f in self.filas()], [("2027-01-13", "Cotizaciones día 13")])
        codigo, r = self.correr("--desde", "2027-01-14", "--hasta", "2027-01-14", "--hoy", "2027-01-14", "--proximos", "0")
        self.assertEqual(codigo, 0)
        self.assertEqual(r["vencimientos"], 0)
        self.assertEqual(self.filas(), [])
        texto = (self.d / "out" / "calendario.ics").read_text(encoding="utf-8")
        self.assertEqual(texto.count("BEGIN:VEVENT"), 0)
        self.assertTrue(r["cuadratura"]["cuadra"])


class TestIcs(Base):
    def test_ics_agrupado_y_por_cliente(self):
        # 22-03 a 31-05 (ver test_anuales_y_faltantes): 13 vencimientos; agrupados por fecha y obligación son 11
        # (los tres F22 del 04-05 forman un solo evento).
        self.correr("--desde", "2027-03-22", "--hasta", "2027-05-31", "--feriados", str(self.d / "feriados.csv"),
                    "--aviso-dias", "2")
        crudo = (self.d / "out" / "calendario.ics").read_bytes()
        texto = crudo.decode("utf-8")
        self.assertTrue(texto.startswith("BEGIN:VCALENDAR\r\nVERSION:2.0\r\n"))
        self.assertTrue(texto.endswith("END:VCALENDAR\r\n"))
        self.assertEqual(texto.count("BEGIN:VEVENT"), 11)
        self.assertEqual(texto.count("END:VEVENT"), 11)
        self.assertEqual(texto.count("TRIGGER:-P2D"), 11)
        self.assertIn("DTSTART;VALUE=DATE:20270504\r\nDTEND;VALUE=DATE:20270505", texto)
        for linea in crudo.split(b"\r\n"):
            self.assertLessEqual(len(linea), 75)
        plano = texto.replace("\r\n ", "")           # deshace el plegado
        self.assertIn("SUMMARY:[VERIFICAR] F22 · AT 2027 (3 cliente(s))", plano)
        self.assertIn("Agrícola Pérez\\, Rojas y Cía. (15432876-9)", plano)   # la coma va escapada
        uids = [l for l in plano.split("\r\n") if l.startswith("UID:")]
        self.assertEqual(len(uids), len(set(uids)))

        codigo, r = self.correr("--desde", "2027-03-22", "--hasta", "2027-05-31", "--ics", "por_cliente",
                                "--aviso-dias", "0", "--feriados", str(self.d / "feriados.csv"))
        texto = (self.d / "out" / "calendario.ics").read_text(encoding="utf-8")
        self.assertEqual(texto.count("BEGIN:VEVENT"), 13)
        self.assertNotIn("VALARM", texto)
        self.assertEqual(r["cuadratura"]["eventos_ics"], 13)

    def test_uid_estable_entre_corridas(self):
        ev = [{"fecha": "2027-01-12", "cliente": "X", "rut": "1-9", "obligación": "F29", "organismo": "SII",
               "norma": "n", "estado_verificación": "verificado", "período": "2026-12",
               "fecha_nominal": "2027-01-12", "corrida": "no", "id_obligación": "f29", "nota": ""}]
        a, n = co.construir_ics(ev, 3, "agrupado", sello="20270101T000000Z")
        b, _ = co.construir_ics(ev, 3, "agrupado", sello="20270101T000000Z")
        self.assertEqual(a, b)
        self.assertEqual(n, 1)


class TestErrores(Base):
    def _clientes(self, texto):
        (self.d / "malo.csv").write_text(texto, encoding="utf-8")

    def test_rut_invalido(self):
        self._clientes("rut;razon_social;regimen\n76.543.210-9;Empresa X;14A\n")
        with self.assertRaises(c.ErrorDatos) as e:
            self.correr("--desde", "2027-01-01", "--hasta", "2027-01-31", clientes="malo.csv")
        self.assertIn("RUT inválido", str(e.exception))

    def test_regimen_desconocido_y_rut_repetido(self):
        self._clientes("rut;razon_social;regimen\n76.543.210-3;Empresa X;14 ter\n")
        with self.assertRaises(c.ErrorDatos):
            self.correr("--desde", "2027-01-01", "--hasta", "2027-01-31", clientes="malo.csv")
        self._clientes("rut;razon_social;regimen\n76.543.210-3;Empresa X;14A\n76543210-3;Empresa X bis;14A\n")
        with self.assertRaises(c.ErrorDatos) as e:
            self.correr("--desde", "2027-01-01", "--hasta", "2027-01-31", clientes="malo.csv")
        self.assertIn("repetido", str(e.exception))

    def test_booleano_invalido_y_rango_invertido(self):
        self._clientes("rut;razon_social;regimen;declara_iva\n76.543.210-3;Empresa X;14A;a veces\n")
        with self.assertRaises(c.ErrorDatos):
            self.correr("--desde", "2027-01-01", "--hasta", "2027-01-31", clientes="malo.csv")
        with self.assertRaises(c.ErrorDatos):
            self.correr("--desde", "2027-02-01", "--hasta", "2027-01-31")

    def test_archivo_inexistente(self):
        with self.assertRaises(c.ErrorDatos):
            self.correr("--desde", "2027-01-01", "--hasta", "2027-01-31", clientes="no_existe.csv")

    def test_columnas_ausentes_usan_defecto(self):
        self._clientes("rut;razon_social;regimen\n76.543.210-3;Empresa X;14D3\n")
        codigo, r = self.correr("--desde", "2027-01-01", "--hasta", "2027-01-31", clientes="malo.csv")
        self.assertEqual(codigo, 0)
        self.assertTrue(any("Columnas ausentes" in a for a in r["advertencias"]))
        # 14D3 sin facturador electrónico: solo F29 día 12 (martes 12-01-2027).
        self.assertEqual([(f["fecha"], f["obligacion"]) for f in self.filas()], [("2027-01-12", "F29 día 12")])


class TestParametrosReales(unittest.TestCase):
    """Coherencia interna de los archivos de parámetros que se distribuyen con el skill."""

    def test_calendario_json(self):
        datos = c.cargar_parametros("calendario")
        ids = [o["id"] for o in datos["obligaciones"]]
        self.assertEqual(len(ids), len(set(ids)))
        for o in datos["obligaciones"]:
            self.assertIn(o["estado"], c.ESTADOS_PARAMETRO)
            self.assertIn(o["corrimiento"], ("habil_siguiente", "ninguno"))
            refs = [o["parametro_dia"]] if o["periodicidad"] == "mensual" else list(o["fechas_por_anio"].values())
            for ref in refs:
                self.assertIn(ref, datos["parametros"], o["id"])
        for nombre, p in datos["parametros"].items():
            if p["estado"] == "verificado":
                self.assertTrue(p["fuente_url"].startswith("https://"), nombre)
                self.assertTrue(p["verificado_el"], nombre)
                self.assertIsNotNone(p["valor"], nombre)

    def test_renta_json(self):
        datos = c.cargar_parametros("renta")
        for nombre, p in datos["parametros"].items():
            if p["estado"] == "verificado":
                self.assertTrue(p["fuente_url"].startswith("https://"), nombre)
                self.assertTrue(p["verificado_el"], nombre)

    def test_ejemplo_de_clientes_corre(self):
        with tempfile.TemporaryDirectory() as d:
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                codigo = co.main(["--clientes", str(RAIZ / "assets" / "ejemplos" / "clientes_ejemplo.csv"),
                                  "--desde", "2027-01-01", "--hasta", "2027-01-31", "--salida", d])
            r = json.loads(buf.getvalue())
            self.assertEqual(codigo, 0)
            self.assertEqual(r["clientes"], 6)
            self.assertTrue(r["cuadratura"]["cuadra"])


    def test_ejemplo_mayo_2027_calculado_a_mano(self):
        # Mayo de 2027 con los parámetros reales (01-05 sábado; 10 lunes; 12 miércoles; 13 jueves; 15 sábado; 20 jueves).
        #  F29 día 12: Pérez (presunta), Quillay (14D3 sin facturación electrónica), Rosa Fuentes -> 3
        #  F29 día 20: Los Aromos, Ñandú, Cerro Alto -> 3
        #  Cotizaciones día 10: Quillay -> 1.   Cotizaciones día 13 (electrónico): Aromos, Ñandú, Cerro Alto -> 3
        #  LRE día 15, sin corrimiento (queda el sábado 15): los 4 empleadores -> 4.   Total 14.
        # Si se cargan fechas de DJ que venzan en mayo de 2027, este total debe recalcularse.
        with tempfile.TemporaryDirectory() as d:
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                co.main(["--clientes", str(RAIZ / "assets" / "ejemplos" / "clientes_ejemplo.csv"),
                         "--desde", "2027-05-01", "--hasta", "2027-05-31", "--hoy", "2027-05-01", "--salida", d])
            r = json.loads(buf.getvalue())
            filas = c.leer_csv(Path(d) / "calendario.csv")
        self.assertEqual(r["vencimientos"], 14)
        por_id = {}
        for f in filas:
            por_id.setdefault(f["id_obligacion"], set()).add(f["fecha"])
        self.assertEqual(por_id, {"f29_dia12": {"2027-05-12"}, "f29_dia20": {"2027-05-20"},
                                  "cotizaciones_declaracion": {"2027-05-10"},
                                  "cotizaciones_pago_electronico": {"2027-05-13"}, "lre": {"2027-05-15"}})

    def test_dj_1947_solo_regimen_transparente(self):
        datos = c.cargar_parametros("calendario")
        for o in datos["obligaciones"]:
            if o["id"].startswith("dj_1947"):
                regimenes = [cl["en"] for cl in o["condicion"]["todas"] if cl["campo"] == "regimen"]
                self.assertEqual(regimenes, [["14D8"]], o["id"])

if __name__ == "__main__":
    unittest.main()
