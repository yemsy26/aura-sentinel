"""Controles de una simulación que no cambian nada al pulsar «Iniciar» (m4341: cortafuegos, densidad y tamaño del
incendio). El motor arranca la página dos veces con el mismo azar y reloj y solo cambia el control."""
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agente.proyecto import Informe
from agente.verificacion import navegador
from tests import test_formularios_estaticos as formularios


def simulacion(controles: str, azar: str = "Math.random() * 100") -> str:
    return f"""<!doctype html><html><head><meta charset=utf-8></head><body><canvas id=c width=300 height=300></canvas>
{controles}<button id=ini>Iniciar</button><button id=rei>Reiniciar</button><script>
const $ = id => document.getElementById(id), c = $('c').getContext('2d');
let x = [], muro = false, corre = false;
function preparar() {{ muro = !!$('muro') && $('muro').checked; x = [...Array(5)].map(() => {azar}); }}
preparar();
if ($('den')) $('den').oninput = () => $('vden').textContent = $('den').value;
function paso() {{
  if (!corre) return;
  c.clearRect(0, 0, 300, 300);
  x = x.map(v => (v + ($('vel') ? +$('vel').value : 2)) % 300);
  x.forEach((v, i) => c.fillRect(v, i * 20, 10, 10));
  if (muro) c.fillRect(150, 0, 5, 300);
  requestAnimationFrame(paso);
}}
$('ini').onclick = () => {{ if (!corre) {{ corre = true; paso(); }} }};
$('rei').onclick = () => {{ corre = false; preparar(); }};
</script></body></html>"""


DENSIDAD = "<label>Densidad <input id=den type=range min=0 max=100 value=50></label><span id=vden>50</span>"
VELOCIDAD = "<label>Velocidad <input id=vel type=range min=1 max=10 value=3></label>"
MURO = "<label><input id=muro type=checkbox> Muro</label>"
VOLUMEN = "<label>Volumen <input type=range></label>"
AL_AZAR = "crypto.getRandomValues(new Uint32Array(1))[0] % 100"


@unittest.skipUnless(formularios.hay_navegador(), "sin navegador")
class ControlesSinEfecto(unittest.TestCase):
    def probar(self, html: str) -> Informe:
        d = Path(tempfile.mkdtemp(prefix="test_controles_"))
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        (d / "index.html").write_text(html, encoding="utf-8")
        inf = Informe()
        navegador(d, [d / "index.html"], inf)
        return inf

    def test_control_muerto_y_control_que_pide_reiniciar(self):
        inf = self.probar(simulacion(DENSIDAD + VELOCIDAD + MURO + VOLUMEN))
        firmes = "\n".join(inf.hechos.get("firmes", []))
        self.assertIn("cambiar «Densidad» y pulsar «Iniciar» no cambia nada", firmes)
        for otro in ("Velocidad", "Muro", "Volumen"):
            self.assertNotIn(otro, firmes)
        tarde = [a for a in inf.avisos if "solo se nota" in a]
        self.assertEqual(len(tarde), 1, inf.avisos)
        self.assertIn("«Muro»", tarde[0])
        self.assertIn("«Reiniciar»", tarde[0])

    def test_controles_que_funcionan(self):
        inf = self.probar(simulacion(VELOCIDAD))
        self.assertEqual(inf.hechos.get("firmes", []), [])
        self.assertTrue(any("cada control probado cambia" in o for o in inf.ok), inf.ok)

    def test_iniciar_desactivado_hasta_generar(self):
        html = simulacion(DENSIDAD + VELOCIDAD).replace(
            "<button id=ini>", "<button id=gen>Generar</button><button id=ini disabled>").replace(
            "</script>", "$('gen').onclick = () => { preparar(); $('ini').disabled = false; };</script>")
        inf = self.probar(html)
        firmes = "\n".join(inf.hechos.get("firmes", []))
        self.assertIn("cambiar «Densidad» y pulsar «Iniciar» no cambia nada", firmes)
        self.assertNotIn("Velocidad", firmes)

    def test_pagina_que_no_se_repite_no_se_juzga(self):
        inf = self.probar(simulacion(DENSIDAD, AL_AZAR))
        self.assertFalse([f for f in inf.hechos.get("firmes", []) if "no cambia nada:" in f])
        self.assertFalse([o for o in inf.ok if "cada control probado" in o], inf.ok)


if __name__ == "__main__":
    unittest.main()
