"""Pruebas de scripts/libros_contables.py.

Los valores esperados están calculados a mano (ver comentarios), no con el script.
Datos sintéticos: empresas ficticias y RUT con dígito verificador válido.
"""
import contextlib
import io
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
import libros_contables as lc

EJEMPLO = RAIZ / "assets" / "ejemplos" / "libro_diario_ejemplo.csv"
SCRIPT = RAIZ / "scripts" / "libros_contables.py"

# Diario con pérdida (a mano):
#   C1 aporte de capital 1.000.000; C2 arriendo 400.000 pagado por banco; C3 servicio 100.000.
#   Banco: débitos 1.100.000, créditos 400.000, saldo deudor 700.000.
#   Resultado = 100.000 − 400.000 = −300.000 (pérdida).
DIARIO_PERDIDA = """fecha;comprobante;cuenta;glosa;debe;haber
2026-03-01;1;1102;Aporte de capital;1000000;0
2026-03-01;1;3101;Aporte de capital;0;1000000
2026-03-10;2;5204;Arriendo;400000;0
2026-03-10;2;1102;Arriendo;0;400000
2026-03-15;3;1102;Servicio prestado;100000;0
2026-03-15;3;4103;Servicio prestado;0;100000
"""


def correr(*argv):
    """Ejecuta main() en proceso y devuelve (código de salida, JSON emitido)."""
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        codigo = lc.main([str(a) for a in argv])
    return codigo, json.loads(buf.getvalue())


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def archivo(self, nombre, texto, codificacion="utf-8"):
        ruta = self.dir / nombre
        ruta.write_bytes(texto.encode(codificacion))
        return ruta


