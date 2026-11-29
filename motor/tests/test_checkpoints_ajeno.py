"""Un .agente/checkpoints.json que no se puede escribir (carpeta traída con el proyecto) no impide las órdenes (m4214)."""
import json
import os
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
from agente.herramientas import Herramientas

LISTO = {"content": "Listo.", "tool_calls": [], "finish_reason": "stop", "usage": {}}


class CheckpointsAjenoTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="agente_puntos_")).resolve()
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.puntos = self.dir / ".agente" / "checkpoints.json"
        falso = lambda cfg: ("http://falso", "falso", 32768)
        for p in (mock.patch("agente.bucle.cliente.detectar", falso), mock.patch("agente.bucle.cliente.LLM", LLMGrabador),
                  mock.patch("agente.bucle.entorno", lambda: "prueba"), mock.patch.dict(os.environ, GIT)):
            p.start()
            self.addCleanup(p.stop)
        LLMGrabador.respuestas, LLMGrabador.recibido = [], []
        self.avisos: list[str] = []

    def plantar(self) -> Path:
        self.puntos.mkdir(parents=True)
        dentro = self.puntos / "de_alguien.txt"
        dentro.write_text("x", encoding="utf-8")
        return dentro

    def agente(self) -> Agente:
        a = Agente(config.cargar(), self.dir, interactivo=False)
        a.emitir = lambda tipo, **datos: self.avisos.append(datos["texto"]) if tipo == "aviso" else None
        self.addCleanup(a.h.detener_todos)
        return a

    def orden(self, a: Agente, texto: str, *respuestas: dict) -> None:
        LLMGrabador.respuestas = list(respuestas) + [LISTO] * 8
        a.tarea(texto)

    def codigo(self, a: Agente, numero: int) -> None:
        """Orden que escribe app.py y verifica sin errores: deja un punto de restauración."""
        self.orden(a, f"pon app.py con el {numero}", llamada("escribir", ruta="app.py", contenido=f"print({numero})\n"),
                   llamada("verificar"), llamada("terminar", resumen="hecho"))
        self.assertEqual((self.dir / "app.py").read_text(encoding="utf-8"), f"print({numero})\n")

    def texto(self, a: Agente) -> None:
        self.orden(a, "crea notas.txt", llamada("escribir", ruta="notas.txt", contenido="hola\n"))
        self.assertEqual((self.dir / "notas.txt").read_text(encoding="utf-8"), "hola\n")

    def de_puntos(self) -> list[str]:
        return [t for t in self.avisos if "checkpoints.json" in t]

    def test_carpeta_las_ordenes_se_cumplen_se_avisa_una_vez_y_se_restaura(self):
        dentro = self.plantar()
        a = self.agente()
        self.codigo(a, 1)
        self.codigo(a, 2)
        self.texto(a)
        self.assertEqual(len(self.de_puntos()), 1, self.avisos)
        self.assertEqual(len(a.h.checkpoints), 2)
        self.assertNotIn("ERROR", a.h.restaurar(1).splitlines()[0])
        self.assertEqual((self.dir / "app.py").read_text(encoding="utf-8"), "print(1)\n")
        self.assertTrue(dentro.is_file())

    def test_sin_bucle_verificar_dice_que_no_dura(self):
        dentro = self.plantar()
        escribir(self.dir, "app.py", "print(1)\n")
        h = Herramientas(self.dir, 4000, 30, lambda *a, **k: True)  # como el servidor MCP: sin avisar_cb
        self.addCleanup(h.detener_todos)
        informe = h.verificar_cmd()
        self.assertIn("guardado checkpoint #1 (sin errores de verificar) (solo dura mientras Aura siga abierta)", informe)
        escribir(self.dir, "app.py", "print(2)\n")
        h.restaurar(1)
        self.assertEqual((self.dir / "app.py").read_text(encoding="utf-8"), "print(1)\n")
        self.assertTrue(dentro.is_file())

    def test_solo_lectura_de_otra_sesion(self):
        self.codigo(self.agente(), 1)
        antes = self.puntos.read_text(encoding="utf-8")
        os.chmod(self.puntos, stat.S_IREAD)
        self.addCleanup(os.chmod, self.puntos, stat.S_IREAD | stat.S_IWRITE)
        a = self.agente()
        self.texto(a)
        self.codigo(a, 2)
        self.assertEqual(len(self.de_puntos()), 1, self.avisos)
        self.assertEqual(self.puntos.read_text(encoding="utf-8"), antes)

    def test_vuelve_a_escribirse(self):
        self.plantar()
        a = self.agente()
        self.codigo(a, 1)
        shutil.rmtree(self.puntos)
        self.texto(a)
        guardados = json.loads(self.puntos.read_text(encoding="utf-8"))
        self.assertEqual([cp["archivos"]["app.py"] for cp in guardados], ["print(1)\n"])
        self.assertFalse(a.h._sin_checkpoints)

    def test_normal_guarda_y_no_avisa(self):
        a = self.agente()
        self.codigo(a, 1)
        self.assertEqual(len(json.loads(self.puntos.read_text(encoding="utf-8"))), 1)
        self.assertEqual(self.de_puntos(), [])
        informe = a.h.verificar_cmd()
        self.assertIn("guardado checkpoint #1 (sin errores de verificar). Los avisos", informe)

    def test_el_modo_grande_termina(self):
        escribir(self.dir, "main.py", "from ventas.precios import precio\n\nif __name__ == '__main__':\n    print(precio(2))\n")
        escribir(self.dir, "ventas/__init__.py", "")
        escribir(self.dir, "ventas/precios.py", "def precio(x):\n    return x * 2\n")
        dentro = self.plantar()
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
        r = a.tarea("/grande añade utilidades de ventas")
        self.assertTrue(r.startswith("Modo grande terminado: 2 partes"), r)
        self.assertEqual(len(self.de_puntos()), 1, self.avisos)
        self.assertTrue(dentro.is_file())


if __name__ == "__main__":
    unittest.main()
