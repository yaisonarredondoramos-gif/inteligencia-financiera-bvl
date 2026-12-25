"""Pruebas sin internet. Ejecutar: python -m unittest discover -s tests -t .

Las páginas de tests/muestras son originales reales de la SMV. Los precios y series de estas
pruebas son inventados y solo se escriben en una base temporal que se borra al terminar.
"""
import json
import logging
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import orchestrator
from connectors.base import Conector, Documento, Fallo
from connectors.bcrp import BCRP
from connectors.bvl import BVL
from connectors.smv import SMV
from database import db, universo
from extraction.http import FuenteNoDisponible, IntervencionRequerida
from transformation.comun import fecha_bcrp, fecha_hora_smv, numero
from transformation.eeff import FormatoInesperado, interpretar
from validation.reglas import cuadra, validar

MUESTRAS = Path(__file__).parent / "muestras"
logging.disable(logging.CRITICAL)


def serie(*pares):
    return json.dumps({"periods": [{"name": n, "values": [v]} for n, v in pares]}).encode()


class Conversiones(unittest.TestCase):
    def test_numeros(self):
        self.assertEqual(numero("(1,234)"), -1234.0)
        self.assertEqual(numero("1,234.5"), 1234.5)
        self.assertIsNone(numero(""))

    def test_fechas(self):
        self.assertEqual(fecha_bcrp("22.Dic.26"), "2026-12-22")
        self.assertEqual(fecha_bcrp("14.Set.17"), "2017-09-14")
        self.assertEqual(fecha_bcrp("Feb.2024"), "2024-02-29")
        self.assertEqual(fecha_bcrp("T3.26"), "2026-09-30")
        self.assertEqual(fecha_hora_smv("30/10/2025 06:27:13 p.m."), "2025-10-30T18:27:13")
        self.assertEqual(fecha_hora_smv("30/10/2025 12:05:00 a.m."), "2025-10-30T00:05:00")

    def test_ruc(self):
        self.assertTrue(universo.ruc_valido("20131312955"))
        self.assertFalse(universo.ruc_valido("20131312956"))


class EstadosFinancieros(unittest.TestCase):
    def test_empresa_anual(self):
        r = interpretar((MUESTRAS / "smv_empresa_anual.html").read_bytes())
        self.assertEqual((r["base"], r["id_periodo"], r["moneda"], r["total_activo"]), ("CONSOLIDADA", "2025A", "PEN", 10668796.0))
        self.assertTrue(cuadra(r["total_activo"], r["total_pasivo_patrimonio"]))
        ventas = [f for t, f in r["filas"] if f["estado_financiero"] == "RESULTADOS" and f["orden"] == 1 and not f["es_comparativo"]]
        self.assertEqual([f["valor"] for f in ventas], [11763822.0])

    def test_banco_trimestral_separa_trimestre_y_acumulado(self):
        r = interpretar((MUESTRAS / "smv_banco_trimestral.html").read_bytes())
        neto = {f["tipo_monto"]: f["valor"] for t, f in r["filas"]
                if f["estado_financiero"] == "RESULTADOS" and f["cuenta"] == "Resultado Neto del Ejercicio" and not f["es_comparativo"]}
        self.assertEqual(neto, {"ESPECIFICO": 723632.0, "ACUMULADO": 1830836.0})
        self.assertTrue(all(f["unidad"] == "POR_ACCION" for _, f in r["filas"] if "Por Acción" in f["cuenta"]))

    def test_no_mezcla_bases(self):
        p = dict(id_empresa="X", base="INDIVIDUAL", frecuencia="ANUAL", expediente="1", fecha_publicacion="2026-01-01T00:00:00")
        with self.assertRaises(FormatoInesperado):
            SMV().interpretar("eeff", p, (MUESTRAS / "smv_empresa_anual.html").read_bytes())

    def test_informe_sin_balance_se_rechaza(self):
        t = (MUESTRAS / "smv_empresa_anual.html").read_text(encoding="utf-8")
        i = t.index("<tr", t.index("grdBalanceGeneral"))
        with self.assertRaisesRegex(FormatoInesperado, "sin: SITUACION_FINANCIERA"):
            interpretar((t[:i] + t[t.index("</table>", i):]).encode())

    def test_expediente_repetido_usa_la_version_completa(self):
        smv, e = SMV(), {"id_empresa": "EMP011", "ticker": "ALICORC1"}
        p = dict(id_empresa="EMP011", ticker="ALICORC1", base="CONSOLIDADA", frecuencia="ANUAL", expediente="1", fecha_publicacion="2026-01-01T00:00:00")
        buena = Documento("eeff", "b", "u", (MUESTRAS / "smv_empresa_anual.html").read_bytes(), "html", p)
        mala = Documento("eeff", "m", "u", b"<html>vacio</html>", "html", p)
        with mock.patch.object(smv, "_descargar", side_effect=[mala, buena]):
            v = [(0, 0, 0, "31/03/2016 11:23:42 p.m."), (0, 0, 0, "01/04/2016 06:51:43 p.m.")]
            self.assertIs(smv._mejor_version(v, e, "1", "ANUAL", "CONSOLIDADA", 2025), buena)
            self.assertIsNone(smv._mejor_version(v, e, "1", "ANUAL", "CONSOLIDADA", 2025, "2016-04-01T18:51:43"))

    def test_listado_vacio_se_reintenta(self):
        smv = SMV()
        smv.http = mock.Mock()
        lleno = ("c", ["pagina"])
        with mock.patch.object(smv, "_consultar", return_value=lleno), \
                mock.patch("connectors.smv.time.sleep"), \
                mock.patch("connectors.smv.Cliente") as visita, \
                mock.patch("connectors.smv._filas", side_effect=[[], [("b", "Estados Financieros", "99", "f")]]):
            grupos, _ = smv._listar({"base_principal": "CONSOLIDADA"}, 2020, "TRIMESTRAL", "CONSOLIDADA")
        self.assertEqual(list(grupos), ["99"])
        visita.assert_called_once()             # el reintento abre una sesión nueva

    def test_pagina_ajena_se_rechaza(self):
        with self.assertRaises(FormatoInesperado):
            interpretar(b"<html>Error interno</html>")


