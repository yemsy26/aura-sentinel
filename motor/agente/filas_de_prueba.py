"""La base que se entrega con las filas de las pruebas dentro: un test_venta.py que crea «Pan Test» en panaderia.db cada vez que
se ejecuta dejó 4 panes y 4 harinas de mentira en la panadería que Aura entregó por terminada (m4317).

filas_base.py compara la base con la de antes de la tarea, así que de una base que la propia tarea crea no puede decir nada. Aquí
se mira lo que hay dentro: un nombre que solo está escrito en las pruebas y que aparece en la base de verdad."""
from __future__ import annotations

import ast
import hashlib
import os
import re
import shutil
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from .datos_sin_alta import es_prueba
from .filas_base import DE_MENTIRA, NOMBRE, TECNICA, TOPE_BASES, abrir, es_base
from .proteccion import entorno_protegido
from .proyecto import archivos, no_copiar, relativa

BASE_APARTE = re.compile(r":memory:|tempfile|tmp_path|tmpdir|mkdtemp|mkstemp|TemporaryDirectory|NamedTemporary|copyfile|copy2?\(|"
                         r"[\w-]*(?:test|prueba|tmp|temp)[\w-]*\.(?:db|sqlite3?)", re.IGNORECASE)


def _leer(p: Path) -> str:
    try:
        return p.read_text(encoding="utf-8", errors="replace") if p.stat().st_size < 400_000 else ""
    except OSError:
        return ""


def _literales(p: Path) -> set[str]:
    """Los textos que una prueba manda o guarda. Ni su documentación ni lo que enseña por pantalla."""
    try:
        arbol = ast.parse(_leer(p))
    except (SyntaxError, ValueError, RecursionError):
        return set()
    fuera = {id(x) for n in ast.walk(arbol) for x in (
        [n.value] if isinstance(n, ast.Expr) else
        ast.walk(n) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "print" else ())}
    return {n.value.strip() for n in ast.walk(arbol) if isinstance(n, ast.Constant) and isinstance(n.value, str)
            and id(n) not in fuera and 4 <= len(n.value.strip()) <= 120}


def _en_la_base(p: Path, textos: list[str]) -> list[tuple[str, str, int]]:
    """[(tabla, texto, veces)] de los textos de las pruebas que están en una base, abierta solo para leer."""
    res = []
    if (con := abrir(p)) is None:
        return []
    try:
        for (tabla,) in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
            if TECNICA.match(tabla):
                continue
            t = tabla.replace('"', '""')
            for col in [c[1] for c in con.execute(f'PRAGMA table_info("{t}")')]:
                c = col.replace('"', '""')
                for i in range(0, len(textos), 400):
                    trozo = textos[i:i + 400]
                    for texto, veces in con.execute(f'SELECT "{c}", COUNT(*) FROM "{t}" WHERE "{c}" IN ({",".join("?" * len(trozo))}) '
                                                    f'GROUP BY "{c}"', trozo):
                        if DE_MENTIRA.search(str(texto)) or (veces > 1 and NOMBRE.search(col)):
                            res.append((tabla, str(texto), veces))
    except sqlite3.Error:
        pass
    finally:
        con.close()
    return res


def filas_de_prueba(raiz: Path) -> list[tuple[str, str, str, int, Path]]:
    """[(base, tabla, texto, veces, prueba que lo escribe)]. El texto que también está en el programa no cuenta: puede ser suyo."""
    bases = [p for p in archivos(raiz, ".db", ".sqlite", ".sqlite3") if es_base(relativa(p, raiz))][:TOPE_BASES]
    if not bases:
        return []
    de_prueba: dict[str, Path] = {}
    for p in archivos(raiz, ".py"):
        if es_prueba(p, raiz):
            for texto in _literales(p):
                de_prueba.setdefault(texto, p)
    if not de_prueba:
        return []
    programa = "\n".join(_leer(p) for p in archivos(raiz, ".py", ".html", ".js", ".sql", ".json", ".csv") if not es_prueba(p, raiz))
    suyos = sorted(t for t in de_prueba if t not in programa)
    return [(relativa(p, raiz), tabla, texto, veces, de_prueba[texto]) for p in bases for tabla, texto, veces in _en_la_base(p, suyos)]


_USA_BASE = re.compile(r"sqlite|\.db\b|SQLALCHEMY|create_engine", re.IGNORECASE)


TOPE_COPIA = 300_000_000


def _cabe(raiz: Path, saltar) -> bool:
    total = 0
    for carpeta, dirs, nombres in os.walk(raiz):
        fuera = set(saltar(carpeta, dirs + nombres))
        dirs[:] = [d for d in dirs if d not in fuera]
        for n in nombres:
            try:
                total += os.path.getsize(os.path.join(carpeta, n))
            except OSError:
                pass
        if total > TOPE_COPIA:
            return False
    return True


def _comillas(nombre: str) -> str:
    return '"' + nombre.replace('"', '""') + '"'


