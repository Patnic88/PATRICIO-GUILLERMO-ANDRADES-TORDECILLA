"""Prueba de punta a punta del cierre mensual con assets/ejemplos/cliente_demo.

Se ejecuta scripts/cierre_mensual.py por línea de comandos sobre una COPIA del cliente de
demostración (los assets no se tocan). Todos los valores esperados están calculados a mano
aquí; ninguno se obtiene del propio script.

Datos del cliente ficticio Comercial Demo SpA, período 2026-11 (indicadores FICTICIOS:
UTM 70.000, AFP 10%, mutual 1%):

Apertura 01-11-2026: Banco 5.000.000 y Maquinarias 2.400.000 (debe); Depreciación
acumulada 400.000 y Capital 7.000.000 (haber). Total 7.400.000.

RCV ventas: FA 101 neto 3.000.000 IVA 570.000; FA 102 neto 2.000.000 IVA 380.000;
NC 20 neto 100.000 IVA 19.000.
  Ventas netas 4.900.000; débito 570.000 + 380.000 - 19.000 = 931.000; clientes 5.831.000.
RCV compras: FA 5001 neto 600.000 IVA 114.000; FE 44 exenta 300.000; FA 880 neto 200.000
IVA 38.000.
  Compras 1.100.000; crédito 152.000; proveedores 1.252.000.
  IVA determinado = 931.000 - 152.000 = 779.000.

Remuneraciones (1 trabajadora, sueldo 2.000.000, indefinido, Fonasa):
  AFP 10% 200.000; salud 7% 140.000; AFC 0,6% 12.000 -> base tributable 1.648.000.
  Impuesto único: 4% x 1.648.000 - 0,54 x 70.000 = 65.920 - 37.800 = 28.120.
  Líquido 2.000.000 - 352.000 - 28.120 = 1.619.880.
  Empleador: AFC 2,4% 48.000 + mutual 1% 20.000 + Ley 21.735 (0,1% 2.000 + 3,4% 68.000)
  = 138.000. Cotizaciones por pagar (Previred) 352.000 + 138.000 = 490.000.

Honorarios: boleta 301 bruto 400.000, retención 15,25% = 61.000, líquido 339.000.
Activo fijo: 2.400.000 / 60 meses = 40.000 de depreciación del mes.

Diario manual (banco): cobro FA 101 +3.570.000; pago FA 5001 -714.000; pago FE 44
-300.000; pago remuneraciones -1.619.880; cheque 1005 honorarios -339.000.
  Banco libro = 5.000.000 + 3.570.000 - 714.000 - 300.000 - 1.619.880 - 339.000 = 5.597.120.
Cartola: mismos movimientos salvo el cheque 1005 (no cobrado) y más una comisión de 5.000
no contabilizada: saldo 5.931.120.
  Conciliación: 5.931.120 - 339.000 + 5.000 = 5.597.120 (diferencia 0).

Débitos del diario acumulado: apertura 7.400.000 + ventas 5.831.000 + compras 1.252.000 +
remuneraciones 2.138.000 + honorarios 400.000 + depreciación 40.000 + manual 6.542.880
= 23.603.880.
Gastos: 1.100.000 + 2.000.000 + 138.000 + 400.000 + 40.000 = 3.678.000.
Resultado: 4.900.000 - 3.678.000 = 1.222.000 (utilidad).
Activos: 5.597.120 + 2.261.000 + 152.000 + 2.400.000 - 440.000 = 9.970.120.
Pasivos: 238.000 + 490.000 + 931.000 + 28.120 + 61.000 = 1.748.120; patrimonio
7.000.000 + 1.222.000 = 8.222.000; total 9.970.120.
"""
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "scripts"))
import comunes as c  # noqa: E402

DEMO = RAIZ / "assets" / "ejemplos" / "cliente_demo"
SCRIPT = RAIZ / "scripts" / "cierre_mensual.py"

# cuenta: (saldo deudor, saldo acreedor) al 30-11-2026, calculado a mano (ver encabezado).
SALDOS = {
    "1102": (5597120, 0), "1103": (2261000, 0), "1107": (152000, 0), "1203": (2400000, 0),
    "1290": (0, 440000), "2101": (0, 238000), "2102": (0, 0), "2103": (0, 0),
    "2104": (0, 490000), "2105": (0, 931000), "2106": (0, 28120), "2107": (0, 61000),
    "3101": (0, 7000000), "4101": (0, 4900000), "5102": (1100000, 0), "5201": (2000000, 0),
    "5202": (138000, 0), "5203": (400000, 0), "5207": (40000, 0),
}


