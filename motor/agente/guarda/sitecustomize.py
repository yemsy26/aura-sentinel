"""Python la carga sola al arrancar un script nuevo o cambiado en la tarea (agente/propio.py): no deja borrar lo que ya
estaba en el proyecto. No es un sandbox: cierra el camino que un modelo toma cuando se le niega la orden de borrado."""
import json
import os
import sys


def _instalar() -> None:
    try:
        with open(os.environ["AURA_PREVIOS"], encoding="utf-8") as f:
            datos = json.load(f)
        raiz = os.path.normcase(os.path.abspath(datos["raiz"]))
        rutas, ids = set(datos["rutas"]), set(datos["ids"])
    except (OSError, ValueError, KeyError, TypeError):
        return
    podar = {".git", "node_modules", ".venv", "venv", "target"}

    def estaba(ruta: str) -> bool:
        entera = os.path.normcase(ruta)
        if not entera.startswith(raiz + os.sep):
            return False
        partes = entera[len(raiz) + 1:].replace(os.sep, "/").lower().split("/")
        if partes[0] == ".agente":
            return False
        if "/".join(partes) in rutas:
            return True
        if any(x in podar and "/".join(partes[:i + 1]) in rutas for i, x in enumerate(partes[:-1])):
            return True
        try:
            return os.lstat(ruta).st_ino in ids
        except OSError:
            return False

    def vigilar(evento: str, args: tuple) -> None:
        if evento not in ("os.remove", "os.rmdir", "shutil.rmtree"):
            return
        try:
            ruta = os.path.abspath(os.fsdecode(args[0]))
        except (TypeError, ValueError):
            return
        if evento == "os.rmdir" and os.path.isdir(ruta) and os.listdir(ruta):
            return  # fallará solo
        malo = estaba(ruta)
        if not malo and evento == "shutil.rmtree":
            malo = os.path.normcase(ruta) == raiz or any(
                estaba(os.path.join(c, n)) for c, sub, archivos in os.walk(ruta) for n in [*sub, *archivos])
        if malo:
            raise PermissionError(
                f"Aura: borrar {ruta} necesita el permiso del usuario (ya estaba antes de la tarea). No lo borres desde un "
                "script: usa la orden rmdir o del, que pide ese permiso, y si no lo da dilo en tu respuesta final.")

    sys.addaudithook(vigilar)


_instalar()
