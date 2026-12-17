"""Página sin servidor con un formulario (agenda, lista): el navegador solo la abría y un botón de reservar que no hacía
nada salía «abierta en el navegador» y OK (prueba 6, agenda de barbería). Ahora la rellena, la envía y mira si pasó algo."""
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agente.proyecto import Informe
from agente.verificacion import canal_navegador, navegador


def hay_navegador() -> bool:
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            nav = canal_navegador(p)
            if nav is not None:
                nav.close()
            return nav is not None
    except Exception:
        return False


def pagina(cuerpo: str, script: str) -> str:
    return f"<!doctype html><html><head><meta charset=utf-8></head><body>{cuerpo}<div id='lista'></div><script>{script}</script></body></html>"


FORM = ("<form id='f'><input name='nombre' required><input name='telefono' type='tel'>"
        "<input name='fecha' type='date' required><select name='barbero'><option value=''>Elige</option>"
        "<option value='a'>Ana</option></select><button type='submit'>Reservar</button></form>")
FUNCIONA = ("document.getElementById('f').addEventListener('submit', e => { e.preventDefault();"
            "const d = new FormData(e.target); localStorage.setItem('c', JSON.stringify([...d]));"
            "document.getElementById('lista').innerText = 'Cita de ' + d.get('nombre'); });")
NO_HACE_NADA = "document.getElementById('f').addEventListener('submit', e => { e.preventDefault(); });"
EXPLOTA = "document.getElementById('f').addEventListener('submit', e => { e.preventDefault(); undefinida.reservar(); });"
RECHAZA = ("document.getElementById('f').addEventListener('submit', e => { e.preventDefault();"
           "document.getElementById('lista').innerText = 'Error: teléfono inválido'; });")


@unittest.skipUnless(hay_navegador(), "sin navegador")
class FormularioEstatico(unittest.TestCase):
    def probar(self, html: str) -> Informe:
        d = Path(tempfile.mkdtemp(prefix="test_formest_"))
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        (d / "index.html").write_text(html, encoding="utf-8")
        inf = Informe()
        navegador(d, [d / "index.html"], inf)
        return inf

    def test_formulario_que_guarda_sale_ok(self):
        inf = self.probar(pagina(FORM, FUNCIONA))
        self.assertTrue(any("formulario enviado con datos de prueba" in o for o in inf.ok), inf.ok)
        self.assertEqual(inf.errores, [])
        self.assertFalse([a for a in inf.avisos if "formulario" in a])

    def test_boton_que_no_hace_nada_avisa(self):
        inf = self.probar(pagina(FORM, NO_HACE_NADA))
        self.assertTrue(any("no pasó nada" in a for a in inf.avisos), inf.avisos)

    def test_excepcion_al_enviar_es_error(self):
        inf = self.probar(pagina(FORM, EXPLOTA))
        self.assertTrue(any("EXCEPCIÓN JS" in e and "undefinida" in e for e in inf.errores), inf.errores)

    def test_rechazo_de_datos_validos_avisa(self):
        inf = self.probar(pagina(FORM, RECHAZA))
        self.assertTrue(any("teléfono inválido" in a for a in inf.avisos), inf.avisos)

    def test_sin_boton_de_enviar_claro_no_se_toca(self):
        # solo «Borrar todo»: no se adivina qué botón enviar, y menos uno que borra
        html = pagina("<input name='n'><button id='b'>Borrar todo</button>",
                      "document.getElementById('b').onclick = () => { document.title = 'borrado'; localStorage.clear(); };")
        inf = self.probar(html)
        self.assertFalse([a for a in inf.avisos if "formulario" in a], inf.avisos)
        self.assertFalse([o for o in inf.ok if "formulario enviado" in o])

    def test_juego_con_canvas_no_se_trata_como_formulario(self):
        html = pagina("<canvas id='c' width='100' height='100'></canvas>", "c.getContext('2d').fillRect(0,0,50,50);")
        inf = self.probar(html)
        self.assertFalse([o for o in inf.ok if "formulario" in o])
        self.assertFalse([a for a in inf.avisos if "formulario" in a])

    def test_campo_con_patron_que_no_acepta_lo_dice(self):
        html = pagina("<form><input name='codigo' pattern='ZZ[0-9]{9}' required><button>Guardar</button></form>", "")
        inf = self.probar(html)
        self.assertTrue(any("no aceptó el valor de prueba" in a for a in inf.avisos), inf.avisos)


if __name__ == "__main__":
    unittest.main()
