"""Un contenedor Docker del usuario tenía el puerto 5000 y la app del agente también: ver_pantalla miró la otra por
localhost («Not Found») y el modelo la buscó en su propio código. Regla:
- sin programa ajeno en el puerto, nada cambia;
- si el servidor del agente y uno ajeno comparten puerto, se mira el del agente y se avisa;
- si solo responde el ajeno, se mira y se avisa;
- lo ajeno nunca se cierra."""
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agente import procesos
from agente.herramientas import Herramientas


def puerto_libre() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def servidor(puerto: int, direccion: str) -> str:
    return f'"{sys.executable}" -m http.server {puerto} --bind {direccion}'


@unittest.skipUnless(procesos.EN_WINDOWS, "netstat de Windows")
class PuertoAjeno(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="agente_puerto_"))
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.h = Herramientas(self.dir, max_chars=3000, timeout=30)
        self.addCleanup(self.h.detener_todos)
        self.puerto = puerto_libre()
        self.url = f"http://localhost:{self.puerto}/login"

    def ajeno(self, direccion: str):
        """Un servidor que el agente no lanzó (fuera de sus trabajos)."""
        proc = subprocess.Popen(servidor(self.puerto, direccion), cwd=self.dir, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL)
        self.addCleanup(proc.wait)
        self.addCleanup(procesos.matar_arbol, proc.pid)
        for _ in range(50):
            if self.puerto in procesos.direcciones():
                return proc
            time.sleep(0.2)
        self.skipTest(f"no pude escuchar en {direccion}")

    def test_sin_nadie_ajeno_no_cambia_nada(self):
        self.assertEqual(self.h._puerto_ajeno(self.url), (self.url, ""))
        r = self.h.ejecutar(servidor(self.puerto, "127.0.0.1"), fondo=True)
        self.assertNotIn("no arrancaste", r)
        self.assertEqual(self.h._puerto_ajeno(self.url), (self.url, ""))

    def test_compartido_mira_el_propio_y_avisa_al_lanzar(self):
        proc = self.ajeno("::1")
        r = self.h.ejecutar(servidor(self.puerto, "127.0.0.1"), fondo=True)
        self.assertIn(f"El puerto {self.puerto} de tu servidor también lo usa", r)
        nueva, aviso = self.h._puerto_ajeno(self.url)
        self.assertEqual(nueva, f"http://127.0.0.1:{self.puerto}/login")
        self.assertIn("no lo cierres", aviso)
        self.assertIsNone(proc.poll())

    def test_solo_responde_el_ajeno(self):
        self.ajeno("127.0.0.1")
        nueva, aviso = self.h._puerto_ajeno(self.url)
        self.assertEqual(nueva, self.url)
        self.assertIn("que no arrancaste tú", aviso)

    def test_ver_pantalla_lleva_el_aviso(self):
        self.ajeno("127.0.0.1")
        vistas = []
        from agente import pantalla
        original, pantalla.ver = pantalla.ver, lambda h, ruta, *a: vistas.append(ruta) or "VISUAL: OK"
        self.addCleanup(setattr, pantalla, "ver", original)
        r = self.h.ver_pantalla(self.url)
        self.assertTrue(r.startswith("VISUAL: OK\nAVISO:"), r)
        self.assertEqual(vistas, [self.url])


if __name__ == "__main__":
    unittest.main()
