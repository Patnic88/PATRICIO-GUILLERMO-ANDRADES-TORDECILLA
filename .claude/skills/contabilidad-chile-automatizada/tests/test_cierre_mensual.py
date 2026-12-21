"""Pruebas de scripts/cierre_mensual.py: detección de insumos, pasos que fallan sin detener
a los demás, encadenamiento de meses, cartera y errores de uso. Los valores esperados están
calculados a mano en los comentarios (no con el propio script)."""
import contextlib
import io
import json
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "scripts"))
import comunes as c  # noqa: E402
import cierre_mensual as cm  # noqa: E402

DEMO = RAIZ / "assets" / "ejemplos" / "cliente_demo"
CAB_VENTAS = "Tipo Doc;Rut cliente;Razon Social;Folio;Fecha Docto;Monto Exento;Monto Neto;Monto IVA;Monto total"
CAB_COMPRAS = ("Tipo Doc;Tipo Compra;RUT Proveedor;Razon Social;Folio;Fecha Docto;Monto Exento;Monto Neto;"
               "Monto IVA Recuperable;Monto Total")


def escribir(ruta: Path, texto: str):
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_text(texto, encoding="utf-8")


def cliente_minimo(carpeta: Path, rut="77.123.456-9", nombre="Servicios Ñandú Limitada", **extra):
    escribir(carpeta / "cliente.json", json.dumps(dict({"rut": rut, "razon_social": nombre,
                                                        "regimen": "14D8", "cuentas": {"banco": "1102"}},
                                                       **extra), ensure_ascii=False))


def estados(e):
    return {p["paso"]: p["estado"] for p in e["pasos"]}


def main_silencioso(*argv):
    with contextlib.redirect_stdout(io.StringIO()) as salida:
        try:
            codigo = cm.main([str(a) for a in argv])
        except c.ErrorDatos:
            return 2, None
    return codigo, json.loads(salida.getvalue())


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.d = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def demo(self, nombre="demo"):
        destino = self.d / nombre
        shutil.copytree(DEMO, destino, ignore=shutil.ignore_patterns("salidas"))
        return destino


class TestInsumos(Base):
    def test_deteccion_por_nombre(self):
        cli = self.demo()
        ins, problemas = cm.detectar_insumos(cli, cli / "2026-11" / "insumos")
        self.assertEqual(problemas, [])
        self.assertEqual(ins["rcv_ventas"].name, "rcv_venta_2026-11.csv")
        self.assertEqual(ins["honorarios_recibidas"].name, "boletas_honorarios.csv")
        self.assertIsNone(ins["honorarios_emitidas"])
        self.assertIsNone(ins["libro_banco"])
        self.assertEqual(ins["activos"], cli / "activos.csv")        # registro permanente del cliente

    def test_emitidas_no_se_confunden_con_recibidas_y_activos_del_periodo_priman(self):
        cli = self.demo()
        d = cli / "2026-11" / "insumos"
        escribir(d / "Boletas_Honorarios_Emitidas_2026-11.CSV", "x\n")
        escribir(d / "activos_2026-11.csv", "x\n")
        ins, problemas = cm.detectar_insumos(cli, d)
        self.assertEqual(problemas, [])
        self.assertEqual(ins["honorarios_recibidas"].name, "boletas_honorarios.csv")
        self.assertEqual(ins["honorarios_emitidas"].name, "Boletas_Honorarios_Emitidas_2026-11.CSV")
        self.assertEqual(ins["activos"].name, "activos_2026-11.csv")

    def test_dos_archivos_para_un_insumo_no_se_adivina(self):
        cli = self.demo()
        d = cli / "2026-11" / "insumos"
        shutil.copy(d / "cartola_2026-11.csv", d / "cartola_copia.csv")
        e = cm.cerrar_cliente(cli, "2026-11")
        self.assertEqual(estados(e)["conciliacion"], "omitido")
        self.assertEqual(e["insumos_esperados_faltantes"], ["cartola"])
        self.assertEqual(e["estado"], "con_observaciones")
        self.assertTrue(any("deje uno solo" in a for a in e["advertencias"]))


