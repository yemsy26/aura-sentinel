"""Pantallas a las que nada lleva desde el inicio (m4335: el taller recién instalado no dejaba llegar a sus pantallas)."""
import importlib.util
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agente import base_negocio
from agente.recorrido_web import recorrer
from agente.verificacion import accesos_del_proyecto

PY_FLASK = os.environ.get("AURA_PRUEBA_PY_FLASK") or (sys.executable if importlib.util.find_spec("flask") else None)

APP = '''from flask import Flask, redirect, render_template, request, session, url_for

app = Flask(__name__)
app.secret_key = "x"
app.config["MENU"] = []
app.config["MENU"].append(("Reportes", "reportes"))


@app.before_request
def puerta():
    if request.endpoint not in ("entrar", "recuperar", "static") and not session.get("u"):
        return redirect(url_for("entrar"))


@app.route("/entrar", methods=["GET", "POST"])
def entrar():
    if request.form.get("usuario") == "admin" and request.form.get("clave") == "pan123":
        session["u"] = "admin"
        return redirect(url_for("inicio"))
    return render_template("entrar.html")


@app.route("/recuperar")
def recuperar():
    return "<p>recuperar</p>"


@app.route("/")
def inicio():
    return render_template("inicio.html")


@app.route("/productos")
def productos():
    return render_template("vacia.html")


@app.route("/ordenes/<int:numero>")
def orden(numero):
    return "<p><a href='/servicios'>Servicios</a></p>"


@app.route("/servicios")
def servicios():
    return render_template("vacia.html")


@app.route("/clientes")
def clientes():
    return render_template("clientes.html")


@app.route("/clientes/nuevo")
def cliente_nuevo():
    return render_template("vacia.html")


@app.route("/ajustes")
def ajustes():
    return render_template("vacia.html")


@app.route("/reportes")
def reportes():
    return render_template("vacia.html")


@app.route("/buscar")
def buscar():
    return render_template("vacia.html")


@app.route("/avisar", methods=["POST"])
def avisar():
    return redirect(url_for("gracias"))


@app.route("/gracias")
def gracias():
    return render_template("vacia.html")


@app.route("/datos")
def datos():
    return render_template("vacia.html")


@app.route("/exportar")
def exportar():
    return "a;b", 200, {"Content-Type": "text/csv"}


@app.route("/api/estado")
def estado():
    return "<p>bien</p>"


if __name__ == "__main__":
    app.run()
'''

PLANTILLAS = {
    "base.html": '<html><body><nav><a href="{{ url_for(\'inicio\') }}">Inicio</a>'
                 '{% if rol == "gerente" %}<a href="{{ url_for(\'ajustes\') }}">Ajustes</a>{% endif %}</nav>'
                 '{% block cuerpo %}{% endblock %}</body></html>',
    "entrar.html": '<html><body><form method="post"><input name="usuario"><input type="password" name="clave">'
                   '<button>Entrar</button></form></body></html>',
    "inicio.html": '{% extends "base.html" %}{% block cuerpo %}<a href="/productos">Productos</a> <a href="/ordenes/1">Orden</a>'
                   '<form method="get" action="/buscar"><input name="q"><button>Buscar</button></form>'
                   '<form method="post" action="/avisar"><button>Avisar</button></form>'
                   '<button onclick="location.href=\'/datos\'">Datos</button>{% endblock %}',
    "clientes.html": '{% extends "base.html" %}{% block cuerpo %}<a href="/clientes/nuevo">Nuevo</a>{% endblock %}',
    "vacia.html": '{% extends "base.html" %}{% block cuerpo %}<p>nada</p>{% endblock %}',
}

# Una pantalla propia sobre la base de negocio, registrada sin añadirla al menú
PROPIO = '''def registrar(app) -> None:
    from . import taller

    app.register_blueprint(taller.bp)
'''
TALLER = '''from flask import Blueprint, render_template

bp = Blueprint("taller", __name__)


@bp.route("/vehiculos")
def vehiculos():
    return render_template("vehiculos.html")
'''
VEHICULOS = '{% extends "base.html" %}{% block contenido %}<h1>Vehículos</h1>{% endblock %}'


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="test_sin_enlace_"))
        self.addCleanup(shutil.rmtree, self.dir, True)

    def poner(self, nombre: str, texto: str) -> None:
        ruta = self.dir / nombre
        ruta.parent.mkdir(parents=True, exist_ok=True)
        ruta.write_text(texto, encoding="utf-8")


@unittest.skipUnless(PY_FLASK, "sin un Python con Flask")
class PantallasSinEnlace(Base):
    def recorrido(self, mas: str = "") -> str | None:
        self.poner("app.py", APP)
        for nombre, texto in PLANTILLAS.items():
            if nombre == "inicio.html":
                texto = texto.replace("{% endblock %}", mas + "{% endblock %}")
            self.poner("templates/" + nombre, texto)
        return recorrer(self.dir / "app.py", PY_FLASK, [("admin", "pan123")], raiz=self.dir)["sin_enlace"]

    def test_dice_las_que_no_tienen_enlace_y_solo_esas(self):
        frase = self.recorrido() or ""
        nombradas = frase.partition("ningún enlace lleva a ")[2].partition(". Solo abren")[0]
        # /servicios solo se enlaza desde la ficha de una orden, que en un programa recién estrenado no existe
        self.assertEqual(nombradas.split(", "), ["/clientes", "/clientes/nuevo", "/servicios"])
        self.assertIn('app.config["MENU"].append', frase)

    def test_enlazadas_no_dice_nada(self):
        self.assertIsNone(self.recorrido('<a href="/clientes">Clientes</a> <a href="/servicios">Servicios</a>'))

    def test_con_direcciones_armadas_en_javascript_no_acusa(self):
        self.assertIsNone(self.recorrido("<script>location.href = `/${tabla}/${id}`</script>"))


@unittest.skipUnless(PY_FLASK, "sin un Python con Flask")
class SobreLaBaseDeNegocio(Base):
    def recorrido(self) -> str | None:
        r = recorrer(self.dir / "app.py", PY_FLASK, accesos_del_proyecto(self.dir), raiz=self.dir)
        self.assertIsNotNone(r["usuario"])  # sin haber entrado no se mira nada y el None no probaría nada
        return r["sin_enlace"]

    def test_sin_tocar_no_tiene_pantallas_sueltas(self):
        base_negocio.copiar(self.dir)
        self.assertIsNone(self.recorrido())

    def test_una_pantalla_propia_que_no_entra_en_el_menu_se_dice(self):
        base_negocio.copiar(self.dir)
        self.poner("propio/__init__.py", PROPIO)
        self.poner("propio/taller.py", TALLER)
        self.poner("plantillas/vehiculos.html", VEHICULOS)
        self.assertIn("ningún enlace lleva a /vehiculos. ", self.recorrido() or "")


if __name__ == "__main__":
    unittest.main()
