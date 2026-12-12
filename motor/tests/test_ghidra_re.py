import hashlib
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from agente import ghidra_re as g


def _zip(ruta: Path, carpeta: str) -> dict:
    with zipfile.ZipFile(ruta, "w") as z:
        z.writestr(f"{carpeta}/x.txt", "x")
    return {"archivo": ruta.name, "carpeta": carpeta, "bytes": ruta.stat().st_size,
            "sha256": hashlib.sha256(ruta.read_bytes()).hexdigest(), "url": "http://invalido.test/x"}


class GhidraRe(unittest.TestCase):
    def setUp(self):
        self.t = Path(tempfile.mkdtemp())
        self.p = [mock.patch.object(g, "RAIZ_INSTALACION", self.t), mock.patch.object(g, "DIR", self.t / "g")]
        for p in self.p:
            p.start()
            self.addCleanup(p.stop)

    def test_definicion_aislada_y_con_cuando(self):
        d = g.definicion(self.t / "g")
        self.assertIs(d["confirmar"], False)
        self.assertIn("*.exe", d["cuando"]["archivos"])
        self.assertTrue(d["env"]["USERPROFILE"].endswith("/home"))
        self.assertTrue(all("\\" not in v for v in d["env"].values()))

    def test_obtener_usa_cache_y_rechaza_hash_malo(self):
        c = self.t / "cache"
        c.mkdir()
        d = _zip(c / "a.zip", "carp")
        with mock.patch.dict("os.environ", {"AGENTE_RE_CACHE": str(c)}), \
                mock.patch("urllib.request.urlopen", side_effect=AssertionError("no debe descargar")):
            self.assertEqual(g._obtener(d, lambda _: None), c / "a.zip")

        class R:  # descarga con contenido distinto al esperado
            def __enter__(s): return s
            def __exit__(s, *a): return False
            def read(s, n=-1): return b"" if getattr(s, "hecho", 0) else setattr(s, "hecho", 1) or b"otra cosa"
        malo = {**d, "archivo": "b.zip", "sha256": "0" * 64}
        with mock.patch.dict("os.environ", {"AGENTE_RE_CACHE": ""}), mock.patch("urllib.request.urlopen", return_value=R()):
            with self.assertRaises(RuntimeError):
                g._obtener(malo, lambda _: None)
        self.assertFalse((self.t / "g" / "descargas" / "b.zip").exists())

    def test_extraer_rechaza_ruta_fuera(self):
        z = self.t / "m.zip"
        with zipfile.ZipFile(z, "w") as f:
            f.writestr("../fuera.txt", "x")
        with self.assertRaises(RuntimeError):
            g._extraer(z, self.t / "dest", "carp")
        self.assertFalse((self.t / "dest" / "carp").exists())

    def test_activar_registra_y_no_pisa_servidor_del_usuario(self):
        ok = _zip(self.t / "a.zip", "c1")
        ok2 = _zip(self.t / "b.zip", "c2")
        with mock.patch.object(g, "GHIDRA", {**ok, "carpeta": "c1"}), mock.patch.object(g, "JDK", {**ok2, "carpeta": "c2"}), \
                mock.patch.dict("os.environ", {"AGENTE_RE_CACHE": str(self.t)}), \
                mock.patch.object(g, "_crear_venv", return_value=None):
            g.activar(aviso=lambda _: None)
            datos = json.loads((self.t / "mcp.json").read_text(encoding="utf-8"))
            self.assertIn("ghidra", datos["mcpServers"])
            g.activar(aviso=lambda _: None)  # repetir no falla
            g.desactivar()
            self.assertNotIn("ghidra", json.loads((self.t / "mcp.json").read_text(encoding="utf-8"))["mcpServers"])
            (self.t / "mcp.json").write_text(json.dumps({"mcpServers": {"ghidra": {"command": "mio"}}}), encoding="utf-8")
            with self.assertRaises(RuntimeError):
                g.activar(aviso=lambda _: None)
            g.desactivar()  # tampoco borra el del usuario
            self.assertIn("ghidra", json.loads((self.t / "mcp.json").read_text(encoding="utf-8"))["mcpServers"])


if __name__ == "__main__":
    unittest.main()
