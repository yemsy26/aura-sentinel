"""Una plantilla pide un dato que la fila no trae y la pantalla sale en 0 sin avisar (agente/campos_sin_dato.py y sondas/campos_de_fila.py).
m4336: la vista pasaba consultar(...) (una lista) y la plantilla leía ingresos_mes.repuestos con «or 0»."""
import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

MOTOR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(MOTOR))

from agente import campos_sin_dato, verificacion

SONDA = MOTOR / "agente" / "sondas" / "campos_de_fila.py"
PY_FLASK = os.environ.get("AURA_PRUEBA_PY_FLASK") or (sys.executable if importlib.util.find_spec("flask") else None)

PINTAR = r'''import runpy, sqlite3, sys
from flask import Flask, render_template_string, request
app = Flask("x")
base = sqlite3.connect(":memory:", check_same_thread=False)
base.row_factory = sqlite3.Row
filas = base.execute("SELECT 5 AS total, 'Ana' AS nombre").fetchall()
VALORES = {"lista": filas, "fila": filas[0], "vacia": [], "dic": {}, "otra": base.execute("SELECT 1 AS saldo").fetchone()}


@app.route("/")
def pagina():
    return render_template_string(request.args["t"], x=VALORES[request.args["v"]], filas=filas)


runpy.run_path(sys.argv[1])["vigilar"](app)
cliente = app.test_client()
for valor, plantilla in zip(sys.argv[2::2], sys.argv[3::2]):
    print("PAGINA " + cliente.get("/", query_string={"v": valor, "t": plantilla}).get_data(as_text=True), flush=True)
'''

WEB = '''import sqlite3
from flask import Flask, render_template_string

app = Flask(__name__)


def consultar():
    base = sqlite3.connect(":memory:")
    base.row_factory = sqlite3.Row
    return base.execute("SELECT 5 AS total, COUNT(*) AS cantidad").fetchall()


@app.route("/")
def inicio():
    return '<h1>Panel</h1><a href="/reportes">Reportes</a>'


@app.route("/reportes")
def reportes():
    return render_template_string("<h1>Reportes</h1><p>{{ ingresos.repuestos or 0 }}</p>", ingresos=consultar()PRIMERA)


if __name__ == "__main__":
    app.run()
'''


class Mensajes(unittest.TestCase):
    def linea(self, campo, falta, lista=False, plantilla="r.html"):
        return (f'WEB_CAMPO {{"plantilla": "{plantilla}", "linea": 3, "campo": "{campo}", "lista": {str(lista).lower()}, '
                f'"hay": ["total"], "falta": {str(falta).lower()}}}')

    def test_un_error_por_plantilla_con_todos_sus_campos(self):
        errores = campos_sin_dato.campos_sin_dato("\n".join([self.linea("repuestos", True, True), self.linea("ordenes", True, True)]))
        self.assertEqual(len(errores), 1, errores)
        for trozo in ("r.html", "«repuestos» (línea 3)", "«ordenes»", "LISTA", "total"):
            self.assertIn(trozo, errores[0])

    def test_el_que_alguna_vez_llego_es_opcional(self):
        self.assertEqual(campos_sin_dato.campos_sin_dato("\n".join([self.linea("saldo", True), self.linea("saldo", False)])), [])

    def test_sin_avisos_no_dice_nada(self):
        self.assertEqual(campos_sin_dato.campos_sin_dato("WEB_ARRANQUE 5000\n"), [])


@unittest.skipUnless(PY_FLASK, "sin un Python con Flask")
class ConJinja(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="test_campos_"))
        (self.dir / "pintar.py").write_text(PINTAR, encoding="utf-8")

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def pintar(self, *pares):
        r = subprocess.run([PY_FLASK, str(self.dir / "pintar.py"), str(SONDA), *[a for par in pares for a in par]], capture_output=True,
                           text=True, encoding="utf-8", env={**os.environ, "PYTHONUTF8": "1"}, timeout=120, check=False)
        self.assertEqual(r.returncode, 0, r.stderr)
        paginas = [s.removeprefix("PAGINA ") for s in r.stdout.splitlines() if s.startswith("PAGINA ")]
        return paginas, campos_sin_dato.campos_sin_dato(r.stdout)

    def test_una_lista_usada_como_fila(self):
        paginas, errores = self.pintar(("lista", "[{{ x.repuestos or 0 }}]"))
        self.assertEqual(paginas, ["[0]"])
        self.assertIn("«repuestos»", errores[0])
        self.assertIn("LISTA", errores[0])

    def test_una_fila_sin_esa_columna(self):
        for plantilla in ("{{ x.repuestos }}", "{{ x['repuestos'] }}", "{% for f in filas %}{{ f.repuestos }}{% endfor %}"):
            _, errores = self.pintar(("fila", plantilla))
            self.assertEqual(len(errores), 1, (plantilla, errores))
            self.assertIn("total, nombre", errores[0])

    def test_lo_que_esta_bien_no_dice_nada(self):
        paginas, errores = self.pintar(("fila", "{{ x.total }} {{ x['nombre'] }} {{ x.NOMBRE }} {{ x.keys()|list|length }}"),
                                       ("lista", "{{ x[0].total }} {{ x|length }} {{ x|map(attribute='nombre')|join }}"),
                                       ("vacia", "[{{ x.total }}]"), ("dic", "[{{ x.nombre }}]"))
        self.assertEqual((paginas, errores), (["5 Ana Ana 2", "5 1 Ana", "[]", "[]"], []))


@unittest.skipUnless(PY_FLASK, "sin un Python con Flask")
class ConLaWeb(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="test_campos_web_"))

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def verificar(self, primera):
        (self.dir / "app.py").write_text(WEB.replace("PRIMERA", primera), encoding="utf-8")
        inf = verificacion.Informe()
        verificacion.probar_web(self.dir, self.dir / "app.py", PY_FLASK, inf)
        return [e for e in inf.errores if "pide «repuestos»" in e]

    def test_verificar_lo_dice(self):
        self.assertEqual(len(self.verificar("")), 1)

    def test_con_la_fila_dice_que_la_consulta_no_lo_trae(self):
        errores = self.verificar("[0]")
        self.assertEqual(len(errores), 1, errores)
        self.assertIn("SELECT", errores[0])


if __name__ == "__main__":
    unittest.main()
