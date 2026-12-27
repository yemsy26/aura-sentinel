"""Pylint sobre el proyecto revisado sin ejecutar nada suyo. Se lanza aparte: python -I lanzar_pylint.py CARPETA archivos…

pylint antepone las carpetas del proyecto a sys.path mientras analiza y astroid importa algunos módulos: un difflib.py o un
colorama.py del proyecto se ejecutarían. La guarda impide cargar lo que viva dentro de la carpeta revisada, y --rcfile=
vacío impide que lea su configuración (un init-hook es código).
"""
import os
import sys
from importlib.machinery import PathFinder

RAIZ = os.path.normcase(os.path.realpath(sys.argv[1])) + os.sep
# El entorno del motor puede estar dentro de la carpeta revisada (el motor revisándose a sí mismo): es nuestro.
PROPIO = tuple(os.path.normcase(os.path.realpath(p)) + os.sep for p in (sys.prefix, sys.base_prefix))


def dentro(ruta: str) -> bool:
    real = os.path.normcase(os.path.realpath(ruta or os.getcwd())) + os.sep
    return real.startswith(RAIZ) and not real.startswith(PROPIO)


class Nada:
    """Cargador que no carga: el import falla sin haber ejecutado el archivo (ni abierto el .pyd)."""

    @staticmethod
    def create_module(spec):
        return None

    @staticmethod
    def exec_module(modulo):
        raise ImportError("código del proyecto revisado: no se ejecuta")


class Guarda:
    @staticmethod
    def find_spec(nombre, ruta=None, destino=None):
        if nombre in sys.builtin_module_names:
            return None
        spec = PathFinder.find_spec(nombre, ruta, destino)
        if not (spec and spec.origin and spec.origin != "namespace" and dentro(spec.origin)):
            return None
        if ruta is None:  # un archivo del proyecto con el nombre de una biblioteca: se da la biblioteca
            fuera = [p for p in sys.path if not dentro(p)]
            if otra := PathFinder.find_spec(nombre, fuera, destino):
                return otra
        spec.loader = Nada
        return spec


def main() -> None:
    sys.meta_path.insert(0, Guarda)
    from pylint.lint import Run

    rutas = sys.argv[2:]
    if len(rutas) == 1 and rutas[0].startswith("@"):
        with open(rutas[0][1:], encoding="utf-8") as lista:
            rutas = lista.read().splitlines()
    Run(["--rcfile=", "--persistent=n", "--score=n", "--unsafe-load-any-extension=n", "--disable=all",
         "--enable=E0611,E1101,E1120,E1121,E1123,E1124", "--msg-template={abspath}|{line}|{column}|{msg_id}|{msg}", *rutas])


if __name__ == "__main__":
    main()
