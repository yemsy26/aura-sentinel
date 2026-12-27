"""Herramienta de fábrica «revisar-carpeta»: totales, más pesados, vacíos y repetidos por contenido. Solo lee.

La caja (caja.DE_FABRICA) la corre como un programa aparte, con el Python del proyecto, en la carpeta del proyecto.
En m4339 Qwen4 lo hizo a mano: dio por repetidos dos archivos distintos que pesaban igual y contó los del motor.
"""
import argparse
import hashlib
import os
import stat
import sys

MOTOR = ".agente"  # estado de Aura: nunca se mira
AJENAS = (".git", "node_modules", "__pycache__", ".venv", "venv")  # solo con --todo
MAX_GRUPOS, MAX_RUTAS, MAX_VACIOS, MAX_AVISOS = 30, 15, 40, 10


def es_enlace(ruta):
    """Enlace simbólico o unión de Windows: lo que hay detrás no es de esta carpeta."""
    try:
        union = getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", -1)
        return os.path.islink(ruta) or getattr(os.lstat(ruta), "st_reparse_tag", 0) == union
    except OSError:
        return False


def recorrer(raiz, todo):
    archivos, saltadas, enlaces, errores, carpetas = [], [], [], [], 0

    def nombre(ruta):
        return os.path.relpath(ruta, raiz).replace(os.sep, "/")

    for actual, dirs, ficheros in os.walk(raiz, onerror=lambda e: errores.append(nombre(e.filename or raiz))):
        entrar = []
        for d in sorted(dirs):
            completa = os.path.join(actual, d)
            if es_enlace(completa):
                enlaces.append(nombre(completa))
            elif d.lower() == MOTOR or (d.lower() in AJENAS and not todo):
                saltadas.append(nombre(completa))
            else:
                entrar.append(d)
        dirs[:] = entrar
        carpetas += len(entrar)
        for f in sorted(ficheros):
            completa = os.path.join(actual, f)
            if es_enlace(completa):
                enlaces.append(nombre(completa))
                continue
            try:
                archivos.append((nombre(completa), os.stat(completa).st_size, completa))
            except OSError:
                errores.append(nombre(completa))
    return archivos, saltadas, enlaces, errores, carpetas


def huella(ruta):
    h = hashlib.sha256()
    with open(ruta, "rb") as f:
        for trozo in iter(lambda: f.read(1 << 20), b""):
            h.update(trozo)
    return h.hexdigest()


def repetidos(archivos, errores):
    """Grupos (bytes, rutas) de archivos no vacíos con el mismo contenido; solo se leen los que pesan igual."""
    por_peso = {}
    for nombre, peso, completa in archivos:
        if peso:
            por_peso.setdefault(peso, []).append((nombre, completa))
    grupos = []
    for peso, iguales in por_peso.items():
        if len(iguales) < 2:
            continue
        por_huella = {}
        for nombre, completa in iguales:
            try:
                por_huella.setdefault(huella(completa), []).append(nombre)
            except OSError:
                errores.append(nombre)
        grupos += [(peso, rutas) for rutas in por_huella.values() if len(rutas) > 1]
    return sorted(grupos, key=lambda g: (-g[0] * (len(g[1]) - 1), g[1]))


def tamano(n):
    for unidad, base in (("GB", 1 << 30), ("MB", 1 << 20), ("KB", 1 << 10)):
        if n >= base:
            return f"{n} bytes ({n / base:.1f} {unidad})"
    return f"{n} bytes"


def lista(rutas, tope):
    lineas = [f"- {r}" for r in rutas[:tope]]
    if len(rutas) > tope:
        lineas.append(f"- ... y {len(rutas) - tope} más")
    return lineas


def informe(raiz, pesados=10, todo=False):
    archivos, saltadas, enlaces, errores, carpetas = recorrer(raiz, todo)
    grupos = repetidos(archivos, errores)
    vacios = [nombre for nombre, peso, _ in archivos if not peso]
    mayores = sorted(archivos, key=lambda a: (-a[1], a[0]))[:max(pesados, 0)]
    total = sum(peso for _, peso, _ in archivos)
    r = [f"Carpeta: {os.path.abspath(raiz)}",
         f"TOTAL: {len(archivos)} archivos, {tamano(total)}, en {carpetas} subcarpetas."]
    if saltadas:
        r.append(f"No se miró dentro de (no están en el total): {', '.join(saltadas[:MAX_AVISOS])}"
                 + (f" y {len(saltadas) - MAX_AVISOS} más" if len(saltadas) > MAX_AVISOS else ""))
    if mayores:
        r += ["", f"LOS {len(mayores)} MÁS PESADOS:"]
        r += [f"{i}. {nombre}: {tamano(peso)}" for i, (nombre, peso, _) in enumerate(mayores, 1)]
    r += ["", f"VACÍOS (0 bytes): {len(vacios) or 'ninguno'}"] + lista(vacios, MAX_VACIOS)
    copias = sum(len(rutas) - 1 for _, rutas in grupos)
    sobra = sum(peso * (len(rutas) - 1) for peso, rutas in grupos)
    r += ["", "REPETIDOS (mismo contenido aunque cambie el nombre, comparado con SHA-256; los vacíos van aparte): "
          + (f"grupos: {len(grupos)}; copias de más: {copias}; ocupan {tamano(sobra)}." if grupos else "ninguno.")]
    for i, (peso, rutas) in enumerate(grupos[:MAX_GRUPOS], 1):
        r += [f"Grupo {i}: {len(rutas)} archivos iguales de {tamano(peso)}"] + lista(rutas, MAX_RUTAS)
    if len(grupos) > MAX_GRUPOS:
        r.append(f"... y {len(grupos) - MAX_GRUPOS} grupos más.")
    r.append("Dos archivos que no salen en el mismo grupo NO son repetidos, aunque pesen lo mismo.")
    if enlaces:
        r += ["", f"Enlaces que no se siguieron: {len(enlaces)}"] + lista(enlaces, MAX_AVISOS)
    if errores:
        r += ["", f"NO SE PUDIERON LEER (pueden faltar arriba): {len(errores)}"] + lista(errores, MAX_AVISOS)
    return "\n".join(r)


def principal(argv=None):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(prog="revisar-carpeta", description="Revisa una carpeta sin cambiar nada.")
    ap.add_argument("carpeta", nargs="?", default=".", help="carpeta a revisar (por defecto, la del proyecto)")
    ap.add_argument("pesados", nargs="?", type=int, default=10, help="cuántos de los más pesados mostrar")
    ap.add_argument("--todo", action="store_true", help=f"mirar también {', '.join(AJENAS)}")
    a = ap.parse_args(argv)
    carpeta = a.carpeta or "."  # un modelo pide «la del proyecto» con la cadena vacía (m4340)
    if not os.path.isdir(carpeta):
        print(f"No existe la carpeta: {carpeta}")
        return 1
    print(informe(carpeta, a.pesados, a.todo))
    return 0


if __name__ == "__main__":
    sys.exit(principal())
