"""Pruebas de scripts/activo_fijo.py. Los resultados esperados están calculados a mano
en los comentarios; no se obtienen del propio script. Los IPC y topes usados en las
pruebas de corrección monetaria son sintéticos."""
import contextlib
import io
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "scripts"))
import comunes as c  # noqa: E402
import activo_fijo as af  # noqa: E402

EJ = RAIZ / "assets" / "ejemplos"
CAB = "codigo;descripcion;cuenta;fecha_adquisicion;valor_adquisicion;vida_util_anios;valor_residual;metodo;condicion\n"


def correr(*argv):
    salida = argv[argv.index("--salida") + 1]
    with contextlib.redirect_stdout(io.StringIO()):
        codigo = af.main([str(a) for a in argv])
    return codigo, json.loads((Path(salida) / "resultado.json").read_text(encoding="utf-8"))


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.d = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def archivo(self, nombre, texto):
        p = self.d / nombre
        p.write_text(texto, encoding="utf-8")
        return p

    def activo(self, codigo, r):
        return next(a for a in r["activos"] if a["codigo"] == codigo)


class TestEjemploHistorico(Base):
    """assets/ejemplos/activos_ejemplo.csv al 30-11-2026, sin corrección monetaria.
    Depreciación acumulada al mes k de n = redondeo(base * k / n); cuota = diferencia.

    AF-001 camioneta: base 18.000.000 - 1 = 17.999.999, 84 meses, en uso desde 03/2024.
      Meses al corte: 10 + 12 + 11 = 33 -> 17.999.999*33/84 = 7.071.428,2 -> 7.071.428.
      Mes 32: 6.857.142,5 -> 6.857.142; cuota de noviembre = 214.286.
      Al cierre 2025 (22 meses): 4.714.285,5 -> 4.714.285; ejercicio 2026 = 2.357.143.
    AF-002 notebook: 1.200.000 en 36 meses desde 01/2026; 11 meses -> 366.666,7 -> 366.667;
      10 meses -> 333.333; cuota de noviembre = 33.334.
    AF-003 máquina, acelerada 5 años (60 meses) informada: base 8.999.999, desde 06/2025;
      18 meses -> 2.699.999,7 -> 2.700.000; 17 meses -> 2.549.999,7 -> 2.550.000; cuota 150.000.
      Normal (180 meses): 8.999.999*18/180 = 899.999,9 -> 900.000; diferencia 1.800.000.
    AF-004 escritorios: 84 meses desde 08/2019 terminan en 07/2026: acumulada 599.999, neto 1.
    AF-005 impresora: baja el 14/09/2026; 72 meses desde 05/2023; 8 + 12 + 12 + 9 = 41 meses ->
      480.000*41/72 = 273.333,3 -> 273.333; valor libro a la baja 206.667; sin saldo al corte.
    AF-006 terreno: no se deprecia.
    Totales: bruto 18.000.000 + 1.200.000 + 9.000.000 + 600.000 + 25.000.000 = 53.800.000;
      acumulada 7.071.428 + 366.667 + 2.700.000 + 599.999 = 10.738.094; neto 43.061.906;
      depreciación de noviembre 214.286 + 33.334 + 150.000 = 397.620.
    """

    def test_saldos_cuadro_y_asiento(self):
        codigo, r = correr("--activos", EJ / "activos_ejemplo.csv", "--corte", "2026-11-30",
                           "--salida", self.d / "o")
        self.assertEqual(codigo, 0)
        self.assertTrue(r["ok"])
        esperado = {"AF-001": (18000000, 7071428, 10928572, 214286, 33, 51),
                    "AF-002": (1200000, 366667, 833333, 33334, 11, 25),
                    "AF-003": (9000000, 2700000, 6300000, 150000, 18, 42),
                    "AF-004": (600000, 599999, 1, 0, 84, 0),
                    "AF-005": (0, 0, 0, 0, 41, 31),
                    "AF-006": (25000000, 0, 25000000, 0, 0, 0)}
        for cod, e in esperado.items():
            a = self.activo(cod, r)
            self.assertEqual((a["valor_bruto"], a["depreciacion_acumulada"], a["valor_neto"],
                              a["depreciacion_mes_corte"], a["meses_usados"], a["meses_restantes"]), e, cod)
        self.assertEqual(self.activo("AF-001", r)["depreciacion_ejercicio"], 2357143)
        self.assertEqual(self.activo("AF-003", r)["diferencia_con_depreciacion_normal"], 1800000)
        self.assertEqual(self.activo("AF-004", r)["estado"], "totalmente depreciado")
        self.assertEqual(self.activo("AF-005", r)["estado"], "dado de baja")
        t = r["totales"]
        self.assertEqual((t["valor_bruto"], t["depreciacion_acumulada"], t["valor_neto"],
                          t["depreciacion_mes_corte"]), (53800000, 10738094, 43061906, 397620))
        self.assertEqual(r["bajas"][0]["valor_libro_a_la_baja"], 206667)
        self.assertEqual([(x["comprobante"], x["cuenta"], x["debe"], x["haber"]) for x in r["asientos"]],
                         [("DEP-2026-11", "5207", 397620, 0), ("DEP-2026-11", "1290", 0, 397620)])
        self.assertTrue(all(v for k, v in r["cuadratura"].items() if not k.startswith("asiento_")))

        anual = [f for f in c.leer_csv(self.d / "o" / "cuadro_anual.csv") if f["codigo"] == "AF-001"]
        # 2024: 10 meses -> 2.142.857; 2025: 4.714.285 - 2.142.857 = 2.571.428
        self.assertEqual([(f["ejercicio"], f["depreciacion_ejercicio"]) for f in anual],
                         [("2024", "2142857"), ("2025", "2571428"), ("2026", "2357143")])
        mensual = [f for f in c.leer_csv(self.d / "o" / "cuadro_mensual.csv") if f["codigo"] == "AF-004"]
        self.assertEqual(len(mensual), 11)                     # enero a noviembre de 2026
        self.assertEqual(mensual[7]["depreciacion_mes"], "0")  # agosto: ya agotado
        # 599.999 - redondeo(599.999*77/84 = 549.999,1) = 50.000 en enero-julio
        self.assertEqual(sum(int(f["depreciacion_mes"]) for f in mensual), 50000)


