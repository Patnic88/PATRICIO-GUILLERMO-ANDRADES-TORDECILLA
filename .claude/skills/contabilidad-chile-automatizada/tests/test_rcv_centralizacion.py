"""Pruebas de scripts/rcv_centralizacion.py. Los valores esperados están calculados a mano."""
import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "scripts"))
import comunes as c  # noqa: E402
import rcv_centralizacion as rcv  # noqa: E402

EJ = RAIZ / "assets" / "ejemplos"
ENC_C = ("Nro;Tipo Doc;Tipo Compra;RUT Proveedor;Razón Social;Folio;Fecha Docto;Monto Exento;Monto Neto;"
         "Monto IVA Recuperable;Monto Iva No Recuperable;Codigo IVA No Rec.;Monto Total;Monto Neto Activo Fijo;"
         "IVA Activo Fijo;IVA uso Comun;IVA No Retenido")
ENC_V = "Nro;Tipo Doc;Rut cliente;Razón Social;Folio;Fecha Docto;Fecha Reclamo;Monto Exento;Monto Neto;Monto IVA;Monto total"
RUT_A, RUT_B = "76.111.111-6", "77333333-5"   # dígitos verificadores válidos (módulo 11)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def csv(self, nombre, encabezado, filas, cod="utf-8"):
        p = self.dir / nombre
        p.write_bytes(("\r\n".join([encabezado] + filas) + "\r\n").encode(cod))
        return str(p)

    def correr(self, *args):
        salida = self.dir / "salida"
        with contextlib.redirect_stdout(io.StringIO()):
            codigo = rcv.main(["--periodo", "2026-11", "--salida", str(salida), *args])
        res = json.loads((salida / "resultado_rcv.json").read_text(encoding="utf-8"))
        return codigo, res, salida

    def diario(self, salida, comprobante):
        filas = [f for f in c.leer_csv(salida / "libro_diario_centralizacion.csv") if f["comprobante"] == comprobante]
        return {(f["cuenta"], "D" if int(f["debe"]) else "H"): int(f["debe"]) or int(f["haber"]) for f in filas}


