"""Pruebas de scripts/conciliacion_bancaria.py. Los resultados esperados están calculados
a mano en los comentarios; no se obtienen del propio script."""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "scripts"))
import comunes as c  # noqa: E402
import conciliacion_bancaria as cb  # noqa: E402

EJ = RAIZ / "assets" / "ejemplos"


def correr(*argv):
    """Ejecuta main() en silencio y devuelve (código de salida, resultado.json)."""
    salida = argv[argv.index("--salida") + 1]
    with contextlib.redirect_stdout(io.StringIO()):
        codigo = cb.main([str(a) for a in argv])
    return codigo, json.loads((Path(salida) / "resultado.json").read_text(encoding="utf-8"))


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.d = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def archivo(self, nombre, texto, codificacion="utf-8"):
        p = self.d / nombre
        p.write_bytes(texto.encode(codificacion))
        return p


class TestEjemplo(Base):
    """Cartola y libro de assets/ejemplos (noviembre 2026, datos ficticios).

    Cartola: saldo inicial 5.000.000; abonos 1.200.000 + 2.380.000 + 594.000 + 150.000 =
    4.324.000; cargos 450.000 + 800.000 + 615.000 + 1.500.000 + 390.000 + 12.500 + 2.375 +
    8.300 = 3.778.175; saldo final 5.545.825.
    Libro: saldo inicial 5.000.000; debe 1.200.000 + 2.380.000 + 300.000 + 294.000 + 700.000
    = 4.874.000; haber 450.000 + 800.000 + 320.000 + 210.000 + 85.000 + 1.500.000 + 250.000
    + 390.000 = 4.005.000; saldo final 5.869.000.
    Pendientes de libro: depósito 502 por 700.000 y cheque 1003 por 250.000.
    Pendientes de banco: cargos 12.500 + 2.375 + 8.300 = 23.175 y abono 150.000.
    Cuadro: 5.545.825 + 700.000 - 250.000 - 150.000 + 23.175 = 5.869.000.
    """

    def args(self, reglas):
        r = self.archivo("reglas.json", json.dumps(reglas))
        return ("--cartola", EJ / "cartola_ejemplo.csv", "--libro", EJ / "libro_banco_ejemplo.csv",
                "--saldo-inicial-libro", "5.000.000", "--reglas", r, "--salida", self.d / "out")

    def test_calces_cuadro_y_pendientes(self):
        codigo, r = correr(*self.args([{"patron": "COMISIÓN|MANTENCION", "cuenta": "5208", "tipo": "cargo"},
                                       {"patron": "INTERES", "cuenta": "5208"}]))
        self.assertEqual(codigo, 1)              # queda una partida sin cuenta
        self.assertFalse(r["ok"])
        self.assertEqual(r["saldos"]["cartola"]["inicial"], 5000000)
        self.assertEqual(r["saldos"]["cartola"]["final"], 5545825)
        self.assertEqual(r["saldos"]["libro"]["final"], 5869000)
        self.assertEqual(r["movimientos"], {"cartola": 12, "libro": 13, "pendientes_anteriores_libro": 0,
                                            "pendientes_anteriores_banco": 0})
        # documento: depósito 501, cheque 1002, transferencia 88001; fecha: 1.500.000 y 390.000;
        # ventana: 2.380.000 (10/11 contra 09/11); grupos: Previred (3 líneas) y Transbank (2).
        self.assertEqual(r["calces"]["por_regla"], {"monto_documento": 3, "monto_fecha": 2,
                                                    "monto_ventana": 1, "muchos_a_uno": 2})
        # calzado = 1.200.000 - 450.000 - 800.000 - 1.500.000 - 390.000 + 2.380.000 - 615.000 + 594.000
        self.assertEqual(r["calces"]["monto_calzado_cartola"], 419000)
        self.assertEqual(r["calces"]["monto_calzado_libro"], 419000)
        self.assertEqual(r["pendientes_libro"], {"cantidad": 2, "depositos_en_transito": 700000,
                                                 "egresos_no_cobrados": 250000})
        self.assertEqual(r["pendientes_banco"], {"cantidad": 4, "cargos_no_contabilizados": 23175,
                                                 "abonos_no_contabilizados": 150000, "sin_cuenta": 1})
        q = r["cuadratura"]
        self.assertEqual((q["saldo_libro_calculado"], q["saldo_libro"], q["diferencia_no_explicada"]),
                         (5869000, 5869000, 0))
        self.assertTrue(q["cuadra"] and q["asientos_cuadran"])
        self.assertEqual(q["asientos_debe"], 173175)      # 23.175 + 150.000
        # saldo del libro una vez contabilizado lo del banco: 5.869.000 + 150.000 - 23.175
        self.assertEqual(r["cuadro_conciliacion"][-1]["monto"], 5995825)

        conc = c.leer_csv(self.d / "out" / "conciliados.csv")
        self.assertEqual(len(conc), 11)          # 6 pares + 3 líneas Previred + 2 Transbank
        cheque = next(f for f in conc if f["documento_cartola"] == "0001002")
        self.assertEqual((cheque["regla"], cheque["dias_diferencia"]), ("monto_documento", "-1"))
        previred = [f for f in conc if f["regla"] == "muchos_a_uno" and f["monto_libro"] in ("-320000", "-210000", "-85000")]
        self.assertEqual(len({f["id_calce"] for f in previred}), 1)
        self.assertEqual(len(previred), 3)

        asientos = c.leer_csv(self.d / "out" / "asientos_propuestos.csv")
        self.assertEqual(len(asientos), 8)
        com = [a for a in asientos if a["comprobante"] == "CB-001"]
        self.assertEqual([(a["cuenta"], a["debe"], a["haber"]) for a in com],
                         [("5208", "12500", "0"), ("1102", "0", "12500")])
        sin = [a for a in asientos if a["cuenta"] == ""]
        self.assertEqual([(a["debe"], a["haber"]) for a in sin], [("0", "150000")])

        pend = c.leer_csv(self.d / "out" / "pendientes_libro.csv")
        self.assertEqual([(p["documento"], p["tipo"]) for p in pend],
                         [("1003", "egreso_girado_no_cobrado"), ("502", "deposito_en_transito")])

    def test_con_todas_las_reglas_termina_en_cero(self):
        codigo, r = correr(*self.args([{"patron": "COMISION|INTERES", "cuenta": "5208", "tipo": "cargo"},
                                       {"patron": "TRANSFERENCIA RECIBIDA", "cuenta": "2111", "tipo": "abono",
                                        "glosa": "Abono por identificar"}]))
        self.assertEqual(codigo, 0)
        self.assertTrue(r["ok"])
        ultimo = c.leer_csv(self.d / "out" / "asientos_propuestos.csv")[-1]
        self.assertEqual((ultimo["cuenta"], ultimo["glosa"], ultimo["haber"]),
                         ("2111", "Abono por identificar", "150000"))

    def test_regla_con_cuenta_inexistente_es_error(self):
        with self.assertRaises(c.ErrorDatos):
            correr(*self.args([{"patron": "X", "cuenta": "9999"}]))


