"""Fallos de la prueba 1 (ferretería, 4.13.63): cantidad en JSON, «abc», inf/nan y hora UTC."""
import tempfile
import unittest
from pathlib import Path

from agente.verificacion import (
    Informe,
    cifras_sin_validar,
    hora_utc_sin_convertir,
    interfaz_dicha_sin_ver,
    no_finitos_en_terminal,
    numeros_sin_atrapar,
)

VENTA_JSON = '''
import json
from flask import Flask, request
app = Flask(__name__)

@app.route("/venta", methods=["POST"])
def venta():
    items = json.loads(request.form.get("items", "[]"))
    for item in items:
        cantidad = int(item.get("cantidad", 1))
        total = cantidad * 2
    return "ok"
'''
VENTA_JSON_BIEN = VENTA_JSON.replace('''        cantidad = int(item.get("cantidad", 1))
''', '''        try:
            cantidad = int(item.get("cantidad", 1))
        except ValueError:
            return "error", 400
        if cantidad <= 0:
            return "error", 400
''')
PRECIO = '''
from flask import Flask, request
app = Flask(__name__)

@app.route("/p", methods=["POST"])
def p():
    precio = float(request.form.get("precio", 0) or 0)
    if precio <= 0:
        return "error", 400
    return "ok"
'''


def correr(funcion, archivos, **extra):
    with tempfile.TemporaryDirectory() as t:
        raiz = Path(t)
        for nombre, texto in archivos.items():
            (raiz / nombre).parent.mkdir(parents=True, exist_ok=True)
            (raiz / nombre).write_text(texto, encoding="utf-8")
        inf = Informe()
        funcion(raiz, [raiz / n for n in archivos if n.endswith(".py")], inf)
        return inf.errores


class CantidadEnJson(unittest.TestCase):
    def test_cantidad_de_items_sin_rechazar_negativos(self):
        e = correr(cifras_sin_validar, {"app.py": VENTA_JSON})
        self.assertEqual(len(e), 1)
        self.assertIn("cantidad", e[0])

    def test_cantidad_de_items_texto_da_500(self):
        e = correr(numeros_sin_atrapar, {"app.py": VENTA_JSON})
        self.assertEqual(len(e), 1)
        self.assertIn("error 500", e[0])

    def test_cantidad_bien_protegida(self):
        self.assertEqual(correr(cifras_sin_validar, {"app.py": VENTA_JSON_BIEN}), [])
        self.assertEqual(correr(numeros_sin_atrapar, {"app.py": VENTA_JSON_BIEN}), [])

    def test_get_json_y_bucle_no_se_marca(self):
        codigo = ('from flask import request\ndef f():\n    datos = request.get_json()\n    for it in datos["lineas"]:\n'
                  '        n = int(it["cantidad"])\n')
        self.assertEqual(correr(numeros_sin_atrapar, {"app.py": codigo}), [])  # JSON: números tipados

    def test_dato_que_no_es_del_pedido(self):
        codigo = 'def f(filas):\n    for it in filas:\n        n = int(it["cantidad"])\n'
        self.assertEqual(correr(numeros_sin_atrapar, {"app.py": codigo}), [])
        self.assertEqual(correr(cifras_sin_validar, {"app.py": codigo}), [])


class InfEnLaWeb(unittest.TestCase):
    def test_precio_de_formulario_acepta_inf(self):
        e = correr(no_finitos_en_terminal, {"app.py": PRECIO})
        self.assertEqual(len(e), 1)
        self.assertIn("isfinite", e[0])

    def test_con_isfinite_no_marca(self):
        bien = PRECIO.replace("    if precio <= 0:", "    if not math.isfinite(precio) or precio <= 0:").replace(
            "from flask", "import math\nfrom flask")
        self.assertEqual(correr(no_finitos_en_terminal, {"app.py": bien}), [])

    def test_entero_no_marca(self):
        codigo = PRECIO.replace("float(", "int(")
        self.assertEqual(correr(no_finitos_en_terminal, {"app.py": codigo}), [])

    def test_texto_sin_cifra_no_marca(self):
        codigo = PRECIO.replace("precio", "edad")
        self.assertEqual(correr(no_finitos_en_terminal, {"app.py": codigo}), [])


MODELO_UTC = 'from datetime import datetime, timezone\ndef ahora():\n    return datetime.now(timezone.utc)\n'
PLANTILLA = '<td>{{ v.fecha.strftime("%d/%m/%Y %H:%M") }}</td>'


