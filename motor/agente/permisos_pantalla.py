"""La pantalla y la ruta no dicen lo mismo de un rol: le enseña algo que la ruta le niega, o no le enseña lo que le deja."""
from __future__ import annotations

import ast
import re
from pathlib import Path

from .cuenta_sin_local import CUENTA, ROL
from .pedido_web import entre_parentesis, textos_de
from .proyecto import relativa
from .sin_pantalla import Ruta, rutas_de, sale_en

ETIQUETA = re.compile(r"\{%-?\s*(if|elif|else|endif|for|endfor)\b(.*?)-?%\}", re.DOTALL)
COMPARA = re.compile(r"""^\(*\s*([\w.]+?)(?:\.|\[\s*["']|\.get\(\s*["'])?(\w+)?["']?\s*[\])]?(?:\s*\|\s*lower)?\s*(==|!=|not\s+in|in)\s*(["'\[(].*)$""", re.DOTALL)
CALCULADO = re.compile(r"puede|permi|admin|\bes_|\bis_(?!authenticated)|\bcan_|autoriz", re.IGNORECASE)
SIN_ENTRAR = re.compile(r"^\s*not\s+[\w.]*(?:user|usuario|is_authenticated)[\w.]*(?:\(.*\))?\s*$", re.IGNORECASE)
NIEGA = re.compile(r"\b403\b|permis|autoriz|acceso|forbidden|not allowed|solo (?:el|la|los) ", re.IGNORECASE)
ENLACE = re.compile(r"""<a\b[^>]*?\bhref\s*=\s*(?:"([^"]*)"|'([^']*)')[^>]*>""", re.IGNORECASE)
FORMULARIO = re.compile(r"""<form\b([^>]*)>""", re.IGNORECASE)
LLAMADA = re.compile(r"\b(?:\w*fetch\w*|api\w*|axios(?:\.\w+)?)\(\s*(?=[\"'`])", re.IGNORECASE)
METODO = re.compile(r"""\bmethod\s*[:=]\s*["'](\w+)["']""", re.IGNORECASE)
FUNCION_JS = re.compile(r"\bfunction\s+(\w+)\s*\(|\b(?:const|let|var)\s+(\w+)\s*=\s*(?:async\s*)?(?:function\b|\([^()]*\)\s*=>)")
PIEZAS = re.compile(r"""'([^']*)'|"([^"]*)"|`([^`]*)`|([^'"`+]+)""")
URL_FOR = re.compile(r"""\{\{\s*url_for\(\s*["']([\w.]+)["']""")
ROL_EN_JS = re.compile(r"""<script\b(?:(?!</script>).)*?\{\{[^}]*\brole?\b[^}]*\}\}|\bdata-(?:\w+-)?role?\b|\brole?\s*={2,3}\s*["']""", re.IGNORECASE | re.DOTALL)
OPCIONES_DE_ROL = re.compile(r"""<select\b[^>]*\b(?:name|id)\s*=\s*["'][\w-]*\brole?["'][^>]*>(.*?)</select>""", re.IGNORECASE | re.DOTALL)
VALOR = re.compile(r"""<option\b[^>]*\bvalue\s*=\s*["']([^"'{]+)["']""", re.IGNORECASE)

Tramos = list[tuple[int, "set[str] | None", bool]]  # (dónde empieza, quién lo ve o None si no se sabe, si lo dice un {% if … rol %})


def _constantes(n: ast.AST) -> set[str]:
    elementos = n.elts if isinstance(n, (ast.Tuple, ast.List, ast.Set)) else [n]
    res = {x.value for x in elementos if isinstance(x, ast.Constant) and isinstance(x.value, str)}
    return res if len(res) == len(elementos) else set()


def _rechaza(cuerpo: list[ast.stmt]) -> bool:
    final = cuerpo[-1]
    return isinstance(final, (ast.Return, ast.Raise)) or isinstance(final, ast.Expr) and ast.unparse(final.value).startswith("abort(")