class TestMetodos(Base):
    def test_acelerada_calculada_y_minimo(self):
        """Sin columna de vida acelerada: 10 años / 3 = 3,33 -> 3 años = 36 meses (con aviso).
        900.000 en 36 meses desde 01/2026, al 30/06/2026: 6 meses -> 150.000."""
        reg = self.archivo("a.csv", CAB + "A;Horno;1203;05/01/2026;900.000;10;0;acelerada;nuevo\n")
        _, r = correr("--activos", reg, "--corte", "2026-06-30", "--salida", self.d / "o")
        a = self.activo("A", r)
        self.assertEqual((a["vida_util_aplicada_meses"], a["depreciacion_acumulada"]), (36, 150000))
        self.assertTrue(any("vida útil acelerada calculada" in x for x in r["advertencias"]))
        # normal: 900.000*6/120 = 45.000 -> diferencia 105.000
        self.assertEqual(a["diferencia_con_depreciacion_normal"], 105000)
        for fila in ("A;Horno;1203;05/01/2026;900.000;2;0;acelerada;nuevo\n",     # vida total < mínimo
                     "A;Horno;1203;05/01/2026;900.000;10;0;acelerada;usado\n"):   # bien usado
            with self.assertRaises(c.ErrorDatos):
                correr("--activos", self.archivo("b.csv", CAB + fila), "--corte", "2026-06-30",
                       "--salida", self.d / "o")

    def test_31_5_bis_tramos(self):
        """Vida 15 años. Promedio 20.000 UF -> 1 año (12 meses). Promedio 60.000 UF -> un décimo
        = 1,5 -> 1 año. Vida 30 años con 60.000 UF -> 3 años (36 meses).
        600.000 en 12 meses desde 03/2026 al 31/08/2026: 6 meses -> 300.000."""
        reg = self.archivo("a.csv", CAB + "A;Equipo;1203;10/03/2026;600.000;15;0;31_5_bis;nuevo\n"
                                          "B;Galpón;1202;10/03/2026;600.000;30;0;31_5_bis;nuevo\n")
        base = ("--activos", reg, "--corte", "2026-08-31", "--salida", self.d / "o")
        _, r = correr(*base, "--promedio-ingresos-uf", "20000")
        self.assertEqual([a["vida_util_aplicada_meses"] for a in r["activos"]], [12, 12])
        self.assertEqual(self.activo("A", r)["depreciacion_acumulada"], 300000)
        _, r = correr(*base, "--promedio-ingresos-uf", "60.000")
        self.assertEqual([a["vida_util_aplicada_meses"] for a in r["activos"]], [12, 36])
        with self.assertRaises(c.ErrorDatos):                  # sobre el tope
            correr(*base, "--promedio-ingresos-uf", "100001")
        with self.assertRaises(c.ErrorDatos):                  # requisito no informado
            correr(*base)

    def test_instantanea_propyme(self):
        """2.000.000 adquiridos el 20/04/2026: se deprecia íntegro en abril, dejando $1."""
        reg = self.archivo("a.csv", CAB + "A;Vitrina;1205;20/04/2026;2.000.000;7;0;instantanea_propyme;nuevo\n")
        _, r = correr("--activos", reg, "--corte", "2026-11-30", "--regimen", "propyme_14d3",
                      "--salida", self.d / "o")
        a = self.activo("A", r)
        self.assertEqual((a["depreciacion_acumulada"], a["valor_neto"], a["depreciacion_mes_corte"],
                          a["depreciacion_ejercicio"]), (1999999, 1, 0, 1999999))
        abril = [f for f in c.leer_csv(self.d / "o" / "cuadro_mensual.csv") if f["periodo"] == "2026-04"]
        self.assertEqual(abril[0]["depreciacion_mes"], "1999999")
        with self.assertRaises(c.ErrorDatos):                  # sin régimen Pro Pyme
            correr("--activos", reg, "--corte", "2026-11-30", "--salida", self.d / "o")

    def test_transitoria_desactivada_y_vida_util_obligatoria(self):
        reg = self.archivo("a.csv", CAB + "A;Equipo;1203;20/04/2026;2.000.000;7;0;instantanea_transitoria;nuevo\n")
        with self.assertRaises(c.ErrorDatos) as e:
            correr("--activos", reg, "--corte", "2026-11-30", "--salida", self.d / "o")
        self.assertIn("[VERIFICAR", str(e.exception))
        reg = self.archivo("b.csv", CAB + "A;Equipo;1203;20/04/2026;2.000.000;;0;lineal;nuevo\n")
        with self.assertRaises(c.ErrorDatos):
            correr("--activos", reg, "--corte", "2026-11-30", "--salida", self.d / "o")

    def test_saldo_de_apertura(self):
        """Cliente que llega con libros: al 31/12/2025 valor bruto 1.000.000 y depreciación
        acumulada 400.000; vida 5 años desde 01/2024 -> usados 24, restan 36 meses.
        Al 30/06/2026: 400.000 + 600.000*6/36 = 500.000; cuota de junio 16.667
        (100.000 - redondeo(600.000*5/36 = 83.333,3))."""
        reg = self.archivo("a.csv", "codigo;descripcion;cuenta;fecha_adquisicion;valor_adquisicion;vida_util_anios;"
                                    "fecha_saldo;valor_bruto_saldo;dep_acumulada_saldo\n"
                                    "A;Torno;1203;15/01/2024;1.000.000;5;31/12/2025;1.000.000;400.000\n")
        _, r = correr("--activos", reg, "--corte", "2026-06-30", "--salida", self.d / "o")
        a = self.activo("A", r)
        self.assertEqual((a["depreciacion_acumulada"], a["depreciacion_mes_corte"], a["meses_restantes"]),
                         (500000, 16667, 30))

    def test_activo_sin_cuenta_no_bloquea_modo_historico(self):
        reg = self.archivo("a.csv", CAB + "A;Silla;;02/01/2026;120.000;10;0;lineal;nuevo\n")
        codigo, r = correr("--activos", reg, "--corte", "2026-03-31", "--salida", self.d / "o")
        self.assertEqual(codigo, 0)                            # 120.000*3/120 = 3.000
        self.assertEqual(r["totales"]["depreciacion_acumulada"], 3000)
        self.assertTrue(any("sin cuenta" in x for x in r["advertencias"]))