def _bases(raiz: Path) -> dict[str, Path]:
    halladas = [p for p in archivos(raiz, ".db", ".sqlite", ".sqlite3") if es_base(relativa(p, raiz))]
    return {relativa(p, raiz): p for p in halladas[:TOPE_BASES]}


def _foto_base(p: Path) -> dict[str, tuple[int, str]] | None:
    """{tabla: (filas, resumen)}; {} si no tiene tablas y None si no se deja leer, que no es lo mismo."""
    try:
        if p.stat().st_size == 0:
            return {}
    except OSError:
        return None
    con = abrir(p)
    if con is None:
        return None
    foto = {}
    try:
        with closing(con):
            nombres = con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            con.text_factory = bytes  # un texto guardado que no es UTF-8 no puede dejar la base sin vigilar
            for (t,) in nombres:
                if TECNICA.match(t):
                    continue
                filas = con.execute(f"SELECT * FROM {_comillas(t)}").fetchall()
                foto[t] = (len(filas), hashlib.sha256(repr(filas).encode()).hexdigest())
    except sqlite3.Error:
        return None
    return foto


def _cambios(nombre: str, antes: dict | None, p: Path) -> list[str]:
    # Una base vacía que se llena puede estar estrenándose: de eso se ocupan los textos de las pruebas.
    if not antes or not any(n for n, _ in antes.values()):
        return []
    if not p.is_file():
        return [f"la base {nombre} desaparece"]
    despues = _foto_base(p)
    if despues is None:
        return [f"la base {nombre} ya no se puede leer"]
    if not despues:
        return [f"la base {nombre} se queda sin tablas"]
    partes = []
    for t, (n, resumen) in antes.items():
        if t not in despues:
            partes.append(f"la tabla {t} desaparece")
        elif despues[t][0] != n:
            partes.append(f"{t} pasa de {n} a {despues[t][0]} filas")
        elif despues[t][1] != resumen:
            partes.append(f"cambian filas de {t}")
    return partes


def correr_vigilando(raiz: Path, cmd: list[str], segundos: int, env: dict, ignorar: tuple, correr):
    """Corre las pruebas del proyecto sin tocar sus datos: (código, salida, qué escribieron en la base, si la real quedó igual).
    Lo escrito es None cuando el proyecto no usa base de datos (se corre donde está) o cuando no se pudo leer: no se sabe.
    `raiz` ya es una copia de trabajo (verificacion.tests_python); la que se hace aquí es para comparar, y en ella una ruta
    completa hacia `raiz` también va a parar a la copia (proteccion)."""
    reales = _bases(raiz)
    if not reales and not any(_USA_BASE.search(_leer(p)) for p in archivos(raiz, ".py")):
        return (*correr(cmd, raiz, segundos, env), None, False)
    aparte = Path(tempfile.mkdtemp(prefix="agente_pruebas_")).resolve()
    try:
        donde = raiz
        saltar = no_copiar(raiz, ignorar)
        if _cabe(raiz, saltar):
            try:
                shutil.copytree(raiz, aparte / raiz.name, ignore=saltar)
                donde = aparte / raiz.name
            except OSError:
                pass
        en_copia = donde != raiz
        sitios = [raiz, donde] if en_copia else [raiz]
        antes = [{n: _foto_base(p) for n, p in _bases(s).items()} for s in sitios]
        textos = {(f[0], f[1], f[2]): f[3] for f in filas_de_prueba(donde)}
        codigo, salida = correr(cmd, donde, segundos, entorno_protegido(str(donde), str(raiz), env))
        a_salvo = en_copia and {n: _foto_base(p) for n, p in _bases(raiz).items()} == antes[0]
        escritas = []
        for sitio, foto in zip(sitios, antes):
            for nombre, era in foto.items():
                escritas += [c for c in _cambios(nombre, era, sitio / nombre) if c not in escritas]
        for base, tabla, texto, veces, _ in filas_de_prueba(donde):
            if veces > textos.get((base, tabla, texto), 0):
                escritas.append(f"{tabla} recibe «{texto}»")
        if not escritas and any(era is None for foto in antes for era in foto.values()):
            escritas = None
        if en_copia:
            # La ruta de la copia sale tal cual, con «/» o con las barras dobladas (repr de un error de Python).
            for ruta, barra in ((str(donde).replace("\\", "\\\\"), "\\\\"), (str(donde), os.sep), (donde.as_posix(), "/")):
                salida = salida.replace(ruta + barra, "").replace(ruta, ".")
        return codigo, salida, escritas, a_salvo
    finally:
        shutil.rmtree(aparte, ignore_errors=True)


