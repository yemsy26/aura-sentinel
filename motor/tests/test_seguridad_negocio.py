"""Dos fallos de la entrega de un negocio que funcionaba (la prueba del usuario con la 4.13.4) que verificar no veía:
- test.py borraba instance/negocio.db, la base real de la app: quien pulsa test.bat pierde todos sus datos;
- /register abierto a cualquiera en un sistema con roles: cualquiera se crea una cuenta y ve lo de dentro."""
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agente.proyecto import Informe, archivos
from agente.seguridad import pruebas_borran_la_base, seguridad_web
from agente.verificacion import informe_proyecto

MODELS = '''import os
DB_PATH = os.path.join(os.path.dirname(__file__), "instance", "negocio.db")
def init_db():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
'''
TEST_REAL = '''import os, unittest
from models import init_db
class T(unittest.TestCase):
    def setUp(self):
        db_path = os.path.join(os.path.dirname(__file__), "instance", "negocio.db")
        if os.path.exists(db_path):
            os.remove(db_path)
        init_db()
    def test_algo(self):
        self.assertTrue(True)
'''
TEST_MIXTO = '''import tempfile, unittest
from pathlib import Path
from models import init_db
class T(unittest.TestCase):
    def test_con_base_propia(self):
        carpeta = tempfile.mkdtemp()
        self.assertTrue(carpeta)
    def test_cli(self):
        db_real = Path(__file__).parent / "instance" / "negocio.db"
        if db_real.exists():
            db_real.unlink()
'''
TEST_TEMP = '''import os, tempfile, unittest
class T(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.db = os.path.join(self.dir, "negocio.db")
    def tearDown(self):
        if os.path.exists(self.db):
            os.remove(self.db)
    def test_algo(self):
        self.assertTrue(True)
'''
TEST_AJENA = TEST_REAL.replace('"negocio.db"', '"test_negocio.db"')
TEST_CHDIR = '''import os, tempfile, unittest
class T(unittest.TestCase):
    def setUp(self):
        os.chdir(tempfile.mkdtemp())
        if os.path.exists("negocio.db"):
            os.remove("negocio.db")
    def test_algo(self):
        self.assertTrue(True)
'''
TEST_CSV = '''import os, unittest
class T(unittest.TestCase):
    def tearDown(self):
        os.remove(os.path.join(os.path.dirname(__file__), "salida.csv"))
    def test_algo(self):
        self.assertTrue(True)
'''

# La biblioteca de la 4.13.71: la ruta está en la app y las pruebas la importan.
MODELO_RUTA = '''from pathlib import Path
DB_PATH = Path(__file__).parent / "biblioteca.db"
'''
MODELO_JSON = '''from pathlib import Path
ARCHIVO_DATOS = Path("datos_biblioteca.json")
'''
MODELO_CAMBIABLE = MODELO_RUTA + '''def usar(ruta):
    global DB_PATH
    DB_PATH = ruta
'''
TEST_IMPORTADA = '''import pytest
from modelo import (
    DB_PATH,
)
@pytest.fixture(autouse=True)
def limpiar_db():
    if DB_PATH.exists():
        DB_PATH.unlink()
    yield
'''
# Formas de usar otra base: ninguna borra la de la aplicación.
TESTS_QUE_NO_BORRAN = (
    'import modelo\ndef test_a(monkeypatch, tmp_path):\n    monkeypatch.setattr(modelo, "DB_PATH", tmp_path / "biblioteca.db")\n'
    '    modelo.DB_PATH.unlink()\n',
    'import modelo\nmodelo.DB_PATH = base_nueva()\ndef test_a():\n    modelo.DB_PATH.unlink()\n',
    'import os, modelo\nfrom unittest.mock import patch\ndef test_a():\n    with patch("modelo.DB_PATH", "x"):\n'
    '        os.remove(modelo.DB_PATH)\n',
    'import modelo\nmodelo.DB_PATH = "prueba.db"\nfrom modelo import DB_PATH\ndef test_a():\n    DB_PATH.unlink()\n',
    'import os, unittest, modelo\nclass T(unittest.TestCase):\n    def setUp(self):\n        self.antes = modelo.DB_PATH\n'
    '        modelo.DB_PATH = "prueba.db"\n    def tearDown(self):\n        os.remove(modelo.DB_PATH)\n'
    '        modelo.DB_PATH = self.antes\n',
    'def test_a(tmp_path):\n    db = tmp_path / "biblioteca.db"\n    db.unlink()\n',
    'import os\ndef test_a(tmpdir):\n    os.remove(str(tmpdir.join("biblioteca.db")))\n',
    # tempfile guardado en una variable o abierto con «with»
    'import os, tempfile, unittest\nclass T(unittest.TestCase):\n    def setUp(self):\n'
    '        self.tmp = tempfile.TemporaryDirectory()\n        self.db = os.path.join(self.tmp.name, "biblioteca.db")\n'
    '    def tearDown(self):\n        os.remove(self.db)\n',
    'import tempfile\nfrom pathlib import Path\ndef test_a():\n    t = tempfile.TemporaryDirectory()\n'
    '    d = Path(t.name).resolve()\n    (d / "sub" / "biblioteca.db").unlink()\n',
    'import os, tempfile\ndef test_a():\n    with tempfile.TemporaryDirectory() as d:\n'
    '        os.remove(os.path.join(d, "biblioteca.db"))\n',
)

