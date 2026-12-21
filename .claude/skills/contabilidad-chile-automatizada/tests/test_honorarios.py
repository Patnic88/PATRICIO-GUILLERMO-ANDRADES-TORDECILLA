"""Pruebas de scripts/honorarios.py. Valores esperados calculados a mano con la tabla de
tasas de parametros/honorarios.json (2025: 14,5%; 2026: 15,25%; 2027: 16%; 2028: 17%)."""
import json
import subprocess
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "scripts"))
import comunes as c
import honorarios as h

EJEMPLO = RAIZ / "assets" / "ejemplos" / "boletas_honorarios_ejemplo.csv"


def tabla():
    return c.cargar_parametros("honorarios")["parametros"]["tasas_retencion"]["valor"]


class TestTasas(unittest.TestCase):
    def test_tasa_por_anio(self):
        t = tabla()
        self.assertEqual(h.tasa_para(2018, t), Decimal("0.1"))
        self.assertEqual(h.tasa_para(2020, t), Decimal("0.1075"))
        self.assertEqual(h.tasa_para(2025, t), Decimal("0.145"))
        self.assertEqual(h.tasa_para(2026, t), Decimal("0.1525"))
        self.assertEqual(h.tasa_para(2027, t), Decimal("0.16"))
        self.assertEqual(h.tasa_para(2028, t), Decimal("0.17"))
        self.assertEqual(h.tasa_para(2030, t), Decimal("0.17"))

    def test_bruto_desde_liquido(self):
        # 847.500 / (1 - 0,1525) = 1.000.000
        self.assertEqual(h.bruto_desde_liquido(847500, Decimal("0.1525")), 1000000)
        # 500.000 / 0,84 = 595.238,095 -> 595.238
        self.assertEqual(h.bruto_desde_liquido(500000, Decimal("0.16")), 595238)

    def test_conversion_puntual(self):
        r = h.convertir("500.000", "liquido", "15/03/2027")
        self.assertEqual((r["bruto"], r["retencion"], r["liquido"]), (595238, 95238, 500000))
        r = h.convertir("1.000.000", "bruto", "2025-06-30")
        self.assertEqual((r["bruto"], r["retencion"], r["liquido"]), (1000000, 145000, 855000))


class TestEjemplo(unittest.TestCase):
    def test_periodo_noviembre(self):
        with tempfile.TemporaryDirectory() as d:
            r = h.procesar(EJEMPLO, "recibidas", "2026-11", d)
            self.assertTrue(r["ok"])
            self.assertEqual((r["boletas_vigentes"], r["boletas_anuladas"]), (3, 1))
            # Vigentes: 1.000.000 + 350.000 + 200.000; retenido 152.500 + 53.375 + 0
            self.assertEqual(r["totales"], {"bruto": 1550000, "retencion": 205875, "liquido": 1344125})
            self.assertEqual(r["f29"]["monto_a_declarar"], 205875)
            self.assertEqual(r["f29"]["codigo"], 151)
            self.assertEqual(r["bruto_sin_retencion"], 200000)
            self.assertEqual(r["anuladas"][0]["folio"], "103")
            asiento = c.leer_csv(Path(d) / "asiento_honorarios.csv")
            self.assertEqual([(f["cuenta"], f["debe"], f["haber"]) for f in asiento],
                             [("5203", "1550000", "0"), ("2107", "0", "205875"), ("2102", "0", "1344125")])
            self.assertEqual(asiento[0]["fecha"], "2026-11-30")
            pres = c.leer_csv(Path(d) / "resumen_prestador.csv")
            self.assertEqual([p["rut"] for p in pres], ["11111111-1", "22222222-2", "12345678-5"])

    def test_todos_los_periodos_usa_tasa_del_anio_de_cada_boleta(self):
        with tempfile.TemporaryDirectory() as d:
            r = h.procesar(EJEMPLO, "recibidas", None, d)
            self.assertTrue(r["ok"])   # la boleta de 2025 retuvo 14,5% (72.500) y es correcta
            self.assertEqual(r["f29"]["por_periodo"], {"2025-12": 72500, "2026-11": 205875})
            self.assertEqual(r["totales"]["bruto"], 2050000)
            self.assertEqual(len({f["comprobante"] for f in c.leer_csv(Path(d) / "asiento_honorarios.csv")}), 2)


