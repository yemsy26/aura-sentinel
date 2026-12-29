"""Probar un programa nunca escribe en la base del usuario, aunque este la abra por ruta completa."""
import importlib.util
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import textwrap
import unittest
from contextlib import closing
from pathlib import Path

from agente import verificacion
from agente.proteccion import entorno_protegido

MODULO = Path(verificacion.__file__).parent / "sondas" / "bases_en_copia.py"
PY_FLASK = os.environ.get("AURA_PRUEBA_PY_FLASK") or (sys.executable if importlib.util.find_spec("flask") else None)

# Cada forma de abrir una base: ruta completa (dentro y fuera del proyecto), Path, database=, URI y relativa.
ABRIR = '''import runpy, sqlite3, sys, pathlib
modulo, copia, original, fuera = sys.argv[1:5]
runpy.run_path(modulo)["redirigir"](copia, original)
dentro = str(pathlib.Path(original) / "datos" / "tienda.db")
for a, k in (((dentro,), {}), ((pathlib.Path(dentro),), {}), ((), {"database": fuera}),
             ((pathlib.Path(fuera).as_uri() + "?mode=rw",), {"uri": True}), (("suelta.db",), {}), ((":memory:",), {}),
             (("file::memory:?cache=shared",), {"uri": True})):
    con = sqlite3.connect(*a, **k)
    con.execute("CREATE TABLE IF NOT EXISTS v (n INTEGER)")
    con.execute("INSERT INTO v VALUES (1)")
    print(con.execute("SELECT COUNT(*) FROM v").fetchone()[0])
    con.commit()
    con.close()
'''

WEB = '''import sqlite3
from flask import Flask, redirect, request
app = Flask(__name__)
BASE = r"%(base)s"

def guardar():
    con = sqlite3.connect(BASE)
    con.execute("INSERT INTO v (n) VALUES (2)")
    con.commit()
    con.close()
    open(r"%(marca)s", "a").write("x")

@app.route("/", methods=["GET", "POST"])
def inicio():
    if request.method == "POST":
        guardar()
        return redirect("/")
    return '<h1>Tienda</h1><form method="post"><input name="n"><button>Guardar</button></form>'

guardar()
if __name__ == "__main__":
    app.run(port=5051)
'''

VENTANA = '''import sqlite3
import tkinter as tk
def guardar():
    con = sqlite3.connect(r"%(base)s")
    con.execute("INSERT INTO v (n) VALUES (2)")
    con.commit()
    con.close()
    print("GUARDADO", flush=True)
r = tk.Tk()
tk.Button(r, text="Guardar", command=guardar).pack()
guardar()
r.mainloop()
'''


def crear(ruta):
    ruta.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(ruta)) as con:
        con.execute("CREATE TABLE v (n INTEGER)")
        con.execute("INSERT INTO v VALUES (0)")
        con.commit()
    return ruta.read_bytes()


