"""La pantalla y la ruta no dicen lo mismo de un rol, y campos que nacen escondidos (panadería reparada de la m4317)."""
import tempfile
import unittest
from pathlib import Path

from agente.acabado import acabado
from agente.proyecto import Informe

GUARDA = '''from functools import wraps
from flask import abort, session, redirect


def rol_required(*roles):
    def decorador(vista):
        @wraps(vista)
        def dentro(*a, **k):
            user = session.get("user")
            if user["rol"] not in roles:
                abort(403)
            return vista(*a, **k)
        return dentro
    return decorador


def rol_requerido(*roles):
    return rol_required(*roles)


def admin_required(vista):
    return rol_required("dueno")(vista)
'''
RUTAS = '''from flask import Flask, render_template, jsonify, request, session
from auth import admin_required, rol_requerido
app = Flask(__name__)


@app.route("/")
def inicio():
    return render_template("inicio.html", user=session["user"])


@app.route("/produccion")
@rol_requerido("dueno", "encargado", "panadero")
def produccion():
    return render_template("produccion.html", user=session["user"])


@app.route("/cierres")
@rol_requerido("dueno", "encargado", "cajero")
def cierres():
    return render_template("cierres.html", user=session["user"])


@app.route("/inventario")
def inventario():
    return render_template("inventario.html", user=session["user"])


@app.route("/api/ingredientes/<int:iid>", methods=["PUT"])
@admin_required
def editar_ingrediente(iid):
    return jsonify(request.get_json())
'''
USUARIOS = '<select name="rol">' + "".join(f'<option value="{r}">{r}</option>' for r in ("dueno", "encargado", "panadero", "cajero")) + "</select>"
BASE = """<nav><a href="/">Inicio</a><a href="/inventario">Inventario</a>
{% if user.rol in ('dueno', 'encargado', 'panadero') %}<a href="/produccion">Producción</a>{% endif %}
{% if user.rol != 'panadero' %}<a href="/cierres">Cierres</a>{% endif %}</nav>{% block c %}{% endblock %}"""
HIJA = '{% extends "base.html" %}{% block c %}<p>Nada</p>{% endblock %}'
INVENTARIO = """{% extends "base.html" %}{% block c %}
{% if user.rol == 'dueno' %}
<button onclick="reponer(3)">Reponer</button>
{% endif %}
<script>
async function reponer(id) {
  await fetchAPI('/api/ingredientes/' + id, { method: 'PUT', body: JSON.stringify({ stock: 5 }) });
}
</script>{% endblock %}"""


class Base(unittest.TestCase):
    def informe(self, **cambios):
        archivos = {"auth.py": GUARDA, "app.py": RUTAS, "templates/base.html": BASE, "templates/usuarios.html": USUARIOS,
                    "templates/inicio.html": HIJA, "templates/produccion.html": HIJA, "templates/cierres.html": HIJA,
                    "templates/inventario.html": INVENTARIO}
        for nombre, texto in cambios.items():
            archivos["app.py" if nombre == "app" else "auth.py" if nombre == "auth" else f"templates/{nombre}.html"] = texto
        with tempfile.TemporaryDirectory() as d:
            for nombre, texto in archivos.items():
                p = Path(d) / nombre
                p.parent.mkdir(exist_ok=True)
                p.write_text(texto, encoding="utf-8")
            inf = Informe()
            acabado(Path(d), Path(d), inf)
        return [e for e in inf.errores if "le enseña a" in e or "nace escondido" in e], [a for a in inf.avisos if "puede entrar en" in a]


