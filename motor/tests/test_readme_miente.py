"""El README mandaba copiar `taller.db` y abrir el 8000; el programa usaba `datos.db` y el 5050 (m4334)."""
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agente.cuentas_web import parejas_con_etiqueta_fija
from agente.proyecto import Informe
from agente.readme_miente import readme_miente, respuesta_miente
from agente.recorrido_web import _cuentas_del_readme
from agente.verificacion import claves_del_proyecto

APP = ('import os\nfrom flask import Flask\n\nDB = "datos.db"\napp = Flask(__name__)\n'
       'app.run(port=int(os.environ.get("PUERTO", "5050")))\n')
MAL = "# Taller\n\nAbre `http://127.0.0.1:8000`. La base de datos es `taller.db`; borra taller.db para empezar de cero.\n"
BIEN = "# Taller\n\nAbre http://127.0.0.1:5050. Tus datos están en datos.db.\n"


class Readme(unittest.TestCase):
    def mirar(self, readme: str, app: str = APP, **otros: str) -> list[str]:
        d = Path(tempfile.mkdtemp(prefix="test_readme_miente_"))
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        for nombre, texto in {"README.md": readme, "app.py": app, **{k.replace("__", "."): v for k, v in otros.items()}}.items():
            (d / nombre).write_text(texto, encoding="utf-8")
        inf = Informe()
        readme_miente(d, inf, claves_del_proyecto(d, sin_tests=True, con_env=True))
        return inf.errores

    def test_la_base_y_el_puerto_que_no_son(self):
        errores = self.mirar(MAL)
        self.assertEqual(len(errores), 2, errores)
        self.assertIn("«taller.db», pero el programa usa «datos.db»", errores[0])
        self.assertIn("puerto 8000, pero el programa abre en el 5050", errores[1])

    def test_el_que_dice_la_verdad(self):
        self.assertEqual(self.mirar(BIEN), [])

    def test_un_nombre_que_si_sale_en_el_proyecto(self):
        # Una copia de seguridad que escribe un .bat y un servicio aparte no son mentiras.
        readme = "Las copias van a copia.db. La IA debe estar en localhost:11434.\n"
        self.assertEqual(self.mirar(readme, copia__bat="copy datos.db copia.db\nset IA=localhost:11434\n"), [])

    def test_sin_saber_que_usa_el_programa_no_se_dice_nada(self):
        app = 'import uvicorn\nNOMBRE = "x"\nDB = f"{NOMBRE}.db"\nCONEXION = dict(port=5432)\n'
        self.assertEqual(self.mirar(MAL, app), [])

    def test_con_otra_pieza_delante_el_puerto_no_se_juzga(self):
        errores = self.mirar("Abre localhost:5173\n", package__json='{"scripts": {"dev": "vite"}}')
        self.assertEqual(errores, [])

    def test_la_clave_no_esta_donde_dice(self):
        errores = self.mirar("La contraseña inicial está en el archivo `clave_secreta.txt`.\n",
                             APP + 'cifrar("dueno1234")\n', clave_secreta__txt="0a1b2c3d" * 8)
        self.assertEqual(len(errores), 1, errores)
        self.assertIn("la contraseña está en «clave_secreta.txt», y ahí no está", errores[0])

    def test_las_cuentas_en_negrita(self):
        d = Path(tempfile.mkdtemp(prefix="test_readme_miente_"))
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        (d / "README.md").write_text("- Usuario inicial: **admin** / **admin123** (cámbiala al entrar).\n", encoding="utf-8")
        self.assertEqual(_cuentas_del_readme(d), [("admin", "admin123")])

    def test_la_cuenta_como_la_escribe_la_base(self):
        self.assertEqual(parejas_con_etiqueta_fija("usuario: dueno / contraseña: dueno1234"), [("dueno", "dueno1234")])
        self.assertEqual(parejas_con_etiqueta_fija("Usuario: el que quieras. Contraseña: la que pongas."), [])


