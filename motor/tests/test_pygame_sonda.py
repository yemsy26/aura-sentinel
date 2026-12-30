"""verificar() con juegos pygame mínimos (sin modelo): python -m unittest tests.test_pygame_sonda -v"""
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from agente.verificacion import verificar

HAY_PYGAME = subprocess.run(["python", "-c", "import pygame"], capture_output=True, check=False).returncode == 0
# Menú que espera ENTER; {empezar} es lo que hace al pulsarlo. Jugando, un cuadrado se mueve.
JUEGO = '''import pygame


class Juego:
    def __init__(self):
        pygame.init()
        self.pantalla = pygame.display.set_mode((320, 240))
        self.reloj = pygame.time.Clock()
        self.fuente = pygame.font.Font(None, 30)
        self.reiniciar()

    def reiniciar(self):
        self.x = 0
        self.estado = "menu"

    def ejecutar(self):
        while True:
            for evento in pygame.event.get():
                if evento.type == pygame.QUIT:
                    pygame.quit()
                    return
                if self.estado == "menu" and evento.type == pygame.KEYDOWN and evento.key == pygame.K_RETURN:
{empezar}
            self.pantalla.fill((20, 20, 40))
            if self.estado == "menu":
                self.pantalla.blit(self.fuente.render("Pulsa ENTER para jugar", True, (255, 255, 255)), (20, 100))
            else:
                self.x = (self.x + 3) % 300
                pygame.draw.rect(self.pantalla, (0, 200, 255), (self.x, 100, 20, 20))
            pygame.display.flip()
            self.reloj.tick(60)


if __name__ == "__main__":
    Juego().ejecutar()
'''
SANGRIA = " " * 20
# Panel de botones como el de una misión real (draw.rect con el texto centrado) mientras una bola se mueve sin parar.
PANEL = '''import pygame

pygame.init()
pantalla = pygame.display.set_mode((640, 480))
reloj = pygame.time.Clock()
fuente = pygame.font.Font(None, 22)
NOMBRES = ["Soltar", "Modo rampa", "Modo tope", "Limpiar", "Guardar", "Exportar", "Volver a Edicion",
           "Borrar todo", "Salir"]


class Juego:
    def __init__(self):
        self.modo = "rampa"
        self.piezas = []
        self.bola = 0
        self.seguir = True
        self.botones = {{n: pygame.Rect(440, 20 + 44 * i, 180, 32) for i, n in enumerate(NOMBRES)}}
{oculto}
    def guardar(self):
        with open("piezas.txt", "w") as f:
            f.write(str(self.piezas))

    def clic(self, pos):
        for nombre, r in self.botones.items():
            if r.collidepoint(pos):
                self.hacer(nombre)
                return
        if pos[0] < 420:
            self.piezas.append(pos)

    def hacer(self, nombre):
        if nombre == "Soltar":
            if not self.piezas:
                return
            self.bola = 0
        elif nombre == "Modo rampa":
            if self.modo != "rampa":
                self.modo = "rampa"
        elif nombre == "Modo tope":
            self.modo = "tope"
        elif nombre == "Limpiar":
            self.piezas = []
        elif nombre in ("Guardar", "Exportar"):
            self.guardar()
        elif nombre == "Borrar todo":
            self.piezas.clear()
{volver}        elif nombre == "Salir":
            self.seguir = False

    def ejecutar(self):
        while self.seguir:
            for e in pygame.event.get():
                if e.type == pygame.QUIT:
                    return
                if e.type == pygame.MOUSEBUTTONDOWN:
                    self.clic(e.pos)
            self.bola = (self.bola + 4) % 400
            pantalla.fill((20, 20, 30))
            pygame.draw.circle(pantalla, (255, 200, 0), (self.bola + 10, 450), 10)
            for nombre in NOMBRES:
                r = self.botones[nombre]
                pygame.draw.rect(pantalla, (40, 90, 200), r)
                texto = fuente.render(nombre, True, (255, 255, 255))
                pantalla.blit(texto, texto.get_rect(center=r.center))
            pygame.display.flip()
            reloj.tick(60)


Juego().ejecutar()
'''
# «Borrar todo» queda debajo de un botón que no se dibuja y no hace nada.
TAPADO = '        self.botones = {"oculto": pygame.Rect(430, 320, 200, 48), **self.botones}\n'
VOLVER = '        elif nombre == "Volver a Edicion":\n            self.modo = "edicion"\n'


def con_capa(dibujo: str) -> str:
    """«Modo tope» abre algo encima del panel (la comparación de la misión del fuego): tapado, el panel no recibe
    clics y solo ESC lo cierra."""
    return (PANEL.format(oculto="        self.capa = False\n", volver=VOLVER)
            .replace('self.modo = "tope"', "self.capa = True")
            .replace("                if e.type == pygame.MOUSEBUTTONDOWN:\n",
                     "                if e.type == pygame.KEYDOWN and e.key == pygame.K_ESCAPE:\n"
                     "                    self.capa = False\n"
                     "                if e.type == pygame.MOUSEBUTTONDOWN and not self.capa:\n")
            .replace("            pygame.display.flip()\n",
                     "            if self.capa:\n" + dibujo +
                     '                pantalla.blit(fuente.render("Comparacion", True, (255, 255, 255)), (20, 20))\n'
                     "            pygame.display.flip()\n"))


