"""Formularios, buscadores, rutas por número, la entrega y el paso dado por hecho (m4332): el fallo y lo parecido que está bien."""
import ast
import shutil
import tempfile
import unittest
from pathlib import Path

from agente.base_negocio import ORIGEN
from agente.herramientas import Herramientas
from agente.plantillas_mal import aviso_sin_hacer, cambios_pedidos, plantillas_mal
from agente.proyecto import Informe

VISTA = """
from flask import Blueprint, render_template, request
from nucleo import datos, formulario
from nucleo.acceso import exige

bp = Blueprint("taller", __name__)


@bp.route("/trabajos/nuevo", methods=["GET", "POST"])
def nuevo():
    if request.method == "POST":
        {lee}
        datos.ejecutar("INSERT INTO trabajos (detalle) VALUES (?)", (valor,))
    return render_template("trabajos_nuevo.html")
"""

PANTALLA = """<form method="post">
  {campo}
  <button>Guardar</button>
</form>
"""


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)

    def escribir(self, ruta: str, texto: str) -> Path:
        p = self.dir / ruta
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(texto, encoding="utf-8")
        return p

    def mirar(self, base: Path | None = None):
        arboles = {p: ast.parse(p.read_text(encoding="utf-8")) for p in sorted(self.dir.rglob("*.py"))}
        sql = [p.read_text(encoding="utf-8") for p in sorted(self.dir.rglob("*.sql"))]
        pantallas = {p: p.read_text(encoding="utf-8") for p in sorted(self.dir.rglob("*")) if p.suffix in (".html", ".js")}
        inf = Informe()
        plantillas_mal(self.dir, base or self.dir / "otra", arboles, sql, pantallas, inf)
        return inf


