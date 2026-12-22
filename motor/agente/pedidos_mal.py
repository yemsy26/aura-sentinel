"""Pedidos y ventas que se guardan mal o dejan mal las existencias (panadería m4318).

Un encargo de -5 barras, una fecha que no existe, y un encargo cancelado que ya había descontado el género y no lo devuelve.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

from .proyecto import relativa
from .sin_pantalla import rutas_de

Funcion = (ast.FunctionDef, ast.AsyncFunctionDef)
CANTIDAD = re.compile(r"cantidad|\bcant\b|unidades|\bqty\b|quantity", re.IGNORECASE)
GUARDA = re.compile(r"INSERT\s+INTO|\.add(?:_all)?\(|\.save\(|objects\.create\(", re.IGNORECASE)
VALIDA_FECHA = re.compile(r"strptime|fromisoformat|\bparse\w*\(|\w*(?:valid|norm|comprueb|limpi|leer_fech|a_fecha|pars)\w*\(", re.IGNORECASE)
EXISTENCIAS = r"(?:stock\w*|existencias?\w*|inventario\w*|cantidad_(?:actual|disponible)|disponibles?)"
BAJA = re.compile(rf"\bSET\s+[^;]*?\b({EXISTENCIAS})\s*=\s*(?:MAX\(\s*0\s*,\s*)?(?:\w+\.)?\1\s*-|\.{EXISTENCIAS}\s*-=|\.({EXISTENCIAS})\s*=\s*[\w.\[\]]+\.\2\s*-", re.IGNORECASE)
SUBE = re.compile(rf"\b({EXISTENCIAS})\s*=\s*(?:\w+\.)?\1\s*\+|\.{EXISTENCIAS}\s*\+=|\.({EXISTENCIAS})\s*=\s*[\w.\[\]]+\.\2\s*\+|devolver\w*\(|reponer\w*\(|restaurar\w*\(", re.IGNORECASE)
TABLA = r"(\w*(?:pedido|encargo|venta|orden|order|sale)\w*)"
PONE_ESTADO = re.compile(rf"\bUPDATE\s+{TABLA}\s+SET\s+[^;]*?\b(?:estado|status)\s*=\s*\\?['\"]([\w ]+)\\?['\"]", re.IGNORECASE)
ESTADO_ORM = re.compile(r"\b(\w*(?:pedido|encargo|venta|orden|order|sale)\w*|p|v|e|o)\.(?:estado|status)\s*=\s*['\"]([\w ]+)['\"]", re.IGNORECASE)
CANCELADO = re.compile(r"cancel|anulad|void", re.IGNORECASE)
CERRADO = re.compile(r"entregad|complet|deliver|finaliz", re.IGNORECASE)


def _textos(f: ast.AST, funciones: dict[str, ast.AST]) -> str:
    """El código de la función y el de las de casa a las que llama."""
    texto, vistas = ast.unparse(f), {getattr(f, "name", "")}
    for _ in range(3):
        for nombre in set(re.findall(r"\b(\w+)\(", texto)) & set(funciones) - vistas:
            vistas.add(nombre)
            texto += "\n" + ast.unparse(funciones[nombre])
    return texto


def _comparada(nombre: str, f: ast.AST) -> bool:
    """La cantidad se mira contra 0 (o 1) en algún sitio de la función."""
    for n in ast.walk(f):
        if (isinstance(n, ast.Compare) and (re.search(rf"\b{re.escape(nombre)}\b", t := ast.unparse(n)) or CANTIDAD.search(t))
                and re.search(r"(?:<|>|<=|>=)\s*(?:0|1|0\.\d+)\b|\b(?:0|1)\s*(?:<|>)|isdigit", t)):
            return True
        if isinstance(n, ast.Call) and getattr(n.func, "id", "") in ("max", "abs") and re.search(rf"\b{re.escape(nombre)}\b|cantidad", ast.unparse(n)):
            return True
    return False


def _cantidad_sin_mirar(raiz: Path, arboles: dict[Path, ast.AST], funciones: dict[str, ast.AST], esquema: str, inf) -> None:
    if re.search(r"CHECK\s*\(\s*\w*cantidad\w*\s*>|CheckConstraint\([^)]*cantidad", esquema, re.IGNORECASE):
        return
    rutas = {id(r.funcion) for r in rutas_de(arboles)}
    for p, a in arboles.items():
        for f in (x for x in ast.walk(a) if id(x) in rutas):
            if not GUARDA.search(texto := _textos(f, funciones)):
                continue
            for n in ast.walk(f):
                if not (isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name)):
                    continue
                v = ast.unparse(n.value)
                if not re.match(r"(?:int|float|Decimal)\(", v) or not re.search(r"(?:\.get\(|\[)['\"]\w*(?:cantidad|unidades|qty|quantity)\w*['\"]", v, re.IGNORECASE):
                    continue
                nombre = n.targets[0].id
                if not re.search(rf"\*\s*{nombre}\b|\b{nombre}\s*\*", texto) or _comparada(nombre, f) or re.search(r"CHECK\s*\(\s*\w*cantidad", texto):
                    continue
                inf.errores.append(f"{relativa(p, raiz)}:{n.lineno} — {f.name}() acepta cantidades de 0 o negativas: «{v[:70]}» se multiplica por el precio y se guarda sin comprobar "
                                   "que sea mayor que 0, así que un pedido de -5 unidades queda con total negativo. La pantalla puede tener min=1, pero el servidor también tiene que "
                                   "mirarlo: si la cantidad es menor que 1, no guardes nada y dilo con un mensaje claro; pruébalo con -5 y con 0")
                return


CLAVE_CANTIDAD = re.compile(r"\[['\"]\w*(?:cantidad|unidades|qty|quantity)\w*['\"]\]|\.(?:get|getlist)\(['\"]\w*(?:cantidad|unidades|qty|quantity)\w*['\"]", re.IGNORECASE)
CANT_AMPLIA = re.compile(r"cantidad|\bcant\w*|unidades|\bqty\w*|quantity", re.IGNORECASE)
A_CERO = re.compile(r"(?:<|>|<=|>=)\s*(?:0|1|0\.\d+)\b|\b(?:0|1)\s*(?:<|>)")
VALIDADOR = re.compile(r"NumberRange\(|PositiveInt|PositiveFloat|conint\(|confloat\(|\bgt=0\b|\bge=1\b|min_value=1\b", re.IGNORECASE)


def _destino(d: ast.AST) -> set[str]:
    """Los nombres que recibe una asignación: en `d[clave] = …` es `d`, no `clave`."""
    if isinstance(d, (ast.Subscript, ast.Attribute, ast.Starred)):
        return _destino(d.value)
    if isinstance(d, (ast.Tuple, ast.List)):
        return {x for e in d.elts for x in _destino(e)}
    return {d.id} if isinstance(d, ast.Name) else set()


def de_la_peticion(f: ast.AST, semilla: set[str] = frozenset()) -> set[str]:
    """Los nombres que guardan algo que llega de la petición (y lo que se saca de ellos)."""
    sucias: set[str] = set(semilla)
    for _ in range(4):
        for n in ast.walk(f):
            pares = [(n.targets, n.value)] if isinstance(n, ast.Assign) else [([n.target], n.iter)] if isinstance(n, (ast.For, ast.comprehension)) else []
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in ("append", "extend", "insert", "add") and n.args:
                pares = [([n.func.value], n.args[-1])]  # lista.append(algo de la petición)
            for destinos, valor in pares:
                if re.search(r"\.execute\(|fetch\w*\(|\.query\b|\.filter\w*\(|\.scalars?\(|\bselect\(", t := ast.unparse(valor)):
                    continue  # lo que sale de la base ya no es lo que escribió el cliente
                if re.search(r"\brequest\.|get_json", t) or {x.id for x in ast.walk(valor) if isinstance(x, ast.Name)} & sucias:
                    sucias |= {x for d in destinos for x in _destino(d)}
    return sucias


def _cantidad_pedida(n: ast.AST, sucias: set[str]) -> bool:
    """`x["cantidad"]` o `x.get("cantidad")` sobre algo que llega de la petición."""
    if isinstance(n, ast.Subscript):
        base, clave = n.value, n.slice
    elif isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "get" and n.args:
        base, clave = n.func.value, n.args[0]
    else:
        return False
    return (isinstance(clave, ast.Constant) and isinstance(clave.value, str) and bool(CANTIDAD.search(clave.value))
            and ("request." in ast.unparse(base) or bool({x.id for x in ast.walk(base) if isinstance(x, ast.Name)} & sucias)))


def _baja_sin_mirar(raiz: Path, arboles: dict[Path, ast.AST], funciones: dict[str, ast.AST], esquema: str, inf) -> None:
    """La venta descuenta existencias con la cantidad tal como llega de la petición: -5, 0 y «abc» pasan (m4320)."""
    if re.search(r"CHECK\s*\(\s*\w*cantidad\w*\s*>", esquema, re.IGNORECASE) or any(VALIDADOR.search(ast.unparse(a)) for a in arboles.values()):
        return
    rutas = {id(r.funcion) for r in rutas_de(arboles)}
    for p, a in arboles.items():
        for f in (x for x in ast.walk(a) if id(x) in rutas):
            if not re.search(r"\brequest\.|get_json", ast.unparse(f)) or f"{f.name}() acepta cantidades" in " ".join(inf.errores):
                continue
            sucias = de_la_peticion(f)
            if not (pedidas := [x for x in ast.walk(f) if _cantidad_pedida(x, sucias)]):
                continue
            if not BAJA.search(texto := _textos(f, funciones)) or _comparada("cantidad", ast.parse(texto)):
                continue
            n = min(pedidas, key=lambda x: x.lineno)
            numero = re.search(r"(?:int|float|Decimal)\([^)]*(?:cantidad|unidades|qty|quantity)", texto, re.IGNORECASE)
            inf.errores.append(f"{relativa(p, raiz)}:{n.lineno} — {f.name}() descuenta existencias con la cantidad tal como llega («{ast.unparse(n)[:60]}»): "
                               f"no se mira que sea mayor que 0, así que una venta de -5 suma género y una de 0 queda guardada"
                               f"{'' if numero else ', y «abc» da error 500 porque ni se convierte a número'}. La pantalla puede tener min=1, pero el servidor "
                               "también tiene que mirarlo: convierte la cantidad a número y, si no es mayor que 0, no guardes nada y dilo con un mensaje claro; "
                               "pruébalo con -5, con 0 y con abc")
            return


def _fecha_sin_mirar(raiz: Path, arboles: dict[Path, ast.AST], funciones: dict[str, ast.AST], inf) -> None:
    for p, a in arboles.items():
        for f in (x for x in ast.walk(a) if isinstance(x, Funcion)):
            for n in ast.walk(f):
                if not (isinstance(n, ast.Compare) and len(n.ops) == 1 and isinstance(n.ops[0], (ast.Lt, ast.Gt, ast.LtE, ast.GtE)) and isinstance(n.left, ast.Name)):
                    continue
                nombre = n.left.id
                if "fecha" not in nombre.lower() or not re.search(r"hoy|today|now", ast.unparse(n.comparators[0]), re.IGNORECASE):
                    continue
                texto = _textos(f, funciones)
                llega = re.search(rf"\b{nombre} = [^\n]*(?:form|json|data|datos)\b[^\n]*['\"]\w*fecha\w*['\"]", texto)
                if not llega or VALIDA_FECHA.search("\n".join(x for x in texto.splitlines() if nombre in x)) or not GUARDA.search(texto):
                    continue
                inf.avisos.append(f"{relativa(p, raiz)}:{n.lineno} — {f.name}() compara la fecha como si fuera un texto: «2026-99-99» o «zzz» pasan el «{ast.unparse(n)}» y se guardan. "
                                  "Conviértela primero con date.fromisoformat() dentro de un try y, si no es una fecha, dilo sin guardar nada")
                return


def _lo_acepta(g: ast.AST, estado: str) -> bool:
    """La cancelación deja pasar un pedido que está en ese estado."""
    admitidos, negados, hay = set(), set(), False
    for n in ast.walk(g):
        if isinstance(n, ast.Compare) and re.search(r"estado|status", ast.unparse(n), re.IGNORECASE):
            dichos = {c.value.lower() for c in ast.walk(n) if isinstance(c, ast.Constant) and isinstance(c.value, str)} - {"estado", "status"}
            if isinstance(n.ops[0], (ast.NotIn, ast.NotEq)):
                admitidos, hay = admitidos | dichos, True
            else:
                negados |= dichos
        if isinstance(n, ast.Constant) and isinstance(n.value, str) and (m := re.search(r"\bWHERE\b.*\b(?:estado|status)\s*(?:=|IN)\s*(.*)", n.value, re.IGNORECASE | re.DOTALL)
                ) and (dichos := set(re.findall(r"'([\w ]+)'", m.group(1).lower()))):
            admitidos, hay = admitidos | dichos, True
    return estado.lower() in admitidos if hay else estado.lower() not in negados


def _cancelar_sin_devolver(raiz: Path, arboles: dict[Path, ast.AST], funciones: dict[str, ast.AST], esquema: str, inf) -> None:
    if re.search(r"CREATE\s+TRIGGER", esquema, re.IGNORECASE):
        return
    todas = [(p, f, ast.unparse(f), _textos(f, funciones)) for p, a in arboles.items() for f in ast.walk(a) if isinstance(f, Funcion)]
    descuentan = []
    for _, f, suyo, texto in todas:
        if BAJA.search(texto):
            for t, e in [*PONE_ESTADO.findall(suyo), *ESTADO_ORM.findall(suyo)]:
                if not CANCELADO.search(e) and not CERRADO.search(e):
                    descuentan.append((f.name, t.lower(), e))
    for p, g, suyo, texto in todas:
        for t, e in [*PONE_ESTADO.findall(suyo), *ESTADO_ORM.findall(suyo)]:
            if not CANCELADO.search(e) or SUBE.search(texto) or BAJA.search(texto):
                continue
            for quien, tabla, estado in descuentan:
                if quien != g.name and (tabla == t.lower()) and _lo_acepta(g, estado):
                    inf.errores.append(f"{relativa(p, raiz)}:{g.lineno} — Cancelar no devuelve las existencias: {quien}() descuenta los productos al dejarlo «{estado}», y {g.name}() "
                                       f"deja cancelar uno «{estado}» sin sumarlos otra vez, así que lo cancelado desaparece del almacén. Al cancelar, si ya se había descontado, "
                                       "vuelve a sumar cada línea en la misma transacción y una sola vez; pruébalo: confirmar, cancelar, y las existencias quedan como al principio")
                    return
    _cancelar_tras_crear(raiz, todas, inf)


CREA = re.compile(rf"\bINSERT\s+(?:OR\s+\w+\s+)?INTO\s+{TABLA}\b", re.IGNORECASE)
PONE_ESTADO_DADO = re.compile(rf"\bUPDATE\s+{TABLA}\s+SET\s+[^;]*?\b(?:estado|status)\s*=\s*(?:\?|%s|:\w+)", re.IGNORECASE)


def _cancelar_tras_crear(raiz: Path, todas: list, inf) -> None:
    """m4319: el pedido descuenta el pan al crearse y «cambiar estado» acepta «cancelado» (un valor más de la lista) con
    UPDATE ... SET estado = ?, sin devolver nada: lo cancelado desaparece del almacén."""
    crean = {}
    for _, f, suyo, texto in todas:
        if BAJA.search(texto):
            for t in CREA.findall(suyo):
                crean.setdefault(t.lower(), f.name)
    for p, g, suyo, texto in todas:
        if g.name in crean.values() or SUBE.search(texto) or BAJA.search(texto):
            continue
        cancela = next((n.value for n in ast.walk(g) if isinstance(n, ast.Constant) and isinstance(n.value, str)
                        and re.fullmatch(r"\w+", n.value) and CANCELADO.search(n.value)), None)
        tabla = next((t.lower() for t in PONE_ESTADO_DADO.findall(suyo) if t.lower() in crean), None)
        aparte = any(isinstance(n, ast.If) and cancela and cancela in ast.unparse(n.test) for n in ast.walk(g))
        if cancela and tabla and not aparte:
            inf.errores.append(f"{relativa(p, raiz)}:{g.lineno} — Cancelar no devuelve las existencias: {crean[tabla]}() descuenta los productos al crear "
                               f"el registro en {tabla}, y {g.name}() deja ponerlo «{cancela}» sin sumarlos otra vez, así que lo cancelado desaparece del almacén. "
                               "Al pasar a cancelado (y solo si antes no lo estaba), vuelve a sumar cada línea en la misma transacción; pruébalo: crear, cancelar, "
                               "y las existencias quedan como al principio")
            return


ESTADO_LIBRE = re.compile(r"\bSET\s+(?:[^;]*?,\s*)?(?:estado|status)\s*=\s*(?:\?|%s|:\w+)", re.IGNORECASE)
VENTA_NUEVA = re.compile(r"INSERT\s+INTO\s+[\"'`]?venta|\bVenta\(|\bSale\(", re.IGNORECASE)


def _sucio(e: ast.AST, sucias: set[str]) -> bool:
    return bool(re.search(r"\brequest\.|get_json", ast.unparse(e)) or {x.id for x in ast.walk(e) if isinstance(x, ast.Name)} & sucias)


def _estado_actual(test: ast.AST, sucias: set[str]) -> bool:
    """La condición mira el estado que ya tiene el pedido (no el que llega)."""
    for n in ast.walk(test):
        base = (n.value if isinstance(n, ast.Subscript) and isinstance(n.slice, ast.Constant) and n.slice.value in ("estado", "status")
                else n.value if isinstance(n, ast.Attribute) and n.attr in ("estado", "status") else None)
        if base is not None and not _sucio(base, sucias):
            return True
    return False


def _entregar_dos_veces(raiz: Path, arboles: dict[Path, ast.AST], funciones: dict[str, ast.AST], inf) -> None:
    """m4320: «cambiar estado» acepta cualquier estado y al pasar a «entregado» registra la venta: entregado → listo →
    entregado la cuenta dos veces, y un pedido cancelado se puede entregar."""
    for p, a in arboles.items():
        for f in (x for x in ast.walk(a) if isinstance(x, Funcion)):
            if not re.search(r"\brequest\.|get_json", ast.unparse(f)):
                continue
            sucias, sitio = de_la_peticion(f), None
            for n in ast.walk(f):
                if (isinstance(n, ast.Call) and len(n.args) > 1 and isinstance(n.args[0], ast.Constant) and isinstance(n.args[0].value, str)
                        and (m := ESTADO_LIBRE.search(n.args[0].value)) and isinstance(n.args[1], (ast.Tuple, ast.List))):
                    i = len(re.findall(r"\?|%s|:\w+", n.args[0].value[:m.end()])) - 1
                    if 0 <= i < len(n.args[1].elts) and _sucio(n.args[1].elts[i], sucias):
                        sitio = n
                elif isinstance(n, ast.Assign) and any(isinstance(d, ast.Attribute) and d.attr in ("estado", "status") for d in n.targets) and _sucio(n.value, sucias):
                    sitio = n
            if not sitio:
                continue
            entrega = [n for n in ast.walk(f) if isinstance(n, ast.If) and any(
                isinstance(c, ast.Compare) and any(isinstance(x, ast.Constant) and isinstance(x.value, str) and re.match(r"entregad|deliver", x.value, re.IGNORECASE) for x in [c.left, *c.comparators])
                and _sucio(c, sucias) for c in ast.walk(n.test))]
            efecto = [n for n in entrega if VENTA_NUEVA.search(t := "\n".join([ast.unparse(x) for x in n.body] + [ast.unparse(funciones[k]) for k in
                      set(re.findall(r"\b(\w+)\(", "\n".join(ast.unparse(x) for x in n.body))) & set(funciones)])) or BAJA.search(t)]
            if not efecto:
                continue
            if any(isinstance(n, ast.If) and _estado_actual(n.test, sucias) and any(isinstance(x, (ast.Return, ast.Raise)) or (isinstance(x, ast.Call) and getattr(x.func, "id", "") == "abort") for b in n.body for x in ast.walk(b))
                   for n in ast.walk(f)) or any(isinstance(c, ast.Constant) and isinstance(c.value, str) and re.search(r"\bWHERE\b[^;]*\b(?:estado|status)\b", c.value, re.IGNORECASE) for c in ast.walk(f)):
                continue  # se mira el estado que ya tiene antes de cambiarlo
            inf.errores.append(f"{relativa(p, raiz)}:{sitio.lineno} — {f.name}() pone al pedido el estado que llegue en la petición y, al pasar a "
                               "«entregado», registra la venta o baja las existencias; pero no impide salir de «entregado» ni de «cancelado»: se puede "
                               "volver a «listo» y entregarlo otra vez (la venta se cuenta dos veces) o entregar un pedido cancelado. Antes de cambiar nada, "
                               "mira el estado que ya tiene: si está entregado o cancelado, no lo cambies y dilo con un mensaje claro; pruébalo entregando un "
                               "pedido, volviéndolo a «listo» y entregándolo otra vez, y entregando uno cancelado")


ESTADO_CLAVE = re.compile(r"['\"](?:estado|status)['\"]", re.IGNORECASE)
TABLA_PEDIDO = re.compile(r"pedido|encargo|orden|order|venta|sale", re.IGNORECASE)
BAJA_LLAMADA = re.compile(r"\bajustar\w*\(\s*-|\b(?:descontar|restar|bajar|quitar)\w*\(", re.IGNORECASE)
SUBE_LLAMADA = re.compile(r"\bajustar\w*\(\s*[^-\s)]|\b(?:sumar|devolver|reponer|restaurar|aumentar)\w*\(", re.IGNORECASE)


def _guarda_estado(f: ast.AST, homonimas: dict[str, list[ast.AST]], sucias: set[str]):
    """(nodo, función de casa o None) donde la ruta guarda tal cual el estado que llega en la petición:
    UPDATE ... SET estado = ?, `x.estado = nuevo` o `pedido.cambiar_estado(nuevo)` (m4323)."""
    nuevo = {t.id for n in ast.walk(f) if isinstance(n, ast.Assign) and ESTADO_CLAVE.search(v := ast.unparse(n.value))
             and (re.search(r"\brequest\.|get_json", v) or {x.id for x in ast.walk(n.value) if isinstance(x, ast.Name)} & sucias)
             for t in n.targets if isinstance(t, ast.Name)}
    if not nuevo:
        return None
    for n in ast.walk(f):
        if (isinstance(n, ast.Assign) and any(isinstance(d, ast.Attribute) and d.attr in ("estado", "status") for d in n.targets)
                and {x.id for x in ast.walk(n.value) if isinstance(x, ast.Name)} & nuevo):
            return n, None
        if not isinstance(n, ast.Call) or not any(isinstance(x, ast.Name) and x.id in nuevo for a in [*n.args, *(k.value for k in n.keywords)] for x in ast.walk(a)):
            continue
        if n.args and isinstance(n.args[0], ast.Constant) and isinstance(n.args[0].value, str) and ESTADO_LIBRE.search(n.args[0].value):
            return n, None
        for g in homonimas.get(getattr(n.func, "attr", getattr(n.func, "id", "")), []):
            if g is not f and (ESTADO_LIBRE.search(c := ast.unparse(g)) or re.search(r"\.(?:estado|status)\s*=", c)):
                return n, g  # la ruta y el método del modelo pueden llamarse igual
    return None


def _frena_estado(g: ast.AST, sucias: set[str]) -> bool:
    """Algún `if` mira el estado que ya tiene el pedido y rechaza (o solo deja pasar lo permitido)."""
    return any(isinstance(n, ast.If) and _estado_actual(n.test, sucias) and any(
        isinstance(x, (ast.Return, ast.Raise)) or (isinstance(x, ast.Call) and getattr(x.func, "id", getattr(x.func, "attr", "")) == "abort")
        for x in ast.walk(n)) for n in ast.walk(g))


def _estados_abiertos(raiz: Path, arboles: dict[Path, ast.AST], funciones: dict[str, ast.AST], esquema: str, inf) -> None:
    """m4323: «cambiar estado» guarda el estado que llegue (con tal de que esté en la lista) sin mirar el que ya tiene:
    entregado → cancelado → entregado → pendiente. Si el pedido descuenta el género al crearse, cancelarlo tampoco lo devuelve."""
    rutas = {id(r.funcion) for r in rutas_de(arboles)}
    homonimas: dict[str, list[ast.AST]] = {}
    for a in arboles.values():
        for x in ast.walk(a):
            if isinstance(x, Funcion):
                homonimas.setdefault(x.name, []).append(x)
    for p, a in arboles.items():
        for f in (x for x in ast.walk(a) if id(x) in rutas):
            if not re.search(r"\brequest\.|get_json", ast.unparse(f)) or f"{f.name}() pone al pedido el estado" in " ".join(inf.errores):
                continue
            sucias = de_la_peticion(f)
            if not (sitio := _guarda_estado(f, homonimas, sucias)):
                continue
            nodo, g = sitio
            propio = ast.unparse(f)
            texto = propio + ("\n" + ast.unparse(g) if g is not None else "")
            textos = ({c.value.lower() for c in ast.walk(f) if isinstance(c, ast.Constant) and isinstance(c.value, str)} | {esquema.lower()}
                      | {c.value.lower() for s in getattr(a, "body", []) if isinstance(s, ast.Assign)
                         for c in ast.walk(s.value) if isinstance(c, ast.Constant) and isinstance(c.value, str)})
            if not TABLA_PEDIDO.search(texto) or not any(CANCELADO.search(s) for s in textos) or not any(CERRADO.search(s) for s in textos):
                continue
            if _frena_estado(f, sucias) or re.search(r"\bWHERE\b[^;]*\b(?:estado|status)\b", texto, re.IGNORECASE):
                continue
            if g is not None and _frena_estado(g, {x.arg for x in g.args.args if x.arg not in ("self", "cls")}):
                continue
            inf.errores.append(f"{relativa(p, raiz)}:{nodo.lineno} — {f.name}() guarda el estado que llega en la petición sin mirar el que ya tiene (solo comprueba que "
                               "esté en la lista): un pedido entregado o cancelado se puede reabrir, volver a «pendiente» o entregar otra vez, y las cuentas del día "
                               "(ventas entregadas, existencias) cambian con cada vuelta. Define qué saltos se permiten (pendiente → en producción → listo → entregado, "
                               "y cancelar solo antes de entregar), y si el estado actual es entregado o cancelado no lo cambies y dilo con un mensaje claro; pruébalo "
                               "entregando un pedido, cancelándolo, entregándolo otra vez y volviéndolo a «pendiente»")
            if "Cancelar no devuelve las existencias" in " ".join(inf.errores) or SUBE.search(texto) or SUBE_LLAMADA.search(texto) or BAJA.search(texto):
                return
            crea = next((h for h in (x for b in arboles.values() for x in ast.walk(b) if id(x) in rutas and x is not f)
                         if (BAJA.search(t := _textos(h, funciones)) or BAJA_LLAMADA.search(t)) and re.search(r"INSERT\s+INTO\s+\w*(?:pedido|encargo|orden|order)|\.add_item\(|\bPedido\(", t, re.IGNORECASE)), None)
            if crea is not None:
                inf.errores.append(f"{relativa(p, raiz)}:{f.lineno} — Cancelar no devuelve las existencias: {crea.name}() descuenta los productos al crear el pedido y {f.name}() "
                                   "deja ponerlo «cancelado» sin sumarlos otra vez, así que lo cancelado desaparece del almacén. Al pasar a cancelado (y solo si antes no lo estaba), "
                                   "vuelve a sumar cada línea en la misma transacción; pruébalo: crear, cancelar, y las existencias quedan como al principio")
            return


PEDIDO_NUEVO = re.compile(r"\bINSERT\s+(?:OR\s+\w+\s+)?INTO\s+[\"'`]?\w*(?:pedido|encargo|orden|order)|\.add_item\(|\bPedido\(|\bEncargo\(|\bOrden\(", re.IGNORECASE)
TOPE = re.compile(r"\bMAX\w*|\bmax(?:imo|_\w+)|l[ií]mite|\blimit\b|stock|existencia|disponible|\ble=|NumberRange\(|\bmin\(", re.IGNORECASE)
TELEFONO_PEDIDO = re.compile(r"tel[eé]fono|\bphone\b|celular|m[oó]vil|whatsapp|\btel\b", re.IGNORECASE)
MIRA_TELEFONO = re.compile(r"isdigit|isnumeric|fullmatch|\bre\.(?:match|search|sub|compile)|phonenumbers|Regexp\(|\blen\(|valid|norm|limpi|clean|comprueb|check", re.IGNORECASE)


def _mira_cero(f: ast.AST) -> bool:
    """Alguna comparación de una cantidad (cantidad, cant_f, qty…) contra 0 o 1."""
    return any(isinstance(n, ast.Compare) and CANT_AMPLIA.search(t := ast.unparse(n)) and A_CERO.search(t) for n in ast.walk(f))


def _tiene_tope(f: ast.AST, texto: str) -> bool:
    """¿Algún sitio compara la cantidad con algo mayor que 1 (un máximo, el stock) o la acota?"""
    if TOPE.search(texto):
        return True
    for n in ast.walk(f):
        if isinstance(n, ast.Compare):
            for op, izq, der in zip(n.ops, [n.left, *n.comparators], n.comparators):
                cantidad, otro = (izq, der) if isinstance(op, (ast.Gt, ast.GtE)) else (der, izq) if isinstance(op, (ast.Lt, ast.LtE)) else (None, None)
                if cantidad is not None and CANT_AMPLIA.search(ast.unparse(cantidad)) and not (isinstance(otro, ast.Constant) and isinstance(otro.value, (int, float)) and otro.value <= 1):
                    return True
    return False


def _telefono_sin_mirar(f: ast.AST, nombre: str, funciones: dict[str, ast.AST]) -> bool:
    """El teléfono llega y se guarda sin pasar por ninguna comprobación (ni aquí ni en una función de casa que lo reciba)."""
    for n in ast.walk(f):
        if isinstance(n, ast.Compare) and re.search(rf"\b{re.escape(nombre)}\b", ast.unparse(n)):
            return False
        if isinstance(n, ast.Call) and re.search(rf"\b{re.escape(nombre)}\b", ast.unparse(n)):
            llamada = getattr(n.func, "attr", getattr(n.func, "id", ""))
            if llamada in ("len", "isdigit", "isnumeric", "fullmatch", "match", "search", "sub") or re.search(r"valid|norm|limpi|clean|comprueb|check", llamada, re.IGNORECASE):
                return False
            if (g := funciones.get(llamada)) is not None and g is not f and MIRA_TELEFONO.search(ast.unparse(g)):
                return False
    return True


def _pedido_y_telefono(raiz: Path, arboles: dict[Path, ast.AST], funciones: dict[str, ast.AST], inf) -> None:
    """Un pedido sin máximo en la cantidad (99999 pasa) y un teléfono guardado tal cual llega («abc» pasa) (m4323)."""
    rutas = {id(r.funcion) for r in rutas_de(arboles)}
    dicho_tope = dicho_tel = False
    for p, a in arboles.items():
        for f in (x for x in ast.walk(a) if id(x) in rutas):
            fuente = ast.unparse(f)
            if not re.search(r"\brequest\.|get_json", fuente) or not PEDIDO_NUEVO.search(texto := _textos(f, funciones)):
                continue
            if not dicho_tope and CLAVE_CANTIDAD.search(fuente) and _mira_cero(f) and not _tiene_tope(f, texto):
                dicho_tope = True
                inf.errores.append(f"{relativa(p, raiz)}:{f.lineno} — {f.name}() acepta cualquier cantidad grande en el pedido: comprueba que sea mayor que 0 pero no pone máximo "
                                   "ni mira las existencias, así que 99999 (o 1e308) pasa y deja un encargo imposible de preparar. Pon un máximo razonable (por ejemplo 1000 unidades por línea) "
                                   "y responde con un mensaje claro si se pasa; pruébalo con 99999")
            sucias = de_la_peticion(f)
            nombres = {n.targets[0].id for n in ast.walk(f) if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name)
                       and re.search(r"\brequest\.", v := ast.unparse(n.value)) and TELEFONO_PEDIDO.search(v)} & sucias
            if not dicho_tel and any(GUARDA.search(texto) and _telefono_sin_mirar(f, nombre, funciones) for nombre in nombres):
                dicho_tel = True
                inf.errores.append(f"{relativa(p, raiz)}:{f.lineno} — {f.name}() guarda el teléfono del pedido tal como llega, sin comprobarlo: «abc» o «((((» quedan guardados. "
                                   "La pantalla puede tener un patrón, pero el servidor también tiene que mirarlo: quita lo que no sea cifra y exige al menos 7 cifras (o deja el campo vacío si es opcional); "
                                   "pruébalo con «abc»")


def pedidos_mal(raiz: Path, arboles: dict[Path, ast.AST], sql: list[str], inf) -> None:
    funciones = {f.name: f for a in arboles.values() for f in ast.walk(a) if isinstance(f, Funcion)}
    esquema = "\n".join([*(n.value for a in arboles.values() for n in ast.walk(a) if isinstance(n, ast.Constant) and isinstance(n.value, str) and "CREATE" in n.value.upper()),
                         *(ast.unparse(n) for a in arboles.values() for n in ast.walk(a) if isinstance(n, ast.Call) and getattr(n.func, "attr", getattr(n.func, "id", "")) == "CheckConstraint"), *sql])
    _cantidad_sin_mirar(raiz, arboles, funciones, esquema, inf)
    _baja_sin_mirar(raiz, arboles, funciones, esquema, inf)
    _fecha_sin_mirar(raiz, arboles, funciones, inf)
    _cancelar_sin_devolver(raiz, arboles, funciones, esquema, inf)
    _entregar_dos_veces(raiz, arboles, funciones, inf)
    _estados_abiertos(raiz, arboles, funciones, esquema, inf)
    _pedido_y_telefono(raiz, arboles, funciones, inf)
