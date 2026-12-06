import tempfile
import unittest
from pathlib import Path

from agente.seguridad import modo_depuracion
from agente.verificacion import Informe


def errores(linea, antes="from flask import Flask\n", nombre="app.py"):
    with tempfile.TemporaryDirectory() as t:
        ruta = Path(t) / nombre
        ruta.write_text(f"{antes}{linea}\n", encoding="utf-8")
        inf = Informe()
        modo_depuracion(Path(t), [ruta], inf)
        return inf.errores


class ModoDepuracion(unittest.TestCase):
    def test_marca(self):
        for linea in ("app.run(debug=True)", 'app.run(host="127.0.0.1", port=5000, debug=True)', "socketio.run(app, debug=True)", "app.debug = True"):
            self.assertEqual(len(errores(linea)), 1, linea)

    def test_no_marca(self):
        for linea in ("app.run(debug=False)", "app.run(port=5000)", "app.run(debug=DEPURAR)", "asyncio.run(main(), debug=True)"):
            self.assertEqual(errores(linea), [], linea)
        self.assertEqual(errores("app.run(debug=True)", antes=""), [])
        self.assertEqual(errores("app.run(debug=True)", nombre="test_app.py"), [])


if __name__ == "__main__":
    unittest.main()
