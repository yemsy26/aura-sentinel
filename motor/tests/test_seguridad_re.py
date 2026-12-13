import hashlib
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from agente import seguridad_re as s


def _zip_exe(ruta: Path, nombre_exe: str, contenido: bytes = b"EXE") -> dict:
    with zipfile.ZipFile(ruta, "w") as z:
        z.writestr(nombre_exe, contenido)
    return {"archivo": ruta.name, "exe": nombre_exe, "bytes": ruta.stat().st_size,
            "sha256": hashlib.sha256(ruta.read_bytes()).hexdigest(), "url": "http://invalido.test/x",
            "version": "v0"}


def _zip_carpeta(ruta: Path, carpeta: str) -> dict:
    with zipfile.ZipFile(ruta, "w") as z:
        z.writestr(f"{carpeta}/sqlmap.py", "x")
    return {"archivo": ruta.name, "carpeta": carpeta, "bytes": ruta.stat().st_size,
            "sha256": hashlib.sha256(ruta.read_bytes()).hexdigest(), "url": "http://invalido.test/y",
            "version": "0"}


class SeguridadRe(unittest.TestCase):
    def setUp(self):
        self.t = Path(tempfile.mkdtemp())
        self.p = [mock.patch.object(s, "RAIZ_INSTALACION", self.t), mock.patch.object(s, "DIR", self.t / "sec")]
        for p in self.p:
            p.start()
            self.addCleanup(p.stop)

    def test_definicion_aislada_y_con_cuando(self):
        d = s.definicion(self.t / "sec")
        self.assertIn("pentest", d["cuando"]["palabras"])
        self.assertTrue(d["env"]["USERPROFILE"].endswith("/home"))
        self.assertTrue(all("\\" not in v for v in d["env"].values() if v))

    def test_obtener_usa_cache_y_rechaza_hash_malo(self):
        c = self.t / "cache"
        c.mkdir()
        d = _zip_exe(c / "a.zip", "a.exe")
        with mock.patch.dict("os.environ", {"AGENTE_RE_CACHE": str(c)}), \
                mock.patch("urllib.request.urlopen", side_effect=AssertionError("no debe descargar")):
            self.assertEqual(s._obtener(d, lambda _: None), c / "a.zip")

        class R:
            def __enter__(s_): return s_
            def __exit__(s_, *a): return False
            def read(s_, n=-1): return b"" if getattr(s_, "hecho", 0) else setattr(s_, "hecho", 1) or b"otra cosa"
        malo = {**d, "archivo": "b.zip", "sha256": "0" * 64}
        with mock.patch.dict("os.environ", {"AGENTE_RE_CACHE": ""}), mock.patch("urllib.request.urlopen", return_value=R()):
            with self.assertRaises(RuntimeError):
                s._obtener(malo, lambda _: None)
        self.assertFalse((self.t / "sec" / "descargas" / "b.zip").exists())

    def test_extraer_exe_rechaza_si_falta(self):
        z = self.t / "m.zip"
        with zipfile.ZipFile(z, "w") as f:
            f.writestr("otro.exe", "x")
        with self.assertRaises(RuntimeError):
            s._extraer_exe(z, "nuclei.exe", self.t / "nuclei.exe")

    def test_extraer_carpeta_rechaza_ruta_fuera(self):
        z = self.t / "m2.zip"
        with zipfile.ZipFile(z, "w") as f:
            f.writestr("../fuera.txt", "x")
        with self.assertRaises(RuntimeError):
            s._extraer_carpeta(z, self.t / "dest", "carp")
        self.assertFalse((self.t / "dest" / "carp").exists())

    def test_activar_registra_y_no_pisa_servidor_del_usuario(self):
        herramientas = {h: _zip_exe(self.t / f"{h}.zip", c["exe"]) for h, c in s.HERRAMIENTAS.items()}
        sqlmap = _zip_carpeta(self.t / "sqlmap.zip", s.SQLMAP["carpeta"])
        with mock.patch.object(s, "HERRAMIENTAS", herramientas), mock.patch.object(s, "SQLMAP", sqlmap), \
                mock.patch.dict("os.environ", {"AGENTE_RE_CACHE": str(self.t)}):
            s.activar(aviso=lambda _: None)
            datos = json.loads((self.t / "mcp.json").read_text(encoding="utf-8"))
            self.assertIn("seguridad", datos["mcpServers"])
            s.activar(aviso=lambda _: None)  # repetir no falla
            s.desactivar()
            self.assertNotIn("seguridad", json.loads((self.t / "mcp.json").read_text(encoding="utf-8"))["mcpServers"])
            (self.t / "mcp.json").write_text(json.dumps({"mcpServers": {"seguridad": {"command": "mio"}}}), encoding="utf-8")
            with self.assertRaises(RuntimeError):
                s.activar(aviso=lambda _: None)
            s.desactivar()  # tampoco borra el del usuario
            self.assertIn("seguridad", json.loads((self.t / "mcp.json").read_text(encoding="utf-8"))["mcpServers"])


if __name__ == "__main__":
    unittest.main()