class TestPermisos(Base):
    def test_si_coinciden_no_dice_nada(self):
        self.assertEqual(self.informe(), ([], []))

    def test_menu_con_una_pagina_prohibida(self):
        errores, _ = self.informe(base=BASE.replace("{% if user.rol in ('dueno', 'encargado', 'panadero') %}", "{% if user %}"))
        self.assertEqual(len(errores), 1, errores)
        self.assertIn("base.html:2 le enseña a «cajero»", errores[0])
        self.assertIn("/produccion", errores[0])

    def test_menu_que_no_ensena_lo_que_la_ruta_deja(self):
        errores, avisos = self.informe(base=BASE.replace("user.rol != 'panadero'", "user.rol in ['dueno', 'encargado']"))
        self.assertEqual(errores, [])
        self.assertEqual(len(avisos), 1, avisos)
        self.assertIn("«cajero» puede entrar en /cierres", avisos[0])

    def test_boton_que_la_ruta_rechaza(self):
        errores, _ = self.informe(inventario=INVENTARIO.replace("user.rol == 'dueno'", "user.rol in ('dueno', 'encargado')"))
        self.assertEqual(len(errores), 1, errores)
        self.assertIn("le enseña a «encargado»", errores[0])
        self.assertIn("PUT /api/ingredientes/<int:iid>", errores[0])

    def test_url_for_y_else(self):
        base = BASE.replace("/produccion\"", "{{ url_for('produccion') }}\"").replace("{% if user.rol in ('dueno', 'encargado', 'panadero') %}", "{% if user.rol == 'dueno' %}x{% else %}")
        errores, _ = self.informe(base=base)
        self.assertEqual(len(errores), 1, errores)
        self.assertIn("«cajero»", errores[0])
        self.assertNotIn("«dueno» algo", errores[0])

    def test_el_rol_guardado_en_una_variable(self):
        puesta = "{% set manda = user.rol in ('dueno', 'encargado') %}"
        bien = puesta + BASE.replace("user.rol in ('dueno', 'encargado', 'panadero')", "manda or user.rol == 'panadero'")
        self.assertEqual(self.informe(base=bien)[0], [])
        errores, _ = self.informe(inventario=INVENTARIO.replace("{% if user.rol == 'dueno' %}", puesta + "{% if manda %}"))
        self.assertEqual(len(errores), 1, errores)
        self.assertIn("le enseña a «encargado»", errores[0])
        solo = "{% set jefe = user.rol == 'dueno' %}{% if jefe %}"
        self.assertEqual(self.informe(inventario=INVENTARIO.replace("{% if user.rol == 'dueno' %}", solo)), ([], []))

    def test_permiso_calculado_no_se_juzga(self):
        self.assertEqual(self.informe(base=BASE.replace("user.rol in ('dueno', 'encargado', 'panadero')", "puede_producir"))[0], [])

    def test_rol_mirado_en_el_javascript_no_se_juzga(self):
        base = BASE.replace("{% if user.rol in ('dueno', 'encargado', 'panadero') %}", "{% if user %}")
        self.assertEqual(self.informe(base=base + "<script>if (cuenta.rol === 'cajero') esconder();</script>"), ([], []))

    def test_comprobacion_dentro_de_la_ruta(self):
        app = RUTAS.replace('@rol_requerido("dueno", "encargado", "panadero")\ndef produccion():\n',
                            'def produccion():\n    if session["rol"] not in ("dueno", "panadero"):\n        return "Sin permiso", 403\n')
        errores, _ = self.informe(app=app)
        self.assertEqual(len(errores), 1, errores)
        self.assertIn("«encargado»", errores[0])

    def test_el_rol_de_una_fila_no_es_el_de_quien_mira(self):
        inicio = "{% extends 'base.html' %}{% block c %}{% for u in usuarios %}{% if u.rol == 'cajero' %}<a href='/'>x</a>{% endif %}{% endfor %}{% endblock %}"
        self.assertEqual(self.informe(inicio=inicio), ([], []))


ESCONDIDO = """<select id="tipo"><option value="producto">Producto</option><option value="ingrediente">Ingrediente</option></select>
<div class="campo" id="campo-producto" style="display:none;"><select name="producto_id"></select></div>
<div class="campo" id="campo-ingrediente" style="display:none;"><select name="ingrediente_id"></select></div>
<script>
var tipo = document.getElementById('tipo');
if (tipo) {
  tipo.addEventListener('change', function() {
    const t = this.value;
    document.getElementById('campo-producto').style.display = t === 'producto' ? 'block' : 'none';
    document.getElementById('campo-ingrediente').style.display = t === 'ingrediente' ? 'block' : 'none';
  });
}
</script>"""
CON_FUNCION = """<select id="tipo" onchange="cambia()"><option value="domicilio">Domicilio</option><option value="local">Local</option></select>
<div id="direccion" style="display: none"><input name="direccion"></div>
<script>
function cambia() {
  const caja = document.getElementById('direccion');
  if (document.getElementById('tipo').value === 'domicilio') { caja.style.display = 'block'; } else { caja.style.display = 'none'; }
}
</script>"""


