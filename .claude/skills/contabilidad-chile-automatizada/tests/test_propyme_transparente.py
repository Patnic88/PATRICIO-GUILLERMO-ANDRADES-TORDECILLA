"""Pruebas de scripts/propyme_transparente.py. Los valores esperados están calculados a mano
sobre assets/ejemplos/transparente_demo (ver los comentarios de cada prueba)."""
import contextlib
import io
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "scripts"))
import comunes as c  # noqa: E402
import propyme_transparente as pt  # noqa: E402

DEMO = RAIZ / "assets" / "ejemplos" / "transparente_demo"
VENTAS = str(DEMO / "rcv_venta_2026-11.csv")
COMPRAS = str(DEMO / "rcv_compra_2026-11.csv")
CAB_VENTA = "Tipo Doc;Rut cliente;Razon Social;Folio;Fecha Docto;Monto Exento;Monto Neto;Monto IVA;Monto total\n"


def correr(*args):
    """Ejecuta main() y devuelve (código, resultado)."""
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        try:
            cod = pt.main(list(args))
        except c.ErrorDatos as e:
            return 2, {"error": str(e)}
    return cod, json.loads(buf.getvalue())


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.salida = str(self.tmp / "salida")

    def tearDown(self):
        self._tmp.cleanup()

    def archivo(self, nombre, texto):
        ruta = self.tmp / nombre
        ruta.write_text(texto, encoding="utf-8")
        return str(ruta)


