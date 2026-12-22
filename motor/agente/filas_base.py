"""Datos que la tarea dejó en la base del proyecto: ventas de prueba hechas sobre la base real.

Aura reparó una panadería probando a vender en su panaderia.db de verdad: al acabar había 15 ventas, 5 mermas y el cierre de
hoy que nadie hizo, y el resumen no lo decía (m4315). Se cuentan las filas al empezar y al cerrar, solo en las bases que ya
estaban. El motor no sabe si eran de prueba o si el dueño vendió mientras tanto: lo dice y nunca manda borrarlas.

Lo que falta es peor que lo que sobra: otra reparación vació la tabla de productos, el cierre lo dijo como un «productos -3» en
medio de las filas de prueba y no había de dónde sacarlos (m4318). Al empezar se copian las bases a .agente/bases, y lo que se
pierde se dice aparte, con sus nombres y con dónde está la copia."""
from __future__ import annotations

import re
import shutil
import sqlite3
import time
from collections import Counter
from contextlib import closing
from pathlib import Path

from .proyecto import archivos, relativa

BASES = (".db", ".sqlite", ".sqlite3")
TOPE_BASES, TOPE_BYTES = 20, 50_000_000
COPIAS, GUARDADAS = "bases", 5  # carpeta dentro de .agente, y cuántas tareas atrás se puede volver
NO_REAL = re.compile(r"(?:^|[/_. -])(?:tests?|pruebas?|te?mp|copias?|backups?|respaldos?|bak)(?=$|[/_. \d-])", re.IGNORECASE)
TECNICA = re.compile(r"sqlite_|django_|auth_|alembic_version$|(?:flask_)?(?:sesion(?:es)?|sessions?|tokens?)$", re.IGNORECASE)
DE_MENTIRA = re.compile(r"(?:^|[\W_])(?:tests?|testing|pruebas?|demo|ejemplo)(?=$|[\W_\d])", re.IGNORECASE)
NOMBRE = re.compile(r"(?:nombre|name|titulo|title|usuario|username)$", re.IGNORECASE)


def es_base(ruta: str) -> bool:
    """¿Es una base de datos del proyecto, y no una de los tests ni una copia?"""
    return ruta.lower().endswith(BASES) and not NO_REAL.search(ruta)


def abrir(p: Path) -> sqlite3.Connection | None:
    """Solo para leer y sin dejar nada al lado. None si no es una base que se pueda abrir."""
    try:
        if p.is_symlink() or not 0 < p.stat().st_size <= TOPE_BYTES:
            return None
        wal = p.with_name(p.name + "-wal")  # sin él, immutable: leer una base en modo WAL deja archivos al lado
        modo = "mode=ro" if wal.exists() and wal.stat().st_size else "mode=ro&immutable=1"
        return sqlite3.connect(f"{p.resolve().as_uri()}?{modo}", uri=True, timeout=1)
    except (OSError, ValueError, sqlite3.Error):
        return None


# Tablas internas de los índices FTS y rtree: cambian de filas al reorganizarse, no son datos del usuario.
VIRTUAL = re.compile(r"(?i)\s*CREATE\s+VIRTUAL\s+TABLE[\s\S]*?\bUSING\s+(fts[345]|rtree)")
SOMBRAS = {"fts5": "data idx content docsize config", "fts4": "content segments segdir docsize stat",
           "fts3": "content segments segdir", "rtree": "node rowid parent"}


def contar_filas(raiz: Path, rutas) -> dict[str, dict[str, int]]:
    """{base: {tabla: filas}}, abierta solo para leer y sin dejar nada al lado. La que no se puede leer, no sale."""
    res: dict[str, dict[str, int]] = {}
    for ruta in list(rutas)[:TOPE_BASES]:
        if (con := abrir(raiz / ruta)) is None:
            continue
        try:
            todas = con.execute("SELECT name, sql FROM sqlite_master WHERE type='table'").fetchall()
            sombras = {f"{n}_{s}" for n, sql in todas if (m := VIRTUAL.match(sql or "")) for s in SOMBRAS[m[1].lower()].split()}
            tablas = [n for n, _ in todas if not TECNICA.match(n) and n not in sombras]
            res[ruta] = {t: con.execute('SELECT COUNT(*) FROM "{}"'.format(t.replace('"', '""'))).fetchone()[0] for t in tablas}
        except sqlite3.Error:
            pass
        finally:
            con.close()
    return res