class TestPuede(Base):
    """La base pinta con {% if puede('…') %}: esos roles y siempre el dueño."""

    def con(self, menu: str, boton: str):
        return self.informe(
            app=RUTAS.replace("dueno", "admin"),
            auth=GUARDA.replace("dueno", "admin").replace('if user["rol"] not in roles:', 'if user["rol"] != "admin" and user["rol"] not in roles:'),
            usuarios=USUARIOS.replace("dueno", "admin"),
            base=BASE.replace("dueno", "admin").replace("user.rol in ('admin', 'encargado', 'panadero')", menu),
            inventario=INVENTARIO.replace("user.rol == 'dueno'", boton))

    def test_coincide_con_la_ruta(self):
        self.assertEqual(self.con("puede('encargado', 'panadero')", "puede()"), ([], []))

    def test_boton_que_la_ruta_rechaza(self):
        errores, _ = self.con("puede('encargado', 'panadero')", "puede('encargado')")
        self.assertEqual(len(errores), 1, errores)
        self.assertIn("le enseña a «encargado»", errores[0])

    def test_un_permiso_que_no_es_un_rol_no_se_adivina(self):
        self.assertEqual(self.con("puede('encargado', 'panadero')", "puede('ver_costos')"), ([], []))

    def test_la_puede_de_la_app_solo_deja_al_dueno_si_lo_dice(self):
        app = RUTAS.replace("dueno", "admin").replace("@admin_required\ndef editar", '@rol_requerido("encargado")\ndef editar')
        for cuerpo, cuantos in (('return session.get("rol") in roles', 0),
                                ('return session.get("rol") == "admin" or session.get("rol") in roles', 1),
                                ('return session.get("rol") in SIEMPRE or session.get("rol") in roles', 1)):
            with self.subTest(cuerpo):
                auth = GUARDA.replace("dueno", "admin") + f'\n\nSIEMPRE = ("admin",)\n\n\ndef puede(*roles):\n    {cuerpo}\n'
                errores, _ = self.informe(app=app, auth=auth, usuarios=USUARIOS.replace("dueno", "admin"),
                                          base=BASE.replace("dueno", "admin"), inventario=INVENTARIO.replace("user.rol == 'dueno'", "puede('encargado')"))
                self.assertEqual(len(errores), cuantos, errores)


class TestGuardaTrasSalir(Base):
    """m4333: una guarda que va después de un return no es el permiso de toda la ruta."""

    def con(self, antes: str, metodos: str = '["PUT"]'):
        app = RUTAS.replace('methods=["PUT"])\n@admin_required\ndef editar_ingrediente(iid):\n',
                            f'methods={metodos})\n@rol_requerido("dueno", "encargado")\ndef editar_ingrediente(iid):\n{antes}'
                            '    if session["rol"] not in ("dueno",):\n        return "Sin permiso", 403\n')
        return self.informe(app=app, inventario=INVENTARIO.replace("user.rol == 'dueno'", "user.rol in ('dueno', 'encargado')"))[0]

    def test_una_salida_con_exito_antes_de_la_guarda(self):
        for antes, metodos in (('    if request.get_json().get("stock") != 0:\n        return jsonify(guardar(iid))\n', '["PUT"]'),
                               ('    if request.method == "PUT":\n        return jsonify(guardar(iid))\n', '["GET", "PUT"]')):
            with self.subTest(antes):
                self.assertEqual(self.con(antes, metodos), [])

    def test_lo_que_no_es_una_salida_con_exito_no_quita_la_guarda(self):
        for antes, metodos in (("", '["PUT"]'),
                               ('    if request.method == "GET":\n        return jsonify([])\n', '["GET", "PUT"]'),
                               ('    if "user" not in session:\n        return redirect("/login")\n', '["PUT"]'),
                               ('    if buscar(iid) is None:\n        return redirect("/inventario")\n', '["PUT"]'),
                               ('    if iid < 1:\n        return "No existe", 404\n', '["PUT"]')):
            with self.subTest(antes):
                errores = self.con(antes, metodos)
                self.assertEqual(len(errores), 1, errores)
                self.assertIn("le enseña a «encargado»", errores[0])


class TestCampoEscondido(Base):
    def test_el_de_la_opcion_que_ya_viene_elegida(self):
        errores, _ = self.informe(inicio=ESCONDIDO)
        self.assertEqual(len(errores), 1, errores)
        self.assertIn("inicio.html:2 «campo-producto»", errores[0])

    def test_con_funcion_y_if(self):
        errores, _ = self.informe(inicio=CON_FUNCION)
        self.assertEqual(len(errores), 1, errores)
        self.assertIn("«direccion»", errores[0])

    def test_bien_hechos(self):
        for nombre, texto in {
            "se llama al cargar": CON_FUNCION.replace("</script>", "cambia();\n</script>"),
            "lanza el cambio": ESCONDIDO.replace("</script>", "tipo.dispatchEvent(new Event('change'));\n</script>"),
            "primera opción vacía": ESCONDIDO.replace('<option value="producto">', '<option value="">Elige</option><option value="producto">'),
            "la otra viene elegida": CON_FUNCION.replace('<option value="local">', '<option value="local" selected>'),
            "nace a la vista": ESCONDIDO.replace('id="campo-producto" style="display:none;"', 'id="campo-producto"'),
        }.items():
            with self.subTest(nombre):
                self.assertEqual(self.informe(inicio=texto)[0], [])


if __name__ == "__main__":
    unittest.main()