class TestCorreccionMonetaria(Base):
    """IPC sintético: 02/2025 = 100,0; 11/2025 = 103,0; 11/2026 = 107,12.
    Máquina de 1.000.000 adquirida el 10/03/2025, 5 años (60 meses), sin residual.
    2025: variación feb->nov = 3,0 %. Bruto 1.030.000 (CM 30.000). Meses de uso: 10.
          Depreciación = 1.030.000 * 10/60 = 171.666,7 -> 171.667. Restan 50 meses.
    2026: variación nov->nov = 107,12/103 - 1 = 4,0 %. Bruto 1.071.200 (CM 41.200).
          Depreciación acumulada actualizada 171.667 * 1,04 = 178.533,7 -> 178.534 (CM 6.867).
          Depreciación = (1.071.200 - 178.534) * 12/50 = 214.239,8 -> 214.240.
          Acumulada 392.774; neto 678.426.
    """
    REG = CAB + "M1;Máquina;1203;10/03/2025;1.000.000;5;0;lineal;nuevo\n"

    def test_dos_ejercicios_con_ipc(self):
        reg = self.archivo("a.csv", self.REG)
        ipc = self.archivo("ipc.csv", "Período;Índice\n2025-02;100,0\n2025-11;103,0\n2026-11;107,12\n")
        codigo, r = correr("--activos", reg, "--corte", "31/12/2026", "--ipc", ipc,
                           "--regimen", "general_14a", "--salida", self.d / "o")
        self.assertEqual(codigo, 0)
        a = self.activo("M1", r)
        self.assertEqual((a["valor_bruto"], a["depreciacion_acumulada"], a["valor_neto"], a["cm_valor_bruto"],
                          a["cm_depreciacion_acumulada"], a["depreciacion_ejercicio"], a["meses_restantes"]),
                         (1071200, 392774, 678426, 41200, 6867, 214240, 38))
        self.assertEqual([(x["comprobante"], x["cuenta"], x["debe"], x["haber"]) for x in r["asientos"]],
                         [("CM-AF-2026", "1203", 41200, 0), ("CM-AF-2026", "4203", 0, 41200),
                          ("CM-AF-2026", "5301", 6867, 0), ("CM-AF-2026", "1290", 0, 6867),
                          ("DEP-2026", "5207", 214240, 0), ("DEP-2026", "1290", 0, 214240)])
        self.assertTrue(r["cuadratura"]["asiento_cuadra"])
        anual = c.leer_csv(self.d / "o" / "cuadro_anual.csv")
        self.assertEqual((anual[0]["cm_valor_bruto"], anual[0]["depreciacion_ejercicio"],
                          anual[0]["valor_neto_cierre"]), ("30000", "171667", "858333"))
        self.assertFalse((self.d / "o" / "cuadro_mensual.csv").exists())

    def test_factores_publicados_y_falta_de_ipc(self):
        """Los mismos porcentajes entregados como tabla del ejercicio (mes 3 = adquisición en
        marzo; 'capital inicial' = saldo que viene del cierre anterior) dan igual resultado."""
        reg = self.archivo("a.csv", self.REG)
        fac = self.archivo("f.csv", "ejercicio;mes;porcentaje\n2025;3;3,0\n2026;Capital inicial;4,0%\n")
        _, r = correr("--activos", reg, "--corte", "2026-12-31", "--factores", fac, "--salida", self.d / "o")
        self.assertEqual(self.activo("M1", r)["valor_neto"], 678426)
        ipc = self.archivo("ipc.csv", "periodo;indice\n2025-02;100\n2025-11;103\n")
        with self.assertRaises(c.ErrorDatos) as e:
            correr("--activos", reg, "--corte", "2026-12-31", "--ipc", ipc, "--salida", self.d / "o")
        self.assertIn("2026-11", str(e.exception))

    def test_redondeo_y_variacion_negativa(self):
        """100 -> 103,26 = 3,26 % -> 3,3 % con un decimal; 100 -> 98 es negativa -> 0 %."""
        par = c.cargar_parametros("activo_fijo")
        ipc = self.archivo("ipc.csv", "periodo;indice\n2026-01;100\n2026-05;103,26\n2026-08;98\n")
        cm = af.Correccion(ipc, None, par, [])
        from datetime import date
        from decimal import Decimal
        # adquisición en febrero (IPC de enero) y cierre en junio (IPC de mayo)
        self.assertEqual(cm.factor(af.mi(date(2026, 2, 1)), date(2026, 6, 30), None), Decimal("1.033"))
        self.assertEqual(cm.factor(af.mi(date(2026, 2, 1)), date(2026, 9, 30), None), Decimal("1"))
        # adquisición en el mismo mes del cierre: sin corrección
        self.assertEqual(cm.factor(af.mi(date(2026, 6, 1)), date(2026, 6, 30), None), Decimal("1"))

    def test_propyme_no_admite_correccion_y_terreno_se_corrige(self):
        reg = self.archivo("a.csv", CAB + "T;Terreno;1201;10/03/2025;1.000.000;;0;no_deprecia;\n")
        ipc = self.archivo("ipc.csv", "periodo;indice\n2025-02;100\n2025-11;103\n")
        with self.assertRaises(c.ErrorDatos):
            correr("--activos", reg, "--corte", "2025-12-31", "--ipc", ipc, "--regimen", "propyme_14d3",
                   "--salida", self.d / "o")
        _, r = correr("--activos", reg, "--corte", "2025-12-31", "--ipc", ipc, "--regimen", "general_14a",
                      "--salida", self.d / "o")
        self.assertEqual((r["totales"]["valor_bruto"], r["totales"]["depreciacion_acumulada"]), (1030000, 0))


