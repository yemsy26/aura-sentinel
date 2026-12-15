"""setup.ps1 en un equipo sin Git y con un solo navegador, y con una GPU simulada (nvidia-smi falso) para el cerebro.
Sin Node ni Rust en el PATH se detiene en los requisitos: la prueba no instala nada."""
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
    def ejecutar(self, *navegadores: str, gpu: str = "", cap: str = "", args: tuple = ()) -> subprocess.CompletedProcess:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        raiz = Path(tmp.name)
        shutil.copy(SETUP, raiz / "setup.ps1")
        for ruta in navegadores:
            exe = raiz / ruta
            exe.parent.mkdir(parents=True)
            exe.write_bytes(b"")
        sistema = Path(os.environ["SystemRoot"]) / "System32"
        falso = raiz / "falso"
        if gpu:  # nvidia-smi falso: la consulta de compute_cap devuelve `cap`, la otra «nombre, VRAM»
            falso.mkdir()
            (falso / "nvidia-smi.cmd").write_text(
                f'@echo off\r\necho %* | findstr /c:"compute_cap" >nul && (echo {cap}) || (echo {gpu})\r\n', encoding="ascii")
        env = {k.upper(): v for k, v in os.environ.items() if k.upper() != "PSMODULEPATH"}
        env.update({"PATH": f"{falso};{sistema}" if gpu else str(sistema), "PROGRAMFILES": str(raiz / "pf"), "PROGRAMFILES(X86)": str(raiz / "pf86"),
                    "USERPROFILE": str(raiz / "perfil")})  # sin .lmstudio: el resultado no depende de este equipo
        return subprocess.run([str(sistema / "WindowsPowerShell" / "v1.0" / "powershell.exe"), "-NoProfile",
                               "-ExecutionPolicy", "Bypass", "-File", str(raiz / "setup.ps1"), *args], env=env, cwd=raiz,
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

    def test_gpu_que_no_es_rtx_40_usa_lm_studio(self):
        r = self.ejecutar(gpu="NVIDIA GeForce RTX 3060, 12288 MiB", cap="8.6")
        self.assertIn("no es una RTX 40", r.stdout, r.stdout + r.stderr)
        self.assertIn("el cerebro será LM Studio o Bionic", r.stdout, r.stdout + r.stderr)
        self.assertIn("Instala lo que falta", r.stdout, r.stdout + r.stderr)  # sin LM Studio se detiene

    def test_rtx_40_elige_basalt_y_no_exige_lm_studio(self):
        r = self.ejecutar(gpu="NVIDIA GeForce RTX 4060 Laptop GPU, 8188 MiB", cap="8.9")
        salida = r.stdout + r.stderr
        if "Cerebro: Basalt" in r.stdout:  # la RAM de este equipo llega a 32 GB
            self.assertIn("con Basalt no hace falta", r.stdout, salida)
            self.assertNotIn("https://lmstudio.ai/ (ábrelo", r.stdout, salida)
        else:  # con menos RAM no sirve y lo dice
            self.assertIn("hacen falta 32", r.stdout, salida)

    def test_lmstudio_fuerza_el_otro_camino(self):
        r = self.ejecutar(gpu="NVIDIA GeForce RTX 4060 Laptop GPU, 8188 MiB", cap="8.9", args=("-LMStudio",))
        self.assertNotIn("Cerebro: Basalt", r.stdout, r.stdout + r.stderr)
        self.assertIn("https://lmstudio.ai/ (ábrelo", r.stdout, r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