def _lo_que_pide(f: ast.AST, pasados: set[str]) -> tuple[bool, set[str]] | None:
    """De `if rol not in roles: return 403`: (si los roles se le pasan al decorador, los que nombra él mismo)."""
    for n in ast.walk(f):
        if not isinstance(n, ast.If) or not _rechaza(n.body):
            continue
        por_parametro, fijos, vale = False, set(), False
        for c in ast.walk(n.test):
            if not (isinstance(c, ast.Compare) and len(c.ops) == 1 and isinstance(c.ops[0], (ast.NotIn, ast.NotEq)) and ROL.search(ast.unparse(c.left))):
                continue
            derecha = c.comparators[0]
            if isinstance(derecha, ast.Name) and derecha.id in pasados:
                por_parametro = vale = True
            elif suyos := _constantes(derecha):
                fijos, vale = fijos | suyos, True
            else:
                return None
        if vale:
            return por_parametro, fijos
    return None


def _guardas(arboles: dict[Path, ast.AST]) -> dict[str, tuple[bool, set[str]]]:
    """Los decoradores que dejan pasar solo a unos roles, también los que se apoyan en otro (`return rol_required("dueno")(view)`)."""
    funciones = [f for a in arboles.values() for f in ast.walk(a) if isinstance(f, ast.FunctionDef) and (f.args.vararg or f.args.args)]
    res: dict[str, tuple[bool, set[str]]] = {}
    for _ in range(3):
        for f in funciones:
            if f.name in res or re.search(r"es_admin|is_admin|superus", ast.unparse(f)):
                continue
            pasados = {a.arg for a in (*f.args.args, *([f.args.vararg] if f.args.vararg else []))}
            apoyo = next((c for n in ast.walk(f) if isinstance(n, ast.Return) and n.value for c in ast.walk(n.value)
                          if isinstance(c, ast.Call) and isinstance(c.func, ast.Name) and c.func.id in res and c.func.id != f.name), None)
            if any(isinstance(x, (ast.FunctionDef, ast.AsyncFunctionDef)) and x is not f for x in ast.walk(f)) and (pide := _lo_que_pide(f, pasados)):
                res[f.name] = pide
            elif apoyo:
                por_parametro, fijos = res[apoyo.func.id]
                suyos = {x.value for x in apoyo.args if isinstance(x, ast.Constant) and isinstance(x.value, str)}
                res[f.name] = por_parametro and not suyos, fijos | (suyos if por_parametro else set())
    return res


def _dejan_pasar(f: ast.AST, guardas: dict[str, tuple[bool, set[str]]]) -> set[str] | None:
    """Los roles que admite una ruta; None si no distingue."""
    permitidos: set[str] | None = None
    for d in f.decorator_list:
        llamada = d.func if isinstance(d, ast.Call) else d
        nombre = llamada.attr if isinstance(llamada, ast.Attribute) else getattr(llamada, "id", "")
        if nombre not in guardas:
            continue
        por_parametro, fijos = guardas[nombre]
        suyos = {v for a in d.args for v in _constantes(a)} if por_parametro and isinstance(d, ast.Call) else set()
        if por_parametro and not suyos:
            return None
        permitidos = (suyos | fijos) if permitidos is None else permitidos & (suyos | fijos)
    for n in f.body:
        if isinstance(n, ast.If) and isinstance(n.test, ast.Compare) and len(n.test.ops) == 1 and isinstance(n.test.ops[0], (ast.NotIn, ast.NotEq)) \
                and ROL.search(ast.unparse(n.test.left)) and _rechaza(n.body) and NIEGA.search(" ".join(map(ast.unparse, n.body))) \
                and (suyos := _constantes(n.test.comparators[0])):
            permitidos = suyos if permitidos is None else permitidos & suyos
    return permitidos


def _de_la_condicion(texto: str, todos: set[str], filas: set[str]) -> tuple[set[str] | None, bool]:
    """(quién la cumple, si habla del rol) de lo que va en un {% if %}."""
    if SIN_ENTRAR.match(texto):
        return set(), False
    quien, dice = set(todos), False
    partes = re.split(r"\s+and\s+", texto.strip())
    for parte in partes:
        if not ROL.search(parte):
            if CALCULADO.search(parte):
                return None, True
            continue
        m = COMPARA.match(parte)
        if not m or re.search(r"\s+or\s+", parte):
            return None, True
        base = m[1].split(".")[0] if m[2] else ""
        if base in filas:
            continue
        if base and not CUENTA.match(re.sub(r"\.$", "", m[1])) and not ROL.fullmatch(m[1]):
            return None, True
        suyos = set(re.findall(r"""["']([^"']+)["']""", m[4]))
        quien &= suyos if m[3] in ("==", "in") else todos - suyos
        dice = True
    return quien, dice


