"""El nombre de paquete sale del manifiesto del APK (puede ser ajeno): si no es un nombre válido, no llega a un comando."""
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agente import ecosistemas
from agente.verificacion import Informe


class PaqueteDelApk(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        (self.dir / "app.apk").write_bytes(b"PK")

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def comandos(self, paquete: str) -> tuple[list[str], Informe]:
        lanzados = []

        def falso(cmd, *a, **k):
            lanzados.append(cmd)
            if "badging" in cmd:
                return 0, f"package: name='{paquete}' versionCode='1' versionName='1.0'"
            return 0, "Success"

        inf = Informe()
        with mock.patch.object(ecosistemas, "correr_texto", falso), mock.patch.object(ecosistemas.time, "sleep"), \
                mock.patch.object(ecosistemas, "_emulador", lambda: "emulator-5554"), \
                mock.patch.object(ecosistemas.inversa, "build_tools", lambda: True), \
                mock.patch.object(ecosistemas.inversa, "apktool", lambda: None):
            ecosistemas.apk(self.dir, self.dir, inf)
        return lanzados, inf

    def test_un_paquete_raro_no_llega_al_comando(self):
        lanzados, inf = self.comandos("com.x&echo hola")
        self.assertFalse([c for c in lanzados if "echo hola" in c])
        self.assertTrue([e for e in inf.errores if "paquete" in e])

    def test_un_paquete_normal_se_abre(self):
        lanzados, inf = self.comandos("com.ejemplo.mi_app2")
        self.assertTrue([c for c in lanzados if "monkey -p com.ejemplo.mi_app2 " in c])
        self.assertFalse(inf.errores)


if __name__ == "__main__":
    unittest.main()