REGISTRO = '''from flask import Flask, request, render_template
from werkzeug.security import generate_password_hash
app = Flask(__name__)

def rol_de(u):
    return u.rol  # el sistema tiene roles

@app.route("/register", methods=["GET", "POST"])
__DECORADOR__
def register():
    if request.method == "POST":
        __CUERPO__
    return render_template("register.html")
'''
CREA = 'h = generate_password_hash(request.form["password"])'
CREA_GUARDADO = 'if current_user.is_authenticated and current_user.rol == "admin":\n            h = generate_password_hash(request.form["password"])'


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="test_segneg_"))
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)

    def proyecto(self, **archivos_: str) -> list[Path]:
        for nombre, texto in archivos_.items():
            (self.dir / f"{nombre}.py").parent.mkdir(parents=True, exist_ok=True)
            (self.dir / f"{nombre}.py").write_text(texto, encoding="utf-8")
        return archivos(self.dir, ".py")


class TestsBorranLaBase(Base):
    def errores(self, **py: str) -> list[str]:
        inf = Informe()
        pruebas_borran_la_base(self.dir, self.proyecto(**py), inf)
        return inf.errores

    def test_el_setup_que_borra_la_base_real(self):
        [e] = self.errores(models=MODELS, test_app=TEST_REAL)
        self.assertIn("test_app.py:7 borra negocio.db", e)
        self.assertIn("pierde todo lo que haya guardado", e)

    def test_aunque_el_archivo_use_tempfile_en_otras_pruebas(self):
        # prueba_aura_4111_cli1: una prueba de CLI «limpia la DB real» en un archivo que en otras usa bases temporales.
        [e] = self.errores(models=MODELS, test_app=TEST_MIXTO)
        self.assertIn("borra negocio.db", e)

    def test_con_una_base_temporal_no_se_marca(self):
        self.assertEqual(self.errores(models=MODELS, test_app=TEST_TEMP), [])

    def test_si_borra_otra_base_que_la_app_no_usa_no_se_marca(self):
        self.assertEqual(self.errores(models=MODELS, test_app=TEST_AJENA), [])

    def test_si_cambia_de_carpeta_y_borra_un_nombre_suelto_no_se_marca(self):
        self.assertEqual(self.errores(models=MODELS, test_app=TEST_CHDIR), [])

    def test_borrar_un_csv_no_es_borrar_la_base(self):
        self.assertEqual(self.errores(models=MODELS, test_app=TEST_CSV), [])

    def test_la_ruta_que_la_prueba_importa_de_la_app(self):
        [e] = self.errores(modelo=MODELO_RUTA, test_biblioteca=TEST_IMPORTADA)
        self.assertIn("test_biblioteca.py:8 borra biblioteca.db", e)

    def test_por_el_modulo_o_con_otro_nombre(self):
        for prueba in ("import os\nimport modelo as m\ndef test_a():\n    os.remove(m.DB_PATH)\n",
                       "from modelo import DB_PATH as RUTA\ndef test_a():\n    RUTA.unlink()\n",
                       "from modelo import *\ndef test_a():\n    DB_PATH.unlink()\n"):
            with self.subTest(prueba=prueba):
                self.assertEqual(len(self.errores(modelo=MODELO_RUTA, test_a=prueba)), 1)

    def test_desde_un_paquete_y_en_conftest(self):
        for prueba in (TEST_IMPORTADA.replace("from modelo", "from app.db"),
                       "from app import db\ndef test_a():\n    db.DB_PATH.unlink()\n",
                       "import app.db\ndef test_a():\n    app.db.DB_PATH.unlink()\n",
                       "from ..app.db import DB_PATH\ndef test_a():\n    DB_PATH.unlink()\n"):
            with self.subTest(prueba=prueba):
                self.assertEqual(len(self.errores(**{"app/db": MODELO_RUTA, "tests/conftest": prueba})), 1)

    def test_la_ruta_que_la_app_trae_de_otro_modulo_o_con_tipo(self):
        tipada = MODELO_RUTA.replace("DB_PATH =", "DB_PATH: Path =")
        [e] = self.errores(config=tipada, modelo="from config import DB_PATH\n", test_biblioteca=TEST_IMPORTADA)
        self.assertIn("borra biblioteca.db", e)

    def test_con_la_ruta_de_os_path_join(self):
        prueba = "import os\nfrom models import DB_PATH\ndef test_a():\n    os.remove(DB_PATH)\n"
        [e] = self.errores(models=MODELS, test_app=prueba)
        self.assertIn("borra negocio.db", e)

    def test_si_la_prueba_cambia_la_ruta_no_se_marca(self):
        for prueba in TESTS_QUE_NO_BORRAN:
            with self.subTest(prueba=prueba):
                self.assertEqual(self.errores(modelo=MODELO_RUTA, test_a=prueba), [])

    def test_la_app_que_cambia_su_ruta_en_una_funcion(self):
        por_modulo = 'import modelo\nmodelo.usar("x")\ndef test_a():\n    modelo.DB_PATH.unlink()\n'
        self.assertEqual(self.errores(modelo=MODELO_CAMBIABLE, test_a=por_modulo), [])
        self.assertEqual(len(self.errores(modelo=MODELO_CAMBIABLE, test_a=TEST_IMPORTADA)), 1)

    def test_los_datos_guardados_en_json(self):
        # La misma biblioteca con la 4.13.72: guardó en .json y sus pruebas lo borraban sin que nada avisara.
        modelo = MODELO_JSON
        prueba = TEST_IMPORTADA.replace("DB_PATH", "ARCHIVO_DATOS").replace("modelo", "biblioteca")
        [e] = self.errores(biblioteca=modelo, test_biblioteca=prueba)
        self.assertIn("test_biblioteca.py:8 borra datos_biblioteca.json", e)
        self.assertIn("pierde todo lo que haya guardado", e)
        self.assertNotIn("base de datos", e)

    def test_otros_archivos_de_datos(self):
        for nombre in ("datos.csv", "tareas.txt", "socios.pkl", "inventario.xlsx", "libros.yaml"):
            with self.subTest(nombre=nombre):
                prueba = f'import os\ndef test_a():\n    os.remove("{nombre}")\n'
                [e] = self.errores(modelo=f'ARCHIVO = "data/{nombre}"\n', test_a=prueba)
                self.assertIn(f"borra {nombre}", e)

    def test_el_archivo_propio_de_la_prueba_no_se_marca(self):
        prueba = 'import os\ndef test_a():\n    os.remove("prueba_datos.json")\n    os.remove("app.log")\n'
        self.assertEqual(self.errores(biblioteca=MODELO_JSON + 'LOG = "app.log"\n', test_a=prueba), [])

    def test_con_json_y_otra_ruta_no_se_marca(self):
        modelo = MODELO_RUTA.replace("biblioteca.db", "datos.json")
        for prueba in TESTS_QUE_NO_BORRAN:
            prueba = prueba.replace("biblioteca.db", "datos.json").replace("prueba.db", "prueba.json")
            with self.subTest(prueba=prueba):
                self.assertEqual(self.errores(modelo=modelo, test_a=prueba), [])

    def test_en_una_carpeta_temporal_con_chdir_no_se_marca(self):
        # La ruta de la app es relativa: entrar en una carpeta temporal es la forma natural de no tocar la real.
        aparta = ("import pytest\n@pytest.fixture(autouse=True)\n"
                  "def aparte(tmp_path, monkeypatch):\n    monkeypatch.chdir(tmp_path)\n")
        borra = 'import biblioteca\ndef test_a():\n    biblioteca.ARCHIVO_DATOS.unlink()\n'
        self.assertEqual(self.errores(biblioteca=MODELO_JSON, test_a=aparta + borra), [])
        self.assertEqual(self.errores(biblioteca=MODELO_JSON, test_a=borra, **{"conftest": aparta}), [])

    def test_lo_que_llega_de_un_fixture_no_se_marca(self):
        prueba = ('import os\ndef test_a(carpeta):\n    archivo = carpeta / "datos_biblioteca.json"\n    archivo.unlink()\n'
                  'def test_b(carpeta):\n    os.remove(os.path.join(carpeta, "datos_biblioteca.json"))\n')
        self.assertEqual(self.errores(biblioteca=MODELO_JSON, test_a=prueba), [])

    def test_cambiar_a_la_carpeta_del_proyecto_no_aparta_nada(self):
        prueba = ('import os\nos.chdir(os.path.dirname(__file__))\n'
                  'def test_a():\n    os.remove("datos_biblioteca.json")\n')
        [e] = self.errores(biblioteca=MODELO_JSON, test_a=prueba)
        self.assertIn("borra datos_biblioteca.json", e)

    def test_sin_tests_no_hay_nada(self):
        self.assertEqual(self.errores(models=MODELS), [])

    def test_va_en_el_informe_de_verificar(self):
        self.proyecto(models=MODELS, test_app=TEST_REAL)
        inf = informe_proyecto(self.dir, sys.executable, segundos=2)
        self.assertTrue(any("borra negocio.db" in e for e in inf.errores), inf.errores)


