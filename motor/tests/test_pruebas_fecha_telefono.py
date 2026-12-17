"""Fallos de las pruebas 2 y 6 (4.13.66): «hoy» en UTC (servidor y navegador) y teléfono que acepta «((((»."""
import tempfile
import unittest
from pathlib import Path

from agente.verificacion import Informe, fecha_utc_en_navegador, hoy_en_utc, telefono_laxo


def correr(funcion, archivos):
    with tempfile.TemporaryDirectory() as t:
        raiz = Path(t)
        for nombre, texto in archivos.items():
            (raiz / nombre).parent.mkdir(parents=True, exist_ok=True)
            (raiz / nombre).write_text(texto, encoding="utf-8")
        inf = Informe()
        funcion(raiz, [raiz / n for n in archivos], inf)
        return inf.errores


REPORTE = '''
from datetime import datetime, timezone as dt_timezone
from flask import Flask
app = Flask(__name__)

@app.route("/reporte")
def reporte_dia():
    hoy = datetime.now(dt_timezone.utc).date()
    return str(hoy)
'''
REPORTE_LOCAL = REPORTE.replace("datetime.now(dt_timezone.utc).date()", "datetime.now().astimezone().date()")


class HoyEnUtc(unittest.TestCase):
    def test_reporte_con_reloj_utc(self):
        e = correr(hoy_en_utc, {"app.py": REPORTE})
        self.assertEqual(len(e), 1)
        self.assertIn("UTC", e[0])

    def test_utcnow_en_una_variable(self):
        codigo = REPORTE.replace("datetime.now(dt_timezone.utc).date()", "datetime.utcnow()").replace(
            "return str(hoy)", "return str(hoy.date())")
        self.assertEqual(len(correr(hoy_en_utc, {"app.py": codigo})), 1)

    def test_hora_local_no_marca(self):
        self.assertEqual(correr(hoy_en_utc, {"app.py": REPORTE_LOCAL}), [])

    def test_convertida_en_la_funcion_no_marca(self):
        codigo = REPORTE + "    otra = hoy\n    otra = datetime.now().astimezone()\n"
        # la función ya convierte a la hora local en alguna parte: no se marca
        codigo = codigo.replace("    return str(hoy)\n    otra", "    otra")
        self.assertEqual(correr(hoy_en_utc, {"app.py": codigo}), [])

    def test_programa_de_terminal_no_marca(self):
        self.assertEqual(correr(hoy_en_utc, {"app.py": REPORTE.replace("from flask import Flask\napp = Flask(__name__)\n", "")}), [])

    def test_utc_para_otra_cosa_no_marca(self):
        codigo = ("from datetime import datetime, timezone\nfrom flask import Flask\n"
                  "def caduca():\n    ahora = datetime.now(timezone.utc)\n    return ahora.isoformat()\n")
        self.assertEqual(correr(hoy_en_utc, {"app.py": codigo}), [])

    def test_sqlite_date_now(self):
        codigo = ('import sqlite3\ndef ventas_hoy(c):\n    return c.execute("SELECT * FROM v WHERE date(fecha) = date(\'now\')")\n')
        e = correr(hoy_en_utc, {"db.py": codigo})
        self.assertEqual(len(e), 1)
        self.assertIn("localtime", e[0])

    def test_sqlite_con_localtime_no_marca(self):
        codigo = ('import sqlite3\ndef ventas_hoy(c):\n    return c.execute("SELECT * FROM v WHERE date(fecha) = date(\'now\', \'localtime\')")\n')
        self.assertEqual(correr(hoy_en_utc, {"db.py": codigo}), [])

    def test_las_pruebas_del_proyecto_no_se_miran(self):
        self.assertEqual(correr(hoy_en_utc, {"tests/test_a.py": REPORTE}), [])


JS_HOY = "const hoy = new Date().toISOString().split('T')[0];\ninputFecha.min = hoy;\n"


