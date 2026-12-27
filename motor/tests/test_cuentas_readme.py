import importlib.util
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

from agente import cuentas_readme, verificacion

PY_FLASK = os.environ.get("AURA_PRUEBA_PY_FLASK") or (sys.executable if importlib.util.find_spec("flask") else None)
README = """# Taller

## Usuarios iniciales
- **Dueño**: usuario `dueno`, clave `Taller-2026`
- **Caja**: usuario `caja`, clave `Taller-2026`
"""
WEB = '''import sqlite3
from pathlib import Path

from flask import Flask, redirect, request, session

app = Flask(__name__)
app.secret_key = "prueba"
BASE = Path(__file__).with_name("taller.db")
CUENTAS = SEMBRADAS
FORMULARIO = ('<form method="post" action="/entrar"><input name="usuario"><input type="password" name="clave">'
              '<button>Entrar</button></form>')


def abrir():
    base = sqlite3.connect(BASE)
    base.execute("CREATE TABLE IF NOT EXISTS usuarios (usuario TEXT PRIMARY KEY, clave TEXT)")
    if not base.execute("SELECT 1 FROM usuarios").fetchone():
        base.executemany("INSERT INTO usuarios VALUES (?, ?)", CUENTAS)
        base.commit()
    return base


@app.route("/")
def inicio():
    if "usuario" not in session:
        return redirect("/entrar")
    return "<h1>Panel</h1>"


@app.route("/entrar", methods=["GET", "POST"])
def entrar():
    if request.method == "POST":
        fila = abrir().execute("SELECT 1 FROM usuarios WHERE usuario = ? AND clave = ?",
                               (request.form["usuario"], request.form["clave"])).fetchone()
        if fila:
            session["usuario"] = request.form["usuario"]
            return redirect("/")
        return FORMULARIO + "<p>Usuario o clave incorrectos</p>", CODIGO
    return FORMULARIO


if __name__ == "__main__":
    abrir()
    app.run()
'''


class LoQueAnuncia(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="test_readme_cuentas_"))

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def cuentas(self, texto):
        (self.dir / "README.md").write_text(texto, encoding="utf-8")
        return [(u, c) for _, u, c in cuentas_readme.anunciadas(self.dir)]

    def test_entre_comillas(self):
        self.assertEqual(self.cuentas(README), [("dueno", "Taller-2026"), ("caja", "Taller-2026")])

    def test_con_etiquetas_como_el_de_la_base(self):
        self.assertEqual(self.cuentas("usuario: dueno / contraseña: dueno1234\n"), [("dueno", "dueno1234")])

    def test_una_instruccion_no_es_una_cuenta(self):
        self.assertEqual(self.cuentas("Crea el usuario `juan`, clave `Juan-2026`.\n"), [])
        self.assertEqual(self.cuentas("El programa crea el usuario `juan`, clave `Juan-2026`.\n"), [("juan", "Juan-2026")])

    def test_con_siembra_aparte_no_se_juzga(self):
        self.assertEqual(self.cuentas("Ejecuta `python seed.py` antes.\n\n" + README), [])

    def test_en_limpio_se_va_la_base_de_la_copia(self):
        for nombre in ("taller.db", "clave_secreta.txt", "app.py"):
            (self.dir / nombre).write_text("x", encoding="utf-8")
        cuentas_readme.dejar_en_limpio(self.dir)
        self.assertEqual([p.name for p in self.dir.iterdir()], ["app.py"])


@unittest.skipUnless(PY_FLASK, "sin un Python con Flask")
class EnLimpio(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="test_readme_web_"))
        (self.dir / "README.md").write_text(README, encoding="utf-8")

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def verificar(self, sembradas, codigo=200):
        (self.dir / "app.py").write_text(WEB.replace("SEMBRADAS", repr(sembradas)).replace("CODIGO", str(codigo)),
                                         encoding="utf-8")
        inf = verificacion.Informe()
        verificacion.probar_web(self.dir, self.dir / "app.py", PY_FLASK, inf)
        return [e for e in inf.errores if "instalación limpia" in e]

    def test_una_cuenta_anunciada_que_no_se_crea(self):
        errores = self.verificar([("dueno", "Taller-2026")])
        self.assertEqual(len(errores), 1, errores)
        self.assertIn("la cuenta caja,", errores[0])

    def test_con_401_al_fallar_tambien(self):
        self.assertEqual(len(self.verificar([("dueno", "Taller-2026")], codigo=401)), 1)

    def test_la_base_ya_sembrada_no_lo_tapa(self):
        import sqlite3

        base = sqlite3.connect(self.dir / "taller.db")
        base.execute("CREATE TABLE usuarios (usuario TEXT PRIMARY KEY, clave TEXT)")
        base.executemany("INSERT INTO usuarios VALUES (?, ?)", [("dueno", "Taller-2026"), ("caja", "Taller-2026")])
        base.commit()
        base.close()
        self.assertEqual(len(self.verificar([("dueno", "Taller-2026")])), 1)
        self.assertTrue((self.dir / "taller.db").is_file())  # la del usuario no se toca

    def test_si_se_crean_todas_no_dice_nada(self):
        self.assertEqual(self.verificar([("dueno", "Taller-2026"), ("caja", "Taller-2026")]), [])


if __name__ == "__main__":
    unittest.main()
