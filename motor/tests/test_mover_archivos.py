"""verificar prueba de verdad un programa que mueve archivos: sobre una carpeta inventada, ordenar dos veces y deshacer."""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from agente.entorno import aislar_temporales, soltar_temporales  # noqa: E402
from agente.mover_archivos import probar_movimientos  # noqa: E402
from agente.proyecto import Informe  # noqa: E402
from test_agente import borrar  # noqa: E402

ORGANIZADOR = '''import argparse, json, shutil
from pathlib import Path

LOG = ".registro.json"


def destino(base, f, usados):
    d = base / {".jpg": "Imagenes", ".pdf": "Documentos"}.get(f.suffix, "Otros")
    nuevo = d / f.name
%(libre)s
    usados.add(nuevo)
    return nuevo


def ordenar(base, simular):
    usados, hechos = set(), []
    for f in sorted(p for p in base.rglob("*") if p.is_file() and p.name != LOG):
%(salta)s
        nuevo = destino(base, f, usados)
        print(f, "->", nuevo)
        if not simular%(y_simula)s:
            nuevo.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(f), str(nuevo))
            hechos.append([str(f), str(nuevo)])
%(apunta)s
%(guarda)s


def deshacer(base):
    log = base / LOG
    if not log.exists():
        return print("nada que deshacer")
    for origen, nuevo in reversed(json.loads(log.read_text())):
        Path(origen).parent.mkdir(parents=True, exist_ok=True)
%(vuelta)s
    log.unlink()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("carpeta", type=Path, nargs="?")
    parser.add_argument("--simular", action="store_true")
    parser.add_argument("--ejecutar", action="store_true")
    parser.add_argument("--deshacer", action="store_true")
    a = parser.parse_args()
    if not a.carpeta:
        return parser.print_help()
    if a.deshacer:
        return deshacer(a.carpeta)
    if not a.simular and not a.ejecutar and input("¿Ordenar? (s/n): ") != "s":
        return
    ordenar(a.carpeta, a.simular)


if __name__ == "__main__":
    main()
'''
PISA_AL_VOLVER = "        shutil.move(nuevo, origen)"
# Como el de m4346: subcomandos, y «deshacer» exige que se le diga cuál es el registro.
CON_SUBCOMANDOS = '''def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="orden", required=True)
    o = sub.add_parser("organizar")
    o.add_argument("carpeta", type=Path)
    o.add_argument("--ejecutar", action="store_true")
    d = sub.add_parser("deshacer")
    d.add_argument("%s", type=Path)
    a = parser.parse_args()
    if a.orden == "deshacer":
        globals()["LOG"] = a.%s.name
        return deshacer(a.%s.parent)
    ordenar(a.carpeta, not a.ejecutar)


if __name__ == "__main__":
    main()
'''


def por_subcomandos(programa: str, argumento: str = "log") -> str:
    return programa.split("def main():")[0] + CON_SUBCOMANDOS % ((argumento,) * 3)
BIEN = {"vuelta": "        if not Path(origen).exists():\n            shutil.move(nuevo, origen)",
        "libre": "    n = 1\n    while nuevo.exists() or nuevo in usados:\n        nuevo = d / f'{f.stem}_{n}{f.suffix}'\n        n += 1",
        "salta": "        if f.parent.name in ('Imagenes', 'Documentos', 'Otros'):\n            continue",
        "y_simula": "", "guarda": "    if hechos:\n        (base / LOG).write_text(json.dumps(hechos))",
        "apunta": "            (base / LOG).write_text(json.dumps(hechos))"}  # cada movimiento, al hacerlo
