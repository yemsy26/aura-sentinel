"""Cosas de un juego que no se mueven porque un pygame.Rect tira los decimales (naval, m4350)."""
import tempfile
import unittest
from pathlib import Path

from agente.verificacion import Informe, rect_sin_decimales


def errores(codigo: str, nombre: str = "entidades.py") -> list[str]:
    with tempfile.TemporaryDirectory() as t:
        ruta = Path(t) / nombre
        ruta.parent.mkdir(parents=True, exist_ok=True)
        ruta.write_text("import pygame\n" + codigo, encoding="utf-8")
        inf = Informe()
        rect_sin_decimales(Path(t), [ruta], inf)
        return inf.errores


def metodo(*lineas: str) -> str:
    return "class Barco:\n    def actualizar(self, dt):\n" + "".join(f"        {x}\n" for x in lineas)


class RectSinDecimales(unittest.TestCase):
    def test_int_de_velocidad_por_tiempo(self):
        e = errores(metodo("self.rect.x += int(self.vel_x * dt)"))
        self.assertEqual(len(e), 1)
        self.assertIn("entidades.py:4", e[0])
        self.assertIn("solo guarda enteros", e[0])

    def test_sin_int_y_con_paso_intermedio(self):
        for lineas in (["self.rect.y -= self.vel * dt"], ["dx = self.vel * dt", "self.rect.x += int(dx)"],
                       ["self.rect.x = int(self.rect.x + self.vel * dt)"], ["self.rect.move_ip(self.vx * dt, 0)"]):
            self.assertEqual(len(errores(metodo(*lineas))), 1, lineas)

    def test_lo_que_esta_bien_no_se_marca(self):
        for lineas in (["self.x += self.vel * dt", "self.rect.x = round(self.x)"], ["self.rect.x += self.vel_x"],
                       ["self.y += self.vel * dt", "self.rect.y = int(self.y)"], ["self.tiempo += dt"]):
            self.assertEqual(errores(metodo(*lineas)), [], lineas)

    def test_frect_y_pruebas_no_cuentan(self):
        malo = metodo("self.rect.x += int(self.vel_x * dt)")
        self.assertEqual(errores(malo + "r = pygame.FRect(0, 0, 1, 1)\n"), [])
        self.assertEqual(errores(malo, "tests/test_a.py"), [])


if __name__ == "__main__":
    unittest.main()
