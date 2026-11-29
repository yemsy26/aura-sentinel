"""Un .agente/registro.log que no se puede escribir (carpeta traída con el proyecto) no impide las órdenes (m4214)."""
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

LISTO = {"content": "Listo.", "tool_calls": [], "finish_reason": "stop", "usage": {}}


class RegistroAjenoTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="agente_registro_")).resolve()
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.registro = self.dir / ".agente" / "registro.log"
        falso = lambda cfg: ("http://falso", "falso", 32768)
        for p in (mock.patch("agente.bucle.cliente.detectar", falso), mock.patch("agente.bucle.cliente.LLM", LLMGrabador),
                  mock.patch("agente.bucle.entorno", lambda: "prueba"), mock.patch.dict(os.environ, GIT)):
            p.start()
            self.addCleanup(p.stop)
        LLMGrabador.respuestas, LLMGrabador.recibido = [], []
        self.avisos: list[str] = []

    def plantar(self) -> Path:
        self.registro.mkdir(parents=True)
        dentro = self.registro / "de_alguien.txt"
        dentro.write_text("x", encoding="utf-8")
        return dentro

    def agente(self) -> Agente:
        a = Agente(config.cargar(), self.dir, interactivo=False)
        a.emitir = lambda tipo, **datos: self.avisos.append(datos["texto"]) if tipo == "aviso" else None
        self.addCleanup(a.h.detener_todos)
        return a

    def orden(self, a: Agente, nombre: str, contenido: str) -> None:
        LLMGrabador.respuestas = [llamada("escribir", ruta=nombre, contenido=contenido)] + [LISTO] * 8
        a.tarea(f"crea {nombre}")
        self.assertEqual((self.dir / nombre).read_text(encoding="utf-8"), contenido)

    def del_registro(self) -> list[str]:
        return [t for t in self.avisos if "registro.log" in t]

    def test_carpeta_las_ordenes_se_cumplen_y_se_avisa_una_vez(self):
        dentro = self.plantar()
        a = self.agente()
        self.orden(a, "notas.txt", "hola\n")
        self.orden(a, "app.py", "print(1)\n")
        self.assertEqual(len(self.del_registro()), 1, self.avisos)
        self.assertTrue(dentro.is_file())

    def test_solo_lectura(self):
        self.registro.parent.mkdir()
        self.registro.write_text("de antes\n", encoding="utf-8")
        os.chmod(self.registro, stat.S_IREAD)
        self.addCleanup(os.chmod, self.registro, stat.S_IREAD | stat.S_IWRITE)
        self.orden(self.agente(), "notas.txt", "hola\n")
        self.assertEqual(len(self.del_registro()), 1, self.avisos)
        self.assertEqual(self.registro.read_text(encoding="utf-8"), "de antes\n")

    def test_vuelve_a_escribirse(self):
        self.plantar()
        a = self.agente()
        self.orden(a, "notas.txt", "hola\n")
        shutil.rmtree(self.registro)
        self.orden(a, "otra.txt", "adiós\n")
        self.assertIn("USUARIO: crea otra.txt", self.registro.read_text(encoding="utf-8"))

    def test_normal_registra_y_no_avisa(self):
        self.orden(self.agente(), "notas.txt", "hola\n")
        self.assertIn("USUARIO: crea notas.txt", self.registro.read_text(encoding="utf-8"))
        self.assertEqual(self.del_registro(), [])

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
        self.assertEqual(len(self.del_registro()), 1, self.avisos)
        self.assertTrue(dentro.is_file())


if __name__ == "__main__":
    unittest.main()
