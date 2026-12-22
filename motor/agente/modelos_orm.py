"""De qué modelo es cada objeto cuando el programa usa un ORM (SQLAlchemy, Django, Peewee…).

Sin esto, `ing.stock -= n` y `producto.stock += n` parecían la misma columna (panadería m4317).
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

CAMPO = re.compile(r"\b(?:Column|mapped_column|relationship|\w*Field|ForeignKey|backref)\(|^Mapped\[")
PIDE_MODELO = {"get", "query", "select", "scalar", "scalars", "execute", "get_or_404", "get_object_or_404", "get_list_or_404", "first_or_404", "one_or_404", "exec"}


def modelos_de(arboles: dict[Path, ast.AST]) -> dict[str, dict[str, ast.AST]]:
    """{modelo: {campo: lo que lo declara}}"""
    res: dict[str, dict[str, ast.AST]] = {}
    for a in arboles.values():
        for k in ast.walk(a):
            if not isinstance(k, ast.ClassDef):
                continue
            campos = {}
            for n in k.body:
                if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name) and CAMPO.search(ast.unparse(n.value)):
                    campos[n.targets[0].id] = n.value
                elif isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name) and (
                        CAMPO.search(ast.unparse(n.annotation)) or n.value is not None and CAMPO.search(ast.unparse(n.value))):
                    campos[n.target.id] = n.value or n.annotation
            if campos:
                res[k.name] = campos
    return res


def _relacion(modelo: str, campo: str, modelos: dict[str, dict[str, ast.AST]]) -> str | None:
    """`receta.ingrediente` → Ingrediente, por la relación declarada a un lado o al otro."""
    if (dicho := modelos.get(modelo, {}).get(campo)) is not None:
        nombrados = [m for m in modelos if re.search(rf"\b{m}\b", ast.unparse(dicho))]
        return nombrados[0] if len(nombrados) == 1 else None
    vuelta = [m for m, campos in modelos.items() for v in campos.values() if re.search(rf"backref\W+(?:db\.backref\W+)?['\"]?{re.escape(campo)}\b", ast.unparse(v))]
    return vuelta[0] if len(vuelta) == 1 else None


def por_nombre(nombre: str, modelos: dict[str, dict[str, ast.AST]]) -> str | None:
    """`ingrediente`, `ingredientes` o `ing` → Ingrediente, si no puede ser otro."""
    n = nombre.lower().replace("_", "")
    if justo := [m for m in modelos if n in (m.lower(), m.lower() + "s", m.lower() + "es")]:
        return justo[0] if len(justo) == 1 else None
    casi = [m for m in modelos if len(n) > 2 and m.lower().startswith(n)]
    return casi[0] if len(casi) == 1 else None


def modelo_de(n: ast.AST | None, f: ast.AST | None, modelos: dict[str, dict[str, ast.AST]], hondo: int = 5) -> str | None:
    """El modelo del objeto (o de los objetos de la lista) que da la expresión; None si no se sabe."""
    if n is None or not hondo:
        return None
    if isinstance(n, ast.Name):
        if n.id in modelos:
            return n.id
        origenes = []
        for x in ast.walk(f) if f is not None else ():
            if isinstance(x, ast.Assign) and any(isinstance(t, ast.Name) and t.id == n.id for t in x.targets):
                origenes.append(x.value)
            elif isinstance(x, (ast.For, ast.AsyncFor, ast.comprehension)) and isinstance(x.target, ast.Name) and x.target.id == n.id:
                origenes.append(x.iter)
            elif isinstance(x, ast.NamedExpr) and x.target.id == n.id:
                origenes.append(x.value)
        hallados = {m for o in origenes if not (isinstance(o, ast.Constant) and o.value is None) and (m := modelo_de(o, f, modelos, hondo - 1))}
        if hallados:
            return hallados.pop() if len(hallados) == 1 else None
        return por_nombre(n.id, modelos)
    if isinstance(n, ast.Attribute):
        if (de := modelo_de(n.value, f, modelos, hondo - 1)) and (m := _relacion(de, n.attr, modelos)):
            return m
        return de if de and n.attr in ("query", "objects") else por_nombre(n.attr, modelos)
    if isinstance(n, (ast.Subscript, ast.Await, ast.Starred)):
        return modelo_de(n.value, f, modelos, hondo - 1)
    if isinstance(n, ast.BoolOp):
        return modelo_de(n.values[0], f, modelos, hondo - 1)
    if isinstance(n, ast.Call):
        eslabon = n
        while True:  # X.query.filter(…).first(), session.query(X).filter(…).all(), session.get(X, id)
            if isinstance(eslabon, ast.Call):
                nombre = eslabon.func.attr if isinstance(eslabon.func, ast.Attribute) else getattr(eslabon.func, "id", "")
                if nombre in modelos:
                    return nombre
                if nombre in PIDE_MODELO and eslabon.args:
                    arg = eslabon.args[0]
                    if isinstance(arg, ast.Name) and arg.id in modelos:
                        return arg.id
                    if isinstance(arg, ast.Call) and (m := modelo_de(arg, f, modelos, hondo - 1)):
                        return m
                eslabon = eslabon.func
            elif isinstance(eslabon, ast.Attribute):
                eslabon = eslabon.value
            else:
                return eslabon.id if isinstance(eslabon, ast.Name) and eslabon.id in modelos else None
    return None


def altas_de(arboles: dict[Path, ast.AST], modelos: dict[str, dict[str, ast.AST]]) -> list[tuple[str, ast.Call, Path]]:
    """Cada `Modelo(campo=…)` del código."""
    return [(n.func.id, n, p) for p, a in arboles.items() for n in ast.walk(a)
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in modelos]
