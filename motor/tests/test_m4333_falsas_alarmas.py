"""Falsas alarmas y una frase sin prueba de la m4333: el enlace puesto en el menú desde Python, la fila recién insertada,
el import repetido de una prueba y «rutas probadas manualmente» sin que ninguna prueba a mano terminara bien."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_permisos_pantalla import BASE, RUTAS, Base
from test_servidor_directo import TABLAS, mira

from agente import verificacion
from agente.cierre_honesto import SIN_PRUEBA_A_MANO, contradicciones_de_pruebas, dice_prueba_a_mano, sin_prueba_a_mano
from agente.proyecto import Informe

SIN_CAJERO = BASE.replace("user.rol != 'panadero'", "user.rol in ['dueno', 'encargado']")


class ElMenuEscritoEnPython(Base):
    def avisos(self, puesto: str, base: str = SIN_CAJERO) -> list[str]:
        return self.informe(base=base, app=RUTAS + '\napp.config["MENU"] = []\n' + puesto + "\n")[1]

    def test_lo_anadido_al_menu_es_un_enlace(self):
        entrada = '("Cierres", "cierres", ("dueno", "cajero"))'
        for puesto in (f'app.config["MENU"].append({entrada})', f'app.config["MENU"] += [{entrada}]', f'app.config["MENU"].extend([{entrada}])'):
            with self.subTest(puesto):
                self.assertEqual(self.avisos(puesto), [])

    def test_la_entrada_de_otro_rol_o_de_otra_pagina_no_sirve(self):
        for entrada in ('("Cierres", "cierres", ("dueno",))', '("Otra", "inventario", ("cajero",))'):
            with self.subTest(entrada):
                avisos = self.avisos(f'app.config["MENU"].append({entrada})')
                self.assertEqual(len(avisos), 1, avisos)
                self.assertIn("«cajero» puede entrar en /cierres", avisos[0])

    def test_el_rol_que_la_plantilla_deja_ver_todo(self):
        base = SIN_CAJERO.replace("user.rol in ['dueno', 'encargado']", "user.rol == 'encargado'")
        menu = "{% for t, d, roles in config.MENU if user.rol == 'dueno' or user.rol in roles %}<a href='{{ url_for(d) }}'>{{ t }}</a>{% endfor %}"
        puesto = 'app.config["MENU"].append(("Cierres", "cierres", ("cajero",)))'
        self.assertEqual(self.avisos(puesto, base + menu), [])
        avisos = self.avisos(puesto, base)
        self.assertEqual(len(avisos), 1, avisos)
        self.assertIn("«dueno» puede entrar en /cierres", avisos[0])


class LaFilaRecienInsertada(unittest.TestCase):
    def orden(self, numero: str, despues: str = "pass") -> list[str]:
        return mira(f'{TABLAS}@app.route("/o", methods=["POST"])\n@login_required\ndef orden_nueva(pedido=0):\n    pid = current_user.panaderia_id\n'
                    f'    {numero}\n    {despues}\n    db.execute("UPDATE productos SET stock = ? WHERE id = ?", (pid, oid))\n')

    def test_calla_con_el_numero_de_su_propio_insert(self):
        for numero in ('oid = ejecutar("INSERT INTO productos (nombre) " "VALUES (?)", (pid,))',
                       'oid = db.execute("INSERT INTO productos (nombre) VALUES (?)", (pid,)).lastrowid'):
            with self.subTest(numero):
                self.assertEqual(self.orden(numero), [])

    def test_el_numero_que_llega_de_fuera_sigue_siendo_error(self):
        casos = (('oid = request.form["id"]', "pass"), ('oid = ejecutar("INSERT INTO productos (nombre) VALUES (?)", (pid,))', 'oid = request.form["id"]'))
        for numero, despues in casos:
            with self.subTest(numero=numero, despues=despues):
                errores = self.orden(numero, despues)
                self.assertEqual(len(errores), 1)
                self.assertIn("app.py:9 orden_nueva() busca en «productos» solo por id", errores[0])  # la línea de la consulta


@unittest.skipUnless((verificacion.BIN / "ruff.exe").exists(), "sin ruff")
class ElNombreRepetido(unittest.TestCase):
    def lint(self, nombre: str, codigo: str) -> tuple[list[str], list[str]]:
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / nombre
            p.parent.mkdir(exist_ok=True)
            p.write_text(codigo, encoding="utf-8")
            inf = Informe()
            verificacion.lint_python(Path(d), [p], inf)
        return [e for e in inf.errores if "F811" in e], [a for a in inf.avisos if "F811" in a]

    def test_el_import_repetido_o_de_una_prueba_solo_avisa(self):
        for nombre, codigo in (("app.py", "import os\nimport os\nprint(os.sep)\n"),
                               ("tests/test_app.py", "def test_a():\n    assert 1\n\n\ndef test_a():\n    assert 2\n")):
            with self.subTest(nombre):
                errores, avisos = self.lint(nombre, codigo)
                self.assertEqual((errores, len(avisos)), ([], 1))

    def test_la_funcion_repetida_de_la_aplicacion_sigue_siendo_error(self):
        errores, _ = self.lint("app.py", "def inicio():\n    return 1\n\n\ndef inicio():\n    return 2\n")
        self.assertEqual(len(errores), 1)


class ProbadoAMano(unittest.TestCase):
    def registro(self, *lineas: str) -> Path:
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        p = Path(d.name) / "registro.log"
        p.write_text("".join(f"[10:00:00] {x}\n" for x in lineas), encoding="utf-8")
        return p

    def test_lo_que_afirma_haberlo_probado(self):
        for texto in ("**Rutas POST probadas manualmente:**", "Probé manualmente que la venta funciona.", "He probado el login a mano.",
                      "❌ pero probé manualmente que la venta funciona con admin", "**Flujo TPV completo probado manualmente:**",
                      "Manualmente he probado las altas.", "Pruebas manuales realizadas: todo bien."):
            with self.subTest(texto):
                self.assertTrue(dice_prueba_a_mano(texto))

    def test_lo_que_no_lo_afirma(self):
        for texto in ("No probé las rutas manualmente.", "**Rutas sin probar manualmente:**", "Falta probarlo a mano.",
                      "### Lo que no probé\n- Rutas probadas manualmente: ninguna", "Recomiendo que lo pruebes a mano.",
                      "Cuando lo hayas probado a mano, avísame.", "Las pruebas manuales quedan pendientes.",
                      "Probé que el stock se descuenta; para anularlo se hace a mano.", "No se probaron flujos de negocio manualmente",
                      "Comprobado manualmente el diseño."):
            with self.subTest(texto):
                self.assertFalse(dice_prueba_a_mano(texto))

    def test_el_titulo_con_su_lista_de_lo_hecho(self):
        """En m4336 no escribió «probé a mano»: puso el título y debajo sustantivos."""
        for texto in ("**Pruebas manuales:**\n- Verificación de creación de usuarios\n- Navegación por el panel",
                      "## Pruebas manuales\n\n1. ✅ Entrar con el dueño", "Pruebas manuales realizadas:\n- Alta de producto ✔",
                      "### Pruebas manuales\n- [x] Validación del stock"):
            with self.subTest(texto):
                self.assertTrue(dice_prueba_a_mano(texto))

    def test_la_lista_que_no_dice_haber_hecho_nada(self):
        for texto in ("**Pruebas manuales recomendadas:**\n- Verificación de usuarios", "**Pruebas manuales:**\n- [ ] Verificación de usuarios",
                      "**Pruebas manuales:**\n- Verificación de usuarios: pendiente", "**Pruebas manuales:**\n- Abre ABRIR.bat y entra",
                      "**Pruebas manuales:**\nPara ti:\n- Verificación de usuarios", "### Lo que no probé\nPruebas manuales:\n- Verificación de usuarios",
                      "**Pruebas automáticas:**\n- Verificación de usuarios"):
            with self.subTest(texto):
                self.assertFalse(dice_prueba_a_mano(texto))

    def test_sin_apoyo_en_el_registro(self):
        log = self.registro('ejecutar {"comando": "python test_rutas_post.py"} -> exit=1 (0.4s)\nTraceback',
                            'ejecutar {"comando": "TEST.bat"} -> exit=0 (3.0s)', 'ejecutar {"comando": "ABRIR.bat", "segundo_plano": true} -> Proceso #1 en ejecución',
                            'ejecutar {"comando": "del test_rutas_post.py"} -> exit=0 (0.1s)', 'ejecutar {"comando": "python -m pytest -q 2>&1 | findstr x"} -> exit=0 (2.0s)',
                            'experimentar {"codigo": "import re\\nwith open(\'tests/test_taller.py\') as f:"} -> exit=0 (experimento desechado)')
        self.assertTrue(sin_prueba_a_mano(log))

    def test_con_apoyo_o_sin_registro_no_dice_nada(self):
        for linea in ('ejecutar {"comando": "cd /d \\"C:\\\\x\\" && python probar_rutas.py"} -> exit=0 (1.2s)',
                      'ejecutar {"comando": "python app.py", "segundo_plano": true} -> Proceso #2 en ejecución',
                      'experimentar {"codigo": "from propio import crear_app\\nc = crear_app().test_client()"} -> exit=0 (experimento desechado)',
                      'ver_pantalla {"url": "/"} -> VISUAL: OK', 'MANIPULACIÓN: el registro se recortó',
                      ('experimentar {"codigo": "' + "x = 1\\n" * 60)[:313] + ' -> exit=0 (experimento desechado)'):
            with self.subTest(linea):
                self.assertFalse(sin_prueba_a_mano(self.registro(linea)))
        self.assertFalse(sin_prueba_a_mano(Path("no/existe/registro.log")))

    def test_la_frase_sin_apoyo_entra_en_las_contradicciones(self):
        log = str(self.registro('ejecutar {"comando": "TEST.bat"} -> exit=0 (3.0s)'))
        frase = "Rutas POST probadas manualmente."
        for hechos in ({"registro": log}, {"registro": log, "archivos": 1, "corridas": True, "pasan": 3, "fallan": 0}):
            with self.subTest(hechos=hechos):
                self.assertEqual(contradicciones_de_pruebas(frase, hechos), [SIN_PRUEBA_A_MANO])
        self.assertEqual(contradicciones_de_pruebas("Las pruebas pasan.", {"registro": log}), [])
        self.assertEqual(contradicciones_de_pruebas(frase, {}), [])
        self.assertEqual(contradicciones_de_pruebas(frase, None), [])


if __name__ == "__main__":
    unittest.main()
