import sys, tempfile, unittest
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import comunes as c


class TestRut(unittest.TestCase):
    def test_dv(self):
        self.assertEqual(c.digito_verificador(11111111), "1")
        self.assertEqual(c.digito_verificador(12345678), "5")
        self.assertEqual(c.digito_verificador(6), "K")
        self.assertEqual(c.digito_verificador(62), "0")  # resto 11 -> 0

    def test_validar_y_formatear(self):
        self.assertTrue(c.validar_rut("12.345.678-5"))
        self.assertFalse(c.validar_rut("12.345.678-9"))
        self.assertFalse(c.validar_rut(""))
        self.assertEqual(c.formatear_rut("123456785", puntos=True), "12.345.678-5")
        self.assertEqual(c.formatear_rut("0012345678-5"), "12345678-5")


class TestMontos(unittest.TestCase):
    def test_formatos(self):
        casos = {"1.234.567": "1234567", "$ 1.234.567": "1234567", "-1.234": "-1234",
                 "(1.234)": "-1234", "1.234,56": "1234.56", "1234.56": "1234.56",
                 "1,234,567.89": "1234567.89", "": "0", "1.234-": "-1234", "0,5": "0.5",
                 "1,234": "1234", "12.5": "12.5", "1.000": "1000"}
        for txt, esperado in casos.items():
            self.assertEqual(c.parse_monto(txt), Decimal(esperado), txt)

    def test_invalido(self):
        with self.assertRaises(c.ErrorDatos):
            c.parse_monto("abc")
        with self.assertRaises(c.ErrorDatos):
            c.parse_monto("", vacio_es_cero=False)

    def test_redondeo(self):
        self.assertEqual(c.pesos("0.5"), 1)
        self.assertEqual(c.pesos("2.5"), 3)   # no bancario
        self.assertEqual(c.pesos("-2.5"), -3)
        self.assertEqual(c.fmt_clp(-1234567), "-1.234.567")


class TestFechasCsv(unittest.TestCase):
    def test_fechas(self):
        self.assertEqual(str(c.parse_fecha("05/11/2026")), "2026-11-05")
        self.assertEqual(str(c.parse_fecha("2026-11-05 10:00:00")), "2026-11-05")
        for imposible in ("29/02/2026", "31-11-2026", "2026-02-30"):
            with self.assertRaises(c.ErrorDatos):
                c.parse_fecha(imposible)
        self.assertEqual(str(c.parse_fecha("29/02/2028")), "2028-02-29")
        self.assertEqual(c.parse_periodo("2026-11"), (2026, 11))
        self.assertEqual(c.parse_periodo("11/2026"), (2026, 11))
        with self.assertRaises(c.ErrorDatos):
            c.parse_periodo("2026-13")

    def test_csv_ida_y_vuelta(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "x.csv"
            p.write_bytes("Razón Social;Monto IVA Recuperable\nÑandú SpA;1.900\n;\n".encode("cp1252"))
            filas = c.leer_csv(p)
            self.assertEqual(filas, [{"razon_social": "Ñandú SpA", "monto_iva_recuperable": "1.900"}])
            self.assertEqual(c.columna(filas[0], "Monto IVA", "Monto IVA Recuperable"), "1.900")
            with self.assertRaises(c.ErrorDatos):
                c.columna(filas[0], "Folio")
            c.escribir_csv(p, filas)
            self.assertEqual(c.leer_csv(p), filas)


class TestParametros(unittest.TestCase):
    def test_estado_y_verificar(self):
        import json
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "x.json").write_text(json.dumps({"area": "x", "parametros": {
                "a": {"valor": 1, "estado": "verificado"},
                "b": {"valor": 2, "estado": "por_verificar", "norma": "N"},
                "n": {"valor": None, "estado": "por_verificar"}}}), encoding="utf-8")
            datos = c.cargar_parametros("x", d)
            adv = []
            self.assertEqual(c.parametro(datos, "a", adv), 1)
            self.assertEqual(adv, [])
            self.assertEqual(c.parametro(datos, "b", adv), 2)
            self.assertEqual(len(adv), 1)
            self.assertIn("[VERIFICAR", adv[0])
            with self.assertRaises(c.ErrorDatos):
                c.parametro(datos, "n", adv)
            with self.assertRaises(c.ErrorDatos):
                c.parametro(datos, "zzz", adv)


if __name__ == "__main__":
    unittest.main()