def _tramos(texto: str, todos: set[str]) -> Tramos:
    """Quién ve cada trozo de una plantilla según los {% if … rol … %} que lo rodean."""
    res: Tramos = [(0, set(todos), False)]
    pila: list[tuple[str, set[str] | None, bool, set[str] | None]] = []  # (clase, quién, lo dice, quién queda para el else)
    filas: list[str] = []
    for m in ETIQUETA.finditer(texto):
        if m[1] == "for":
            filas += re.findall(r"\w+", m[2].split(" in ")[0])
            continue
        if m[1] == "endfor":
            continue
        if m[1] == "endif":
            if pila:
                pila.pop()
        elif m[1] == "if":
            quien, dice = _de_la_condicion(m[2], todos, set(filas))
            solo_rol = dice and quien is not None and not re.search(r"\s+and\s+", m[2])
            pila.append(("if", quien, dice, todos - quien if solo_rol else None if dice else set(todos)))
        elif pila:
            _, _, dicho, queda = pila.pop()
            quien, dice = (set(todos), False) if m[1] == "else" else _de_la_condicion(m[2], todos, set(filas))
            ahora = None if quien is None or queda is None else quien & queda
            pila.append(("if", ahora, dicho or dice, None if ahora is None else queda - quien if dice and " and " not in m[2] else queda))
        visto: set[str] | None = set(todos)
        for _, quien, _, _ in pila:
            visto = None if visto is None or quien is None else visto & quien
        res.append((m.end(), visto, any(dice for _, _, dice, _ in pila)))
    return res


def _en(tramos: Tramos, donde: int) -> tuple[set[str] | None, bool]:
    return next((quien, dice) for desde, quien, dice in reversed(tramos) if desde <= donde)


def _direccion(escrita: str) -> str:
    """`'/api/x/' + id` y `/x/{{ p.id }}` → `/api/x/§`."""
    return re.sub(r"\{\{.*?\}\}|\$\{[^}]*\}|\{%.*?%\}", "§", escrita).split("?")[0].split("#")[0].strip()


def _primer_dato(dentro: str) -> str:
    """La dirección de `fetch('/api/x/' + id, {…})`."""
    res = ""
    for m in PIEZAS.finditer(dentro):
        if m[4] is None:
            res += next(t for t in m.groups()[:3] if t is not None)
        elif "," in m[4]:
            return res + ("§" if m[4].split(",")[0].strip() else "")
        elif m[4].strip():
            res += "§"
    return res


