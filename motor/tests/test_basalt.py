"""Basalt como servidor opcional: no tiene /api/v1/models; se reconoce por su /v1/models."""
import json
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agente import config, llm, modelo, perfiles  # noqa: E402


def fila(alias="qwen4-35b-a3b-nvfp4", estado="unloaded", dueno="basalt", ctx=65536, esfuerzos=("high", "low", "none")):
    return {"id": alias, "object": "model", "owned_by": dueno, "status": {"value": estado},
            "architecture": {"input_modalities": ["text", "image"]},
            "reasoning": {"supported_efforts": list(esfuerzos)}, "context_length": ctx}


class Servidor(unittest.TestCase):
    def servir(self, rutas: dict) -> str:
        class Manejador(BaseHTTPRequestHandler):
            def do_GET(self):
                cuerpo = rutas.get(self.path)
                self.send_response(404 if cuerpo is None else 200)
                self.end_headers()
                self.wfile.write(json.dumps(cuerpo or {"error": "not found"}).encode())

            def log_message(self, *_):
                pass

        s = ThreadingHTTPServer(("127.0.0.1", 0), Manejador)
        threading.Thread(target=s.serve_forever, daemon=True).start()
        self.addCleanup(s.server_close)
        self.addCleanup(s.shutdown)
        return f"http://127.0.0.1:{s.server_port}"

    def basalt(self, *filas) -> str:
        return self.servir({"/v1/models": {"data": list(filas), "models": list(filas)}})

    def lmstudio(self, cargado=False) -> str:
        instancias = [{"id": "q", "config": {"context_length": 20000}}] if cargado else []
        return self.servir({"/api/v1/models": {"models": [{"type": "llm", "key": "q", "loaded_instances": instancias}]}})


class Deteccion(Servidor):
    def test_ficha(self):
        m = llm.listar_modelos(self.basalt(fila()))[0]
        self.assertEqual((m["type"], m["key"], m["format"]), ("llm", "qwen4-35b-a3b-nvfp4", "basalt"))
        self.assertTrue(m["capabilities"]["vision"])
        self.assertTrue(m["capabilities"]["trained_for_tool_use"])
        self.assertEqual(llm.opciones_razonar(m), ["off", "high", "low", "on"])

    def test_perfil_de_modelo(self):  # Basalt no dice la arquitectura: sin ella no se aplicaba ningún perfil
        base = self.basalt(fila("qwen3.6-35b-a3b-nvfp4"), fila("qwen4-35b-a3b-nvfp4"))
        con_arq, sin_arq = llm.listar_modelos(base)
        self.assertEqual(con_arq.get("architecture"), "qwen35moe")  # la misma que dice LM Studio
        with tempfile.TemporaryDirectory() as t:
            for nombre, temperatura in (("qwen35moe", 0.1), ("qwen4-35b-a3b-nvfp4", 0.2)):
                (Path(t) / f"{nombre}.json").write_text(json.dumps({"muestreo": {"temperature": temperatura}}))
            with mock.patch.object(perfiles, "DIR_USUARIO", Path(t)):
                elegidas = [perfiles.perfil(m, config.DEFECTO)["muestreo"]["temperature"] for m in (con_arq, sin_arq)]
        self.assertEqual(elegidas, [0.1, 0.2])  # el que no tiene arquitectura conocida, por su nombre

    def test_sin_cargar_tambien_vale(self):  # Basalt carga el modelo con el primer pedido
        base = self.basalt(fila())
        self.assertEqual(llm.detectar({"servidor": base, "modelo": "auto"}), (base, "qwen4-35b-a3b-nvfp4", 65536))

    def test_fallido_no_vale_y_cargado_va_primero(self):
        base = self.basalt(fila("a", "failed"), fila("b"), fila("c", "loaded"))
        self.assertEqual(llm.detectar({"servidor": base, "modelo": "auto"})[1], "c")
        self.assertIsNone(llm.detectar({"servidor": base, "modelo": "a"})[1])

    def test_otro_servidor_con_v1_models_no_es_basalt(self):
        base = self.basalt(fila(dueno="llamacpp"))
        with self.assertRaises(llm.ErrorLLM):
            llm.listar_modelos(base)

    def test_basalt_es_el_primero_por_defecto(self):
        self.assertEqual(llm.SERVIDORES[0], llm.BASALT)
        lm, ba = self.lmstudio(cargado=True), self.basalt(fila())
        with mock.patch.object(llm, "BASALT", ba), mock.patch.object(llm, "SERVIDORES", [ba, lm]):
            self.assertEqual(llm.detectar({"servidor": "auto", "modelo": "auto"})[:2], (ba, "qwen4-35b-a3b-nvfp4"))

    def test_sin_servidor_el_mensaje_manda_a_basalt(self):
        with mock.patch.object(llm, "SERVIDORES", ["http://127.0.0.1:9"]), self.assertRaisesRegex(llm.ErrorLLM, "Basalt"):
            llm.detectar({"servidor": "auto", "modelo": "auto"})

    def test_lmstudio_primero(self):
        lm, ba = self.lmstudio(cargado=True), self.basalt(fila())
        with mock.patch.object(llm, "SERVIDORES", [lm, ba]):
            self.assertEqual(llm.detectar({"servidor": "auto", "modelo": "auto"})[:2], (lm, "q"))

    def test_otro_programa_en_el_puerto_de_basalt_no_cuenta(self):
        for rutas in ({"/api/v1/models": {}}, {"/v1/models": ["x"]}):
            otro = self.servir(rutas)
            with mock.patch.object(llm, "BASALT", otro), mock.patch.object(llm, "SERVIDORES", [otro]):
                with self.assertRaisesRegex(llm.ErrorLLM, "No responde"):
                    llm.detectar({"servidor": "auto", "modelo": "auto"})

    def test_para_cargar_no_cuenta_basalt(self):
        lm, ba = self.lmstudio(), self.basalt(fila())
        with mock.patch.object(llm, "SERVIDORES", [lm, ba]):
            self.assertEqual(llm.detectar({"servidor": "auto", "modelo": "auto"})[0], ba)
            self.assertEqual(llm.detectar({"servidor": "auto", "modelo": "auto"}, carga=True), (lm, None, 0))
        with self.assertRaisesRegex(llm.ErrorLLM, "Basalt"):
            llm.detectar({"servidor": ba, "modelo": "auto"}, carga=True)

    def test_poco_contexto_solo_avisa(self):
        base, avisos = self.basalt(fila(ctx=4096)), []
        cfg = {"servidor": base, "modelo": "auto", "carga": {"contexto_min": 16384}}
        with mock.patch.object(modelo, "ajustar") as ajustar:
            modelo.preparar(cfg, avisos.append)
        ajustar.assert_not_called()
        self.assertIn("4096", avisos[0])