class HoraUtc(unittest.TestCase):
    def test_utc_mostrada_sin_convertir(self):
        e = correr(hora_utc_sin_convertir, {"models.py": MODELO_UTC, "templates/v.html": PLANTILLA})
        self.assertEqual(len(e), 1)
        self.assertIn("UTC", e[0])

    def test_utcnow_tambien(self):
        modelo = "from datetime import datetime\nx = datetime.utcnow()\n"
        self.assertEqual(len(correr(hora_utc_sin_convertir, {"models.py": modelo, "t/v.html": PLANTILLA})), 1)

    def test_convertida_no_marca(self):
        conv = MODELO_UTC + "def local(f):\n    return f.replace(tzinfo=timezone.utc).astimezone()\n"
        self.assertEqual(correr(hora_utc_sin_convertir, {"models.py": conv, "templates/v.html": PLANTILLA}), [])

    def test_hora_local_no_marca(self):
        modelo = "from datetime import datetime\nx = datetime.now()\n"
        self.assertEqual(correr(hora_utc_sin_convertir, {"models.py": modelo, "templates/v.html": PLANTILLA}), [])

    def test_sin_plantilla_no_marca(self):
        self.assertEqual(correr(hora_utc_sin_convertir, {"models.py": MODELO_UTC}), [])

    def test_los_tests_no_cuentan(self):
        self.assertEqual(correr(hora_utc_sin_convertir, {"tests/test_a.py": MODELO_UTC, "templates/v.html": PLANTILLA}), [])

    def test_conversion_que_no_convierte(self):
        falsa = "<td>{{ v.fecha.replace(tzinfo=none).astimezone().strftime('%H:%M') }}</td>"
        e = correr(hora_utc_sin_convertir, {"models.py": MODELO_UTC, "templates/v.html": falsa})
        self.assertEqual(len(e), 1)
        self.assertIn("no convierte nada", e[0])
        filtro = MODELO_UTC + "def local(f):\n    return f.replace(tzinfo=None).astimezone()\n"
        self.assertEqual(len(correr(hora_utc_sin_convertir, {"models.py": filtro, "templates/v.html": PLANTILLA})), 1)

    def test_astimezone_de_un_campo_de_sqlite(self):
        modelo = MODELO_UTC + 'URI = "sqlite:///datos.db"\n'
        falsa = "<td>{{ v.fecha.astimezone().strftime('%H:%M') }}</td>"
        self.assertEqual(len(correr(hora_utc_sin_convertir, {"models.py": modelo, "templates/v.html": falsa})), 1)
        bien = modelo + "def local(f):\n    return f.replace(tzinfo=timezone.utc).astimezone()\n"
        self.assertEqual(correr(hora_utc_sin_convertir, {"models.py": bien, "templates/v.html": falsa}), [])
        ahora = modelo + "def hoy():\n    return datetime.now(timezone.utc).astimezone().date()\n"
        self.assertEqual(correr(hora_utc_sin_convertir, {"models.py": ahora, "templates/v.html": "<p></p>"}), [])


class InterfazDichaSinVer(unittest.TestCase):
    def _con(self, archivos, resumen, vistas):
        with tempfile.TemporaryDirectory() as t:
            for nombre, texto in archivos.items():
                (Path(t) / nombre).write_text(texto, encoding="utf-8")
            return interfaz_dicha_sin_ver(Path(t), resumen, vistas)

    LOGIN = {  # noqa: RUF012
        "app.py": "from flask_login import login_required\n@login_required\ndef panel(): pass\n"}

    def test_solo_el_login_visto(self):
        r = self._con(self.LOGIN, "Todo listo. Interfaz visual verificada.", ["http://localhost:5000/login"])
        self.assertIn("iniciar sesión", r)
        self.assertIn("/login", r)

    def test_ninguna_captura(self):
        self.assertIn("ninguna pantalla", self._con(self.LOGIN, "La interfaz está verificada.", []))

    def test_vio_una_pantalla_de_dentro(self):
        self.assertEqual(self._con(self.LOGIN, "Interfaz verificada.", ["http://localhost:5000/login", "http://localhost:5000/ventas"]), "")

    def test_sin_inicio_de_sesion(self):
        self.assertEqual(self._con({"app.py": "print(1)\n"}, "Interfaz verificada.", []), "")

    def test_no_dice_que_la_vio(self):
        self.assertEqual(self._con(self.LOGIN, "Hecho. Los tests pasan.", ["http://localhost:5000/login"]), "")


if __name__ == "__main__":
    unittest.main()