class TestEjemplo(Base):
    """Ventas: 33 (1.000.000 + 190.000) y (250.000 + 47.500); 34 exenta 300.000; 61 (100.000 + 19.000);
    56 (10.000 + 1.900). Compras: giro 400.000 + 76.000 y 200.000 + 38.000 (octubre); activo fijo
    500.000 + 95.000; sin derecho 50.000 + 9.500; exenta 80.000; NC 30.000 + 5.700; supermercado 20.000 + 3.800."""

    def test_rut_de_los_ejemplos(self):
        self.assertTrue(c.validar_rut(RUT_A) and c.validar_rut(RUT_B))

    def test_determinacion_y_asientos(self):
        cod, r, salida = self.correr("--ventas", str(EJ / "rcv_ventas_ejemplo.csv"),
                                     "--compras", str(EJ / "rcv_compras_ejemplo.csv"))
        self.assertEqual(cod, 0)
        self.assertTrue(r["ok"] and r["borrador"])
        d = r["determinacion"]
        self.assertEqual(d["debito_fiscal"], 220400)        # 190.000 + 47.500 - 19.000 + 1.900
        self.assertEqual(d["credito_fiscal_mes"], 207100)   # 76.000 + 38.000 + 95.000 + 3.800 - 5.700
        self.assertEqual(d["iva_activo_fijo_incluido_en_credito"], 95000)
        self.assertEqual(d["iva_no_recuperable"], 9500)
        self.assertEqual(d["iva_determinado"], 13300)       # 220.400 - 207.100
        self.assertEqual(d["remanente_periodo_siguiente"], 0)
        self.assertEqual(d["iva_a_pagar_borrador"], 13300)
        self.assertTrue(all(q["cuadra"] for q in r["cuadraturas"]))
        self.assertEqual(r["anomalias"], {"total": 1, "errores": 0, "por_codigo": {"DOCUMENTO_PERIODO_ANTERIOR": 1}})
        self.assertEqual(self.diario(salida, "CV-2026-11"),
                         {("1103", "D"): 1680400, ("4101", "H"): 1160000, ("4102", "H"): 300000, ("2105", "H"): 220400})
        self.assertEqual(self.diario(salida, "CC-2026-11"),
                         {("5102", "D"): 720000, ("1203", "D"): 500000, ("1107", "D"): 207100, ("5209", "D"): 9500,
                          ("2101", "H"): 1436600})

    def test_borrador_f29_codigos_y_marcadores(self):
        _, _, salida = self.correr("--ventas", str(EJ / "rcv_ventas_ejemplo.csv"),
                                   "--compras", str(EJ / "rcv_compras_ejemplo.csv"))
        f29 = c.leer_csv(salida / "resumen_f29.csv")
        self.assertTrue(all(f["estado"] == "BORRADOR" for f in f29))
        self.assertIn("BORRADOR NO DECLARADO", f29[0]["nota"])
        por_codigo = {f["codigo_monto"]: int(f["monto"]) for f in f29 if f["codigo_monto"]}
        # Las notas de crédito (510 y 528) van en positivo: el formulario las resta. 521 es el NETO de la
        # compra sin derecho a crédito (50.000), no su IVA; 762 es el crédito de supermercados (3.800).
        self.assertEqual(por_codigo, {"142": 300000, "502": 237500, "513": 1900, "510": 19000, "538": 220400,
                                      "562": 80000, "521": 50000, "520": 114000, "762": 3800, "525": 95000,
                                      "528": 5700, "504": 0, "537": 207100, "89": 13300, "77": 0})
        # 538 = 237.500 + 1.900 - 19.000; 537 = 114.000 + 3.800 + 95.000 - 5.700 + 0
        self.assertEqual(237500 + 1900 - 19000, por_codigo["538"])
        self.assertEqual(114000 + 3800 + 95000 - 5700, por_codigo["537"])
        super_ = [f for f in f29 if "supermercados" in f["concepto"]][0]
        self.assertEqual((super_["codigo_cantidad"], super_["cantidad"], super_["codigo_verificado"]), ("761", "1", "sí"))

    def test_codigo_no_verificado_queda_vacio_con_marcador(self):
        datos = json.loads((RAIZ / "parametros" / "iva.json").read_text(encoding="utf-8"))
        datos["parametros"]["f29_facturas_supermercados"]["estado"] = "por_verificar"
        (self.dir / "iva.json").write_text(json.dumps(datos), encoding="utf-8")
        _, _, salida = self.correr("--compras", str(EJ / "rcv_compras_ejemplo.csv"), "--parametros", str(self.dir))
        super_ = [f for f in c.leer_csv(salida / "resumen_f29.csv") if "supermercados" in f["concepto"]][0]
        self.assertEqual((super_["codigo_monto"], super_["monto"], super_["codigo_verificado"]), ("", "3800", "no"))
        self.assertIn("[VERIFICAR", super_["nota"])

    def test_remanente_anterior(self):
        cod, r, _ = self.correr("--ventas", str(EJ / "rcv_ventas_ejemplo.csv"),
                                "--compras", str(EJ / "rcv_compras_ejemplo.csv"), "--remanente-anterior", "20.000")
        d = r["determinacion"]
        self.assertEqual(cod, 0)
        self.assertEqual((d["total_creditos"], d["iva_determinado"], d["remanente_periodo_siguiente"]),
                         (227100, 0, 6700))          # 220.400 - (207.100 + 20.000) = -6.700

    def test_solo_ventas_con_boletas(self):
        cod, r, salida = self.correr("--ventas", str(EJ / "rcv_ventas_ejemplo.csv"), "--boletas-bruto", "119.000",
                                     "--cuenta-ventas", "4103")
        self.assertEqual(cod, 0)
        self.assertEqual(r["determinacion"]["debito_fiscal"], 239400)     # 220.400 + 19.000 (119.000 = 100.000 + 19.000)
        self.assertEqual(r["determinacion"]["iva_determinado"], 239400)
        self.assertEqual(self.diario(salida, "CV-2026-11"),
                         {("1103", "D"): 1680400, ("1101", "D"): 119000, ("4103", "H"): 1260000,
                          ("4102", "H"): 300000, ("2105", "H"): 239400})
        self.assertTrue(any("compras" in a for a in r["advertencias"]))

    def test_tasa_viene_de_parametros(self):
        datos = json.loads((RAIZ / "parametros" / "iva.json").read_text(encoding="utf-8"))
        datos["parametros"]["tasa_iva"]["valor"] = 0.10
        (self.dir / "iva.json").write_text(json.dumps(datos), encoding="utf-8")
        cod, r, _ = self.correr("--ventas", str(EJ / "rcv_ventas_ejemplo.csv"), "--parametros", str(self.dir))
        self.assertEqual(cod, 1)
        self.assertEqual(r["anomalias"]["por_codigo"], {"IVA_NO_CORRESPONDE_TASA": 4})   # las cuatro afectas