def huellas(carpeta: Path) -> dict:
    return {p.relative_to(carpeta).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(carpeta.rglob("*")) if p.is_file() and "salidas" not in p.parts}


def cerrar(cliente: Path, periodo: str = "2026-11"):
    p = subprocess.run([sys.executable, str(SCRIPT), "--cliente", str(cliente), "--periodo", periodo],
                       capture_output=True)
    return p.returncode, json.loads(p.stdout.decode("utf-8"))


class TestCierreDemo(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.cliente = Path(cls._tmp.name) / "comercial_demo"
        shutil.copytree(DEMO, cls.cliente, ignore=shutil.ignore_patterns("salidas"))
        cls.antes = huellas(cls.cliente)
        cls.codigo, cls.e = cerrar(cls.cliente)
        cls.salidas = cls.cliente / "2026-11" / "salidas"

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_estado_y_pasos(self):
        self.assertEqual(self.codigo, 0)
        self.assertTrue(self.e["ok"])
        self.assertEqual(self.e["estado"], "cuadrado")
        self.assertEqual(self.e["cliente"]["rut"], "76543210-3")
        estados = {p["paso"]: p["estado"] for p in self.e["pasos"]}
        self.assertEqual(estados.pop("honorarios_emitidas"), "omitido")
        self.assertEqual(set(estados.values()), {"ok"})
        self.assertEqual(set(estados), {"rcv", "remuneraciones", "honorarios", "activo_fijo", "diario",
                                        "validar", "mayor", "balance", "estados", "conciliacion"})
        self.assertEqual(self.e["insumos_esperados_faltantes"], [])
        for p in self.e["pasos"]:
            for q in p["cuadraturas"]:
                self.assertTrue(q["cuadra"], (p["paso"], q["control"]))

    def test_diario_del_periodo(self):
        # 10 líneas manuales + ventas 3 + compras 3 + remuneraciones 5 + honorarios 3 + depreciación 2.
        self.assertEqual(self.e["diario"]["por_origen"], {"rcv": 6, "remuneraciones": 5, "honorarios": 3,
                                                          "activo_fijo": 2, "diario_manual": 10})
        filas = c.leer_csv(self.salidas / "diario_2026-11.csv")
        self.assertEqual(len(filas), 26)
        debe = sum(c.parse_monto(f["debe"]) for f in filas)
        haber = sum(c.parse_monto(f["haber"]) for f in filas)
        # 23.603.880 del acumulado menos 7.400.000 de la apertura (que va en su propio archivo).
        self.assertEqual((debe, haber), (16203880, 16203880))

    def test_balance_cuenta_por_cuenta(self):
        filas = {f["cuenta"]: f for f in c.leer_csv(self.salidas / "libros" / "balance_8_columnas.csv")
                 if f["cuenta"]}
        self.assertEqual(set(filas), set(SALDOS))
        for cuenta, (deudor, acreedor) in SALDOS.items():
            self.assertEqual((int(filas[cuenta]["saldo_deudor"]), int(filas[cuenta]["saldo_acreedor"])),
                             (deudor, acreedor), cuenta)
        b = self.e["balance"]
        self.assertTrue(b["cuadra"])
        self.assertEqual(b["sumas"]["debitos"], 23603880)
        self.assertEqual(b["sumas"]["creditos"], 23603880)
        self.assertEqual(b["sumas"]["saldo_deudor"], 14088120)
        self.assertEqual(b["sumas"]["saldo_acreedor"], 14088120)
        self.assertEqual(b["sumas"]["perdida"], 3678000)
        self.assertEqual(b["sumas"]["ganancia"], 4900000)
        self.assertEqual(b["resultado_acumulado"], 1222000)
        self.assertEqual(b["tipo_resultado"], "utilidad")
        self.assertEqual(b["total_activos"], 9970120)
        self.assertEqual(b["total_pasivos_y_patrimonio"], 9970120)

    def test_borrador_f29(self):
        f = self.e["f29"]
        self.assertEqual(f["estado"], "BORRADOR NO DECLARADO")
        self.assertEqual(f["debito_fiscal"], 931000)
        self.assertEqual(f["credito_fiscal_mes"], 152000)
        self.assertEqual(f["iva_determinado"], 779000)
        self.assertEqual(f["remanente_periodo_siguiente"], 0)
        self.assertEqual(f["impuesto_unico"], 28120)
        self.assertEqual(f["retencion_honorarios"], 61000)
        # 779.000 + 28.120 + 61.000
        self.assertEqual(f["total_borrador_sin_ppm"], 868120)
        montos = [l["monto"] for l in f["lineas"]]
        for esperado in (950000, 19000, 931000, 152000, 779000, 28120, 61000):
            self.assertIn(esperado, montos)
        self.assertEqual(self.e["previred"]["total_a_pagar"], 490000)

    def test_conciliacion_y_partidas_pendientes(self):
        k = self.e["conciliacion"]
        self.assertTrue(k["cuadra"])
        self.assertEqual(k["diferencia_no_explicada"], 0)
        self.assertEqual(k["saldo_cartola"], 5931120)
        self.assertEqual(k["saldo_libro"], 5597120)
        pend = self.e["partidas_conciliacion_pendientes"]
        self.assertEqual(len(pend["banco"]), 1)
        self.assertEqual((pend["banco"][0]["cargo"], pend["banco"][0]["cuenta_propuesta"]), ("5000", "5208"))
        self.assertEqual(len(pend["libro"]), 1)
        self.assertEqual((pend["libro"][0]["haber"], pend["libro"][0]["tipo"]),
                         ("339000", "egreso_girado_no_cobrado"))
        # El asiento propuesto NO entra al diario: la comisión no está en gastos financieros.
        cuentas = {f["cuenta"] for f in c.leer_csv(self.salidas / "diario_2026-11.csv")}
        self.assertNotIn("5208", cuentas)

    def test_informes_y_estado_legible(self):
        for nombre in ("informe_cierre.md", "informe_cierre.html", "estado_cierre.json",
                       "libros/libro_mayor.csv", "libros/estados_financieros.html",
                       "rcv/resumen_f29.csv", "conciliacion/asientos_propuestos.csv"):
            self.assertTrue((self.salidas / nombre).is_file(), nombre)
        guardado = json.loads((self.salidas / "estado_cierre.json").read_text(encoding="utf-8"))
        self.assertEqual(guardado["f29"]["total_borrador_sin_ppm"], 868120)
        md = (self.salidas / "informe_cierre.md").read_text(encoding="utf-8")
        html = (self.salidas / "informe_cierre.html").read_text(encoding="utf-8")
        for texto in ("Comercial Demo SpA", "CUADRADO", "BORRADOR", "779.000", "868.120", "1.222.000",
                      "[VERIFICAR", "COMISION MANTENCION", "Requiere decisión del usuario"):
            self.assertIn(texto, md, texto)
            self.assertIn(texto, html, texto)
        self.assertTrue(self.e["verificar"])
        self.assertTrue(any("F29" in d for d in self.e["decisiones_usuario"]))
        self.assertTrue(any("Previred" in d for d in self.e["decisiones_usuario"]))

    def test_no_modifica_insumos_y_es_idempotente(self):
        self.assertEqual(huellas(self.cliente), self.antes)
        diario1 = (self.salidas / "diario_2026-11.csv").read_bytes()
        balance1 = (self.salidas / "libros" / "balance_8_columnas.csv").read_bytes()
        (self.salidas / "archivo_viejo.txt").write_text("resto de una corrida anterior", encoding="utf-8")
        codigo, e2 = cerrar(self.cliente)
        self.assertEqual(codigo, 0)
        self.assertEqual((self.salidas / "diario_2026-11.csv").read_bytes(), diario1)   # sin duplicar asientos
        self.assertEqual((self.salidas / "libros" / "balance_8_columnas.csv").read_bytes(), balance1)
        self.assertFalse((self.salidas / "archivo_viejo.txt").exists())
        self.assertEqual(huellas(self.cliente), self.antes)
        for clave in ("estado", "f29", "balance", "conciliacion", "diario", "pasos", "verificar"):
            self.assertEqual(e2[clave], self.e[clave], clave)

    def test_los_assets_del_skill_quedan_sin_salidas(self):
        self.assertFalse((DEMO / "2026-11" / "salidas").exists())


if __name__ == "__main__":
    unittest.main()