class TestFormatos(Base):
    def test_monto_con_signo_orden_descendente_fecha_sin_anio_y_mapa(self):
        """Cartola separada por comas, de la más nueva a la más antigua, fecha DD/MM y un
        solo monto con signo; columnas con nombres propios resueltas con --mapa.
        Saldo inicial 1.000.000: +500.000 (03/11) -200.000 (05/11) -1.990 (30/11) = 1.298.010.
        Libro (Windows-1252): saldo inicial 1.000.000 + 500.000 - 200.000 = 1.300.000.
        Cuadro: 1.298.010 + 1.990 (cargo no contabilizado) = 1.300.000."""
        cartola = self.archivo("cartola.csv",
                               "Día,Detalle Mov.,Nro Oper,Valor $,Saldo $\n"
                               '30/11,Comisión plan,,"-1.990","1.298.010"\n'
                               '05/11,Giro cajero,771,"-200.000","1.300.000"\n'
                               '03/11,Depósito,15,"500.000","1.500.000"\n')
        libro = self.archivo("libro.csv", "Fecha;Descripción;N° Doc.;Ingresos;Egresos\n"
                                          "03-11-2026;Depósito ventas;15;500.000;\n"
                                          "05-11-2026;Retiro para caja chica;;;200.000\n", "cp1252")
        mapa = self.archivo("mapa.json", json.dumps({"cartola": {
            "fecha": "Día", "descripcion": "Detalle Mov.", "documento": "Nro Oper", "monto": "Valor $",
            "saldo": "Saldo $", "anio": 2026}}))
        codigo, r = correr("--cartola", cartola, "--libro", libro, "--mapa", mapa,
                           "--saldo-libro", "1.300.000", "--salida", self.d / "o")
        self.assertEqual(r["saldos"]["cartola"], {"inicial": 1000000, "movimientos": 298010, "final": 1298010,
                                                  "fuente": "columna saldo", "coherente": True})
        self.assertEqual(r["calces"]["por_regla"], {"monto_documento": 1, "monto_fecha": 1})
        self.assertEqual(r["pendientes_banco"]["cargos_no_contabilizados"], 1990)
        self.assertEqual(r["cuadratura"]["diferencia_no_explicada"], 0)
        self.assertEqual(codigo, 1)               # la comisión queda sin cuenta (no hay reglas)

    def test_fecha_sin_anio_exige_anio(self):
        cartola = self.archivo("c.csv", "Fecha;Descripcion;Monto\n03/11;Deposito;1000\n")
        libro = self.archivo("l.csv", "Fecha;Glosa;Debe;Haber\n03/11/2026;Deposito;1000;\n")
        with self.assertRaises(c.ErrorDatos):
            correr("--cartola", cartola, "--libro", libro, "--saldo-cartola", "1000",
                   "--saldo-libro", "1000", "--salida", self.d / "o")

    def test_columna_tipo_cargo_abono(self):
        cartola = self.archivo("c.csv", "Fecha;Glosa;Monto;Cargo/Abono\n"
                                        "02/11/2026;Pago proveedor;300.000;C\n03/11/2026;Depósito;900.000;A\n")
        movs = cb.leer_movimientos(cartola, "cartola")
        self.assertEqual([int(m["monto"]) for m in movs], [-300000, 900000])

    def test_diario_filtrado_por_cuenta(self):
        """Solo las líneas de la cuenta 1102: +119.000 y -50.000. Saldo inicial 0 -> 69.000.
        La cartola trae los mismos dos movimientos: no quedan pendientes y cuadra."""
        diario = self.archivo("diario.csv", "fecha;comprobante;cuenta;glosa;debe;haber;documento\n"
                                            "2026-11-04;1;1102;Cobro factura 20;119000;0;\n"
                                            "2026-11-04;1;1103;Cobro factura 20;0;119000;\n"
                                            "2026-11-06;2;5206;Gasto menor;50000;0;\n"
                                            "2026-11-06;2;1102;Gasto menor;0;50000;\n")
        cartola = self.archivo("c.csv", "Fecha;Descripción;Cargos;Abonos\n"
                                        "04/11/2026;Transferencia recibida;;119.000\n"
                                        "09/11/2026;Compra comercio;50.000;\n")
        codigo, r = correr("--cartola", cartola, "--diario", diario, "--cuenta", "1102",
                           "--saldo-inicial-cartola", "0", "--saldo-inicial-libro", "0", "--salida", self.d / "o")
        self.assertEqual(codigo, 0)
        self.assertEqual(r["movimientos"]["libro"], 2)
        self.assertEqual(r["saldos"]["libro"]["final"], 69000)
        self.assertEqual(r["calces"]["por_regla"], {"monto_fecha": 1, "monto_ventana": 1})

    def test_sin_saldo_no_se_inventa(self):
        cartola = self.archivo("c.csv", "Fecha;Descripcion;Cargos;Abonos\n04/11/2026;X;;1000\n")
        libro = self.archivo("l.csv", "Fecha;Glosa;Debe;Haber\n04/11/2026;X;1000;\n")
        with self.assertRaises(c.ErrorDatos):
            correr("--cartola", cartola, "--libro", libro, "--saldo-cartola", "1000", "--salida", self.d / "o")