class TestPasosConProblemas(Base):
    def test_un_paso_con_error_no_detiene_los_demas(self):
        cli = self.demo()
        d = cli / "2026-11" / "insumos"
        # RCV de ventas sin la columna obligatoria 'Monto IVA': el script de IVA sale con código 2.
        escribir(d / "rcv_venta_2026-11.csv", "Tipo Doc;Rut cliente;Folio;Fecha Docto;Monto Neto;Monto total\n"
                                              "33;77888888-2;101;02/11/2026;3000000;3570000\n")
        e = cm.cerrar_cliente(cli, "2026-11")
        est = estados(e)
        self.assertEqual(est["rcv"], "error")
        for paso in ("remuneraciones", "honorarios", "activo_fijo", "diario", "mayor", "balance", "estados"):
            self.assertEqual(est[paso], "ok", paso)
        self.assertEqual(e["estado"], "con_errores")
        self.assertFalse(e["ok"])
        # Sin centralización del RCV el diario tiene 10 + 5 + 3 + 2 = 20 líneas.
        self.assertEqual(e["diario"]["lineas"], 20)
        self.assertNotIn("iva_determinado", e["f29"])
        # El borrador conserva las retenciones: 28.120 + 61.000.
        self.assertEqual(e["f29"]["total_borrador_sin_ppm"], 89120)
        self.assertTrue(any("'rcv'" in x for x in e["decisiones_usuario"]))
        self.assertTrue((cli / "2026-11" / "salidas" / "informe_cierre.html").is_file())

    def test_paso_con_observaciones_queda_como_borrador(self):
        cli = self.demo()
        t = cli / "2026-11" / "insumos" / "trabajadores.csv"
        t.write_text(t.read_text(encoding="utf-8").replace("11.111.111-1", "11.111.111-9"), encoding="utf-8")
        codigo, e = main_silencioso("--cliente", cli, "--periodo", "2026-11")
        self.assertEqual(codigo, 1)
        self.assertEqual(estados(e)["remuneraciones"], "con_observaciones")
        self.assertEqual(e["estado"], "con_observaciones")
        self.assertTrue(any("BORRADOR" in a and "remuneraciones" in a for a in e["advertencias"]))
        paso = [p for p in e["pasos"] if p["paso"] == "remuneraciones"][0]
        self.assertIn("RUT inválido", paso["mensaje"])

    def test_nomina_sin_indicadores_es_error_del_paso(self):
        cli = self.demo()
        (cli / "2026-11" / "insumos" / "indicadores.json").unlink()
        e = cm.cerrar_cliente(cli, "2026-11")
        self.assertEqual(estados(e)["remuneraciones"], "error")
        self.assertEqual(estados(e)["balance"], "ok")
        self.assertEqual(e["estado"], "con_errores")
        self.assertEqual(e["insumos_esperados_faltantes"], ["indicadores"])

    def test_comprobante_generado_repetido_en_el_diario_manual(self):
        cli = self.demo()
        dm = cli / "2026-11" / "insumos" / "diario_manual.csv"
        dm.write_text(dm.read_text(encoding="utf-8") +
                      "30/11/2026;DEP-2026-11;5207;Depreciación;40.000;;;\n"
                      "30/11/2026;DEP-2026-11;1290;Depreciación;;40.000;;\n", encoding="utf-8")
        e = cm.cerrar_cliente(cli, "2026-11")
        self.assertEqual(estados(e)["diario"], "error")
        self.assertEqual(estados(e)["balance"], "omitido")
        self.assertEqual(e["estado"], "con_errores")

    def test_asiento_automatico_desactivado(self):
        cli = self.demo()
        conf = json.loads((cli / "cliente.json").read_text(encoding="utf-8"))
        conf["asientos_automaticos"]["remuneraciones"] = False
        escribir(cli / "cliente.json", json.dumps(conf, ensure_ascii=False))
        e = cm.cerrar_cliente(cli, "2026-11")
        self.assertNotIn("remuneraciones", e["diario"]["por_origen"])
        self.assertEqual(e["diario"]["lineas"], 21)
        # Sin el asiento de remuneraciones (gasto 2.138.000) el resultado sube a 3.360.000, y el
        # pago de sueldos del diario manual deja Remuneraciones por pagar con saldo deudor.
        self.assertEqual(e["balance"]["resultado_acumulado"], 3360000)
        self.assertEqual(e["f29"]["impuesto_unico"], 28120)       # el cálculo se hace igual