class NoCargarEncima(Servidor):
    CFG = {"servidor": "auto", "modelo": "q", "carga": {"contexto_min": 16384}}

    def preparar(self, ba: str, cargado=False):
        lm, avisos = self.lmstudio(cargado), []
        with mock.patch.object(llm, "BASALT", ba), mock.patch.object(llm, "SERVIDORES", [lm, ba]), \
                mock.patch.object(modelo, "ajustar") as ajustar:
            modelo.preparar(dict(self.CFG), avisos.append)
        return ajustar, avisos

    def test_con_basalt_encendido_no_carga_otro(self):
        for estado in ("unloaded", "loaded", "starting"):
            with self.subTest(estado), self.assertRaisesRegex(llm.ErrorLLM, "Elige qwen4-35b-a3b-nvfp4"):
                self.preparar(self.basalt(fila(estado=estado)))

    def test_cargar_a_mano_tampoco(self):
        with mock.patch.object(llm, "BASALT", self.basalt(fila())), mock.patch.object(modelo, "detectar") as detectar:
            with self.assertRaisesRegex(llm.ErrorLLM, "no cargo otro modelo encima"):
                modelo.ajustar(dict(self.CFG), None, None)
        detectar.assert_not_called()

    def test_ya_cargado_o_basalt_fallido_siguen_igual(self):
        ajustar, _ = self.preparar(self.basalt(fila()), cargado=True)
        ajustar.assert_not_called()
        ajustar, _ = self.preparar(self.basalt(fila(estado="failed")))
        ajustar.assert_called_once()


class AunCargando(Servidor):
    """Un pedido mandado con Basalt cargando su modelo ("starting") espera a que termine, no se da por perdido."""

    def cargando(self):
        f = fila(estado="starting")
        rutas = {"/v1/models": {"data": [f]}}
        return self.servir(rutas), f, rutas

    def preparar(self, servidor: str, de_aura: str, al_esperar=None) -> list[str]:
        avisos = []
        cfg = {"servidor": servidor, "modelo": "auto", "carga": {"contexto_min": 16384}}
        with mock.patch.object(llm, "BASALT", de_aura), mock.patch.object(llm, "SERVIDORES", [de_aura]), \
                mock.patch.object(modelo.time, "sleep", side_effect=al_esperar):
            modelo.preparar(cfg, avisos.append)
        return avisos

    def test_espera_a_que_termine_de_cargar(self):
        for caso in ("el de Aura", "uno en otro puerto"):
            with self.subTest(caso):
                base, f, _ = self.cargando()
                servidor, de_aura = ("auto", base) if caso == "el de Aura" else (base, "http://127.0.0.1:9")
                avisos = self.preparar(servidor, de_aura, lambda _, f=f: f.update(status={"value": "loaded"}))
                self.assertEqual(len(avisos), 1)
                self.assertIn("cargando qwen4-35b-a3b-nvfp4", avisos[0])

    def test_un_tropiezo_al_preguntar_no_corta_la_espera(self):
        base, f, rutas = self.cargando()
        respuesta = rutas["/v1/models"]

        def volver():
            f.update(status={"value": "loaded"})
            rutas["/v1/models"] = respuesta

        pasos = iter([rutas.clear, volver])
        self.assertEqual(len(self.preparar("auto", base, lambda _: next(pasos)())), 1)

    def test_si_se_apaga_a_media_carga_no_se_queda_esperando(self):
        base, _, rutas = self.cargando()
        with self.assertRaisesRegex(llm.ErrorLLM, "No responde"):
            self.preparar("auto", base, lambda _: rutas.clear())

    def test_si_no_termina_lo_dice(self):
        base, _, _ = self.cargando()
        with mock.patch.object(modelo, "ESPERA_BASALT", 0), self.assertRaisesRegex(llm.ErrorLLM, "sigue cargando"):
            self.preparar("auto", base)

    def test_si_falla_al_cargar_lo_dice_y_sigue_como_antes(self):
        base, f, _ = self.cargando()
        with mock.patch.object(modelo, "ajustar") as ajustar:
            avisos = self.preparar("auto", base, lambda _: f.update(status={"value": "failed"}))
        ajustar.assert_called_once()
        self.assertTrue(any("no pudo cargar" in a for a in avisos), avisos)


if __name__ == "__main__":
    unittest.main()