VELOS = {
    "velo con transparencia por punto": "                velo = pygame.Surface((640, 480), pygame.SRCALPHA)\n"
                                        "                velo.fill((0, 0, 0, 200))\n"
                                        "                pantalla.blit(velo, (0, 0))\n",
    "velo con transparencia entera": "                velo = pygame.Surface((640, 480))\n"
                                     "                velo.set_alpha(180)\n"
                                     "                pantalla.blit(velo, (0, 0))\n",
    "cuadro de diálogo": "                pygame.draw.rect(pantalla, (30, 30, 30), (200, 5, 440, 470))\n",
}
# Un tinte suave con humo encima de todo el panel no tapa nada: los botones se siguen pulsando.
HUMO = ("            humo = pygame.Surface((640, 480), pygame.SRCALPHA)\n"
        "            humo.fill((255, 120, 0, 40))\n"
        "            pygame.draw.circle(humo, (200, 200, 200, 255), (100, 100), 30)\n"
        "            pantalla.blit(humo, (0, 0))\n"
        "            pygame.display.flip()\n")


@unittest.skipUnless(HAY_PYGAME, "pygame no instalado")
class TestPantallaFija(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="agente_sonda_"))

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def verificar(self, codigo):
        (self.dir / "main.py").write_text(codigo, encoding="utf-8")
        return verificar(self.dir, "python", segundos=3)

    def test_reiniciar_tras_empezar_deja_el_menu_atascado(self):
        # El fallo real de una misión: ENTER pone 'jugando' y reiniciar() lo devuelve a 'menu' en el mismo frame.
        informe, errores = self.verificar(JUEGO.format(empezar=f"{SANGRIA}self.estado = 'jugando'\n"
                                                                f"{SANGRIA}self.reiniciar()"))
        self.assertGreaterEqual(errores, 1)
        self.assertIn("ATASCADO", informe)
        self.assertRegex(informe, r"ENTER×\d+")
        self.assertIn("'Pulsa ENTER para jugar'", informe)
        self.assertIn("reiniciar()", informe)

    def test_menu_que_arranca_bien_pasa(self):
        informe, _errores = self.verificar(JUEGO.format(empezar=f"{SANGRIA}self.reiniciar()\n"
                                                                 f"{SANGRIA}self.estado = 'jugando'"))
        self.assertNotIn("NUNCA cambia", informe)
        self.assertIn("3 partidas simuladas", informe)

    def test_pantalla_vacia_y_driver_cambiado(self):
        informe, errores = self.verificar(
            "import os\nimport pygame\npygame.init()\nv = pygame.display.set_mode((320, 240))\n"
            "os.environ['SDL_VIDEODRIVER'] = ''\nr = pygame.time.Clock()\nwhile True:\n"
            "    for e in pygame.event.get():\n        if e.type == pygame.QUIT:\n            pygame.quit()\n"
            "            raise SystemExit\n    v.fill((0, 0, 0))\n    pygame.display.flip()\n    r.tick(60)\n")
        self.assertGreaterEqual(errores, 1)
        self.assertIn("VACÍA", informe)
        self.assertIn("cambia SDL_VIDEODRIVER", informe)

    def test_boton_sin_rama_y_boton_tapado_no_hacen_nada(self):
        informe, _errores = self.verificar(PANEL.format(oculto=TAPADO, volver=""))
        self.assertEqual(re.findall(r"el botón «([^»]+)»", informe), ["Volver a Edicion", "Borrar todo"], informe)

    def test_un_solo_boton_muerto_al_final_de_la_cadena(self):
        informe, _errores = self.verificar(PANEL.format(oculto="", volver=""))
        self.assertEqual(re.findall(r"el botón «([^»]+)»", informe), ["Volver a Edicion"], informe)

    def test_botones_que_responden_no_se_marcan(self):
        informe, _errores = self.verificar(PANEL.format(oculto="", volver=VOLVER))
        self.assertNotIn("NO HACE NADA", informe)
        self.assertIn("pulsado(s) con el ratón", informe)

    def test_los_botones_tapados_por_una_capa_no_se_marcan_y_se_pulsan_al_cerrarla(self):
        for nombre, dibujo in VELOS.items():
            with self.subTest(nombre):
                informe, _errores = self.verificar(con_capa(dibujo))
                self.assertNotIn("NO HACE NADA", informe)
                self.assertIn("8 botón(es) pulsado(s)", informe)

    def test_un_velo_suave_no_esconde_el_boton_muerto(self):
        codigo = PANEL.format(oculto="", volver="").replace("            pygame.display.flip()\n", HUMO)
        informe, _errores = self.verificar(codigo)
        self.assertEqual(re.findall(r"el botón «([^»]+)»", informe), ["Volver a Edicion"], informe)


if __name__ == "__main__":
    unittest.main()
