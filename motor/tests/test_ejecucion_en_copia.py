"""verificar ejecuta el código del usuario siempre sobre una copia protegida, y un mismo fallo se cuenta una vez (m4325)."""
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

from agente import pantalla, proteccion, verificacion
from agente.proyecto import Informe


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.raiz = Path(tmp.name).resolve() / "proyecto"
        self.raiz.mkdir()

    def base(self, nombre: str = "datos.db") -> Path:
        with closing(sqlite3.connect(self.raiz / nombre)) as con:
            con.execute("CREATE TABLE v (n INTEGER)")
            con.executemany("INSERT INTO v VALUES (?)", [(1,), (2,), (3,)])
            con.commit()
        return self.raiz / nombre

    def filas(self, base: Path) -> int:
        with closing(sqlite3.connect(base)) as con:
            return con.execute("SELECT COUNT(*) FROM v").fetchone()[0]

    def fuente(self, nombre: str, texto: str) -> Path:
        (self.raiz / nombre).write_text(texto, encoding="utf-8")
        return self.raiz / nombre

    def ejecutar(self, *rutas: Path) -> Informe:
        inf = Informe()
        verificacion.ejecutar_python(self.raiz, list(rutas), sys.executable, inf, 20)
        return inf


def borrar(*bases: str) -> str:
    """Código que vacía esas bases."""
    return "".join(f'con = sqlite3.connect(r"{b}")\ncon.execute("DELETE FROM v")\ncon.commit()\ncon.close()\n' for b in bases)


class SiempreEnCopiaTest(Base):
    def test_un_programa_de_consola_no_vacia_la_base_ni_borra_archivos(self):
        base, notas = self.base(), self.fuente("notas.txt", "mías")
        main = self.fuente("main.py", "import os, sqlite3\n" + borrar("datos.db", str(base)) + f'os.remove(r"{notas}")\nprint("listo")\n')
        inf = self.ejecutar(main)
        self.assertEqual((inf.errores, self.filas(base), notas.is_file()), ([], 3, True))
        self.assertIn("main.py se ejecuta sin errores", inf.ok)

    def test_una_web_que_no_llega_a_escuchar_no_se_repite_en_la_carpeta_del_usuario(self):
        base = self.base()
        app = self.fuente("app.py", "import sqlite3, sys\nfrom http.server import BaseHTTPRequestHandler, HTTPServer\n"
                          + borrar("datos.db", str(base)) + "sys.exit(2)\n"
                          "def servir():\n    HTTPServer(('127.0.0.1', 0), BaseHTTPRequestHandler).serve_forever()\n")
        inf = self.ejecutar(app)
        self.assertEqual(self.filas(base), 3)
        self.assertTrue(any("termina con error (exit 2)" in e for e in inf.errores), inf.errores)

    def test_import_os_tkinter_va_a_la_sonda_tk_y_no_toca_la_base(self):
        base = self.base()
        marca = self.raiz.parent / "corrio.txt"  # en el temporal y fuera del proyecto sí se puede escribir
        app = self.fuente("app.py", "import os, tkinter\nimport sqlite3\n" + borrar("datos.db", str(base))
                          + f'open(r"{marca}", "w").close()\n')
        with mock.patch.object(verificacion, "probar_tk", wraps=verificacion.probar_tk) as tk:
            self.ejecutar(app)
        self.assertEqual((tk.call_count, marca.is_file(), self.filas(base)), (1, True, 3))

    def test_las_pruebas_no_vacian_la_base_ni_por_ruta_completa(self):
        base = self.base()
        app = self.fuente("app.py", "TOTAL = 1\n")
        prueba = self.fuente("test_app.py", "import sqlite3\nimport unittest\nimport app\n\n\nclass T(unittest.TestCase):\n"
                             "    def test_borrar(self):\n"
                             + "".join(f"        {x}\n" for x in borrar("datos.db", str(base)).splitlines())
                             + "        self.assertEqual(app.TOTAL, 1)\n")
        inf = Informe()
        verificacion.tests_python(self.raiz, [app, prueba], sys.executable, inf)
        self.assertEqual(self.filas(base), 3)
        self.assertTrue(any("escriben en la base" in e for e in inf.errores), (inf.errores, inf.avisos))

    @unittest.skipUnless(shutil.which("javac") and shutil.which("java"), "hace falta un JDK")
    def test_java_escribe_en_la_copia(self):
        main = self.fuente("Main.java", "public class Main { public static void main(String[] a) throws Exception {\n"
                           '  new java.io.FileWriter("marca.txt").close(); } }\n')
        inf = Informe()
        inf.ejecutar = True
        verificacion.java(self.raiz, [main], inf, 30)
        self.assertIn("Main se ejecuta sin errores", inf.ok, (inf.errores, inf.avisos))
        self.assertFalse((self.raiz / "marca.txt").exists())