class TestArchivosDificiles(Base):
    def test_anomalias_en_ventas(self):
        ventas = self.csv("v.csv", ENC_V, [
            f"1;33;{RUT_A};Ñandú SpA;10;05/11/2026;;0;1.000.000;190.000;1.190.000",
            ";;;;;;;;;;",                                                         # fila vacía
            "2;33;76.111.111-9;RUT malo Ltda.;11;06/11/2026;;0;100.000;19.000;119.000",
            f"3;33;{RUT_A};Ñandú SpA;10;07/11/2026;;0;50.000;9.500;59.500",       # folio 10 repetido
            f"4;33;{RUT_A};Ñandú SpA;12;08/11/2026;;0;100.000;18.000;118.000",    # IVA debió ser 19.000
            f"5;33;{RUT_A};Ñandú SpA;13;30/10/2026;;0;10.000;1.900;11.900",       # fecha de octubre
            f"6;61;{RUT_A};Ñandú SpA;3;09/11/2026;;0;-20.000;-3.800;-23.800",     # NC que viene negativa
            f"7;999;{RUT_A};Ñandú SpA;14;09/11/2026;;0;1.000;190;1.190",          # tipo inexistente
            f"8;33;{RUT_A};Ñandú SpA;15;10/11/2026;11/11/2026;0;10.000;1.900;11.900",  # reclamada
        ], cod="cp1252")
        cod, r, salida = self.correr("--ventas", ventas)
        self.assertEqual(cod, 1)
        self.assertFalse(r["ok"])
        self.assertEqual(r["anomalias"]["por_codigo"],
                         {"DOCUMENTO_RECLAMADO": 1, "FECHA_FUERA_PERIODO": 1, "FOLIO_DUPLICADO": 1,
                          "IVA_NO_CORRESPONDE_TASA": 1, "RUT_INVALIDO": 1, "TIPO_DOC_DESCONOCIDO": 1})
        self.assertEqual(r["entradas"]["ventas"], {"archivo": ventas, "filas": 8, "documentos": 7})
        # 190.000 + 19.000 + 9.500 + 18.000 + 1.900 - 3.800 + 1.900 (el tipo 999 queda fuera)
        self.assertEqual(r["determinacion"]["debito_fiscal"], 236500)
        self.assertTrue(all(q["cuadra"] for q in r["cuadraturas"]))   # las anomalías no descuadran el asiento
        anom = c.leer_csv(salida / "anomalias.csv")
        self.assertEqual({a["folio"] for a in anom if a["codigo"] == "RUT_INVALIDO"}, {"11"})

    def test_uso_comun_requiere_factor(self):
        compras = self.csv("c.csv", ENC_C, [
            f"1;33;IVA Uso Común;{RUT_A};Proveedor Ficticio SpA;1;04/11/2026;0;100.000;0;;;119.000;;;19.000;"])
        cod, r, salida = self.correr("--compras", compras)
        self.assertEqual(cod, 1)
        self.assertEqual(r["anomalias"]["por_codigo"], {"IVA_USO_COMUN_SIN_FACTOR": 1})
        self.assertEqual(r["determinacion"]["credito_fiscal_mes"], 0)
        cod, r, salida = self.correr("--compras", compras, "--factor-proporcionalidad", "0,5")
        d = r["determinacion"]
        self.assertEqual(cod, 0)
        self.assertEqual((d["iva_uso_comun"], d["credito_fiscal_mes"], d["iva_no_recuperable"],
                          d["remanente_periodo_siguiente"]), (19000, 9500, 9500, 9500))
        self.assertEqual(self.diario(salida, "CC-2026-11"),
                         {("5102", "D"): 100000, ("1107", "D"): 9500, ("5209", "D"): 9500, ("2101", "H"): 119000})

    def test_factura_de_compra_con_retencion_y_activo_fijo_aparte(self):
        compras = self.csv("c.csv", ENC_C, [
            # Factura de compra (cambio de sujeto) con retención total: 100.000 + 19.000
            f"1;46;1;{RUT_A};Vendedor Retenido Ltda.;7;04/11/2026;0;100.000;19.000;;;119.000;;;;0",
            # Activo fijo cuyo IVA viene solo en 'IVA Activo Fijo': 200.000 + 38.000
            f"2;33;4;{RUT_B};Maquinaria Ficticia S.A.;8;05/11/2026;0;200.000;0;;;238.000;200.000;38.000;;",
            # Marcada como 'no corresponde incluir'
            f"3;33;7;{RUT_B};Maquinaria Ficticia S.A.;9;06/11/2026;0;10.000;1.900;;;11.900;;;;"])
        cod, r, salida = self.correr("--compras", compras, "--cuenta-activo-fijo", "1204")
        d = r["determinacion"]
        self.assertEqual(cod, 0)
        self.assertEqual(r["entradas"]["compras"]["no_corresponde_incluir"], 1)
        self.assertEqual((d["credito_fiscal_mes"], d["iva_activo_fijo_incluido_en_credito"]), (57000, 38000))
        self.assertEqual((d["iva_determinado"], d["remanente_periodo_siguiente"]), (0, 57000))
        self.assertEqual((d["iva_retenido_cambio_sujeto"], d["iva_a_pagar_borrador"]), (19000, 19000))
        self.assertEqual(self.diario(salida, "CC-2026-11"),
                         {("5102", "D"): 100000, ("1204", "D"): 200000, ("1107", "D"): 57000,
                          ("2101", "H"): 338000, ("2114", "H"): 19000})   # 119.000 + 238.000 - 19.000 retenido
        self.assertTrue(any("cambio de sujeto" in a for a in r["advertencias"]))

    def test_credito_fuera_de_plazo(self):
        compras = self.csv("c.csv", ENC_C, [
            f"1;33;Del Giro;{RUT_A};Proveedor Ficticio SpA;1;15/08/2026;0;100.000;19.000;;;119.000;;;;",   # 3 períodos
            f"2;33;Del Giro;{RUT_A};Proveedor Ficticio SpA;2;15/09/2026;0;100.000;19.000;;;119.000;;;;"])  # 2 períodos
        cod, r, _ = self.correr("--compras", compras)
        self.assertEqual(cod, 1)
        self.assertEqual(r["anomalias"]["por_codigo"], {"CREDITO_FUERA_DE_PLAZO": 1, "DOCUMENTO_PERIODO_ANTERIOR": 1})