class Interpretes(unittest.TestCase):
    def test_bcrp_omite_nd_y_rechaza_corruptos(self):
        filas = BCRP().interpretar("serie", {"codigo": "X", "tabla": "fact_macro"}, serie(("Ene.2020", "n.d."), ("Feb.2020", "1.5"), ("Mar.2020", "3.7,2011")))
        self.assertEqual([f["fecha"] for _, f in filas], ["2020-02-29", "2020-03-31"])
        self.assertIsNotNone(validar(*filas[0])[0])
        self.assertIsNone(validar(*filas[1])[0])

    def test_bvl_dias_sin_cierre(self):
        base = dict(nemonico="T", open=0.0, high=0.0, low=0.0, close=0.0, average=0.0, yesterdayClose=5.0, yesterday="2020-01-01",
                    quantityNegotiated=0.0, solAmountNegotiated=0.0, dollarAmountNegotiated=0.0)
        datos = [dict(base, date="2020-01-02"), dict(base, date="2020-01-03", quantityNegotiated=10.0, average=5.1)]
        filas = [f for t, f in BVL().interpretar("precios", dict(ticker="T", id_activo=1, moneda="PEN"), json.dumps(datos).encode()) if t == "fact_precios"]
        self.assertEqual([(f["cierre"], f["promedio"], f["hubo_negociacion"]) for f in filas], [(None, None, 0), (None, 5.1, 1)])
        self.assertIsNotNone(validar("fact_precios", filas[1])[0])

    def test_salto_de_precio_queda_observado(self):
        f = dict(id_activo=1, fecha="2020-01-02", hubo_negociacion=1, cierre=5.0, maximo=5.0, minimo=5.0, promedio=5.0, cierre_anterior=10.0)
        self.assertEqual(validar("fact_precios", f)[0]["estado_validacion"], "OBSERVADO")


class FuenteFalsa(Conector):
    """Hace de BCRP; 'guion' dice qué ocurre con cada entidad."""
    fuente, metodo = "BCRP", "prueba"

    def __init__(self, guion):
        self.guion = guion

    def entidades(self, con):
        return list(self.guion.items())

    def extraer(self, con, objeto, historico):
        for x in objeto if isinstance(objeto, list) else [objeto]:
            if isinstance(x, Exception):
                raise x
            yield x if isinstance(x, Fallo) else Documento("serie", "p", "http://prueba", x, "json", {"codigo": "PN01271PM", "tabla": "fact_macro"})

    interpretar = BCRP.interpretar