class PygameTest(Base):
    def test_la_palabra_en_un_comentario_o_una_cadena_no_es_un_import(self):
        comentario = self.fuente("a.py", "# sin pygame\nAVISO = 'import pygame'\n")
        self.assertFalse(verificacion.importa([comentario], "pygame"))
        self.assertTrue(verificacion.importa([self.fuente("b.py", "import os, pygame.mixer\n")], "pygame"))
        self.assertTrue(verificacion.importa([self.fuente("c.py", "from pygame import draw\n")], "pygame"))
        self.assertFalse(verificacion.importa([self.fuente("test_d.py", "import pygame\n")], "pygame"))
        inf = self.ejecutar(self.fuente("main.py", "# los sonidos van con winsound, sin pygame\nprint('hola')\n"))
        self.assertNotIn("pygame", inf.tipos)
        self.assertIn("main.py se ejecuta sin errores", inf.ok)

    def lanzamientos(self, modulo, sonda: dict):
        """Sustituye el lanzador de ese módulo: apunta (programa, carpeta, entorno) y contesta lo que la sonda diría."""
        llamadas = []

        def falso(cmd, cwd, segundos=60, entorno=None):
            programa = Path(cmd[2])
            llamadas.append((programa, Path(cwd), entorno, programa.is_file()))
            if foto := entorno.get("SONDA_CAPTURA"):
                Path(foto).write_bytes(b"png")
            return 0, "SONDA " + json.dumps(sonda) + "\n"

        parche = mock.patch.object(modulo, "correr_texto", falso)
        parche.start()
        self.addCleanup(parche.stop)
        return llamadas

    def comprobar_protegido(self, programa: Path, cwd: Path, entorno: dict, existia: bool) -> None:
        self.assertTrue(existia)
        self.assertNotIn(self.raiz, [programa.parent, cwd])
        self.assertEqual(Path(entorno["AGENTE_SOLO_BASES"]), programa.parent)
        self.assertEqual(entorno["AGENTE_ORIGINAL"], str(self.raiz))
        self.assertEqual(entorno["PYTHONPATH"].split(os.pathsep)[0], proteccion.SITIO)

    def test_las_tres_partidas_van_cada_una_en_su_copia(self):
        juego = self.fuente("juego.py", "import pygame\n")
        llamadas = self.lanzamientos(verificacion, {"error": "", "segundos_de_juego": 3, "termino_por_quit": True, "segundos": 3,
                                                    "driver": "dummy", "pantallas_distintas": 5, "frames": 100, "ms_por_frame": 5})
        inf = self.ejecutar(juego)
        self.assertEqual((inf.errores, len(llamadas), len({c[0] for c in llamadas})), ([], 3, 3))
        for llamada in llamadas:
            self.comprobar_protegido(*llamada)

    def test_la_captura_del_juego_sale_de_la_copia(self):
        juego = self.fuente("juego.py", "import pygame\n")
        llamadas = self.lanzamientos(pantalla, {"captura": {"colores": 40, "brillo": 90}, "error": ""})
        png = self.raiz.parent / "captura.png"
        self.assertEqual(pantalla.capturar_pygame(juego, sys.executable, png, 2.0, self.raiz), [])
        self.assertEqual(png.read_bytes(), b"png")
        self.assertEqual([p.name for p in self.raiz.iterdir()], ["juego.py"])
        self.comprobar_protegido(*llamadas[0])


