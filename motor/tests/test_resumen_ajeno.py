"""Un .agente/resumen.md que no se puede escribir (carpeta traída con el proyecto) no impide las órdenes (m4214)."""
import os
import re
import shutil
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from test_grande import APROBADO, GIT, LLMGrabador, escribir, llamada, varias

from agente import config
from agente.bucle import Agente

LISTO = {"content": "Listo.", "tool_calls": [], "finish_reason": "stop", "usage": {}}


def sin_bloque(t: str) -> str:
    """El cierre antepone el bloque de cambios medido por el motor; estos tests miran lo demás."""
    return re.sub(r"\[CAMBIOS EN EL PROYECTO[^\n]*\]\n", "", t)


class ResumenAjenoTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="agente_res_")).resolve()
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.resumen = self.dir / ".agente" / "resumen.md"
        falso = lambda cfg: ("http://falso", "falso", 32768)
        for p in (mock.patch("agente.bucle.cliente.detectar", falso), mock.patch("agente.bucle.cliente.LLM", LLMGrabador),
                  mock.patch("agente.bucle.entorno", lambda: "prueba"), mock.patch.dict(os.environ, GIT)):
            p.start()
            self.addCleanup(p.stop)
        LLMGrabador.respuestas, LLMGrabador.recibido = [], []
        self.avisos: list[str] = []
        self.dichos: list[str] = []

    def plantar(self) -> Path:
        self.resumen.mkdir(parents=True)
        dentro = self.resumen / "de_alguien.txt"
        dentro.write_text("x", encoding="utf-8")
        return dentro

    def agente(self) -> Agente:
        a = Agente(config.cargar(), self.dir, interactivo=False)
        a.emitir = lambda tipo, **datos: self.avisos.append(datos["texto"]) if tipo == "aviso" else None
        a._decir = self.dichos.append
        self.addCleanup(a.h.detener_todos)
        return a

    def codigo(self, a: Agente, texto: str, *antes: dict) -> str:
        LLMGrabador.respuestas = [*antes, llamada("escribir", ruta="app.py", contenido="print(1)\n"),
                                  llamada("ejecutar", comando="python app.py"), llamada("terminar", resumen=texto),
                                  APROBADO] + [LISTO] * 8
        return sin_bloque(a.tarea("haz un programa que salude"))

    def del_resumen(self) -> list[str]:
        return [t for t in self.avisos if "resumen.md" in t]

    def test_carpeta_termina_muestra_y_avisa_una_vez(self):
        dentro = self.plantar()
        a = self.agente()
        self.assertEqual(self.codigo(a, "primero"), "primero")
        self.assertEqual(self.codigo(a, "segundo"), "segundo")
        self.assertEqual([sin_bloque(d) for d in self.dichos], ["primero", "segundo"])
        self.assertEqual(len(self.del_resumen()), 1, self.avisos)
        self.assertTrue(dentro.is_file())

    def test_solo_lectura_de_otra_sesion(self):
        self.codigo(self.agente(), "primero")
        antes = sin_bloque(self.resumen.read_text(encoding="utf-8"))
        os.chmod(self.resumen, stat.S_IREAD)
        self.addCleanup(os.chmod, self.resumen, stat.S_IREAD | stat.S_IWRITE)
        self.assertEqual(self.codigo(self.agente(), "segundo"), "segundo")
        self.assertEqual(sin_bloque(self.resumen.read_text(encoding="utf-8")), antes)
        self.assertEqual(len(self.del_resumen()), 1, self.avisos)

    def test_carpeta_el_plan_se_archiva_igual(self):
        self.plantar()
        r = self.codigo(self.agente(), "hecho", llamada("plan", pasos=["escribir app"]), llamada("paso_hecho", numero=1))
        self.assertEqual(r, "hecho")
        self.assertFalse((self.dir / ".agente" / "plan.md").exists())
        self.assertIn("escribir app", (self.dir / ".agente" / "plan_anterior.md").read_text(encoding="utf-8"))

    def test_vuelve_a_escribirse_y_vuelve_a_avisar(self):
        self.plantar()
        a = self.agente()
        self.codigo(a, "primero")
        shutil.rmtree(self.resumen)
        self.codigo(a, "segundo")
        self.assertIn("## Resultado\nsegundo\n", sin_bloque(self.resumen.read_text(encoding="utf-8")))
        self.assertEqual(len(self.del_resumen()), 1, self.avisos)
        self.resumen.unlink()
        self.plantar()
        self.codigo(a, "tercero")
        self.assertEqual(len(self.del_resumen()), 2, self.avisos)

    def test_normal_guarda_y_no_avisa(self):
        self.assertEqual(self.codigo(self.agente(), "hecho"), "hecho")
        texto = sin_bloque(self.resumen.read_text(encoding="utf-8"))
        self.assertTrue(texto.startswith("# Resumen ("), texto)
        self.assertIn("## Tarea\nhaz un programa que salude", texto)
        self.assertIn("## Resultado\nhecho\n\n## Plan\n", texto)
        self.assertEqual(self.del_resumen(), [])

    def grande(self) -> str:
        escribir(self.dir, "main.py", "from ventas.precios import precio\n\nif __name__ == '__main__':\n    print(precio(2))\n")
        escribir(self.dir, "ventas/__init__.py", "")
        escribir(self.dir, "ventas/precios.py", "def precio(x):\n    return x * 2\n")
        a = self.agente()
        plan = {"partes": [
            {"titulo": "Ventas", "archivos": ["ventas/precios.py", "ventas/iva.py"], "terminado": "iva.py existe",
             "prueba": "verificar"},
            {"titulo": "Principal", "archivos": ["main.py"], "terminado": "imprime otro precio", "prueba": "verificar"}],
            "convenciones": "funciones en español"}
        LLMGrabador.respuestas = [
            llamada("plan_partes", **plan),
            varias(llamada("escribir", ruta="ventas/iva.py", contenido="def iva(x):\n    return x * 0.21\n"),
                   llamada("escribir", ruta="ventas/precios.py",
                           contenido="from ventas.iva import iva\n\n\ndef precio(x):\n    return x * 2 + iva(x)\n")),
            llamada("terminar", resumen="Añadido iva() en ventas."), APROBADO,
            llamada("editar", ruta="main.py", buscar="precio(2)", reemplazar="precio(3)"),
            llamada("terminar", resumen="main imprime precio(3)."), APROBADO,
        ]
        return sin_bloque(a.tarea("/grande añade utilidades de ventas"))

    def test_el_modo_grande_termina(self):
        dentro = self.plantar()
        r = self.grande()
        self.assertTrue(r.startswith("Modo grande terminado: 2 partes"), r)
        self.assertEqual(self.dichos[-1], r)
        self.assertEqual(len(self.del_resumen()), 1, self.avisos)
        self.assertTrue(dentro.is_file())

    def test_el_modo_grande_normal_guarda(self):
        r = self.grande()
        self.assertIn(f"## Tarea\nañade utilidades de ventas\n\n## Resultado\n{r}\n",
                      sin_bloque(self.resumen.read_text(encoding="utf-8")))
        self.assertEqual(self.del_resumen(), [])


if __name__ == "__main__":
    unittest.main()