class Respuesta(unittest.TestCase):
    """La respuesta final mandaba buscar la contraseña en el archivo de la llave de Flask (m4335)."""

    def decir(self, resumen: str, app: str = APP + 'cifrar("dueno1234")\n', **otros: str) -> list[str]:
        d = Path(tempfile.mkdtemp(prefix="test_readme_miente_"))
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        llave = "0a1b2c3d" * 8  # como `secrets.token_hex(32)`
        for nombre, texto in {"app.py": app, "clave_secreta.txt": llave, **{k.replace("__", "."): v for k, v in otros.items()}}.items():
            (d / nombre).write_text(texto, encoding="utf-8")
        return respuesta_miente(d, resumen, claves_del_proyecto(d, sin_tests=True, con_env=True))

    def test_como_lo_dijo_en_m4335(self):
        falsos = self.decir("La contraseña inicial está en el archivo `clave_secreta.txt` o puedes cambiarla desde usuarios.")
        self.assertEqual(len(falsos), 1, falsos)
        self.assertIn("«clave_secreta.txt»", falsos[0])

    def test_lo_que_es_verdad_o_no_manda_buscarla(self):
        for resumen in ("Las contraseñas se guardan cifradas en datos.db.",
                        "La clave secreta de las sesiones está en clave_secreta.txt.",
                        "La validación de la contraseña está en app.py.",
                        "La contraseña no está en clave_secreta.txt: es la de fábrica.",
                        "La contraseña inicial está en app.py.",
                        "Tus datos están en datos.db."):
            with self.subTest(resumen=resumen):
                self.assertEqual(self.decir(resumen), [])

    def test_el_archivo_que_si_la_tiene(self):
        self.assertEqual(self.decir("La contraseña está en el archivo .env.", _env="ADMIN_PASSWORD=Clave2026x\n"), [])
        self.assertEqual(self.decir("La contraseña está en el archivo inicial.txt.", inicial__txt="k3J9dLq0Zx\n"), [])

    def test_los_datos_y_el_puerto_tambien(self):
        falsos = self.decir("Abre http://127.0.0.1:8000; todo queda en taller.db.")
        self.assertEqual(len(falsos), 2, falsos)

    def test_el_cambio_de_nombre_que_se_quedo_a_medias(self):
        """m4336: «Rol 'produccion' cambiado a 'operario'», y el rol viejo seguía en otros archivos."""
        viejo = 'if usuario["rol"] == "produccion":\n    pass\n'
        for resumen in ("- Rol 'produccion' cambiado a 'operario' (rol existente en el sistema)",
                        "Cambié el rol `produccion` por `operario`.", "Renombré 'produccion' a 'operario'."):
            with self.subTest(resumen=resumen):
                falsos = self.decir(resumen, mecanicos__py=viejo)
                self.assertEqual(len(falsos), 1, falsos)
                self.assertIn("«produccion» sigue en mecanicos.py:1", falsos[0])

    def test_el_cambio_completo_o_que_no_afirma(self):
        viejo = 'if usuario["rol"] == "produccion":\n    pass\n'
        for resumen, archivo in (("Cambié el rol 'produccion' por 'operario'.", 'if usuario["rol"] == "operario":\n    pass\n'),
                                 ("No cambié el rol 'produccion' por 'operario'.", viejo),
                                 ("Puedes cambiar 'produccion' por 'operario'.", viejo),
                                 ("Cambié el rol 'Produccion' por 'Operario'.", 'rol = "Produccion"\n'),
                                 ("Cambié el rol 'produccion' por 'operario'.", 'CONVERSION = {"produccion": "operario"}  # rol\n'),
                                 ("Cambié el rol 'produccion' por 'operario'.", 'control(tipo="produccion")\n'),
                                 ("Cambié el rol 'produccion' por 'operario' en app.py.", viejo)):
            with self.subTest(resumen=resumen, archivo=archivo):
                self.assertEqual(self.decir(resumen, mecanicos__py=archivo), [])


if __name__ == "__main__":
    unittest.main()