# Como el de m4341: lo ya ordenado choca consigo mismo y el registro se pisa aunque no se haya movido nada.
REPITE = BIEN | {"salta": "        pass", "guarda": "    (base / LOG).write_text(json.dumps(hechos))"}
PISA = BIEN | {"libre": "    pass"}
SIMULA_MAL = BIEN | {"y_simula": " or simular"}
# Como el de m4343: menú que se repite, confirmaciones con «no» por defecto y la carpeta opcional.
MENU = '''import json, shutil, sys
from pathlib import Path

LOG = ".registro.json"


def pedir(texto, opciones, defecto):
    while True:
        try:
            r = input(f"{texto} [{defecto}]: ").strip()
        except EOFError:
            return defecto
        if not r:
            return defecto
        if r in opciones:
            return r
        print("Opciones válidas:", ", ".join(opciones))


def organizar(base):
    pedir("¿Organizar también por fecha (subcarpeta YYYY-MM)?", ["s", "n"], "s")
    plan = [p for p in sorted(base.rglob("*")) if p.is_file() and p.name != LOG
            and p.parent.name not in ("Imagenes", "Otros")]
    print("¿Ejecutar esta organización?")
    if pedir("  s = sí, n = no", ["s", "n"], "n") != "s":
        return print("Cancelado")
    hechos = []
    for f in plan:
        d = base / ("Imagenes" if f.suffix == ".jpg" else "Otros")
        d.mkdir(exist_ok=True)
        n, nuevo = 1, d / f.name
        while %(ocupado)s:
            nuevo, n = d / f"{f.stem}_{n}{f.suffix}", n + 1
        shutil.move(str(f), str(nuevo))
        hechos.append([str(f), str(nuevo)])
%(apunta)s
    if hechos:
        (base / LOG).write_text(json.dumps(hechos))


def deshacer(base):
    log = base / LOG
    if not log.exists():
        return print("Nada que deshacer")
    if input("¿Cuál deshacer? (número, o 's' para salir): ") != "1":
        return
    for origen, nuevo in reversed(json.loads(log.read_text())):
        Path(origen).parent.mkdir(parents=True, exist_ok=True)
%(vuelta)s
    log.unlink()


dada = %(dada)s
while True:
    print("  1. Organizar una carpeta")
    print("  2. Deshacer una operación")
    print("  3. Salir")
    op = pedir("Opción", ["1", "2", "3"], "1")
    if op == "3":
        break
    carpeta = dada or Path(input("Carpeta a organizar: ").strip())
    organizar(carpeta) if op == "1" else deshacer(carpeta)
'''
CON_ARGUMENTO = {"vuelta": BIEN["vuelta"], "ocupado": "nuevo.exists()", "dada": "Path(sys.argv[1]) if len(sys.argv) > 1 else None",
                 "apunta": "        (base / LOG).write_text(json.dumps(hechos))"}
REGISTRO_COMUN = 'LOG = str(Path(__file__).parent / "registro.json")'  # uno solo para todas las carpetas
VUELTA_QUE_SIGUE = ("        try:\n            if not Path(origen).exists():\n                shutil.move(nuevo, origen)\n"
                    "        except OSError as error:\n            print('no pude devolver', error)")