ENC_V2 = ("Nro;Tipo Doc;Rut cliente;Razón Social;Folio;Fecha Docto;Fecha Reclamo;Monto Exento;Monto Neto;Monto IVA;"
          "Monto total;IVA Retenido Total;IVA Retenido Parcial;Valor Otro Imp.")


class TestCasosBorde(Base):
    """Casos agregados en la revisión. Todos los esperados están calculados a mano en los comentarios."""

    def f29(self, salida):
        return {f["codigo_monto"]: int(f["monto"]) for f in c.leer_csv(salida / "resumen_f29.csv") if f["codigo_monto"]}

    def test_factura_de_compra_con_total_rebajado_de_la_retencion(self):
        # El formato DTE del SII rebaja del total el IVA retenido en la factura de compra.
        # A: retención total. 100.000 + 19.000 - 19.000 retenido = total 100.000.
        # B: retención parcial. 200.000 + 38.000; IVA no retenido 30.400; retenido 7.600; total 230.400.
        compras = self.csv("c.csv", ENC_C, [
            f"1;46;1;{RUT_A};Vendedor Retenido Ltda.;7;04/11/2026;0;100.000;19.000;;;100.000;;;;0",
            f"2;46;1;{RUT_B};Otro Vendedor S.A.;8;05/11/2026;0;200.000;38.000;;;230.400;;;;30.400"])
        cod, r, salida = self.correr("--compras", compras)
        d = r["determinacion"]
        self.assertEqual(cod, 0)
        self.assertEqual(d["credito_fiscal_mes"], 57000)                      # 19.000 + 38.000
        self.assertEqual((d["iva_retenido_cambio_sujeto"], d["iva_retenido_cambio_sujeto_parcial"]), (26600, 7600))
        self.assertEqual((d["iva_determinado"], d["remanente_periodo_siguiente"], d["iva_a_pagar_borrador"]),
                         (0, 57000, 26600))
        # Proveedores: (119.000 - 19.000) + (238.000 - 7.600) = 330.400; debe 357.000 = haber 330.400 + 26.600
        self.assertEqual(self.diario(salida, "CC-2026-11"),
                         {("5102", "D"): 300000, ("1107", "D"): 57000, ("2101", "H"): 330400, ("2114", "H"): 26600})
        f29 = self.f29(salida)
        self.assertEqual((f29["520"], f29["39"]), (57000, 19000))             # 39 solo lleva la retención total

    def test_vendedor_retenido_en_ventas(self):
        # Factura de compra recibida con retención total: neto 100.000, IVA 19.000 retenido, total 100.000.
        # Factura propia: 200.000 + 38.000. Débito propio = 38.000; por cobrar = 100.000 + 238.000.
        ventas = self.csv("v.csv", ENC_V2, [
            f"1;46;{RUT_A};Comprador Retenedor SpA;500;03/11/2026;;0;100.000;19.000;100.000;19.000;0;",
            f"2;33;{RUT_B};Cliente Ficticio S.A.;11;04/11/2026;;0;200.000;38.000;238.000;0;0;"])
        cod, r, salida = self.correr("--ventas", ventas)
        self.assertEqual(cod, 0)
        self.assertEqual(r["determinacion"]["debito_fiscal"], 38000)
        self.assertEqual(self.diario(salida, "CV-2026-11"),
                         {("1103", "D"): 338000, ("4101", "H"): 300000, ("2105", "H"): 38000})
        f29 = self.f29(salida)
        self.assertEqual((f29["587"], f29["502"], f29["538"]), (100000, 38000, 38000))   # 587 es monto neto

    def test_cambio_de_anio_y_nota_de_credito_antigua(self):
        # Período enero 2027. Factura de noviembre 2026 (2 períodos: dentro de plazo), de octubre 2026
        # (3 períodos: fuera de plazo) y nota de crédito de septiembre 2026 (resta siempre, sin error de plazo).
        compras = self.csv("c.csv", ENC_C, [
            f"1;33;Del Giro;{RUT_A};Proveedor Ficticio SpA;1;15/11/2026;0;100.000;19.000;;;119.000;;;;",
            f"2;33;Del Giro;{RUT_A};Proveedor Ficticio SpA;2;15/10/2026;0;100.000;19.000;;;119.000;;;;",
            f"3;61;Del Giro;{RUT_A};Proveedor Ficticio SpA;3;10/09/2026;0;10.000;1.900;;;11.900;;;;"])
        cod, r, salida = self.correr("--compras", compras, "--periodo", "2027-01")
        self.assertEqual(cod, 1)
        self.assertEqual(r["periodo"], "2027-01")
        self.assertEqual(r["anomalias"]["por_codigo"], {"CREDITO_FUERA_DE_PLAZO": 1, "DOCUMENTO_PERIODO_ANTERIOR": 2})
        self.assertEqual(r["determinacion"]["credito_fiscal_mes"], 36100)     # 19.000 + 19.000 - 1.900
        self.assertEqual({f["fecha"] for f in c.leer_csv(salida / "libro_diario_centralizacion.csv")}, {"2027-01-31"})

    def test_febrero_bisiesto(self):
        ventas = self.csv("v.csv", ENC_V, [f"1;33;{RUT_A};Ñandú SpA;1;29/02/2028;;0;1.000;190;1.190"])
        cod, r, salida = self.correr("--ventas", ventas, "--periodo", "2028-02")
        self.assertEqual(cod, 0)
        self.assertEqual(r["determinacion"]["debito_fiscal"], 190)
        self.assertEqual({f["fecha"] for f in c.leer_csv(salida / "libro_diario_centralizacion.csv")}, {"2028-02-29"})

    def test_otros_impuestos_liquidacion_factura_y_monto_negativo(self):
        ventas = self.csv("v.csv", ENC_V2, [
            # Factura con impuesto adicional: 100.000 + 19.000 + 10.000 = 129.000 (sin anomalía)
            f"1;33;{RUT_A};Ñandú SpA;1;03/11/2026;;0;100.000;19.000;129.000;0;0;10.000",
            # Liquidación-factura: 50.000 + 9.500; queda fuera del débito y del asiento
            f"2;43;{RUT_B};Mandante Ficticio S.A.;2;04/11/2026;;0;50.000;9.500;59.500;0;0;",
            # Factura (documento que suma) con montos negativos: se informa y se usa tal como viene
            f"3;33;{RUT_A};Ñandú SpA;3;05/11/2026;;0;-10.000;-1.900;-11.900;0;0;"])
        cod, r, salida = self.correr("--ventas", ventas)
        self.assertEqual(cod, 1)
        self.assertEqual(r["anomalias"]["por_codigo"], {"LIQUIDACION_FACTURA": 1, "MONTO_NEGATIVO": 1})
        self.assertEqual(r["determinacion"]["debito_fiscal"], 17100)          # 19.000 - 1.900; sin los 9.500
        self.assertEqual(r["liquidaciones_factura_excluidas"], {"cantidad": 1, "iva": 9500, "total": 59500})
        # Por cobrar 129.000 - 11.900 = 117.100; ventas 90.000; IVA 17.100; otros impuestos 10.000
        self.assertEqual(self.diario(salida, "CV-2026-11"),
                         {("1103", "D"): 117100, ("4101", "H"): 90000, ("2105", "H"): 17100, ("2114", "H"): 10000})
        f29 = self.f29(salida)
        self.assertEqual((f29["818"], f29["538"]), (9500, 17100))             # 818 informado, no sumado en 538

    def test_codigo_con_vigencia_no_se_muestra_antes(self):
        ventas = self.csv("v.csv", ENC_V, [f"1;43;{RUT_B};Mandante Ficticio S.A.;2;04/06/2026;;0;50.000;9.500;59.500"])
        _, _, salida = self.correr("--ventas", ventas, "--periodo", "2026-06")
        fila = [f for f in c.leer_csv(salida / "resumen_f29.csv") if "iquidaciones-factura" in f["concepto"]][0]
        self.assertEqual((fila["codigo_monto"], fila["monto"]), ("", "9500"))
        self.assertIn("2026-07", fila["nota"])

    def test_uso_comun_en_columna_recuperable_y_activo_fijo_sin_detalle(self):
        # Uso común 100.000 + 19.000 con factor 0,3333: crédito 19.000 x 0,3333 = 6.332,7 -> 6.333; gasto 12.667.
        # Activo fijo 200.000 + 38.000 sin columnas de activo fijo: todo el neto va a la cuenta de activo.
        compras = self.csv("c.csv", ENC_C, [
            f"1;33;IVA Uso Común;{RUT_A};Proveedor Ficticio SpA;1;04/11/2026;0;100.000;19.000;;;119.000;;;;",
            f"2;33;Activo Fijo;{RUT_B};Maquinaria Ficticia S.A.;2;05/11/2026;0;200.000;38.000;;;238.000;;;;"])
        cod, r, salida = self.correr("--compras", compras, "--factor-proporcionalidad", "0,3333")
        d = r["determinacion"]
        self.assertEqual(cod, 0)
        self.assertEqual(r["anomalias"], {"total": 2, "errores": 0, "por_codigo": {
            "ACTIVO_FIJO_SIN_DETALLE": 1, "USO_COMUN_EN_IVA_RECUPERABLE": 1}})
        self.assertEqual((d["iva_uso_comun"], d["credito_uso_comun_aprovechable"], d["credito_fiscal_mes"],
                          d["iva_no_recuperable"], d["iva_activo_fijo_incluido_en_credito"]),
                         (19000, 6333, 44333, 12667, 38000))
        self.assertEqual(self.diario(salida, "CC-2026-11"),       # 100.000 + 200.000 + 44.333 + 12.667 = 357.000
                         {("5102", "D"): 100000, ("1203", "D"): 200000, ("1107", "D"): 44333, ("5209", "D"): 12667,
                          ("2101", "H"): 357000})

    def test_archivos_vacios_inexistentes_y_sin_columnas(self):
        vacio = self.dir / "vacio.csv"
        vacio.write_bytes(b"")
        with self.assertRaises(c.ErrorDatos):                       # ni encabezado: descarga fallida, no "sin movimiento"
            rcv.main(["--periodo", "2026-11", "--salida", str(self.dir / "s"), "--ventas", str(vacio)])
        with self.assertRaises(c.ErrorDatos):
            rcv.main(["--periodo", "2026-11", "--salida", str(self.dir / "s"), "--ventas", str(self.dir / "no_existe.csv")])
        sin_iva = self.csv("x.csv", "Tipo Doc;Rut cliente;Folio;Fecha Docto;Monto Neto;Monto total",
                           [f"33;{RUT_A};1;03/11/2026;1.000;1.190"])
        with self.assertRaises(c.ErrorDatos) as e:                  # falta 'Monto IVA': error de datos, no fila anómala
            rcv.main(["--periodo", "2026-11", "--salida", str(self.dir / "s"), "--ventas", sin_iva])
        self.assertIn("Monto IVA", str(e.exception))
        with self.assertRaises(c.ErrorDatos):
            rcv.main(["--periodo", "2026-11", "--salida", str(self.dir / "s"), "--ventas", sin_iva, "--boletas-bruto", "-1"])
        solo_encabezado = self.csv("e.csv", ENC_V, [])
        cod, r, salida = self.correr("--ventas", solo_encabezado, "--remanente-anterior", "5.000")
        self.assertEqual(cod, 0)                                    # período sin movimiento: remanente se arrastra
        self.assertEqual((r["determinacion"]["debito_fiscal"], r["determinacion"]["remanente_periodo_siguiente"]), (0, 5000))
        self.assertEqual(c.leer_csv(salida / "libro_diario_centralizacion.csv"), [])
        self.assertTrue(any("no tiene documentos" in a for a in r["advertencias"]))

    def test_ningun_dato_normativo_en_el_codigo(self):
        fuente = (RAIZ / "scripts" / "rcv_centralizacion.py").read_text(encoding="utf-8")
        for prohibido in ("0.19", "0,19", "1.19", "art.", "DL 825"):
            self.assertNotIn(prohibido, fuente)
        datos = json.loads((RAIZ / "parametros" / "iva.json").read_text(encoding="utf-8"))
        for nombre, p in datos["parametros"].items():
            if p["estado"] == "verificado":
                self.assertTrue(p["fuente_url"] and p["verificado_el"], nombre)
            if nombre.startswith("f29_") and p["estado"] == "verificado":
                self.assertIsNotNone(p["valor"]["monto"], nombre)


