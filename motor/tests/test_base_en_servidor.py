"""Con los datos en un servidor (MySQL, Postgres) no hay copia que devuelva lo que la prueba guarde o borre, y arrancar la app
ya puede escribir: verificar no ejecuta nada del proyecto. Las apps que aquí se ejecutan usan sqlite de verdad y solo leen
DATABASE_URL: nunca se abre un servidor."""
import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agente import ecosistemas, verificacion
from agente.base_en_servidor import detectar
from agente.proteccion import entorno_protegido

PY_FLASK = os.environ.get("AURA_PRUEBA_PY_FLASK") or (sys.executable if importlib.util.find_spec("flask") else None)
NEGOCIO = Path(__file__).resolve().parents[1] / "agente" / "bases" / "negocio"
URL = "postgresql://ana:ClaveSecreta9@127.0.0.1:1/negocio"
EN_SERVIDOR = {"DATABASE_URL": URL}

# Las formas corrientes de poner sqlite: ninguna puede dejar la app sin probar
CABECERA = ('import os\nfrom flask import Flask\nfrom flask_sqlalchemy import SQLAlchemy\nfrom sqlalchemy import create_engine\n'
            'BASE = os.path.dirname(os.path.abspath(__file__))\nruta = os.path.join(BASE, "datos.db")\napp = Flask(__name__)\n')
SQLITE = [
    'e = create_engine("sqlite:///" + os.path.join(BASE, "datos.db"))',
    'e = create_engine(f"sqlite:///{ruta}")',
    'e = create_engine("sqlite:///{}".format(ruta))',
    'e = create_engine(os.environ.get("DATABASE_URL") or f"sqlite:///{ruta}")',
    'URL = os.environ.get("DATABASE_URL") or "sqlite:///" + ruta\ne = create_engine(URL)',
    ('class Config:\n    SQLALCHEMY_DATABASE_URI = os.environ.get("DATABASE_URL") or f"sqlite:///{ruta}"\n'
     'app.config.from_object(Config)\ndb = SQLAlchemy(app)'),
    'class Config:\n    RUTA = "sqlite:///" + ruta\n    SQLALCHEMY_DATABASE_URI = RUTA\napp.config.from_object(Config)',
    'app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///" + os.path.join(BASE, "datos.db")',
    'app.config["SQLALCHEMY_DATABASE_URI"] = os.environ.get("DATABASE_URL") or f"sqlite:///{ruta}"',
    'URL = "sqlite:///{}".format(ruta)\napp.config.update(SQLALCHEMY_DATABASE_URI=URL)',
    'app.config.update({"SQLALCHEMY_DATABASE_URI": f"sqlite:///{ruta}"})',
    'DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ruta}}',
    ('from decouple import config\nDATABASES = {"default": {"ENGINE": config("DB_ENGINE", default="django.db.backends.sqlite3"),\n'
     '                         "NAME": config("DB_NAME", default=ruta)}}'),
]

WEB = '''import os
import sqlite3
from flask import Flask, redirect, request, session

URL = os.environ.get("DATABASE_URL", "sqlite:///datos.db")
app = Flask(__name__)
app.secret_key = "x"
db = sqlite3.connect("datos.db", check_same_thread=False)
db.execute("CREATE TABLE IF NOT EXISTS clientes (id INTEGER PRIMARY KEY, nombre TEXT)")


@app.before_request
def anotar():
    with open(REGISTRO, "a", encoding="utf-8") as f:
        f.write(request.method + " " + request.path + "\\n")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST" and request.form.get("usuario") == "admin" and request.form.get("clave") == "admin123":
        session["u"] = "admin"
        return redirect("/")
    return ('<form method="post" action="/login"><input name="usuario"><input type="password" name="clave">'
            '<button>Entrar</button></form>')


@app.route("/")
def inicio():
    if "u" not in session:
        return redirect("/login")
    return ('<a href="/clientes/1/editar">Editar</a> <a href="/clientes/1/eliminar">Eliminar</a>'
            '<form method="post" action="/clientes/nuevo"><input name="nombre"><button>Guardar</button></form>'
            '<form method="post" action="/clientes/1/quitar"><button>Quitar</button></form>')


@app.route("/clientes/<int:i>/editar", methods=["GET", "POST"])
def editar(i):
    if request.method == "POST":
        return redirect("/")
    return '<form method="post"><textarea name="nombre">Ana</textarea><button>Guardar</button></form>'


@app.route("/clientes/<int:i>/eliminar")
def eliminar(i):
    return redirect("/")


@app.route("/clientes/<int:i>/quitar", methods=["POST"])
@app.route("/clientes/nuevo", methods=["POST"])
def cambiar(i=0):
    return redirect("/")


app.run(port=int(os.environ.get("PORT", 5000)))
'''