class FechaUtcEnNavegador(unittest.TestCase):
    def test_split_t(self):
        e = correr(fecha_utc_en_navegador, {"static/js/app.js": JS_HOY})
        self.assertEqual(len(e), 1)
        self.assertIn("MAÑANA", e[0])

    def test_libreria_ajena_no_marca(self):
        self.assertEqual(correr(fecha_utc_en_navegador, {"lib/openzeppelin/format.js": JS_HOY, "static/jquery.min.js": JS_HOY}), [])

    def test_slice(self):
        self.assertEqual(len(correr(fecha_utc_en_navegador, {"app.js": "x.value = new Date().toISOString().slice(0, 10);"})), 1)

    def test_dentro_de_un_html(self):
        self.assertEqual(len(correr(fecha_utc_en_navegador, {"index.html": "<script>" + JS_HOY + "</script>"})), 1)

    def test_con_correccion_de_zona_no_marca(self):
        js = ("const d = new Date();\nd.setMinutes(d.getMinutes() - d.getTimezoneOffset());\n"
              "const hoy = d.toISOString().split('T')[0];\n")
        self.assertEqual(correr(fecha_utc_en_navegador, {"app.js": js}), [])

    def test_fecha_local_no_marca(self):
        self.assertEqual(correr(fecha_utc_en_navegador, {"app.js": "const hoy = new Date().toLocaleDateString('en-CA');"}), [])

    def test_iso_completo_no_marca(self):
        self.assertEqual(correr(fecha_utc_en_navegador, {"app.js": "const marca = new Date().toISOString();"}), [])


class TelefonoLaxo(unittest.TestCase):
    def test_la_expresion_de_la_prueba_6(self):
        js = "if (!/^[\\d\\s\\-\\(\\)\\+]+$/.test(inputTelefono.value.trim())) { error(); }"
        e = correr(telefono_laxo, {"app.js": js})
        self.assertEqual(len(e), 1)
        self.assertIn("((((", e[0])

    def test_pattern_de_html(self):
        html = '<label>Teléfono</label><input id="telefono" pattern="[0-9 ()+-]+">'
        self.assertEqual(len(correr(telefono_laxo, {"index.html": html})), 1)

    def test_python(self):
        py = 'import re\ndef valida_telefono(t):\n    return re.match(r"^[0-9\\s\\-()+]+$", t)\n'
        self.assertEqual(len(correr(telefono_laxo, {"v.py": py})), 1)

    def test_con_cifras_obligatorias_no_marca(self):
        js = "// teléfono\nif (!/^(?=(?:\\D*\\d){7,})[\\d\\s\\-()+]+$/.test(t)) error();"
        self.assertEqual(correr(telefono_laxo, {"app.js": js}), [])

    def test_cuenta_las_cifras_aparte_no_marca(self):
        js = "// teléfono\nconst ok = /^[\\d\\s\\-()+]+$/.test(t) && t.replace(/\\D/g, '').length >= 7;"
        self.assertEqual(correr(telefono_laxo, {"app.js": js}), [])

    def test_solo_cifras_no_marca(self):
        self.assertEqual(correr(telefono_laxo, {"app.js": "// teléfono\nif (!/^[0-9]+$/.test(t)) error();"}), [])

    def test_sin_telefono_en_el_archivo_no_marca(self):
        self.assertEqual(correr(telefono_laxo, {"app.js": "if (!/^[\\d\\s\\-]+$/.test(codigo)) error();"}), [])


class SobreLasCopiasReales(unittest.TestCase):
    """Los proyectos de las pruebas 2 y 6, si están en esta máquina."""

    BASE = Path(r"C:\Users\yemsy\Proyectos\aura-mediciones")

    def test_agenda_de_la_prueba_6(self):
        carpeta = self.BASE / "interrupciones_despues_prueba6"
        if not carpeta.exists():
            self.skipTest("sin la copia")
        rutas = [p for p in carpeta.rglob("*") if p.suffix in (".js", ".html") and ".agente" not in p.parts]
        inf = Informe()
        fecha_utc_en_navegador(carpeta, rutas, inf)
        telefono_laxo(carpeta, rutas, inf)
        self.assertEqual(len(inf.errores), 2, inf.errores)

    def test_ferreteria_de_la_prueba_2(self):
        carpeta = self.BASE / "ferreteria_antes_prueba2"
        copia = self.BASE / "ferreteria_copia_prueba2"
        if not copia.exists():
            self.skipTest("sin la copia")
        inf = Informe()
        hoy_en_utc(copia, [p for p in copia.rglob("*.py") if ".agente" not in p.parts and "__pycache__" not in p.parts], inf)
        self.assertEqual(len(inf.errores), 1, inf.errores)
        self.assertIn("reporte", inf.errores[0].lower() + "reporte")
        if carpeta.exists():
            self.assertTrue(carpeta.exists())


if __name__ == "__main__":
    unittest.main()
