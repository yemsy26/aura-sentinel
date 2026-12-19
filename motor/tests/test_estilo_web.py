"""Páginas cuyas clases no tienen ninguna regla en el CSS del proyecto: salen como texto suelto, sin diseño."""

import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agente.estilo_web import paginas_sin_formato

PANEL = ('<link rel="stylesheet" href="/static/estilo.css"><div class="rejilla"><div class="tarjeta"><h3 class="titulo-tarjeta">Ventas'
         '</h3><p class="cifra">0</p></div><div class="tarjeta aviso-stock">Poco pan</div></div>')
CSS_LOGIN = "body{margin:0} .caja-login{width:300px} .boton{color:#fff}"


class PaginasSinFormato(unittest.TestCase):
    def errores(self, archivos: dict[str, str]) -> list[str]:
        with tempfile.TemporaryDirectory() as d:
            raiz = Path(d)
            for nombre, texto in archivos.items():
                (raiz / nombre).parent.mkdir(parents=True, exist_ok=True)
                (raiz / nombre).write_text(texto, encoding="utf-8")
            inf = SimpleNamespace(errores=[], avisos=[])
            paginas_sin_formato(raiz, raiz, inf)
            return inf.errores

    def test_el_panel_con_clases_que_nadie_definio(self):
        e = self.errores({"templates/panel.html": PANEL, "static/estilo.css": CSS_LOGIN})
        self.assertEqual(len(e), 1, e)
        self.assertIn("PÁGINAS SIN FORMATO: templates/panel.html (5 de 5", e[0].replace("\\", "/"))
        self.assertIn(".rejilla", e[0])
        self.assertIn("static/estilo.css", e[0].replace("\\", "/"))

    def test_con_sus_reglas_no_dice_nada(self):
        css = CSS_LOGIN + ".rejilla{display:grid}.tarjeta{}.titulo-tarjeta{}.cifra{}.aviso-stock{}"
        self.assertEqual(self.errores({"templates/panel.html": PANEL, "static/estilo.css": css}), [])
        self.assertEqual(self.errores({"templates/panel.html": f"<style>{css}</style>{PANEL}"}), [])

    def test_una_clase_suelta_sin_regla_no_es_un_fallo(self):
        css = CSS_LOGIN + ".rejilla{}.tarjeta{}.titulo-tarjeta{}.cifra{}"
        self.assertEqual(self.errores({"templates/panel.html": PANEL, "static/estilo.css": css}), [])

    def test_las_clases_de_una_libreria_no_se_juzgan(self):
        for extra in ('<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/bootstrap@5/dist/css/bootstrap.min.css">',
                      '<script src="https://cdn.tailwindcss.com"></script>'):
            with self.subTest(extra):
                self.assertEqual(self.errores({"templates/panel.html": extra + PANEL, "static/estilo.css": CSS_LOGIN}), [])
        self.assertEqual(self.errores({"templates/panel.html": PANEL, "static/estilo.scss": ".rejilla{}"}), [])

    def test_una_fuente_de_letra_de_fuera_no_lo_tapa(self):
        fuente = '<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Inter">'
        self.assertEqual(len(self.errores({"templates/panel.html": fuente + PANEL, "static/estilo.css": CSS_LOGIN})), 1)

    def test_las_clases_que_solo_usa_el_javascript(self):
        pagina = '<p class="js-a">1</p><p class="js-b">2</p><p class="js-c">3</p><p class="js-d">4</p>'
        js = "for (const s of ['.js-a', '.js-b', '.js-c', '.js-d']) document.querySelector(s).onclick = f"
        self.assertEqual(self.errores({"templates/p.html": pagina, "static/a.js": js, "static/e.css": CSS_LOGIN}), [])

    def test_la_hoja_enlazada_que_no_existe(self):
        pagina = "<link rel=\"stylesheet\" href=\"{{ url_for('static', filename='css/panel.css') }}\"><p>Hola</p>"
        e = self.errores({"templates/p.html": pagina})
        self.assertEqual(len(e), 1, e)
        self.assertIn("'css/panel.css' y ese archivo NO existe", e[0])
        self.assertEqual(self.errores({"templates/p.html": pagina, "static/css/panel.css": "body{}"}), [])


if __name__ == "__main__":
    unittest.main()