class Puerta(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="agente_servidor_"))
        self.addCleanup(shutil.rmtree, self.dir, True)

    def mirar(self, entorno=None, rutas=None, **archivos):
        for viejo in self.dir.iterdir():
            shutil.rmtree(viejo) if viejo.is_dir() else viejo.unlink()
        sueltos = {n.replace("_punto_", "."): t for n, t in archivos.items()}
        for nombre, texto in {**sueltos, **(rutas or {})}.items():
            (self.dir / nombre).parent.mkdir(parents=True, exist_ok=True)
            (self.dir / nombre).write_text(texto, encoding="utf-8")
        return detectar(self.dir, entorno or {})

    def son_servidor(self, *motivos):
        for n, motivo in enumerate(motivos):
            with self.subTest(n):
                self.assertTrue(motivo)
                self.assertNotIn("ClaveSecreta9", motivo)

    def test_sqlite_de_respaldo_sin_variable_no_es_servidor(self):
        app = ('import os, sqlite3\nurl = os.environ.get("DATABASE_URL", "sqlite:///x.db")\n'
               'url = url.replace("postgres://", "postgresql://")\n')
        self.assertIsNone(self.mirar(app_punto_py=app))
        self.assertIsNone(self.mirar({"DATABASE_URL": "sqlite:///otra.db"}, app_punto_py=app))
        # El controlador se importa en una rama que con este entorno no corre
        rama = ('import os, sqlite3\nurl = os.environ.get("DATABASE_URL")\nif url:\n    import psycopg2\n'
                '    c = psycopg2.connect(url)\nelse:\n    c = sqlite3.connect("x.db")\n')
        self.assertIsNone(self.mirar(app_punto_py=rama))
        self.assertTrue(self.mirar(EN_SERVIDOR, app_punto_py=rama))

    def test_las_formas_corrientes_de_poner_sqlite(self):
        for codigo in SQLITE:
            with self.subTest(codigo):
                app = CABECERA + codigo + "\n"
                self.assertIsNone(self.mirar(app_punto_py=app))
                self.assertIsNone(self.mirar({"DATABASE_URL": "sqlite:///otra.db"}, app_punto_py=app))

    def test_lo_que_sobra_en_un_env_no_es_un_servidor(self):
        app = 'import os, sqlite3\nc = sqlite3.connect(os.environ.get("RUTA", "x.db"))\n'
        self.assertIsNone(self.mirar(app_punto_py=app, _punto_env="DB_HOST=localhost\nDB_PORT=5432\n"))
        self.assertIsNone(self.mirar(app_punto_py=app, _punto_env_punto_production=f"DATABASE_URL={URL}\n"))
        lee = 'import os, sqlite3\nfrom dotenv import load_dotenv\nload_dotenv()\nu = os.environ.get("DATABASE_URL", "sqlite:///x.db")\n'
        self.assertIsNone(self.mirar(app_punto_py=lee, _punto_env_punto_production=f"DATABASE_URL={URL}\n"))
        nombrado = lee.replace("load_dotenv()", 'load_dotenv(".env.production")')
        self.son_servidor(self.mirar(app_punto_py=nombrado, _punto_env_punto_production=f"DATABASE_URL={URL}\n"))

    def test_una_variable_sin_poner_vale_su_valor_por_defecto(self):
        self.son_servidor(self.mirar(app_punto_py='import os\nHOST = os.getenv("DB_HOST", "db.interna")\n'))
        # Con un sqlite al lado es el ajuste de un respaldo que no se usa
        app = ('import os\nDATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": "x.db",\n'
               '                         "HOST": os.environ.get("DB_HOST", "localhost")}}\n')
        self.assertIsNone(self.mirar(app_punto_py=app))
        # El valor por defecto puesto en una constante del código
        self.son_servidor(self.mirar(app_punto_py='import os\nDEFECTO = "db.interna"\nHOST = os.getenv("DB_HOST", DEFECTO)\n'))

    def test_un_valor_que_la_configuracion_puede_cambiar_no_poda_ramas(self):
        postgres = '{"motor": "postgres", "local": false}'
        importa = 'if {} == "postgres":\n    import psycopg2\nelse:\n    import sqlite3\n'
        clase = 'import json\nclass Config:\n    motor: str = "sqlite"\n'
        casos = [
            ("import json\nfrom dataclasses import dataclass\n\n\n@dataclass\nclass Config:\n    motor: str = \"sqlite\"\n\n\n"
             'cfg = Config(**json.load(open("config.json")))\n' + importa.format("cfg.motor")),
            'import json\nMOTOR = "sqlite"\ndatos = json.load(open("config.json"))\nMOTOR = datos.get("motor", MOTOR)\n'
            + importa.format("MOTOR"),
            clase + 'cfg = Config()\nfor k, v in json.load(open("config.json")).items():\n    setattr(cfg, k, v)\n'
            + importa.format("cfg.motor"),
            ('import json, sqlite3\nLOCAL = True\nLOCAL = json.load(open("config.json")).get("local", LOCAL)\n\n\ndef abrir():\n'
             '    if LOCAL:\n        return sqlite3.connect("x.db")\n    import psycopg2\n    return psycopg2.connect()\n'),
        ]
        for codigo in casos:
            with self.subTest(codigo):
                self.assertEqual(self.mirar(app_punto_py=codigo, config_punto_json=postgres), "app.py: usa psycopg2")
        # Lo que sale del entorno sigue decidiendo, también a través de una constante del módulo
        por_entorno = 'import os, sqlite3\nUSAR = os.environ.get("USAR_PG")\nif USAR:\n    import psycopg2\n'
        self.assertIsNone(self.mirar(app_punto_py=por_entorno))
        self.son_servidor(self.mirar({"USAR_PG": "1"}, app_punto_py=por_entorno))
        por_defecto = ('import os, sqlite3\nBASE = "sqlite:///x.db"\nurl = os.environ.get("DATABASE_URL", BASE)\n'
                       'if url.startswith("postgres"):\n    import psycopg2\n')
        self.assertIsNone(self.mirar(app_punto_py=por_defecto))

    def test_un_archivo_que_se_llama_como_un_controlador_no_lo_anula(self):
        mysql = 'import mysql.connector\nc = mysql.connector.connect(host="db.local")\n'
        self.son_servidor(
            self.mirar(rutas={"app.py": "from db import mysql\n", "db/__init__.py": "", "db/mysql.py": mysql}),
            self.mirar(rutas={"app.py": "from services import supabase\n",
                              "services/supabase.py": "from supabase import create_client\n"}))
        # El módulo del proyecto que Python sí encuentra antes que el instalado
        self.assertIsNone(self.mirar(rutas={"app.py": "import motor\n", "motor/__init__.py": "x = 1\n"}))
        self.assertIsNone(self.mirar(rutas={"app.py": "from motor import calculo\n", "motor/calculo.py": "x = 1\n"}))
        self.assertIsNone(self.mirar(rutas={"src/main.py": "import motor\n", "src/motor.py": "x = 1\n"}))

    def test_un_orm_que_no_importa_el_controlador(self):
        pool = 'from playhouse.pool import PooledPostgresqlDatabase\ndb = PooledPostgresqlDatabase(None, host="db.interna")\n'
        pony = 'from pony.orm import Database\ndb = Database()\ndb.bind(provider="postgres", host="db.interna", user="u")\n'
        tortoise = ('from tortoise import Tortoise\nCONFIG = {"connections": {"default": {"engine": "tortoise.backends.asyncpg",\n'
                    '          "credentials": {"host": "db.interna"}}}, "apps": {}}\n')
        url = ('import yaml\nCFG = yaml.safe_load(open("c.cfg_local"))\n'
               'URL = "{}://{}@{}/x".format(CFG["motor"], CFG["u"], CFG["h"])\n')
        self.son_servidor(
            self.mirar(app_punto_py=pool),
            self.mirar(app_punto_py=pony),
            self.mirar(app_punto_py=tortoise),
            self.mirar(app_punto_py="from flask_mongoengine import MongoEngine\ndb = MongoEngine()\n"),
            self.mirar(app_punto_py="import databases\n" + url + "db = databases.Database(URL)\n"),
            self.mirar(app_punto_py="from databases import Database\n" + url + "db = Database(URL)\n"))
        self.assertIsNone(self.mirar(app_punto_py=pony.replace('provider="postgres", host="db.interna", user="u"',
                                                               'provider="sqlite", filename="x.db"')))
        self.assertIsNone(self.mirar(app_punto_py='import databases\ndb = databases.Database("sqlite:///x.db")\n'))

    def test_una_url_sqlite_que_llega_por_un_parametro_o_un_json(self):
        crea = "from sqlalchemy import create_engine\n"
        funcion = crea + "def init_db(url):\n    return create_engine(url)\n\n\ninit_db({})\n"
        clase = (crea + "class Database:\n    def __init__(self, url: str):\n        self.motor = create_engine(url)\n\n\n"
                 'db = Database("sqlite:///tienda.db")\n')
        lee = ('import json\n' + crea + 'CFG = json.load(open("config.json"))\n'
               'e = create_engine(CFG.get("database_url", "sqlite:///tienda.db"))\n')
        sqlite = '{"database_url": "sqlite:///datos.db"}'
        self.assertIsNone(self.mirar(app_punto_py=funcion.format('"sqlite:///tienda.db"')))
        self.assertIsNone(self.mirar(app_punto_py=clase))
        self.assertIsNone(self.mirar(app_punto_py=lee, config_punto_json=sqlite))
        self.son_servidor(
            self.mirar(app_punto_py="import ajustes, sqlite3\n" + funcion.format("ajustes.URL")),
            # Una llamada con sqlite no tapa otra que no se ve
            self.mirar(app_punto_py="import ajustes\n" + funcion.format('"sqlite:///a.db"') + "init_db(ajustes.URL)\n"),
            self.mirar(app_punto_py=lee + 'CFG["database_url"] = input()\ne = create_engine(CFG["database_url"])\n',
                       config_punto_json=sqlite))

    def test_django_con_ajustes_separados_mira_el_que_carga(self):
        motor = 'DATABASES = {{"default": {{"ENGINE": "django.db.backends.{}", "NAME": "x"}}}}\n'
        arranca = 'import os\nos.environ.setdefault("DJANGO_SETTINGS_MODULE", "tienda.settings.{}")\n'
        rutas = {"manage.py": arranca.format("dev"), "tienda/__init__.py": "", "tienda/settings/__init__.py": "",
                 "tienda/settings/dev.py": motor.format("sqlite3"), "tienda/settings/production.py": motor.format("postgresql")}
        self.assertIsNone(self.mirar(rutas=rutas))
        self.son_servidor(
            self.mirar({"DJANGO_SETTINGS_MODULE": "tienda.settings.production"}, rutas=rutas),
            self.mirar(rutas={**rutas, "tienda/wsgi.py": arranca.format("production")}),
            self.mirar(rutas={**rutas, "arrancar.bat": "set DJANGO_SETTINGS_MODULE=tienda.settings.production\n"}),
            self.mirar(rutas={**rutas, "tienda/settings/dev.py": "from .production import *\n"}))

    def test_las_pruebas_del_proyecto_no_deciden(self):
        self.assertIsNone(self.mirar(app_punto_py="import sqlite3\n",
                                     test_app_punto_py='URL = "postgresql://u:c@db.local/x"\n'))

    def test_la_base_negocio_no_es_de_servidor(self):
        self.assertIsNone(detectar(NEGOCIO, {}))

    def test_la_url_de_un_json_de_configuracion_aunque_haya_un_sqlite(self):
        desde = ('import json\nfrom flask import Flask\napp = Flask(__name__)\n'
                 'app.config.from_file("config.json", load=json.load)\n')
        self.son_servidor(
            self.mirar(app_punto_py="import json, sqlite3\n", config_punto_json=f'{{"base": {{"url": "{URL}"}}}}'),
            self.mirar(app_punto_py=desde, migrar_punto_py="import sqlite3\n",
                       config_punto_json=f'{{"SQLALCHEMY_DATABASE_URI": "{URL}"}}'))

    def test_django_con_el_engine_en_el_env(self):
        ajustes = ('from decouple import config\nDATABASES = {"default": {"ENGINE": config("DB_ENGINE", '
                   'default="django.db.backends.sqlite3"), "NAME": config("DB_NAME", default="db.sqlite3")}}\n')
        self.assertIsNone(self.mirar(settings_punto_py=ajustes))
        self.son_servidor(self.mirar(settings_punto_py=ajustes,
                                     _punto_env="DB_ENGINE=django.db.backends.postgresql\nDB_NAME=negocio\n"))

    def test_un_controlador_importado_es_un_servidor_aunque_haya_sqlite(self):
        self.son_servidor(
            self.mirar(app_punto_py='import os, sqlite3, psycopg2\nabrir = psycopg2.connect\nc = abrir(os.environ.get("DSN"))\n'),
            self.mirar(app_punto_py='import sqlite3\nfrom psycopg2 import connect as abrir\nc = abrir(dbname="negocio")\n'),
            self.mirar(app_punto_py='import sqlite3, os, psycopg2\nif os.environ.get("DATABASE_URL"):\n'
                                    '    c = psycopg2.connect(os.environ["DATABASE_URL"])\n'
                                    'else:\n    c = sqlite3.connect("x.db")\n'))

    def test_un_destino_que_no_se_ve_es_un_servidor_aunque_haya_sqlite(self):
        self.son_servidor(
            self.mirar(app_punto_py="import sqlite3, ajustes\nfrom sqlalchemy import create_engine\n"
                                    "e = create_engine(ajustes.URL)\n"),
            self.mirar(app_punto_py='import sqlite3, ajustes\nDATABASES = {"default": {"ENGINE": ajustes.MOTOR, "NAME": "x"}}\n'))

    def test_lo_que_si_es_un_servidor_y_nunca_ensena_la_clave(self):
        self.son_servidor(
            self.mirar(EN_SERVIDOR, app_punto_py='import os, sqlite3\nurl = os.environ.get("DATABASE_URL", "sqlite:///x.db")\n'),
            self.mirar(app_punto_py="import os, sqlite3\n", _punto_env=f"DATABASE_URL={URL}\n"),
            self.mirar(app_punto_py='import mysql.connector\nc = mysql.connector.connect(host="db.local", user="u")\n'),
            self.mirar(app_punto_py='from sqlalchemy import create_engine\n'
                                    'e = create_engine("mysql+pymysql://ana:ClaveSecreta9@db.local/x")\n'))


    def test_un_conf_cuenta_y_las_carpetas_ocultas_no(self):
        carga = 'from flask import Flask\napp = Flask(__name__)\napp.config.from_pyfile("app.conf")\n'
        self.son_servidor(self.mirar(app_punto_py=carga, app_punto_conf=f'SQLALCHEMY_DATABASE_URI = "{URL}"\n'))
        self.assertIsNone(self.mirar(app_punto_py="import sqlite3\n", rutas={".circleci/config.yml": f"url: {URL}\n"}))