class TestEncadenamiento(Base):
    def test_diciembre_usa_saldos_y_pendientes_de_noviembre(self):
        cli = self.demo()
        conf = json.loads((cli / "cliente.json").read_text(encoding="utf-8"))
        conf["insumos_esperados"] = ["cartola", "diario_manual"]
        conf["conciliacion"] = {"ventana": 20}
        escribir(cli / "cliente.json", json.dumps(conf, ensure_ascii=False))
        self.assertEqual(cm.cerrar_cliente(cli, "2026-11")["estado"], "cuadrado")
        d = cli / "2026-12" / "insumos"
        # Diciembre: se contabiliza la comisión de noviembre y el banco cobra el cheque 1005.
        escribir(d / "diario_manual.csv", "fecha;comprobante;cuenta;glosa;debe;haber\n"
                                          "01/12/2026;6;5208;Comisión bancaria noviembre;5.000;\n"
                                          "01/12/2026;6;1102;Comisión bancaria noviembre;;5.000\n")
        escribir(d / "cartola_2026-12.csv", "Fecha;Descripción;N° Documento;Cargos;Abonos;Saldo\n"
                                            "03/12/2026;CHEQUE COBRADO;1005;339.000;;5.592.120\n")
        e = cm.cerrar_cliente(cli, "2026-12")
        self.assertEqual(e["estado"], "cuadrado")
        k = e["conciliacion"]
        # Libro: 5.597.120 - 5.000 = 5.592.120. Cartola: 5.931.120 - 339.000 = 5.592.120.
        self.assertEqual((k["saldo_libro"], k["saldo_cartola"]), (5592120, 5592120))
        self.assertEqual((k["pendientes_banco"], k["pendientes_libro"], k["diferencia_no_explicada"]), (0, 0, 0))
        # Resultado acumulado: 1.222.000 - 5.000 (comisión) - 40.000 (depreciación de diciembre).
        self.assertEqual(e["balance"]["resultado_acumulado"], 1177000)
        # Activos: 5.592.120 + 2.261.000 + 152.000 + 2.400.000 - 480.000.
        self.assertEqual(e["balance"]["total_activos"], 9925120)
        self.assertEqual(e["diario"]["por_origen"], {"activo_fijo": 2, "diario_manual": 2})

    def test_remanente_del_mes_anterior_se_usa_y_se_marca_verificar(self):
        cli = self.d / "remanente"
        cliente_minimo(cli)
        escribir(cli / "2027-01" / "insumos" / "rcv_compra_2027-01.csv",
                 CAB_COMPRAS + "\n33;Del Giro;76111111-6;Proveedor Ficticio;10;05/01/2027;0;100000;19000;119000\n")
        escribir(cli / "2027-02" / "insumos" / "rcv_venta_2027-02.csv",
                 CAB_VENTAS + "\n33;77888888-2;Cliente Ficticio;7;10/02/2027;0;200000;38000;238000\n")
        e1 = cm.cerrar_cliente(cli, "2027-01")
        self.assertEqual(e1["f29"]["remanente_periodo_siguiente"], 19000)
        self.assertEqual(e1["f29"]["iva_a_pagar_borrador"], 0)
        self.assertTrue(any("remanente 0" in a for a in e1["advertencias"]))
        e2 = cm.cerrar_cliente(cli, "2027-02")
        # 38.000 de débito menos 19.000 de remanente nominal (sin reajuste: queda [VERIFICAR]).
        self.assertEqual(e2["f29"]["iva_determinado"], 19000)
        self.assertTrue(any("remanente" in v["texto"] and "SIN reajuste" in v["texto"] for v in e2["verificar"]))
        # Con el dato informado por el usuario no hay marcador y se usa su valor.
        escribir(cli / "2027-02" / "insumos" / "periodo.json", '{"remanente_anterior": 19500}')
        e3 = cm.cerrar_cliente(cli, "2027-02")
        self.assertEqual(e3["f29"]["iva_determinado"], 18500)
        self.assertFalse(any("SIN reajuste" in v["texto"] for v in e3["verificar"]))

    def test_mes_anterior_sin_cerrar_se_advierte(self):
        cli = self.demo()
        escribir(cli / "2026-10" / "insumos" / "diario_manual.csv", "fecha;comprobante;cuenta;glosa;debe;haber\n")
        e = cm.cerrar_cliente(cli, "2026-11")
        self.assertTrue(any("2026-10" in a and "sin cierre" in a for a in e["advertencias"]))


