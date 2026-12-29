"""Lo que un juego dibuja siempre fuera de la pantalla: python -m unittest tests.test_nunca_se_ve -v"""
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from agente.verificacion import verificar
from tests.test_pygame_sonda import HAY_PYGAME

# Los barcos del faro (m4341): nacen fuera y el Rect, que solo guarda enteros, se aleja o no avanza.
JUEGO = '''import pygame


class Barco(pygame.sprite.Sprite):
    def __init__(self, x, paso):
        super().__init__()
        self.image = pygame.Surface((40, 20))
        self.image.fill((200, 180, 150))
        self.rect = self.image.get_rect(center=(x, 120))
        self.paso = paso

    def update(self):
        self.rect.x += self.paso


class Boya:
    def dibujar(self, pantalla, x):
{boya}

pygame.init()
pantalla = pygame.display.set_mode((320, 240))
reloj = pygame.time.Clock()
barcos = pygame.sprite.Group({barcos})
x = 0
while True:
    for evento in pygame.event.get():
        if evento.type == pygame.QUIT:
            pygame.quit()
            raise SystemExit
    x = (x + 3) % 300
    pantalla.fill((20, 20, 40))
    pantalla.fill((0, 90, 0), pygame.Rect(x, 200, 20, 20))
    Boya().dibujar(pantalla, x)
    barcos.update()
    barcos.draw(pantalla)
    pygame.display.flip()
    reloj.tick(60)
'''
BOYA_DENTRO = "        pygame.draw.circle(pantalla, (255, 0, 0), (x, 50), 8)\n"
BOYA_FUERA = "        pygame.draw.circle(pantalla, (255, 0, 0), (x, -50), 8)\n"


@unittest.skipUnless(HAY_PYGAME, "pygame no instalado")
class TestNuncaSeVe(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="agente_fuera_"))

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def verificar(self, boya, barcos):
        (self.dir / "main.py").write_text(JUEGO.format(boya=boya, barcos=barcos), encoding="utf-8")
        informe, _errores = verificar(self.dir, "python", segundos=3)
        return informe

    def test_sprites_que_nacen_fuera_y_se_alejan(self):
        informe = self.verificar(BOYA_DENTRO, "Barco(-64, -2), Barco(400, 2)")
        self.assertIn("SIEMPRE fuera de la pantalla: los sprites «Barco»", informe)
        self.assertNotIn("Boya", informe)

    def test_sprites_que_entran_no_avisan(self):
        informe = self.verificar(BOYA_DENTRO, "Barco(-64, 2)")
        self.assertIn("3 partidas simuladas", informe)
        self.assertNotIn("SIEMPRE fuera", informe)

    def test_dibujo_directo_fuera_dice_la_linea(self):
        informe = self.verificar(BOYA_FUERA, "Barco(100, 0)")
        self.assertRegex(informe, r"SIEMPRE fuera de la pantalla: lo que dibuja Boya en main\.py:\d+")
        self.assertNotIn("sprites", informe)

    def test_lo_lejano_puede_ser_un_nivel_con_camara(self):
        informe = self.verificar(BOYA_DENTRO, "Barco(3000, 0)")
        self.assertIn("3 partidas simuladas", informe)
        self.assertNotIn("SIEMPRE fuera", informe)


if __name__ == "__main__":
    unittest.main()
