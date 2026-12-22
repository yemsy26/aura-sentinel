"""Pantallas en blanco porque Jinja tira lo escrito en un bloque que nadie pinta (agente/bloques_tirados.py y sondas/bloques_pintados.py).
m4325 (r13): base.html pintaba {% block content %} solo sin sesión y {% block page_content %} con ella; las hijas rellenaban content."""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

MOTOR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(MOTOR))

from agente import bloques_tirados, recorrido_web, verificacion

SONDA = MOTOR / "agente" / "sondas" / "bloques_pintados.py"
PY_FLASK = os.environ.get("AURA_PRUEBA_PY_FLASK") or (sys.executable if importlib.util.find_spec("flask") else None)
CONECTADO = hasattr(recorrido_web, "bloques_tirados")

PINTAR = r'''import json, runpy, sys
from flask import Flask, g, render_template, session
m = runpy.run_path(sys.argv[1])
app = Flask("x", template_folder=sys.argv[2])
app.testing, app.secret_key = True, "x"


@app.route("/<path:nombre>")
def pagina(nombre):
    if not nombre.startswith("publico/"):  # las demás, con alguien dentro
        g.usuario = "ana"
        session["id" if nombre.startswith("porid/") else "user_id"] = 1
    return render_template(nombre, layout="base.html", cosas=[], es_admin=False)


if sys.argv[3] == "1":
    m["vigilar"](app)
cliente = app.test_client()
salida = {n: cliente.get("/" + n).get_data(as_text=True) for n in sys.argv[4:]}
print("RESULTADO " + json.dumps(salida))
'''

# la de r13: con sesión pinta page_content; content solo sin ella
BASE = ("{% if g.usuario %}<nav><a href='/'>Inicio</a></nav><main>{% block page_content %}{% endblock %}</main>"
        "{% else %}{% block content %}{% endblock %}{% endif %}")


def hija(bloque="content", base="base.html", dentro="<div><h1>Panel</h1></div>"):
    return f"{{% extends '{base}' %}}{{% block {bloque} %}}{dentro}{{% endblock %}}"


class Mensajes(unittest.TestCase):
    def registro(self, huerfanos=(), otra_rama=None, pintados=(), hoja="ventas.html", cuerpos=("content",), sesion=True):
        lineas = [f"WEB_PINTADO {json.dumps({'hoja': h, 'bloque': b, 'sesion': sesion})}" for h, b in pintados]
        lineas.append("WEB_HIJA " + json.dumps({"hoja": hoja, "cuerpos": list(cuerpos), "huerfanos": list(huerfanos),
                                               "otra_rama": otra_rama or {}}))
        return "\n".join(["127.0.0.1 - GET /", *lineas, "WEB_HIJA {roto"])

    def test_bloque_que_no_existe(self):
        tirados = bloques_tirados.bloques_tirados(self.registro([["ventas.html", "content", "base.html", True, ["cuerpo"], False]]))
        inf = verificacion.Informe()
        bloques_tirados.avisar(tirados, inf, "app.py")
        self.assertEqual(len(inf.errores), 1)
        self.assertIn("{% block content %} no sale nunca", inf.errores[0])
        self.assertIn("{% block cuerpo %}", inf.errores[0])

    def test_solo_un_trozo_perdido_es_aviso(self):
        registro = self.registro([["ventas.html", "scripts", "base.html", False, ["content"], False]],
                                 pintados=[("ventas.html", "content")], cuerpos=("content",))
        inf = verificacion.Informe()
        bloques_tirados.avisar(bloques_tirados.bloques_tirados(registro), inf, "app.py")
        self.assertEqual((len(inf.errores), len(inf.avisos)), (0, 1))

    def test_otra_rama_necesita_saber_cual_es_el_hueco(self):
        otra = {"content": ["base.html", ["page_content"], False]}
        self.assertTrue(bloques_tirados.bloques_tirados(self.registro(otra_rama=otra, pintados=[("ventas.html", "page_content")])))
        for registro in (self.registro(otra_rama=otra),  # no se ha pintado la otra rama
                         self.registro(otra_rama=otra, pintados=[("ventas.html", "page_content")], sesion=False),  # nadie había entrado
                         self.registro(otra_rama={"content": ["base.html", ["pie"], False]}, pintados=[("ventas.html", "pie")]),
                         self.registro(otra_rama=otra, pintados=[("ventas.html", "page_content"), ("ventas.html", "content")]),
                         self.registro(otra_rama=otra, pintados=[("login.html", "page_content")], hoja="login.html")):
            self.assertEqual(bloques_tirados.bloques_tirados(registro), [])

    def test_los_avisos_sueltos_salen_con_los_de_los_bloques(self):
        """recorrido_web manda aquí los avisos sin canal propio (un número descomunal guardado)."""
        tirados = bloques_tirados.bloques_tirados(self.registro([["ventas.html", "content", "base.html", True, [], False]]))
        inf = verificacion.Informe()
        bloques_tirados.avisar(tirados + [{"aviso": "se guarda un número descomunal"}], inf, "app.py")
        self.assertEqual((len(inf.errores), inf.avisos), (1, ["app.py: se guarda un número descomunal"]))


