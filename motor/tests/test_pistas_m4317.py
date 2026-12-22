"""Errores que Aura repetía sin saber la causa (m4317): base cargada dos veces, bloque de plantilla sin cerrar, y dos falsas
alarmas (JS con Jinja dentro y columnas del ORM «sin usar»)."""
import ast
import shutil
import tempfile
import unittest
from pathlib import Path

from agente.acabado import acabado
from agente.bloques_jinja import bloque_mal, js_sin_jinja
from agente.doble_carga import pista_de_salida
from agente.proyecto import Informe, archivos
from agente.verificacion import chequeo_rapido, codigo_muerto

APP = """from flask import Flask
from flask_sqlalchemy import SQLAlchemy
app = Flask(__name__)
db = SQLAlchemy(app)
from rutas import ventas
if __name__ == "__main__":
    app.run(port=5001)
"""
MODELOS = """from app import db
class Pan(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    peso_neto = db.Column(db.Float)
    lineas = db.relationship("Linea", backref="pan")
"""
RUTAS = "from app import app\nfrom modelos import Pan\n@app.route('/')\ndef inicio():\n    return str(Pan.query.count())\n"
FALLO = ("RuntimeError: The current Flask app is not registered with this 'SQLAlchemy' instance. Did you forget to call "
         "'init_app', or did you create multiple 'SQLAlchemy' instances?")


class Carpeta(unittest.TestCase):
    def setUp(self):
        self.raiz = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.raiz, ignore_errors=True)

    def pon(self, **archivos_):
        for nombre, texto in archivos_.items():
            p = self.raiz / nombre.replace("__", "/").replace("_py", ".py").replace("_html", ".html").replace("_bat", ".bat")
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(texto, encoding="utf-8")

    def errores(self):
        inf = Informe()
        acabado(self.raiz, self.raiz, inf)
        return [e for e in inf.errores if "DOS veces" in e]


class TestDobleCarga(Carpeta):
    def test_app_que_carga_modelos_que_cargan_app(self):
        self.pon(app_py=APP, modelos_py=MODELOS, rutas__ventas_py=RUTAS, rutas____init___py="")
        (e,) = self.errores()
        self.assertIn("modelos.py:1", e)
        self.assertIn("extensiones.py", e)
        self.assertIn("[CAUSA] app.py se carga DOS veces", pista_de_salida(self.raiz, FALLO))
        self.assertEqual(pista_de_salida(self.raiz, "1 passed"), "")

    def test_con_extensiones_esta_bien(self):
        self.pon(extensiones_py="from flask_sqlalchemy import SQLAlchemy\ndb = SQLAlchemy()\n",
                 app_py=APP.replace("from flask_sqlalchemy import SQLAlchemy", "from extensiones import db")
                 .replace("db = SQLAlchemy(app)", "db.init_app(app)"),
                 modelos_py=MODELOS.replace("from app", "from extensiones"), rutas__ventas_py=RUTAS, rutas____init___py="")
        self.assertEqual(self.errores(), [])

    def test_si_nadie_lo_carga_desde_app_o_se_arranca_con_flask_no_se_acusa(self):
        self.pon(app_py=APP.replace("from rutas import ventas\n", ""), poblar_py=MODELOS)
        self.assertEqual(self.errores(), [])
        self.pon(app_py=APP, rutas__ventas_py=RUTAS, modelos_py=MODELOS, iniciar_bat="flask --app app run\n")
        self.assertEqual(self.errores(), [])
        self.pon(iniciar_bat="python app.py\n")
        self.assertEqual(len(self.errores()), 1)

    def test_dos_bases_o_base_sin_unir(self):
        self.pon(a_py="from flask_sqlalchemy import SQLAlchemy\ndb = SQLAlchemy()\n")
        self.assertIn("falta llamar a init_app", pista_de_salida(self.raiz, FALLO))
        self.pon(b_py="from flask_sqlalchemy import SQLAlchemy\ndb = SQLAlchemy()\n")
        self.assertIn("hay 2 bases distintas (a.py:2, b.py:2)", pista_de_salida(self.raiz, FALLO))