class Base(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(t.cleanup)
        self.dir = Path(t.name).resolve()
        self.proyecto, self.fuera = self.dir / "proyecto", self.dir / "appdata" / "datos.db"
        self.proyecto.mkdir()


class Redirigir(Base):
    def test_ninguna_forma_de_abrir_toca_las_del_usuario(self):
        propia, ajena = crear(self.proyecto / "datos" / "tienda.db"), crear(self.fuera)
        copia = self.dir / "copia"
        copia.mkdir()
        r = subprocess.run([sys.executable, "-c", ABRIR, str(MODULO), str(copia), str(self.proyecto), str(self.fuera)],
                           cwd=copia, capture_output=True, text=True, timeout=60, check=False)
        self.assertEqual(r.returncode, 0, r.stderr)
        # la segunda apertura de la misma base ve lo que escribió la primera
        self.assertEqual(r.stdout.split(), ["2", "3", "2", "3", "1", "1", "1"])
        self.assertEqual((self.proyecto / "datos" / "tienda.db").read_bytes(), propia)
        self.assertEqual(self.fuera.read_bytes(), ajena)
        self.assertTrue((copia / "datos" / "tienda.db").is_file(), "la del proyecto, en el mismo sitio de la copia")
        self.assertEqual(len(list((copia / "_bases_ajenas").rglob("datos.db"))), 1)
        self.assertEqual(sorted(p.name for p in self.proyecto.rglob("*.db")), ["tienda.db"])


class Protegido(Base):
    """Todo lo que un programa correcto hace con sus datos, lanzado como lo lanzan las sondas (entorno_protegido): ve
    lo que escribe y lo del usuario queda byte a byte igual. La carpeta temporal del hijo no contiene a «usuario»."""

    INICIO = '''
        import io, os, pickle, shutil, sqlite3, subprocess, sys
        from pathlib import Path
        P, U = Path(sys.argv[1]), Path(sys.argv[2])
    '''

    def setUp(self):
        super().setUp()
        self.usuario, self.copia, self.temporal = self.dir / "usuario", self.dir / "copia", self.dir / "temporal"
        self.temporal.mkdir()
        for base in (self.proyecto / "app.db", self.usuario / "datos.db"):
            crear(base)
        for ruta in (self.proyecto / "ajustes.json", self.proyecto / "informes" / "uno.txt", self.usuario / "notas.txt",
                     self.usuario / "carpeta" / "sub" / "dos.txt"):
            ruta.parent.mkdir(parents=True, exist_ok=True)
            ruta.write_text("original", encoding="utf-8")
        self.antes = self.foto()
        shutil.copytree(self.proyecto, self.copia)

    def foto(self):
        return {str(p): p.read_bytes() if p.is_file() else None
                for carpeta in (self.proyecto, self.usuario) for p in carpeta.rglob("*")}

    def correr(self, programa, **entorno):
        (self.dir / "programa.py").write_text(textwrap.dedent(self.INICIO) + textwrap.dedent(programa), encoding="utf-8")
        env = dict(os.environ, TMP=str(self.temporal), TEMP=str(self.temporal), TMPDIR=str(self.temporal),
                   PYTHONUTF8="1", **entorno)
        r = subprocess.run([sys.executable, str(self.dir / "programa.py"), str(self.proyecto), str(self.usuario)],
                           cwd=self.copia, env=entorno_protegido(str(self.copia), str(self.proyecto), env),
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120, check=False)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.foto(), self.antes, "lo del usuario no se toca")
        return r.stdout.split()

    def test_el_temporal_del_motor_dentro_del_proyecto_es_de_verdad(self):
        # En una misión TEMP es .agente/tmp: desviado, un programa externo no veía lo que se guardaba ahí
        self.temporal = self.proyecto / ".agente" / "tmp"
        self.temporal.mkdir(parents=True)
        self.antes = self.foto()
        self.assertEqual(self.correr('''
            import tempfile
            leer = ["cmd", "/c", "type"] if os.name == "nt" else ["cat"]
            with tempfile.TemporaryDirectory() as d:
                (Path(d) / "x.txt").write_text("visto")
                with sqlite3.connect(Path(d) / "x.db") as con:
                    con.execute("CREATE TABLE t (n)")
                con.close()
                print(subprocess.run([*leer, str(Path(d) / "x.txt")], capture_output=True, text=True).stdout)
                print(subprocess.run([*leer, str(Path(d) / "x.db")], capture_output=True).returncode)
            (P / "ajustes.json").write_text("cambiado")
            print((P / "ajustes.json").read_text())
        '''), ["visto", "0", "cambiado"])

    def test_abrir_para_escribir(self):
        self.assertEqual(self.correr('''
            with open(P / "ajustes.json", "w") as f:
                f.write("pisado")
            with io.open(U / "notas.txt", "a") as f:
                f.write("+mas")
            (P / "informes" / "uno.txt").write_text("otro")
            print(open(P / "ajustes.json").read(), (U / "notas.txt").read_text(), (P / "informes" / "uno.txt").read_text())
        '''), ["pisado", "original+mas", "otro"])

    def test_borrar_renombrar_y_recortar(self):
        self.assertEqual(self.correr('''
            os.remove(P / "ajustes.json")
            (U / "datos.db").unlink()
            os.rename(U / "notas.txt", U / "movidas.txt")
            (P / "nuevo.tmp").write_text("atomico")
            os.replace(P / "nuevo.tmp", P / "informes" / "uno.txt")
            print(os.path.exists(P / "ajustes.json"), os.path.isfile(U / "datos.db"), (U / "notas.txt").exists())
            print((U / "movidas.txt").read_text(), (P / "informes" / "uno.txt").read_text())
            os.truncate(U / "movidas.txt", 0)
            print(os.path.getsize(U / "movidas.txt"))
            try:
                os.remove(U / "datos.db")
            except FileNotFoundError:
                print("ya-no-esta")
        '''), ["False", "False", "False", "original", "atomico", "0", "ya-no-esta"])

    def test_copiar_y_mover(self):
        self.assertEqual(self.correr('''
            Path("nuevo.txt").write_text("nuevo")
            shutil.copyfile("nuevo.txt", P / "ajustes.json")
            shutil.copy("nuevo.txt", U / "carpeta")
            shutil.copy2("nuevo.txt", U / "notas.txt")
            print((P / "ajustes.json").read_text(), (U / "carpeta" / "nuevo.txt").read_text(), (U / "notas.txt").read_text())
            shutil.move(str(U / "notas.txt"), str(U / "carpeta"))
            shutil.copytree(U / "carpeta", U / "respaldo")
            print((U / "notas.txt").exists(), (U / "carpeta" / "notas.txt").read_text())
            print((U / "respaldo" / "sub" / "dos.txt").read_text())
        '''), ["nuevo", "nuevo", "nuevo", "False", "nuevo", "original"])

    def test_vaciar_y_crear_carpetas(self):
        self.assertEqual(self.correr('''
            shutil.rmtree(P / "informes")
            shutil.rmtree(U / "carpeta")
            print((P / "informes").exists(), (U / "carpeta").exists(), (U / "carpeta" / "sub" / "dos.txt").exists())
            os.makedirs(P / "informes", exist_ok=True)
            (U / "carpeta").mkdir()
            print(len(os.listdir(P / "informes")), len(os.listdir(U / "carpeta")))
            os.makedirs(U / "app" / "respaldos")
            os.makedirs(U / "app", exist_ok=True)
            print(os.listdir(U / "app")[0])
            try:
                os.mkdir(U / "no" / "hay")
            except FileNotFoundError:
                print("sin-padre")
        '''), ["False", "False", "False", "0", "0", "respaldos", "sin-padre"])

    def test_una_base_externa_que_aun_no_existe(self):
        # «nueva = not os.path.exists(DB)» tiene que decir lo mismo antes y después, o repite CREATE TABLE (500)
        self.assertEqual(self.correr('''
            DB = U / "tienda" / "nueva.db"
            os.makedirs(os.path.dirname(DB), exist_ok=True)
            for vuelta in range(2):
                nueva = not os.path.exists(DB)
                con = sqlite3.connect(DB)
                if nueva:
                    con.execute("CREATE TABLE t (n)")
                con.execute("INSERT INTO t VALUES (1)")
                con.commit()
                print(nueva, con.execute("SELECT COUNT(*) FROM t").fetchone()[0])
                con.close()
            os.remove(DB)
            print(os.path.exists(DB))
        '''), ["True", "1", "False", "2", "False"])

    def test_los_procesos_hijos_tambien(self):
        self.assertEqual(self.correr('''
            hijo = ("import sqlite3, sys; c = sqlite3.connect(sys.argv[1]); c.execute('DELETE FROM v'); c.commit();"
                    "open(sys.argv[2], 'w').write('hijo')")
            subprocess.run([sys.executable, "-c", hijo, str(U / "datos.db"), str(P / "ajustes.json")], check=True)
            print(sqlite3.connect(U / "datos.db").execute("SELECT COUNT(*) FROM v").fetchone()[0])
            print((P / "ajustes.json").read_text())
            minimo = {k: os.environ[k] for k in ("SYSTEMROOT", "PATH") if k in os.environ}
            subprocess.run([sys.executable, "-c", "import os, sys; os.remove(sys.argv[1])", str(U / "notas.txt")],
                           env=minimo, check=True)
            print((U / "notas.txt").exists())
        '''), ["0", "hijo", "False"])

    def test_connection_directa_attach_y_atributo_de_clase(self):
        self.assertEqual(self.correr('''
            class BD:
                connect = sqlite3.connect
            def cuantas(con, tabla="v"):
                return con.execute("SELECT COUNT(*) FROM " + tabla).fetchone()[0]
            print(cuantas(BD().connect(U / "datos.db")))
            directa = sqlite3.Connection(U / "datos.db")
            directa.execute("INSERT INTO v VALUES (1)")
            directa.commit()
            directa.close()
            print(isinstance(BD.connect(":memory:"), sqlite3.Connection), isinstance(directa, sqlite3.Connection))
            con = sqlite3.connect(":memory:")
            con.execute("ATTACH DATABASE '" + str(U / "datos.db") + "' AS uno")
            print(cuantas(con, "uno.v"))
            con.execute("DELETE FROM uno.v")
            con.commit()
            con.cursor().execute("ATTACH ? AS dos", (str(P / "app.db"),))
            con.execute("DELETE FROM dos.v")
            con.commit()
            con.executescript("ATTACH '" + str(U / "datos.db") + "' AS tres; DELETE FROM tres.v;")
            try:
                con.execute("ATTACH ? || '' AS cuatro", (str(U / "datos.db"),))
            except sqlite3.DatabaseError:
                print("denegado")
            con.execute("VACUUM uno INTO ?", (str(U / "foto.db"),))
            print((U / "foto.db").exists())
            for f in (os.stat, os.remove, os.path.exists, open, shutil.copy2, shutil.rmtree, sqlite3.connect):
                assert pickle.loads(pickle.dumps(f)) is f, f
        '''), ["1", "True", "True", "2", "denegado", "True"])

    def test_lo_que_abre_sin_pasar_por_open(self):
        # «io.FileIO», «_io.open», el «open» que «bz2» se guardó al importarse y «_sqlite3.connect» iban a lo del usuario
        self.assertEqual(self.correr('''
            import _io, _sqlite3, bz2
            with io.FileIO(U / "notas.txt", "a") as f:
                f.write(b"+crudo")
            with _io.open(P / "ajustes.json", "w") as f:
                f.write("bajo")
            with bz2.open(U / "comprimido.bz2", "wt") as f:
                f.write("dentro")
            with bz2.open(P / "informes" / "uno.txt", "wb") as f:
                f.write(b"x")
            con = _sqlite3.connect(U / "datos.db")
            con.execute("DELETE FROM v")
            con.commit()
            con.close()
            if os.name == "nt":
                import nt, _winapi
                Path("nuevo.txt").write_text("pisado")
                _winapi.CopyFile2("nuevo.txt", str(P / "ajustes.json"), 0)
                _winapi.CopyFile2("nuevo.txt", str(U / "carpeta" / "sub" / "dos.txt"), 0)
                nt.remove(str(U / "carpeta" / "sub" / "dos.txt"))
            with open(P / "ajustes.json", "w") as f:
                f.write("bajo")
            print((U / "notas.txt").read_text(), (P / "ajustes.json").read_text(), bz2.open(U / "comprimido.bz2", "rt").read())
            with open(U / "notas.txt", "rb") as f:
                print(isinstance(f.raw, io.FileIO), issubclass(type(f.raw), io.FileIO))
        '''), ["original+crudo", "bajo", "dentro", "True", "True"])

    def test_listar_una_carpeta_del_usuario_ensena_lo_escrito(self):
        self.assertEqual(self.correr('''
            import glob, shelve
            C = U / "carpeta"
            for n in range(4):
                (C / f"copia{n}.bak").write_text(str(n))
            for vieja in sorted(glob.glob(str(C / "*.bak")))[:-2]:
                os.remove(vieja)
            print(*sorted(os.listdir(C)))
            print(*sorted(e.name for e in os.scandir(C) if e.is_file() and e.path == str(C / e.name)))
            print(*sorted(p.name for p in C.rglob("*")))
            os.rename(U / "notas.txt", U / "viejas.txt")
            os.makedirs(U / "nueva" / "mes")
            (U / "nueva" / "mes" / "v.csv").write_text("1")
            print(*sorted(os.listdir(U)))
            print(*[f for _, _, hay in os.walk(U / "nueva") for f in hay])
            with shelve.open(str(U / "estante")) as s:
                s["a"] = 1
            print(any(n.startswith("estante") for n in os.listdir(U)))
        '''), ["copia2.bak", "copia3.bak", "sub", "copia2.bak", "copia3.bak", "copia2.bak", "copia3.bak", "dos.txt", "sub",
               "carpeta", "datos.db", "nueva", "viejas.txt", "v.csv", "True"])

    def test_carpetas_con_cosas_escritas(self):
        self.assertEqual(self.correr('''
            C, S = U / "carpeta", U / "carpeta" / "sub"
            try:
                os.remove(S)
            except PermissionError:
                print("es-carpeta")
            (S / "nuevo.txt").write_text("nuevo")
            try:
                S.rmdir()
            except OSError:
                print("con-cosas")
            shutil.copytree(S, C / "bk")
            print(*sorted(os.listdir(C / "bk")))
            os.rename(S, C / "otra")
            print(*sorted(os.listdir(C / "otra")), (C / "otra" / "dos.txt").read_text(), S.exists(), *sorted(os.listdir(C)))
            shutil.rmtree(C)
            os.makedirs(C)
            print(len(os.listdir(C)), *sorted(os.listdir(U)))
        '''), ["es-carpeta", "con-cosas", "dos.txt", "nuevo.txt", "dos.txt", "nuevo.txt", "original", "False", "bk",
               "otra", "0", "carpeta", "datos.db", "notas.txt"])

    def test_arbol_hondo_temporales_y_respaldo(self):
        self.assertEqual(self.correr('''
            import tempfile
            os.makedirs("arbol/a/b/c")
            Path("arbol/a/b/c/f.txt").write_text("z")
            shutil.move("arbol", U / "movido")
            print((U / "movido" / "a" / "b" / "c" / "f.txt").read_text(), *os.listdir(U / "movido" / "a" / "b"))
            with tempfile.NamedTemporaryFile("w", dir=U, delete=False) as f:
                f.write("atomico")
            os.replace(f.name, U / "notas.txt")
            with tempfile.NamedTemporaryFile(dir=U) as g:
                g.write(b"x")
            print((U / "notas.txt").read_text(), len([n for n in os.listdir(U) if n.startswith("tmp")]))
            shutil.copytree(".", U / "respaldo")
            print(*sorted(os.listdir(U / "respaldo")), "_bases_ajenas" in os.listdir("."))
            os.makedirs(U / "salida")
            os.chdir(U / "salida")
            Path("aqui.txt").write_text("1")
            print(os.access(U / "salida", os.W_OK), *os.listdir(U / "salida"))
        '''), ["z", "c", "atomico", "0", "ajustes.json", "app.db", "informes", "False", "True", "aqui.txt"])

    def test_carpetas_del_proyecto_movidas_o_borradas_por_ruta_completa(self):
        self.assertEqual(self.correr('''
            os.rename(P / "informes", P / "archivo")
            print(*sorted(os.listdir(P)))
            os.makedirs(P / "vacia")
            os.rmdir(P / "vacia")
            print(*sorted(os.listdir(P)))
        '''), ["ajustes.json", "app.db", "archivo", "ajustes.json", "app.db", "archivo"])

    def test_no_quita_el_sitecustomize_que_hubiera(self):
        (self.dir / "suyo").mkdir()
        (self.dir / "suyo" / "sitecustomize.py").write_text("import sys\nsys.suyo = 'encadenado'\n", encoding="utf-8")
        self.assertEqual(self.correr('''
            (P / "ajustes.json").write_text("x")
            print(sys.suyo)
        ''', PYTHONPATH=str(self.dir / "suyo")), ["encadenado"])


