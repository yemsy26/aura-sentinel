"""Lo que alguien escribe en un campo de texto («Harina:500, Agua:300») y el programa no entiende se tira sin decirlo, y aun así
sale «creada correctamente»."""
from __future__ import annotations

import ast
import re
from pathlib import Path

from .pedido_web import datos_del_pedido, textos_de
from .proyecto import relativa
from .sin_pantalla import ESCRIBE

PARTE = re.compile(r"\.(?:split|splitlines)\(|\bre\.(?:split|findall|finditer)\(")
EXITO = re.compile(r"cread[ao]|guardad[ao]|registrad[ao]|a[ñn]adid[ao]|agregad[ao]|actualizad[ao]|correctamente|con [ée]xito|success|saved|created", re.IGNORECASE)
CUENTA = {"append", "add", "extend", "update", "setdefault", "insert"}


def _nombre(n: ast.Call) -> str:
    return n.func.attr if isinstance(n.func, ast.Attribute) else getattr(n.func, "id", "")


def _solo_si_hay(prueba: ast.AST, piezas: set[str]) -> bool:
    """`if trozo:`, `if not linea.strip():`… saltarse lo que está vacío no es tirar nada."""
    if isinstance(prueba, ast.UnaryOp) and isinstance(prueba.op, ast.Not):
        prueba = prueba.operand
    while isinstance(prueba, ast.Call) and isinstance(prueba.func, ast.Attribute) and prueba.func.attr in ("strip", "rstrip", "lstrip"):
        prueba = prueba.func.value
    return isinstance(prueba, ast.Name) and prueba.id in piezas


def _lo_dice(cuerpo: list[ast.stmt]) -> bool:
    """¿La rama que descarta el dato hace algo con él (avisar, apuntarlo, cortar)?"""
    return any(not isinstance(s, (ast.Pass, ast.Continue)) and not (isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant)) for s in cuerpo)


def _descartes(cuerpo: list[ast.stmt], piezas: set[str], guarda) -> list[int]:
    """Líneas de las condiciones que dejan un dato fuera sin decir nada, en el camino hasta donde se guarda."""
    res: list[int] = []
    for i, s in enumerate(cuerpo):
        sigue = any(guarda(x) for x in cuerpo[i + 1:])
        if isinstance(s, ast.If):
            vacio = _solo_si_hay(s.test, piezas)
            si, no = any(map(guarda, s.body)), any(map(guarda, s.orelse))
            if si and not no and not _lo_dice(s.orelse) and not vacio:
                res.append(s.lineno)
            if sigue and not vacio and any(isinstance(x, ast.Continue) for x in s.body) and not _lo_dice(s.body):
                res.append(s.lineno)
            res += _descartes(s.body, piezas, guarda) + _descartes(s.orelse, piezas, guarda)
        elif isinstance(s, ast.Try):
            if any(map(guarda, s.body)) or sigue:
                res += [h.lineno for h in s.handlers if not _lo_dice(h.body)]
            res += _descartes(s.body, piezas, guarda)
        elif isinstance(s, ast.With):
            res += _descartes(s.body, piezas, guarda)
    return res


def dato_tirado(raiz: Path, arboles: dict[Path, ast.AST], inf) -> None:
    funciones = [(p, f) for p, a in arboles.items() for f in ast.walk(a) if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))]
    escriben = {f.name for _, f in funciones if ESCRIBE.search(ast.unparse(f))}
    for _ in range(3):  # y las que solo llaman a una que escribe
        escriben |= {f.name for _, f in funciones if any(isinstance(n, ast.Call) and _nombre(n) in escriben for n in ast.walk(f))}
    malos = []
    for p, f in funciones:
        sucio = datos_del_pedido(f)
        for bucle in ast.walk(f):
            if not sucio or not isinstance(bucle, ast.For):
                continue
            origen = ast.unparse(bucle.iter)
            if isinstance(bucle.iter, ast.Name):
                origen = " ".join(ast.unparse(n.value) for n in ast.walk(f) if isinstance(n, ast.Assign) and n.lineno < bucle.lineno
                                  and any(isinstance(t, ast.Name) and t.id == bucle.iter.id for t in n.targets))
            if not PARTE.search(origen) or not any(isinstance(x, ast.Name) and x.id in sucio for x in ast.walk(bucle.iter)) and "request." not in origen:
                continue
            listas = {n.func.value.id for n in ast.walk(bucle) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                      and n.func.attr in CUENTA and isinstance(n.func.value, ast.Name)}

            def guarda(s: ast.AST, listas=listas) -> bool:
                return any(isinstance(n, ast.Call) and (ESCRIBE.search(ast.unparse(n)) or _nombre(n) in escriben or isinstance(n.func, ast.Attribute) and isinstance(n.func.value, ast.Name) and n.func.value.id in listas)
                    for n in ast.walk(s))

            piezas = {x.id for x in ast.walk(bucle.target) if isinstance(x, ast.Name)}
            piezas |= {t.id for n in ast.walk(bucle) if isinstance(n, ast.Assign) and re.fullmatch(r"(\w+)\.strip\(\)", ast.unparse(n.value))
                       and ast.unparse(n.value).split(".")[0] in piezas for t in n.targets if isinstance(t, ast.Name)}
            if not (fuera := _descartes(bucle.body, piezas, guarda)):
                continue
            despues = [n for n in ast.walk(f) if getattr(n, "lineno", 0) > (bucle.end_lineno or 0)]
            # si lo que quedó (o se contó) en el bucle se mira después, ya no es en silencio
            cambia = listas | {n.target.id for n in ast.walk(bucle) if isinstance(n, ast.AugAssign) and isinstance(n.target, ast.Name)} \
                | {t.id for n in ast.walk(bucle) if isinstance(n, ast.Assign) for t in n.targets if isinstance(t, ast.Name)}
            miradas = [n.test for n in despues if isinstance(n, (ast.If, ast.IfExp, ast.While))] + [
                n for n in despues if isinstance(n, (ast.Compare, ast.JoinedStr)) or isinstance(n, ast.Call) and ast.unparse(n.func) in ("len", "flash", "jsonify")]
            if any(isinstance(x, ast.Name) and x.id in cambia for m in miradas for x in ast.walk(m)):
                continue
            if any(EXITO.search(t) for n in despues if isinstance(n, (ast.Call, ast.Return)) for t in textos_de(n)):
                malos.append(f"{relativa(p, raiz)}:{fuera[0]} ({f.name})")
    if malos:
        inf.errores.append("Dice que se guardó y tira lo que no entiende: " + "; ".join(malos[:5]) + ". Parte en trozos lo que se escribió y, cuando uno "
                           "no tiene el formato esperado o no existe, se lo salta sin avisar y al final sale el mensaje de éxito: queda algo vacío o a medias "
                           "sin que nadie se entere. Apunta cada trozo que no valga, no guardes NADA si hay alguno y di cuál es (mejor aún: una fila por "
                           "dato, con lista para elegir y casilla de cantidad, en vez de texto libre)")
