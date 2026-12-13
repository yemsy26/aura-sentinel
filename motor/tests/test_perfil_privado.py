"""El perfil del usuario lo lee el modelo, pero no queda escrito en los archivos .agente del proyecto."""
import unittest

from test_en_curso import FIN, MANDATO, Base, LLMGuion, llamada, sin_lecciones_reales
from test_terminar_revision import APROBADO

from agente.__main__ import nota_perfil

setUpModule = sin_lecciones_reales
NOTA = nota_perfil("nombre preferido: Zutano\nciudad de referencia del usuario: Villaficticia\n")


class PerfilPrivado(Base):
    def guardado(self) -> str:
        return "\n".join(f.read_text(encoding="utf-8", errors="replace")
                         for f in (self.dir / ".agente").rglob("*") if f.is_file())

    def con_perfil(self):
        a = self.agente()
        a.perfil = NOTA
        return a

    def test_llega_al_modelo_y_no_a_los_archivos(self):
        a = self.con_perfil()
        self.pedir(a, MANDATO, llamada("escribir", ruta="main.py", contenido="print(1)\n"),
                   llamada("escribir", ruta="informe.md", contenido="# informe\n"),
                   llamada("terminar", resumen="Listo."), APROBADO)
        self.assertIn("Zutano", self.al_modelo())
        self.assertIn(MANDATO, self.guardado())  # los archivos sí guardan la tarea
        self.assertNotIn("Zutano", self.guardado())
        self.assertNotIn("Villaficticia", self.guardado())
        self.assertEqual(a.ctx.tarea, MANDATO)

    def test_sobrevive_a_la_compactacion_y_no_se_repite(self):
        a = self.con_perfil()
        self.pedir(a, MANDATO, FIN)
        self.pedir(a, "continúa", FIN)
        self.assertEqual("".join(m.get("content") or "" for m in a.ctx.mensajes).count(NOTA), 1)
        a.ctx._resumir(a.llm, "")
        self.assertIn(NOTA, a.ctx.mensajes[1]["content"])

    def test_vuelve_tras_una_conversacion_nueva(self):
        a = self.con_perfil()
        self.pedir(a, MANDATO, FIN)
        a.ctx.vaciar()
        self.pedir(a, "Crea notas.txt", FIN)
        self.assertIn("Zutano", self.al_modelo())

    def test_sin_perfil_el_mensaje_no_cambia(self):
        a = self.agente()
        self.pedir(a, "Crea notas.txt", FIN)
        self.assertEqual(nota_perfil("  "), "")
        self.assertEqual(nota_perfil(None), "")
        self.assertTrue(LLMGuion.recibido[0][1]["content"].startswith("Crea notas.txt"))
        self.assertNotIn("Perfil del usuario", self.al_modelo())


if __name__ == "__main__":
    unittest.main()
