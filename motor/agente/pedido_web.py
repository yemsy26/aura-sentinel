"""Lo que varios detectores leen igual del código de una web: qué sale del pedido del navegador, qué datos son cifras y los
textos (SQL incluido) que hay escritos en una función.
"""
from __future__ import annotations

import ast
import re

CIFRAS = ("precio", "cantidad", "existencia", "stock", "monto", "costo", "price", "quantity", "amount")
CORTOS = {"cantidad": r"(?<![a-z])cant(?![a-z])|(?<![a-z])cant_", "quantity": r"(?<![a-z])qty(?![a-z])"}
# Un CHECK solo cuenta si compara con un número: `CHECK(rol IN ('dueño', …))` apagaba el detector entero (panadería, m4313).
VALIDA_APARTE = re.compile(r"\b(?:CheckConstraint|CHECK)\s*\([^;]{0,200}?(?:[<>]=?\s*\d|\bBETWEEN\s+\d)|@validates\b|\bNumberRange\b|\b[gl]e\s*=|\bgt\s*=|\bmin_value\b")
PEDIDO = re.compile(r"request\.(form|args|values|json|data|files|get_json|get_data)\b")
# lo que se lee de la base con un id del pedido ya no es lo que escribió el usuario (m4312: prod["stock"] de un SELECT)
DE_LA_BASE = re.compile(r"\.(?:execute|fetchone|fetchall|query|filter|filter_by|get_or_404|scalars?)\b|\bsession\.get\(|\.objects\."
                        # o por una función propia que recibe la conexión: obtener_producto(conn, item["producto_id"])
                        r"|^\w[\w.]*\((?:conn?|conexion|db|bd|cur|cursor|session|sesion)\b")


def datos_del_pedido(f: ast.AST, parametros: dict[str, str] | None = None) -> dict[str, str]:
    """{variable: expresión} de lo que sale de `request`, también tras json.loads(...), `data["items"]` o `for item in items`.
    `parametros`: los de `f` que ya llegan del pedido porque se los pasa la ruta que la llama."""
    sucio: dict[str, str] = dict(parametros or {})
    for _ in range(4):
        antes = len(sucio)
        for n in ast.walk(f):
            if isinstance(n, ast.Assign):
                destino, valor = n.targets, n.value
            elif isinstance(n, (ast.For, ast.AsyncFor)):
                destino, valor = [n.target], n.iter
            else:
                continue
            texto = ast.unparse(valor)
            if DE_LA_BASE.search(texto):
                continue
            origen = texto if PEDIDO.search(texto) else next((f"{x.id} {sucio[x.id]}" for x in ast.walk(valor)
                                                              if isinstance(x, ast.Name) and x.id in sucio), "")
            if not origen:
                continue
            for t in destino:
                for x in ast.walk(t):
                    if isinstance(x, ast.Name):
                        sucio.setdefault(x.id, origen)
        if len(sucio) == antes:
            break
    return sucio


def entre_parentesis(texto: str, desde: int) -> str:
    """Lo que va dentro del paréntesis que se abre justo antes de `desde`."""
    nivel = 1
    for i in range(desde, min(len(texto), desde + 8000)):
        nivel += {"(": 1, ")": -1}.get(texto[i], 0)
        if not nivel:
            return texto[desde:i]
    return texto[desde:desde + 8000]


def textos_de(nodo: ast.AST) -> list[str]:
    """Los textos escritos en el código, con los f"…" reconstruidos enteros."""
    dentro = {id(x) for n in ast.walk(nodo) if isinstance(n, ast.JoinedStr) for x in ast.walk(n) if x is not n}
    return [ast.unparse(n)[2:-1].replace("\\n", "\n") if isinstance(n, ast.JoinedStr) else n.value for n in ast.walk(nodo)
            if id(n) not in dentro and (isinstance(n, ast.JoinedStr) or isinstance(n, ast.Constant) and isinstance(n.value, str))]
