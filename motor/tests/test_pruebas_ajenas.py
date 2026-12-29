"""Unas pruebas que no llegan al programa no pueden cerrar la tarea (m4342: el motor de fuego estaba en JavaScript y
test_motor.py probaba una copia en Python; pasaban y el fuego no hacía caso al viento)."""

import sys
import unittest

from test_calidad import Base
from agente.verificacion import verificar

COPIA = """import unittest


class Motor:
    def viento(self):
        return 1


class TestMotor(unittest.TestCase):
    \"\"\"Pruebas de motor.js\"\"\"

    def test_viento(self):
        self.assertEqual(Motor().viento(), 1)
"""


class TestPruebasAjenas(Base):
    def revisar(self):
        informe, errores = verificar(self.dir, sys.executable, segundos=6)
        return informe, errores

    def test_copia_en_python_de_un_programa_en_javascript(self):
        self.escribir("js/motor.js", "export function viento() { return 1; }\n")
        self.escribir("index.html", "<!doctype html><title>x</title><script type=module src=js/motor.js></script>\n")
        self.escribir("test_motor.py", COPIA)
        informe, errores = self.revisar()
        self.assertGreater(errores, 0, informe)
        self.assertIn("test_motor.py: NO prueba tu código", informe)

    def test_importar_el_programa_vale(self):
        self.escribir("motor.py", "def viento():\n    return 1\n")
        self.escribir("test_motor.py", "from motor import viento\n\n\ndef test_viento():\n    assert viento() == 1\n")
        informe, errores = self.revisar()
        self.assertEqual(errores, 0, informe)
        self.assertNotIn("NO prueba tu código", informe)

    def test_lanzar_el_programa_vale(self):
        self.escribir("motor.py", "print(1)\n")
        self.escribir("test_motor.py", "import subprocess\nimport sys\n\n\ndef test_sale():\n"
                                       "    assert subprocess.run([sys.executable, 'motor.py']).returncode == 0\n")
        informe, errores = self.revisar()
        self.assertEqual(errores, 0, informe)
        self.assertNotIn("NO prueba tu código", informe)

    def test_leer_un_archivo_del_programa_vale(self):
        self.escribir("motor.js", "var viento = 1;\n")
        self.escribir("test_motor.py", "def test_existe():\n    assert 'viento' in open('motor.js').read()\n")
        informe, errores = self.revisar()
        self.assertNotIn("NO prueba tu código", informe)

    def test_accesorio_de_conftest_vale(self):
        self.escribir("app.py", "def saludo():\n    return 'hola'\n")
        self.escribir("conftest.py", "import pytest\n\nfrom app import saludo\n\n\n@pytest.fixture\ndef dicho():\n"
                                     "    return saludo()\n")
        self.escribir("test_app.py", "def test_saludo(dicho):\n    assert dicho == 'hola'\n")
        informe, errores = self.revisar()
        self.assertNotIn("NO prueba tu código", informe)

    def test_una_suelta_entre_buenas_solo_avisa(self):
        self.escribir("motor.py", "def viento():\n    return 1\n")
        self.escribir("test_motor.py", "from motor import viento\n\n\ndef test_viento():\n    assert viento() == 1\n")
        self.escribir("test_otro.py", "def test_suma():\n    assert 1 + 1 == 2\n")
        informe, errores = self.revisar()
        self.assertEqual(errores, 0, informe)
        self.assertIn("test_otro.py no importa ningún módulo del proyecto", informe)


if __name__ == "__main__":
    unittest.main()