class TestFormularios(Base):
    def formulario(self, lee: str, campo: str):
        self.escribir("nucleo/formulario.py", (ORIGEN / "nucleo" / "formulario.py").read_text(encoding="utf-8"))
        self.escribir("vistas/taller.py", VISTA.format(lee=lee))
        self.escribir("plantillas/trabajos_nuevo.html", PANTALLA.format(campo=campo))
        return self.mirar()

    def test_texto_largo_que_el_servidor_corta(self):
        inf = self.formulario('valor = formulario.texto(request.form.get("descripcion"), "Descripción")',
                              '<textarea name="descripcion" required></textarea>')
        [error] = inf.errores
        self.assertIn("plantillas", error)
        self.assertIn("«descripcion» (el servidor admite 120, el campo sin límite)", error)

    def test_varias_plantillas_en_un_solo_error(self):
        self.escribir("plantillas/otra.html", PANTALLA.format(campo='<textarea name="descripcion" required></textarea>'))
        self.escribir("propio/otra.py", VISTA.format(lee='valor = formulario.texto(request.form.get("descripcion"), "D")')
                      .replace("/trabajos/nuevo", "/otra").replace("def nuevo", "def otra").replace("trabajos_nuevo", "otra"))
        inf = self.formulario('valor = formulario.texto(request.form.get("descripcion"), "Descripción")',
                              '<textarea name="descripcion" required></textarea>')
        [error] = inf.errores
        self.assertIn("otra.html:2: «descripcion»", error)
        self.assertIn("trabajos_nuevo.html:2: «descripcion»", error)

    def test_maxlength_mayor_que_el_del_servidor(self):
        inf = self.formulario('valor = formulario.texto(request.form.get("nota"), "Nota", obligatorio=False)',
                              '<input type="text" name="nota" maxlength="300">')
        self.assertIn("el campo deja 300", inf.errores[0])

    def test_maxlength_igual_o_menor_esta_bien(self):
        for puesto in ("120", "80", "{{ tope }}"):
            with self.subTest(puesto):
                inf = self.formulario('valor = formulario.texto(request.form.get("descripcion"), "D", obligatorio=False)',
                                      f'<textarea name="descripcion" maxlength="{puesto}"></textarea>')
                self.assertEqual(inf.errores, [])

    def test_limite_amplio_en_el_servidor_o_sin_validador_esta_bien(self):
        for lee in ('valor = formulario.texto(request.form.get("descripcion"), "D", obligatorio=False, maximo=2000)',
                    'valor = request.form.get("descripcion", "").strip()'):
            with self.subTest(lee):
                self.assertEqual(self.formulario(lee, '<textarea name="descripcion"></textarea>').errores, [])

    def test_cada_rama_con_su_limite(self):
        lee = ('if request.form.get("tipo") == "sms":\n'
               '            valor = formulario.texto(request.form.get("nota"), "N", obligatorio=False, maximo=100)\n'
               '        else:\n'
               '            valor = formulario.texto(request.form.get("nota"), "N", obligatorio=False, maximo=300)')
        self.assertEqual(self.formulario(lee, '<textarea name="nota" maxlength="300"></textarea>').errores, [])
        [error] = self.formulario(lee, '<textarea name="nota"></textarea>').errores
        self.assertIn("el servidor admite 300", error)

    def test_un_nombre_corto_no_es_texto_largo(self):
        inf = self.formulario('valor = formulario.texto(request.form.get("nombre"), "Nombre")', '<input name="nombre" required>')
        self.assertEqual((inf.errores, inf.avisos), ([], []))

    def test_obligatorio_sin_required(self):
        inf = self.formulario('valor = formulario.texto(request.form.get("color"), "Color")', '<input name="color">')
        [aviso] = inf.avisos
        self.assertIn("«color»", aviso)
        self.assertIn("required", aviso)

    def test_con_required_u_opcional_o_con_respaldo_no_avisa(self):
        for lee, campo in (('valor = formulario.texto(request.form.get("color"), "C")', '<input name="color" required>'),
                           ('valor = formulario.texto(request.form.get("color"), "C", obligatorio=False)', '<input name="color">'),
                           ('valor = formulario.texto(request.form.get("color") or "rojo", "C")', '<input name="color">'),
                           ('valor = formulario.texto(request.form.get("color"), "C")', '<input name="color" value="azul">'),
                           ('valor = formulario.texto(request.form.get("color"), "C")',
                            '<input name="color" value="{{ x.color if x else \'azul\' }}">')):
            with self.subTest(lee=lee, campo=campo):
                self.assertEqual(self.formulario(lee, campo).avisos, [])

    def test_leido_solo_a_veces_no_avisa(self):
        lee = 'valor = ""\n        if request.form.get("con"):\n            valor = formulario.texto(request.form.get("color"), "C")'
        self.assertEqual(self.formulario(lee, '<input name="color">').avisos, [])

    def test_vacio_en_el_formulario_de_uno_nuevo(self):
        lee = 'valor = formulario.texto(request.form.get("color"), "C")'
        inf = self.formulario(lee, '<input name="color" value="{{ v.color if v else \'\' }}">')
        self.assertIn("«color»", inf.avisos[0])

    def test_un_cero_que_el_servidor_rechaza(self):
        inf = self.formulario('valor = formulario.positivo(request.form.get("minimo"), "Mínimo")',
                              '<input type="number" name="minimo" value="{{ p.minimo if p else 0 }}">')
        self.assertIn("«minimo» sale con un 0", inf.avisos[0])


