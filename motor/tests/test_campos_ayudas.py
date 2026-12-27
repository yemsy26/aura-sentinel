"""verificar ve los campos que se piden con las ayudas de la base (`texto(request.form.get("puesto"), "puesto")`) y con el GET y el POST en dos funciones
de la misma URL (m4331: el taller no dejaba crear órdenes ni empleados desde la pantalla y el chequeo encontraba 0)."""
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agente.recorrido_web import campos_sin_formulario

AYUDAS = (Path(__file__).resolve().parent.parent / "agente" / "bases" / "negocio" / "nucleo" / "formulario.py").read_text(encoding="utf-8")
RUTAS = '''from flask import Blueprint, redirect, render_template, request, url_for
from nucleo.formulario import dinero, fecha, identificador, numero, opcion, positivo, texto

bp = Blueprint("empleados", __name__)


@bp.route("/empleados/nuevo")
def empleado_nuevo():
    return render_template("empleado_form.html")


@bp.route("/empleados/nuevo", methods=["POST"])
def crear_empleado():
    datos = {"nombre": texto(request.form.get("nombre"), "nombre"),
             CAMPO
             }
    return redirect(url_for("empleados.empleado_nuevo"))
'''
HTML = '<form method="post">\n  <input name="nombre">\n</form>'


