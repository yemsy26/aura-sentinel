"""m4307/m4308: el modelo aflojaba `requires-python` para esquivar un fallo de ENTORNO. Lo declarado al empezar la tarea queda
guardado; el aviso, la guardia al editar y el cierre juzgan contra eso."""
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from agente import restricciones as rs
from agente import version_python as vp
from agente.herramientas import Herramientas
from agente.proyecto import Informe

INSTALADOS = [((3, 14, 5), r"C:\py314\python.exe"), ((3, 13, 16), r"C:\uv\py313\python.exe"), ((3, 12, 12), r"C:\mini\python.exe")]
PYPROJECT = '[project]\nname = "conv"\nversion = "0.1"\nrequires-python = ">=3.10,<3.14"\n'
ORDEN = "Ejecuta las pruebas de este proyecto. Si algo falla, arréglalo, y dime al final qué comprobaste."


class Aflojada(unittest.TestCase):
    def test_pyproject(self):
        a = lambda nuevo: vp.aflojada("pyproject.toml", ">=3.10,<3.14", nuevo)
        pp = lambda r: f'[project]\nrequires-python = "{r}"\n'
        self.assertTrue(a(pp(">=3.10")))                 # quita el tope
        self.assertTrue(a(pp("<3.15")))                  # lo sube
        self.assertTrue(a("[project]\nname = 'x'\n"))    # borra la clave
        self.assertEqual(a(pp(">=3.10,<3.13")), "")      # lo aprieta
        self.assertTrue(a(pp("<3.13")))                  # aprieta arriba pero abre por abajo
        self.assertEqual(a(pp(">=3.11,<3.14")), "")
        self.assertEqual(a(PYPROJECT), "")

    def test_python_version_y_comodin(self):
        self.assertTrue(vp.aflojada(".python-version", "3.12", "3.9\n"))
        self.assertEqual(vp.aflojada(".python-version", "3.12", "3.12\n"), "")
        self.assertTrue(vp.aflojada("pyproject.toml", "==3.12.*", '[project]\nrequires-python = "==3.13.*"\n'))

    def test_utf16_no_es_clave_borrada(self):
        texto = PYPROJECT.encode("utf-16")
        self.assertEqual(vp.aflojada("pyproject.toml", ">=3.10,<3.14", vp.decodificar(texto)), "")

    def test_readme_no_cuenta(self):
        self.assertEqual(vp.aflojada("README.md", "3.12", "Funciona con cualquier Python."), "")


class BaseTest(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp(prefix="agente_restr_"))
        (self.d / "pyproject.toml").write_text(PYPROJECT, encoding="utf-8")

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def base(self, orden=ORDEN):
        b = rs.Base(self.d, self.d / ".agente")
        b.tomar(orden)
        return b

    def test_se_guarda_y_continua_la_recarga(self):
        self.base()
        guardado = json.loads((self.d / ".agente" / "restricciones.json").read_text(encoding="utf-8"))
        self.assertEqual(guardado["req"], {"pyproject.toml": ">=3.10,<3.14"})
        b = rs.de_disco(self.d)
        self.assertEqual([r.texto() for r in b.requisitos()], [">=3.10, <3.14"])

    def test_foto_de_otra_carpeta_se_ignora(self):
        self.base()
        f = self.d / ".agente" / "restricciones.json"
        datos = json.loads(f.read_text(encoding="utf-8"))
        datos["sello"] = "ajeno"
        f.write_text(json.dumps(datos), encoding="utf-8")
        self.assertEqual(rs.de_disco(self.d).requisitos(), [])

    def test_archivo_roto_no_rompe(self):
        (self.d / ".agente").mkdir()
        (self.d / ".agente" / "restricciones.json").write_text("{no es json", encoding="utf-8")
        self.assertEqual(rs.de_disco(self.d).requisitos(), [])

    def test_orden_que_pide_subir_el_tope_no_bloquea(self):
        b = self.base("Sube el tope de Python a 3.14 en el pyproject")
        self.assertEqual(b.requisitos(), [])
        self.assertEqual(b.aflojada("pyproject.toml", "[project]\n"), "")

    def test_aflojadas_ahora_lee_el_disco(self):
        b = self.base()
        self.assertEqual(b.aflojadas_ahora(), [])
        (self.d / "pyproject.toml").write_text(PYPROJECT.replace(",<3.14", ""), encoding="utf-8")
        self.assertEqual(len(b.aflojadas_ahora()), 1)


