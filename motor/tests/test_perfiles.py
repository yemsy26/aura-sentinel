import json
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from agente import config, llm, perfiles


def cfg(**muestreo):
    c = json.loads(json.dumps(config.DEFECTO))
    c["muestreo"].update(muestreo)
    return c


def escribir(carpeta: Path, nombre: str, datos) -> None:
    carpeta.mkdir(parents=True, exist_ok=True)
    (carpeta / f"{nombre}.json").write_text(datos if isinstance(datos, str) else json.dumps(datos), encoding="utf-8")


class Perfiles(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.aura, self.usuario = Path(self.t.name) / "aura", Path(self.t.name) / "usuario"
        for nombre, valor in (("DIR_AURA", self.aura), ("DIR_USUARIO", self.usuario)):
            p = mock.patch.object(perfiles, nombre, valor)
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self.t.cleanup)

    def test_sin_perfil_usa_el_defecto(self):
        for info in ({}, {"architecture": "gemma4"}, {"architecture": None}):
            r = perfiles.perfil(info, cfg())
            self.assertEqual(r["muestreo"], config.DEFECTO["muestreo"])
            self.assertIsNone(r["razonamiento_nivel"])

    def test_perfil_de_aura_se_aplica(self):
        escribir(self.aura, "gemma4", {"muestreo": {"temperature": 1.0, "top_k": 64}, "razonamiento_nivel": "low"})
        r = perfiles.perfil({"architecture": "gemma4"}, cfg())
        self.assertEqual((r["muestreo"]["temperature"], r["muestreo"]["top_k"], r["muestreo"]["top_p"]), (1.0, 64, 0.9))
        self.assertEqual(r["razonamiento_nivel"], "low")
        self.assertEqual(perfiles.perfil({"architecture": "otro"}, cfg())["muestreo"], config.DEFECTO["muestreo"])

    def test_prioridad(self):
        escribir(self.aura, "gemma4", {"muestreo": {"temperature": 1.0, "top_k": 64, "top_p": 0.95}})
        escribir(self.usuario, "gemma4", {"muestreo": {"temperature": 0.8}})
        r = perfiles.perfil({"architecture": "gemma4"}, cfg(top_p=0.5))
        self.assertEqual((r["muestreo"]["temperature"], r["muestreo"]["top_k"], r["muestreo"]["top_p"]), (0.8, 64, 0.5))

    def test_perfil_roto_se_ignora_con_aviso(self):
        escribir(self.aura, "gemma4", "{no es json")
        escribir(self.usuario, "gemma4", "[1, 2]")
        avisos = []
        r = perfiles.perfil({"architecture": "gemma4"}, cfg(), avisos)
        self.assertEqual(r["muestreo"], config.DEFECTO["muestreo"])
        self.assertEqual(len(avisos), 2)

    def test_claves_y_tipos_raros(self):
        escribir(self.aura, "gemma4", {"muestreo": {"temperature": True, "top_k": "64", "model": "x", "top_p": 0.95},
                                        "razonamiento_nivel": "enorme", "otra": 1})
        r = perfiles.perfil({"architecture": "gemma4"}, cfg())
        self.assertEqual(r["muestreo"], {**config.DEFECTO["muestreo"], "top_p": 0.95})
        self.assertIsNone(r["razonamiento_nivel"])
        escribir(self.aura, "gemma4", {"muestreo": 5})
        self.assertEqual(perfiles.perfil({"architecture": "gemma4"}, cfg())["muestreo"], config.DEFECTO["muestreo"])

    def test_arquitectura_hostil_no_forma_ruta(self):
        escribir(self.aura.parent, "secreto", {"muestreo": {"temperature": 9}})
        for arq in ("../secreto", "..\\secreto", "a/b", ""):
            self.assertEqual(perfiles.perfil({"architecture": arq}, cfg())["muestreo"], config.DEFECTO["muestreo"])

    def test_qwen36_incluido_igual_al_defecto(self):
        with mock.patch.object(perfiles, "DIR_AURA", Path(perfiles.__file__).parent / "perfiles"):
            r = perfiles.perfil({"architecture": "qwen35moe"}, cfg())
        self.assertEqual(r["muestreo"], config.DEFECTO["muestreo"])
        self.assertIsNone(r["razonamiento_nivel"])


class CuerpoDeLaPeticion(unittest.TestCase):
    def cuerpo(self, info, razonar, **muestreo):
        pedidos = []

        def abrir(req, timeout=None):
            pedidos.append(json.loads(req.data))
            raise urllib.error.URLError("sin servidor")

        with mock.patch.object(llm.urllib.request, "urlopen", abrir), mock.patch.object(llm, "ESPERAS", ()):
            cliente = llm.LLM("http://x", "m", 16384, cfg(**muestreo), info)
            with self.assertRaises(llm.ErrorLLM):
                cliente.chat([{"role": "user", "content": "hola"}], None, 100, razonar)
        return pedidos[0]

    def test_sin_perfil_el_cuerpo_es_el_de_siempre(self):
        d = config.DEFECTO["muestreo"]
        info = {"architecture": "qwen35moe", "capabilities": {"reasoning": {"allowed_options": ["off", "on"]}}}
        pedido = self.cuerpo(info, False)
        self.assertEqual({k: pedido[k] for k in d}, d)
        self.assertEqual(pedido["reasoning_effort"], "none")
        self.assertNotIn("reasoning_effort", self.cuerpo(info, True))
        self.assertEqual(self.cuerpo({}, True)["temperature"], 0.6)

    def test_nivel_solo_si_el_modelo_lo_admite(self):
        with tempfile.TemporaryDirectory() as t:
            escribir(Path(t), "qwen4exp", {"razonamiento_nivel": "low"})
            with mock.patch.object(perfiles, "DIR_AURA", Path(t)):
                admite = {"architecture": "qwen4exp", "capabilities": {"reasoning": {"allowed_options": ["off", "low", "high"]}}}
                self.assertEqual(self.cuerpo(admite, True)["reasoning_effort"], "low")
                self.assertEqual(self.cuerpo(admite, False)["reasoning_effort"], "none")
                no = {"architecture": "qwen4exp", "capabilities": {"reasoning": {"allowed_options": ["off", "on"]}}}
                self.assertNotIn("reasoning_effort", self.cuerpo(no, True))


class Empaquetado(unittest.TestCase):
    def test_el_instalador_lleva_los_perfiles(self):
        conf = Path(perfiles.__file__).resolve().parents[2] / "src-tauri" / "tauri.conf.json"
        if not conf.is_file():
            self.skipTest("sin src-tauri (motor instalado)")
        recursos = json.loads(conf.read_text(encoding="utf-8"))["bundle"]["resources"]
        self.assertEqual(recursos.get("../motor/agente/perfiles/*.json"), "motor/agente/perfiles/")
        self.assertTrue(list((Path(perfiles.__file__).parent / "perfiles").glob("*.json")))


if __name__ == "__main__":
    unittest.main()