class RegistroAbierto(Base):
    def avisos(self, decorador: str = "", cuerpo: str = CREA, **otros: str) -> list[str]:
        fuente = REGISTRO.replace("__DECORADOR__", decorador).replace("__CUERPO__", cuerpo)
        inf = Informe()
        seguridad_web(self.dir, self.proyecto(app=fuente, **otros), inf)
        return inf.avisos

    def test_registro_abierto_en_un_sistema_con_roles(self):
        [a] = self.avisos()
        self.assertIn("app.py:", a)
        self.assertIn("/register deja que cualquiera se cree una cuenta sin entrar", a)

    def test_va_en_el_informe_de_verificar(self):
        fuente = REGISTRO.replace("__DECORADOR__", "").replace("__CUERPO__", CREA)
        self.proyecto(app=fuente)
        inf = informe_proyecto(self.dir, sys.executable, segundos=2)
        self.assertTrue(any("cualquiera se cree una cuenta" in a for a in inf.avisos), inf.avisos)

    def test_con_un_decorador_de_rol_no_se_avisa(self):
        self.assertEqual(self.avisos(decorador="@requerir_admin"), [])

    def test_si_crear_la_cuenta_va_dentro_de_un_if_de_admin_no_se_avisa(self):
        self.assertEqual(self.avisos(cuerpo=CREA_GUARDADO), [])

    def test_sin_roles_no_se_avisa(self):
        fuente = REGISTRO.replace("__DECORADOR__", "").replace("__CUERPO__", CREA).replace("u.rol", "u.nombre").replace("roles", "nombres")
        inf = Informe()
        seguridad_web(self.dir, self.proyecto(app=fuente), inf)
        self.assertEqual(inf.avisos, [])

    def test_otra_ruta_no_se_confunde(self):
        fuente = REGISTRO.replace("/register", "/ventas").replace("__DECORADOR__", "").replace("__CUERPO__", CREA)
        inf = Informe()
        seguridad_web(self.dir, self.proyecto(app=fuente), inf)
        self.assertEqual(inf.avisos, [])


if __name__ == "__main__":
    unittest.main()
