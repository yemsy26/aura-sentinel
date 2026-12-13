"""Python la carga sola al arrancar un script nuevo o cambiado en la tarea (agente/propio.py): no deja borrar lo que ya
estaba en el proyecto. No es un sandbox: cierra el camino que un modelo toma cuando se le niega la orden de borrado."""
import glob
import json
import os
import re
import subprocess
import sys

# Un script también puede borrar o mover pidiéndoselo a la consola (os.system, subprocess): se mira la orden.
VERBO = re.compile(
    r"""(?:^|[&|;({@]|(?:/c|/k|-c|-command)\s+["']?|\b(?:call|do)\s+|\bexist\s+(?:"[^"]*"|\S+)\s+)\s*"""
    r"""(del|erase|rd|rmdir|rm|remove-item|ri|move|mv|ren|rename|move-item|rename-item)(?:\.exe)?(?![^\s/&|;)}"'])"""
    r"""((?:"[^"]*"|'[^']*'|[^&|;<>"'(){}\r\n])*)""", re.IGNORECASE)
MUEVE = ("move", "mv", "ren", "rename", "move-item", "rename-item")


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

    def negar(que: str) -> None:
        raise PermissionError(
            f"Aura: {que} borraría o movería algo que necesita el permiso del usuario (ya estaba antes de la tarea). No "
            "lo intentes de otra forma desde un script (ni llamando a del o rmdir, ni renombrándolo): si no tienes "
            "permiso, déjalo y dilo en tu respuesta final.")

    def contiene(ruta: str) -> bool:
        return os.path.normcase(ruta) == raiz or estaba(ruta) or any(
            estaba(os.path.join(c, n)) for c, sub, archivos in os.walk(ruta) for n in [*sub, *archivos])

    def orden_mala(orden: str, carpeta: str) -> bool:
        """¿La orden borra o mueve algo que ya estaba, o no se puede saber qué toca?"""
        if re.search(r"\bgit(?:\.exe)?\b[^&|;]*?\s(?:rm|clean|mv)\b", orden, re.IGNORECASE):
            return True
        cambia = re.search(r"(?:^|[&|;(]|/c\s+\"?)\s*(?:cd|chdir|pushd|set-location)\b", orden, re.IGNORECASE)
        for m in VERBO.finditer(orden):
            objetivos = [a or b or c for a, b, c in re.findall(r""""([^"]*)"|'([^']*)'|([^\s,"']+)""", m.group(2))]
            objetivos = [x for x in objetivos if not re.fullmatch(r"(?:/[a-zA-Z](?::\w*)?)+|-[\w-]+", x)]
            if m.group(1).lower() in MUEVE:
                objetivos = objetivos[:1]
            if cambia or not objetivos or any("%" in x or "$" in x for x in objetivos):
                return True
            for x in objetivos:
                ruta = os.path.abspath(os.path.join(carpeta, x))
                if any(contiene(y) for y in (glob.glob(ruta) if "*" in x or "?" in x else [ruta])):
                    return True
        return False

    def vigilar(evento: str, args: tuple) -> None:
        if evento in ("os.system", "subprocess.Popen"):
            try:
                orden = args[0] if evento == "os.system" else args[1]
                orden = subprocess.list2cmdline([os.fsdecode(x) for x in orden]) if isinstance(orden, (list, tuple)) \
                    else os.fsdecode(orden)
                carpeta = os.fsdecode((args[2] if evento == "subprocess.Popen" else None) or os.getcwd())
            except (TypeError, ValueError, IndexError):
                return
            if orden_mala(orden, carpeta):
                negar(orden)
            return
        if evento == "os.rename":
            try:
                origen = os.path.abspath(os.fsdecode(args[0]))
            except (TypeError, ValueError):
                return
            if contiene(origen):
                negar(origen)
            return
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
            negar(ruta)

    sys.addaudithook(vigilar)


_instalar()