class TestCasos(unittest.TestCase):
    def correr(self, texto, tipo="recibidas", periodo=None, codificacion="utf-8"):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "b.csv"
            p.write_bytes(texto.encode(codificacion))
            r = h.procesar(p, tipo, periodo, Path(d) / "o")
            return r, c.leer_csv(Path(d) / "o" / "boletas_procesadas.csv"), \
                c.leer_csv(Path(d) / "o" / "asiento_honorarios.csv")

    def test_plantilla_solo_bruto_o_solo_liquido(self):
        # Formato de la plantilla de informes-financieros-sii, separado por comas.
        txt = ("fecha,periodo,rut_emisor,nombre_emisor,bruto,retencion,liquido,estado\n"
               "2027-01-10,2027-01,11111111-1,Ana,300000,,,\n"       # 16%: 48.000 / 252.000
               "2027-01-20,2027-01,22222222-2,Bruno,,,420000,\n"     # 420.000 / 0,84 = 500.000; ret 80.000
               "2027-01-25,2027-01,12345678-5,Carla,100000,16000,84000,anulada\n")
        r, bol, _ = self.correr(txt)
        self.assertTrue(r["ok"])
        self.assertEqual(r["totales"], {"bruto": 800000, "retencion": 128000, "liquido": 672000})
        self.assertEqual((bol[0]["retencion"], bol[0]["liquido"]), ("48000", "252000"))
        self.assertEqual((bol[1]["bruto"], bol[1]["retencion"]), ("500000", "80000"))
        self.assertEqual(r["boletas_anuladas"], 1)

    def test_retencion_distinta_y_duplicada_dan_salida_1(self):
        txt = ("N°;Estado;Fecha;Rut;Nombre o Razón Social;Brutos;Retenido;Pagado\n"
               "1;VIGENTE;05/01/2026;11.111.111-1;Ñandú Asesorías;1.000.000;145.000;855.000\n"   # tasa de 2025 en 2026
               "2;VIGENTE;06/01/2026;22.222.222-2;Bruno;100.000;15.250;84.750\n"
               "2;VIGENTE;06/01/2026;22.222.222-2;Bruno;100.000;15.250;84.750\n")
        r, bol, asiento = self.correr(txt, codificacion="cp1252")
        self.assertFalse(r["ok"])
        self.assertEqual(len(r["partidas_sin_resolver"]), 2)
        self.assertEqual(bol[0]["diferencia_retencion"], "-7500")   # 145.000 - 152.500
        self.assertEqual(bol[0]["nombre"], "Ñandú Asesorías")
        self.assertEqual(sum(int(f["debe"]) for f in asiento), sum(int(f["haber"]) for f in asiento))

    def test_liquido_que_no_cuadra(self):
        txt = "fecha;rut;bruto;retencion;liquido\n05/11/2026;11.111.111-1;100.000;15.250;90.000\n"
        r, _, _ = self.correr(txt)
        self.assertFalse(r["ok"])
        self.assertFalse(r["cuadratura"]["bruto_menos_retencion_igual_liquido"])

    def test_emitidas(self):
        txt = ("fecha;folio;rut_receptor;nombre;bruto;retencion;liquido\n"
               "05/11/2026;10;11.111.111-1;Cliente Uno;1.000.000;152.500;847.500\n"
               "06/11/2026;11;22.222.222-2;Cliente Dos;200.000;0;200.000\n")
        r, _, asiento = self.correr(txt, tipo="emitidas")
        self.assertTrue(r["ok"])
        self.assertEqual(r["f29"]["bruto_sin_retencion_por_periodo"], {"2026-11": 200000})
        # Sin retención de terceros: PPM del emisor en el código 152, 15,25% de 200.000 = 30.500.
        self.assertEqual(r["f29"]["codigo_ppm"], 152)
        self.assertEqual(r["f29"]["ppm_estimado_por_periodo"], {"2026-11": 30500})
        self.assertTrue(any("código 152" in a for a in r["advertencias"]))
        self.assertEqual([(f["cuenta"], f["debe"], f["haber"]) for f in asiento],
                         [("1103", "1047500", "0"), ("1112", "152500", "0"), ("4103", "0", "1200000")])

    def test_errores(self):
        with self.assertRaises(c.ErrorDatos):
            self.correr("fecha;rut;bruto\n05/11/2026;11.111.111-1;abc\n")
        with self.assertRaises(c.ErrorDatos):
            self.correr("fecha;rut;bruto\n05/11/2026;11.111.111-1;100.000\n", periodo="2026-10")

    def test_linea_de_comandos(self):
        guion = str(RAIZ / "scripts" / "honorarios.py")
        with tempfile.TemporaryDirectory() as d:
            p = subprocess.run([sys.executable, guion, "--boletas", str(EJEMPLO), "--periodo", "2026-11",
                                "--salida", d], capture_output=True, text=True)
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertEqual(json.loads((Path(d) / "resultado.json").read_text(encoding="utf-8"))
                             ["f29"]["monto_a_declarar"], 205875)
        p = subprocess.run([sys.executable, guion], capture_output=True, text=True)
        self.assertEqual(p.returncode, 2)