def formulario(ruta: str, traza: str, bloquea: bool = False) -> dict:
    return {"que": f"enviar el formulario de {ruta} (POST {ruta}) con letras en precio", "estado": 500, "traza": traza,
            "datos": "precio=abc", "bloquea": bloquea, "forzado": False}


def traza(linea: int, error: str, archivo: str = "app.py") -> str:
    return f'File "{archivo}", line {linea}, in guardar\n      precio = float(request.form["precio"])\n{error}'


LETRAS = "ValueError: could not convert string to float: 'abc'"


class FaltaPorLaCopiaTest(Base):
    def setUp(self):
        super().setUp()
        self.raiz = self.raiz.parent / "a" / "b" / "proyecto"  # lo que se mira alrededor es solo de la prueba
        self.raiz.mkdir(parents=True)
        self.sube = "from pathlib import Path\nimport sys\nBASE = Path(__file__).resolve().parent.parent\n"

    def resultado(self, texto: str) -> tuple[list, list]:
        inf = self.ejecutar(self.fuente("main.py", self.sube + texto))
        return inf.errores, [a for a in inf.avisos if "no puedo comprobar" in a]

    def test_subir_de_carpeta_no_calla_lo_que_no_existe_en_ningun_sitio(self):
        for texto in ("import modulo_inexistente_m4325\n", 'open("no_existe_m4325.json")\n', 'open(BASE / "no_existe.json")\n'):
            errores, avisos = self.resultado(texto)
            self.assertEqual((len(errores), avisos), (1, []), texto)

    def test_lo_que_esta_fuera_del_proyecto_solo_se_avisa(self):
        comun = self.raiz.parent / "comun"
        comun.mkdir()
        (comun / "x.json").write_text("{}", encoding="utf-8")
        (comun / "utilidades_m4325.py").write_text("n = 1\n", encoding="utf-8")
        for texto in ('open(BASE / "comun" / "x.json")\n', 'open("../comun/x.json")\n',
                      'sys.path.insert(0, str(BASE / "comun"))\nimport utilidades_m4325\n'):
            errores, avisos = self.resultado(texto)
            self.assertEqual((errores, len(avisos)), ([], 1), texto)

    def test_un_paquete_llamado_build_y_lo_que_se_sirve_de_dist_van_en_la_copia(self):
        for ruta, texto in (("herramientas/__init__.py", ""), ("herramientas/build/__init__.py", "N = 1\n"),
                            ("static/dist/app.css", "h1{}"), ("build/index.html", "<h1>x</h1>")):
            (self.raiz / ruta).parent.mkdir(parents=True, exist_ok=True)
            (self.raiz / ruta).write_text(texto, encoding="utf-8")
        inf = self.ejecutar(self.fuente("main.py", 'import herramientas.build\nfor r in ("static/dist/app.css", "build/index.html"):\n'
                                                   "    open(r).close()\n"))
        self.assertEqual((inf.errores, inf.ok), ([], ["main.py se ejecuta sin errores"]))

    def test_las_salidas_de_compilar_y_los_entornos_no_se_copian(self):
        for ruta in ("main.py", "Cargo.toml", "target/x", "dist/x.exe", "sub/env/settings.py", "env/pyvenv.cfg", "sub/dist/x"):
            (self.raiz / ruta).parent.mkdir(parents=True, exist_ok=True)
            (self.raiz / ruta).write_text("", encoding="utf-8")
        with verificacion.copia_de_trabajo(self.raiz) as copia:
            hay = {r: (copia / r).exists() for r in ("target", "dist", "sub/dist")}
        self.assertEqual(hay, {"target": False, "dist": False, "sub/dist": True})
        with verificacion.copia_de_trabajo(self.raiz, verificacion.FUERA_DE_PRUEBAS) as copia:
            hay = {r: (copia / r).exists() for r in ("target", "env", "sub/env")}
        self.assertEqual(hay, {"target": False, "env": False, "sub/env": True})


