"""Juegos pygame con menú de consola delante (fuego, m4350): python -m unittest tests.test_menu_de_consola -v"""
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from agente.verificacion import Informe, esquiva_al_verificador, verificar
from tests.test_pygame_sonda import HAY_PYGAME

JUEGO = '''import pygame


def jugar():
    pygame.init()
    pantalla = pygame.display.set_mode((320, 240))
    reloj = pygame.time.Clock()
    x = 0
    while True:
        for evento in pygame.event.get():
            if evento.type == pygame.QUIT:
                pygame.quit()
                return
        x = (x + 3) % 300
        pantalla.fill((20, 20, 40))
        pygame.draw.rect(pantalla, (0, 200, 255), (x, 100, 20, 20))
        pygame.display.flip()
        reloj.tick(60)


while True:
    print("1. Jugar")
    print("2. Salir")
    if input("{pregunta}") != "1":
        break
    jugar()
'''


@unittest.skipUnless(HAY_PYGAME, "pygame no instalado")
class TestMenuDeConsola(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="agente_menu_"))

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def verificar(self, pregunta):
        (self.dir / "main.py").write_text(JUEGO.replace("{pregunta}", pregunta), encoding="utf-8")
        informe, _errores = verificar(self.dir, "python", segundos=3)
        return informe

    def test_con_opciones_se_juega_la_primera(self):
        informe = self.verificar("Elige opcion: ")
        self.assertNotIn("falló al arrancar", informe)
        self.assertNotIn("EOFError", informe)
        self.assertIn("3 partidas simuladas", informe)

    def test_otra_pregunta_queda_como_aviso(self):
        informe = self.verificar("Tu nombre: ")
        self.assertNotIn("falló al arrancar", informe)
        self.assertNotIn("EXCEPCIÓN", informe)
        self.assertIn("la parte gráfica NO se ha probado", informe)


class TestEsquiva(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="agente_esquiva_"))

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def errores(self, codigo, nombre="main.py"):
        ruta = self.dir / nombre
        ruta.parent.mkdir(exist_ok=True)
        ruta.write_text("import os\n" + codigo, encoding="utf-8")
        inf = Informe()
        esquiva_al_verificador(self.dir, [ruta], inf)
        return inf.errores

    def test_condicion_directa_y_por_variable(self):
        self.assertIn("main.py:2", self.errores('if os.environ.get("SDL_VIDEODRIVER") == "dummy":\n    pass\n')[0])
        codigo = 'driver = os.getenv("SDL_VIDEODRIVER", "")\nif driver in ("dummy", "offscreen"):\n    pass\n'
        self.assertIn("main.py:3", self.errores(codigo)[0])

    def test_ponerlo_o_estar_en_los_tests_no_cuenta(self):
        self.assertEqual(self.errores('os.environ["SDL_VIDEODRIVER"] = "dummy"\n'), [])
        codigo = 'if "SDL_VIDEODRIVER" not in os.environ:\n    os.environ["SDL_VIDEODRIVER"] = "windib"\n'
        self.assertEqual(self.errores(codigo), [])
        codigo = 'assert os.environ["SDL_VIDEODRIVER"] == "dummy"\n'
        self.assertEqual(self.errores(codigo, "tests/test_juego.py"), [])


if __name__ == "__main__":
    unittest.main()