class _Pantallas:
    def __init__(self, arboles: dict[Path, ast.AST], pantallas: dict[Path, str], todos: set[str], guardas: dict) -> None:
        plantillas = {p: t for p, t in pantallas.items() if p.suffix.lower() in (".html", ".htm", ".jinja", ".jinja2", ".j2")}
        self.textos = {p: t for p, t in plantillas.items() if "templates" in p.parts} or plantillas  # no las páginas guardadas como prueba
        self.todos = todos
        self.tramos = {p: _tramos(t, todos) for p, t in self.textos.items()}
        self.rutas: list[tuple[Ruta, set[str], set[str] | None]] = []
        vistas = {}
        for r in (*rutas_de(arboles), *rutas_de(arboles, lecturas=True)):
            vistas[id(r.funcion), r.regla] = r
        for r in vistas.values():
            self.rutas.append((r, self._metodos(r), _dejan_pasar(r.funcion, guardas)))
        self.prefijos = any(isinstance(n, ast.Call) and ast.unparse(n.func).endswith(("register_blueprint", "include_router"))
                            and any(k.arg in ("url_prefix", "prefix") for k in n.keywords) for a in arboles.values() for n in ast.walk(a))
        self.vistas: dict[Path, set[str] | None] = {}

    @staticmethod
    def _metodos(r: Ruta) -> set[str]:
        for d in r.funcion.decorator_list:
            if isinstance(d, ast.Call) and isinstance(d.func, ast.Attribute) and d.args and isinstance(d.args[0], ast.Constant) \
                    and isinstance(d.args[0].value, str) and r.regla.endswith(d.args[0].value):
                if d.func.attr not in ("route", "api_route"):
                    return {d.func.attr.upper()}
                return {v.upper() for k in d.keywords if k.arg == "methods" for v in _constantes(k.value)} or {"GET"}
        return {"GET"}

    def quien_ve(self, p: Path, camino: frozenset = frozenset()) -> set[str] | None:
        """Los roles que llegan a una plantilla por las rutas que la sacan, o por las plantillas que la meten dentro."""
        if p in self.vistas or p in camino:
            return self.vistas.get(p, set())
        res: set[str] | None = None
        for r, _, permitidos in self.rutas:
            if any(re.search(r"\.\w+$", s) and sale_en(p, s) for s in textos_de(r.funcion)):
                res = (res or set()) | (self.todos if permitidos is None else permitidos & self.todos)
        for otra, texto in self.textos.items():
            for m in re.finditer(r"""\{%-?\s*(extends|include|import|from)\s+["']([^"']+)["']""", texto) if otra != p else ():
                if sale_en(p, m[2]) and (ellos := self.quien_ve(otra, camino | {p})) is not None:
                    aqui = _en(self.tramos[otra], m.start())[0] if m[1] == "include" else self.todos
                    res = (res or set()) | (ellos & (self.todos if aqui is None else aqui))
        if not camino:
            self.vistas[p] = res
        return res

    def destinos(self, escrita: str, metodo: str) -> list[tuple[Ruta, set[str] | None]]:
        """Las rutas a las que va esa dirección."""
        if m := URL_FOR.search(escrita):
            return [(r, permitidos) for r, metodos, permitidos in self.rutas if r.nombre == m[1] and metodo in metodos]
        direccion = _direccion(escrita)
        if not direccion.startswith("/") or direccion.startswith("//"):
            return []
        res = []
        for r, metodos, permitidos in self.rutas:
            cuerpo = "".join("[^/]+" if t.startswith(("<", "{")) else re.escape(t) for t in re.split(r"(<[^>]+>|\{[^}]+\})", r.regla))
            suelta = self.prefijos and not r.de_la_app  # el prefijo puede estar en otro archivo
            if metodo in metodos and re.fullmatch((r"(?:/[\w-]+)*" if suelta else "") + cuerpo.rstrip("/") + "/?", direccion):
                res.append((r, permitidos))
        return res


def _quien_lo_pulsa(texto: str, tramos: Tramos, donde: int) -> tuple[set[str] | None, bool]:
    """Quién ve el botón o el formulario que dispara ese `fetch`; si no se encuentra, solo vale lo que diga un {% if … rol %}."""
    quien, dice = _en(tramos, donde)
    antes = [m for m in FUNCION_JS.finditer(texto, max(0, texto.rfind("<script", 0, donde)), donde)]
    nombre = (antes[-1][1] or antes[-1][2]) if antes else ""
    sitios = [m.start() for m in re.finditer(rf"""\bon\w+\s*=\s*["'][^"'>]*\b{nombre}\(""", texto)] if nombre else []
    if not sitios and (oyente := list(re.finditer(r"""["']#?([\w-]+)["']\s*\)\??\.addEventListener\(""", texto[:donde]))) and (not antes or oyente[-1].start() > antes[-1].start()):
        sitios = [m.start() for m in re.finditer(rf"""\bid\s*=\s*["']{re.escape(oyente[-1][1])}["']""", texto)]
    if not sitios:
        return (quien, True) if dice else (None, False)
    ellos: set[str] = set()
    for s in sitios:
        aqui = _en(tramos, s)[0]
        if aqui is None:
            return None, False
        ellos |= aqui
    return None if quien is None else quien & ellos, True


def _todos_los_roles(arboles: dict[Path, ast.AST], pantallas: dict[Path, str], guardas: dict) -> set[str]:
    opciones = {v for t in pantallas.values() for m in OPCIONES_DE_ROL.finditer(t) for v in VALOR.findall(m[1])}
    if len(opciones) >= 2:
        return opciones
    return {v for r in (*rutas_de(arboles), *rutas_de(arboles, lecturas=True)) for v in _dejan_pasar(r.funcion, guardas) or ()}


def _lista(roles: set[str]) -> str:
    return " y ".join(f"«{r}»" for r in sorted(roles))


