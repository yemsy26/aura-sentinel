"""Existencias que solo bajan: se gastan al vender o producir y nadie puede reponerlas (m4315).

El caso: dos panaderías hechas de cero que descontaban la harina al hornear y dejaban dar de alta ingredientes, pero sin
ninguna manera de sumar lo que se compra. El primer día todo va bien; cuando la harina llega a 0 no se vuelve a hornear.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

from .modelos_orm import modelo_de, modelos_de
from .pedido_web import PEDIDO, datos_del_pedido, entre_parentesis, textos_de
from .proyecto import relativa
from .sin_pantalla import nadie_la_manda, rutas_de

EXISTENCIAS = r"(?:\w*(?:stock|existencia)\w*|cantidad(?:_(?:disponible|actual|en_\w+))?|disponibles?)"
UPDATE = re.compile(r"\bUPDATE\s+[\"'`\[]?([\w{}.]+)[\"'`\]]?\s+SET\b(.*?)(?=\bWHERE\b|\bRETURNING\b|;|$)", re.IGNORECASE | re.DOTALL)
CAMBIA = re.compile(rf"(?<![\w.])({EXISTENCIAS})\s*=(.*?)(?=,\s*\w+\s*=|$)", re.IGNORECASE | re.DOTALL)
TOPE = re.compile(r"m[ií]n|m[aá]x|alert|aviso", re.IGNORECASE)
# Filas que se gastan y no se reponen (un lote nuevo es otra fila) o que no son existencias (la línea de un carrito)
DE_PASO = re.compile(r"lote|batch|entrada|compra|partida|carrito|cart\b|item|detalle|linea|movimiento|pedido|venta|reserva|entrada|cupon", re.IGNORECASE)
# Se escribe por caminos que no se ven aquí
OPACO = re.compile(r"CREATE\s+TRIGGER|DO\s+UPDATE\s+SET|UPDATE\s+\{|\b(?:ModelView|admin\.site|automap_base|to_sql|setattr|populate_obj)\b"
                   rf"|\.(?:update|values)\([^()]{{0,200}}\b{EXISTENCIAS}['\"]?\s*[:=]", re.IGNORECASE)
ORM = "(orm)"
Funcion = (ast.FunctionDef, ast.AsyncFunctionDef)


def _textos(n: ast.AST) -> str | None:
    if isinstance(n, ast.Constant) and isinstance(n.value, str):
        return n.value
    if isinstance(n, ast.JoinedStr):
        return "".join(v.value if isinstance(v, ast.Constant) else "{" + ast.unparse(v.value) + "}" for v in n.values)
    return None


def _negativo(n: ast.AST) -> bool:
    if isinstance(n, ast.UnaryOp) and isinstance(n.op, ast.USub):
        return True
    return isinstance(n, ast.BinOp) and isinstance(n.op, (ast.Mult, ast.Div)) and _negativo(n.left) != _negativo(n.right)


def _llamadas(arboles: dict[Path, ast.AST], nombre: str) -> list[ast.Call]:
    return [n for a in arboles.values() for n in ast.walk(a) if isinstance(n, ast.Call)
            and (n.func.attr if isinstance(n.func, ast.Attribute) else getattr(n.func, "id", "")) == nombre]


def _signos(valor: ast.AST, f: ast.AST | None, arboles: dict[Path, ast.AST]) -> set[str]:
    """Con qué signos llega el valor: el de la propia orden o, si es un parámetro, el de cada llamada a la función."""
    if _negativo(valor):
        return {"-"}
    parametros = [a.arg for a in (*f.args.posonlyargs, *f.args.args)] if f else []
    if not (isinstance(valor, ast.Name) and valor.id in parametros):
        return {"+"}
    if any(isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store) and n.id == valor.id for n in ast.walk(f)):
        return {"+"}
    lugar = parametros.index(valor.id) - (parametros[0] in ("self", "cls"))
    res = set()
    for c in _llamadas(arboles, f.name):
        dado = next((k.value for k in c.keywords if k.arg == valor.id), c.args[lugar] if lugar < len(c.args) else None)
        res.add("-" if dado is not None and _negativo(dado) else "+")
    return res or {"+"}  # nadie la llama a la vista: vale lo que está escrito


def _columnas_al_vuelo(f: ast.AST | None, arboles: dict[Path, ast.AST]) -> set[str] | None:
    """Las columnas que se piden de verdad a un `def update_x(id, **kwargs)`; None si no se puede saber."""
    if f is None or f.args.kwarg is None:
        return None
    claves = [k.arg for c in _llamadas(arboles, f.name) for k in c.keywords]
    return None if None in claves else {k.lower() for k in claves if k}


def _pedidos(valor: ast.AST, f: ast.AST | None, arboles: dict[Path, ast.AST], duena: dict[int, ast.AST], hondo: int = 3) -> set[tuple[str, int]] | None:
    """{(clave del pedido, función que la lee)} de las que sale el valor; None si sale de otro sitio o no se puede saber."""
    if f is None or not hondo:
        return None
    if isinstance(valor, ast.Name):
        puestas = [n.value for n in ast.walk(f) if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == valor.id for t in n.targets)]
        if sum(isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store) and n.id == valor.id for n in ast.walk(f)) != len(puestas):
            return None
        parametros = [a.arg for a in (*f.args.posonlyargs, *f.args.args)]
        caminos = [(v, f) for v in puestas]
        if valor.id in parametros:
            lugar = parametros.index(valor.id) - (parametros[0] in ("self", "cls"))
            for c in _llamadas(arboles, f.name):
                dado = next((k.value for k in c.keywords if k.arg == valor.id), c.args[lugar] if lugar < len(c.args) else None)
                if dado is None or any(isinstance(a, ast.Starred) for a in c.args) or any(k.arg is None for k in c.keywords):
                    return None
                caminos.append((dado, duena.get(id(c))))
        res = [_pedidos(v, g, arboles, duena, hondo - 1) for v, g in caminos]
        return None if not res or None in res else set().union(*res)
    sucio, res = datos_del_pedido(f), set()
    for n in ast.walk(valor):
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "get" and n.args:
            de, clave = n.func.value, n.args[0]
        elif isinstance(n, ast.Subscript):
            de, clave = n.value, n.slice
        else:
            continue
        if (isinstance(de, ast.Name) and de.id in sucio or PEDIDO.search(ast.unparse(de))) and isinstance(clave, ast.Constant) and isinstance(clave.value, str):
            res.add((clave.value, id(f)))
    return res or None


def solo_baja(raiz: Path, arboles: dict[Path, ast.AST], sql: list[str], pantallas: dict[Path, str], inf) -> None:
    codigo = "\n".join([*(ast.unparse(a) for a in arboles.values()), *sql])
    if not "".join(pantallas.values()).strip() or OPACO.search(codigo):
        return
    duena = {id(n): f for a in arboles.values() for f in ast.walk(a) if isinstance(f, Funcion) for n in ast.walk(f)}  # la de más adentro gana
    rutas = {id(r.funcion): r for r in rutas_de(arboles)}
    sin_mandar: dict[tuple[str, str], str] = {}
    baja: dict[tuple[str, str], tuple[Path, int]] = {}
    sube: set[tuple[str, str]] = set()
    sueltas: set[str] = set()  # tablas que se cambian sin que se vea qué columnas
    for p, arbol in arboles.items():
        ordenes = {id(c.args[0]): c for c in ast.walk(arbol) if isinstance(c, ast.Call) and c.args}
        for n in ast.walk(arbol):
            texto = _textos(n)
            for m in UPDATE.finditer(texto or ""):
                tabla, f, orden = m.group(1).lower(), duena.get(id(n)), ordenes.get(id(n))
                if "{" in m.group(2):
                    columnas = _columnas_al_vuelo(f, arboles)
                    if columnas is None:
                        sueltas.add(tabla)
                    else:
                        sube |= {(tabla, c) for c in columnas}
                    continue
                datos = orden.args[1].elts if orden and len(orden.args) > 1 and isinstance(orden.args[1], (ast.Tuple, ast.List)) else []
                for c in CAMBIA.finditer(m.group(2)):
                    columna, valor = c.group(1).lower(), c.group(2)
                    if TOPE.search(columna):
                        continue
                    if not (signo := re.search(rf"(?<![\w])(?:\w+\.)?{re.escape(columna)}\b\)?\s*([-+])", valor, re.IGNORECASE)):
                        # se escribe entera: se puede corregir, si alguna pantalla la manda (panadería m4316: la ruta la admitía y ningún formulario la pedía)
                        sitio = texto[:m.start(2) + c.start(2)].count("?")
                        pedido = _pedidos(datos[sitio], f, arboles, duena) if valor.strip() == "?" and sitio < len(datos) and not any(
                            isinstance(d, ast.Starred) for d in datos) else None
                        if pedido and all(nadie_la_manda(k, rutas.get(g), pantallas, codigo, arboles) for k, g in pedido):
                            sin_mandar[(tabla, columna)] = f.name
                        else:
                            sube.add((tabla, columna))
                        continue
                    sitio = texto[:m.start(2) + c.start(2) + signo.end()].count("?")
                    llegan = _signos(datos[sitio], f, arboles) if sitio < len(datos) and not any(isinstance(d, ast.Starred) for d in datos) else {"+"}
                    if any((s == "+") == (signo.group(1) == "+") for s in llegan):
                        sube.add((tabla, columna))
                    if any((s == "+") != (signo.group(1) == "+") for s in llegan):
                        baja.setdefault((tabla, columna), (p, n.lineno))
    modelos = modelos_de(arboles)
    for p, arbol in arboles.items():  # con un ORM: p.stock -= n
        for n in ast.walk(arbol):
            destino = n.target if isinstance(n, ast.AugAssign) else n.targets[0] if isinstance(n, ast.Assign) else None
            if not (isinstance(destino, ast.Attribute) and re.fullmatch(EXISTENCIAS, destino.attr, re.IGNORECASE)) or TOPE.search(destino.attr):
                continue
            resta = isinstance(n, ast.AugAssign) and isinstance(n.op, ast.Sub) or isinstance(n, ast.Assign) and any(
                isinstance(x, ast.BinOp) and isinstance(x.op, ast.Sub) and ast.unparse(x.left) == ast.unparse(destino) for x in ast.walk(n.value))
            con_ella = [m for m, campos in modelos.items() if destino.attr in campos]
            suyo = con_ella[0] if len(con_ella) == 1 else modelo_de(destino.value, duena.get(id(n)), modelos)
            if not (resta and not _negativo(n.value)):  # si no se sabe de qué es, puede ser de cualquiera (panadería m4317: el pan sube y la harina no)
                sube |= {(ORM + m, destino.attr) for m in ([suyo] if suyo in con_ella else con_ella)}
            elif suyo in con_ella:
                baja.setdefault((ORM + suyo, destino.attr), (p, n.lineno))
    tablas, faltan = "\n".join([*(t for a in arboles.values() for t in textos_de(a)), *sql]), []
    for (tabla, columna), (p, linea) in baja.items():
        if tabla.startswith(ORM):
            modelo = tabla.removeprefix(ORM)
            if (tabla, columna) not in sube and not DE_PASO.search(modelo):
                faltan.append(f"«{columna}» de «{modelo}» ({relativa(p, raiz)}:{linea})")
            continue
        crea = re.search(rf"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?[\"'`\[]?{re.escape(tabla)}[\"'`\]]?\s*\(", tablas, re.IGNORECASE)
        # una fila por entrada o por producto y local: se repone con otra fila
        if not crea or re.search(r"\b(?:producto|ingrediente|insumo|articulo|material)\w*_id\b", entre_parentesis(tablas, crea.end()), re.IGNORECASE):
            continue
        if (tabla, columna) in sube or tabla in sueltas or DE_PASO.search(tabla) or re.search(rf"\bREPLACE\s+INTO\s+{re.escape(tabla)}\b", codigo, re.IGNORECASE):
            continue
        admite = f"; {sin_mandar[(tabla, columna)]}() admite cambiarla, pero ninguna pantalla se la manda" if (tabla, columna) in sin_mandar else ""
        faltan.append(f"«{columna}» de «{tabla}» ({relativa(p, raiz)}:{linea}{admite})")
    if faltan:
        inf.errores.append("Se gasta y nadie puede reponerlo: " + "; ".join(faltan[:4]) + ". El programa descuenta esas existencias y en ninguna "
                           "pantalla se suman ni se corrigen: cuando lleguen a 0 no se podrá seguir trabajando. Añade a su pantalla la entrada de "
                           "mercancía (cuánto llega, que se suma a lo que hay, y con permiso para quien lleva el almacén) y pruébala: gasta, repón y vuelve a gastar")
