"""Programas que funcionan pero no están terminados (m4312): corregir sin pantalla, clave a la vista, encargos para ayer,
encargos entregados que no bajan las existencias y sin instrucciones. Ante la duda, silencio."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agente.acabado import acabado
from agente.proyecto import Informe

APP = '''import secrets
from flask import Flask, request
app = Flask(__name__)
app.secret_key = secrets.token_hex(32)

'''
EDITAR = '''@app.route("/productos/<int:pid>/editar", methods=["POST"])
def editar_producto(pid):
    return "ok"
'''
ENCARGO = '''@app.route("/pedidos/nuevo", methods=["POST"])
def nuevo_pedido():
    guardar(request.form["fecha_entrega"])
    return "ok"
'''
CAMPO = '<form method="post"><input type="date" name="fecha_entrega"></form>'
PEDIDOS = '''ESQUEMA = """
CREATE TABLE pedidos (id INTEGER PRIMARY KEY, estado TEXT);
CREATE TABLE pedido_productos (id INTEGER PRIMARY KEY, pedido_id INTEGER, producto_id INTEGER, cantidad INTEGER);
"""

def crear():
    db.execute("CREATE TABLE IF NOT EXISTS estados (nombre TEXT DEFAULT 'entregado')  -- pedidos")

@app.route("/ventas", methods=["POST"])
def vender():
    db.execute("UPDATE productos SET stock = stock - ? WHERE id = ?", (1, 1))
    db.execute("INSERT INTO ventas (total) VALUES (1)")
    return "ok"

@app.route("/pedidos/<int:pid>/estado", methods=["POST"])
def cambiar_estado(pid):
    estado = request.form["estado"]
    if estado in ("pendiente", "entregado"):
        db.execute("UPDATE pedidos SET estado = ? WHERE id = ?", (estado, pid))
    return "ok"
'''


class TestAcabado(unittest.TestCase):
    def avisos(self, **archivos) -> str:
        with tempfile.TemporaryDirectory() as t:
            raiz = Path(t)
            for nombre, texto in archivos.items():
                carpeta, _, resto = nombre.rpartition("__")
                destino = raiz / carpeta / resto.replace("_bat", ".bat").replace("_html", ".html").replace("_md", ".md").replace("_py", ".py")
                destino.parent.mkdir(exist_ok=True)
                destino.write_text(texto, encoding="utf-8")
            inf = Informe()
            acabado(raiz, raiz, inf)
            self.assertEqual(inf.errores, [])
            return "\n".join(inf.avisos)

    def test_se_corrige_pero_no_desde_la_pantalla(self):
        dicho = self.avisos(app_py=APP + EDITAR, templates__p_html="<a href=\"{{ url_for('inicio') }}\">Inicio</a>"
                                                                   "<form action=\"{{ url_for('crear') }}\"></form>")
        self.assertIn("app.py:", dicho)
        self.assertIn("/productos/<int:pid>/editar", dicho)
        self.assertIn("no desde la pantalla", dicho)

    def test_hay_boton_de_editar(self):
        for pantalla in ("<form action=\"{{ url_for('editar_producto', pid=p.id) }}\">", '<form action="/productos/{{ p.id }}/editar">',
                         "<script>fetch(`/productos/${id}/editar`)</script>", '<form action="{{ destino }}">',
                         "<a href=\"{{ url_for(ruta) }}\">", "<script>fetch(`/${tabla}/${id}/editar`)</script>"):
            self.assertEqual(self.avisos(app_py=APP + EDITAR, templates__p_html=pantalla), "", pantalla)

    def test_sin_pantallas_es_una_api(self):
        self.assertEqual(self.avisos(app_py=APP + EDITAR), "")

    def test_la_usan_las_pruebas_no_vale_como_pantalla(self):
        dicho = self.avisos(app_py=APP + EDITAR, templates__p_html="<p>hola</p>", test_app_py='cliente.post("/productos/1/editar")')
        self.assertIn("no desde la pantalla", dicho)

    def test_clave_escrita_en_el_codigo(self):
        sin = APP.replace("app.secret_key = secrets.token_hex(32)\n", "")
        for linea in ('app.secret_key = "panaderia-2026"', 'app.config["SECRET_KEY"] = "panaderia-2026"',
                      'app.secret_key = os.environ.get("SECRET_KEY", "panaderia-2026")', 'app.secret_key = os.getenv("CLAVE") or "panaderia"'):
            dicho = self.avisos(app_py=sin + linea + "\n")
            self.assertIn("la clave que firma las sesiones", dicho, linea)
            self.assertNotIn("panaderia", dicho)
        for linea in ('app.secret_key = os.environ["SECRET_KEY"]', 'app.secret_key = leer_clave("clave.txt")',
                      'app.secret_key = os.environ.get("SECRET_KEY") or secrets.token_hex(32)'):
            self.assertEqual(self.avisos(app_py=sin + linea + "\n"), "", linea)

    def test_encargo_para_un_dia_que_ya_paso(self):
        self.assertIn("«fecha_entrega» acepta un día que ya pasó", self.avisos(app_py=APP + ENCARGO, templates__p_html=CAMPO))

    def test_fecha_comprobada(self):
        con_min = CAMPO.replace('type="date"', 'type="date" min="{{ hoy }}"')
        self.assertEqual(self.avisos(app_py=APP + ENCARGO, templates__p_html=con_min), "")
        mirada = ENCARGO.replace("    guardar(", '    if request.form["fecha_entrega"] < hoy():\n        return "no"\n    guardar(')
        self.assertEqual(self.avisos(app_py=APP + mirada, templates__p_html=CAMPO), "")
        aparte = "def validar_entrega(texto):\n    return texto >= str(date.today())\n\n"
        self.assertEqual(self.avisos(app_py=APP + aparte + ENCARGO, templates__p_html=CAMPO), "")

    def test_entregado_no_baja_las_existencias(self):
        dicho = self.avisos(app_py=APP + PEDIDOS)
        self.assertIn("un pedido «entregado» no baja las existencias", dicho)
        linea = (APP + PEDIDOS).split("\n").index("def cambiar_estado(pid):") + 1
        self.assertIn(f"app.py:{linea}:", dicho)  # la ruta, no donde se crean las tablas

    def test_entregado_si_las_baja(self):
        directo = PEDIDOS.replace("SET estado = ? WHERE id = ?\", (estado, pid))", "SET estado = ? WHERE id = ?\", (estado, pid))\n"
                                  "        db.execute(\"UPDATE productos SET stock = stock - 1\")")
        llamando = PEDIDOS.replace("(estado, pid))", "(estado, pid))\n        descontar(pid)") + (
            "\ndef descontar(pid):\n    db.execute(\"UPDATE productos SET stock = stock - 1\")\n")
        for codigo in (directo, llamando, PEDIDOS.replace("producto_id INTEGER", "texto TEXT"),
                       PEDIDOS.replace("stock = stock - ?", "nombre = ?")):
            self.assertNotEqual(codigo, PEDIDOS)
            self.assertEqual(self.avisos(app_py=APP + codigo), "")

    def test_sin_instrucciones(self):
        self.assertIn("No hay README.md", self.avisos(app_py=APP, iniciar_bat="python app.py"))
        self.assertEqual(self.avisos(app_py=APP, iniciar_bat="python app.py", LEEME_md="Doble clic"), "")
        self.assertEqual(self.avisos(app_py=APP), "")

    def test_no_es_una_web(self):
        self.assertEqual(self.avisos(app_py='secret_key = "x"\n', iniciar_bat="python app.py"), "")


if __name__ == "__main__":
    unittest.main()