class Verificar(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="agente_servidor_"))
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.inf = verificacion.Informe()

    def escribir(self, nombre: str, texto: str) -> Path:
        (self.dir / nombre).write_text(texto, encoding="utf-8")
        return self.dir / nombre

    def comprobar_sin_correr(self):
        self.assertEqual(self.inf.errores, [])
        self.assertTrue(any("SIN PROBAR" in a and "No es un fallo del código" in a for a in self.inf.avisos), self.inf.avisos)
        self.assertTrue(self.inf.hechos.get("sin_probar_servidor"))
        self.assertNotIn("sin_probar", self.inf.hechos)  # eso manda al modelo a probarlo a mano

    def test_no_corre_un_programa_ni_una_ventana_que_guardan_en_un_servidor(self):
        for importado in ("sys", "tkinter"):
            with self.subTest(importado), mock.patch.dict(os.environ, EN_SERVIDOR):
                self.inf = verificacion.Informe()
                app = self.escribir("app.py", f'import os, {importado}\nurl = os.environ["DATABASE_URL"]\n'
                                              'raise RuntimeError("me han ejecutado")\n')
                verificacion.ejecutar_python(self.dir, [app], sys.executable, self.inf, 6)
                self.comprobar_sin_correr()

    def test_no_corre_las_pruebas_del_proyecto(self):
        app = self.escribir("app.py", 'import os\nurl = os.environ.get("DATABASE_URL")\n')
        prueba = self.escribir("test_app.py", "import unittest\nimport app\n\n\nclass T(unittest.TestCase):\n"
                                              "    def test_x(self):\n        self.assertEqual(1, 2)\n")
        with mock.patch.dict(os.environ, EN_SERVIDOR):
            verificacion.tests_python(self.dir, [app, prueba], sys.executable, self.inf)
        self.comprobar_sin_correr()

    def test_no_pide_escribir_ni_correr_pruebas_contra_esa_base(self):
        app = self.escribir("app.py", "import psycopg2\nfrom flask import Flask\napp = Flask(__name__)\n\n\n"
                                      '@app.route("/productos/nuevo", methods=["POST"])\ndef nuevo():\n    return ""\n\n\n'
                                      '@app.route("/pedidos/crear", methods=["POST"])\ndef crear():\n    return ""\n')
        prueba = self.escribir("test_app.py", "import unittest\n\n\nclass T(unittest.TestCase):\n"
                                              "    def test_x(self):\n        pass\n")
        with mock.patch.dict(os.environ, EN_SERVIDOR):
            for archivos in ([app, prueba], [app]):
                with self.subTest(len(archivos)):
                    self.inf = verificacion.Informe()
                    if prueba not in archivos:
                        prueba.unlink()
                    verificacion.tests_python(self.dir, archivos, sys.executable, self.inf)
                    if prueba in archivos:  # sin pruebas no hay nada que decir que no se corrió
                        self.comprobar_sin_correr()
                    self.assertFalse([a for a in self.inf.avisos if "Las pruebas no envían" in a or "Crea tests" in a
                                      or "No hay tests" in a], self.inf.avisos)

    def test_no_abre_las_paginas_en_el_navegador(self):
        self.escribir("app.py", "import psycopg2\n")
        self.escribir("index.html", '<!doctype html><html lang="es"><body><button onclick="alta()">Alta</button>'
                                    '<script>function alta() { fetch("/alta", {method: "POST"}) }</script></body></html>\n')
        with mock.patch.object(verificacion, "navegador") as navegador:
            inf = verificacion.informe_proyecto(self.dir, sys.executable)
        navegador.assert_not_called()
        self.assertTrue(any("SIN PROBAR las páginas" in a for a in inf.avisos), inf.avisos)

    def test_no_construye_la_imagen_de_docker(self):
        self.escribir("app.py", "import psycopg2\n")
        self.escribir("Dockerfile", "FROM python:3.12-slim\nCOPY . .\nRUN python app.py\n")
        with mock.patch.object(ecosistemas, "docker_activo", side_effect=AssertionError("no debía mirar")):
            ecosistemas.docker(self.dir, self.dir, self.inf)
        self.assertTrue(any("SIN PROBAR docker build" in a for a in self.inf.avisos), self.inf.avisos)

    def correr_entera(self, entorno: dict) -> tuple[set[str], list[str], str]:
        """verificar entero sobre una web con pruebas; una y otras dejan marca si se ejecutan."""
        marca = self.dir.parent / (self.dir.name + ".marca")  # fuera: la web corre sobre una copia que se borra
        registro = self.dir.parent / (self.dir.name + ".log")
        for f in (marca, registro):
            self.addCleanup(f.unlink, True)
        anotar = f"with open({str(marca)!r}, 'a', encoding='utf-8') as f:\n"
        self.escribir("app.py", f"REGISTRO = {str(registro)!r}\n{anotar}    f.write('app\\n')\n{WEB}")
        self.escribir("test_app.py", "import unittest\n\n\nclass T(unittest.TestCase):\n    def test_x(self):\n"
                                     f"        {anotar}            f.write('prueba\\n')\n")
        self.escribir("README.md", "# Clientes\n\nUsuario: admin\nContraseña: admin123\n")
        with mock.patch.dict(os.environ, entorno):
            if not entorno:
                os.environ.pop("DATABASE_URL", None)
            texto, _ = verificacion.verificar(self.dir, PY_FLASK, segundos=10)
        leer = lambda f: f.read_text(encoding="utf-8").splitlines() if f.exists() else []
        return set(leer(marca)), leer(registro), texto

    @unittest.skipUnless(PY_FLASK, "hace falta un Python con Flask (AURA_PRUEBA_PY_FLASK)")
    def test_en_un_servidor_no_se_ejecuta_nada_del_proyecto(self):
        marcas, pedidas, texto = self.correr_entera(EN_SERVIDOR)
        self.assertEqual((marcas, pedidas), (set(), []), texto)
        self.assertIn("SIN PROBAR: no arranqué la app", texto)
        self.assertNotIn("ClaveSecreta9", texto)
        self.assertTrue(verificacion.ULTIMOS_HECHOS[str(self.dir)].get("sin_probar_servidor"))

    @unittest.skipUnless(PY_FLASK, "hace falta un Python con Flask (AURA_PRUEBA_PY_FLASK)")
    def test_la_misma_web_con_su_sqlite_se_prueba_entera(self):
        marcas, pedidas, texto = self.correr_entera({})
        self.assertEqual(marcas, {"app", "prueba"}, texto)
        self.assertIn("POST /clientes/nuevo", pedidas)
        self.assertNotIn("sin_probar_servidor", verificacion.ULTIMOS_HECHOS[str(self.dir)])


