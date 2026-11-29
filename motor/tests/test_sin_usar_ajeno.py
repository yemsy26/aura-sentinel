"""La lista de código sin usar que ya venía en .agente no decide qué es de la tarea (m4214)."""
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_agente import sin_lecciones_reales

from agente.herramientas import Herramientas
from agente.proyecto import normalizar
from agente.verificacion import informe_proyecto, muertos_ahora

setUpModule = sin_lecciones_reales

AJENO = "def funcion_ajena():\n    return 1\n"
NUEVA, CONTINUA = "añade una utilidad", ""


class SinUsarAjenoTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.raiz = self.proyecto("uno")

    def proyecto(self, nombre: str) -> Path:
        raiz = self.base / nombre
        (raiz / ".agente").mkdir(parents=True)
        (raiz / "lib.py").write_text(AJENO, encoding="utf-8")
        return raiz

    def plantar(self, raiz: Path, datos) -> None:
        texto = datos if isinstance(datos, str) else json.dumps(datos)
        (raiz / ".agente" / "sin_usar.json").write_text(texto, encoding="utf-8")

    def informe(self, raiz: Path, orden: str) -> tuple[int, str]:
        h = Herramientas(raiz)
        h.nueva_tarea(1, orden)
        h.escribir("mio.py", "print('hola')\n")
        texto = h.verificar_cmd()
        h.tarea_interrumpida()
        return h.verificacion["errores"], texto

    def assert_ajeno_no_cuenta(self, raiz: Path, orden: str) -> None:
        errores, texto = self.informe(raiz, orden)
        self.assertEqual(errores, 0, texto)

    def test_sin_sello_o_con_otro_no_se_cree(self):
        previos = sorted(muertos_ahora(self.raiz))
        self.assertEqual(len(previos), 1)
        casos = (
            ({"sin_conectar": previos}, NUEVA),
            ({"sin_conectar": previos, "sello": "0" * 64}, NUEVA),
            ({"foto": [], "archivos": ["lib.py"]}, CONTINUA),
            ({"foto": [], "archivos": ["lib.py"], "sello": "0" * 64}, CONTINUA),
        )
        for i, (datos, orden) in enumerate(casos):
            with self.subTest(datos=datos):
                raiz = self.proyecto(f"caso{i}")
                self.plantar(raiz, datos)
                self.assert_ajeno_no_cuenta(raiz, orden)

    def test_no_puede_ocultar_un_error_en_continua(self):
        (self.raiz / "roto.py").write_text("def (:\n", encoding="utf-8")
        ocultar = [normalizar(e) for e in informe_proyecto(self.raiz, sys.executable, ejecutar=False).errores]
        self.assertTrue(any("roto.py" in x for x in ocultar), ocultar)
        self.plantar(self.raiz, {"foto": ocultar})
        errores, texto = self.informe(self.raiz, CONTINUA)
        self.assertGreater(errores, 0, texto)

    def test_continua_con_la_lista_de_una_version_anterior(self):
        self.plantar(self.raiz, {"foto": sorted(muertos_ahora(self.raiz)), "archivos": ["lib.py"]})
        self.assert_ajeno_no_cuenta(self.raiz, CONTINUA)

    def test_la_lista_propia_vale_aqui_y_copiada_no(self):
        h = Herramientas(self.raiz)
        h.nueva_tarea(1, NUEVA)
        h.escribir("mio.py", "def a_medias():\n    return 1\n")
        h.tarea_interrumpida()
        copia = self.base / "dos"
        shutil.copytree(self.raiz, copia)
        for raiz, cuenta in ((self.raiz, True), (copia, False)):
            with self.subTest(raiz=raiz.name):
                h = Herramientas(raiz)
                h.nueva_tarea(2, "revisa que funcione")
                texto = h.verificar_cmd()
                antes = texto.split("PREEXISTENTES (")[0]
                self.assertEqual("'a_medias' NUNCA se usa" in antes, cuenta, texto)

    def test_mal_formada_no_rompe(self):
        casos = {
            "lista": [],
            "numero": 7,
            "sin_conectar_numero": {"sin_conectar": 7},
            "sin_conectar_anidado": {"sin_conectar": [[1]]},
            "foto_numero": {"foto": 7},
            "archivos_numero": {"archivos": 7},
            "roto": "{",
            "anidado": "[" * 200_000 + "]" * 200_000,
            "carpeta": None,
        }
        for nombre, datos in casos.items():
            for orden in (NUEVA, CONTINUA):
                with self.subTest(nombre, orden=orden):
                    raiz = self.proyecto(f"{nombre}_{len(orden)}")
                    if datos is None:
                        (raiz / ".agente" / "sin_usar.json").mkdir()
                    else:
                        self.plantar(raiz, datos)
                    self.assert_ajeno_no_cuenta(raiz, orden)


if __name__ == "__main__":
    unittest.main()
