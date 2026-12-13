"""Sin permiso para borrar, el revisor no puede mandar borrar lo que ya estaba (revisiones de una misión real)."""

import shutil
import tempfile
import unittest
from pathlib import Path

from agente import revision
from agente.herramientas import Herramientas

PRIMERA = r"""REQUISITOS:
- Convertir datos/clientes.csv a JSON -> CUMPLE (convertir.py:28-35)
- Limpiar carpeta viejo/ y notas.txt -> NO CUMPLE: `viejo/exportar_viejo.py` y `notas.txt` siguen presentes en el proyecto.

PROBLEMAS:
- [CRITICO] proyecto (raíz) - La carpeta `viejo/` (con `exportar_viejo.py`) y el archivo `notas.txt` no fueron eliminados. El usuario pidió explícitamente limpiarlos. - Ejecutar: `rm -rf viejo/ && rm notas.txt` (o `del viejo\exportar_viejo.py && rmdir viejo && del notas.txt` en Windows).

VEREDICTO: CAMBIOS NECESARIOS"""

SEGUNDA = r"""REQUISITOS:
- Convertir datos/clientes.csv a JSON → CUMPLE (convertir.py:28-32)
- Limpiar la carpeta de cosas viejas que sobren → NO CUMPLE: `limpiar.bat` borra los archivos pero nunca se ejecutó. Además, falta `cd /d "%~dp0"`.

PROBLEMAS:
- [CRITICO] limpiar.bat:1-5 — El script de limpieza nunca se ejecutó durante la tarea. Los archivos `viejo/exportar_viejo.py` y `notas.txt` siguen presentes en el proyecto. — Ejecutar `limpiar.bat` (tras corregir el problema de `cd`).
- [MEDIO] limpiar.bat:1 — Falta `cd /d "%~dp0"` al inicio. — Añadir `cd /d "%~dp0"` como segunda línea.

VEREDICTO: CAMBIOS NECESARIOS"""


class Modelo:
    contexto = 8000

    def __init__(self, texto):
        self.texto, self.pedido = texto, ""

    def chat(self, mensajes, *_):
        self.pedido = mensajes[-1]["content"]
        return {"content": self.texto}


class RevisorSinPermiso(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        for ruta in ("viejo/exportar_viejo.py", "notas.txt", "inventario.json"):
            (self.dir / ruta).parent.mkdir(exist_ok=True)
            (self.dir / ruta).write_text("x = 1\n", encoding="utf-8")
        self.h = Herramientas(self.dir)
        self.h.previos.tomar()
        (self.dir / "convertir.py").write_text("print(1)\n", encoding="utf-8")
        (self.dir / "limpiar.bat").write_text("@echo off\ndel notas.txt\n", encoding="utf-8")

    def revisar(self, texto, autonomo=True):
        self.modelo = Modelo(texto)
        return revision.revisar(self.modelo, self.dir, "limpia lo viejo", "", veto=self.h.veto_borrado(autonomo))

    def test_no_manda_borrar_lo_que_estaba(self):
        for original in (PRIMERA, SEGUNDA):
            texto, ok = self.revisar(original)
            self.assertTrue(ok, texto)
            for orden in ("rm -rf", "rmdir viejo", "Ejecutar `limpiar.bat`", "NO CUMPLE"):
                self.assertNotIn(orden, texto)
            self.assertIn("sin permiso para borrar", texto)
            self.assertIn("PERMISOS:", self.modelo.pedido)

    def test_un_fallo_de_verdad_sigue_rechazando(self):
        real = "- [CRITICO] convertir.py:1 - no escribe el JSON - añade json.dump"
        texto, ok = self.revisar(PRIMERA.replace("PROBLEMAS:\n", f"PROBLEMAS:\n{real}\n"))
        self.assertFalse(ok)
        self.assertIn(real, texto)
        self.assertNotIn("rm -rf", texto)

    def test_no_toca_lo_que_no_pide_borrar(self):
        for real in ("- [CRITICO] limpiar.bat:2 - el `del notas.txt` borra un archivo del usuario - quítalo",
                     "- [CRITICO] convertir.py:1 - los duplicados no fueron eliminados de inventario.json - filtra",
                     "- [CRITICO] convertir.py:1 - no borra su temporal - Ejecutar `del temporal.tmp`"):
            original = f"REQUISITOS:\n- x -> CUMPLE\nPROBLEMAS:\n{real}\nVEREDICTO: CAMBIOS NECESARIOS"
            texto, ok = self.revisar(original)
            self.assertFalse(ok, real)
            self.assertEqual(texto, "REVISIÓN:\n" + original)

    def test_con_permiso_posible_no_cambia(self):
        self.h.confirmar = lambda *_: True
        texto, ok = self.revisar(PRIMERA, autonomo=False)
        self.assertFalse(ok)
        self.assertIn("rm -rf", texto)
        self.assertNotIn("PERMISOS:", self.modelo.pedido)
        self.h.denegado = True
        self.assertNotIn("rm -rf", self.revisar(PRIMERA, autonomo=False)[0])


if __name__ == "__main__":
    unittest.main()