class TestDemo(Base):
    def demo(self, *extra):
        return correr("--ejercicio", "2026", "--rut", "76543210-3", "--ventas", VENTAS, "--compras", COMPRAS,
                      "--pagos", str(DEMO / "pagos_2026.csv"), "--otros", str(DEMO / "otros_2026.csv"),
                      "--saldo-inicial", "500.000", "--propietarios", str(DEMO / "propietarios.csv"),
                      "--salida", self.salida, *extra)

    def test_libro_de_caja_cuadrado(self):
        cod, r = self.demo("--saldo-final-caja", "3.796.000")
        self.assertEqual(cod, 0, r.get("inconsistencias"))
        t = r["totales"]
        # C10 = saldo inicial 500.000 + préstamo 1.000.000 + cobro 3.570.000 + abono 1.190.000
        self.assertEqual(t["C10"], 6260000)
        # C11 = 300.000 + 714.000 + F29 250.000 + retiro 400.000 + remuneraciones 800.000
        self.assertEqual(t["C11"], 2464000)
        self.assertEqual(t["C12"], 3796000)
        # C13 = neto 3.000.000 + 1.190.000 x 2.000.000 / 2.380.000 = 1.000.000; el préstamo no afecta
        self.assertEqual(t["C13"], 4000000)
        # C14 = exenta 300.000 + neto 600.000 + remuneraciones 800.000; F29 y retiro no afectan
        self.assertEqual(t["C14"], 1700000)
        self.assertEqual(t["C15"], 2300000)
        self.assertEqual(r["base_imponible_borrador"], 2300000)
        self.assertTrue(all(q["cuadra"] for q in r["cuadraturas"]))
        self.assertTrue(r["borrador"])

    def test_pendientes_y_compensacion(self):
        _, r = self.demo()
        # Factura 102: 2.380.000 - 1.190.000 en caja - 119.000 compensados con la NC 20
        self.assertEqual(r["pendientes"]["por_cobrar"], 1071000)
        # Factura de compra 880 sin pago informado
        self.assertEqual(r["pendientes"]["por_pagar"], 238000)
        self.assertEqual(r["pendientes"]["documentos"], 2)
        pend = c.leer_csv(Path(self.salida) / "documentos_pendientes.csv")
        self.assertEqual({(p["registro"], p["folio"]) for p in pend}, {("ventas", "102"), ("compras", "880")})

    def test_asignacion_propietarios(self):
        _, r = self.demo()
        # 2.300.000 x 60% y 40%
        self.assertEqual([a["base_asignada"] for a in r["asignacion_propietarios"]], [1380000, 920000])

    def test_archivo_del_libro(self):
        self.demo()
        libro = c.leer_csv(Path(self.salida) / "libro_caja.csv")
        self.assertEqual(len(libro), 9)
        self.assertEqual([f["c1_correlativo"] for f in libro], [str(i) for i in range(1, 10)])
        self.assertEqual(libro[0]["c2_tipo_operacion"], "0")
        self.assertEqual(libro[0]["c8_monto_flujo"], "500000")
        fechas = [f["c6_fecha"] for f in libro]
        self.assertEqual(fechas, sorted(fechas))
        cobro = next(f for f in libro if f["c3_numero_documento"] == "101")
        self.assertEqual((cobro["c2_tipo_operacion"], cobro["c5_rut_emisor"], cobro["c9_monto_base"]),
                         ("1", "76543210-3", "3000000"))
        pago = next(f for f in libro if f["c3_numero_documento"] == "5001")
        self.assertEqual((pago["c2_tipo_operacion"], pago["c5_rut_emisor"], pago["c9_monto_base"]),
                         ("2", "76111111-6", "600000"))

    def test_saldo_final_que_no_cuadra(self):
        cod, r = self.demo("--saldo-final-caja", "4.000.000")
        self.assertEqual(cod, 1)
        self.assertTrue(any("Saldo final" in i for i in r["inconsistencias"]))

    def test_supuesto_contado(self):
        cod, r = correr("--ejercicio", "2026", "--rut", "76543210-3", "--ventas", VENTAS, "--compras", COMPRAS,
                        "--sin-pago", "contado", "--saldo-inicial", "0", "--salida", self.salida)
        self.assertEqual(cod, 0, r.get("inconsistencias"))
        t = r["totales"]
        # Ingresos 3.570.000 + 2.380.000; egresos: NC 119.000 + compras 714.000 + 300.000 + 238.000
        self.assertEqual((t["C10"], t["C11"], t["C12"]), (5950000, 1371000, 4579000))
        # Base: 3.000.000 + 2.000.000; menos NC 100.000 y compras 600.000 + 300.000 + 200.000
        self.assertEqual((t["C13"], t["C14"], t["C15"]), (5000000, 1200000, 3800000))
        self.assertEqual(r["pendientes"]["documentos"], 0)
        self.assertTrue(any("contado" in a for a in r["advertencias"]))

    def test_sin_pagos_todo_queda_pendiente(self):
        cod, r = correr("--ejercicio", "2026", "--rut", "76543210-3", "--ventas", VENTAS, "--compras", COMPRAS,
                        "--saldo-inicial", "0", "--salida", self.salida)
        self.assertEqual(cod, 0)
        self.assertEqual(r["totales"]["C15"], 0)
        # 3.570.000 + 2.380.000 - 119.000 por cobrar; 714.000 + 300.000 + 238.000 por pagar
        self.assertEqual(r["pendientes"]["por_cobrar"], 5831000)
        self.assertEqual(r["pendientes"]["por_pagar"], 1252000)

    def test_linea_de_comandos(self):
        p = subprocess.run([sys.executable, str(RAIZ / "scripts" / "propyme_transparente.py"), "--ejercicio", "2026",
                            "--rut", "76543210-3", "--ventas", str(DEMO / "rcv_venta_*.csv"), "--compras", COMPRAS,
                            "--pagos", str(DEMO / "pagos_2026.csv"), "--saldo-inicial", "0", "--salida", self.salida],
                           capture_output=True)
        self.assertEqual(p.returncode, 0, p.stderr.decode("utf-8", "replace"))
        r = json.loads(p.stdout.decode("utf-8"))
        self.assertEqual(r["totales"]["C13"], 4000000)
        self.assertTrue((Path(self.salida) / "resultado.json").exists())


