"""Pruebas de scripts/remuneraciones.py. Los valores esperados están calculados a mano
con indicadores FICTICIOS: UF 40.000, UTM 70.000, ingreso mínimo 500.000, tope AFP/salud
90 UF (3.600.000), tope AFC 135 UF (5.400.000), mutual 0,93%, AFP capital 11%, modelo 10,5%.
Período 2026-11: cotización del empleador Ley 21.735 = 0,1% + 3,4% (incluye SIS)."""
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
import remuneraciones as r

EJ = RAIZ / "assets" / "ejemplos"
TRAB = EJ / "trabajadores_ejemplo.csv"
IND = EJ / "indicadores_periodo_ejemplo.json"


def por_rut(ruta):
    return {f["rut"]: f for f in c.leer_csv(ruta)}


class TestImpuestoUnico(unittest.TestCase):
    def setUp(self):
        par = c.cargar_parametros("remuneraciones")
        self.tramos = r.validar_tramos(par["parametros"]["impuesto_unico_tramos_utm"]["valor"])

    def test_tramos_a_mano(self):
        utm = 70000
        # 13,5 UTM = 945.000: exento hasta ese monto inclusive.
        self.assertEqual(r.impuesto_unico(945000, utm, self.tramos), 0)
        # 1.000.000 (14,29 UTM): 4% - 0,54 UTM = 40.000 - 37.800
        self.assertEqual(r.impuesto_unico(1000000, utm, self.tramos), 2200)
        # 2.100.000 (30 UTM, límite): 84.000 - 37.800
        self.assertEqual(r.impuesto_unico(2100000, utm, self.tramos), 46200)
        # 3.000.000 (42,86 UTM): 8% - 1,74 UTM = 240.000 - 121.800
        self.assertEqual(r.impuesto_unico(3000000, utm, self.tramos), 118200)
        # 4.770.000 (68,14 UTM): 13,5% - 4,49 UTM = 643.950 - 314.300
        self.assertEqual(r.impuesto_unico(4770000, utm, self.tramos), 329650)
        # 6.000.000 (85,71 UTM): 23% - 11,14 UTM = 1.380.000 - 779.800
        self.assertEqual(r.impuesto_unico(6000000, utm, self.tramos), 600200)
        # 7.000.000 (100 UTM): 30,4% - 17,8 UTM = 2.128.000 - 1.246.000
        self.assertEqual(r.impuesto_unico(7000000, utm, self.tramos), 882000)
        # 10.000.000 (142,86 UTM): 35% - 23,32 UTM = 3.500.000 - 1.632.400
        self.assertEqual(r.impuesto_unico(10000000, utm, self.tramos), 1867600)
        # 25.000.000 (357,14 UTM): 40% - 38,82 UTM = 10.000.000 - 2.717.400
        self.assertEqual(r.impuesto_unico(25000000, utm, self.tramos), 7282600)
        self.assertEqual(r.impuesto_unico(0, utm, self.tramos), 0)

    def test_tramos_inconsistentes_se_rechazan(self):
        malos = [{"hasta_utm": 13.5, "factor": 0, "rebaja_utm": 0},
                 {"hasta_utm": None, "factor": 0.04, "rebaja_utm": 0.99}]
        with self.assertRaises(c.ErrorDatos):
            r.validar_tramos(malos)