class TestCasosBorde(Base):
    """Casos borde agregados en la revisión; resultados calculados a mano."""

    def test_baja_en_el_mes_de_corte_entra_al_asiento(self):
        """Impresora de 480.000 en 72 meses desde 05/2023, baja el 14/09/2026, corte 30/09/2026.
        Mes 41 (septiembre): 480.000*41/72 = 273.333,3 -> 273.333; mes 40: 266.666,7 -> 266.667.
        La cuota de septiembre (6.666) está en la acumulada de la baja y debe ir al asiento."""
        reg = self.archivo("a.csv", CAB.replace("condicion", "condicion;fecha_baja") +
                           "I;Impresora;1206;05/05/2023;480.000;6;0;lineal;usado;14/09/2026\n")
        codigo, r = correr("--activos", reg, "--corte", "2026-09-30", "--salida", self.d / "o")
        self.assertEqual(codigo, 0)
        self.assertEqual(r["bajas"][0]["depreciacion_acumulada"], 273333)
        self.assertEqual([(x["comprobante"], x["cuenta"], x["debe"], x["haber"]) for x in r["asientos"]],
                         [("DEP-2026-09", "5207", 6666, 0), ("DEP-2026-09", "1290", 0, 6666)])
        # al mes siguiente el bien ya no genera depreciación
        _, r = correr("--activos", reg, "--corte", "2026-10-31", "--salida", self.d / "o")
        self.assertEqual((r["asientos"], r["totales"]["valor_bruto"]), ([], 0))

    def test_adquisicion_el_31_de_diciembre(self):
        """1.200.000 a 1 año, comprado el 31/12/2025. Al 31/12/2025: un mes (fracción cuenta
        como mes completo) = 100.000. Al 31/12/2026: los 12 meses terminan en 11/2026, así que
        diciembre 2026 no tiene cuota; ejercicio 2026 = 1.100.000 y el bien queda agotado."""
        reg = self.archivo("a.csv", CAB + "H;Herramienta;1203;31/12/2025;1.200.000;1;0;lineal;nuevo\n")
        _, r = correr("--activos", reg, "--corte", "31/12/2025", "--salida", self.d / "o")
        a = self.activo("H", r)
        self.assertEqual((a["depreciacion_acumulada"], a["depreciacion_mes_corte"], a["meses_restantes"]),
                         (100000, 100000, 11))
        self.assertEqual(r["asientos"][0]["comprobante"], "DEP-2025-12")
        _, r = correr("--activos", reg, "--corte", "31/12/2026", "--salida", self.d / "o")
        a = self.activo("H", r)
        self.assertEqual((a["depreciacion_acumulada"], a["depreciacion_mes_corte"], a["depreciacion_ejercicio"],
                          a["valor_neto"], a["estado"]), (1200000, 0, 1100000, 0, "totalmente depreciado"))
        self.assertEqual(r["asientos"], [])

    def test_saldo_de_apertura_en_febrero_bisiesto(self):
        """fecha_saldo debe ser fin de mes: 29/02/2028 vale, 28/02/2028 no (2028 es bisiesto).
        600.000 a 5 años desde 01/2027; al 29/02/2028 lleva 14 meses y 140.000; restan 46 meses
        y 460.000. Marzo de 2028: 460.000/46 = 10.000 -> acumulada 150.000."""
        cab = ("codigo;descripcion;cuenta;fecha_adquisicion;valor_adquisicion;vida_util_anios;"
               "fecha_saldo;valor_bruto_saldo;dep_acumulada_saldo\n")
        reg = self.archivo("a.csv", cab + "B;Balanza;1203;10/01/2027;600.000;5;29/02/2028;600.000;140.000\n")
        _, r = correr("--activos", reg, "--corte", "2028-03-31", "--salida", self.d / "o")
        a = self.activo("B", r)
        self.assertEqual((a["depreciacion_acumulada"], a["depreciacion_mes_corte"], a["meses_restantes"]),
                         (150000, 10000, 45))
        reg = self.archivo("b.csv", cab + "B;Balanza;1203;10/01/2027;600.000;5;28/02/2028;600.000;140.000\n")
        with self.assertRaises(c.ErrorDatos):
            correr("--activos", reg, "--corte", "2028-03-31", "--salida", self.d / "o")

    def test_correccion_de_bien_comprado_en_diciembre(self):
        """Adquirido el 15/12/2026, cierre 31/12/2026: el período va del mes anterior a la
        adquisición al mes anterior al balance (noviembre a noviembre): sin corrección y sin
        necesidad de IPC. Depreciación: 1.000.000 * 1/60 = 16.666,7 -> 16.667."""
        reg = self.archivo("a.csv", CAB + "D;Equipo;1203;15/12/2026;1.000.000;5;0;lineal;nuevo\n")
        ipc = self.archivo("ipc.csv", "periodo;indice\n2026-01;100\n")
        codigo, r = correr("--activos", reg, "--corte", "2026-12-31", "--ipc", ipc, "--regimen", "general_14a",
                           "--salida", self.d / "o")
        self.assertEqual(codigo, 0)
        a = self.activo("D", r)
        self.assertEqual((a["valor_bruto"], a["cm_valor_bruto"], a["depreciacion_ejercicio"], a["valor_neto"]),
                         (1000000, 0, 16667, 983333))
        self.assertEqual([(x["comprobante"], x["cuenta"], x["debe"], x["haber"]) for x in r["asientos"]],
                         [("DEP-2026", "5207", 16667, 0), ("DEP-2026", "1290", 0, 16667)])

    def test_cierre_con_saldo_de_apertura_y_alta_del_ejercicio(self):
        """Porcentajes sintéticos 2026: capital inicial 3,5 %; adquisiciones de julio 1,2 %.
        X (saldo al 31/12/2025: bruto 2.000.000, acumulada 500.000; 10 años desde 01/2023, 36
          meses usados, restan 84): bruto 2.070.000 (CM 70.000); acumulada 517.500 (CM 17.500);
          depreciación (2.070.000 - 517.500) * 12/84 = 221.785,7 -> 221.786.
        Y (840.000 el 20/07/2026, 7 años): bruto 850.080 (CM 10.080); depreciación
          850.080 * 6/84 = 60.720.
        Asiento: 1203 debe 80.080 / 4203 haber 80.080; 5301 debe 17.500 / 1290 haber 17.500;
          5207 debe 282.506 / 1290 haber 282.506.
        Totales: bruto 2.920.080; acumulada 517.500 + 221.786 + 60.720 = 800.006; neto 2.120.074."""
        reg = self.archivo("a.csv", "codigo;descripcion;cuenta;fecha_adquisicion;valor_adquisicion;vida_util_anios;"
                                    "fecha_saldo;valor_bruto_saldo;dep_acumulada_saldo\n"
                                    "X;Prensa;1203;05/01/2023;1.800.000;10;31/12/2025;2.000.000;500.000\n"
                                    "Y;Compresor;1203;20/07/2026;840.000;7;;;\n")
        fac = self.archivo("f.csv", "ejercicio;mes;porcentaje\n2026;0;3,5\n2026;julio;1,2\n")
        codigo, r = correr("--activos", reg, "--corte", "2026-12-31", "--factores", fac,
                           "--regimen", "general_14a", "--salida", self.d / "o")
        self.assertEqual(codigo, 0)
        self.assertEqual([(x["comprobante"], x["cuenta"], x["debe"], x["haber"]) for x in r["asientos"]],
                         [("CM-AF-2026", "1203", 80080, 0), ("CM-AF-2026", "4203", 0, 80080),
                          ("CM-AF-2026", "5301", 17500, 0), ("CM-AF-2026", "1290", 0, 17500),
                          ("DEP-2026", "5207", 282506, 0), ("DEP-2026", "1290", 0, 282506)])
        t = r["totales"]
        self.assertEqual((t["valor_bruto"], t["depreciacion_acumulada"], t["valor_neto"]),
                         (2920080, 800006, 2120074))
        self.assertEqual(self.activo("X", r)["meses_restantes"], 72)

    def test_indices_y_factores_con_tres_decimales(self):
        """Un índice '107,123' o un factor '1,035' son decimales, no miles.
        IPC 100,000 -> 103,500 = 3,5 %; factor publicado 1,035 = 3,5 %; un factor 35 (porcentaje
        puesto en la columna factor) se rechaza."""
        from datetime import date
        from decimal import Decimal
        par = c.cargar_parametros("activo_fijo")
        ipc = self.archivo("ipc.csv", "periodo;indice\n2025-11;100,000\n2026-11;103.500\n")
        fac = self.archivo("f.csv", "ejercicio;mes;factor\n2026;0;1,035\n")
        cm = af.Correccion(ipc, None, par, [])
        self.assertEqual(cm.factor(af.mi(date(2025, 12, 31)), date(2026, 12, 31), None), Decimal("1.035"))
        cm = af.Correccion(None, fac, par, [])
        self.assertEqual(cm.factor(af.mi(date(2025, 12, 31)), date(2026, 12, 31), 0), Decimal("1.035"))
        with self.assertRaises(c.ErrorDatos):
            af.Correccion(None, self.archivo("g.csv", "ejercicio;mes;factor\n2026;0;35\n"), par, [])

    def test_registro_vacio_y_activo_posterior_al_corte(self):
        with self.assertRaises(c.ErrorDatos):
            correr("--activos", self.archivo("v.csv", CAB), "--corte", "2026-11-30", "--salida", self.d / "o")
        reg = self.archivo("a.csv", CAB + "F;Futuro;1203;02/01/2027;500.000;5;0;lineal;nuevo\n")
        codigo, r = correr("--activos", reg, "--corte", "2026-12-31", "--salida", self.d / "o")
        self.assertEqual((codigo, r["totales"]["activos"], r["asientos"]), (0, 0, []))
        self.assertTrue(any("excluidos: F" in x for x in r["advertencias"]))