class TestReglas(Base):
    def venta_simple(self):
        # Neto 1.000, IVA 190, total 1.190
        return self.archivo("v.csv", CAB_VENTA + "33;77888888-2;Cliente Uno;7;05/03/2026;0;1000;190;1190\n")

    def args(self, *extra):
        return ("--ejercicio", "2026", "--rut", "76543210-3", "--saldo-inicial", "0", "--salida", self.salida) + extra

    def test_pago_parcial_redondea_sin_perder_pesos(self):
        pagos = self.archivo("p.csv", "fecha;registro;tipo_doc;folio;monto\n"
                             "10/03/2026;venta;33;7;400\n20/03/2026;venta;33;7;400\n30/03/2026;venta;33;7;390\n")
        cod, r = correr(*self.args("--ventas", self.venta_simple(), "--pagos", pagos))
        self.assertEqual(cod, 0)
        libro = c.leer_csv(Path(self.salida) / "libro_caja.csv")[1:]
        # Acumulado: 400 -> 336 (336,13); 800 -> 672 (672,27); 1.190 -> 1.000
        self.assertEqual([f["c9_monto_base"] for f in libro], ["336", "336", "328"])
        self.assertEqual(r["totales"]["C13"], 1000)
        self.assertEqual(r["pendientes"]["documentos"], 0)

    def test_pago_de_otro_ejercicio_no_entra_al_libro(self):
        pagos = self.archivo("p.csv", "fecha;registro;tipo_doc;folio;monto\n"
                             "10/03/2026;venta;33;7;400\n15/01/2027;venta;33;7;790\n")
        cod, r = correr(*self.args("--ventas", self.venta_simple(), "--pagos", pagos))
        self.assertEqual(cod, 0)
        self.assertEqual(r["totales"]["C13"], 336)
        self.assertEqual(r["pendientes"]["por_cobrar"], 790)
        # Visto desde 2027: el cobro de 2026 cuenta para el saldo, y entra solo el de 2027 (1.000 - 336)
        cod, r = correr("--ejercicio", "2027", "--rut", "76543210-3", "--saldo-inicial", "0", "--salida", self.salida,
                        "--ventas", self.venta_simple(), "--pagos", pagos)
        self.assertEqual((r["totales"]["C10"], r["totales"]["C13"]), (790, 664))
        self.assertEqual(r["pendientes"]["documentos"], 0)

    def test_pago_en_exceso(self):
        pagos = self.archivo("p.csv", "fecha;registro;tipo_doc;folio;monto\n10/03/2026;venta;33;7;1200\n")
        cod, r = correr(*self.args("--ventas", self.venta_simple(), "--pagos", pagos))
        self.assertEqual(cod, 1)
        self.assertIn("en exceso", r["inconsistencias"][0])
        self.assertEqual(r["totales"]["C13"], 0)

    def test_pago_de_documento_inexistente(self):
        pagos = self.archivo("p.csv", "fecha;registro;tipo_doc;folio;monto\n10/03/2026;venta;33;99;100\n")
        cod, r = correr(*self.args("--ventas", self.venta_simple(), "--pagos", pagos))
        self.assertEqual(cod, 1)
        self.assertIn("no existe", r["inconsistencias"][0])

    def test_devolucion_de_nota_de_credito_es_egreso(self):
        ventas = self.archivo("v.csv", CAB_VENTA + "61;77888888-2;Cliente Uno;3;05/03/2026;0;1000;190;1190\n")
        pagos = self.archivo("p.csv", "fecha;registro;tipo_doc;folio;monto\n10/03/2026;venta;61;3;1190\n")
        cod, r = correr(*self.args("--ventas", ventas, "--pagos", pagos))
        self.assertEqual(r["totales"]["C11"], 1190)
        self.assertEqual((r["totales"]["C13"], r["totales"]["C14"], r["totales"]["C15"]), (0, 1000, -1000))
        self.assertEqual(cod, 1)  # caja negativa: falta el saldo inicial o los ingresos

    def test_compensacion_sin_contraparte_descuadra(self):
        pagos = self.archivo("p.csv", "fecha;registro;tipo_doc;folio;monto;medio\n"
                             "10/03/2026;venta;33;7;190;compensacion\n")
        cod, r = correr(*self.args("--ventas", self.venta_simple(), "--pagos", pagos))
        self.assertEqual(cod, 1)
        self.assertTrue(any("Compensaciones de ventas" in i for i in r["inconsistencias"]))

    def test_otros_exige_declarar_efecto_en_base(self):
        otros = self.archivo("o.csv", "fecha;tipo;glosa;monto\n10/03/2026;egreso;Arriendo;500\n")
        cod, r = correr(*self.args("--otros", otros))
        self.assertEqual(cod, 2)
        self.assertIn("afecta_base", r["error"])

    def test_perdida_anterior_sin_flujo(self):
        otros = self.archivo("o.csv", "fecha;tipo;glosa;monto;monto_base\n"
                             "01/01/2026;egreso;Pérdida de arrastre informada por el usuario;0;700\n"
                             "05/01/2026;ingreso;Boletas del día;1190;1000\n")
        cod, r = correr(*self.args("--otros", otros))
        self.assertEqual(cod, 0)
        self.assertEqual((r["totales"]["C12"], r["totales"]["C15"]), (1190, 300))

    def test_resultado_negativo_no_se_asigna(self):
        otros = self.archivo("o.csv", "fecha;tipo;glosa;monto;afecta_base\n"
                             "05/01/2026;ingreso;Aporte;1000;no\n06/01/2026;egreso;Gasto;600;si\n")
        props = self.archivo("pr.csv", "rut;nombre;porcentaje\n11111111-1;A;100\n")
        cod, r = correr(*self.args("--otros", otros, "--propietarios", props))
        self.assertEqual(cod, 0)
        self.assertEqual(r["totales"]["C15"], -600)
        self.assertEqual(r["asignacion_propietarios"], [])

    def test_propietarios_deben_sumar_cien(self):
        otros = self.archivo("o.csv", "fecha;tipo;glosa;monto;afecta_base\n05/01/2026;ingreso;Venta;1000;si\n")
        props = self.archivo("pr.csv", "rut;nombre;porcentaje\n11111111-1;A;60\n22222222-2;B;30\n")
        cod, r = correr(*self.args("--otros", otros, "--propietarios", props))
        self.assertEqual(cod, 2)
        self.assertIn("100", r["error"])

    def test_rut_empresa_invalido(self):
        cod, _ = correr("--ejercicio", "2026", "--rut", "76543210-9", "--ventas", self.venta_simple(),
                        "--salida", self.salida)
        self.assertEqual(cod, 2)

    def test_reparto_con_resto(self):
        from decimal import Decimal
        props = [{"porcentaje": Decimal("33.33")}, {"porcentaje": Decimal("33.33")}, {"porcentaje": Decimal("33.34")}]
        # 100 x 33,33% = 33,33; 33,33; 33,34 -> el peso sobrante va al mayor residuo
        self.assertEqual(pt.repartir(100, props), [33, 33, 34])
        self.assertEqual(sum(pt.repartir(1000001, props)), 1000001)


class TestParametros(unittest.TestCase):
    def test_estructura(self):
        par = c.cargar_parametros("propyme_transparente")["parametros"]
        self.assertEqual(par["libro_caja_tipos_operacion"]["valor"], {"saldo_inicial": 0, "ingreso": 1, "egreso": 2})
        for nombre, p in par.items():
            if p["estado"] == "verificado":
                self.assertIn("sii.cl", p["fuente_url"], nombre)
                self.assertTrue(p["verificado_el"], nombre)
        self.assertEqual(par["libro_caja_total_c15"]["estado"], "por_verificar")

    def test_sin_tasas_en_el_codigo(self):
        codigo = (RAIZ / "scripts" / "propyme_transparente.py").read_text(encoding="utf-8")
        cuerpo = codigo.split('"""', 2)[2]
        self.assertIsNone(re.search(r"\b0[.,]\d+\b", cuerpo))
        self.assertNotIn("Decimal(\"0.", cuerpo)


if __name__ == "__main__":
    unittest.main()