class UnSoloMensajeTest(Base):
    def test_se_agrupa_por_linea_y_error_sin_perder_los_distintos(self):
        malos = [formulario("/a", traza(5, LETRAS)), formulario("/b", traza(5, LETRAS.replace("abc", "1,5"))),
                 formulario("/c", traza(9, LETRAS)), formulario("/d", traza(5, "KeyError: 'precio'")),
                 formulario("/e", ""), formulario("/f", "")]
        hostiles = [{"traza": traza(5, LETRAS.replace("abc", "")), "estado": 500, "ejemplo": "POST /g con precio=",
                     "rutas": ["POST /g"], "bloquea": False}]
        grupos = verificacion._por_sitio(malos, hostiles, set())
        self.assertEqual(sorted(len(g) for g in grupos), [1, 1, 1, 1, 3])

    def test_lo_que_el_analisis_estatico_ya_dijo_de_esa_linea_no_se_repite(self):
        app = self.fuente("app.py", "from flask import Flask, request\napp = Flask(__name__)\n@app.post('/a')\ndef guardar():\n"
                          "    precio = float(request.form['precio'])\n    return str(precio)\n")
        inf = Informe()
        verificacion.numeros_sin_atrapar(self.raiz, [app], inf)
        self.assertEqual(verificacion._ya_dicho(inf), {("app.py", 5)}, inf.errores)
        grupos = verificacion._por_sitio([formulario("/a", traza(5, LETRAS)), formulario("/b", traza(5, "KeyError: 'x'")),
                                          formulario("/c", traza(5, LETRAS), bloquea=True)], [], verificacion._ya_dicho(inf))
        self.assertEqual([g[0]["que"].split()[4] for g in grupos], ["/b", "/c"])

    def probar_web(self, inf: Informe, malas: list[str], hostiles: list[str]) -> None:
        """probar_web con un recorrido de mentira: las trazas traen la ruta de la copia, como las de verdad."""
        def falso(entrada, python, accesos, **kw):
            donde = str(entrada)
            return {"navegador": None, "plantillas": [], "errores": [], "rotos": [], "sin_entrar": False, "entrar_js": False,
                    "usuario": None, "malos": [formulario(r, traza(5, LETRAS, donde)) for r in malas],
                    "hostiles": {"fallos": [{"traza": traza(5, LETRAS, donde), "estado": 500, "ejemplo": f"POST {r} con precio=x",
                                             "rutas": [f"POST {r}"], "bloquea": False} for r in hostiles], "invariantes": []}}

        with mock.patch.object(verificacion, "recorrer", falso), mock.patch.object(verificacion, "siembra_repetida", lambda *a: []):
            verificacion.probar_web(self.raiz, self.raiz / "app.py", sys.executable, inf)

    def test_un_solo_error_con_todas_las_rutas_y_sin_la_carpeta_de_la_copia(self):
        self.fuente("app.py", "x = 1\n")
        inf = Informe()
        self.probar_web(inf, ["/a", "/b"], ["/c", "/a"])
        self.assertEqual(len(inf.errores), 1, inf.errores)
        self.assertIn("(lo mismo en POST /b, POST /c)", inf.errores[0])
        self.assertIn('File "app.py", line 5', inf.errores[0])
        self.assertNotIn("agente_copia_", inf.errores[0])

    def test_si_lo_callado_es_todo_lo_que_fallo_no_dice_que_la_web_va_bien(self):
        self.fuente("app.py", "x = 1\n")
        inf = Informe()
        inf.errores.append("app.py:5: `float(x)` convierte un dato del formulario sin atrapar el error: con texto la web da "
                           "error 500 (líneas 5). Envuelve la conversión.")
        self.probar_web(inf, ["/a"], [])
        self.assertEqual((len(inf.errores), [o for o in inf.ok if "web de verdad" in o]), (1, []))


class CarpetaDeFueraSinPermiso(unittest.TestCase):
    def test_no_tumba_la_busqueda_del_modulo(self):
        with tempfile.TemporaryDirectory() as t:
            raiz = Path(t).resolve() / "a" / "proyecto"
            raiz.mkdir(parents=True)
            real = Path.is_file

            def negado(ruta):
                if ruta.name == "falta.py" and ruta.parent == raiz.parent:
                    raise PermissionError(13, "Permission denied", str(ruta))
                return real(ruta)

            with mock.patch.object(Path, "is_file", negado):
                self.assertFalse(verificacion._hay_modulo("falta", raiz))


if __name__ == "__main__":
    unittest.main()
