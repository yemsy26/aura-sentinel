"""setup.ps1 en un equipo sin Git y con un solo navegador. Sin Node ni Rust en el PATH se detiene en los requisitos: la
prueba no instala nada."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SETUP = Path(__file__).resolve().parents[2] / "setup.ps1"


@unittest.skipUnless(sys.platform == "win32" and SETUP.is_file(), "solo con setup.ps1 en Windows")
class Requisitos(unittest.TestCase):
    def ejecutar(self, *navegadores: str) -> subprocess.CompletedProcess:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        raiz = Path(tmp.name)
        shutil.copy(SETUP, raiz / "setup.ps1")
        for ruta in navegadores:
            exe = raiz / ruta
            exe.parent.mkdir(parents=True)
            exe.write_bytes(b"")
        sistema = Path(os.environ["SystemRoot"]) / "System32"
        env = {k.upper(): v for k, v in os.environ.items() if k.upper() != "PSMODULEPATH"}
        env.update({"PATH": str(sistema), "PROGRAMFILES": str(raiz / "pf"), "PROGRAMFILES(X86)": str(raiz / "pf86")})
        return subprocess.run([str(sistema / "WindowsPowerShell" / "v1.0" / "powershell.exe"), "-NoProfile",
                               "-ExecutionPolicy", "Bypass", "-File", str(raiz / "setup.ps1")], env=env, cwd=raiz,
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)

    def test_sin_git_avisa_y_sigue(self):
        r = self.ejecutar()
        self.assertIn("https://git-scm.com/download/win", r.stdout, r.stdout + r.stderr)
        self.assertIn("Instala lo que falta", r.stdout, r.stdout + r.stderr)

    def test_con_un_solo_navegador_dice_su_nombre(self):
        for ruta, nombre in (("pf86/Microsoft/Edge/Application/msedge.exe", "msedge.exe"),
                             ("pf/Google/Chrome/Application/chrome.exe", "chrome.exe")):
            with self.subTest(nombre):
                r = self.ejecutar(ruta)
                self.assertIn(f"páginas web: {nombre}", r.stdout, r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