@unittest.skipUnless(PY_FLASK, "sin un Python con Flask")
class ConJinja(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="test_bloques_"))
        (self.dir / "pintar.py").write_text(PINTAR, encoding="utf-8")

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def pintar(self, plantillas, paginas, vigilar=True):
        for nombre, texto in plantillas.items():
            (self.dir / "templates" / nombre).parent.mkdir(parents=True, exist_ok=True)
            (self.dir / "templates" / nombre).write_text(texto, encoding="utf-8")
        r = subprocess.run([PY_FLASK, str(self.dir / "pintar.py"), str(SONDA), str(self.dir / "templates"), "1" if vigilar else "0", *paginas],
                           capture_output=True, text=True, encoding="utf-8", env={**os.environ, "PYTHONUTF8": "1"}, timeout=120, check=False)
        self.assertEqual(r.returncode, 0, r.stderr)
        dicho = json.loads(r.stdout.split("RESULTADO ", 1)[1])
        return dicho, bloques_tirados.bloques_tirados(r.stdout)

    def tirados(self, plantillas, *paginas):
        return self.pintar(plantillas, paginas)[1]

    def test_la_pantalla_en_blanco_de_r13(self):
        tirados = self.tirados({"base.html": BASE, "ventas.html": hija(), "clientes.html": hija()}, "ventas.html", "clientes.html")
        self.assertEqual([(t["plantilla"], t["tipo"], t["bloque"], t["sitio"], t["en_blanco"], t["marco"]) for t in tirados],
                         [("ventas.html", "otra_rama", "content", "page_content", True, False),
                          ("clientes.html", "otra_rama", "content", "page_content", True, False)])
        inf = verificacion.Informe()
        bloques_tirados.avisar(tirados, inf, "app.py")
        self.assertEqual(len(inf.errores), 1)
        self.assertIn("ventas.html", inf.errores[0])
        self.assertIn("pon {{ self.content() }}", inf.errores[0])

    def test_preguntar_si_la_sesion_tiene_usuario_tambien_es_haber_entrado(self):
        base = BASE.replace("{% if g.usuario %}", "{% if 'usuario' in g %}")
        self.assertEqual([t["tipo"] for t in self.tirados({"base.html": base, "ventas.html": hija()}, "ventas.html")], ["otra_rama"])

    def test_la_sesion_con_la_clave_id_tambien_es_haber_entrado(self):
        base = BASE.replace("{% if g.usuario %}", "{% if 'id' in session %}")
        tirados = self.tirados({"base.html": base, "porid/ventas.html": hija()}, "porid/ventas.html")
        self.assertEqual([t["tipo"] for t in tirados], ["otra_rama"])

    def test_con_su_propio_menu_no_se_mete_dentro_del_marco(self):
        dentro = "<aside class='sidebar'><a href='/'>Inicio</a></aside><div>Ventas</div>"
        tirados = self.tirados({"base.html": BASE, "ventas.html": hija(dentro=dentro)}, "ventas.html")
        inf = verificacion.Informe()
        bloques_tirados.avisar(tirados, inf, "app.py")
        self.assertIn("{% if self.content()|trim %}", inf.errores[0])

    def test_nombre_de_bloque_equivocado(self):
        base = "<nav></nav>{% block content %}{% endblock %}"
        tirados = self.tirados({"base.html": base, "ventas.html": hija("contenido")}, "ventas.html")
        self.assertEqual([(t["tipo"], t["bloque"], t["en_blanco"]) for t in tirados], [("no_existe", "contenido", True)])

    def test_el_arreglo_que_se_propone_calla_el_aviso(self):
        for base in (BASE.replace("{% block page_content %}", "{% block page_content %}{{ self.content() }}"),
                     BASE.replace("{% if g.usuario %}", "{% if g.usuario %}{% if self.content()|trim %}{{ self.content() }}{% else %}")
                     .replace("{% else %}{% block content %}", "{% endif %}{% else %}{% block content %}")):
            dicho, tirados = self.pintar({"base.html": base, "ventas.html": hija()}, ["ventas.html"])
            self.assertIn("<h1>Panel</h1>", dicho["ventas.html"])
            self.assertEqual(tirados, [])

    def test_plantillas_correctas_que_se_parecen(self):
        casos = {
            "cada pantalla rellena el bloque de su lado": {"base.html": BASE, "panel.html": hija("page_content"), "login.html": hija()},
            "la de entrar, también con sesión": {"base.html": BASE, "panel.html": hija("page_content"), "auth/login.html": hija()},
            "bloque opcional solo para el admin": {
                "base.html": "{% block content %}{% endblock %}{% if session.admin %}{% block panel %}{% endblock %}{% endif %}",
                "panel.html": hija() + "{% block panel %}<div>Ajustes</div>{% endblock %}"},
            "cada rol tiene su hueco": {
                "base.html": "{% if g.usuario == 'ana' %}{% block page_content %}{% endblock %}{% else %}{% block content %}{% endblock %}{% endif %}",
                "panel.html": hija(), "otra.html": hija("page_content")},
            "hueco solo del administrador": {
                "base.html": "{% if g.usuario.es_admin %}{% block content %}{% endblock %}{% else %}{% block page_content %}{% endblock %}{% endif %}",
                "panel.html": hija(), "otra.html": hija("page_content")},
            "bloque que depende de los datos": {
                "base.html": "<nav></nav>{% if cosas %}{% block content %}{% endblock %}{% else %}{% block vacio %}{% endblock %}{% endif %}",
                "panel.html": hija()},
            "extends con variable": {"base.html": "x", "panel.html": "{% extends layout %}{% block content %}<div>a</div>{% endblock %}"},
            "extends condicional": {
                "base.html": "x", "panel.html": "{% if not cosas %}{% extends 'base.html' %}{% endif %}{% block content %}<div>a</div>{% endblock %}"},
            "bloque que se usa con self": {
                "base.html": "<h1>{% block content %}{% endblock %}</h1>",
                "panel.html": hija(dentro="{{ self.migas() }}<div>a</div>") + "{% block migas %}<ul><li>a</li></ul>{% endblock %}"},
            "bloque nuevo dentro de otro": {
                "base.html": "{% block content %}{% endblock %}",
                "panel.html": hija(dentro="<div>{% block tabla %}<table></table>{% endblock %}</div>")},
            "macros y título sin etiquetas": {
                "base.html": "{% block content %}{% endblock %}",
                "panel.html": "{% extends 'base.html' %}{% macro fila(x) %}<div>{{ x }}</div>{% endmacro %}"
                              "{% block content %}{{ fila(1) }}{% endblock %}{% block titulo %}Panel{% endblock %}"},
            "la base de tres niveles": {
                "base.html": "{% block body %}{% endblock %}", "marco.html": hija("body", dentro="<nav></nav>{% block content %}{% endblock %}"),
                "panel.html": hija(base="marco.html")},
        }
        for caso, plantillas in casos.items():
            with self.subTest(caso):
                shutil.rmtree(self.dir / "templates", ignore_errors=True)
                paginas = [n for n in plantillas if n not in ("base.html", "marco.html")]
                self.assertEqual(self.tirados(plantillas, *paginas), [], caso)

    def test_solo_un_titulo_y_un_parrafo_tambien_es_quedarse_en_blanco(self):
        """m4325: sin <div> ni <table> salía solo un aviso y 0 errores, con la pantalla vacía."""
        solo_texto = "<h1>Ventas</h1><p>{{ 'Hoy' }}</p>"
        casos = {
            "bloque que no existe": {"base.html": "<nav></nav>{% block content %}{% endblock %}",
                                     "ventas.html": hija("contenido", dentro=solo_texto)},
            "con el título de la pestaña sí puesto": {
                "base.html": "<title>{% block titulo %}{% endblock %}</title><body>{% block content %}{% endblock %}</body>",
                "ventas.html": hija("contenido", dentro=solo_texto) + "{% block titulo %}Ventas{% endblock %}"},
            "en la otra rama": {"base.html": BASE, "ventas.html": hija(dentro=solo_texto)},
        }
        for caso, plantillas in casos.items():
            with self.subTest(caso):
                shutil.rmtree(self.dir / "templates", ignore_errors=True)
                tirados = self.tirados(plantillas, "ventas.html")
                self.assertEqual([t["en_blanco"] for t in tirados], [True], tirados)
                inf = verificacion.Informe()
                bloques_tirados.avisar(tirados, inf, "app.py")
                self.assertEqual(len(inf.errores), 1)

    def test_si_algo_suyo_si_se_ve_lo_perdido_es_solo_un_aviso(self):
        base = "<nav></nav>{% block content %}{% endblock %}"
        casos = {
            "el contenido sale y se pierde un párrafo": hija(dentro="<h1>Ventas</h1>") + "{% block pie %}<p>nota</p>{% endblock %}",
            "el contenido es solo un dato": hija(dentro="{{ 1 + 1 }}") + "{% block pie %}<p>nota</p>{% endblock %}",
            "se pierde un script con datos dentro": hija("guiones", dentro="<script>var x = {{ 1 }};</script>"),
        }
        for caso, panel in casos.items():
            with self.subTest(caso):
                tirados = self.tirados({"base.html": base, "panel.html": panel}, "panel.html")
                self.assertEqual([t["en_blanco"] for t in tirados], [False], tirados)
                (self.dir / "templates" / "panel.html").unlink()
        # con la otra rama igual: la pantalla ya enseña lo suyo y el párrafo de sin sesión se queda para sin sesión
        panel = hija("page_content") + "{% block content %}<p>Regístrate</p>{% endblock %}"
        self.assertEqual(self.tirados({"base.html": BASE, "panel.html": panel}, "panel.html"), [])

    def test_sin_haber_entrado_no_se_dice_que_con_sesion_sale_en_blanco(self):
        base = "{% if g.usuario %}{% block content %}{% endblock %}{% else %}{% block main %}{% endblock %}{% endif %}"
        self.assertEqual(self.tirados({"base.html": base, "publico/catalogo.html": hija()}, "publico/catalogo.html"), [])

    def test_vigilar_no_cambia_lo_que_se_pinta(self):
        plantillas = {
            "base.html": "{% block a %}A{% endblock %}|{% block b %}{% endblock %}|{% block c required %}{% endblock %}|{% include 'trozo.html' %}",
            "trozo.html": "{% block t %}trozo{% endblock %}",
            "macros.html": "{% macro m(x) %}[{{ x }}]{% endmacro %}",
            "medio.html": "{% extends 'base.html' %}{% block a %}medio {{ super() }}{% endblock %}",
            "panel.html": "{% extends 'medio.html' %}{% from 'macros.html' import m %}{% block a %}hoja {{ super() }} {{ super.super() }}{% endblock %}"
                          "{% block b %}{{ self.a() }}{% for i in [1, 2] %}{% block fila scoped %}{{ i }}{% endblock %}{% endfor %}{% endblock %}"
                          "{% block c %}{% from 'macros.html' import m %}{{ m('c') }}{% endblock %}",
        }
        sin, _ = self.pintar(plantillas, ["panel.html"], vigilar=False)
        con, tirados = self.pintar(plantillas, ["panel.html"])
        self.assertEqual(con, sin)
        self.assertIn("hoja medio A A|hoja medio A A12|[c]|trozo", con["panel.html"])
        self.assertEqual(tirados, [])