def permisos_pantalla(raiz: Path, arboles: dict[Path, ast.AST], pantallas: dict[Path, str], inf) -> None:
    guardas = _guardas(arboles)
    todos = _todos_los_roles(arboles, pantallas, guardas)
    if len(todos) < 2 or any(ROL_EN_JS.search(re.sub(r"\{%.*?%\}", "", t, flags=re.DOTALL)) for t in pantallas.values()):
        return  # un solo tipo de cuenta, o el rol lo mira el JavaScript
    ventanas = _Pantallas(arboles, pantallas, todos, guardas)
    negado: dict[tuple[Path, int], tuple[Ruta, set[str], set[str], str, str]] = {}
    enlazada: dict[int, set[str] | None] = {}
    for p, texto in ventanas.textos.items():
        if (llegan := ventanas.quien_ve(p)) is None:
            continue
        tramos = ventanas.tramos[p]
        usos = [(m.start(), m[1] or m[2] or "", "GET", _en(tramos, m.start())[0]) for m in ENLACE.finditer(texto)]
        for m in FORMULARIO.finditer(texto):
            accion = re.search(r"""\baction\s*=\s*(?:"([^"]*)"|'([^']*)')""", m[1])
            metodo = METODO.search(m[1])
            if accion and metodo and metodo[1].lower() == "post":
                usos.append((m.start(), accion[1] or accion[2] or "", "POST", _en(tramos, m.start())[0]))
        for m in LLAMADA.finditer(texto):
            dentro = entre_parentesis(texto, m.end())
            metodo = METODO.search(dentro)
            quien, se_sabe = _quien_lo_pulsa(texto, tramos, m.start())
            if se_sabe:
                usos.append((m.start(), _primer_dato(dentro), metodo[1].upper() if metodo else "GET", quien))
        for donde, escrita, metodo, quien in usos:
            rutas = ventanas.destinos(escrita, metodo)
            if not rutas:
                continue
            ven = None if quien is None else quien & llegan
            for r, _ in rutas:
                enlazada[id(r.funcion)] = None if ven is None or enlazada.get(id(r.funcion), ven) is None else enlazada.get(id(r.funcion), set()) | ven
            if ven is None or any(permitidos is None for _, permitidos in rutas):
                continue
            r, permitidos = rutas[0][0], set().union(*(x for _, x in rutas))
            if fuera := ven - permitidos:
                linea = texto.count("\n", 0, donde) + 1
                negado.setdefault((p, r.funcion.lineno), (r, fuera, permitidos, f"{relativa(p, raiz)}:{linea}", metodo))
    for r, fuera, permitidos, donde, metodo in negado.values():
        inf.errores.append(
            f"{donde} le enseña a {_lista(fuera)} algo que no puede hacer: {'lleva a' if metodo == 'GET' else 'manda a'} {metodo} {r.regla}, y "
            f"{relativa(r.donde, raiz)}:{r.funcion.lineno} solo deja pasar a {_lista(permitidos)}. Al pulsarlo le sale «sin permiso». Mira en el encargo "
            "quién debe hacerlo y pon los mismos roles en los dos sitios: en la ruta, o en el {% if … rol … %} que rodea a eso en la pantalla.")
    _sin_enlace(raiz, arboles, ventanas, enlazada, inf)


def _sin_enlace(raiz: Path, arboles: dict[Path, ast.AST], ventanas: _Pantallas, enlazada: dict[int, set[str] | None], inf) -> None:
    """Páginas que un rol puede abrir y a las que ninguna pantalla suya lo lleva."""
    codigo = "\n".join(ast.unparse(a) for a in arboles.values())
    for r, metodos, permitidos in ventanas.rutas:
        ven = enlazada.get(id(r.funcion))
        if "GET" not in metodos or not permitidos or not ven or "<" in r.regla or "{" in r.regla or f"url_for('{r.nombre}'" in codigo:
            continue
        if sin := (permitidos & ventanas.todos) - ven:
            inf.aviso_arriba(
                f"{_lista(sin)} puede entrar en {r.regla} ({relativa(r.donde, raiz)}:{r.funcion.lineno}) pero ninguna pantalla suya tiene el enlace: "
                "solo llegaría escribiendo la dirección. Añádelo a su menú, o quita ese rol de la ruta si no le toca.")
