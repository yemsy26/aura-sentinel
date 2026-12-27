"""Un estado que el programa pregunta pero nadie pone, y la prueba que lo pone a mano (alquiler de eventos, 12-27)."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from agente.acabado import acabado
from agente.proyecto import Informe

ESQUEMA = ("CREATE TABLE reservas (id INTEGER PRIMARY KEY, cliente TEXT,\n"
           "    estado TEXT NOT NULL DEFAULT 'activa' CHECK (estado IN ('activa', 'cancelada', 'cerrada')),\n"
           "    total REAL);\n")
APP = '''from flask import Flask, request
from datos import ejecutar, uno
app = Flask(__name__)


@app.post("/reservas")
def crear():
    ejecutar("INSERT INTO reservas (cliente) VALUES (?)", (request.form["cliente"],))


@app.post("/reservas/<int:n>/cancelar")
def cancelar(n):
    ejecutar("UPDATE reservas SET estado = 'cancelada' WHERE id = ?", (n,))


@app.post("/devoluciones/<int:n>")
def devolver(n):
    r = uno("SELECT * FROM reservas WHERE id = ?", (n,))
    if r["estado"] != "cerrada":
        return "La reserva no está cerrada"
'''
PRUEBA = '''from datos import ejecutar


def test_devolver():
    ejecutar("UPDATE reservas SET estado = 'cerrada' WHERE id = ?", (1,))
'''
FILTRO = ('<form method="get"><select name="estado"><option value="cerrada" {% if estado == \'cerrada\' %}selected{% endif %}>'
          "Cerradas</option></select></form>\n")


def errores(app: str = APP, **otros: str) -> list[str]:
    with tempfile.TemporaryDirectory() as carpeta:
        raiz = Path(carpeta)
        ficheros = {"app.py": app, "esquema.sql": ESQUEMA, **{k.replace("__", "/").replace("_punto_", "."): v for k, v in otros.items()}}
        for nombre, texto in ficheros.items():
            (raiz / nombre).parent.mkdir(parents=True, exist_ok=True)
            (raiz / nombre).write_text(texto, encoding="utf-8")
        inf = Informe()
        acabado(raiz, raiz, inf)
        return [e for e in inf.errores if "Nada en el programa pone" in e]


class EstadoSinPoner(unittest.TestCase):
    def test_nadie_cierra_y_la_prueba_lo_fuerza(self):
        halladas = errores(tests__test_reservas_punto_py=PRUEBA, plantillas__lista_punto_html=FILTRO)
        self.assertEqual(len(halladas), 1, halladas)
        self.assertIn("reservas.estado = 'cerrada'", halladas[0])
        self.assertIn("lo pone a mano con SQL", halladas[0])
        self.assertIn("app.py:", halladas[0])

    def test_con_la_accion_no_dice_nada(self):
        cerrar = '\n\n@app.post("/reservas/<int:n>/cerrar")\ndef cerrar(n):\n    ejecutar("UPDATE reservas SET estado = \'cerrada\' WHERE id = ?", (n,))\n'
        self.assertEqual(errores(APP + cerrar, tests__test_reservas_punto_py=PRUEBA), [])

    def test_estado_que_llega_del_formulario(self):
        cambiar = ('\n\n@app.post("/reservas/<int:n>/estado")\ndef estado(n):\n'
                   '    ejecutar("UPDATE reservas SET estado = ? WHERE id = ?", (request.form["estado"], n))\n')
        boton = '<form method="post"><button name="estado" value="cerrada">Cerrar</button></form>\n'
        self.assertEqual(errores(APP + cambiar, plantillas__detalle_punto_html=boton), [])
        self.assertEqual(len(errores(APP + cambiar, plantillas__lista_punto_html=FILTRO)), 1)

    def test_estado_elegido_en_python(self):
        cambiar = ('\n\ndef mover(n, fin):\n    nuevo = "cerrada" if fin else "activa"\n'
                   '    ejecutar("UPDATE reservas SET estado = ? WHERE id = ?", (nuevo, n))\n')
        self.assertEqual(errores(APP + cambiar), [])

    def test_estado_por_objeto_o_ayudante(self):
        for linea in ('reserva.estado = "cerrada"', 'actualizar("reservas", n, {"estado": "cerrada"})', 'Reserva(estado="cerrada")'):
            with self.subTest(linea):
                self.assertEqual(errores(APP + f"\n\ndef cerrar(n, reserva):\n    {linea}\n"), [])

    def test_set_con_subconsulta_antes(self):
        cerrar = ('\n\ndef cerrar(n):\n    ejecutar("UPDATE reservas SET total = (SELECT SUM(x) FROM y WHERE y.r = ?), "\n'
                  '             "estado = \'cerrada\' WHERE id = ?", (n, n))\n')
        self.assertEqual(errores(APP + cerrar), [])

    def test_sin_check_no_se_opina(self):
        with tempfile.TemporaryDirectory() as carpeta:
            (Path(carpeta) / "app.py").write_text(APP, encoding="utf-8")
            inf = Informe()
            acabado(Path(carpeta), Path(carpeta), inf)
        self.assertEqual([e for e in inf.errores if "Nada en el programa pone" in e], [])


if __name__ == "__main__":
    unittest.main()
