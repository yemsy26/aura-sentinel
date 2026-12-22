"""Consultas SQL escritas en el código que piden columnas que la tabla no tiene.

La panadería r9 de m4320 leía ``v.tipo`` y ``v.metodo_pago`` de ``ventas``, que no existen: Historial y Reportes daban 500,
y la prueba con el navegador se quedó sin tiempo antes de abrirlas. Aquí cada consulta se prepara (sin ejecutarla) contra
una base en memoria con las tablas de la base del proyecto y las que crea el propio código.
"""

from __future__ import annotations

import ast
import re
import sqlite3
from pathlib import Path

from .datos_sin_alta import bases_sqlite
from .proyecto import relativa

CONSULTA = re.compile(r"(?is)\s*(?:SELECT|INSERT|UPDATE|DELETE|WITH)\b")
ESQUEMA = re.compile(r"(?is)\s*(?:CREATE\s+(?:TABLE|UNIQUE\s+INDEX|INDEX|VIEW)|ALTER\s+TABLE)\b")
TIPO = re.compile(r"(?i)(?:TEXT|INTEGER|INT|REAL|NUMERIC|BLOB|VARCHAR(?:\(\d+\))?|BOOLEAN|FLOAT|DOUBLE|DECIMAL(?:\([\d, ]+\))?"
                  r"|DATE|DATETIME|TIMESTAMP)\b.*")
COLUMNA = re.compile(r"(?i)\w+\s+" + TIPO.pattern[4:])
FALTA = re.compile(r"no such column: ([\w.]+)|table (\w+) has no column named (\w+)")


def _textos(arboles: dict[Path, ast.AST]) -> list[tuple[Path, int, str]]:
    return [(p, n.lineno, n.value) for p, a in arboles.items() for n in ast.walk(a)
            if isinstance(n, ast.Constant) and isinstance(n.value, str) and len(n.value) > 12]


def _aplicar(con: sqlite3.Connection, script: str) -> None:
    for trozo in script.split(";"):
        if ESQUEMA.match(trozo):
            try:
                con.execute(trozo)
            except sqlite3.Error:
                pass  # ya existía, o no es SQLite: lo que valga se queda


def _bases(raiz: Path, esquema_codigo: list[str]) -> list[sqlite3.Connection]:
    bases = []
    for real in bases_sqlite(raiz):
        try:
            tablas = [s for (s,) in real.execute("SELECT sql FROM sqlite_master WHERE sql IS NOT NULL AND name NOT LIKE 'sqlite_%' "
                                                 "AND type IN ('table', 'view')")]
        except sqlite3.Error:
            continue
        mem = sqlite3.connect(":memory:")
        for s in tablas:
            _aplicar(mem, s)
        bases.append(mem)
    if not bases:
        bases.append(sqlite3.connect(":memory:"))
    for mem in bases:
        for s in esquema_codigo:
            _aplicar(mem, s)
    return bases


def _migradas(arboles: dict[Path, ast.AST]) -> set[str]:
    """Columnas que el código añade al arrancar con un ALTER TABLE armado a mano («tipo TEXT», o ("tipo", "TEXT"))."""
    nombres = set()
    for a in arboles.values():
        for n in ast.walk(a):
            if isinstance(n, ast.Constant) and isinstance(n.value, str) and COLUMNA.fullmatch(n.value.strip()):
                nombres.add(n.value.split()[0].lower())
            elif isinstance(n, (ast.Tuple, ast.List)):
                textos = [e.value.strip() for e in n.elts if isinstance(e, ast.Constant) and isinstance(e.value, str)]
                if any(TIPO.fullmatch(t) for t in textos):
                    nombres |= {t.lower() for t in textos if re.fullmatch(r"\w+", t) and not TIPO.fullmatch(t)}
    return nombres


def _falta(con: sqlite3.Connection, consulta: str) -> str | None:
    try:
        con.execute("EXPLAIN " + consulta)
    except sqlite3.ProgrammingError:
        return None  # faltan los parámetros: la consulta se preparó bien
    except sqlite3.Error as exc:
        m = FALTA.search(str(exc))
        return (m.group(1) or f"{m.group(2)}.{m.group(3)}") if m else None
    return None


def consultas_rotas(raiz: Path, arboles: dict[Path, ast.AST], sql: list[str], inf) -> None:
    textos = _textos(arboles)
    if not any("sqlite" in t.lower() for _, _, t in textos) and not any(isinstance(n, ast.alias) and "sqlite" in n.name
                                                                         for a in arboles.values() for n in ast.walk(a)):
        return
    esquema = sql + [t for _, _, t in textos if ESQUEMA.match(t)]
    bases = _bases(raiz, esquema)
    if not any(b.execute("SELECT count(*) FROM sqlite_master WHERE type='table'").fetchone()[0] for b in bases):
        return
    sueltos = _migradas(arboles)
    vistos = []
    for p, linea, t in textos:
        if not CONSULTA.match(t) or "{" in t or "%s" in t:
            continue
        faltan = [_falta(b, t.strip().rstrip(";")) for b in bases]
        if not all(faltan):
            continue
        columna = faltan[0]
        if columna.split(".")[-1].lower() in sueltos:
            continue
        vistos.append(f"{relativa(p, raiz)}:{linea} — esta consulta pide la columna «{columna}», que la tabla no tiene: al usarla, "
                      "la página o la API responde 500")
    for b in bases:
        b.close()
    if vistos:
        inf.errores.append("Consultas a columnas que no existen: " + "; ".join(vistos[:6])
                           + ". Usa los nombres de columna que tiene la tabla de verdad (mira el CREATE TABLE) o añade la columna "
                           "con su migración, y abre esa pantalla para comprobarlo")