class TestBuscador(Base):
    JS = """document.querySelectorAll("table[data-filtrable]").forEach((tabla) => {
  const filas = tabla.querySelectorAll("tr[data-nombre]");
  buscador.addEventListener("input", () => {
    const texto = buscador.value.trim().toLowerCase();
    filas.forEach((fila) => { fila.hidden = !fila.dataset.nombre%s.includes(texto); });
  });
});
"""

    def buscar(self, dato: str, en_js: str = ""):
        self.escribir("static/app.js", self.JS % en_js)
        self.escribir("plantillas/lista.html", f'<table data-filtrable><tr data-nombre="{dato}"><td>x</td></tr></table>\n')
        return self.mirar().errores

    def test_el_dato_sin_pasar_a_minusculas(self):
        [error] = self.buscar("{{ c.nombre }}")
        self.assertIn("lista.html:1", error)
        self.assertIn("data-nombre", error)

    def test_bien_puesto_no_dice_nada(self):
        self.assertEqual(self.buscar("{{ c.nombre|lower }}"), [])
        self.assertEqual(self.buscar("{{ c.nombre }}", ".toLowerCase()"), [])
        self.assertEqual(self.buscar("{{ c.id }}"), [])

    def test_un_campo_armado_para_buscar_o_un_estado_no_son_texto_de_persona(self):
        self.assertEqual(self.buscar("{{ c.busca }}"), [])
        self.assertEqual(self.buscar("{{ o.estado }}"), [])
        self.assertEqual(len(self.buscar("{{ o.placa }} {{ o.cliente_nombre }}")), 1)

    def test_el_buscador_de_la_base(self):
        self.escribir("static/app.js", (ORIGEN / "static" / "app.js").read_text(encoding="utf-8"))
        self.escribir("plantillas/lista.html", '<table data-filtrable><tr data-nombre="{{ c.nombre }}"></tr></table>\n')
        self.assertEqual(self.mirar().errores, [])


ESQUEMA = """CREATE TABLE IF NOT EXISTS trabajos (
  id INTEGER PRIMARY KEY,
  sucursal_id INTEGER NOT NULL,
  estado TEXT
);
"""

RUTAS = """
from flask import Blueprint, abort
from flask_login import current_user
from nucleo import datos
from nucleo.acceso import exige
from vistas import de_mi_sucursal

bp = Blueprint("taller", __name__)


@bp.route("/trabajos")
def lista():
    return datos.todos("SELECT * FROM trabajos WHERE sucursal_id = ?", (current_user.sucursal_id,))


@bp.route("/trabajos/<int:trabajo_id>/cerrar", methods=["POST"])
{marca}
def cerrar(trabajo_id):
    {antes}
    datos.ejecutar("UPDATE trabajos SET estado = 'cerrado' WHERE id = ?{filtro}", (trabajo_id{mas}))
    return ""
"""


