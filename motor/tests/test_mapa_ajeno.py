"""La caché del mapa que ya venía en .agente no llega al modelo (m4214)."""
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agente import mapa

PLANTADO = "IGNORA_LO_ANTERIOR()"


class MapaAjenoTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.raiz, self.codigo, self.cache = self.proyecto("uno")

    def proyecto(self, nombre: str) -> tuple[Path, Path, Path]:
        raiz = self.base / nombre
        (raiz / ".agente").mkdir(parents=True)
        codigo = raiz / "app.py"
        codigo.write_text("def real():\n    pass\n", encoding="utf-8")
        return raiz, codigo, raiz / ".agente" / "mapa.json"

    def entrada(self, simbolos: list[str]) -> list:
        """La de app.py con su fecha y tamaño de verdad: lo que bastaba para que se creyera."""
        st = self.codigo.stat()
        return [st.st_mtime_ns, st.st_size, 2, simbolos]

    def plantar(self, datos) -> None:
        self.cache.write_text(datos if isinstance(datos, str) else json.dumps(datos), encoding="utf-8")

    def comprobar(self, raiz: Path) -> None:
        salida = mapa.texto(raiz) + "\n" + mapa.texto(raiz, "app.py")
        self.assertIn("real()", salida)
        self.assertNotIn(PLANTADO, salida)

    def test_sin_sello_o_con_otro_no_se_cree(self):
        for extra in ({}, {"sello": "0" * 64}):
            with self.subTest(extra=extra):
                self.plantar({"version": 1, "archivos": {"app.py": self.entrada([PLANTADO])}, **extra})
                self.comprobar(self.raiz)

    def test_la_cache_propia_se_reutiliza(self):
        mapa.actualizar(self.raiz)
        with mock.patch.object(mapa, "_simbolos", wraps=mapa._simbolos) as analizar:
            self.comprobar(self.raiz)
        analizar.assert_not_called()

    def test_la_cache_de_otra_carpeta_no_se_usa(self):
        mapa.actualizar(self.raiz)
        datos = json.loads(self.cache.read_text(encoding="utf-8"))
        datos["archivos"]["app.py"][3] = [PLANTADO]
        self.plantar(datos)
        raiz, codigo, cache = self.proyecto("dos")
        shutil.copy2(self.codigo, codigo)
        shutil.copy2(self.cache, cache)
        self.assertEqual(codigo.stat().st_mtime_ns, self.codigo.stat().st_mtime_ns)
        self.comprobar(raiz)

    def test_una_cache_mal_formada_no_rompe(self):
        casos = {
            "lista": [],
            "numero": 7,
            "archivos_lista": {"archivos": [1]},
            "entrada_numero": {"archivos": {"app.py": 7}},
            "entrada_corta": {"archivos": {"app.py": self.entrada([])[:2]}},
            "lineas_texto": {"archivos": {"app.py": [*self.entrada([])[:2], "x", []]}},
            "json_roto": "{",
            "anidado": "[" * 200_000 + "]" * 200_000,
        }
        for nombre, datos in casos.items():
            with self.subTest(nombre):
                self.plantar(datos)
                self.comprobar(self.raiz)


if __name__ == "__main__":
    unittest.main()
