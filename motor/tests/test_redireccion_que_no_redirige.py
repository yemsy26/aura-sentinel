"""m4342: el gimnasio respondía `redirect(...), 400` y el navegador se quedaba en «Redirecting...»."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agente.proyecto import archivos
from agente.verificacion import Informe, redireccion_que_no_redirige

CABECERA = "from flask import Flask, redirect, render_template, url_for\napp = Flask(__name__)\n\n\ndef f():\n    "


def errores(linea: str, nombre: str = "app.py", cabecera: str = CABECERA) -> list[str]:
    with tempfile.TemporaryDirectory() as d:
        raiz = Path(d)
        (raiz / nombre).write_text(cabecera + linea + "\n", encoding="utf-8")
        inf = Informe()
        redireccion_que_no_redirige(raiz, archivos(raiz, ".py"), inf)
        return inf.errores


class RedireccionQueNoRedirige(unittest.TestCase):
    def test_codigo_de_error_en_la_tupla(self):
        e = errores("return redirect(url_for('f')), 400")
        self.assertEqual(len(e), 1)
        self.assertIn("app.py:6", e[0])

    def test_codigo_de_error_dentro_de_redirect(self):
        self.assertTrue(errores("return redirect('/', 404)"))
        self.assertTrue(errores("return redirect('/', code=409)"))

    def test_redirecciones_normales(self):
        for linea in ("return redirect('/')", "return redirect('/'), 303", "return redirect('/', code=301)",
                      "return redirect('/'), 201", "return render_template('a.html'), 400", "return redirect('/', codigo)"):
            self.assertEqual(errores(linea), [], linea)

    def test_una_prueba_o_un_redirect_propio_no_cuentan(self):
        self.assertEqual(errores("return redirect('/'), 400", nombre="test_app.py"), [])
        self.assertEqual(errores("return redirect('/'), 400", cabecera="from mio import redirect\n\n\ndef f():\n    "), [])


if __name__ == "__main__":
    unittest.main()
