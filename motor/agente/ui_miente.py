"""Cosas que la pantalla o el código dan por hechas y no ocurren (m4306).

1. Una función que se llama «enviar/notificar/avisar…» y no envía nada: solo escribe en la base, devuelve True o no hace nada.
   La pantalla acaba mostrando «✓ Cliente notificado» sin que nadie haya recibido nada (el taller lo hizo así).
2. Una tabla en la que se inserta y que ningún código lee: lo que guarda no se muestra ni se usa.

Ante la duda no marca: cualquier llamada que no sea de base de datos o de formato (un envío real, una función de otro módulo,
un método de un objeto) cuenta como posible efecto real. Solo SQL escrito a mano; los ORM no se miran.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

from .proyecto import archivos

CLAMA = re.compile(r"^(enviar|notificar|avisar|mandar|send|notify)(_|$)", re.IGNORECASE)
HONESTA = re.compile(r"simul|mock|stub|placeholder|demo|sin enviar|no env[ií]a",
                     re.IGNORECASE)
NEUTRAS = {"execute", "executemany", "executescript", "commit", "rollback", "cursor", "fetchone", "fetchall", "close",
           "strftime", "format", "join", "append", "get", "isoformat", "now", "today", "int", "float", "str", "len",
           "round", "dict", "list", "flash", "get_db", "strip", "lower", "upper", "replace", "keys", "items"}
SQL_INSERT = re.compile(r"\bINSERT\s+(?:OR\s+\w+\s+)?INTO\s+(\w+)", re.IGNORECASE)
SQL_LEE = re.compile(r"\b(?:FROM|JOIN)\s+(\w+)", re.IGNORECASE)
SQL_DELETE_FROM = re.compile(r"\bDELETE\s+FROM\s+\w+", re.IGNORECASE)
REGISTRO = re.compile(r"(log|logs|audit\w*|bitacora|sqlite_\w+)$", re.IGNORECASE)
ORM = re.compile(r"^\s*(?:from|import)\s+(?:sqlalchemy|flask_sqlalchemy|django|peewee|sqlmodel|pony|tortoise)", re.MULTILINE)
SQL_DINAMICO = re.compile(r"\b(?:FROM|JOIN|INTO)\s+\{", re.IGNORECASE)
LIMITE = 5
PANTALLA_DICE = re.compile(r"\b(?:notificad[oa]s?|avisad[oa]s?|enviad[oa]s?)\b|se (?:envi[oó]|notific[oó]|avis[oó])", re.IGNORECASE)


def _nombre_llamada(c: ast.Call) -> str:
    f = c.func
    return f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else ""


def _sin_efecto(f: ast.AST, locales: dict[str, ast.AST], visto: frozenset = frozenset()) -> bool:
    """True si todo lo que hace la función es base de datos, formato o llamar a funciones locales que tampoco hacen nada real."""
    for n in ast.walk(f):
        if not isinstance(n, ast.Call):
            continue
        nombre = _nombre_llamada(n)
        if nombre in NEUTRAS:
            continue
        propia = isinstance(n.func, ast.Name) and nombre in locales and nombre not in visto and len(visto) < 3
        if propia and _sin_efecto(locales[nombre], locales, visto | {nombre}):
            continue
        return False
    return True


def _textos(f: ast.AST) -> str:
    return " ".join(n.value for n in ast.walk(f) if isinstance(n, ast.Constant) and isinstance(n.value, str))


def funciones_que_no_envian(raiz: Path, pys: list[Path]) -> list[tuple[str, int, str]]:
    salida = []
    for p in pys:
        try:
            arbol = ast.parse(p.read_text(encoding="utf-8", errors="replace"))
        except (SyntaxError, ValueError, OSError):
            continue
        funcs = [n for n in ast.walk(arbol) if isinstance(n, ast.FunctionDef)]
        locales = {f.name: f for f in funcs}
        for f in funcs:
            if not CLAMA.match(f.name) or HONESTA.search(ast.get_docstring(f) or ""):
                continue
            if _sin_efecto(f, locales):
                salida.append((str(p.relative_to(raiz)) if raiz in p.parents else str(p), f.lineno, f.name))
    return salida


def tablas_sin_leer(raiz: Path, pys: list[Path]) -> list[tuple[str, int, str]]:
    """Tablas con INSERT a mano y sin ninguna lectura (FROM/JOIN) en todo el proyecto."""
    escritas: dict[str, tuple[str, int]] = {}
    leidas: set[str] = set()
    for p in pys + sorted(raiz.rglob("*.sql")):
        try:
            texto = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if ORM.search(texto) or SQL_DINAMICO.search(texto):
            return []
        sin_borrar = SQL_DELETE_FROM.sub("", texto)
        leidas |= {t.lower() for t in SQL_LEE.findall(sin_borrar)}
        for m in SQL_INSERT.finditer(texto):
            t = m.group(1).lower()
            escritas.setdefault(t, (str(p.relative_to(raiz)) if raiz in p.parents else str(p), texto.count("\n", 0, m.start()) + 1))
    return [(a, n, t) for t, (a, n) in escritas.items() if t not in leidas and not REGISTRO.search(t)]


def pantallas_que_lo_dicen(raiz: Path) -> list[str]:
    """«ruta:línea» de las plantillas que muestran «notificado/enviado/avisado» (m4306: el modelo arreglaba el mensaje
    flash y dejaba la plantilla mintiendo)."""
    salida = []
    for h in archivos(raiz, ".html"):
        for n, linea in enumerate(h.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            if PANTALLA_DICE.search(linea) and "{#" not in linea:
                salida.append(f"{h.relative_to(raiz).as_posix()}:{n}")
    return salida[:3]


def ui_que_miente(raiz: Path, pys: list[Path], inf) -> None:
    pantallas = pantallas_que_lo_dicen(raiz)
    donde = f" Revisa también lo que dicen estas pantallas: {', '.join(pantallas)}." if pantallas else ""
    for archivo, linea, nombre in funciones_que_no_envian(raiz, pys)[:LIMITE]:
        inf.aviso_arriba(
            f"{archivo}:{linea} «{nombre}» dice que envía/notifica pero no envía nada (solo toca la base o no hace nada): "
            "si la pantalla muestra «enviado/notificado» por eso, miente. O hazlo de verdad, o que la pantalla diga "
            "«pendiente de avisar» y deje a una persona confirmarlo (botón «ya avisé»)." + donde)
    for archivo, linea, tabla in tablas_sin_leer(raiz, pys)[:LIMITE]:
        inf.aviso_arriba(
            f"{archivo}:{linea} la tabla «{tabla}» se escribe pero ningún código la lee: lo que guarda no se muestra ni se usa. "
            "Si la pantalla promete algo con ella (historial, aviso, registro), muéstrala; si no, quita la escritura.")
