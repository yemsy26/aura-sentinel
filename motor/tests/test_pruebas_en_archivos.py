"""Las pruebas que escriben en los archivos de datos del programa: la biblioteca de la 4.13.73 reescribía data/biblioteca.json."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

from agente import verificacion
from agente.proyecto import Informe

BD = """import json
from pathlib import Path

ARCHIVO = Path(__file__).parent / "data" / "biblioteca.json"


def guardar(datos):
    ARCHIVO.parent.mkdir(exist_ok=True)
    ARCHIVO.write_text(json.dumps(datos), encoding="utf-8")
"""

PRUEBA = """import unittest
{antes}
import bd


class T(unittest.TestCase):
    def test_guardar(self):
        {cuerpo}
"""

GUARDA = 'bd.guardar({"libros": [{"titulo": "El Quijote", "autor": "María López"}]})'
DE_MENTIRA = {"libros": [{"titulo": "El Quijote", "autor": "María López"}]}
REAL = {"libros": [{"titulo": "Cien años de soledad", "autor": "Gabriel"}]}
AVISO = "archivos de datos del programa"


class PruebasEnArchivosTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.raiz = Path(tmp.name).resolve() / "proyecto"
        self.raiz.mkdir()

    def fuente(self, nombre: str, texto: str) -> Path:
        ruta = self.raiz / nombre
        ruta.parent.mkdir(parents=True, exist_ok=True)
        ruta.write_text(texto, encoding="utf-8")
        return ruta

    def errores(self, cuerpo: str, antes: str = "", programa: str = BD) -> str:
        app = self.fuente("bd.py", programa)
        prueba = self.fuente("test_bd.py", PRUEBA.format(antes=antes, cuerpo=cuerpo))
        inf = Informe()
        verificacion.tests_python(self.raiz, [app, prueba], sys.executable, inf)
        self.assertFalse(any("fallan" in e for e in inf.errores), inf.errores)
        return "\n".join(e for e in inf.errores if AVISO in e)

    def test_reescribir_los_datos_se_avisa_y_los_de_verdad_no_cambian(self):
        datos = self.fuente("data/biblioteca.json", json.dumps(REAL))
        hora = datos.stat().st_mtime
        error = self.errores(GUARDA)
        self.assertIn("data/biblioteca.json: lo reescriben", error)
        self.assertNotIn("ya tenía", error)
        self.assertEqual((json.loads(datos.read_text(encoding="utf-8")), datos.stat().st_mtime), (REAL, hora))

    def test_dejar_lo_mismo_que_ya_habia_tambien_cuenta(self):
        self.fuente("data/biblioteca.json", json.dumps(DE_MENTIRA))  # lo dejó una ejecución anterior de las pruebas
        error = self.errores(GUARDA)
        self.assertIn("data/biblioteca.json: lo vuelven a escribir", error)
        self.assertIn("ya tenía «", error)

    def test_crear_el_archivo_con_datos_de_mentira(self):
        self.assertIn("data/biblioteca.json: lo crean", self.errores(GUARDA))
        self.assertFalse((self.raiz / "data").exists())

    def test_borrar_los_datos(self):
        datos = self.fuente("data/biblioteca.json", json.dumps(REAL))
        self.assertIn("data/biblioteca.json: lo borran", self.errores("bd.ARCHIVO.unlink()"))
        self.assertTrue(datos.is_file())

    def test_un_archivo_nombrado_en_el_codigo_fuera_de_una_carpeta_de_datos(self):
        self.fuente("notas.json", "[]")
        programa = 'from pathlib import Path\n\nARCHIVO = Path("notas.json")\n'
        self.assertIn("notas.json: lo reescriben", self.errores('bd.ARCHIVO.write_text("[1]")', programa=programa))

    def test_apuntar_las_pruebas_a_un_archivo_aparte_no_se_avisa(self):
        self.fuente("data/biblioteca.json", json.dumps(REAL))
        antes = "import tempfile\nfrom pathlib import Path"
        cuerpo = 'bd.ARCHIVO = Path(tempfile.mkdtemp()) / "b.json"\n        ' + GUARDA
        self.assertEqual(self.errores(cuerpo, antes), "")

    def test_leer_los_datos_no_se_avisa(self):
        self.fuente("data/biblioteca.json", json.dumps(REAL))
        self.assertEqual(self.errores("self.assertTrue(bd.ARCHIVO.read_text())"), "")

    def test_guardar_igual_lo_que_habia_sin_datos_de_prueba_no_se_avisa(self):
        self.fuente("data/biblioteca.json", json.dumps(REAL))  # un programa que al arrancar lee y vuelve a guardar
        self.assertEqual(self.errores("bd.guardar(__import__('json').loads(bd.ARCHIVO.read_text()))"), "")

    def test_un_archivo_de_salida_que_el_programa_no_nombra_no_se_avisa(self):
        cuerpo = 'open("salida.txt", "w").write("El Quijote"); open("registro.log", "w").write("x")'
        self.assertEqual(self.errores(cuerpo), "")


if __name__ == "__main__":
    unittest.main()