WEB = r'''from flask import Flask, g, render_template, session

app = Flask(__name__)
app.secret_key = "x"


@app.before_request
def quien():
    g.usuario, session["user_id"] = "ana", 1


@app.route("/")
def inicio():
    return render_template("panel.html")


app.run(port=5000)
'''


@unittest.skipUnless(PY_FLASK, "sin un Python con Flask")
@unittest.skipUnless(CONECTADO, "el recorrido aún no usa agente/bloques_tirados.py")
class ConLaWeb(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="test_bloques_web_"))
        (self.dir / "templates").mkdir()
        (self.dir / "app.py").write_text(WEB, encoding="utf-8")

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def plantilla(self, bloque):
        (self.dir / "templates" / "base.html").write_text(BASE, encoding="utf-8")
        (self.dir / "templates" / "panel.html").write_text(hija(bloque), encoding="utf-8")

    def test_verificar_lo_dice(self):
        self.plantilla("content")
        inf = verificacion.Informe()
        verificacion.probar_web(self.dir, self.dir / "app.py", PY_FLASK, inf)
        self.assertEqual(len([e for e in inf.errores if "SIN SU CONTENIDO" in e]), 1, inf.errores)

    def test_bien_escrita_no_dice_nada(self):
        self.plantilla("page_content")
        r = recorrido_web.recorrer(self.dir / "app.py", PY_FLASK, [])
        self.assertEqual((r["errores"], r["bloques_tirados"]), ([], []))


if __name__ == "__main__":
    unittest.main()