class Orquestacion(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        raiz = Path(self.tmp.name)
        reales = db.RAIZ
        self.parches = [mock.patch("extraction.http.RAIZ", raiz)]
        for p in self.parches:
            p.start()
        self.con = db.conectar(raiz / "prueba.db")
        assert db.RAIZ == reales
        db.crear_esquema(self.con)
        universo.sincronizar(self.con)

    def tearDown(self):
        self.con.close()
        for p in self.parches:
            p.stop()
        self.tmp.cleanup()

    def correr(self, guion):
        return orchestrator.ejecutar_fuente(self.con, None, "bcrp", conector=FuenteFalsa(guion))

    def valores(self):
        return dict(self.con.execute("SELECT fecha, valor FROM fact_macro ORDER BY 1").fetchall())

    def test_universo_de_15(self):
        self.assertEqual(len(universo.empresas(self.con)), 15)

    def test_repetir_no_duplica(self):
        doc = serie(("Ene.2020", "1"), ("Feb.2020", "2"))
        self.assertEqual(self.correr({"a": doc})["nuevos"], 2)
        r = self.correr({"a": doc})
        self.assertEqual((r["nuevos"], r["modificados"], r["iguales"]), (0, 0, 2))

    def test_revision_guarda_valor_anterior(self):
        self.correr({"a": serie(("Ene.2020", "1"))})
        self.assertEqual(self.correr({"a": serie(("Ene.2020", "1.1"))})["modificados"], 1)
        antes = self.con.execute("SELECT antes_json FROM historial_cambios").fetchone()[0]
        self.assertEqual(json.loads(antes), {"valor": 1.0})

    def test_respuesta_vacia_no_borra_historia(self):
        self.correr({"a": serie(("Ene.2020", "1"))})
        self.correr({"a": serie(("Ene.2020", "n.d."))})
        self.correr({"a": b"<html>mantenimiento</html>"})
        self.assertEqual(self.valores(), {"2020-01-31": 1.0})

    def test_un_fallo_no_detiene_al_resto(self):
        r = self.correr({"a": FuenteNoDisponible("sin red"), "b": [Fallo("documento caído"), serie(("Ene.2020", "1"))]})
        self.assertEqual((r["estado"], r["errores"], r["nuevos"]), ("EXITOSO CON OBSERVACIONES", 2, 1))
        self.assertEqual(self.con.execute("SELECT count(*) FROM log_errores").fetchone()[0], 2)

    def test_sin_novedades_y_un_aviso_no_es_fallido(self):
        self.assertEqual(self.correr({"a": [], "b": Fallo("listado vacío")})["estado"], "EXITOSO CON OBSERVACIONES")
        self.assertEqual(self.correr({"b": Fallo("listado vacío")})["estado"], "FALLIDO")

    def test_fuente_caida_se_detiene(self):
        r = self.correr({str(i): FuenteNoDisponible("sin red") for i in range(10)})
        self.assertEqual((r["estado"], r["errores"]), ("FALLIDO", 3))

    def test_bloqueo_pide_intervencion(self):
        r = self.correr({"a": IntervencionRequerida("captcha"), "b": serie(("Ene.2020", "1"))})
        self.assertEqual((r["estado"], r["nuevos"]), ("PENDIENTE DE INTERVENCIÓN", 0))

    def test_error_a_mitad_revierte_todo(self):
        with mock.patch("orchestrator.validar", side_effect=[({"id_serie": "PN01271PM", "fecha": "2020-01-31", "valor": 1.0}, None), RuntimeError("corte")]):
            self.correr({"a": serie(("Ene.2020", "1"), ("Feb.2020", "2"))})
        self.assertEqual(self.valores(), {})
        self.assertEqual(self.con.execute("SELECT count(*) FROM stg_registros").fetchone()[0], 0)

    def test_correccion_de_la_smv_sustituye_a_la_anterior(self):
        smv, html_ = SMV(), (MUESTRAS / "smv_empresa_anual.html").read_bytes()
        p = dict(id_empresa="EMP011", ticker="ALICORC1", base="CONSOLIDADA", frecuencia="ANUAL", expediente="1", fecha_publicacion="2026-01-01T00:00:00")
        contar = lambda: self.con.execute("SELECT count(*), sum(valor=11763822) FROM fact_resultados").fetchone()
        orchestrator._publicar(self.con, None, smv, "a", Documento("eeff", "a", "u", html_, "html", p))
        antes = contar()
        nuevo = html_.replace(b"11,763,822", b"0")
        orchestrator._publicar(self.con, None, smv, "a", Documento("eeff", "a", "u", nuevo, "html", {**p, "fecha_publicacion": "2026-01-02T00:00:00"}))
        self.assertEqual((antes[1], contar()[1]), (1, 0))
        self.assertEqual(contar()[0], antes[0] - 1)
        self.assertEqual([x[0] for x in self.con.execute("SELECT tipo FROM log_extraccion ORDER BY 1")], ["eeff", "eeff_descartado"])

    def test_otra_fuente_continua_si_una_no_arranca(self):
        def rota():
            raise RuntimeError("configuración dañada")
        fuentes = {"bcrp": rota, "bvl": lambda: FuenteFalsa({"a": serie(("Ene.2020", "1"))})}
        with mock.patch.dict(orchestrator.CONECTORES, fuentes), mock.patch("database.db.respaldar", return_value=None), \
                mock.patch("orchestrator.procesar_motores", return_value=[dict(motor="x", estado="EXITOSO", resumen="", excel=None)]):
            r = orchestrator.actualizar(self.con, ["bcrp", "bvl"])
        self.assertEqual([f["estado"] for f in r["fuentes"]], ["FALLIDO", "EXITOSO"])
        self.assertIn("Cobertura por empresa", orchestrator.texto_reporte(r))


if __name__ == "__main__":
    unittest.main()