class MoverArchivos(unittest.TestCase):
    def probar(self, archivos: dict[str, str]) -> Informe:
        base = Path(tempfile.mkdtemp(prefix="prueba_mover_"))
        self.addCleanup(borrar, base)
        raiz = base / "p"
        raiz.mkdir()
        for nombre, texto in archivos.items():
            (raiz / nombre).write_text(texto, encoding="utf-8")
        # Como en una misión: el TEMP de los comandos es .agente/tmp, dentro del proyecto. Con el del usuario la sonda
        # sí veía las pérdidas y en la medición m4343 dijo que no perdía nada.
        aislar_temporales(raiz / ".agente" / "tmp")
        self.addCleanup(soltar_temporales)
        inf = Informe()
        probar_movimientos(raiz, sorted(raiz.glob("*.py")), sys.executable, inf, raiz / "main.py")
        return inf

    def test_el_que_esta_bien_pasa(self):
        inf = self.probar({"main.py": ORGANIZADOR % BIEN})
        self.assertEqual(inf.errores, [])
        self.assertEqual(inf.avisos, [])
        self.assertIn("ordenar dos veces, deshacer", "\n".join(inf.ok))

    def test_deshacer_que_no_admite_ejecutar(self):
        texto = (ORGANIZADOR % BIEN).replace("    if not a.carpeta:\n", "    if a.ejecutar and a.deshacer:\n"
                                             "        parser.error('o una cosa o la otra')\n    if not a.carpeta:\n")
        self.assertEqual(self.probar({"main.py": texto}).errores, [])

    def test_deshacer_que_exige_ejecutar(self):
        texto = (ORGANIZADOR % BIEN).replace("return deshacer(a.carpeta)",
                                             "return deshacer(a.carpeta) if a.ejecutar else print('se desharía')")
        inf = self.probar({"main.py": texto})
        self.assertEqual((inf.errores, inf.avisos), ([], []))

    def test_la_segunda_pasada_y_deshacer(self):
        texto = "\n".join(self.probar({"main.py": ORGANIZADOR % REPITE}).errores)
        self.assertIn("SEGUNDA vez", texto)
        self.assertIn("tras ordenar dos veces, deshacer ya no devuelve", texto)

    def test_un_nombre_repetido_pisa_un_archivo(self):
        texto = "\n".join(self.probar({"main.py": ORGANIZADOR % PISA}).errores)
        self.assertIn("se pierden archivos", texto)

    def test_planear_todo_antes_de_mover_pisa_archivos(self):
        # m4342: mira si el destino existe al hacer la lista, cuando todavía no se ha movido ninguno.
        texto = (ORGANIZADOR % (BIEN | {"guarda": "    for origen, nuevo in hechos:\n"
                                        "        Path(nuevo).parent.mkdir(parents=True, exist_ok=True)\n"
                                        "        shutil.move(origen, nuevo)\n" + BIEN["guarda"]}))
        antes = texto
        texto = texto.replace(" or nuevo in usados", "").replace(
            "            nuevo.parent.mkdir(parents=True, exist_ok=True)\n            shutil.move(str(f), str(nuevo))\n", "")
        self.assertEqual(len(antes.splitlines()) - len(texto.splitlines()), 2)
        self.assertIn("se pierden archivos", "\n".join(self.probar({"main.py": texto}).errores))

    def test_una_copia_repetida_tampoco_se_puede_perder(self):
        libre = BIEN["libre"].replace("nuevo.exists() or nuevo in usados",
                                      "nuevo.exists() and nuevo.read_bytes() != f.read_bytes()")
        texto = "\n".join(self.probar({"main.py": ORGANIZADOR % (BIEN | {"libre": libre})}).errores)
        self.assertIn("se pierden archivos", texto)
        self.assertIn("informe.pdf", texto)

    def test_borrar_repetidos_preguntando_no_bloquea(self):
        guarda = BIEN["guarda"] + (
            "\n    if not simular and input('¿Borrar los repetidos? (s/n): ') == 's':\n"
            "        vistos = set()\n"
            "        for p in sorted(p for p in base.rglob('*') if p.is_file() and p.name != LOG):\n"
            "            if p.read_bytes() in vistos:\n"
            "                p.unlink()\n"
            "            else:\n"
            "                vistos.add(p.read_bytes())")
        inf = self.probar({"main.py": ORGANIZADOR % (BIEN | {"guarda": guarda})})
        self.assertEqual(inf.errores, [])
        self.assertIn("pregunta si borra los repetidos", "\n".join(inf.avisos))

    def test_deshacer_no_puede_pisar_un_archivo_nuevo(self):
        # banco de fallos, 45-archivos: la segunda pasada se niega y --deshacer deja caer el viejo encima del nuevo.
        programa = ORGANIZADOR % (BIEN | {"vuelta": PISA_AL_VOLVER})
        texto = "\n".join(self.probar({"main.py": programa}).errores)
        self.assertIn("al deshacer se pierden archivos", texto)

    def test_con_menu_deshacer_tampoco_puede_pisar(self):
        texto = "\n".join(self.probar({"main.py": MENU % (CON_ARGUMENTO | {"vuelta": PISA_AL_VOLVER})}).errores)
        self.assertIn("al deshacer se pierden archivos", texto)

    def test_deshacer_que_mira_los_sitios_antes_de_empezar_pisa_tras_dos_pasadas(self):
        guarda = ("    antes = json.loads((base / LOG).read_text()) if (base / LOG).exists() else []\n"
                  "    if hechos:\n        (base / LOG).write_text(json.dumps(antes + hechos))")
        programa = (ORGANIZADOR % (BIEN | {"guarda": guarda, "vuelta": PISA_AL_VOLVER, "apunta": ""})).replace(
            "    for origen, nuevo in reversed(json.loads(log.read_text())):\n",
            "    libres = [(o, n) for o, n in reversed(json.loads(log.read_text())) if not Path(o).exists()]\n"
            "    for origen, nuevo in libres:\n")
        self.assertIn("libres", programa)
        texto = "\n".join(self.probar({"main.py": programa}).errores)
        self.assertIn("al deshacer se pierden archivos", texto)

    def test_deshacer_que_pide_el_registro_se_prueba(self):
        inf = self.probar({"main.py": por_subcomandos(ORGANIZADOR % BIEN)})
        self.assertEqual((inf.errores, inf.avisos), ([], []))
        self.assertIn("ordenar dos veces, deshacer", "\n".join(inf.ok))

    def test_deshacer_que_pide_el_registro_no_puede_pisar(self):
        programa = por_subcomandos(ORGANIZADOR % (BIEN | {"vuelta": PISA_AL_VOLVER}))
        self.assertIn("al deshacer se pierden archivos", "\n".join(self.probar({"main.py": programa}).errores))

    def test_un_registro_por_pasada_y_el_ultimo_vacio_no_es_un_fallo(self):
        programa = por_subcomandos(ORGANIZADOR % (BIEN | {"guarda": "    (base / LOG).write_text(json.dumps(hechos))"}))
        programa = programa.replace('LOG = ".registro.json"', 'LOG = f".registro-{__import__(\'time\').time_ns()}.json"')
        programa = programa.replace("p.name != LOG", 'not p.name.startswith(".registro")')
        self.assertEqual(self.probar({"main.py": programa}).errores, [])

    def test_un_registro_viejo_en_el_proyecto_no_impide_probarlo(self):
        programa = por_subcomandos(ORGANIZADOR % (BIEN | {"vuelta": PISA_AL_VOLVER}))
        programa = programa.replace('LOG = ".registro.json"', 'LOG = str(Path(__file__).parent / "registro.json")')
        inf = self.probar({"main.py": programa, "registro.json": "[]"})
        self.assertIn("al deshacer se pierden archivos", "\n".join(inf.errores))

    def test_deshacer_que_no_se_puede_probar_se_avisa(self):
        inf = self.probar({"main.py": por_subcomandos(ORGANIZADOR % BIEN, "cuantos")})
        self.assertEqual(inf.errores, [])
        self.assertIn("tiene «deshacer» y NO he podido probarlo", "\n".join(inf.avisos))
        self.assertNotIn("deshacer", "\n".join(inf.ok))

    def test_deshacer_que_pregunta_antes_de_pisar_no_bloquea(self):
        vuelta = ("        if not Path(origen).exists() or input(f'¿Sobrescribir {origen}? (s/n): ') == 's':\n"
                  "            shutil.move(nuevo, origen)")
        self.assertEqual(self.probar({"main.py": ORGANIZADOR % (BIEN | {"vuelta": vuelta})}).errores, [])

    def test_la_simulacion_no_puede_mover(self):
        texto = "\n".join(self.probar({"main.py": ORGANIZADOR % SIMULA_MAL}).errores)
        self.assertIn("SIMULACIÓN", texto)

    def test_subcomandos_y_destino_aparte(self):
        inf = self.probar({"main.py": '''import argparse, shutil
from pathlib import Path

p = argparse.ArgumentParser()
sub = p.add_subparsers(dest="orden")
o = sub.add_parser("organizar")
o.add_argument("--origen", required=True)
o.add_argument("--destino", required=True)
a = p.parse_args()
for f in sorted(Path(a.origen).rglob("*")):
    if f.is_file():
        Path(a.destino).mkdir(exist_ok=True)
        shutil.move(str(f), str(Path(a.destino) / f.name))
'''})
        self.assertIn("se pierden archivos", "\n".join(inf.errores))

    def test_sin_carpeta_por_argumento_ni_pregunta_se_avisa(self):
        inf = self.probar({"main.py": "import os, shutil\nfor n in os.listdir('entrada'):\n"
                                      "    shutil.move('entrada/' + n, 'entrada/' + n + '.bak')\n"})
        self.assertEqual(inf.errores, [])
        self.assertIn("NO he podido probar", "\n".join(inf.avisos))

    def test_la_carpeta_se_le_contesta_si_la_pregunta(self):
        inf = self.probar({"main.py": "import os, shutil\ncarpeta = input('Carpeta: ')\nfor n in os.listdir(carpeta):\n"
                                      "    r = os.path.join(carpeta, n)\n    shutil.move(r, r + '.bak')\n"})
        self.assertIn("SEGUNDA vez", "\n".join(inf.errores))

    def test_con_menu_se_elige_ordenar_confirmar_y_deshacer(self):
        inf = self.probar({"main.py": MENU % CON_ARGUMENTO})
        self.assertEqual((inf.errores, inf.avisos), ([], []))
        self.assertIn("ordenar dos veces, deshacer", "\n".join(inf.ok))

    def test_con_menu_y_sin_argumento_se_le_contesta_la_carpeta(self):
        inf = self.probar({"main.py": MENU % (CON_ARGUMENTO | {"dada": "None"})})
        self.assertEqual((inf.errores, inf.avisos), ([], []))
        self.assertIn("ordenar dos veces, deshacer", "\n".join(inf.ok))

    def test_con_menu_un_nombre_repetido_pisa_un_archivo(self):
        inf = self.probar({"main.py": MENU % (CON_ARGUMENTO | {"ocupado": "False"})})
        self.assertIn("se pierden archivos", "\n".join(inf.errores))

    def test_no_se_ejecuta_lo_que_va_a_las_carpetas_del_usuario(self):
        inf = self.probar({"main.py": "import shutil, sys\nfrom pathlib import Path\n"
                                      "for f in (Path.home() / 'Downloads').iterdir():\n    shutil.move(f, sys.argv[1])\n"})
        self.assertEqual(inf.errores, [])
        self.assertIn("carpetas del usuario", "\n".join(inf.avisos))

    def test_las_rutas_de_ejemplo_no_son_carpetas_del_usuario(self):
        """m4344: un ejemplo de uso con «C:\\Mis Fotos» en la documentación dejaba el programa sin probar."""
        ejemplos = ('"""Uso: python main.py "C:\\\\Mis Fotos" (o ~/Downloads)."""\n'
                    "# por ejemplo Path.home() / 'Downloads'\n")
        ayuda = ("    print('Ejemplo: python main.py \"C:/Mis Fotos\"')\n"
                 "    parser = argparse.ArgumentParser(epilog=f'como C:/Users/{1}/Fotos')\n")
        texto = ejemplos + (ORGANIZADOR % BIEN).replace("    parser = argparse.ArgumentParser()\n", ayuda)
        self.assertIn("epilog", texto)
        inf = self.probar({"main.py": texto})
        self.assertEqual((inf.errores, inf.avisos), ([], []))
        self.assertIn("ordenar dos veces, deshacer", "\n".join(inf.ok))

    def test_una_ruta_fija_en_el_codigo_tampoco_se_ejecuta(self):
        inf = self.probar({"main.py": "import shutil, sys\nfrom pathlib import Path\nDE = 'C:\\\\Users\\\\x\\\\Downloads'\n"
                                      "for f in Path(DE).iterdir():\n    shutil.move(f, sys.argv[1])\n"})
        self.assertIn("carpetas del usuario", "\n".join(inf.avisos))

    def test_apuntar_solo_al_acabar_no_deja_deshacer_lo_cortado(self):
        # m4347: el registro se escribía después de moverlo todo; cortado a medias, deshacer no devolvía nada.
        errores = self.probar({"main.py": ORGANIZADOR % (BIEN | {"apunta": ""})}).errores
        self.assertEqual(len(errores), 1, errores)
        self.assertIn("se corta a medias", errores[0])

    def test_con_preguntas_tambien_se_prueba_el_corte(self):
        errores = self.probar({"main.py": MENU % (CON_ARGUMENTO | {"apunta": ""})}).errores
        self.assertIn("se corta a medias", "\n".join(errores))

    def test_apuntar_antes_de_mover_tambien_vale(self):
        despues = "            shutil.move(str(f), str(nuevo))\n            hechos.append([str(f), str(nuevo)])\n"
        programa = ORGANIZADOR % BIEN
        self.assertIn(despues + BIEN["apunta"], programa)
        programa = programa.replace(despues + BIEN["apunta"], "            hechos.append([str(f), str(nuevo)])\n"
                                    + BIEN["apunta"] + "\n            shutil.move(str(f), str(nuevo))")
        inf = self.probar({"main.py": programa})
        self.assertEqual(inf.errores, [])
        self.assertIn("deshacer lo cortado a medias", "\n".join(inf.ok))

    def test_un_solo_registro_para_todas_las_carpetas_se_pisa(self):
        # m4348: ordenar otra carpeta pisaba el registro y la primera ya no se podía deshacer.
        programa = (ORGANIZADOR % BIEN).replace('LOG = ".registro.json"', REGISTRO_COMUN)
        errores = self.probar({"main.py": programa}).errores
        self.assertEqual(len(errores), 1, errores)
        self.assertIn("OTRA carpeta", errores[0])

    def test_un_registro_comun_que_guarda_cada_carpeta_vale(self):
        apunta = ("            registro = json.loads((base / LOG).read_text()) if (base / LOG).exists() else {}\n"
                  "            registro[str(base)] = hechos\n            (base / LOG).write_text(json.dumps(registro))")
        programa = (ORGANIZADOR % (BIEN | {"apunta": apunta, "guarda": ""})).replace('LOG = ".registro.json"',
                                                                                     REGISTRO_COMUN)
        programa = programa.replace("json.loads(log.read_text())):", "json.loads(log.read_text()).get(str(base), [])):")
        programa = programa.replace("    log.unlink()\n", "    resto = json.loads(log.read_text())\n"
                                    "    resto.pop(str(base), None)\n    log.write_text(json.dumps(resto))\n")
        inf = self.probar({"main.py": programa})
        self.assertEqual(inf.errores, [])
        self.assertIn("deshacer con otra carpeta ordenada después", "\n".join(inf.ok))

    def test_borrar_el_registro_sin_haber_devuelto_todo_no_deja_reintentar(self):
        # m4348: con un archivo en uso, seguía con los demás y borraba el registro.
        errores = self.probar({"main.py": ORGANIZADOR % (BIEN | {"vuelta": VUELTA_QUE_SIGUE})}).errores
        self.assertEqual(len(errores), 1, errores)
        self.assertIn("reintentar", errores[0])

    def test_conservar_en_el_registro_lo_que_no_volvio_vale(self):
        programa = ORGANIZADOR % (BIEN | {"vuelta": VUELTA_QUE_SIGUE})
        self.assertIn("    log.unlink()\n", programa)
        programa = programa.replace("    log.unlink()\n", "    quedan = [[o, n] for o, n in json.loads(log.read_text())"
                                    " if not Path(o).exists()]\n"
                                    "    log.write_text(json.dumps(quedan)) if quedan else log.unlink()\n")
        inf = self.probar({"main.py": programa})
        self.assertEqual(inf.errores, [])
        self.assertIn("reintentar un deshacer con un archivo en uso", "\n".join(inf.ok))

    def test_deshacer_tras_borrar_las_carpetas_vaciadas(self):
        crea = "        Path(origen).parent.mkdir(parents=True, exist_ok=True)\n"
        programa = (ORGANIZADOR % BIEN).replace(crea, crea.replace("Path(origen)", "Path(nuevo)"))
        errores = "\n".join(self.probar({"main.py": programa}).errores)
        self.assertIn("carpetas que quedaron vacías", errores)
        self.assertIn("carpetas vaciadas", "\n".join(self.probar({"main.py": ORGANIZADOR % BIEN}).ok))

    def test_guardar_con_temporal_no_es_mover_archivos(self):
        inf = self.probar({"main.py": "from pathlib import Path\ntmp = Path('a.tmp')\ntmp.write_text('x')\n"
                                      "tmp.rename('a.json')\n"})
        self.assertEqual((inf.errores, inf.avisos, inf.ok), ([], [], []))


if __name__ == "__main__":
    unittest.main()