class TestCasosBordeRevision(TestCasos):
    """Casos borde agregados en la revisión; esperados calculados a mano."""
    test_plantilla_solo_bruto_o_solo_liquido = None
    test_retencion_distinta_y_duplicada_dan_salida_1 = None
    test_liquido_que_no_cuadra = None
    test_emitidas = None
    test_errores = None
    test_linea_de_comandos = None

    def test_cambio_de_tasa_entre_31_de_diciembre_y_1_de_enero(self):
        # 31-12-2026: 15,25% de 1.000.000 = 152.500. 01-01-2027: 16% = 160.000.
        # 31-12-2027: 16% de 333.333 = 53.333,28 -> 53.333. 01-01-2028: 17% de 333.333 = 56.666,61 -> 56.667.
        txt = ("fecha;folio;rut;bruto\n31/12/2026;1;11.111.111-1;1.000.000\n01/01/2027;2;11.111.111-1;1.000.000\n"
               "31/12/2027;3;11.111.111-1;333.333\n01/01/2028;4;11.111.111-1;333.333\n")
        r, bol, _ = self.correr(txt)
        self.assertTrue(r["ok"])
        self.assertEqual([b["retencion"] for b in bol], ["152500", "160000", "53333", "56667"])
        self.assertEqual([b["liquido"] for b in bol], ["847500", "840000", "280000", "276666"])
        self.assertEqual(r["f29"]["por_periodo"],
                         {"2026-12": 152500, "2027-01": 160000, "2027-12": 53333, "2028-01": 56667})
        self.assertEqual(r["totales"], {"bruto": 2666666, "retencion": 422500, "liquido": 2244166})

    def test_columna_periodo_lleva_la_boleta_al_mes_de_pago_sin_cambiar_la_tasa(self):
        # Boleta del 28-12-2026 pagada en enero de 2027: va al F29 de 2027-01 con la tasa de 2026.
        txt = "fecha;periodo;folio;rut;bruto;retencion;liquido\n28/12/2026;2027-01;7;11.111.111-1;200.000;30.500;169.500\n"
        r, bol, asiento = self.correr(txt, periodo="2027-01")
        self.assertTrue(r["ok"])
        self.assertEqual(bol[0]["tasa"], "0.1525")
        self.assertEqual(r["f29"]["monto_a_declarar"], 30500)
        self.assertEqual({f["fecha"] for f in asiento}, {"2027-01-31"})

    def test_febrero_bisiesto_y_solo_liquido_con_redondeo(self):
        # 2028 (17%): líquido 83.000 -> bruto 83.000 / 0,83 = 100.000; retención 17.000.
        # Líquido 100.000 -> bruto 120.481,93 -> 120.482; retención 20.482 (17% de 120.482 = 20.481,94 -> 20.482).
        txt = "fecha;folio;rut;liquido\n29/02/2028;1;11.111.111-1;83.000\n29/02/2028;2;11.111.111-1;100.000\n"
        r, bol, asiento = self.correr(txt)
        self.assertTrue(r["ok"])
        self.assertEqual([(b["bruto"], b["retencion"]) for b in bol], [("100000", "17000"), ("120482", "20482")])
        self.assertEqual({f["fecha"] for f in asiento}, {"2028-02-29"})
        with self.assertRaises(c.ErrorDatos):   # 29 de febrero de un año no bisiesto
            self.correr("fecha;folio;rut;liquido\n29/02/2027;1;11.111.111-1;83.000\n")

    def test_emitidas_folio_repetido_con_distinto_receptor_es_duplicada(self):
        txt = ("fecha;folio;rut_receptor;bruto;retencion;liquido\n"
               "05/11/2026;10;11.111.111-1;100.000;15.250;84.750\n"
               "06/11/2026;10;22.222.222-2;100.000;15.250;84.750\n")
        r, _, _ = self.correr(txt, tipo="emitidas")
        self.assertFalse(r["ok"])
        self.assertTrue(any("duplicada" in p for p in r["partidas_sin_resolver"]))
        # En recibidas el mismo folio de dos emisores distintos es normal.
        r, _, _ = self.correr(txt.replace("rut_receptor", "rut_emisor"))
        self.assertTrue(r["ok"])

    def test_monto_negativo_estado_desconocido_y_archivo_sin_boletas(self):
        r, _, _ = self.correr("fecha;folio;rut;bruto;retencion;liquido\n05/11/2026;1;11.111.111-1;-100.000;-15.250;-84.750\n")
        self.assertFalse(r["ok"])
        self.assertTrue(any("no positivo" in p for p in r["partidas_sin_resolver"]))
        r, bol, _ = self.correr("fecha;folio;rut;bruto;estado\n05/11/2026;1;11.111.111-1;100.000;N\n")
        self.assertFalse(r["ok"])                       # 'N' no dice si está vigente o anulada
        self.assertEqual(r["totales"]["bruto"], 100000)  # se mantiene en totales hasta aclararlo
        with self.assertRaises(c.ErrorDatos):
            self.correr("N°;Estado;Fecha;Rut;Brutos;Retenido;Pagado\nTotales;;;;0;0;0\n;;;;;;\n")

    def test_solo_anuladas_no_genera_asiento_ni_retencion(self):
        txt = "fecha;folio;rut;bruto;retencion;liquido;estado\n05/11/2026;1;11.111.111-1;100.000;15.250;84.750;NULA\n"
        r, _, asiento = self.correr(txt, periodo="2026-11")
        self.assertTrue(r["ok"])
        self.assertEqual((r["boletas_vigentes"], r["boletas_anuladas"]), (0, 1))
        self.assertEqual(r["f29"]["monto_a_declarar"], 0)
        self.assertEqual(asiento, [])


if __name__ == "__main__":
    unittest.main()