class TestUso(Base):
    def test_sin_archivos_es_error_de_uso(self):
        with self.assertRaises(c.ErrorDatos):
            rcv.main(["--periodo", "2026-11", "--salida", str(self.dir)])

    def test_codigos_de_salida_por_linea_de_comandos(self):
        script = str(RAIZ / "scripts" / "rcv_centralizacion.py")
        base = [sys.executable, script, "--salida", str(self.dir / "s")]
        ok = subprocess.run(base + ["--periodo", "2026-11", "--ventas", str(EJ / "rcv_ventas_ejemplo.csv")],
                            capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(ok.returncode, 0)
        self.assertTrue(json.loads(ok.stdout)["ok"])
        malo = subprocess.run(base + ["--periodo", "2026-13", "--ventas", str(EJ / "rcv_ventas_ejemplo.csv")],
                              capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(malo.returncode, 2)
        self.assertFalse(json.loads(malo.stdout)["ok"])
        falta = self.csv("x.csv", "Tipo Doc;Folio", ["33;1"])
        sin_col = subprocess.run(base + ["--periodo", "2026-11", "--ventas", falta],
                                 capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(sin_col.returncode, 2)
        self.assertIn("Falta la columna", json.loads(sin_col.stdout)["error"])
        mes_otro = subprocess.run(base + ["--periodo", "2026-12", "--ventas", str(EJ / "rcv_ventas_ejemplo.csv")],
                                  capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(mes_otro.returncode, 1)     # todas las fechas quedan fuera del período


if __name__ == "__main__":
    unittest.main()