class TestValidar(Base):
    def test_ejemplo_sin_errores(self):
        codigo, r = correr("validar", EJEMPLO, "--ejercicio", "2026")
        self.assertEqual(codigo, 0)
        self.assertTrue(r["ok"])
        self.assertEqual(r["lineas"], 36)
        self.assertEqual(r["comprobantes"], 13)
        # Suma a mano de los 13 comprobantes: 8.200.000 + 1.190.000 + 4.760.000 + 1.200.000
        # + 119.000 + 630.000 + 1.190.000 + 4.641.000 + 741.000 + 630.000 + 300.000
        # + 595.000 + 120.000 = 24.316.000
        self.assertEqual(r["cuadratura"]["total_debe"], 24316000)
        self.assertEqual(r["cuadratura"]["total_haber"], 24316000)
        self.assertEqual(r["rango_revisado"], {"desde": "2026-01-01", "hasta": "2026-12-31"})
        self.assertEqual(r["advertencias"], [])

    def test_detecta_cada_tipo_de_error(self):
        diario = self.archivo("malo.csv", """fecha;comprobante;cuenta;glosa;debe;haber
2026-01-05;1;1102;descuadrado;1000;0
2026-01-05;1;4101;descuadrado;0;900
2026-01-06;2;1102;debe y haber;500;500
2026-01-06;2;9999;cuenta inexistente;0;0
2025-12-31;3;1102;fuera de ejercicio;700;0
2025-12-31;3;3101;fuera de ejercicio;0;700
2026-01-08;4;1102;una sola línea y negativa;-50;0
""")
        codigo, r = correr("validar", diario, "--ejercicio", "2026", "--salida", self.dir / "o")
        self.assertEqual(codigo, 1)
        self.assertFalse(r["ok"])
        self.assertEqual(r["errores_por_tipo"], {
            "comprobante_descuadrado": 2,    # comp. 1 (1000 ≠ 900) y comp. 4 (−50 ≠ 0)
            "comprobante_una_linea": 1,      # comp. 4
            "cuenta_inexistente": 1,         # 9999
            "debe_y_haber": 1,               # comp. 2 línea 1
            "fuera_de_ejercicio": 2,         # las dos líneas del comp. 3
            "linea_en_cero": 1,              # comp. 2 línea 2
            "monto_negativo": 1,             # comp. 4
        })
        descuadre = [e for e in r["errores"] if e["tipo"] == "comprobante_descuadrado"][0]
        self.assertIn("diferencia 100", descuadre["detalle"])
        self.assertTrue((self.dir / "o" / "validacion_diario.csv").exists())
        self.assertTrue((self.dir / "o" / "resultado_validar.json").exists())

    def test_correlatividad_y_modo_estricto(self):
        diario = self.archivo("saltos.csv", """fecha;comprobante;cuenta;glosa;debe;haber
2026-01-10;1;1102;a;100;0
2026-01-10;1;3101;a;0;100
2026-01-05;2;1102;fecha anterior al comprobante 1;100;0
2026-01-05;2;3101;fecha anterior al comprobante 1;0;100
2026-01-20;5;1102;faltan 3 y 4;100;0
2026-01-20;5;3101;faltan 3 y 4;0;100
""")
        codigo, r = correr("validar", diario, "--ejercicio", "2026")
        self.assertEqual(codigo, 0)          # son observaciones, no errores
        tipos = sorted(o["tipo"] for o in r["observaciones"])
        self.assertEqual(tipos, ["orden_cronologico", "salto_correlativo"])
        salto = [o for o in r["observaciones"] if o["tipo"] == "salto_correlativo"][0]
        self.assertIn("3 a 4", salto["detalle"])
        codigo, r = correr("validar", diario, "--ejercicio", "2026", "--estricto")
        self.assertEqual(codigo, 1)
        self.assertEqual(r["errores_por_tipo"], {"orden_cronologico": 1, "salto_correlativo": 1})

    def test_archivo_real_windows_1252(self):
        # Encabezados con tildes y alias, montos con $ y puntos, fecha solo en la primera
        # línea del comprobante, fila en blanco y fila de totales al final.
        texto = ("Fecha;N° Comprobante;Código Cuenta;Descripción;Débito;Crédito\r\n"
                 "05/01/2026;V-001;1103;Venta Ñuñoa;$ 1.190.000;\r\n"
                 ";V-001;4101;Venta Ñuñoa;;1.000.000\r\n"
                 ";V-001;2105;Venta Ñuñoa;;190.000\r\n"
                 ";;;;;\r\n"
                 ";;;TOTALES;1.190.000;1.190.000\r\n")
        diario = self.archivo("real.csv", texto, "cp1252")
        codigo, r = correr("validar", diario, "--ejercicio", "2026")
        self.assertEqual(codigo, 0, r)
        self.assertEqual(r["lineas"], 3)
        self.assertEqual(r["cuadratura"]["total_debe"], 1190000)
        self.assertEqual(len(r["advertencias"]), 2)   # fechas heredadas y fila de totales omitida

    def test_fecha_invalida_detiene_el_balance_con_codigo_2(self):
        diario = self.archivo("fecha.csv", """fecha;comprobante;cuenta;glosa;debe;haber
31-02-2026;1;1102;fecha imposible;100;0
2026-02-01;1;3101;x;0;100
""")
        codigo, r = correr("validar", diario)
        self.assertEqual(codigo, 1)
        self.assertEqual(r["errores_por_tipo"].get("fecha_invalida"), 1)
        with self.assertRaises(c.ErrorDatos):
            correr("balance", diario)
        p = subprocess.run([sys.executable, str(SCRIPT), "balance", str(diario)],
                           capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(p.returncode, 2)
        self.assertFalse(json.loads(p.stdout)["ok"])

    def test_falta_columna(self):
        diario = self.archivo("sin_haber.csv", "fecha;comprobante;cuenta;debe\n2026-01-01;1;1102;10\n")
        with self.assertRaises(c.ErrorDatos):
            correr("validar", diario)


class TestBalance(Base):
    def test_balance_8_columnas_del_ejemplo(self):
        codigo, r = correr("balance", EJEMPLO, "--salida", self.dir)
        self.assertEqual(codigo, 0)
        # A mano. Saldos deudores: Banco 6.970.000 (9.641.000 − 2.671.000), Existencias
        # 2.300.000, IVA CF 95.000, Muebles 1.200.000 => activo 10.565.000; pérdidas
        # 1.200.000 + 600.000 + 30.000 + 300.000 + 120.000 = 2.250.000.
        # Saldos acreedores: Dep. acum. 120.000, Proveedores 595.000, Capital 8.200.000
        # => pasivo 8.915.000; ganancia: Ventas 4.000.000 − NC 100.000 = 3.900.000.
        self.assertEqual(r["sumas"], {
            "debitos": 24316000, "creditos": 24316000,
            "saldo_deudor": 12815000, "saldo_acreedor": 12815000,
            "activo": 10565000, "pasivo": 8915000, "perdida": 2250000, "ganancia": 3900000})
        self.assertEqual(r["resultado_del_ejercicio"], 1650000)     # 3.900.000 − 2.250.000
        self.assertEqual(r["tipo_resultado"], "utilidad")
        self.assertEqual(r["sumas_iguales"]["activo"], 10565000)
        self.assertEqual(r["sumas_iguales"]["pasivo"], 10565000)    # 8.915.000 + 1.650.000
        self.assertEqual(r["sumas_iguales"]["perdida"], 3900000)    # 2.250.000 + 1.650.000
        self.assertEqual(r["sumas_iguales"]["ganancia"], 3900000)
        for k in ("1_debitos_igual_creditos", "2_saldos_deudores_igual_acreedores",
                  "3_resultado_inventario_igual_resultado_perdidas_y_ganancias",
                  "4_sumas_iguales_activo_pasivo_y_perdida_ganancia"):
            self.assertTrue(r["cuadratura"][k], k)
        filas = c.leer_csv(self.dir / "balance_8_columnas.csv")
        self.assertEqual(len(filas), 17 + 3)       # 17 cuentas + sumas, resultado, sumas iguales
        banco = [f for f in filas if f["cuenta"] == "1102"][0]
        self.assertEqual((banco["debitos"], banco["creditos"], banco["saldo_deudor"], banco["activo"]),
                         ("9641000", "2671000", "6970000", "6970000"))
        self.assertEqual(filas[-2]["nombre"], "UTILIDAD DEL EJERCICIO")
        self.assertEqual((filas[-2]["pasivo"], filas[-2]["perdida"]), ("1650000", "1650000"))

    def test_balance_a_enero_con_hasta(self):
        # Hasta el 31-01: comprobantes 1 a 6 = 8.200.000 + 1.190.000 + 4.760.000 + 1.200.000
        # + 119.000 + 630.000 = 16.099.000. Resultado: 3.900.000 − (1.200.000 + 630.000) = 2.070.000.
        codigo, r = correr("balance", EJEMPLO, "--hasta", "31-01-2026")
        self.assertEqual(codigo, 0)
        self.assertEqual(r["sumas"]["debitos"], 16099000)
        self.assertEqual(r["resultado_del_ejercicio"], 2070000)

    def test_perdida_va_a_activo_y_ganancia(self):
        diario = self.archivo("perdida.csv", DIARIO_PERDIDA)
        codigo, r = correr("balance", diario)
        self.assertEqual(codigo, 0)
        self.assertEqual(r["resultado_del_ejercicio"], -300000)
        self.assertEqual(r["tipo_resultado"], "pérdida")
        self.assertEqual((r["sumas"]["activo"], r["sumas"]["pasivo"]), (700000, 1000000))
        self.assertEqual((r["sumas_iguales"]["activo"], r["sumas_iguales"]["pasivo"]), (1000000, 1000000))
        self.assertEqual((r["sumas_iguales"]["perdida"], r["sumas_iguales"]["ganancia"]), (400000, 400000))

    def test_descuadre_y_cuenta_fuera_del_plan_dan_codigo_1(self):
        diario = self.archivo("desc.csv", """fecha;comprobante;cuenta;glosa;debe;haber
2026-01-05;1;1102;descuadrado;1000;0
2026-01-05;1;4101;descuadrado;0;900
""")
        codigo, r = correr("balance", diario)
        self.assertEqual(codigo, 1)
        self.assertFalse(r["cuadratura"]["1_debitos_igual_creditos"])
        self.assertEqual(len(r["comprobantes_descuadrados"]), 1)
        diario = self.archivo("sinplan.csv", """fecha;comprobante;cuenta;glosa;debe;haber
2026-01-05;1;1102;x;1000;0
2026-01-05;1;8888;x;0;1000
""")
        codigo, r = correr("balance", diario)
        self.assertEqual(codigo, 1)
        self.assertEqual(r["cuentas_sin_plan"], ["8888"])
        self.assertTrue(r["cuadratura"]["1_debitos_igual_creditos"])
        self.assertFalse(r["cuadratura"]["3_resultado_inventario_igual_resultado_perdidas_y_ganancias"])

    def test_varios_diarios_y_plan_del_cliente(self):
        plan = self.archivo("plan.csv", "Código;Nombre;Tipo;Naturaleza\n"
                                        "10;Caja;Activo;Deudora\n30;Capital;Patrimonio;Acreedora\n"
                                        "40;Ventas;Ingreso;Acreedora\n")
        d1 = self.archivo("d1.csv", "fecha;comprobante;cuenta;glosa;debe;haber\n"
                                    "2026-01-01;1;10;aporte;500;\n2026-01-01;1;30;aporte;;500\n")
        d2 = self.archivo("d2.csv", "fecha;comprobante;cuenta;glosa;debe;haber\n"
                                    "2026-01-02;1;10;venta;200;\n2026-01-02;1;40;venta;;200\n")
        codigo, r = correr("balance", d1, d2, "--plan", plan)
        self.assertEqual(codigo, 0)
        self.assertEqual(r["sumas"]["debitos"], 700)
        self.assertEqual(r["sumas"]["activo"], 700)
        self.assertEqual(r["resultado_del_ejercicio"], 200)
        self.assertEqual(len(r["advertencias"]), 1)      # comprobante 1 repetido entre archivos


class TestMayor(Base):
    def test_mayor_de_febrero_con_saldo_anterior(self):
        codigo, r = correr("mayor", EJEMPLO, "--desde", "2026-02-01", "--hasta", "2026-02-28",
                           "--salida", self.dir)
        self.assertEqual(codigo, 0)
        # Febrero: comprobantes 7 a 10 = 1.190.000 + 4.641.000 + 741.000 + 630.000 = 7.202.000
        self.assertEqual(r["cuadratura"]["total_debe_mayor"], 7202000)
        self.assertEqual(r["cuadratura"]["total_haber_mayor"], 7202000)
        self.assertTrue(r["cuadratura"]["mayor_igual_diario"])
        banco = [x for x in r["cuentas"] if x["cuenta"] == "1102"][0]
        # Banco: saldo al 31-01 5.000.000; + 4.641.000 − 1.190.000 − 551.000 − 630.000 = 7.270.000
        self.assertEqual((banco["saldo_anterior"], banco["debe"], banco["haber"], banco["saldo"]),
                         (5000000, 4641000, 2371000, 7270000))
        filas = [f for f in c.leer_csv(self.dir / "libro_mayor.csv") if f["cuenta"] == "1102"]
        self.assertEqual([f["saldo"] for f in filas],
                         ["5000000", "3810000", "8451000", "7900000", "7270000"])
        self.assertEqual(filas[0]["glosa"], "Saldo anterior")

    def test_mayor_completo_saldo_acreedor(self):
        codigo, r = correr("mayor", EJEMPLO)
        self.assertEqual(codigo, 0)
        prov = [x for x in r["cuentas"] if x["cuenta"] == "2101"][0]
        self.assertEqual((prov["saldo"], prov["tipo_saldo"]), (-595000, "acreedor"))
        self.assertEqual(r["cuadratura"]["suma_saldos_finales"], 0)


class TestEstados(Base):
    def test_estados_del_ejemplo(self):
        codigo, r = correr("estados", EJEMPLO, "--empresa", "Comercial Ejemplo SpA",
                           "--rut", "76123456-0", "--salida", self.dir)
        self.assertEqual(codigo, 0)
        er, bc = r["estado_resultados"], r["balance_clasificado"]
        self.assertEqual(er["ingresos_explotacion"], 3900000)
        self.assertEqual(er["costos_explotacion"], -1200000)
        self.assertEqual(er["margen_bruto"], 2700000)
        self.assertEqual(er["gastos_administracion_ventas"], -1050000)   # 600 + 30 + 300 + 120 mil
        self.assertEqual(er["resultado_del_periodo"], 1650000)
        self.assertEqual(bc["activo_corriente"], 9365000)       # 6.970.000 + 2.300.000 + 95.000
        self.assertEqual(bc["activo_no_corriente"], 1080000)    # 1.200.000 − 120.000
        self.assertEqual(bc["total_activos"], 10445000)
        self.assertEqual(bc["pasivo_corriente"], 595000)
        self.assertEqual(bc["patrimonio"], 9850000)             # 8.200.000 + 1.650.000
        self.assertEqual(bc["total_pasivos_y_patrimonio"], 10445000)
        self.assertTrue(r["cuadratura"]["activo_igual_pasivo_mas_patrimonio"])
        ind = r["indicadores"]
        self.assertEqual(ind["liquidez_corriente"]["valor"], 15.74)   # 9.365.000 / 595.000 = 15,739…
        self.assertEqual(ind["endeudamiento"]["valor"], 0.06)         # 595.000 / 9.850.000 = 0,0604…
        self.assertEqual(ind["margen_bruto_pct"]["valor"], 69.23)     # 2.700.000 / 3.900.000
        self.assertEqual(ind["margen_neto_pct"]["valor"], 42.31)      # 1.650.000 / 3.900.000
        pagina = (self.dir / "estados_financieros.html").read_text(encoding="utf-8")
        self.assertIn("Comercial Ejemplo SpA", pagina)
        self.assertIn("76.123.456-0", pagina)
        self.assertIn("10.445.000", pagina)
        filas = c.leer_csv(self.dir / "balance_clasificado.csv")
        self.assertEqual(filas[-1]["nombre"], "TOTAL PASIVOS Y PATRIMONIO")
        self.assertEqual(filas[-1]["monto"], "10445000")

    def test_indicadores_no_calculables_y_saldo_contrario(self):
        # Diario con pérdida más un sobregiro: Banco queda acreedor en 100.000.
        diario = self.archivo("perdida.csv", DIARIO_PERDIDA +
                              "2026-03-20;4;1205;Compra muebles;800000;0\n"
                              "2026-03-20;4;1102;Compra muebles;0;800000\n")
        codigo, r = correr("estados", diario)
        self.assertEqual(codigo, 0)
        self.assertIsNone(r["indicadores"]["liquidez_corriente"]["valor"])   # sin pasivo corriente
        self.assertIsNone(r["indicadores"]["margen_bruto_pct"]["valor"])     # sin costos
        self.assertEqual(r["indicadores"]["margen_neto_pct"]["valor"], -300.0)   # −300.000 / 100.000
        self.assertEqual(r["balance_clasificado"]["activo_corriente"], -100000)  # 700.000 − 800.000
        self.assertEqual(r["balance_clasificado"]["patrimonio"], 700000)         # 1.000.000 − 300.000
        self.assertEqual(r["balance_clasificado"]["total_activos"], 700000)      # −100.000 + 800.000
        self.assertEqual([s["cuenta"] for s in r["saldos_contrarios_a_su_naturaleza"]], ["1102"])

    def test_resultado_del_periodo_distinto_del_acumulado(self):
        # Solo febrero: no hay movimientos de resultado (pagos y cobros) => resultado 0;
        # el balance al 28-02 lleva el resultado acumulado de enero: 2.070.000.
        codigo, r = correr("estados", EJEMPLO, "--desde", "2026-02-01", "--hasta", "2026-02-28")
        self.assertEqual(codigo, 0)
        self.assertEqual(r["estado_resultados"]["resultado_del_periodo"], 0)
        self.assertEqual(r["balance_clasificado"]["resultado_acumulado_incluido_en_patrimonio"], 2070000)
        self.assertTrue(r["cuadratura"]["activo_igual_pasivo_mas_patrimonio"])

    def test_rut_invalido(self):
        with self.assertRaises(c.ErrorDatos):
            correr("estados", EJEMPLO, "--rut", "76123456-1")


class TestCierre(Base):
    def test_cierre_y_apertura_del_ejemplo(self):
        codigo, r = correr("cierre", EJEMPLO, "--ejercicio", "2026", "--salida", self.dir)
        self.assertEqual(codigo, 0)
        self.assertEqual(r["resultado_del_ejercicio"], 1650000)
        self.assertEqual(r["ejercicio"]["fecha_cierre"], "2026-12-31")
        self.assertEqual(r["ejercicio"]["fecha_apertura"], "2027-01-01")
        cierre = {x["cuenta"]: (x["debe"], x["haber"]) for x in r["asiento_cierre"]}
        self.assertEqual(cierre, {"4101": (3900000, 0), "5101": (0, 1200000), "5201": (0, 600000),
                                  "5202": (0, 30000), "5204": (0, 300000), "5207": (0, 120000),
                                  "3106": (0, 1650000)})
        apertura = {x["cuenta"]: (x["debe"], x["haber"]) for x in r["asiento_apertura"]}
        self.assertEqual(apertura, {"1102": (6970000, 0), "1106": (2300000, 0), "1107": (95000, 0),
                                    "1205": (1200000, 0), "1290": (0, 120000), "2101": (0, 595000),
                                    "3101": (0, 8200000), "3106": (0, 1650000)})
        q = r["cuadratura"]
        self.assertEqual((q["cierre_debe"], q["cierre_haber"]), (3900000, 3900000))
        self.assertEqual((q["apertura_debe"], q["apertura_haber"]), (10565000, 10565000))
        self.assertEqual(q["apertura_activo"], 10445000)
        # El diario más el asiento de cierre deja las cuentas de resultado en cero.
        codigo, b = correr("balance", EJEMPLO, self.dir / "asiento_cierre.csv")
        self.assertEqual(codigo, 0)
        self.assertEqual(b["resultado_del_ejercicio"], 0)
        self.assertEqual((b["sumas"]["perdida"], b["sumas"]["ganancia"]), (0, 0))
        self.assertEqual(b["sumas"]["pasivo"], 10565000)
        # El asiento de apertura, por sí solo, es un diario válido del ejercicio siguiente.
        codigo, v = correr("validar", self.dir / "asiento_apertura.csv", "--ejercicio", "2027")
        self.assertEqual(codigo, 0)

    def test_perdida_con_traspaso_a_perdidas_acumuladas(self):
        diario = self.archivo("perdida.csv", DIARIO_PERDIDA)
        codigo, r = correr("cierre", diario, "--ejercicio", "2026", "--traspasar-resultado")
        self.assertEqual(codigo, 0)
        self.assertEqual(r["tipo_resultado"], "pérdida")
        cierre = {x["cuenta"]: (x["debe"], x["haber"]) for x in r["asiento_cierre"]}
        self.assertEqual(cierre, {"4103": (100000, 0), "3106": (300000, 0), "5204": (0, 400000)})
        apertura = {x["cuenta"]: (x["debe"], x["haber"]) for x in r["asiento_apertura"]}
        self.assertEqual(apertura, {"1102": (700000, 0), "3104": (300000, 0), "3101": (0, 1000000)})
        self.assertTrue(r["cuadratura"]["apertura_activo_igual_pasivo_mas_patrimonio"])

    def test_fecha_de_cierre_especial_y_falta_de_ejercicio(self):
        diario = self.archivo("perdida.csv", DIARIO_PERDIDA)
        codigo, r = correr("cierre", diario, "--fecha-cierre", "2026-03-12")   # término de giro
        self.assertEqual(codigo, 0)
        self.assertEqual(r["resultado_del_ejercicio"], -400000)   # solo el arriendo del día 10
        self.assertEqual(r["ejercicio"]["fecha_apertura"], "2026-03-13")
        self.assertIn("2 línea(s) quedan fuera", r["advertencias"][0])
        with self.assertRaises(c.ErrorDatos):
            correr("cierre", diario)


class TestComparar(Base):
    CAB = "cuenta;nombre;debitos;creditos;saldo_deudor;saldo_acreedor;activo;pasivo;perdida;ganancia\n"

    def test_variaciones_sobre_umbral(self):
        base = self.archivo("base.csv", self.CAB +
                            "1102;Banco;1000;0;1.000;0;1000;0;0;0\n"
                            "3101;Capital;0;1000;0;1.000;0;1000;0;0\n"
                            ";SUMAS;1000;1000;1000;1000;1000;1000;0;0\n")
        actual = self.archivo("actual.csv", self.CAB +
                              "1102;Banco;1500;0;1500;0;1500;0;0;0\n"
                              "2101;Proveedores;0;500;0;500;0;500;0;0\n"
                              "3101;Capital;0;1000;0;1000;0;1000;0;0\n")
        # Banco +500 (50 %); Proveedores cuenta nueva −500; Capital sin variación.
        codigo, r = correr("comparar", base, actual, "--umbral-pct", "60", "--salida", self.dir / "o")
        self.assertEqual(codigo, 0)
        self.assertEqual([v["cuenta"] for v in r["variaciones_sobre_umbral"]], ["2101"])
        self.assertEqual(r["variaciones_sobre_umbral"][0]["situacion"], "nueva")
        codigo, r = correr("comparar", base, actual, "--umbral-pct", "50")
        self.assertEqual(sorted(v["cuenta"] for v in r["variaciones_sobre_umbral"]), ["1102", "2101"])
        banco = [v for v in r["variaciones_sobre_umbral"] if v["cuenta"] == "1102"][0]
        self.assertEqual((banco["variacion"], banco["variacion_pct"]), (500, "50.00"))
        codigo, r = correr("comparar", base, actual, "--umbral-pct", "0", "--umbral-monto", "501")
        self.assertEqual(r["variaciones_sobre_umbral"], [])
        self.assertEqual(r["cuadratura"]["suma_variaciones"], 0)
        filas = c.leer_csv(self.dir / "o" / "variaciones_balance.csv")
        self.assertEqual([f["situacion"] for f in filas], ["varia", "nueva", "sin_variacion"])

    def test_balance_descuadrado_da_codigo_1(self):
        base = self.archivo("base.csv", self.CAB + "1102;Banco;1000;0;1000;0;1000;0;0;0\n")
        actual = self.archivo("actual.csv", self.CAB + "1102;Banco;1000;0;1000;0;1000;0;0;0\n")
        codigo, r = correr("comparar", base, actual)
        self.assertEqual(codigo, 1)
        self.assertFalse(r["cuadratura"]["balance_base_cuadra"])

    def test_enero_contra_diciembre_del_ejemplo(self):
        correr("balance", EJEMPLO, "--hasta", "2026-01-31", "--salida", self.dir / "ene")
        correr("balance", EJEMPLO, "--salida", self.dir / "dic")
        codigo, r = correr("comparar", self.dir / "ene" / "balance_8_columnas.csv",
                           self.dir / "dic" / "balance_8_columnas.csv",
                           "--umbral-pct", "20", "--umbral-monto", "1000000")
        self.assertEqual(codigo, 0)
        # Sobre 1.000.000 y 20 %: Clientes 4.641.000 -> 0 (−100 %) y Banco 5.000.000 ->
        # 6.970.000 (+39,4 %). Existencias sube solo 500.000.
        self.assertEqual([v["cuenta"] for v in r["variaciones_sobre_umbral"]], ["1103", "1102"])
        self.assertEqual(r["variaciones_sobre_umbral"][1]["variacion_pct"], "39.40")


class TestCasosBorde(Base):
    """Casos borde agregados en la revisión; esperados calculados a mano."""
    CAB = "fecha;comprobante;cuenta;glosa;debe;haber\n"

    def test_diario_vacio_es_error_de_datos(self):
        # Un archivo sin líneas no puede declararse "cuadrado": código 2, no 0.
        solo_cabecera = self.archivo("cab.csv", self.CAB)
        cero_bytes = self.archivo("cero.csv", "")
        for ruta in (solo_cabecera, cero_bytes):
            with self.assertRaises(c.ErrorDatos):
                correr("validar", ruta, "--ejercicio", "2026")
            with self.assertRaises(c.ErrorDatos):
                correr("balance", ruta)
        p = subprocess.run([sys.executable, str(SCRIPT), "validar", str(solo_cabecera)],
                           capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(p.returncode, 2)
        # Un archivo vacío junto a otro con datos solo genera advertencia.
        bueno = self.archivo("ok.csv", self.CAB + "2026-01-02;1;1102;a;10;0\n2026-01-02;1;3101;a;0;10\n")
        codigo, r = correr("validar", bueno, solo_cabecera, "--ejercicio", "2026")
        self.assertEqual(codigo, 0)
        self.assertEqual(r["advertencias"], ["cab.csv: sin líneas de datos"])

    def test_29_de_febrero_segun_anio_bisiesto(self):
        texto = self.CAB + "29-02-{a};1;1102;a;100;0\n29-02-{a};1;3101;a;0;100\n"
        no_bisiesto = self.archivo("f26.csv", texto.format(a=2026))
        codigo, r = correr("validar", no_bisiesto, "--ejercicio", "2026")
        self.assertEqual(codigo, 1)
        self.assertEqual(r["errores_por_tipo"], {"fecha_invalida": 2})
        bisiesto = self.archivo("f28.csv", texto.format(a=2028))
        codigo, r = correr("validar", bisiesto, "--ejercicio", "2028")
        self.assertEqual(codigo, 0)
        self.assertEqual(r["rango_revisado"], {"desde": "2028-01-01", "hasta": "2028-12-31"})

    def test_cierre_por_termino_de_giro_un_29_de_febrero(self):
        # Aporte 500.000; gasto 80.000 pagado por banco. Pérdida 80.000.
        # Apertura al día siguiente (01-03-2028): Banco 420.000 y Resultado 80.000 al debe,
        # Capital 500.000 al haber. Activo 420.000 = 500.000 − 80.000.
        diario = self.archivo("tg.csv", self.CAB +
                              "2028-01-10;1;1102;Aporte;500.000;\n2028-01-10;1;3101;Aporte;;500.000\n"
                              "2028-02-10;2;5206;Gasto;80.000;\n2028-02-10;2;1102;Gasto;;80.000\n")
        codigo, r = correr("cierre", diario, "--fecha-cierre", "29-02-2028")
        self.assertEqual(codigo, 0)
        self.assertEqual(r["ejercicio"]["fecha_apertura"], "2028-03-01")
        self.assertEqual(r["resultado_del_ejercicio"], -80000)
        cierre = {x["cuenta"]: (x["debe"], x["haber"]) for x in r["asiento_cierre"]}
        self.assertEqual(cierre, {"3106": (80000, 0), "5206": (0, 80000)})
        apertura = {x["cuenta"]: (x["debe"], x["haber"]) for x in r["asiento_apertura"]}
        self.assertEqual(apertura, {"1102": (420000, 0), "3106": (80000, 0), "3101": (0, 500000)})
        self.assertEqual(r["asiento_apertura"][0]["comprobante"], "APERTURA-2028")
        self.assertEqual(r["cuadratura"]["apertura_activo"], 420000)
        self.assertEqual(r["cuadratura"]["apertura_pasivo_y_patrimonio"], 420000)

    def test_fin_de_anio_31_12_dentro_y_01_01_fuera(self):
        # Venta el 31-12-2026 (dentro) y arriendo el 01-01-2027 (fuera del ejercicio 2026).
        diario = self.archivo("fin.csv", self.CAB +
                              "2026-12-31;1;1102;Venta;200;0\n2026-12-31;1;4103;Venta;0;200\n"
                              "2027-01-01;2;5204;Arriendo;50;0\n2027-01-01;2;1102;Arriendo;0;50\n")
        codigo, r = correr("validar", diario, "--ejercicio", "2026")
        self.assertEqual(codigo, 1)
        self.assertEqual(r["errores_por_tipo"], {"fuera_de_ejercicio": 2})
        self.assertEqual({e["comprobante"] for e in r["errores"]}, {"2"})
        codigo, r = correr("cierre", diario, "--ejercicio", "2026")
        self.assertEqual(codigo, 0)
        self.assertEqual(r["resultado_del_ejercicio"], 200)      # el arriendo de 2027 no entra
        apertura = {x["cuenta"]: (x["debe"], x["haber"]) for x in r["asiento_apertura"]}
        self.assertEqual(apertura, {"1102": (200, 0), "3106": (0, 200)})
        self.assertTrue(any("2 línea(s) quedan fuera" in a for a in r["advertencias"]))
        codigo, r = correr("balance", diario, "--hasta", "31-12-2026")
        self.assertEqual((r["sumas"]["debitos"], r["resultado_del_ejercicio"]), (200, 200))

    def test_cierre_advierte_movimientos_anteriores_sin_apertura(self):
        # Diario con 2025 y 2026 sin asiento de apertura: al cerrar 2026 solo entra 2026
        # y el script debe advertir que los saldos de 2025 no se arrastran.
        diario = self.archivo("dos.csv", self.CAB +
                              "2025-06-01;1;1102;Aporte;1000;0\n2025-06-01;1;3101;Aporte;0;1000\n"
                              "2026-06-01;2;1102;Servicio;300;0\n2026-06-01;2;4103;Servicio;0;300\n")
        codigo, r = correr("cierre", diario, "--ejercicio", "2026")
        self.assertEqual(r["resultado_del_ejercicio"], 300)
        self.assertTrue(any("no se arrastran" in a for a in r["advertencias"]))
        # Con --desde explícito al primer registro, la apertura trae también el capital.
        codigo, r = correr("cierre", diario, "--ejercicio", "2026", "--desde", "2025-06-01")
        apertura = {x["cuenta"]: (x["debe"], x["haber"]) for x in r["asiento_apertura"]}
        self.assertEqual(apertura, {"1102": (1300, 0), "3101": (0, 1000), "3106": (0, 300)})

    def test_resultado_cero_y_patrimonio_deudor_en_8_columnas(self):
        # Aporte 1.000; retiro 300; servicio 200; gasto 200. Resultado 0.
        # Débitos: 1102 1.200 + 3105 300 + 5206 200 = 1.700 = créditos (3101 1.000 + 1102 500 + 4103 200).
        # Saldos deudores: 700 + 300 + 200 = 1.200; acreedores: 1.000 + 200 = 1.200.
        # Retiros (patrimonio deudor) va a la columna activo: 700 + 300 = 1.000 = pasivo.
        diario = self.archivo("cero.csv", self.CAB +
                              "2026-01-01;1;1102;Aporte;1000;0\n2026-01-01;1;3101;Aporte;0;1000\n"
                              "2026-01-02;2;3105;Retiro;300;0\n2026-01-02;2;1102;Retiro;0;300\n"
                              "2026-01-03;3;1102;Servicio;200;0\n2026-01-03;3;4103;Servicio;0;200\n"
                              "2026-01-04;4;5206;Gasto;200;0\n2026-01-04;4;1102;Gasto;0;200\n")
        codigo, r = correr("balance", diario, "--salida", self.dir / "o")
        self.assertEqual(codigo, 0)
        self.assertEqual(r["sumas"], {"debitos": 1700, "creditos": 1700, "saldo_deudor": 1200,
                                      "saldo_acreedor": 1200, "activo": 1000, "pasivo": 1000,
                                      "perdida": 200, "ganancia": 200})
        self.assertEqual((r["resultado_del_ejercicio"], r["tipo_resultado"]), (0, "cero"))
        self.assertEqual(r["sumas_iguales"], r["sumas"])
        filas = c.leer_csv(self.dir / "o" / "balance_8_columnas.csv")
        self.assertEqual(filas[-2]["nombre"], "RESULTADO DEL EJERCICIO")
        # En el clasificado, los retiros rebajan el patrimonio: 1.000 − 300 = 700 = activos.
        codigo, e = correr("estados", diario)
        self.assertEqual(codigo, 0)
        self.assertEqual(e["balance_clasificado"]["patrimonio"], 700)
        self.assertEqual(e["balance_clasificado"]["total_activos"], 700)
        self.assertEqual(e["saldos_contrarios_a_su_naturaleza"], [])

    def test_traspaso_de_utilidad_con_saldo_previo_en_resultado(self):
        # Apertura con 400.000 aún en 3106 (resultado anterior sin destinar); utilidad del
        # ejercicio 250.000 − 100.000 = 150.000. Con traspaso, 3103 recibe 400.000 + 150.000.
        # Banco: 1.000.000 + 250.000 − 100.000 = 1.150.000 = 600.000 + 550.000.
        diario = self.archivo("ut.csv", self.CAB +
                              "2026-01-01;1;1102;Apertura;1.000.000;\n2026-01-01;1;3101;Apertura;;600.000\n"
                              "2026-01-01;1;3106;Apertura;;400.000\n"
                              "2026-05-01;2;1102;Servicio;250.000;\n2026-05-01;2;4103;Servicio;;250.000\n"
                              "2026-06-01;3;5204;Arriendo;100.000;\n2026-06-01;3;1102;Arriendo;;100.000\n")
        codigo, r = correr("cierre", diario, "--ejercicio", "2026", "--traspasar-resultado")
        self.assertEqual(codigo, 0)
        cierre = {x["cuenta"]: (x["debe"], x["haber"]) for x in r["asiento_cierre"]}
        self.assertEqual(cierre, {"4103": (250000, 0), "5204": (0, 100000), "3106": (0, 150000)})
        apertura = {x["cuenta"]: (x["debe"], x["haber"]) for x in r["asiento_apertura"]}
        self.assertEqual(apertura, {"1102": (1150000, 0), "3101": (0, 600000), "3103": (0, 550000)})
        # Sin traspaso el saldo completo queda en 3106.
        codigo, r = correr("cierre", diario, "--ejercicio", "2026")
        apertura = {x["cuenta"]: (x["debe"], x["haber"]) for x in r["asiento_apertura"]}
        self.assertEqual(apertura["3106"], (0, 550000))

    def test_montos_negativos_parentesis_y_decimales(self):
        # Nota de crédito mal registrada con signo: "(119.000)" y "-100.000" son negativos.
        # El validador lo marca; el saldo neto igual es correcto: Clientes 1.190.000 − 119.000.
        diario = self.archivo("neg.csv", self.CAB +
                              "2026-01-05;1;1103;Venta;1.190.000;\n2026-01-05;1;4101;Venta;;1.000.000\n"
                              "2026-01-05;1;2105;Venta;;190.000\n"
                              "2026-01-09;2;1103;NC;(119.000);\n2026-01-09;2;4101;NC;;-100.000\n"
                              "2026-01-09;2;2105;NC;;-19.000\n")
        codigo, r = correr("validar", diario, "--ejercicio", "2026")
        self.assertEqual(codigo, 1)
        self.assertEqual(r["errores_por_tipo"], {"monto_negativo": 3})
        self.assertEqual(r["cuadratura"]["total_debe"], 1071000)      # 1.190.000 − 119.000
        codigo, m = correr("mayor", diario)
        clientes = [x for x in m["cuentas"] if x["cuenta"] == "1103"][0]
        self.assertEqual(clientes["saldo"], 1071000)
        # Montos con fracción de peso: se calcula, pero queda advertido.
        dec = self.archivo("dec.csv", self.CAB + "2026-01-05;1;1102;a;100,5;0\n2026-01-05;1;3101;a;0;100,5\n")
        codigo, r = correr("validar", dec, "--ejercicio", "2026")
        self.assertEqual(codigo, 0)
        self.assertEqual(r["cuadratura"]["total_debe"], "100.5")
        self.assertTrue(any("decimales" in a for a in r["advertencias"]))

    def test_plan_del_cliente_con_tipos_ganancia_y_perdida(self):
        plan = self.archivo("plan.csv", "codigo,nombre,tipo\n1,Caja,Activos\n3,Capital,Patrimonio\n"
                                        "4,Ventas,Ganancia\n5,Gastos,Pérdida\n")
        diario = self.archivo("d.csv", "Fecha,Asiento,Cuenta,Detalle,Cargo,Abono\n"
                                       "02/01/2026,1,1,Aporte,900,\n02/01/2026,1,3,Aporte,,900\n"
                                       "03/01/2026,2,1,Venta,500,\n03/01/2026,2,4,Venta,,500\n"
                                       "04/01/2026,3,5,Gasto,120,\n04/01/2026,3,1,Gasto,,120\n")
        codigo, r = correr("balance", diario, "--plan", plan)
        self.assertEqual(codigo, 0)
        # Caja 900 + 500 − 120 = 1.280; utilidad 500 − 120 = 380; 1.280 = 900 + 380.
        self.assertEqual((r["sumas"]["activo"], r["sumas"]["pasivo"]), (1280, 900))
        self.assertEqual((r["sumas"]["perdida"], r["sumas"]["ganancia"]), (120, 500))
        self.assertEqual(r["resultado_del_ejercicio"], 380)

    def test_comparar_cambio_de_signo_y_cuenta_que_desaparece(self):
        cab = TestComparar.CAB
        # Base: Banco deudor 1.000, Deudores varios 200, Capital acreedor 1.200.
        # Actual: Banco acreedor 300 (sobregiro), Existencias 1.500, Capital 1.200.
        base = self.archivo("b.csv", cab + "1102;Banco;1000;0;1000;0;1000;0;0;0\n"
                            "1105;Deudores varios;200;0;200;0;200;0;0;0\n"
                            "3101;Capital;0;1200;0;1200;0;1200;0;0\n")
        actual = self.archivo("a.csv", cab + "1102;Banco;0;300;0;300;0;300;0;0\n"
                              "1106;Existencias;1500;0;1500;0;1500;0;0;0\n"
                              "3101;Capital;0;1200;0;1200;0;1200;0;0\n")
        codigo, r = correr("comparar", base, actual, "--umbral-pct", "0", "--umbral-monto", "0")
        self.assertEqual(codigo, 0)
        v = {x["cuenta"]: x for x in r["variaciones_sobre_umbral"]}
        self.assertEqual(sorted(v), ["1102", "1105", "1106"])
        # Banco: −300 − 1.000 = −1.300 (−130 %); 1105: −200 (−100 %); 1106: +1.500, sin base.
        self.assertEqual((v["1102"]["variacion"], v["1102"]["variacion_pct"], v["1102"]["situacion"]),
                         (-1300, "-130.00", "cambia_de_signo"))
        self.assertEqual((v["1105"]["variacion"], v["1105"]["situacion"]), (-200, "desaparece"))
        self.assertEqual((v["1106"]["variacion"], v["1106"]["variacion_pct"], v["1106"]["situacion"]),
                         (1500, "", "nueva"))
        self.assertEqual(r["cuadratura"]["suma_variaciones"], 0)     # −1.300 − 200 + 1.500


class TestParametrosYFunciones(unittest.TestCase):
    def test_parametros_contabilidad(self):
        datos = c.cargar_parametros("contabilidad")
        adv = []
        self.assertEqual(lc.rango_ejercicio(2026, datos, adv),
                         (lc.date(2026, 1, 1), lc.date(2026, 12, 31)))
        self.assertEqual(adv, [])     # la fecha legal de cierre está verificada
        for nombre, p in datos["parametros"].items():
            if p["estado"] == "verificado":
                self.assertTrue(p["fuente_url"] and p["verificado_el"], nombre)
        conf = datos["configuracion"]
        self.assertEqual(conf["cuenta_resultado_ejercicio"], "3106")
        plan = lc.cargar_plan(lc.PLAN_POR_DEFECTO)
        for clave in ("cuenta_resultado_ejercicio", "cuenta_utilidades_acumuladas",
                      "cuenta_perdidas_acumuladas"):
            self.assertIn(conf[clave], plan)

    def test_construir_balance_directo(self):
        plan = {"1": {"nombre": "Caja", "tipo": "activo", "naturaleza": "deudora"},
                "4": {"nombre": "Ventas", "tipo": "ingreso", "naturaleza": "acreedora"}}
        b = lc.construir_balance({"1": [Decimal(100), Decimal(0)], "4": [Decimal(0), Decimal(100)]}, plan)
        self.assertTrue(b["cuadra"])
        self.assertEqual(b["resultado"], Decimal(100))
        self.assertEqual(b["fila_resultado"]["pasivo"], Decimal(100))
        self.assertEqual(lc.num(Decimal("1500.50")), "1500.5")
        self.assertEqual(lc.num(Decimal("1500.00")), 1500)


if __name__ == "__main__":
    unittest.main()
