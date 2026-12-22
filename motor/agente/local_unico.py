"""Un negocio «de varios locales» que nace con uno solo y sin pantalla para crear otro (panadería m4317).

Todo el sistema pregunta de qué local es cada cosa, pero la única fila la pone el arranque del programa: la cadena no existe.
"""
from __future__ import annotations

import ast
import re
import sqlite3
from pathlib import Path

from .datos_sin_alta import Tabla, bases_sqlite, tablas_y_altas
from .proyecto import relativa
from .sin_pantalla import rutas_de

LOCALES = re.compile(r"local(?:es)?|sucursal(?:es)?|tiendas?|sedes?|branch(?:es)?|almacen(?:es)?|bodegas?|stores?", re.IGNORECASE)
Funcion = (ast.FunctionDef, ast.AsyncFunctionDef)


def al_alcance(arboles: dict[Path, ast.AST]) -> set[int]:
    """Las funciones a las que se llega desde una página: las de las rutas y las que ellas llaman (por su nombre)."""
    por_nombre: dict[str, list[ast.AST]] = {}
    for a in arboles.values():
        for f in ast.walk(a):
            if isinstance(f, Funcion):
                por_nombre.setdefault(f.name, []).append(f)
    faltan, vistas = [r.funcion for lecturas in (True, False) for r in rutas_de(arboles, lecturas=lecturas)], set()
    while faltan:
        f = faltan.pop()
        if id(f) in vistas:
            continue
        vistas.add(id(f))
        for n in ast.walk(f):
            if isinstance(n, ast.Call):
                faltan += por_nombre.get(n.func.attr if isinstance(n.func, ast.Attribute) else getattr(n.func, "id", ""), [])
    return vistas


def _solo_al_arrancar(t: Tabla, arboles: dict[Path, ast.AST], alcance: set[int]) -> bool:
    for p, linea in t.altas:
        if p.suffix.lower() == ".sql":
            continue
        if p not in arboles:
            return False
        if any(id(f) in alcance for f in ast.walk(arboles[p]) if isinstance(f, Funcion) and f.lineno <= linea <= (f.end_lineno or linea)):
            return False
    return True


def _cuantos(nombre: str, t: Tabla, base: Path, arboles: dict[Path, ast.AST]) -> int:
    """Los que ya trae la base; sin base, los que se ven escritos (en un bucle o en un .sql no se cuentan: varios)."""
    for con in bases_sqlite(base):
        try:
            if n := con.execute(f'SELECT COUNT(*) FROM "{nombre}"').fetchone()[0]:
                return n
        except sqlite3.Error:
            pass
    for p, linea in t.altas:
        if p not in arboles or any(isinstance(n, (ast.For, ast.ListComp, ast.List, ast.GeneratorExp)) and n.lineno <= linea <= (n.end_lineno or linea)
                                   for n in ast.walk(arboles[p])):
            return 2
    return len(t.altas)


def local_unico(raiz: Path, base: Path, arboles: dict[Path, ast.AST], pantallas: dict[Path, str], inf) -> None:
    if not any(re.search(r"<select\b[^>]*\b(?:local|sucursal|tienda|sede|branch|store)", x, re.IGNORECASE) for x in pantallas.values()):
        return
    tablas = tablas_y_altas(raiz, base)
    alcance = al_alcance(arboles)
    if not tablas or not alcance:
        return
    for nombre, t in tablas.items():
        piden = sorted(h.nombre for h in tablas.values() if h.creada and nombre in h.necesita)
        if not (LOCALES.fullmatch(nombre) or LOCALES.fullmatch(t.modelo or "")) or not t.creada or not t.altas or len(piden) < 2 or not _solo_al_arrancar(t, arboles, alcance):
            continue
        p, linea = t.altas[0]
        donde = f"{relativa(p, raiz)}:{linea}"
        if _cuantos(nombre, t, base, arboles) == 1:
            inf.errores.append(f"Solo existe un local y nadie puede crear otro: la única fila de «{nombre}» la pone el arranque ({donde}) y ninguna pantalla "
                               f"añade más, aunque {', '.join(piden[:4])} preguntan de qué local son. Quien tenga dos no puede usar el sistema. Añade la pantalla "
                               "para crear y editar locales (solo el dueño), enlázala en el menú y pruébalo: crea otro local, dale productos y vende en él")
        else:
            inf.aviso_arriba(f"{donde}: los locales de «{nombre}» solo los pone el arranque del programa: ninguna pantalla crea ni edita uno. "
                             "Cuando el negocio abra otro habrá que tocar el código: añade su pantalla (solo el dueño)")
