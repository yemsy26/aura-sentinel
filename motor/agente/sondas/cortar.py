"""Arranca un programa y le estropea un movimiento de los archivos inventados.

AURA_CORTAR=medias: lo corta justo antes de mover el segundo, como al cerrar la ventana.
AURA_CORTAR=ocupado: el primero da «archivo en uso» y los demás se mueven como siempre.

m4347: un organizador apuntaba lo movido solo al acabar; cortado a medias, nada de eso se podía deshacer.
m4348: otro borraba el registro al deshacer aunque un archivo no hubiera vuelto.

Uso: python cortar.py programa.py [argumentos] (el programa puede ser contestar.py)."""

import os
import runpy
import shutil
import sys
from pathlib import Path

CORTADO = "[cortar] cortado a medias"
OCUPADO = "[cortar] archivo en uso"
MODO = os.environ.get("AURA_CORTAR", "medias")
movidos, moviendo = 0, False


def de_muestra(origen) -> bool:
    try:
        with open(origen, "rb") as f:
            return f.read(8) == b"muestra "
    except (OSError, TypeError):  # una carpeta, o no existe
        return False


def cortando(real):
    def mover(origen, *args, **kwargs):
        global movidos, moviendo
        if moviendo or not de_muestra(origen):  # su registro y sus temporales se guardan como siempre
            return real(origen, *args, **kwargs)
        movidos += 1
        if MODO == "ocupado" and movidos == 1:
            os.write(1, f"{OCUPADO}\n".encode())
            raise PermissionError(13, "el archivo está en uso", str(origen))
        if MODO == "medias" and movidos == 2:
            os.write(1, f"{CORTADO}\n".encode())
            os._exit(1)  # sin finally ni atexit: así se cierra una ventana
        moviendo = True  # shutil.move y Path.rename llaman a os.rename: es el mismo movimiento
        try:
            return real(origen, *args, **kwargs)
        finally:
            moviendo = False

    return mover


def main() -> None:
    for dueno, nombre in ((shutil, "move"), (os, "rename"), (os, "renames"), (os, "replace"), (Path, "rename"),
                          (Path, "replace")):
        setattr(dueno, nombre, cortando(getattr(dueno, nombre)))
    programa = os.path.abspath(sys.argv[1])
    sys.argv = [programa, *sys.argv[2:]]
    sys.path[0] = os.path.dirname(programa)
    runpy.run_path(programa, run_name="__main__")


if __name__ == "__main__":
    main()