def filas_cambiadas(raiz: Path, antes: dict[str, dict[str, int]]) -> dict[str, dict[str, int]]:
    """{base: {tabla: filas de más o de menos}} en las que ya estaban al empezar. Una tabla quitada no cuenta: es un cambio
    de estructura, no de datos."""
    res = {}
    for ruta, ahora in contar_filas(raiz, antes).items():
        if dif := {t: n - antes[ruta].get(t, 0) for t, n in ahora.items() if n != antes[ruta].get(t, 0)}:
            res[ruta] = dif
    return res


def _tocada(p: Path) -> float:
    """Cuándo se escribió por última vez, también si lo último sigue en su -wal."""
    return max(q.stat().st_mtime for q in (p, p.with_name(p.name + "-wal")) if q.exists())


def copiar_bases(raiz: Path, filas: dict[str, dict[str, int]], dir_agente: Path) -> str:
    """Copia las bases con datos a .agente/bases/<momento> y devuelve esa carpeta, relativa al proyecto («» si no hay copia). Si
    nada cambió desde la última copia, vale esa: así las tareas que no tocan los datos no empujan fuera la buena."""
    bases, libres = [], TOPE_BYTES
    for ruta, tablas in filas.items():
        if any(tablas.values()) and (pesa := (raiz / ruta).stat().st_size) <= libres:
            bases.append(ruta)
            libres -= pesa
    if not bases:
        return ""
    casa = dir_agente / COPIAS
    casa.mkdir(parents=True, exist_ok=True)
    (casa / ".gitignore").write_text("*\n", encoding="utf-8")  # datos de clientes: que no acaben en un repositorio
    hechas = sorted(d for d in casa.iterdir() if d.is_dir())
    if hechas and all((hechas[-1] / r).is_file() and (hechas[-1] / r).stat().st_mtime >= _tocada(raiz / r) for r in bases):
        return hechas[-1].relative_to(raiz).as_posix()
    nueva = casa / time.strftime("%Y%m%d-%H%M%S")
    for ruta in bases:
        (nueva / ruta).parent.mkdir(parents=True, exist_ok=True)
        if (origen := abrir(raiz / ruta)) is not None:
            with closing(origen), closing(sqlite3.connect(nueva / ruta)) as copia:
                origen.backup(copia)
    for d in hechas[:-(GUARDADAS - 1)]:
        shutil.rmtree(d, ignore_errors=True)
    return nueva.relative_to(raiz).as_posix()


def nombres_de_filas(p: Path, tabla: str) -> Counter | None:
    """Cómo se llaman las filas de una tabla; None si no tiene una columna de nombre."""
    if (con := abrir(p)) is None:
        return None
    with closing(con):
        try:
            t = tabla.replace('"', '""')
            col = next((c[1] for c in con.execute(f'PRAGMA table_info("{t}")') if NOMBRE.search(c[1])), None)
            return col and Counter(str(v) for (v,) in con.execute(f'SELECT "{col}" FROM "{t}"'))
        except sqlite3.Error:
            return None


def filas_perdidas(raiz: Path, antes: dict[str, dict[str, int]], cambios: dict[str, dict[str, int]],
                   copias: str) -> dict[str, dict[str, str]]:
    """{base: {tabla: «productos 3 → 0 (falta «Pan»)»}} de lo que ya estaba y no está. Las que se llaman como una prueba («Pan
    Test») no cuentan: quitarlas es limpiar."""
    res: dict[str, dict[str, str]] = {}
    for ruta in [r for r in antes if any(antes[r].values()) and not (raiz / r).exists()]:
        otras = contar_filas(raiz, [o for p in archivos(raiz, *BASES) if es_base(o := relativa(p, raiz)) and o not in antes])
        if not any(all(o.get(t, 0) >= n for t, n in antes[ruta].items()) for o in otras.values()):  # si no, cambió de sitio
            res[ruta] = {"": "ya no existe, y tenía " + ", ".join(f"{t} {n}" for t, n in list(antes[ruta].items())[:6] if n)}
    for ruta, dif in cambios.items():
        for tabla, n in dif.items():
            if n >= 0:
                continue
            habia = antes[ruta][tabla]
            frase, quienes = f"{tabla} {habia} → {habia + n}", []
            if copias and (eran := nombres_de_filas(raiz / copias / ruta, tabla)):
                quienes = list((eran - (nombres_de_filas(raiz / ruta, tabla) or Counter())).elements())
            if quienes and all(DE_MENTIRA.search(q) for q in quienes):
                continue
            if quienes:
                frase += f" ({'falta' if len(quienes) == 1 else 'faltan'} " + ", ".join(f"«{q[:40]}»" for q in quienes[:4])
                frase += f" y {len(quienes) - 4} más)" if len(quienes) > 4 else ")"
            res.setdefault(ruta, {})[tabla] = frase
    return res