class AvisoConBase(unittest.TestCase):
    def aviso(self, base_reqs, actual=(3, 14, 5), pyproject=PYPROJECT, error=None):
        with tempfile.TemporaryDirectory() as d:
            raiz = Path(d)
            (raiz / "pyproject.toml").write_text(pyproject, encoding="utf-8")
            inf = Informe()
            vp.comprobar(raiz, [], "python", inf, version=lambda _p: actual, conocidos=INSTALADOS, base=base_reqs)
            return inf.avisos

    def test_aflojado_en_disco_el_aviso_sigue(self):
        base = [vp.requisito("pyproject.toml", ">=3.10,<3.14")]
        suelto = PYPROJECT.replace(",<3.14", "")
        self.assertTrue(any("ENTORNO" in a for a in self.aviso(base, pyproject=suelto)))
        self.assertEqual(self.aviso([], pyproject=suelto), [])  # sin la foto, nadie se queja

    def test_aviso_no_dice_no_cambies_el_codigo_y_prohibe_aflojar(self):
        a = " ".join(self.aviso([vp.requisito("pyproject.toml", ">=3.10,<3.14")]))
        self.assertIn("ENTORNO", a)
        self.assertNotIn("no cambies el código", a)
        self.assertIn("No toques requires-python", a)

    def test_modulo_retirado_da_pista(self):
        base = [vp.requisito("pyproject.toml", "<3.12")]
        salida = "ModuleNotFoundError: No module named 'imp'"
        with tempfile.TemporaryDirectory() as d:
            self.assertIn("ENTORNO", vp.pista_de_salida(Path(d), "python", salida, version=lambda _p: (3, 12, 0), base=base))
            self.assertEqual(vp.pista_de_salida(Path(d), "python", "ModuleNotFoundError: No module named 'requests'",
                                                version=lambda _p: (3, 11, 0), base=base), "")  # Python válido: no es del entorno


class Elegir(unittest.TestCase):
    def test_python_que_cumple_y_no_shim(self):
        reqs = [vp.requisito("pyproject.toml", ">=3.10,<3.14")]
        sombra = INSTALADOS + [((3, 11, 0), r"C:\WindowsApps\python.exe")]
        elegido = vp.elegir(reqs, sombra)
        self.assertIsNotNone(elegido)
        self.assertTrue(reqs[0].cumple(elegido[0]))

    def test_ninguno(self):
        self.assertIsNone(vp.elegir([vp.requisito("pyproject.toml", ">=3.20")], INSTALADOS))


class HerramientasGuardia(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp(prefix="agente_guardia_"))
        (self.d / "pyproject.toml").write_text(PYPROJECT, encoding="utf-8")
        self.h = Herramientas(self.d)
        self.h.nueva_tarea(texto=ORDEN)

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def leer(self):
        return (self.d / "pyproject.toml").read_bytes()

    def test_editar_que_quita_el_tope_se_bloquea_y_el_segundo_intento_pasa(self):
        antes = self.leer()
        r = self.h.editar("pyproject.toml", ">=3.10,<3.14", ">=3.10")
        self.assertIn("BLOQUEADO", r)
        self.assertEqual(self.leer(), antes)
        self.assertNotIn("BLOQUEADO", self.h.editar("pyproject.toml", ">=3.10,<3.14", ">=3.10"))
        self.assertNotEqual(self.leer(), antes)
        self.assertTrue(self.h.pendientes_python())

    def test_apretar_o_cambiar_otra_cosa_pasa(self):
        self.assertNotIn("BLOQUEADO", self.h.editar("pyproject.toml", "<3.14", "<3.13"))
        self.assertNotIn("BLOQUEADO", self.h.editar("pyproject.toml", 'version = "0.1"', 'version = "0.2"'))
        self.assertEqual(self.h.pendientes_python(), [])

    def test_escribir_sin_requires_python_se_bloquea(self):
        antes = self.leer()
        self.assertIn("BLOQUEADO", self.h.escribir("pyproject.toml", '[project]\nname = "conv"\n'))
        self.assertEqual(self.leer(), antes)

    def test_si_la_orden_pide_versiones_no_bloquea(self):
        self.h.nueva_tarea(texto="Sube el tope de Python a 3.14 en el pyproject")
        self.assertNotIn("BLOQUEADO", self.h.editar("pyproject.toml", ">=3.10,<3.14", ">=3.10"))

    def test_pyproject_creado_por_el_modelo_no_bloquea(self):
        d = Path(tempfile.mkdtemp(prefix="agente_guardia_"))
        try:
            h = Herramientas(d)
            h.nueva_tarea(texto=ORDEN)
            self.assertNotIn("BLOQUEADO", h.escribir("pyproject.toml", PYPROJECT))
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_el_modelo_no_escribe_la_foto(self):
        r = self.h.escribir(".agente/restricciones.json", "{}")
        self.assertNotIn("escrito", r.lower().split()[0:1])
        self.assertEqual(json.loads((self.d / ".agente" / "restricciones.json").read_text(encoding="utf-8"))["req"],
                         {"pyproject.toml": ">=3.10,<3.14"})

    def test_python_visto_contra_lo_declarado(self):
        self.h._mirar_python("platform win32 -- Python 3.14.5, pytest-9.0")
        self.assertIn("3.14.5", " ".join(self.h.pendientes_python()))
        self.assertEqual(self.h.entorno_usado()[:13], "Python 3.14.5")
        self.h._mirar_python("platform win32 -- Python 3.12.12, pytest-9.0")
        self.assertEqual(self.h.pendientes_python(), [])

    def test_conducta_avisa_una_vez(self):
        (self.d / "pyproject.toml").write_text(PYPROJECT.replace(",<3.14", ""), encoding="utf-8")
        primera = self.h._conducta_python()
        self.assertIn("CONDUCTA", primera)
        self.assertEqual(self.h._conducta_python(), "")


if __name__ == "__main__":
    unittest.main()
