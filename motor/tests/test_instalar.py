import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agente import instalar


class Instalar(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        bionic = self.dir / "bionic"
        bionic.mkdir()
        self.lms, self.bio = self.dir / "mcp.json", bionic / "ng-mcp.json"
        self.bio.write_text(json.dumps({"servers": [{"name": "bionic-core", "enabled": True}]}), encoding="utf-8")
        (self.dir / "python.exe").touch()
        for nombre, valor in (("INST", self.dir), ("PY", self.dir / "python.exe"), ("MCP_LMSTUDIO", self.lms),
                              ("MCP_BIONIC", self.bio), ("CFG_BIONIC", self.dir / "cfg")):
            parche = mock.patch.object(instalar, nombre, valor)
            parche.start()
            self.addCleanup(parche.stop)

    def correr(self, *argumentos):
        argv = ["instalar", "--raiz", str(self.dir / "proyectos"), *argumentos]
        with mock.patch.object(sys, "argv", argv), mock.patch.object(sys, "stdout", io.TextIOWrapper(io.BytesIO())), \
                mock.patch.object(sys, "stderr", io.TextIOWrapper(io.BytesIO())):
            return instalar.main()

    def servidores(self):
        return {s["name"]: s["enabled"] for s in json.loads(self.bio.read_text(encoding="utf-8"))["servers"]}

    def campos_del_chat(self):
        datos = json.loads((self.dir / "cfg" / "m.json").read_text(encoding="utf-8"))
        return {c["key"] for c in datos["operation"]["fields"]}

    def test_sin_mcp_no_toca_bionic_ni_lm_studio(self):
        antes = self.bio.read_bytes()
        self.assertEqual(self.correr("--configurar-modelo", "m.json"), 0)
        self.assertEqual(self.bio.read_bytes(), antes)
        self.assertFalse(self.lms.exists())
        self.assertFalse((self.dir / "PROMPT_SISTEMA_MCP.txt").exists())
        self.assertNotIn("llm.prediction.systemPrompt", self.campos_del_chat())
        self.assertIn("llm.prediction.temperature", self.campos_del_chat())

    def test_con_mcp_registra_y_respeta_bionic_core(self):
        self.assertEqual(self.correr("--mcp", "--configurar-modelo", "m.json"), 0)
        self.assertEqual(self.servidores(), {"bionic-core": True, "agente-local": True})
        self.assertIn("agente-local", json.loads(self.lms.read_text(encoding="utf-8"))["mcpServers"])
        self.assertIn("llm.prediction.systemPrompt", self.campos_del_chat())

    def test_desactivar_bionic_core(self):
        self.assertEqual(self.correr("--mcp", "--desactivar-bionic-core"), 0)
        self.assertFalse(self.servidores()["bionic-core"])
        with contextlib.suppress(SystemExit):
            self.correr("--desactivar-bionic-core")
            self.fail("sin --mcp debe rechazarlo")


if __name__ == "__main__":
    unittest.main()
