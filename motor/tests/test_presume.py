"""La respuesta final de un gimnasio daba por hechas tres protecciones y pantallas que no existían (m4342)."""
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agente.presume import presume
from agente.proyecto import Informe
from agente.readme_miente import readme_miente, respuesta_miente

APP = ('from pathlib import Path\nfrom flask import Flask\nfrom flask_login import LoginManager\n\napp = Flask(__name__)\n'
       'app.secret_key = Path(".secret_key").read_text()\n\n\ndef nuevo_usuario(u, clave):\n    u.set_password(clave)\n')
RESPUESTA = """**Seguridad implementada:**
- Contraseñas con hash (Werkzeug)
- Protección CSRF con Flask-WTF
- Secret key desde variable de entorno
- Roles con decoradores @admin_required

**Para usarlo:**
1. Abre http://127.0.0.1:5000
2. Cambiar la contraseña del admin desde la interfaz
"""


class Presume(unittest.TestCase):
    def proyecto(self, **archivos: str) -> Path:
        d = Path(tempfile.mkdtemp(prefix="test_presume_"))
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        for nombre, texto in (archivos or {"app.py": APP}).items():
            ruta = d / nombre.replace("__", "/").replace("_punto_", ".")
            ruta.parent.mkdir(parents=True, exist_ok=True)
            ruta.write_text(texto, encoding="utf-8")
        return d

    def test_las_cuatro_del_gimnasio(self):
        fuera = presume(self.proyecto(), RESPUESTA)
        self.assertEqual(len(fuera), 4, fuera)
        for frase, trozo in zip(fuera, ("CSRF", "variable de entorno", "«Flask-WTF»", "no tiene dónde cambiarla")):
            self.assertIn(trozo, frase)

    def test_si_esta_de_verdad_no_se_dice_nada(self):
        app = ('import os\nfrom flask_wtf import CSRFProtect\n\napp.secret_key = os.environ["CLAVE"]\n'
               '\n@app.route("/cambiar_password", methods=["POST"])\ndef cambiar_password():\n    pass\n')
        self.assertEqual(presume(self.proyecto(**{"app_punto_py": app}), RESPUESTA), [])

    def test_django_ya_trae_csrf_y_cambio_de_clave(self):
        ajustes = ('MIDDLEWARE = ["django.middleware.csrf.CsrfViewMiddleware"]\nINSTALLED_APPS = ["django.contrib.admin"]\n')
        texto = "Incluye protección CSRF. Puedes cambiar la contraseña en /admin.\n"
        self.assertEqual(presume(self.proyecto(**{"sitio__settings_punto_py": ajustes}), texto), [])

    def test_lo_que_falta_o_se_recomienda_no_presume(self):
        texto = ("Sin protección CSRF todavía.\n- Se recomienda añadir protección CSRF con Flask-WTF\n"
                 "- Podría usarse bcrypt\n\n## Mejoras futuras\n- Protección CSRF\n- Secret key en variable de entorno\n"
                 "- Cambiar la contraseña desde la interfaz\n\n## Riesgos\n- Ataque CSRF contra los formularios con token\n")
        self.assertEqual(presume(self.proyecto(), texto), [])

    def test_despues_del_apartado_de_mejoras_se_sigue_mirando(self):
        texto = "Pendiente:\n- informes\n\nSeguridad:\n- Protección CSRF activa\n"
        self.assertEqual(len(presume(self.proyecto(), texto)), 1)

    def test_recomendar_cambiar_la_clave_da_por_hecho_que_se_puede(self):
        for texto in ("Se recomienda cambiar las contraseñas por defecto.", "⚠️ **Importante**: Cambia estas contraseñas.",
                      "Puedes cambiar la contraseña cuando quieras."):
            self.assertEqual(len(presume(self.proyecto(), texto)), 1, texto)

    def test_cambiarla_a_mano_o_no_poder_no_presume(self):
        for texto in ("Cambia la contraseña en app.py.", "No se puede cambiar la contraseña desde la pantalla.",
                      "Cambia la clave secreta antes de publicar.", "La variable de entorno PATH debe tener Python."):
            self.assertEqual(presume(self.proyecto(), texto), [], texto)

    def test_un_menu_de_consola_que_la_cambia(self):
        menu = 'print("3. Cambiar contraseña")\n'
        self.assertEqual(presume(self.proyecto(**{"menu_punto_py": menu}), "Puedes cambiar la contraseña."), [])

    def test_la_libreria_pedida_en_requisitos_vale(self):
        d = self.proyecto(**{"app_punto_py": APP, "requirements_punto_txt": "Flask-WTF\n"})
        self.assertEqual(presume(d, "Usa Flask-WTF y Flask-Login."), [])

    def test_el_resumen_tambien_sin_python(self):
        d = self.proyecto(**{"servidor_punto_js": 'const express = require("express");\n'})
        self.assertIn("el resumen dice que hay protección CSRF", respuesta_miente(d, "Incluye protección CSRF.")[0])

    def test_el_readme_que_presume_es_un_error(self):
        d = self.proyecto(**{"app_punto_py": APP, "README_punto_md": "## Seguridad\n- Protección CSRF mediante Flask\n"})
        inf = Informe()
        readme_miente(d, inf)
        self.assertEqual(len(inf.errores), 1, inf.errores)
        self.assertIn("README.md: dice que hay protección CSRF", inf.errores[0])


if __name__ == "__main__":
    unittest.main()