# «psycopg2» falla dentro de su «try» y la app sigue con sqlite; /informe tiene un fallo de verdad
CON_RESPALDO = '''import os
import sqlite3
from flask import Flask

try:
    import psycopg2
except ImportError:
    psycopg2 = None

app = Flask(__name__)


@app.route("/")
def inicio():
    return '<a href="/informe">Informe</a>'


@app.route("/informe")
def informe():
    return str(1 / 0)


app.run(port=int(os.environ.get("PORT", 5057)))
'''


class Respaldo(unittest.TestCase):
    """Lo que el análisis no ve (el nombre del controlador llega de un fichero) lo para el propio proceso: no carga
    controladores de servidor. Los de aquí son falsos y dejan rastro si llegan a importarse."""

    def setUp(self):
        base = Path(tempfile.mkdtemp(prefix="agente_respaldo_"))
        self.addCleanup(shutil.rmtree, base, True)
        self.dir, self.fuera, self.rastro = base / "proyecto", base / "instalados", base / "importado.txt"
        self.dir.mkdir()
        self.fuera.mkdir()
        self.instalar("psycopg2.py", f"with open({str(self.rastro)!r}, 'a') as f:\n    f.write('si')\n\n\n"
                                     "def connect(*a, **k):\n    raise OSError('sin servidor')\n")
        ruta = os.pathsep.join(x for x in (str(self.fuera), os.environ.get("PYTHONPATH")) if x)
        entorno = mock.patch.dict(os.environ, {"PYTHONPATH": ruta, "PYTHONIOENCODING": "utf-8"})
        entorno.start()
        self.addCleanup(entorno.stop)
        self.inf = verificacion.Informe()

    def instalar(self, nombre: str, texto: str):
        (self.fuera / nombre).write_text(texto, encoding="utf-8")

    def escribir(self, nombre: str, texto: str) -> Path:
        (self.dir / nombre).parent.mkdir(parents=True, exist_ok=True)
        (self.dir / nombre).write_text(texto, encoding="utf-8")
        return self.dir / nombre

    def ejecutar(self, codigo: str):
        app = self.escribir("app.py", codigo)
        verificacion.ejecutar_python(self.dir, [app], sys.executable, self.inf, 8)

    def instalar_plugin(self, nombre: str, texto: str):
        """Un plugin de pytest instalado, que se carga solo por su punto de entrada."""
        self.instalar(f"plugin_{nombre}.py", texto)
        (self.fuera / f"plugin_{nombre}-1.dist-info").mkdir()
        self.instalar(f"plugin_{nombre}-1.dist-info/METADATA", f"Metadata-Version: 2.1\nName: plugin_{nombre}\nVersion: 1\n")
        self.instalar(f"plugin_{nombre}-1.dist-info/entry_points.txt", f"[pytest11]\n{nombre} = plugin_{nombre}\n")

    @unittest.skipUnless(PY_FLASK, "hace falta un Python con Flask (AURA_PRUEBA_PY_FLASK)")
    def test_un_controlador_que_llega_de_la_configuracion_no_se_importa(self):
        self.escribir("config.json", '{"driver": "psycopg2"}\n')
        self.escribir("app.py", 'import importlib\nimport json\nimport os\nfrom pathlib import Path\n\nfrom flask import Flask\n\n'
                                'CFG = json.loads(Path(__file__).with_name("config.json").read_text())\n'
                                'driver = importlib.import_module(CFG["driver"])\napp = Flask(__name__)\n\n\n'
                                '@app.route("/")\ndef inicio():\n    driver.connect()\n    return "hola"\n\n\n'
                                'if __name__ == "__main__":\n    app.run(port=int(os.environ.get("PORT", 5057)))\n')
        self.escribir("test_app.py", "import unittest\n\nimport app\n\n\nclass T(unittest.TestCase):\n"
                                     "    def test_x(self):\n        self.assertTrue(app.app)\n")
        texto, errores = verificacion.verificar(self.dir, PY_FLASK, segundos=10)
        self.assertFalse(self.rastro.exists(), texto)
        self.assertEqual(errores, 0, texto)
        self.assertIn("SIN PROBAR: al ejecutarlo", texto)
        self.assertIn("No es un fallo del código", texto)
        hechos = verificacion.ULTIMOS_HECHOS[str(self.dir)]
        self.assertEqual([x.split(" (")[0] for x in hechos["sin_probar_servidor"]], ["las pruebas del proyecto", "el programa"])
        self.assertTrue(all("psycopg2" in x for x in hechos["sin_probar_servidor"]), hechos)
        self.assertFalse(hechos["pruebas"]["corridas"], hechos)
        self.assertNotIn("fallan", hechos["pruebas"])

    @unittest.skipUnless(PY_FLASK, "hace falta un Python con Flask (AURA_PRUEBA_PY_FLASK)")
    def test_con_respaldo_en_sqlite_se_recorre_igual(self):
        app = self.escribir("app.py", CON_RESPALDO)
        # el análisis previo para cualquier «import psycopg2»; aquí se mira qué hace el proceso si llega a ejecutar
        with mock.patch.object(verificacion, "base_en_servidor", return_value=None):
            verificacion.ejecutar_python(self.dir, [app], PY_FLASK, self.inf, 10)
        self.assertFalse(self.rastro.exists())
        self.assertTrue(any("/informe" in e for e in self.inf.errores), (self.inf.errores, self.inf.avisos))
        self.assertNotIn("sin_probar_servidor", self.inf.hechos)

    def test_un_rechazo_sin_codigo_del_proyecto_en_la_pila_no_descarta_nada(self):
        self.instalar("biblioteca.py", "def sondear():\n    try:\n        import psycopg2  # noqa: F401\n"
                                       "    except ImportError:\n        pass\n")
        for hilo in ("threading.Thread(target=biblioteca.sondear)",  # sin código del proyecto en la pila
                     "threading.Thread(target=str)\nbiblioteca.sondear()"):  # una biblioteca tanteando
            with self.subTest(hilo):
                self.inf = verificacion.Informe()
                self.ejecutar(f"import threading\n\nimport biblioteca\n\nh = {hilo}\nh.start()\nh.join()\n"
                              'raise RuntimeError("fallo del proyecto")\n')
                self.assertTrue(any("fallo del proyecto" in e for e in self.inf.errores), self.inf.errores)
                self.assertNotIn("sin_probar_servidor", self.inf.hechos)
                self.assertFalse(self.rastro.exists())

    def test_tras_un_rechazo_no_se_piden_pruebas(self):
        app = self.escribir("app.py", 'import importlib\n\nimportlib.import_module("psyco" + "pg2")\n')
        verificacion.tests_python(self.dir, [app], sys.executable, self.inf)
        self.assertIn("No hay tests", str(self.inf.avisos))  # todavía no se sabe que habla con un servidor
        verificacion.ejecutar_python(self.dir, [app], sys.executable, self.inf, 8)
        self.assertIn("SIN PROBAR: al ejecutarlo", str(self.inf.avisos))
        self.assertNotIn("No hay tests", str(self.inf.avisos))
        self.assertEqual(self.inf.errores, [])
        # tragado por un «except Exception», la prueba pasa: ese «todo bien» tampoco cuenta
        t = self.escribir("test_app.py", "import importlib\nimport unittest\n\n\nclass T(unittest.TestCase):\n"
                                         "    def test_x(self):\n        try:\n            importlib.import_module('psyco' + 'pg2')\n"
                                         "        except Exception:\n            pass\n        self.assertTrue(True)\n")
        verificacion.tests_python(self.dir, [app, t], sys.executable, self.inf)
        self.assertEqual((self.inf.ok, self.inf.hechos["pruebas"]["corridas"]), ([], False), self.inf.avisos)
        self.assertNotIn("NO prueba tu código", str(self.inf.avisos))
        # rechazado en el programa y en las pruebas: el mismo aviso, una sola vez
        self.assertEqual(sum("SIN PROBAR: al ejecutarlo" in a for a in self.inf.avisos), 1, self.inf.avisos)

    def test_cargado_por_su_nombre_el_except_del_proyecto_no_es_un_respaldo(self):
        # sin «import psycopg2» escrito el análisis previo no lo ve, y ese «except» no dice que la app siga sin él
        for respaldo in ('sys.exit("Instala los requisitos: pip install -r requirements.txt")', "driver = None"):
            with self.subTest(respaldo):
                self.inf = verificacion.Informe()
                self.ejecutar('import importlib\nimport sys\n\ntry:\n    driver = importlib.import_module("psyco" + "pg2")\n'
                              f"except ImportError:\n    {respaldo}\ndriver.connect()\n")
                self.assertEqual(self.inf.errores, [])
                self.assertIn("SIN PROBAR: al ejecutarlo", str(self.inf.avisos))
                self.assertNotIn("Falló sin", str(self.inf.avisos))  # sin base propia, esa es la suya: no se manda arreglar
                self.assertFalse(self.rastro.exists())

    def test_un_extra_cargado_por_su_nombre_no_se_lleva_los_fallos_de_una_app_sqlite(self):
        self.ejecutar('import importlib\nimport sqlite3\n\ntry:\n    extra = importlib.import_module("psyco" + "pg2")\n'
                      'except ImportError:\n    extra = None\nsqlite3.connect(":memory:").execute("SELECT 1")\n'
                      'raise TypeError("fallo real")\n')
        self.assertEqual(self.inf.errores, [])
        self.assertIn("SIN PROBAR: al ejecutarlo", str(self.inf.avisos))
        self.assertIn("fallo real", str(self.inf.avisos))
        self.assertFalse(self.rastro.exists())

    def test_reordenar_sys_meta_path_no_quita_el_respaldo(self):
        buscador = ("import importlib\nimport sys\n\n\nclass Nada:\n    def find_spec(self, *a):\n        return None\n\n\n"
                    "mio = Nada()\nsys.meta_path.insert(0, mio)\n")
        self.ejecutar(buscador + "assert sys.meta_path[0] is mio\n")  # quien se pone el primero queda el primero
        self.assertEqual(self.inf.errores, [])
        for quitar in ("sys.meta_path.pop(0)", "del sys.meta_path[0]", "sys.meta_path = sys.meta_path[1:]"):
            with self.subTest(quitar):
                self.inf = verificacion.Informe()
                self.ejecutar(buscador + f'{quitar}\nimportlib.import_module("psyco" + "pg2")\n')
                self.assertFalse(self.rastro.exists(), self.inf.avisos)
                self.assertEqual(self.inf.errores, [])
                self.assertIn("SIN PROBAR: al ejecutarlo", str(self.inf.avisos))

    @unittest.skipUnless(importlib.util.find_spec("pytest"), "hace falta pytest")
    def test_el_assert_de_pytest_no_se_pone_delante(self):
        # con «python_files = *.py» su buscador reescribe cualquier módulo, y puesto el primero carga él el controlador
        self.escribir("pytest.ini", "[pytest]\npython_files = *.py\n")
        app = self.escribir("app.py", 'import importlib\n\n\ndef borrar():\n    importlib.import_module("psyco" + "pg2")\n')
        t = self.escribir("test_app.py", "import app\n\n\ndef test_borrar():\n    app.borrar()\n")
        verificacion.tests_python(self.dir, [app, t], sys.executable, self.inf)
        self.assertFalse(self.rastro.exists(), self.inf.avisos)
        self.assertEqual(self.inf.errores, [])
        self.assertIn("SIN PROBAR: al ejecutarlo", str(self.inf.avisos))
        # y sigue reescribiendo: un «assert» que falla se sigue viendo con sus valores
        self.inf = verificacion.Informe()
        t = self.escribir("test_app.py", "def test_x():\n    valor = 1\n    assert valor == 2\n")
        verificacion.tests_python(self.dir, [t], sys.executable, self.inf)
        self.assertIn("assert 1 == 2", str(self.inf.errores))

    @unittest.skipUnless(importlib.util.find_spec("pytest"), "hace falta pytest")
    def test_un_plugin_de_pytest_que_carga_un_controlador_no_es_un_fallo(self):
        self.instalar_plugin("falso", "import psycopg2  # noqa: F401\nimport pytest\n\n\n"
                                      "@pytest.fixture\ndef falso():\n    return 1\n")
        t = self.escribir("test_app.py", "def test_x():\n    assert True\n")
        verificacion.tests_python(self.dir, [t], sys.executable, self.inf)  # sin ese plugin pasan: bien
        self.assertEqual(self.inf.errores, [])
        self.assertTrue(any("1 passed" in x for x in self.inf.ok), (self.inf.ok, self.inf.avisos))
        self.assertNotIn("sin_probar_servidor", self.inf.hechos)
        self.inf = verificacion.Informe()
        t = self.escribir("test_app.py", "def test_x(falso):\n    assert falso == 1\n")
        verificacion.tests_python(self.dir, [t], sys.executable, self.inf)  # sin el plugin no pasan: sin probar
        self.assertEqual((self.inf.errores, self.inf.ok), ([], []))
        self.assertIn("SIN PROBAR las pruebas del proyecto: un plugin", str(self.inf.avisos))
        self.assertFalse(self.inf.hechos["pruebas"]["corridas"])
        self.assertFalse(self.rastro.exists())
        # un fallo que no es de que falte el plugin se enseña, sin darlo por error
        self.inf = verificacion.Informe()
        t = self.escribir("test_app.py", "def test_x():\n    assert 5 == 6\n")
        verificacion.tests_python(self.dir, [t], sys.executable, self.inf)
        self.assertEqual((self.inf.errores, self.inf.ok), ([], []))
        self.assertIn("assert 5 == 6", str(self.inf.avisos))
        self.assertIn("«falso»", str(self.inf.avisos))

    @unittest.skipUnless(importlib.util.find_spec("pytest"), "hace falta pytest")
    def test_solo_se_apaga_el_plugin_de_pytest_que_carga_el_controlador(self):
        # los demás pueden recoger pruebas (it_*) o apuntarlas a otra base: apagarlos todos cambia lo que se prueba
        self.instalar_plugin("falso", "import psycopg2  # noqa: F401\n")
        self.instalar_plugin("util", 'import os\n\n\ndef pytest_configure(config):\n'
                                     '    config.addinivalue_line("python_functions", "it_*")\n'
                                     '    os.environ["AGENTE_PRUEBA_PLUGIN"] = "1"\n')
        t = self.escribir("test_app.py", 'import os\n\n\ndef test_x():\n    assert os.environ["AGENTE_PRUEBA_PLUGIN"] == "1"\n\n\n'
                                         "def it_dobla():\n    assert True\n")
        verificacion.tests_python(self.dir, [t], sys.executable, self.inf)
        self.assertEqual(self.inf.errores, [])
        self.assertTrue(any("2 passed" in x and "«falso»" in x for x in self.inf.ok), (self.inf.ok, self.inf.avisos))
        self.assertFalse(self.rastro.exists())

    def test_un_controlador_sin_instalar_se_dice_como_siempre(self):
        if importlib.util.find_spec("aioodbc"):
            self.skipTest("aioodbc está instalado")
        self.ejecutar('import importlib\n\nimportlib.import_module("aio" + "odbc")\n')
        self.assertTrue(any("No module named 'aioodbc'" in e for e in self.inf.errores), self.inf.errores)
        self.assertNotIn("sin_probar_servidor", self.inf.hechos)

    def test_los_modulos_del_proyecto_se_cargan_y_lo_instalado_no(self):
        self.instalar("mariadb.py", "")
        self.escribir("motor.py", "SALUDO = 'motor propio'\n")
        self.escribir("mysql/__init__.py", "SALUDO = 'mysql propio'\n")
        self.escribir(".venv/Lib/site-packages/pymongo.py", "")
        guion = self.escribir("guion.py", "import importlib\nimport os\nimport subprocess\nimport sys\n\nimport motor\n"
                                          "import mysql\n\nprint(motor.SALUDO, '/', mysql.SALUDO)\n"
                                          "sys.path.append(os.path.join('.venv', 'Lib', 'site-packages'))\n"
                                          "for nombre in ('pymongo', 'mariadb'):\n    try:\n"
                                          "        importlib.import_module(nombre)\n        print('cargado', nombre)\n"
                                          "    except ImportError as e:\n        print(e)\n"
                                          "hijo = 'import importlib; importlib.import_module(\"psyco\" + \"pg2\")'\n"
                                          "r = subprocess.run([sys.executable, '-c', hijo], capture_output=True, encoding='utf-8')\n"
                                          "print(r.stderr)\n")
        r = subprocess.run([sys.executable, str(guion)], cwd=self.dir, capture_output=True, encoding="utf-8", timeout=60,
                           check=False, env=entorno_protegido(str(self.dir), str(self.dir)))
        self.assertIn("motor propio / mysql propio", r.stdout, r.stderr)
        for driver in ("pymongo", "mariadb", "psycopg2"):  # el último, en un proceso hijo
            self.assertIn(f"Aura no carga «{driver}»", r.stdout, r.stderr)
        self.assertFalse(self.rastro.exists())


if __name__ == "__main__":
    unittest.main()