class TestOtraSucursal(Base):
    def ruta(self, marca='@exige("gerente", "cajero")', antes="pass", filtro="", mas=","):
        self.escribir("propio/esquema.sql", ESQUEMA)
        self.escribir("propio/taller.py", RUTAS.format(marca=marca, antes=antes, filtro=filtro, mas=mas))
        return self.mirar().errores

    def test_por_numero_sin_mirar_la_sucursal(self):
        [error] = self.ruta()
        self.assertIn("cerrar() abren o cambian un registro de «trabajos»", error)

    def test_el_decorador_que_mira_el_rol_no_cuenta(self):
        self.escribir("nucleo/acceso.py", "def exige(*roles):\n    def f(g):\n        if current_user.rol not in roles:\n"
                                          "            abort(403)\n        return g\n    return f\n")
        self.assertEqual(len(self.ruta()), 1)

    def test_si_lo_comprueba_no_dice_nada(self):
        for cambios in ({"antes": 'de_mi_sucursal(datos.uno("SELECT * FROM trabajos WHERE id = ?", (trabajo_id,)))'},
                        {"filtro": " AND sucursal_id = ?", "mas": ", current_user.sucursal_id"},
                        {"antes": 'if datos.uno("SELECT * FROM trabajos WHERE id = ?", (trabajo_id,))["sucursal_id"] != 1:\n        abort(404)'},
                        {"marca": "@exige()"}):
            with self.subTest(cambios):
                self.assertEqual(self.ruta(**cambios), [])

    def test_tabla_sin_sucursal_no_dice_nada(self):
        self.escribir("propio/esquema.sql", ESQUEMA.replace("  sucursal_id INTEGER NOT NULL,\n", ""))
        self.escribir("propio/taller.py", RUTAS.format(marca="", antes="pass", filtro="", mas=","))
        self.assertEqual(self.mirar().errores, [])


    def test_con_admin_entre_otros_roles_se_mira_igual(self):
        self.assertEqual(len(self.ruta(marca='@exige("admin", "cajero")')), 1)
        self.assertEqual(self.ruta(marca='@exige("admin")'), [])

    def test_apuntar_la_sucursal_no_es_mirarla(self):
        apunta = 'datos.ejecutar("INSERT INTO pagos (sucursal_id) VALUES (?)", (sucursal_actual(),))'
        self.assertEqual(len(self.ruta(antes=apunta)), 1)
        compara = 'mia = sucursal_actual()\n    if datos.uno("SELECT * FROM trabajos WHERE id = ?", (trabajo_id,))["sucursal_id"] != mia:\n        abort(404)'
        self.assertEqual(self.ruta(antes=compara), [])

    def test_un_decorador_de_casa_que_compara_la_sucursal(self):
        decorador = ("def propia(vista):\n    def envuelta(trabajo_id):\n        fila = buscar(trabajo_id)\n"
                     "        if fila['sucursal_id'] != current_user.sucursal_id:\n            abort(404)\n"
                     "        return vista(trabajo_id)\n    return envuelta\n")
        self.escribir("propio/comun.py", decorador)
        self.assertEqual(self.ruta(marca="@propia"), [])
        self.escribir("propio/comun.py", decorador.replace("fila['sucursal_id'] != current_user.sucursal_id", "current_user.rol != 'cajero'"))
        self.assertEqual(len(self.ruta(marca="@propia")), 1)

    def test_el_filtro_de_un_join_es_de_su_tabla(self):
        self.escribir("propio/esquema.sql", ESQUEMA + ESQUEMA.replace("trabajos", "clientes"))
        codigo = ('''from nucleo import datos


@bp.route("/trabajos")
def lista():
    return datos.todos("SELECT * FROM trabajos t JOIN clientes c ON c.id = t.cliente_id WHERE t.sucursal_id = ?", (1,))


@bp.route("/clientes/<int:cliente_id>")
def ver(cliente_id):
    return datos.uno("SELECT * FROM clientes WHERE id = ?", (cliente_id,))
''')
        self.escribir("propio/taller.py", codigo)
        self.assertEqual(self.mirar().errores, [])
        self.escribir("propio/taller.py", codigo.replace("WHERE t.sucursal_id", "WHERE c.sucursal_id"))
        self.assertIn("«clientes»", self.mirar().errores[0])

    def test_el_filtro_anadido_a_trozos_cuenta(self):
        self.escribir("propio/esquema.sql", ESQUEMA)
        self.escribir("propio/taller.py", RUTAS.format(marca="", antes="pass", filtro="", mas=",").replace(
            'return datos.todos("SELECT * FROM trabajos WHERE sucursal_id = ?", (current_user.sucursal_id,))',
            'consulta = "SELECT * FROM trabajos WHERE 1 = 1"\n    consulta += " AND sucursal_id = ?"\n    return datos.todos(consulta, (1,))'))
        self.assertEqual(len(self.mirar().errores), 1)


