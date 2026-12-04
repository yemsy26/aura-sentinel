"""m4223: «Se alcanzó el máximo» o «[AVISO: la tarea termina SIN» marcan una tarea incompleta, y con el aviso [PELIGRO…]
delante dejaban de contar. El borrado de estas pruebas está en una función que nadie llama."""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_grande as base  # el módulo, no sus clases: así sus pruebas no se repiten aquí
from test_agente import sin_lecciones_reales

from agente import grande

setUpModule = sin_lecciones_reales

BORRA = "import shutil, tempfile\ndef nunca():\n    shutil.rmtree(tempfile.gettempdir())\n"
BORRA_PARTIDO = "import shutil, tempfile\ndef nunca2():\n    shutil.rmtree(\n        tempfile.gettempdir()\n    )\n"
AVISO = "[PELIGRO: el código aún borra fuera del proyecto"
MARCAS = ["Se alcanzó el máximo de 2 pasos.", "[AVISO: la tarea termina SIN resolver todos los errores de verificación.]\n",
          "Detenido: el modelo repitió la misma llamada.", "Error del modelo: sin respuesta"]
PARTE = {"titulo": "Ventas", "archivos": ["ventas/precios.py"], "terminado": "t", "prueba": "verificar"}


def sin_fin() -> list[dict]:
    return [base.llamada("leer", ruta="ventas/precios.py"), base.llamada("leer", ruta="ventas/precios.py", desde=2)]


class IncompletaConPeligro(base.Temporal):
    agente = base.TestFlujo.agente
    _proyecto = base.TestFlujo._proyecto

    def tearDown(self):
        for p in getattr(self, "parches", []):
            p.stop()
        super().tearDown()

    def bloque(self) -> str:
        """El aviso tal como lo escribe el motor, con dos hallazgos (uno de una llamada partida en varias líneas)."""
        base.escribir(self.dir, "util.py", BORRA)
        base.escribir(self.dir, "otro.py", BORRA_PARTIDO)
        bloque = self.agente()._peligro_borrados()
        self.assertTrue(bloque.startswith(AVISO), bloque)
        self.assertEqual(bloque.count("\n- "), 2, bloque)
        return bloque

    def test_las_marcas_cuentan_aunque_vaya_el_aviso_delante(self):
        bloque = self.bloque()
        for marca in MARCAS:
            with self.subTest(marca[:20]):
                self.assertTrue(grande.INCOMPLETA.match(bloque + marca))

    def test_un_resumen_normal_tras_el_aviso_no_es_incompleta(self):
        bloque = self.bloque()
        for resumen in ("Programa terminado.", "Hecho.\nDetenido el servidor de pruebas.",
                        "- Hecho A\nDetenido el servidor de pruebas.", ""):
            with self.subTest(resumen):
                self.assertIsNone(grande.INCOMPLETA.match(bloque + resumen))

    def test_sin_aviso_se_clasifica_como_antes(self):
        for marca in MARCAS:
            with self.subTest(marca[:20]):
                self.assertTrue(grande.INCOMPLETA.match(marca))
        for texto in ("Hecho.", "Hecho. Detenido el servidor.", AVISO + " (citado) Detenido"):
            with self.subTest(texto):
                self.assertIsNone(grande.INCOMPLETA.match(texto))

    def test_una_tarea_cortada_por_el_tope_se_anota_como_interrumpida(self):
        self._proyecto()
        base.escribir(self.dir, "util.py", BORRA)
        a = self.agente()
        a.cfg["max_pasos"] = 2
        base.LLMGrabador.respuestas = sin_fin()
        with mock.patch.object(a.h, "tarea_interrumpida", wraps=a.h.tarea_interrumpida) as interrumpida:
            r = a.tarea("revisa las ventas")
        self.assertTrue(r.startswith(AVISO), r)
        self.assertIn("]\nSe alcanzó el máximo de 2 pasos.", r)
        interrumpida.assert_called_once_with()

    def test_modo_grande_una_parte_cortada_no_queda_hecha(self):
        """El borrado ya estaba antes: la verificación no lo cuenta como error nuevo, y solo la marca frena la parte."""
        self._proyecto()
        base.escribir(self.dir, "util.py", BORRA)
        a = self.agente()
        a.cfg["max_pasos"] = 2
        base.LLMGrabador.respuestas = [base.llamada("plan_partes", partes=[PARTE]), *sin_fin(), *sin_fin()]
        r = a.tarea("/grande cambia algo en todos los módulos")
        self.assertTrue(r.startswith("Detenido: la parte 1/1 (Ventas)"), r)
        estado = grande.cargar(a.h.dir_agente)
        self.assertEqual([p["estado"] for p in estado["partes"]], ["pendiente"])
        self.assertEqual(estado["estado"], "detenido")


if __name__ == "__main__":
    unittest.main()