class TestBloques(unittest.TestCase):
    def test_if_sin_cerrar_dice_su_linea(self):
        n, que = bloque_mal("{% extends 'b.html' %}\n{% block c %}\n{% if caja %}\n<p>x</p>\n{% endblock %}\n")
        self.assertEqual(n, 3)
        self.assertIn("antes del {% endblock %} de la línea 5", que)

    def test_la_sangria_senala_el_de_dentro(self):
        n, que = bloque_mal("{% block c %}\n{% if caja %}\n  {% if abierta %}\n  <b>x</b>\n{% endif %}\n{% endblock %}")
        self.assertEqual(n, 2)
        self.assertIn("parece el de la línea 3", que)

    def test_sobra_o_esta_fuera(self):
        self.assertIn("sobra el {% endif %} de la línea 2", bloque_mal("{% if a %}x{% endif %}\n{% endif %}")[1])
        self.assertIn("no tiene {% if %} delante", bloque_mal("hola\n{% else %}\n")[1])
        self.assertIn("antes del final", bloque_mal("{% for x in y %}\n{{ x }}")[1])

    def test_lo_que_esta_bien(self):
        for texto in ("{% set x = 1 %}{% set y %}hola{% endset %}", "{%- for a in b -%}{% else %}{%- endfor -%}",
                      "{# {% if %} #}{% raw %}{% if %}{% endraw %}", "{% case x %}{% when 1 %}{% else %}{% endcase %}",
                      "{% macro m(a='x') %}{% call f() %}{% endcall %}{% endmacro %}", "{{ '{% if %}' }}",
                      "{% block t %}a{% endblock t %}{% with a = 1 %}{% endwith %}{% include 'x.html' %}",
                      "{% comment %}{% if %}{% endcomment %}{% load static %}{% url 'x' %}"):
            self.assertIsNone(bloque_mal(texto), texto)


class TestAlEscribir(Carpeta):
    def test_js_con_jinja_no_es_error_de_sintaxis(self):
        self.pon(templates__a_html="<script>\n{% if rol in ('a', 'b') %}\nconst x = 1;\n{% endif %}\n</script>"
                                   "<script>const d = {{ datos|tojson }}; f('{{ x }}');</script>")
        self.assertNotIn("SINTAXIS", chequeo_rapido(self.raiz, self.raiz / "templates/a.html"))

    @unittest.skipUnless(shutil.which("node"), "sin node")
    def test_js_roto_de_verdad_se_sigue_viendo(self):
        self.pon(templates__a_html="<p>{% if a %}{% endif %}</p><script>const d = {{ datos }};\nfunction ( {</script>")
        self.assertIn("ERROR DE SINTAXIS JS", chequeo_rapido(self.raiz, self.raiz / "templates/a.html"))

    def test_bloque_abierto_se_dice_al_escribir(self):
        self.pon(templates__a_html="{% block c %}\n{% if a %}\n<p>x</p>\n{% endblock %}")
        self.assertIn("{% if %} de la línea 2 se queda abierto", chequeo_rapido(self.raiz, self.raiz / "templates/a.html"))

    def test_js_sin_jinja(self):
        self.assertEqual(js_sin_jinja("a = {{ x }};"), "a = _0;")
        self.assertIsNone(js_sin_jinja("{% if a %}x(){% endif %}"))


class TestColumnas(Carpeta):
    def test_las_columnas_no_son_codigo_muerto(self):
        self.pon(modelos_py="from sqlalchemy.orm import Mapped\nfrom base import db\n" + MODELOS.split("\n", 1)[1]
                 + "    nota: Mapped[str]\n    sobra_esto = 3\n\nprint(Pan)\n")
        ast.parse((self.raiz / "modelos.py").read_text(encoding="utf-8"))
        inf = Informe()
        codigo_muerto(self.raiz, archivos(self.raiz, ".py"), inf)
        texto = "\n".join(inf.errores + inf.avisos)
        self.assertNotRegex(texto, "peso_neto|lineas|nota")
        self.assertIn("sobra_esto", texto)


if __name__ == "__main__":
    unittest.main()