def lista_de_perdidas(perdidas: dict[str, dict[str, str]]) -> str:
    return "; ".join(f"{ruta}: " + ", ".join(list(p.values())[:6]) for ruta, p in perdidas.items())


def _lista(cambios: dict[str, dict[str, int]], tope: int = 8) -> str:
    partes = []
    for ruta, dif in cambios.items():
        orden = sorted(dif.items(), key=lambda x: -abs(x[1]))
        partes.append(f"{ruta}: " + ", ".join(f"{t} {n:+d}" for t, n in orden[:tope])
                      + (f" y {len(orden) - tope} tablas más" if len(orden) > tope else ""))
    return "; ".join(partes)


def bloque_de_datos(cambios: dict[str, dict[str, int]], perdidas: dict[str, dict[str, str]] | None = None, copias: str = "") -> str:
    """Delante del resumen final, cada aviso en una sola línea (grande.AVISO_DATOS las reconoce). Lo perdido, primero y aparte."""
    falta = ""
    if perdidas:
        falta = (f"[DATOS DE LA BASE DEL PROYECTO, FALTAN FILAS que estaban al empezar la tarea: {lista_de_perdidas(perdidas)}. "
                 "Si no pediste borrarlas, son datos perdidos: "
                 + (f"hay una copia de la base de antes de la tarea en {copias}]\n" if copias else "recupéralos de tu copia de seguridad]\n"))
        cambios = {r: d for r, dif in cambios.items() if (d := {t: n for t, n in dif.items() if t not in perdidas.get(r, {})})}
    if not cambios:
        return falta
    return (f"{falta}[DATOS DE LA BASE DEL PROYECTO, filas que cambiaron durante la tarea, contadas por el motor: {_lista(cambios)}. "
            "Si no las pediste ni las metiste tú, son de las pruebas de Aura: revísalas antes de usar el programa de verdad]\n")


def aviso_al_modelo(cambios: dict[str, dict[str, int]]) -> str:
    """En el informe de verificar, una vez por tarea: que las pruebas siguientes no caigan en la base real."""
    if not any(n > 0 for dif in cambios.values() for n in dif.values()):
        return ""
    return (f"\nOJO, la base del proyecto tiene filas que no tenía al empezar ({_lista(cambios)}). Si son de tus pruebas, haz las "
            "siguientes sobre una COPIA de la base, no sobre la real, y dilo en el resumen. No borres filas por tu cuenta "
            "(salvo las que este informe diga que entraron en esta tarea): alguna puede ser del usuario. Si el usuario pidió cargar esos datos, está bien.")


def aviso_de_perdidas(perdidas: dict[str, dict[str, str]], copias: str) -> str:
    """En el informe de verificar, una vez por tarea: el modelo aún está a tiempo de devolver lo que borró."""
    if not perdidas:
        return ""
    return (f"\nOJO, FALTAN DATOS que estaban en la base al empezar ({lista_de_perdidas(perdidas)}). Si el usuario no pidió borrarlos, "
            "devuélvelos AHORA: " + (f"la base de antes de la tarea está copiada en {copias}. Lee de ahí las filas que faltan y mételas "
                                     "en la base real; no pongas la copia entera encima si la base ha cambiado de tablas o tiene filas nuevas"
                                     if copias else "vuelve a darlos de alta si sabes cuáles eran")
            + ". Busca qué los borró (un script de inicio, una prueba, un drop_all) para que no pase otra vez, y dilo en el resumen.")
