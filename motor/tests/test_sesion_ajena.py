"""Un sesion_navegador.json que no es del motor (una carpeta, otro contenido) no rompe órdenes ni capturas (m4214)."""
import shutil
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_pantalla_sesion import App

from agente import pantalla
from agente.herramientas import Herramientas


class SesionAjenaTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="agente_sesion_")).resolve()
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.sesion = self.dir / ".agente" / pantalla.SESION
        self.sesion.parent.mkdir()
        self.h = Herramientas(self.dir, max_chars=3000, timeout=30)
        self.addCleanup(self.h.detener_todos)

    def carpeta(self) -> Path:
        self.sesion.mkdir()
        dentro = self.sesion / "de_alguien.txt"
        dentro.write_text("x", encoding="utf-8")
        return dentro

    def servir(self) -> str:
        App.visitas = []
        servidor = ThreadingHTTPServer(("127.0.0.1", 0), App)
        threading.Thread(target=servidor.serve_forever, daemon=True).start()
        self.addCleanup(servidor.server_close)
        self.addCleanup(servidor.shutdown)
        url = f"http://127.0.0.1:{servidor.server_port}"
        try:
            pantalla.capturar_web(self.dir, url + "/", self.dir / "c.png", 0.2)
        except Exception as e:  # sin Edge/Chrome no se puede probar
            self.skipTest(f"navegador no disponible: {e}")
        return url

    def ver(self, url: str) -> str:
        with mock.patch.object(pantalla, "evaluar", lambda *a, **k: (None, "sin visión: prueba")):
            return pantalla.ver(self.h, url, "", 0.5)

    def test_una_carpeta_no_para_la_orden(self):
        dentro = self.carpeta()
        self.h.nueva_tarea(1, "crea notas.txt")
        self.h.escribir("notas.txt", "hola\n")
        self.assertTrue((self.dir / "notas.txt").is_file())
        self.assertTrue(dentro.is_file())

    def test_con_una_carpeta_se_captura_sin_sesion(self):
        dentro = self.carpeta()
        url = self.servir()
        texto = self.ver(url + "/login")
        self.assertTrue(texto.startswith("VISUAL: OK"), texto)
        self.assertTrue(dentro.is_file())

    def test_otro_contenido_se_ignora_y_se_sustituye(self):
        url = self.servir()
        casos = ("[]", "7", "{", '{"cookies": 7}', '{"cookies": ["a"]}', "[" * 200_000 + "]" * 200_000)
        for contenido in casos:
            with self.subTest(contenido=contenido[:20]):
                self.sesion.write_text(contenido, encoding="utf-8")
                texto = self.ver(url + "/login")
                self.assertTrue(texto.startswith("VISUAL: OK"), texto)
                self.assertEqual([c[:2] for c in pantalla._cookies(self.sesion)], [("sesion", "duena")])


if __name__ == "__main__":
    unittest.main()