class Ayudas(unittest.TestCase):
    def setUp(self):
        self.raiz = Path(tempfile.mkdtemp(prefix="test_campos_ayudas_"))
        self.addCleanup(shutil.rmtree, self.raiz, ignore_errors=True)

    def campos(self, linea: str, html: str = HTML, ayudas: str = AYUDAS) -> list[str]:
        for ruta, contenido in {"nucleo/formulario.py": ayudas, "propio/empleados.py": RUTAS.replace("CAMPO", linea),
                                "plantillas/empleado_form.html": html}.items():
            destino = self.raiz / ruta
            destino.parent.mkdir(parents=True, exist_ok=True)
            destino.write_text(contenido, encoding="utf-8")
        return [h["campo"] for h in campos_sin_formulario(self.raiz)]

    def test_cada_ayuda_que_rechaza_el_vacio(self):
        for linea in ('"v": texto(request.form.get("puesto"), "puesto")', '"v": dinero(request.form.get("puesto"), "salario")',
                      '"v": positivo(request.form.get("puesto", 0), "stock")', '"v": numero(request.form.get("puesto"), "horas")',
                      '"v": identificador(request.form.get("puesto"), "puesto")', '"v": fecha(request.form.get("puesto"), "fecha")',
                      '"v": opcion(request.form.get("puesto"), "tipo", ("a", "b"))'):
            with self.subTest(linea):
                self.assertEqual(self.campos(linea), ["puesto"])

    def test_las_opcionales_no_avisan(self):
        for linea in ('"v": texto(request.form.get("notas"), "notas", obligatorio=False)', '"v": texto(request.form.get("notas"), "notas", False)',
                      '"v": dinero(request.form.get("monto"), "monto", vacio=0)', '"v": numero(request.form.get("horas"), "horas", 0, 10, 0)',
                      '"v": texto(request.form.get("unidad", "pieza"), "unidad")', '"v": dinero(request.form.get("salario", "0"), "salario")',
                      '"v": texto(request.form.get("unidad") or "pieza", "unidad")',
                      '"v": texto(request.form.get("notas"), "notas") if request.form.get("notas") else ""'):
            with self.subTest(linea):
                self.assertEqual(self.campos(linea), [])

    def test_con_el_campo_en_el_formulario_no_avisa(self):
        self.assertEqual(self.campos('"v": texto(request.form.get("puesto"), "puesto")',
                                     '<form method="post"><input name="nombre"><input name="puesto"></form>'), [])

    def test_una_funcion_del_mismo_nombre_que_no_rechaza_no_cuenta(self):
        propia = 'def texto(valor, campo):\n    return str(valor or "")\n'
        self.assertEqual(self.campos('"v": texto(request.form.get("puesto"), "puesto")', ayudas=propia), [])

    def test_url_for_de_la_pantalla_lleva_al_post_de_la_misma_url(self):
        self.assertEqual(self.campos('"v": texto(request.form.get("puesto"), "puesto")',
                                     '<form method="post" action="{{ url_for(\'empleados.empleado_nuevo\') }}"><input name="nombre"></form>'), ["puesto"])

    def test_una_ayuda_propia_que_acepta_el_vacio_por_algun_camino_no_avisa(self):
        # la revisión: bastaba con que la ayuda tuviera algún `raise` para darla por obligatoria
        solo_maximo = ('def numero(valor, campo, maximo=10):\n    n = float(valor or 0)\n    if n > maximo:\n'
                       '        raise ValueError(campo)\n    return n\n')
        fecha_o_nada = ('from datetime import date\n\ndef fecha(valor, campo):\n    if not valor:\n        return None\n    try:\n'
                        '        return date.fromisoformat(valor)\n    except ValueError:\n        raise ValueError(campo)\n')
        for nombre, propia in (("numero", solo_maximo), ("fecha", fecha_o_nada)):
            with self.subTest(nombre):
                self.assertEqual(self.campos(f'"v": {nombre}(request.form.get("puesto"), "puesto")', ayudas=propia), [])

    def test_una_ayuda_propia_que_siempre_rechaza_el_vacio_avisa(self):
        propia = 'def texto(valor, campo):\n    limpio = (valor or "").strip()\n    if not limpio:\n        raise ValueError(campo)\n    return limpio\n'
        self.assertEqual(self.campos('"v": texto(request.form.get("puesto"), "puesto")', ayudas=propia), ["puesto"])

    def test_los_campos_que_pone_la_plantilla_hija_en_un_bloque(self):
        for ruta, contenido in {"plantillas/formulario.html": '<form method="post" action="{{ url_for(\'empleados.empleado_nuevo\') }}">\n<input name="nombre">\n'
                                '{% block campos %}{% endblock %}\n</form>'}.items():
            (self.raiz / ruta).parent.mkdir(parents=True, exist_ok=True)
            (self.raiz / ruta).write_text(contenido, encoding="utf-8")
        hija = '{% extends "formulario.html" %}{% block campos %}<input name="puesto">{% endblock %}'
        self.assertEqual(self.campos('"v": texto(request.form.get("puesto"), "puesto")', hija), [])
        self.assertEqual(self.campos('"v": texto(request.form.get("sueldo"), "sueldo")', hija), ["sueldo"])

    def test_tras_el_camino_de_editar_los_campos_del_alta_no_se_exigen(self):
        rutas = '''from flask import Flask, redirect, render_template, request
from nucleo.formulario import numero, texto
app = Flask(__name__)


@app.route("/productos/nuevo", methods=["GET", "POST"])
@app.route("/productos/<int:pid>/editar", methods=["GET", "POST"])
def producto(pid=None):
    if request.method == "POST":
        nombre = texto(request.form.get("nombre"), "nombre")
        if pid:
            actualizar(pid, nombre)
            return redirect("/")
        stock = numero(request.form.get("stock"), "stock")
    return render_template("producto.html", pid=pid)
'''
        html = '<form method="post"><input name="nombre">{% if not pid %}{% endif %}</form>'
        self.assertEqual(self.archivos({"propio/productos.py": rutas, "plantillas/producto.html": html}), [])

    def test_el_rechazo_que_vuelve_no_es_otro_camino(self):
        linea = '"v": 1}\n    if not datos:\n        return redirect("/")\n    datos = {"v": texto(request.form.get("puesto"), "puesto")'
        self.assertEqual(self.campos(linea), ["puesto"])

    def test_una_variable_a_la_que_se_pone_un_valor_si_llega_vacia(self):
        rutas = RUTAS.replace('    datos = {', '    cuando = request.form.get("cuando")\n    if not cuando:\n        cuando = "2026-01-01"\n'
                              '    fecha(cuando, "fecha")\n    datos = {').replace("CAMPO", "")
        self.assertEqual(self.archivos({"propio/empleados.py": rutas, "plantillas/empleado_form.html": HTML}), [])

    def test_url_for_con_el_mismo_nombre_en_dos_blueprints(self):
        otro = '''from flask import Blueprint, redirect, request
bp = Blueprint("compras", __name__)


@bp.route("/compras/<int:cid>/anular", methods=["POST"])
def anular(cid):
    return redirect("/")
'''
        ventas = '''from flask import Blueprint, redirect, render_template, request
from nucleo.formulario import texto
bp = Blueprint("ventas", __name__)


@bp.route("/ventas/<int:vid>")
def detalle(vid):
    return render_template("detalle.html")


@bp.route("/ventas/<int:vid>/anular", methods=["POST"])
def anular(vid):
    texto(request.form.get("motivo"), "motivo")
    return redirect("/")
'''
        html = '<form method="post" action="{{ url_for(\'ventas.anular\', vid=1) }}"><button>Anular</button></form>'
        self.assertEqual(self.archivos({"propio/compras.py": otro, "propio/ventas.py": ventas, "plantillas/detalle.html": html}), ["motivo"])

    def guardar(self, cuerpo: str, html: str = HTML) -> list[str]:
        """Una ruta que pinta el formulario y lo recibe; «cuerpo» es lo que hace con el POST."""
        rutas = ('from flask import Flask, flash, redirect, render_template, request\napp = Flask(__name__)\n\n\n'
                 '@app.route("/p", methods=["GET", "POST"])\ndef p():\n    if request.method == "POST":\n'
                 + "".join(f"        {linea}\n" for linea in cuerpo.splitlines()) + '    return render_template("p.html")\n')
        return self.archivos({"propio/p.py": rutas, "plantillas/p.html": html})

    def test_la_rama_que_da_de_alta_y_vuelve_no_es_un_rechazo(self):
        # m4329: `if not pid: INSERT; return` y si no, editar: el formulario de alta no manda el id, y está bien
        cuerpo = ('pid = request.form.get("id")\nnombre = request.form.get("nombre")\nif not pid:\n    HACE\n    return redirect("/p")\n'
                  'db.execute("UPDATE p SET nombre = ? WHERE id = ?", (nombre, pid))')
        for hace in ('db.execute("INSERT INTO p (nombre) VALUES (?)", (nombre,))', 'nuevo = crear(nombre)\n    db.session.commit()', 'nuevo = crear(nombre)\n    flash("Creado", "success")',
                     'crear(nombre)'):
            with self.subTest(hace):
                self.assertEqual(self.guardar(cuerpo.replace("HACE", hace)), [])
        self.assertEqual(self.guardar(cuerpo.replace("HACE", 'flash("Elige un producto")')), ["id"])

    def test_la_rama_que_borra_avisa_con_danger_y_vuelve_no_es_un_rechazo(self):
        html = '<form method="post"><input name="borrar" value="1"></form>'  # la fila de la lista: solo borra
        cuerpo = ('if request.form.get("borrar"):\n    HACE\n    flash("Cliente eliminado", "danger")\n    return redirect("/p")\n'
                  'nombre = request.form["nombre"]')
        for hace in ('db.execute("DELETE FROM c WHERE id = ?", (request.form["borrar"],))', 'borrar(request.form["borrar"])',
                     'session.pop("c", None)', 'del session["c"]', 'db.session.commit()'):
            with self.subTest(hace):
                self.assertEqual(self.guardar(cuerpo.replace("HACE", hace), html), [])
        # la que solo avisa sigue siendo un rechazo: lo de después se lee
        self.assertEqual(self.guardar('if request.form.get("nombre") == "admin":\n    flash("Reservado", "danger")\n    return redirect("/p")\n'
                                      'correo = request.form["correo"]'), ["correo"])

    def test_repetido_o_vacio_que_vuelve_sin_guardar_no_es_otro_camino(self):
        for rechazo in ('existe = db.execute("SELECT 1 FROM p WHERE c = ?", (request.form["nombre"],)).fetchone()\nif existe:',
                        'existe = P.query.filter_by(nombre=request.form["nombre"]).first()\nif existe is not None:',
                        'nombre = request.form.get("nombre", "").strip()\nif nombre == "":',
                        'nombre = request.form.get("nombre")\nif nombre is None:'):
            with self.subTest(rechazo):
                self.assertEqual(self.guardar(f'{rechazo}\n    flash("Revisa el dato")\n    return redirect("/p")\n'
                                              'stock = request.form["stock"]'), ["stock"])

    def test_si_lo_encontrado_se_actualiza_los_campos_del_alta_no_se_exigen(self):
        self.assertEqual(self.guardar('actual = db.execute("SELECT 1 FROM p WHERE id = ?", (request.form.get("id"),)).fetchone()\n'
                                      'if actual:\n    db.execute("UPDATE p SET n = ?", (request.form["nombre"],))\n    db.commit()\n'
                                      '    return redirect("/p")\nstock = request.form["stock"]'), [])

    def test_una_clave_o_una_comparacion_en_jinja_no_es_el_campo(self):
        cuerpo = 'nombre = request.form["nombre"]\nrol = request.form["rol"]'
        usa = ('{% if session.get("rol") and "rol" in session %}{{ session["nombre"] }}{% endif %}<a href="{{ url_for(\'rol\') }}">x</a>'
               "{% if 'nombre' == modo or modo != 'rol' %}{% endif %}{% for c in filas %}{{ c['nombre'] }} {{ c.datos['rol'] }}{% endfor %}")
        self.assertEqual(self.guardar(cuerpo, '<form method="post"></form>' + usa), ["nombre", "rol"])
        # el campo que pinta una macro sí cuenta, aunque su valor salga de una clave
        self.assertEqual(self.guardar(cuerpo, '<form method="post">{{ campo("Nombre", "nombre", fila["x"]) }}</form>' + usa), ["rol"])

    def test_el_name_de_otro_formulario_no_es_del_que_envia(self):
        rutas = ('from flask import Flask, render_template, request\napp = Flask(__name__)\n\n\n'
                 '@app.route("/nuevo", methods=["POST"])\ndef nuevo():\n    a, b = request.form["nombre"], request.form["precio"]\n\n\n'
                 '@app.route("/editar", methods=["POST"])\ndef editar():\n    a, b = request.form["nombre"], request.form["precio"]\n\n\n'
                 '@app.route("/")\ndef lista():\n    return render_template("p.html")\n')
        alta = '<form method="post" action="{{ url_for(\'nuevo\') }}"><input name="nombre"></form>\n'
        for otro in ('<form method="post" action="{{ url_for(\'editar\', id=1) }}">CAMPOS</form>', '<form method="post" action="/editar">CAMPOS</form>',
                     '<form method="get">CAMPOS</form>', '<form action="/buscar">CAMPOS</form>'):
            html = alta + otro.replace("CAMPOS", '<input name="nombre"><input name="precio">')
            with self.subTest(otro):
                self.assertEqual(self.archivos({"propio/p.py": rutas, "plantillas/p.html": html}), ["precio"])
        # lo que puede ir con el alta no se quita: un campo suelto, un campo con form="id" o un formulario a la misma ruta
        for resto in ('<input name="precio">', '<form method="get"><input name="precio" form="alta"></form>',
                      '<form method="post" action="{{ url_for(\'nuevo\') }}"><input name="precio"></form>',
                      '<form><input name="precio"><button formmethod="post" formaction="/nuevo">x</button></form>'):
            with self.subTest(resto):
                self.assertEqual(self.archivos({"propio/p.py": rutas, "plantillas/p.html": alta + resto}), [])

    def test_la_plantilla_que_pinta_una_ayuda_del_modulo_tambien_se_mira(self):
        rutas = ('from flask import Flask, render_template, request\napp = Flask(__name__)\n\n\n'
                 'def _pantalla(op):\n    return render_template("p.html", op=op)\n\n\n'
                 'def _entrar():\n    return render_template("entrar.html")\n\n\n'
                 '@app.route("/compra", methods=["GET", "POST"])\ndef compra():\n    if not admin():\n        return _entrar()\n'
                 '    if request.method == "POST":\n        c = request.form["cantidad"]\n    return _pantalla("compra")\n')
        entrar = '<form method="post"><input name="clave"></form>'
        sin, con = '<form method="post"></form>', '<form method="post"><input name="cantidad"></form>'
        self.assertEqual(self.archivos({"propio/p.py": rutas, "plantillas/p.html": sin, "plantillas/entrar.html": entrar}), ["cantidad"])
        self.assertEqual(self.archivos({"propio/p.py": rutas, "plantillas/p.html": con, "plantillas/entrar.html": entrar}), [])
        # una ayuda que pinta una u otra plantilla: no se sabe cuál es la de esta ruta
        dos = rutas.replace('    return render_template("p.html", op=op)', '    if op:\n        return render_template("p.html")\n'
                            '    return render_template("entrar.html")')
        self.assertEqual(self.archivos({"propio/p.py": dos, "plantillas/p.html": con, "plantillas/entrar.html": entrar}), [])

    def test_un_action_sin_numero_no_va_a_la_ruta_de_int(self):
        rutas = ('from flask import Flask, render_template, request\napp = Flask(__name__)\n\n\n'
                 '@app.route("/productos/nuevo", methods=["POST"])\ndef nuevo():\n    a = request.form.get("nombre", "")\n\n\n'
                 '@app.route("/productos/<int:id>", methods=["GET", "POST"])\ndef editar(id):\n    if request.method == "POST":\n'
                 '        a, b = request.form["nombre"], request.form["stock"]\n    return render_template("editar.html")\n\n\n'
                 '@app.route("/")\ndef lista():\n    return render_template("p.html")\n')
        alta = '<form method="post" action="/productos/nuevo"><input name="nombre"></form>'
        editar = '<form method="post"><input name="nombre"><input name="stock"></form>'
        for regla in ("<int:id>", "<id>"):  # «nuevo» no es un int, y la regla fija gana a la que lleva <>
            with self.subTest(regla):
                self.assertEqual(self.archivos({"propio/p.py": rutas.replace("<int:id>", regla), "plantillas/p.html": alta,
                                                "plantillas/editar.html": editar}), [])
        # control: con un número, el formulario sí es de la de editar
        self.assertEqual(self.archivos({"propio/p.py": rutas, "plantillas/p.html": alta.replace("nuevo", "3"),
                                        "plantillas/editar.html": editar}), ["stock"])

    def dos_pantallas(self, cuerpo: str, alta: str, otra: str) -> list[str]:
        """El alta en alta.html y el otro formulario en otra.html, cada uno en su pantalla, los dos contra /guardar."""
        rutas = ('from flask import Flask, flash, redirect, render_template, request\napp = Flask(__name__)\n\n\n'
                 '@app.route("/")\ndef a():\n    return render_template("alta.html")\n\n\n'
                 '@app.route("/otra")\ndef b():\n    return render_template("otra.html")\n\n\n'
                 '@app.route("/guardar", methods=["POST"])\ndef guardar():\n' + "".join(f"    {linea}\n" for linea in cuerpo.splitlines()))
        abre = '<form method="post" action="{{ url_for(\'guardar\') }}">'
        return self.archivos({"propio/p.py": rutas, "plantillas/alta.html": f"{abre}{alta}</form>", "plantillas/otra.html": f"{abre}{otra}</form>"})

    def test_la_rama_que_edita_y_vuelve_con_otra_condicion(self):
        alta, editar = '<input name="nombre"><input name="stock">', '<input name="id" value="1"><input name="nombre">'
        cuerpo = ('nombre = request.form["nombre"]\npid = request.form.get("id")\nif CONDICION:\n'
                  '    db.execute("UPDATE p SET n = ? WHERE id = ?", (nombre, pid))\n    db.commit()\n    return redirect("/")\n'
                  'stock = request.form["stock"]')
        for condicion in ("pid and pid.isdigit()", "int(pid or 0) > 0", 'pid is not None and pid != ""', '"id" in request.form'):
            with self.subTest(condicion):
                self.assertEqual(self.dos_pantallas(cuerpo.replace("CONDICION", condicion), alta, editar), [])
        # controles: al alta sin «stock» se le sigue pidiendo, y la rama que no guarda no es otro camino
        self.assertEqual(self.dos_pantallas(cuerpo.replace("CONDICION", '"id" in request.form'), '<input name="nombre">', editar), ["stock"])
        self.assertEqual(self.dos_pantallas('pid = request.form.get("id")\nif pid and not pid.isdigit():\n    flash("Id no válido")\n'
                                            '    return redirect("/")\nstock = request.form["stock"]', '<input name="nombre">', editar), ["stock", "stock"])

    def test_la_rama_que_borra_por_su_boton_y_al_alta_se_le_sigue_pidiendo(self):
        borrar = '<input name="id" value="1"><button name="eliminar" value="1">Eliminar</button>'
        for condicion, alta, otra in (('"eliminar" in request.form', '<input name="nombre">', borrar),
                                      ('request.form["accion"] == "eliminar"', '<input type="hidden" name="accion" value="crear"><input name="nombre">',
                                       '<input name="id" value="1"><input type="hidden" name="accion" value="eliminar">')):
            cuerpo = (f'if {condicion}:\n    db.execute("DELETE FROM c WHERE id = ?", (request.form["id"],))\n    db.commit()\n'
                      '    return redirect("/")\nnombre = request.form["nombre"]')
            with self.subTest(condicion):
                self.assertEqual(self.dos_pantallas(cuerpo, alta, otra), [])
                self.assertEqual(self.dos_pantallas(cuerpo + '\nstock = request.form["stock"]', alta, otra), ["stock"])
        alta = ('if "eliminar" not in request.form:\n    db.execute("INSERT INTO c (n) VALUES (?)", (request.form["nombre"],))\n    db.commit()\n'
                '    return redirect("/")\ndb.execute("DELETE FROM c WHERE id = ?", (request.form["id"],))')
        self.assertEqual(self.dos_pantallas(alta, '<input name="nombre">', borrar), [])

    def archivos(self, contenidos: dict) -> list[str]:
        for ruta, contenido in {"nucleo/formulario.py": AYUDAS, **contenidos}.items():
            destino = self.raiz / ruta
            destino.parent.mkdir(parents=True, exist_ok=True)
            destino.write_text(contenido, encoding="utf-8")
        return [h["campo"] for h in campos_sin_formulario(self.raiz)]


if __name__ == "__main__":
    unittest.main()
