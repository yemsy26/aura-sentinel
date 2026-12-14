"""m4298 (ARTEX): una inspección citó carpetas que no existen (engine/, backend/, cmd/…). Si la orden enumera puntos y no se
escribió nada, un informe con rutas inexistentes se rechaza una vez y se pide comprobarlas."""
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_agente import llamada, sin_lecciones_reales
from test_respuesta_corta import FIN, LARGA, ORDEN, ResumenCorto

from agente.verificacion import rutas_inventadas

setUpModule = sin_lecciones_reales


class RutasDichas(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="agente_rutas_"))
        (self.dir / "src").mkdir()
        (self.dir / "src" / "main.py").write_text("x = 1\n", encoding="utf-8")
        (self.dir / "README.md").write_text("hola\n", encoding="utf-8")

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_existentes_no_cuentan(self):
        self.assertEqual(rutas_inventadas(self.dir, "Mira src/main.py:3 y README.md y ./src/main.py"), [])

    def test_inexistentes_se_listan(self):
        txt = "Falla en engine/core/run.go:10 y en src/main.py:1; también cmd/artex-egress/main.go"
        self.assertEqual(rutas_inventadas(self.dir, txt), ["cmd/artex-egress/main.go", "engine/core/run.go"])

    def test_el_final_de_la_ruta_en_cualquier_carpeta_vale(self):
        (self.dir / "web" / "app").mkdir(parents=True)
        (self.dir / "web" / "app" / "x.js").write_text("1", encoding="utf-8")
        self.assertEqual(rutas_inventadas(self.dir, "ver app/x.js"), [])
        self.assertEqual(rutas_inventadas(self.dir, "ver otra/x.js"), ["otra/x.js"])

    def test_urls_y_absolutas_no_cuentan(self):
        txt = "https://example.com/docs/guia.md, github.com/a/b/c.py, C:/Users/x/y/z.py, /etc/algo/conf.json, ../fuera/a.py"
        self.assertEqual(rutas_inventadas(self.dir, txt), [])


class InformeConRutasFalsas(ResumenCorto):
    def test_ruta_inventada_se_rechaza_una_vez(self):
        falso = LARGA + " Además el motor de engine/core/run.go no valida nada."
        _, resultados = self._correr(ORDEN, [llamada("terminar", resumen=falso), llamada("terminar", resumen=falso)])
        self.assertTrue(resultados[0].startswith("RECHAZADO: tu informe cita rutas que NO existen"), resultados)
        self.assertIn("engine/core/run.go", resultados[0])
        self.assertEqual(resultados[1], "Tarea terminada.")  # una sola vez

    def test_informe_correcto_pasa(self):
        _, resultados = self._correr(ORDEN, [llamada("terminar", resumen=LARGA + " Ver main.py:3."), FIN])
        self.assertEqual(resultados, ["Tarea terminada."])


for _n in ("test_resumen_corto_se_rechaza_y_la_respuesta_completa_pasa", "test_sin_puntos_numerados_un_resumen_corto_vale",
           "test_misma_busqueda_tres_veces_en_una_revision_avisa_de_terminar", "test_si_escribio_archivos_no_aplica"):
    setattr(InformeConRutasFalsas, _n, None)  # heredados: no se repiten

if __name__ == "__main__":
    unittest.main()
