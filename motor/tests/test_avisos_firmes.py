"""Lo que el motor ve al usar el programa no lo descarta nadie (m4341: el incendio nunca se encendía en la prueba, y el
«nada se mueve» lo dio la revisión por «timing de la captura»)."""
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from agente.proyecto import Informe
from agente.verificacion import BOTON_INICIO, navegador
import test_cierre_honesto as cierre  # el módulo, para no volver a recoger sus pruebas
from test_formularios_estaticos import hay_navegador, pagina

setUpModule = cierre.sin_lecciones_reales  # el agente de la puerta de cierre no toca las lecciones de verdad

LIENZO = "<h1>Incendio</h1><canvas id='c' width='300' height='300'></canvas><button id='b'>Iniciar fuego</button>"
PINTA = "const g = c.getContext('2d'); g.fillStyle='green'; g.fillRect(0,0,300,300); g.fillStyle='brown'; g.fillRect(0,0,20,20);"
# se apaga en 3 vueltas sin pintar nada distinto
SE_APAGA = PINTA + "let n = 0; b.onclick = () => { const paso = () => { if (++n < 3) requestAnimationFrame(paso); }; paso(); };"
CORRE_QUIETO = PINTA + "b.onclick = () => { const paso = () => requestAnimationFrame(paso); paso(); };"
AVANZA = PINTA + ("let x = 0; b.onclick = () => { const paso = () => { g.fillStyle='red'; g.fillRect(x % 280, 100, 20, 20);"
                  " x += 3; if (x % 280 === 0) g.clearRect(0,100,300,20); requestAnimationFrame(paso); }; paso(); };")
# por turnos: nada corre solo, solo se redibuja al pulsar
TURNOS = PINTA + "b.onclick = () => { g.fillStyle='blue'; g.fillRect(40,40,30,30); };"


class Botones(unittest.TestCase):
    def test_que_botones_empiezan(self):
        for si in ("Iniciar fuego", "▶ Jugar", "Start", "Comenzar partida"):
            self.assertTrue(BOTON_INICIO.search(si), si)
        for no in ("Iniciar sesión", "Iniciar session", "Reiniciar", "Borrar todo", "Guardar"):
            self.assertFalse(BOTON_INICIO.search(no), no)


FIRME = "index.html: el motor pulsó «Iniciar fuego», esperó 2,5 s y nada se movió en la pantalla"


class PuertaDeCierre(cierre.base.Temporal):
    agente = cierre.base.TestFlujo.agente
    _tras_verificar = cierre.EnElBucle._tras_verificar

    def tearDown(self):
        for p in getattr(self, "parches", []):  # los que pone `agente`: sin pararlos, las pruebas siguientes ven un servidor falso
            p.stop()
        super().tearDown()

    def test_se_devuelve_una_vez_y_queda_en_el_estado(self):
        a = self._tras_verificar(0, "OK:", cierre.OK40)  # verificar sin errores y el revisor ya aprobó
        inf = Informe()
        inf.firme(FIRME)
        self.assertIn(FIRME, inf.avisos[0])
        a.h.verificacion["hechos"]["firmes"] = inf.hechos["firmes"]
        r = a._puede_terminar(0, 5, "Sistema listo.")
        self.assertTrue(r.startswith("RECHAZADO: el motor usó el programa y vio esto"), r)
        self.assertNotIn("el motor usó el programa", a._puede_terminar(1, 6, "Sistema listo.") or "")
        estado = a._estado_del_cierre("Sistema listo.")
        self.assertIn("TERMINADO CON PENDIENTES", estado)
        self.assertIn("pulsó «Iniciar fuego»", estado)


@unittest.skipUnless(hay_navegador(), "sin navegador")
class AvisoFirme(unittest.TestCase):
    def probar(self, script: str) -> Informe:
        d = Path(tempfile.mkdtemp(prefix="test_firme_"))
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        (d / "index.html").write_text(pagina(LIENZO, script), encoding="utf-8")
        inf = Informe()
        navegador(d, [d / "index.html"], inf)
        return inf

    def test_la_simulacion_que_se_apaga_al_empezar(self):
        firmes = self.probar(SE_APAGA).hechos.get("firmes", [])
        self.assertTrue(any("Iniciar fuego" in f and "se paró" in f for f in firmes), firmes)

    def test_el_bucle_que_corre_sin_cambiar_nada(self):
        firmes = self.probar(CORRE_QUIETO).hechos.get("firmes", [])
        self.assertTrue(any("el bucle sigue corriendo" in f for f in firmes), firmes)

    def test_la_que_avanza_no_avisa(self):
        self.assertFalse(self.probar(AVANZA).hechos.get("firmes"))

    def test_el_de_turnos_no_es_firme(self):
        self.assertFalse(self.probar(TURNOS).hechos.get("firmes"))


if __name__ == "__main__":
    unittest.main()