class TestCotizacionEmpleador(unittest.TestCase):
    def setUp(self):
        self.par = c.cargar_parametros("remuneraciones")

    def test_tramos_por_periodo(self):
        adv = []
        antes = r.cotizacion_empleador(self.par, "2025-07", {}, adv)
        self.assertEqual((antes["cuenta_individual"], antes["seguro_social"], antes["incluye_sis"]),
                         (Decimal(0), Decimal(0), False))
        t1 = r.cotizacion_empleador(self.par, "2025-08", {}, adv)
        self.assertEqual((t1["cuenta_individual"], t1["seguro_social"], t1["incluye_sis"]),
                         (Decimal("0.001"), Decimal("0.009"), False))
        t2 = r.cotizacion_empleador(self.par, "2026-12", {}, adv)
        self.assertEqual((t2["cuenta_individual"], t2["seguro_social"], t2["incluye_sis"]),
                         (Decimal("0.001"), Decimal("0.034"), True))
        self.assertEqual(adv, [])

    def test_futuro_advierte_y_sin_tramo_se_detiene(self):
        # Agosto 2027 a julio 2028: 0,25% cuenta individual + 4% Seguro Social (1,5% + 2,5%) = 4,25%.
        adv = []
        t3 = r.cotizacion_empleador(self.par, "2028-07", {}, adv)
        self.assertEqual((t3["cuenta_individual"], t3["seguro_social"], t3["incluye_sis"]),
                         (Decimal("0.0025"), Decimal("0.04"), True))
        self.assertEqual(adv, [])
        # Un tramo futuro no verificado se usa, pero deja el aviso [VERIFICAR].
        import copy
        par = copy.deepcopy(self.par)
        par["parametros"]["cotizacion_empleador_ley_21735_futuro"]["estado"] = "por_verificar"
        r.cotizacion_empleador(par, "2027-08", {}, adv)
        self.assertTrue(any("VERIFICAR" in a for a in adv))
        # Desde agosto de 2028 no hay tramo cargado: el script se detiene en vez de inventar la tasa.
        for periodo in ("2028-08", "2031-01"):
            with self.assertRaises(c.ErrorDatos) as cm:
                r.cotizacion_empleador(self.par, periodo, {}, [])
            self.assertIn("VERIFICAR", str(cm.exception))