class Sondas(Base):
    def programa(self, plantilla, base):
        marca = self.dir / "guardo.txt"
        (self.proyecto / "app.py").write_text(plantilla % {"base": base, "marca": marca}, encoding="utf-8")
        return marca

    def bases(self):
        for base in (self.proyecto / "tienda.db", self.fuera):
            base.unlink(missing_ok=True)
            yield base, crear(base)

    @unittest.skipUnless(PY_FLASK, "sin Flask en este intérprete (ni AURA_PRUEBA_PY_FLASK)")
    def test_recorrer_la_web(self):
        for base, antes in self.bases():
            with self.subTest(base.parent.name):
                marca = self.programa(WEB, base)
                marca.unlink(missing_ok=True)
                self.assertTrue(verificacion.probar_web(self.proyecto, self.proyecto / "app.py", PY_FLASK,
                                                        verificacion.Informe()))
                self.assertTrue(marca.is_file(), "el programa llegó a guardar")
                self.assertEqual(base.read_bytes(), antes, "la base del usuario no se toca")

    def test_pulsar_los_botones_de_una_ventana(self):
        for base, antes in self.bases():
            with self.subTest(base.parent.name):
                self.programa(VENTANA, base)
                _, salida, _ = verificacion._sonda_tk(self.proyecto, self.proyecto / "app.py", sys.executable, 5,
                                                      [], [], [])
                self.assertIn("GUARDADO", salida)
                self.assertEqual(base.read_bytes(), antes, "la base del usuario no se toca")


if __name__ == "__main__":
    unittest.main()