class TestParametros(Base):
    def test_archivo_de_parametros_bien_formado(self):
        datos = c.cargar_parametros("activo_fijo")
        for nombre, p in datos["parametros"].items():
            self.assertIn("norma", p, nombre)
            if p["estado"] == "verificado":
                self.assertTrue(p["fuente_url"].startswith("https://"), nombre)
                self.assertEqual(p["verificado_el"], "2026-12-20", nombre)
        self.assertFalse(datos["parametros"]["instantanea_transitoria_habilitada"]["valor"])

    def test_sin_valor_se_detiene(self):
        """Si un tope no tiene valor cargado, el script no calcula con un número supuesto."""
        d = self.d / "par"
        d.mkdir()
        datos = json.loads((RAIZ / "parametros" / "activo_fijo.json").read_text(encoding="utf-8"))
        datos["parametros"]["bis_tramo1_tope_ingresos_uf"]["valor"] = None
        (d / "activo_fijo.json").write_text(json.dumps(datos), encoding="utf-8")
        reg = self.archivo("a.csv", CAB + "A;Equipo;1203;10/03/2026;600.000;15;0;31_5_bis;nuevo\n")
        with self.assertRaises(c.ErrorDatos) as e:
            correr("--activos", reg, "--corte", "2026-08-31", "--promedio-ingresos-uf", "20000",
                   "--parametros", d, "--salida", self.d / "o")
        self.assertIn("[VERIFICAR", str(e.exception))
        shutil.rmtree(d)


if __name__ == "__main__":
    unittest.main()