def _veces(p: Path, texto: str) -> int | None:
    """Filas de cualquier tabla que llevan ese texto; None si la base no se deja leer."""
    con = abrir(p)
    if con is None:
        return None
    total = 0
    try:
        with closing(con):
            for (t,) in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
                if TECNICA.match(t):
                    continue
                columnas = [c[1] for c in con.execute(f"PRAGMA table_info({_comillas(t)})").fetchall()]
                donde = " OR ".join(f"{_comillas(c)} = ?" for c in columnas)
                total += con.execute(f"SELECT COUNT(*) FROM {_comillas(t)} WHERE {donde}", [texto] * len(columnas)).fetchone()[0]
    except sqlite3.Error:
        return None
    return total


def _habia(raiz: Path, foto, base: str, texto: str) -> int | None:
    """Filas con ese texto cuando empezó la tarea (foto = propio.Previos); None si no se sabe."""
    clave = base.replace("\\", "/")
    if foto is None or foto.rutas is None:
        return None
    if clave.lower() not in foto.rutas:
        return 0
    tablas = foto.filas.get(clave)
    if tablas is None:
        return None
    if not any(tablas.values()):
        return 0
    copia = raiz / foto.copias / clave
    return _veces(copia, texto) if foto.copias and copia.is_file() else None


def _lista(filas: list[tuple[str, str, str, int, Path]], tope: int = 4) -> str:
    return ", ".join(f"{tabla} tiene «{texto}»" + (f" {veces} veces" if veces > 1 else "") for _, tabla, texto, veces, _ in filas[:tope])


def pruebas_en_la_base(raiz: Path, inf, foto=None) -> None:
    """Lo que las pruebas metieron en esta tarea se manda quitar; lo que ya estaba, o no se sabe, no se manda borrar."""
    por_prueba: dict[tuple[str, Path], list] = {}
    for f in filas_de_prueba(raiz):
        por_prueba.setdefault((f[0], f[4]), []).append(f)
    vigilada = bool(inf.hechos.get("pruebas", {}).get("base_vigilada"))
    conf = [c for c in archivos(raiz, ".py") if c.name == "conftest.py"]
    for (base, prueba), filas in por_prueba.items():
        cual = relativa(prueba, raiz)
        habia = [_habia(raiz, foto, base, f[2]) for f in filas]
        nuevas = [f for f, h in zip(filas, habia) if h == 0]
        viejas = [f for f, h in zip(filas, habia) if h]
        dudosas = [f for f, h in zip(filas, habia) if h is None]
        separa = any(BASE_APARTE.search(_leer(p)) for p in [prueba, *conf])
        arregla = ("Haz que las pruebas usen una base aparte: cambia la ruta de la base por una temporal ANTES de crear la app, "
                   "y el programa tiene que leer esa ruta, no una fija.")
        if nuevas:
            inf.errores.append(f"En esta tarea entraron filas de las pruebas en la base de verdad ({base}): {_lista(nuevas)}, y ese "
                               f"texto solo está en {cual}. Bórralas (solo esas; si el usuario te pidió cargar esos datos, déjalas). {arregla}")
        if viejas:
            de_mas = {f[2]: (h, n) for f, h in zip(filas, habia) if h and (n := _veces(raiz / base, f[2]) or 0) > h}
            entraron = "; ".join(f"«{texto}»: había {h} y ahora hay {n}" for texto, (h, n) in list(de_mas.items())[:4])
            inf.avisos.append(f"{base} tiene filas que parecen de pruebas ({_lista(viejas)}) y ese texto ya estaba antes de esta tarea: "
                              "NO las borres ni las cambies, salvo que el usuario te haya pedido quitarlas; dilo en el resumen para que "
                              "el usuario decida." + (f" En esta tarea entraron más ({entraron}): díselo también." if entraron else ""))
        limpiar = (f"Si {base} la creaste tú en esta tarea y no guarda nada del usuario, entrégala sin esas filas; si ya estaba, no "
                   "borres nada y dilo en el resumen")
        if dudosas and (separa or vigilada):
            inf.avisos.append(f"{base} tiene filas de las pruebas: {_lista(dudosas)}, y ese texto solo está en {cual}. {limpiar}")
        elif dudosas:
            inf.errores.append(f"{cual} escribe en la base de verdad ({base}): {_lista(dudosas)}, y ese texto solo está en la prueba. "
                               f"Cada vez que alguien la ejecute ensucia los datos del negocio. {arregla} {limpiar}")
        elif viejas and not nuevas and not separa and not vigilada:
            inf.errores.append(f"{cual} no usa una base aparte: cada vez que alguien la ejecute puede ensuciar {base}. {arregla}")


def bloque_de_pruebas(raiz: Path, sin_tocar: set[str]) -> str:
    """Delante del resumen final, si una base creada o cambiada en la tarea se entrega con filas de las pruebas (grande.AVISO_DATOS
    lo reconoce)."""
    filas = [f for f in filas_de_prueba(raiz) if f[0] not in sin_tocar]
    if not filas:
        return ""
    return (f"[DATOS DE LA BASE DEL PROYECTO, filas de prueba que siguen dentro, vistas por el motor: en {filas[0][0]}, {_lista(filas)}. "
            "Quítalas antes de usar el programa de verdad]\n")