class TestNominaEjemplo(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.res = r.procesar(TRAB, IND, "2026-11", cls.tmp.name)
        cls.liq = por_rut(Path(cls.tmp.name) / "liquidaciones.csv")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def comparar(self, rut, esperado):
        fila = self.liq[rut]
        for k, v in esperado.items():
            self.assertEqual(fila[k], str(v), f"{rut} {k}")

    def test_trabajador_indefinido_fonasa_con_gratificacion_topada(self):
        # Gratificación: 25% x 800.000 = 200.000 > tope 4,75 x 500.000 / 12 = 197.916,67 -> 197.917
        # Imponible 997.917. AFP 11% = 109.770,87; salud 7% = 69.854,19; AFC 0,6% = 5.987,50
        # Tributable 812.304 < 945.000 (13,5 UTM): exento.
        # Empleador: AFC 2,4% = 23.950,01; mutual 0,93% = 9.280,63; 0,1% = 997,92; 3,4% = 33.929,18
        self.comparar("11111111-1", {
            "gratificacion": 197917, "total_imponible": 997917, "total_no_imponible": 90000,
            "afp_trabajador": 109771, "salud_7": 69854, "salud_adicional": 0, "afc_trabajador": 5988,
            "base_tributable": 812304, "impuesto_unico": 0, "total_descuentos": 185613,
            "liquido": 902304, "sis": 0, "afc_empleador": 23950, "mutual": 9281,
            "empleador_cuenta_individual": 998, "empleador_seguro_social": 33929,
            "total_aportes_empleador": 68158, "costo_empleador": 1156075})

    def test_trabajador_sobre_tope_plazo_fijo_isapre_apv(self):
        # Imponible 5.500.000; base AFP/salud 3.600.000; base AFC 5.400.000.
        # AFP 10,5% = 378.000. Salud: 7% = 252.000; plan 7 UF = 280.000 -> adicional 28.000;
        # rebaja tributaria de salud topada en 7% x 3.600.000 = 252.000. AFC trabajador 0 (plazo fijo).
        # Tributable 5.500.000 - 378.000 - 252.000 - 100.000 (APV B) = 4.770.000 -> impuesto 329.650.
        # Líquido 5.500.000 - 378.000 - 280.000 - 100.000 - 329.650 - 300.000 = 4.112.350.
        # Empleador: AFC 3% x 5.400.000 = 162.000; mutual 33.480; 0,1% = 3.600; 3,4% = 122.400.
        self.comparar("22222222-2", {
            "tipo_contrato": "plazo_fijo", "base_afp_salud": 3600000, "base_afc": 5400000,
            "afp_trabajador": 378000, "salud_7": 252000, "salud_adicional": 28000,
            "afc_trabajador": 0, "apv": 100000, "base_tributable": 4770000,
            "impuesto_unico": 329650, "anticipos": 300000, "liquido": 4112350,
            "afc_empleador": 162000, "mutual": 33480, "empleador_cuenta_individual": 3600,
            "empleador_seguro_social": 122400, "total_aportes_empleador": 321480})

    def test_trabajador_dias_parciales_horas_extra_asignacion_familiar(self):
        # Sueldo 600.000 x 20/30 = 400.000. Hora extra: 600.000 x 7 / (30 x 42) = 3.333,33 x 1,5 = 5.000 x 10 = 50.000.
        # Gratificación 25% x 450.000 = 112.500 (bajo el tope). Imponible 562.500.
        # AFP 61.875; salud 39.375; AFC 3.375. Líquido 562.500 + 20.000 - 104.625 = 477.875.
        # Empleador: AFC 13.500; mutual 5.231,25; 0,1% = 562,5 -> 563; 3,4% = 19.125.
        self.comparar("12345678-5", {
            "sueldo": 400000, "horas_extra": 50000, "gratificacion": 112500, "total_imponible": 562500,
            "afp_trabajador": 61875, "salud_7": 39375, "afc_trabajador": 3375, "impuesto_unico": 0,
            "asignacion_familiar": 20000, "liquido": 477875, "afc_empleador": 13500, "mutual": 5231,
            "empleador_cuenta_individual": 563, "empleador_seguro_social": 19125,
            "total_aportes_empleador": 38419})

    def test_totales_y_cuadratura(self):
        res = self.res
        self.assertTrue(res["ok"])
        self.assertEqual(res["trabajadores"], 3)   # la fila vacía del CSV se descarta
        t = res["totales"]
        self.assertEqual(t["Total imponible"], 7060417)
        self.assertEqual(t["Líquido a pagar"], 5492529)      # 902.304 + 4.112.350 + 477.875
        self.assertEqual(t["Total aportes empleador"], 428057)  # 68.158 + 321.480 + 38.419
        self.assertEqual(res["impuesto_unico_f29"], 329650)
        # Previred: cotizaciones del trabajador 1.048.238 + aportes 428.057 - asignación familiar 20.000
        self.assertEqual(res["total_a_pagar_previred"], 1456295)
        self.assertTrue(all(v for v in res["cuadratura"].values() if isinstance(v, bool)))

    def test_asiento(self):
        filas = c.leer_csv(Path(self.tmp.name) / "asiento_remuneraciones.csv")
        saldos = {}
        for f in filas:
            self.assertEqual(f["fecha"], "2026-11-30")
            saldos[f["cuenta"]] = saldos.get(f["cuenta"], 0) + int(f["debe"]) - int(f["haber"])
        self.assertEqual(saldos, {"5201": 7150417, "5202": 428057, "2104": -1456295,
                                  "2106": -329650, "1111": -300000, "2103": -5492529})
        self.assertEqual(sum(saldos.values()), 0)
        self.assertEqual(sum(int(f["debe"]) for f in filas), 7598474)

    def test_control_previred(self):
        filas = c.leer_csv(Path(self.tmp.name) / "control_previred_lre.csv")
        m = {(f["destino"], f["concepto"]): int(f["monto"]) for f in filas}
        self.assertEqual(m[("AFP capital", "Cotización obligatoria y comisión (trabajador)")], 171646)
        self.assertEqual(m[("Seguro Social (FAPP)", "Cotización empleador Ley 21.735 (incluye SIS)")], 175454)
        self.assertEqual(m[("Fonasa", "Cotización de salud 7%")], 109229)
        self.assertEqual(m[("TOTAL", "Total a pagar en Previred")], 1456295)
        previred = [int(f["monto"]) for f in filas if f["contrastar_con"] == "Previred" and f["destino"] != "TOTAL"]
        self.assertEqual(sum(previred), 1456295)


class TestCasosEspeciales(unittest.TestCase):
    def correr(self, csv_txt, periodo="2026-11", ind_extra=None, ind_periodo=None):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "t.csv"
            p.write_text(csv_txt, encoding="utf-8")
            ind = json.loads(IND.read_text(encoding="utf-8"))
            ind["periodo"] = ind_periodo or periodo
            ind.update(ind_extra or {})
            pi = Path(d) / "i.json"
            pi.write_text(json.dumps(ind), encoding="utf-8")
            res = r.procesar(p, pi, periodo, Path(d) / "out")
            return res, por_rut(Path(d) / "out" / "liquidaciones.csv")

    def test_sis_aparte_antes_de_agosto_2026(self):
        # 2026-06: Ley 21.735 = 0,1% + 0,9% y el SIS (1,5% ficticio) se paga aparte.
        # Imponible 1.000.000: SIS 15.000; 0,1% = 1.000; 0,9% = 9.000; AFC 2,4% = 24.000; mutual 9.300.
        res, liq = self.correr("rut;nombre;sueldo base;tipo contrato;afp;salud\n"
                               "11.111.111-1;Ana;1.000.000;indefinido;capital;fonasa\n", periodo="2026-06")
        f = liq["11111111-1"]
        self.assertEqual((f["sis"], f["empleador_cuenta_individual"], f["empleador_seguro_social"]),
                         ("15000", "1000", "9000"))
        self.assertEqual(f["total_aportes_empleador"], "58300")
        # AFP 110.000; salud 70.000; AFC 6.000; tributable 814.000 exento; líquido 814.000
        self.assertEqual(f["liquido"], "814000")
        self.assertTrue(res["ok"])

    def test_rut_invalido_y_liquido_negativo_dan_salida_1(self):
        res, _ = self.correr("rut;nombre;sueldo base;tipo contrato;afp;salud;anticipos\n"
                             "11.111.111-2;Mal Rut;600.000;indefinido;capital;fonasa;\n"
                             "22.222.222-2;Negativo;600.000;indefinido;capital;fonasa;900.000\n")
        self.assertFalse(res["ok"])
        self.assertEqual(len(res["partidas_sin_resolver"]), 2)
        self.assertTrue(res["cuadratura"]["asiento_cuadra"])

    def test_errores_de_datos(self):
        base = "rut;nombre;sueldo base;tipo contrato;afp;salud\n"
        with self.assertRaises(c.ErrorDatos):   # AFP sin tasa en los indicadores
            self.correr(base + "11.111.111-1;Ana;600.000;indefinido;inexistente;fonasa\n")
        with self.assertRaises(c.ErrorDatos):   # contrato desconocido
            self.correr(base + "11.111.111-1;Ana;600.000;honorarios;capital;fonasa\n")
        with self.assertRaises(c.ErrorDatos):   # indicadores de otro mes
            self.correr(base + "11.111.111-1;Ana;600.000;indefinido;capital;fonasa\n", ind_periodo="2026-10")
        with self.assertRaises(c.ErrorDatos):   # tasa en porcentaje en vez de proporción
            self.correr(base + "11.111.111-1;Ana;600.000;indefinido;capital;fonasa\n",
                        ind_extra={"tasas_afp": {"capital": 11}})

    def test_linea_de_comandos(self):
        with tempfile.TemporaryDirectory() as d:
            p = subprocess.run([sys.executable, str(RAIZ / "scripts" / "remuneraciones.py"),
                                "--trabajadores", str(TRAB), "--indicadores", str(IND),
                                "--periodo", "2026-11", "--salida", d], capture_output=True, text=True)
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertTrue(json.loads((Path(d) / "resultado.json").read_text(encoding="utf-8"))["ok"])
            p = subprocess.run([sys.executable, str(RAIZ / "scripts" / "remuneraciones.py"),
                                "--trabajadores", str(TRAB), "--indicadores", str(IND),
                                "--periodo", "2026-10", "--salida", d], capture_output=True, text=True)
            self.assertEqual(p.returncode, 2)


class TestCasosBordeRevision(TestCasosEspeciales):
    """Casos borde agregados en la revisión. Esperados calculados a mano con los indicadores
    ficticios (UF 40.000; UTM 70.000; IMM 500.000; tope AFP/salud 3.600.000; tope AFC
    5.400.000; mutual 0,93%; capital 11%; habitat 11,2%; modelo 10,5%) y, en 2026-11,
    cotización del empleador 0,1% + 3,4%."""
    test_sis_aparte_antes_de_agosto_2026 = None
    test_rut_invalido_y_liquido_negativo_dan_salida_1 = None
    test_errores_de_datos = None
    test_linea_de_comandos = None

    CAB = "rut;nombre;sueldo base;tipo contrato;afp;salud"

    def test_isapre_con_plan_menor_al_7_cotiza_el_7_y_tramo_del_4(self):
        # Plan 2 UF = 80.000 < 7% de 1.500.000 = 105.000 -> se cotiza 105.000, sin adicional.
        # AFP habitat 11,2% = 168.000; AFC 0,6% = 9.000.
        # Tributable 1.500.000 - 168.000 - 105.000 - 9.000 = 1.218.000 (17,4 UTM):
        #   4% = 48.720 - 0,54 x 70.000 (37.800) = 10.920.
        # Líquido 1.500.000 - 282.000 - 10.920 = 1.207.080.
        # Empleador: AFC 2,4% = 36.000; mutual 13.950; 0,1% = 1.500; 3,4% = 51.000 -> 102.450.
        res, liq = self.correr(self.CAB + ";plan isapre uf\n"
                               "11.111.111-1;Ana;1.500.000;Indefinido;AFP Hábitat;Isapre Ficticia;2\n")
        f = liq["11111111-1"]
        self.assertEqual((f["afp"], f["salud_7"], f["salud_adicional"]), ("habitat", "105000", "0"))
        self.assertEqual((f["base_tributable"], f["impuesto_unico"], f["liquido"]), ("1218000", "10920", "1207080"))
        self.assertEqual(f["total_aportes_empleador"], "102450")
        self.assertTrue(res["ok"])

    def test_rebaja_tributaria_de_salud_con_y_sin_tope(self):
        # Sueldo 2.000.000; AFP 11% = 220.000; AFC 12.000; 7% = 140.000.
        # (a) Plan 5 UF = 200.000: adicional 60.000; rebaja 200.000 (bajo el tope 7% x 3.600.000 = 252.000).
        #     Tributable 2.000.000 - 220.000 - 200.000 - 12.000 = 1.568.000 -> 62.720 - 37.800 = 24.920.
        #     Líquido 2.000.000 - 220.000 - 200.000 - 12.000 - 24.920 = 1.543.080.
        # (b) Plan 8 UF = 320.000: adicional 180.000; rebaja topada en 252.000.
        #     Tributable 2.000.000 - 220.000 - 252.000 - 12.000 = 1.516.000 -> 60.640 - 37.800 = 22.840.
        #     Líquido 2.000.000 - 220.000 - 320.000 - 12.000 - 22.840 = 1.425.160.
        res, liq = self.correr(self.CAB + ";plan isapre uf\n"
                               "11.111.111-1;Ana;2.000.000;indefinido;capital;Isapre Uno;5\n"
                               "22.222.222-2;Bruno;2.000.000;indefinido;capital;Isapre Uno;8\n")
        a, b = liq["11111111-1"], liq["22222222-2"]
        self.assertEqual((a["salud_adicional"], a["base_tributable"], a["impuesto_unico"], a["liquido"]),
                         ("60000", "1568000", "24920", "1543080"))
        self.assertEqual((b["salud_adicional"], b["base_tributable"], b["impuesto_unico"], b["liquido"]),
                         ("180000", "1516000", "22840", "1425160"))
        self.assertEqual(res["impuesto_unico_f29"], 47760)
        self.assertTrue(any("rebaja_salud_tope_proporcion" in x for x in res["advertencias"]))

    def test_apv_regimen_b_topado_en_50_uf_y_regimen_a_sin_rebaja(self):
        # Sueldo 6.000.000, plazo fijo, Fonasa, capital. Base AFP/salud 3.600.000:
        # AFP 396.000; salud 252.000; AFC trabajador 0. APV 2.500.000.
        # Régimen B: rebaja topada en 50 UF = 2.000.000 -> tributable 3.352.000 (47,89 UTM):
        #   8% = 268.160 - 1,74 x 70.000 (121.800) = 146.360. Líquido 6.000.000 - 3.148.000 - 146.360 = 2.705.640.
        # Régimen A: sin rebaja -> tributable 5.352.000 (76,46 UTM):
        #   23% = 1.230.960 - 11,14 x 70.000 (779.800) = 451.160. Líquido 2.400.840.
        _, liq = self.correr(self.CAB + ";apv;apv régimen\n"
                             "11.111.111-1;Ana;6.000.000;plazo fijo;capital;fonasa;2.500.000;B\n"
                             "22.222.222-2;Bruno;6.000.000;obra o faena;capital;fonasa;2.500.000;a\n")
        a, b = liq["11111111-1"], liq["22222222-2"]
        self.assertEqual((a["base_tributable"], a["impuesto_unico"], a["liquido"]), ("3352000", "146360", "2705640"))
        self.assertEqual((b["base_tributable"], b["impuesto_unico"], b["liquido"]), ("5352000", "451160", "2400840"))
        self.assertEqual(b["tipo_contrato"], "plazo_fijo")

    def test_sin_afp_y_sin_afc(self):
        # Sueldo 1.000.000; no cotiza AFP ni AFC: solo salud 70.000. Tributable 930.000 < 945.000: exento.
        # Empleador: mutual 9.300 + 0,1% 1.000 + 3,4% 34.000 = 44.300 (sin AFC ni SIS).
        res, liq = self.correr(self.CAB + ";cotiza afp;afc\n11.111.111-1;Ana;1.000.000;indefinido;;fonasa;N;no\n")
        f = liq["11111111-1"]
        self.assertEqual((f["afp_trabajador"], f["afc_trabajador"], f["afc_empleador"], f["base_afc"]), ("0", "0", "0", "0"))
        self.assertEqual((f["impuesto_unico"], f["liquido"], f["total_aportes_empleador"]), ("0", "930000", "44300"))
        self.assertTrue(any("no cotiza en AFP" in x for x in res["advertencias"]))
        self.assertEqual(res["total_a_pagar_previred"], 114300)   # 70.000 + 44.300
        self.assertTrue(res["cuadratura"]["previred_igual_cotizaciones_por_pagar"])

    def test_fin_de_anio_y_febrero_bisiesto(self):
        base = self.CAB + "\n11.111.111-1;Ana;1.000.000;indefinido;capital;fonasa\n"
        with tempfile.TemporaryDirectory() as d:
            for periodo, fecha in (("2026-12", "2026-12-31"), ("2028-02", "2028-02-29"), ("2027-02", "2027-02-28")):
                p = Path(d) / "t.csv"
                p.write_text(base, encoding="utf-8")
                ind = json.loads(IND.read_text(encoding="utf-8"))
                ind["periodo"] = periodo
                pi = Path(d) / "i.json"
                pi.write_text(json.dumps(ind), encoding="utf-8")
                res = r.procesar(p, pi, periodo, Path(d) / periodo)
                asiento = c.leer_csv(Path(d) / periodo / "asiento_remuneraciones.csv")
                self.assertEqual({f["fecha"] for f in asiento}, {fecha})
                self.assertEqual({f["comprobante"] for f in asiento}, {f"REM-{periodo}"})
                self.assertTrue(res["ok"])
            # 2028-02 cae en el tramo agosto 2027 - julio 2028: 0,25% = 2.500 y 4% = 40.000.
            liq = por_rut(Path(d) / "2028-02" / "liquidaciones.csv")["11111111-1"]
            self.assertEqual((liq["empleador_cuenta_individual"], liq["empleador_seguro_social"], liq["sis"]),
                             ("2500", "40000", "0"))

    def test_horas_extra_segun_jornada_y_monto_directo(self):
        # Jornada 44: 880.000 / 30 x 28 / 176 = 4.666,67; x 1,5 = 7.000; x 5 horas = 35.000.
        # Jornada 40: 800.000 / 30 x 28 / 160 = 4.666,67; x 1,5 = 7.000; x 3 = 21.000.
        # Monto directo 30.000 más gratificación fija 100.000 sobre sueldo 700.000 (AFP modelo 10,5%):
        #   imponible 830.000; AFP 87.150; salud 58.100; AFC 4.980; líquido 679.770.
        _, liq = self.correr("RUT,Nombre,Sueldo Base,Tipo Contrato,AFP,Salud,Horas Extra,Jornada Semanal,"
                             "Monto Horas Extra,Gratificación\n"
                             "11.111.111-1,Ana,880.000,indefinido,capital,fonasa,5,44,,\n"
                             "22.222.222-2,Bruno,800.000,indefinido,capital,fonasa,3,40,,no\n"
                             "12.345.678-5,Carla,700.000,indefinido,modelo,fonasa,,,30.000,100.000\n")
        self.assertEqual(liq["11111111-1"]["horas_extra"], "35000")
        self.assertEqual(liq["22222222-2"]["horas_extra"], "21000")
        f = liq["12345678-5"]
        self.assertEqual((f["horas_extra"], f["gratificacion"], f["total_imponible"]), ("30000", "100000", "830000"))
        self.assertEqual((f["afp_trabajador"], f["salud_7"], f["afc_trabajador"], f["liquido"]),
                         ("87150", "58100", "4980", "679770"))

    def test_dias_cero_dias_fuera_de_rango_negativos_y_archivo_vacio(self):
        # 0 días: sueldo 0, imponible 0, líquido 0 y sin aportes.
        res, liq = self.correr(self.CAB + ";días trabajados\n11.111.111-1;Ana;900.000;indefinido;capital;fonasa;0\n")
        f = liq["11111111-1"]
        self.assertEqual((f["sueldo"], f["total_imponible"], f["liquido"], f["total_aportes_empleador"]),
                         ("0", "0", "0", "0"))
        self.assertEqual(res["cuadratura"]["asiento_debe"], 0)
        self.assertTrue(res["ok"])
        with self.assertRaises(c.ErrorDatos):   # el sueldo mensual se divide por 30: 31 días no es válido
            self.correr(self.CAB + ";días trabajados\n11.111.111-1;Ana;900.000;indefinido;capital;fonasa;31\n")
        with self.assertRaises(c.ErrorDatos):   # bono negativo
            self.correr(self.CAB + ";bonos imponibles\n11.111.111-1;Ana;900.000;indefinido;capital;fonasa;-50.000\n")
        with self.assertRaises(c.ErrorDatos):   # solo encabezado
            self.correr(self.CAB + "\n")
        with self.assertRaises(c.ErrorDatos):   # falta columna obligatoria (salud)
            self.correr("rut;nombre;sueldo base;tipo contrato;afp\n11.111.111-1;Ana;900.000;indefinido;capital\n")

    def test_rut_repetido_y_sis_faltante(self):
        res, _ = self.correr(self.CAB + "\n11.111.111-1;Ana;900.000;indefinido;capital;fonasa\n"
                                        "11111111-1;Ana otra vez;900.000;indefinido;capital;fonasa\n")
        self.assertFalse(res["ok"])
        self.assertTrue(any("repetido" in p for p in res["partidas_sin_resolver"]))
        # Julio de 2026: el SIS todavía se paga aparte; sin tasa en los indicadores el script se detiene.
        with self.assertRaises(c.ErrorDatos):
            self.correr(self.CAB + "\n11.111.111-1;Ana;900.000;indefinido;capital;fonasa\n",
                        periodo="2026-07", ind_extra={"tasa_sis": None})

    def test_nombre_de_afp_con_espacios_y_prefijo(self):
        # 'AFP Plan Vital' en la nómina y 'PlanVital' en los indicadores son la misma AFP. 12% de 1.000.000.
        _, liq = self.correr(self.CAB + "\n11.111.111-1;Ana;1.000.000;indefinido;AFP Plan Vital;fonasa\n",
                             ind_extra={"tasas_afp": {"PlanVital": 0.12, "Capital": 0.11}})
        self.assertEqual((liq["11111111-1"]["afp"], liq["11111111-1"]["afp_trabajador"]), ("planvital", "120000"))

    def test_impuesto_en_los_limites_de_tramo(self):
        tramos = r.validar_tramos(c.cargar_parametros("remuneraciones")["parametros"]["impuesto_unico_tramos_utm"]["valor"])
        utm = 70000
        # 13,5 UTM + $1 = 945.001: 4% = 37.800,04 - 37.800 = 0,04 -> 0
        self.assertEqual(r.impuesto_unico(945001, utm, tramos), 0)
        # 50 UTM = 3.500.000: 8% = 280.000 - 121.800 = 158.200 (igual con 13,5%: 472.500 - 314.300)
        self.assertEqual(r.impuesto_unico(3500000, utm, tramos), 158200)
        # 310 UTM = 21.700.000: 35% = 7.595.000 - 1.632.400 = 5.962.600 (igual con 40%: 8.680.000 - 2.717.400)
        self.assertEqual(r.impuesto_unico(21700000, utm, tramos), 5962600)
        # 21.700.001: 40% = 8.680.000,4 - 2.717.400 = 5.962.600,4 -> 5.962.600
        self.assertEqual(r.impuesto_unico(21700001, utm, tramos), 5962600)
        self.assertEqual(r.impuesto_unico(-5, utm, tramos), 0)


if __name__ == "__main__":
    unittest.main()