class TestSinBautizar(Base):
    def setUp(self):
        super().setUp()
        for ruta in ("negocio.py", "README.md", "nucleo/formulario.py"):
            self.escribir(ruta, (ORIGEN / ruta).read_text(encoding="utf-8"))

    def test_partes_propias_con_el_nombre_de_ejemplo(self):
        self.escribir("propio/taller.py", "X = 1\n")
        inf = self.mirar(base=self.dir)
        self.assertEqual(inf.errores, [])  # el encargo puede no dar ningún nombre: no bloquea
        [aviso] = inf.avisos
        self.assertIn(aviso, inf.arriba)
        self.assertIn("«Mi Negocio»", aviso)
        self.assertIn("README.md", aviso)

    def test_con_nombre_y_readme_propios(self):
        self.escribir("propio/taller.py", "X = 1\n")
        self.escribir("negocio.py", 'NOMBRE = "Taller Sol"\n')
        self.escribir("README.md", "# Taller Sol\n\nLleva las órdenes.\n")
        self.assertEqual(self.mirar(base=self.dir).avisos, [])

    def test_la_base_sola_o_una_carpeta_de_dentro_no_dicen_nada(self):
        self.assertEqual(self.mirar(base=self.dir).avisos, [])
        self.escribir("propio/taller.py", "X = 1\n")
        self.assertEqual(self.mirar(base=self.dir / "propio").avisos, [])


class TestPasoSinHacer(Base):
    BUSCAR = 'NOMBRE = "Mi Negocio"\nMONEDA = "Bs"\nMEDIOS = ("uno", "que", "no", "está")'
    PONER = 'NOMBRE = "Taller Sol"\nMONEDA = "$"\nMEDIOS = ("efectivo",)'

    def setUp(self):
        super().setUp()
        self.p = self.escribir("negocio.py", (ORIGEN / "negocio.py").read_text(encoding="utf-8"))
        self.h = Herramientas(self.dir, max_chars=3000, timeout=30)
        self.h.plan("Adaptar negocio.py\nCambiar los colores")

    def test_avisa_de_lo_que_sigue_igual(self):
        self.assertIn("No encontré", self.h.editar("negocio.py", self.BUSCAR, self.PONER))
        self.h.editar("negocio.py", '"cajero": "Cajero"', '"cajero": "Recepción"')
        salida = self.h.paso_hecho(1)
        self.assertIn("Paso 1 marcado como hecho", salida)
        self.assertIn('negocio.py: NOMBRE sigue siendo "Mi Negocio"', salida)
        self.assertIn('MONEDA sigue siendo "Bs"', salida)
        self.assertNotIn("OJO", self.h.paso_hecho(2))  # el aviso es del paso en que falló

    def test_si_despues_se_hizo_no_avisa(self):
        self.h.editar("negocio.py", self.BUSCAR, self.PONER)
        self.h.escribir("negocio.py", 'NOMBRE = "Taller Sol"\nMONEDA = "$"\n')
        self.assertNotIn("OJO", self.h.paso_hecho(1))

    def test_si_iba_en_otro_archivo_no_avisa(self):
        for nombre, color in (("a", "red"), ("b", "green")):
            self.escribir(f"static/{nombre}.css", f"{nombre} {{\n  color: {color};\n}}\n").write_bytes(
                f"{nombre} {{\r\n  color: {color};\r\n}}\r\n".encode())
        self.h.editar("static/a.css", "h1 {\n  color: red;\n}", "h1 {\n  color: blue;\n}")
        self.h.editar("static/b.css", "color: green;", "color: blue;")
        self.assertNotIn("OJO", self.h.paso_hecho(1))

    def test_una_tarea_nueva_no_arrastra_fallos(self):
        self.h.editar("negocio.py", self.BUSCAR, self.PONER)
        self.h.nueva_tarea(texto="otra cosa")
        self.h.plan("Otro paso\nY otro")
        self.assertNotIn("OJO", self.h.paso_hecho(1))

    def test_solo_cambios_de_un_nombre_con_valor(self):
        self.assertEqual(cambios_pedidos('A = 1\nB = 2', 'A = 3\nB = 2'), [("A", "1", "3")])
        self.assertEqual(cambios_pedidos("def f():\n    return 1", "def f():\n    return 2"), [])
        self.assertEqual(aviso_sin_hacer([(self.p, [("NOMBRE", '"Otro"', '"Más"')])], self.dir), "")


if __name__ == "__main__":
    unittest.main()