class TestCasosDeCalce(Base):
    def test_pendiente_de_mes_anterior_se_regulariza(self):
        """Cheque 900 por 350.000 girado en octubre y cobrado el 04/11.
        Cartola: 5.000.000 - 350.000 = 4.650.000. Libro: saldo inicial 4.650.000 (el cheque ya
        estaba rebajado) sin movimientos = 4.650.000. Sin el archivo de pendientes anteriores la
        diferencia es 4.650.000 + 350.000 - 4.650.000 = 350.000; con él, cuadra en cero."""
        cartola = self.archivo("c.csv", "Fecha;Descripción;N° Documento;Cargos;Abonos;Saldo\n"
                                        "04/11/2026;CHEQUE;900;350.000;;4.650.000\n")
        libro = self.archivo("l.csv", "Fecha;Glosa;Documento;Debe;Haber\n")
        ant = self.archivo("ant.csv", "fecha;glosa;documento;debe;haber;tipo;origen\n"
                                      "2026-10-28;Cheque 900 proveedor;900;0;350000;egreso_girado_no_cobrado;libro\n")
        base = ("--cartola", cartola, "--libro", libro, "--saldo-libro", "4.650.000")
        codigo, r = correr(*base, "--salida", self.d / "sin")
        self.assertEqual(r["cuadratura"]["diferencia_no_explicada"], 350000)
        self.assertEqual(codigo, 1)
        codigo, r = correr(*base, "--pendientes-anteriores", ant, "--ventana", "3", "--salida", self.d / "con")
        self.assertEqual(codigo, 0)
        self.assertEqual(r["calces"]["por_regla"], {"monto_documento": 1})   # el documento calza pese a los 7 días
        self.assertEqual(r["pendientes_libro"]["cantidad"], 0)

    def test_combinacion_ambigua_queda_pendiente(self):
        """Abono de 300.000 en cartola; en el libro 100.000, 200.000, 150.000 y 150.000:
        dos combinaciones posibles (100+200 y 150+150), por lo que no se calza ninguna.
        Cuadro: 300.000 + 600.000 (en tránsito) - 300.000 (abono no contabilizado) = 600.000."""
        cartola = self.archivo("c.csv", "Fecha;Descripción;Cargos;Abonos\n10/11/2026;Abono;;300.000\n")
        libro = self.archivo("l.csv", "Fecha;Glosa;Debe;Haber\n10/11/2026;A;100.000;\n10/11/2026;B;200.000;\n"
                                      "10/11/2026;C;150.000;\n10/11/2026;D;150.000;\n")
        _, r = correr("--cartola", cartola, "--libro", libro, "--saldo-inicial-cartola", "0",
                      "--saldo-inicial-libro", "0", "--salida", self.d / "o")
        self.assertEqual(r["calces"]["total"], 0)
        self.assertEqual(len(r["combinaciones_no_resueltas"]), 1)
        self.assertEqual(r["pendientes_libro"]["depositos_en_transito"], 600000)
        self.assertEqual(r["cuadratura"]["diferencia_no_explicada"], 0)

    def test_uno_a_muchos_y_alerta_de_documento(self):
        """Libro: un pago de 500.000; cartola: dos transferencias de 300.000 y 200.000.
        Además, cheque 77 por 45.000 en cartola y 54.000 en el libro (dígitos invertidos):
        no se calza y se alerta la diferencia de 9.000 (-45.000 - (-54.000))."""
        cartola = self.archivo("c.csv", "Fecha;Descripción;Documento;Cargos;Abonos\n"
                                        "10/11/2026;Transf 1;;300.000;\n11/11/2026;Transf 2;;200.000;\n"
                                        "12/11/2026;Cheque;77;45.000;\n")
        libro = self.archivo("l.csv", "Fecha;Glosa;Documento;Debe;Haber\n10/11/2026;Pago proveedor;;;500.000\n"
                                      "11/11/2026;Cheque 77;77;;54.000\n")
        _, r = correr("--cartola", cartola, "--libro", libro, "--saldo-inicial-cartola", "1.000.000",
                      "--saldo-inicial-libro", "1.000.000", "--salida", self.d / "o")
        self.assertEqual(r["calces"]["por_regla"], {"uno_a_muchos": 1})
        self.assertEqual(len(r["alertas"]), 1)
        self.assertIn("9.000", r["alertas"][0])
        # 455.000 (cartola) - 54.000 (libro no cobrado) + 45.000 (cargo no contabilizado) = 446.000
        self.assertEqual(r["cuadratura"]["saldo_libro_calculado"], 446000)
        self.assertEqual(r["cuadratura"]["diferencia_no_explicada"], 0)

    def test_ventana_cero_y_grupos_desactivados(self):
        cartola = self.archivo("c.csv", "Fecha;Descripción;Cargos;Abonos\n10/11/2026;Abono;;1.000\n")
        libro = self.archivo("l.csv", "Fecha;Glosa;Debe;Haber\n09/11/2026;Cobro;1.000;\n")
        _, r = correr("--cartola", cartola, "--libro", libro, "--saldo-inicial-cartola", "0",
                      "--saldo-inicial-libro", "0", "--ventana", "0", "--max-grupo", "1", "--salida", self.d / "o")
        self.assertEqual(r["calces"]["total"], 0)

    def test_documento_normalizado(self):
        self.assertEqual(cb.norm_doc("N° 0001002"), "1002")
        self.assertEqual(cb.norm_doc("CH-1002"), "1002")
        self.assertEqual(cb.norm_doc("0001002"), "1002")
        self.assertEqual(cb.norm_doc("000"), "")


