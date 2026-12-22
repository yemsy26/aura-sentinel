"""Dar de alta un empleado sin decir su local y que luego el programa se rompa con él (panadería m4317).

El alta guarda el local vacío sin protestar; al vender, `None <= 0` es un error 500 que el cajero no puede arreglar.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

from .modelos_orm import altas_de, modelos_de
from .pedido_web import PEDIDO, datos_del_pedido
from .proyecto import relativa
from .sin_pantalla import rutas_de

LOCAL = re.compile(r"(?:id_)?(?:local|sucursal|tienda|sede|branch|store|almacen)(?:_id)?", re.IGNORECASE)
TABLA = re.compile(r"usuario|user|cuenta|account|emplead|personal", re.IGNORECASE)
DE_LA_CUENTA = r"(?:current_user|(?:g|request)\.(?:user|usuario)|user|usuario)(?:\.{c}\b|\[['\"]{c}['\"]\])|session(?:\.get\(|\[)['\"]{c}['\"][\])]?"
INSERTA = re.compile(r"\bINSERT\s+(?:OR\s+\w+\s+)?INTO\s+[\"'`\[]?(\w+)[\"'`\]]?\s*\(([^()]*)\)", re.IGNORECASE)
Funcion = (ast.FunctionDef, ast.AsyncFunctionDef)


def _puede_faltar(modelo: dict[str, ast.AST], columna: str) -> bool:
    return columna in modelo and not re.search(r"nullable=False|null=False", ast.unparse(modelo[columna]))


def _sin_mirar(valor: ast.AST, f: ast.AST, sucio: set[str]) -> bool:
    """El valor viene tal cual del formulario y nada en la función pregunta si está."""
    if isinstance(valor, ast.BoolOp):
        valor = valor.values[0]
    nombre = valor.id if isinstance(valor, ast.Name) else None
    if nombre:
        puestas = [n.value for n in ast.walk(f) if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == nombre for t in n.targets)]
        if len(puestas) != 1:
            return False
        valor = puestas[0]
    texto = ast.unparse(valor)
    if not (PEDIDO.search(texto) or any(re.match(rf"{re.escape(s)}\b", texto) for s in sucio)) or "[" in texto:  # form["x"] sin él ya da 400
        return False
    pruebas = [n.test for n in ast.walk(f) if isinstance(n, (ast.If, ast.IfExp, ast.Assert))]
    clave = next((n.value for n in ast.walk(valor) if isinstance(n, ast.Constant) and isinstance(n.value, str)), "")
    return not any(nombre and re.search(rf"\b{nombre}\b", ast.unparse(t)) or clave and clave in ast.unparse(t) for t in pruebas) and (
        not nombre or not any(isinstance(n, ast.Call) and n is not valor and not TABLA.search(ast.unparse(n.func)) and n.func is not None
                              and any(isinstance(a, ast.Name) and a.id == nombre for a in n.args) and re.search(r"valid|comprob|exig|requer", ast.unparse(n.func), re.IGNORECASE)
                              for n in ast.walk(f)))


def _se_rompe(columna: str, arboles: dict[Path, ast.AST]) -> tuple[Path, int, str] | None:
    """Dónde se compara con un número el local de quien entra, sin mirar antes si lo tiene."""
    suyo = re.compile(DE_LA_CUENTA.format(c=re.escape(columna)))
    for p, a in arboles.items():
        for f in ast.walk(a):
            if not isinstance(f, Funcion):
                continue
            nombres = {t.id for n in ast.walk(f) if isinstance(n, ast.Assign) and suyo.search(ast.unparse(n.value)) and " or " not in ast.unparse(n.value)
                       for t in n.targets if isinstance(t, ast.Name)}
            for n in ast.walk(f):
                if not (isinstance(n, ast.Compare) and isinstance(n.ops[0], (ast.Lt, ast.LtE, ast.Gt, ast.GtE))):
                    continue
                izq = n.left
                if not (isinstance(izq, ast.Name) and izq.id in nombres or suyo.fullmatch(ast.unparse(izq))):
                    continue
                que = re.escape(ast.unparse(izq))
                mirado = re.compile(rf"\bnot {que}(?!\w)|\b{que} is (?:not )?None|^{que}(?: and|$)| and {que}(?: and|$)|\({que} and")
                if not any(mirado.search(ast.unparse(t.test)) for t in ast.walk(f) if isinstance(t, (ast.If, ast.IfExp))):
                    return p, n.lineno, f.name
    return None


def cuenta_nueva_sin_local(raiz: Path, arboles: dict[Path, ast.AST], sql: list[str], inf) -> None:
    modelos = modelos_de(arboles)
    altas = {id(n): (m, n) for m, n, _ in altas_de(arboles, modelos) if TABLA.search(m)}
    for r in rutas_de(arboles):
        sucio = datos_del_pedido(r.funcion)
        for n in ast.walk(r.funcion):
            pares: list[tuple[str, ast.AST]] = []
            if id(n) in altas:
                pares = [(k.arg, k.value) for k in n.keywords if k.arg and LOCAL.fullmatch(k.arg) and _puede_faltar(modelos[altas[id(n)][0]], k.arg)]
            elif isinstance(n, ast.Call) and len(n.args) > 1 and isinstance(n.args[0], ast.Constant) and isinstance(n.args[0].value, str) and isinstance(
                    n.args[1], (ast.Tuple, ast.List)) and (m := INSERTA.search(n.args[0].value)) and TABLA.search(m.group(1)):
                columnas = [c.strip() for c in m.group(2).split(",")]
                if len(columnas) == len(n.args[1].elts):
                    pares = [(c, v) for c, v in zip(columnas, n.args[1].elts) if LOCAL.fullmatch(c)]
            for columna, valor in pares:
                if _sin_mirar(valor, r.funcion, sucio) and (roto := _se_rompe(columna, arboles)):
                    p, linea, donde = roto
                    inf.errores.append(f"{relativa(r.donde, raiz)}:{n.lineno} — {r.regla} crea usuarios sin {columna} y no avisa: con uno así, {donde}() "
                                       f"({relativa(p, raiz)}:{linea}) compara nada con un número y la página responde error 500. Exige el local a todo el que no sea "
                                       "el dueño (con su mensaje), y en las páginas pregunta primero si la cuenta lo tiene. Pruébalo: crea un cajero sin "
                                       "elegir local y comprueba que no se guarda")
                    return