class TestCartera(Base):
    def test_tablero_y_separacion_entre_clientes(self):
        cartera = self.d / "cartera"
        uno = self.demo("cartera/aromos")
        dos = cartera / "nandu"
        cliente_minimo(dos, insumos_esperados=["rcv_ventas"])
        escribir(dos / "2026-11" / "insumos" / "rcv_venta_2026-11.csv",
                 CAB_VENTAS + "\n33;77888888-2;Cliente Ficticio;1;10/11/2026;0;100000;19000;119000\n")
        cliente_minimo(cartera / "repetido", rut="76.543.210-3", nombre="Copia con el mismo RUT")
        (cartera / "repetido" / "2026-11" / "insumos").mkdir(parents=True)
        escribir(cartera / "roto" / "cliente.json", '{"rut": "1-1", "razon_social": "RUT malo"}')
        (cartera / "_tablero").mkdir()
        (cartera / "notas").mkdir()                         # sin cliente.json: se ignora
        codigo, r = main_silencioso("--cartera", cartera, "--periodo", "2026-11")
        self.assertEqual(codigo, 1)
        filas = {f["carpeta"]: f for f in r["tablero"]}
        self.assertEqual(set(filas), {"aromos", "nandu", "repetido", "roto"})
        self.assertEqual(filas["aromos"]["estado"], "cuadrado")
        self.assertEqual(filas["aromos"]["total_f29_sin_ppm"], 868120)
        self.assertEqual(filas["nandu"]["estado"], "cuadrado")
        self.assertEqual(filas["nandu"]["iva_a_pagar_borrador"], 19000)
        self.assertEqual(filas["nandu"]["impuesto_unico"], "")
        self.assertEqual(filas["repetido"]["estado"], "sin_insumos")
        self.assertEqual(filas["roto"]["estado"], "error_de_datos")
        self.assertIn("RUT inválido", filas["roto"]["detalle"])
        self.assertEqual(r["por_estado"], {"cuadrado": 2, "sin_insumos": 1, "error_de_datos": 1})
        self.assertTrue(any("76543210-3" in a and "dos carpetas" in a for a in r["advertencias"]))
        tablero = cartera / "_tablero" / "2026-11"
        self.assertEqual(len(c.leer_csv(tablero / "tablero_cierre.csv")), 4)
        self.assertIn("Servicios Ñandú Limitada", (tablero / "tablero_cierre.html").read_text(encoding="utf-8"))
        # Nada de un cliente aparece en las salidas del otro.
        for archivo in (dos / "2026-11" / "salidas").rglob("*"):
            if archivo.is_file():
                texto = archivo.read_text(encoding="utf-8", errors="replace")
                self.assertNotIn("Comercial Demo", texto, archivo)
                self.assertNotIn("76543210", texto, archivo)
                self.assertNotIn(str(uno), texto, archivo)
        diario_dos = c.leer_csv(dos / "2026-11" / "salidas" / "diario_2026-11.csv")
        self.assertEqual(len(diario_dos), 3)                # solo su centralización de ventas


class TestUsoYEstructura(Base):
    def test_iniciar_crea_y_no_pisa(self):
        cli = self.d / "nuevo"
        codigo, r = main_silencioso("--cliente", cli, "--periodo", "2027-01", "--iniciar")
        self.assertEqual(codigo, 0)
        self.assertTrue((cli / "2027-01" / "insumos" / "periodo.json").is_file())
        escribir(cli / "cliente.json", '{"rut": "77.123.456-9", "razon_social": "Mi cliente"}')
        codigo, r = main_silencioso("--cliente", cli, "--periodo", "2027-01", "--iniciar")
        self.assertEqual(r["archivos"], [])
        self.assertIn("Mi cliente", (cli / "cliente.json").read_text(encoding="utf-8"))
        codigo, e = main_silencioso("--cliente", cli, "--periodo", "2027-01")
        self.assertEqual((codigo, e["estado"]), (1, "sin_insumos"))

    def test_errores_de_uso_dan_codigo_2(self):
        cli = self.demo()
        with self.assertRaises(c.ErrorDatos):
            cm.cerrar_cliente(self.d / "no_existe", "2026-11")
        with self.assertRaises(c.ErrorDatos):
            cm.cerrar_cliente(cli, "2026-13")
        with self.assertRaises(c.ErrorDatos):
            cm.cerrar_cliente(cli, "2026-09")               # sin carpeta de insumos
        with self.assertRaises(c.ErrorDatos):
            cm.cerrar_cartera(self.d / "vacia_que_no_existe", "2026-11", None)
        escribir(cli / "cliente.json", '{"rut": "76.543.210-3", "razon_social": "X", '
                                       '"insumos_esperados": ["cartolas"]}')
        with self.assertRaises(c.ErrorDatos):
            cm.cerrar_cliente(cli, "2026-11")
        self.assertEqual(main_silencioso("--cliente", cli, "--periodo", "2026-11", "--salida", self.d)[0], 2)

    def test_sin_datos_normativos_en_el_codigo(self):
        fuente = (RAIZ / "scripts" / "cierre_mensual.py").read_text(encoding="utf-8")
        for patron in (r"0[.,]19\b", r"\bart(ículo|\.)\s*\d", r"\bLey\s+\d", r"\bDL\s+\d", r"Circular"):
            self.assertIsNone(re.search(patron, fuente), patron)


if __name__ == "__main__":
    unittest.main()