class TestCasosBorde(Base):
    """Casos borde agregados en la revisión; resultados calculados a mano."""

    def test_saldo_acreedor_sobregiro(self):
        """Cuenta sobregirada. Cartola: -200.000 - 100.000 + 50.000 = -250.000.
        Libro: -200.000 - 100.000 + 50.000 - 30.000 (cheque 15 no cobrado) = -280.000.
        Cuadro: -250.000 - 30.000 = -280.000; sin partidas de banco -> código 0."""
        cartola = self.archivo("c.csv", "Fecha;Descripción;Cargos;Abonos\n05/01/2027;Pago proveedor;100.000;\n"
                                        "06/01/2027;Depósito;;50.000\n")
        libro = self.archivo("l.csv", "Fecha;Glosa;Documento;Debe;Haber\n05/01/2027;Pago proveedor;;;100.000\n"
                                      "06/01/2027;Depósito;;50.000;\n07/01/2027;Cheque 15;15;;30.000\n")
        codigo, r = correr("--cartola", cartola, "--libro", libro, "--saldo-inicial-cartola", "-200.000",
                           "--saldo-inicial-libro", "-200.000", "--salida", self.d / "o")
        self.assertEqual(codigo, 0)
        self.assertEqual((r["saldos"]["cartola"]["final"], r["saldos"]["libro"]["final"]), (-250000, -280000))
        self.assertEqual(r["pendientes_libro"], {"cantidad": 1, "depositos_en_transito": 0,
                                                 "egresos_no_cobrados": 30000})
        self.assertEqual(r["cuadratura"]["saldo_libro_calculado"], -280000)
        self.assertEqual(r["cuadratura"]["diferencia_no_explicada"], 0)

    def test_reverso_con_cargo_negativo(self):
        """Un cargo negativo dentro de la columna Cargos es un reverso (abono), no otro cargo.
        Cartola: 500.000 - 10.000 + 10.000 - 90.000 = 410.000 (y no 390.000).
        Libro: 500.000 - 90.000 = 410.000. Quedan en banco un cargo y un abono de 10.000."""
        cartola = self.archivo("c.csv", "Fecha;Descripción;Cargos;Abonos\n03/12/2026;COMISION;10.000;\n"
                                        "04/12/2026;REVERSO COMISION;-10.000;\n05/12/2026;PAGO PROVEEDOR;90.000;\n")
        libro = self.archivo("l.csv", "Fecha;Glosa;Debe;Haber\n05/12/2026;Pago proveedor;;90.000\n")
        codigo, r = correr("--cartola", cartola, "--libro", libro, "--saldo-inicial-cartola", "500.000",
                           "--saldo-cartola", "410.000", "--saldo-inicial-libro", "500.000", "--salida", self.d / "o")
        self.assertEqual(codigo, 1)                       # dos partidas de banco sin cuenta
        self.assertTrue(r["saldos"]["cartola"]["coherente"])
        self.assertEqual(r["saldos"]["cartola"]["final"], 410000)
        self.assertEqual((r["pendientes_banco"]["cargos_no_contabilizados"],
                          r["pendientes_banco"]["abonos_no_contabilizados"]), (10000, 10000))
        self.assertEqual(r["cuadratura"]["diferencia_no_explicada"], 0)
        self.assertTrue(any("reversos" in a for a in r["advertencias"]))

    def test_cargos_impresos_en_negativo(self):
        """Banco que imprime toda la columna de cargos en negativo: siguen siendo cargos.
        1.000.000 - 200.000 - 50.000 = 750.000."""
        cartola = self.archivo("c.csv", "Fecha;Descripción;Cargos;Abonos\n03/12/2026;Pago A;-200.000;\n"
                                        "04/12/2026;Pago B;-50.000;\n")
        libro = self.archivo("l.csv", "Fecha;Glosa;Debe;Haber\n03/12/2026;Pago A;;200.000\n04/12/2026;Pago B;;50.000\n")
        codigo, r = correr("--cartola", cartola, "--libro", libro, "--saldo-inicial-cartola", "1.000.000",
                           "--saldo-inicial-libro", "1.000.000", "--salida", self.d / "o")
        self.assertEqual((codigo, r["saldos"]["cartola"]["final"], r["calces"]["total"]), (0, 750000, 2))

    def test_tipo_debito_credito(self):
        """Columna tipo con D y C: D es débito (cargo) y C es crédito (abono).
        0 + 300.000 - 120.000 = 180.000 en cartola y en libro; todo calza."""
        cartola = self.archivo("c.csv", "Fecha;Detalle;Monto;Tipo\n02/12/2026;Transferencia cliente;300.000;C\n"
                                        "03/12/2026;Pago servicio;120.000;D\n")
        libro = self.archivo("l.csv", "Fecha;Glosa;Debe;Haber\n02/12/2026;Cobro cliente;300.000;\n"
                                      "03/12/2026;Pago servicio;;120.000\n")
        codigo, r = correr("--cartola", cartola, "--libro", libro, "--saldo-inicial-cartola", "0",
                           "--saldo-inicial-libro", "0", "--salida", self.d / "o")
        self.assertEqual((codigo, r["saldos"]["cartola"]["final"], r["calces"]["total"]), (0, 180000, 2))
        self.assertTrue(any("débito/crédito" in a for a in r["advertencias"]))

    def test_cartola_sin_movimientos(self):
        """Cartola con solo encabezado y saldo 900.000 por argumento. Libro: 900.000 + 250.000
        (depósito del 30/12) - 150.000 (cheque 88) = 1.000.000.
        Cuadro: 900.000 + 250.000 - 150.000 = 1.000.000. Sin el saldo, error de datos."""
        cartola = self.archivo("c.csv", "Fecha;Descripción;Cargos;Abonos;Saldo\n")
        libro = self.archivo("l.csv", "Fecha;Glosa;Documento;Debe;Haber\n30/12/2026;Depósito;;250.000;\n"
                                      "30/12/2026;Cheque 88;88;;150.000\n")
        codigo, r = correr("--cartola", cartola, "--libro", libro, "--saldo-cartola", "900.000",
                           "--saldo-inicial-libro", "900.000", "--salida", self.d / "o")
        self.assertEqual((codigo, r["calces"]["total"], r["pendientes_libro"]["cantidad"]), (0, 0, 2))
        self.assertEqual(r["cuadratura"]["saldo_libro_calculado"], 1000000)
        with self.assertRaises(c.ErrorDatos):
            correr("--cartola", cartola, "--libro", libro, "--saldo-inicial-libro", "900.000",
                   "--salida", self.d / "o")

    def test_cheque_de_diciembre_cobrado_en_enero(self):
        """Cambio de año: cheque 501 por 80.000 girado el 30/12/2026 (pendiente anterior) y
        cobrado el 20/01/2027, con fecha DD/MM en la cartola. Calza por documento aunque hayan
        pasado 21 días. Cartola: 1.080.000 - 80.000 = 1.000.000 = saldo del libro (sin
        movimientos en enero, ya rebajado en diciembre)."""
        cartola = self.archivo("c.csv", "Fecha;Descripción;N° Documento;Cargos;Abonos\n20/01;CHEQUE COBRADO;0000501;80.000;\n")
        libro = self.archivo("l.csv", "Fecha;Glosa;Documento;Debe;Haber\n")
        pend = self.archivo("p.csv", "fecha;glosa;documento;debe;haber;tipo;origen\n"
                                     "2026-12-30;Cheque 501 proveedor;501;0;80000;egreso_girado_no_cobrado;libro\n")
        codigo, r = correr("--cartola", cartola, "--libro", libro, "--anio", "2027",
                           "--saldo-inicial-cartola", "1.080.000", "--saldo-libro", "1.000.000",
                           "--pendientes-anteriores", pend, "--salida", self.d / "o")
        self.assertEqual(codigo, 0)
        self.assertEqual(r["calces"]["por_regla"], {"monto_documento": 1})
        self.assertEqual((r["pendientes_libro"]["cantidad"], r["pendientes_banco"]["cantidad"]), (0, 0))
        self.assertEqual(r["cuadratura"]["diferencia_no_explicada"], 0)
        fila = c.leer_csv(self.d / "o" / "conciliados.csv")[0]
        self.assertEqual((fila["fecha_cartola"], fila["fecha_libro"]), ("2027-01-20", "2026-12-30"))

    def test_archivo_inexistente_es_error_de_datos(self):
        with self.assertRaises(c.ErrorDatos):
            correr("--cartola", self.d / "no_existe.csv", "--libro", self.d / "tampoco.csv",
                   "--salida", self.d / "o")

    def test_mapa_con_columna_inexistente_es_error(self):
        cartola = self.archivo("c.csv", "Fecha;Descripción;Cargos;Abonos\n10/11/2026;Abono;;1.000\n")
        libro = self.archivo("l.csv", "Fecha;Glosa;Debe;Haber\n10/11/2026;Cobro;1.000;\n")
        mapa = self.archivo("m.json", json.dumps({"cartola": {"documento": "Nro Operación"}}))
        with self.assertRaises(c.ErrorDatos) as e:
            correr("--cartola", cartola, "--libro", libro, "--mapa", mapa, "--saldo-inicial-cartola", "0",
                   "--saldo-inicial-libro", "0", "--salida", self.d / "o")
        self.assertIn("Nro Operación", str(e.exception))


if __name__ == "__main__":
    unittest.main()
