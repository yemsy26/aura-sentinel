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
PUESTA = re.compile(r"\{%-?\s*set\s+(\w+)\s*=(.*?)-?%\}", re.DOTALL)
CALCULADO = re.compile(r"puede|permi|admin|\bes_|\bis_(?!authenticated)|\bcan_|autoriz", re.IGNORECASE)
SIN_ENTRAR = re.compile(r"^\s*not\s+[\w.]*(?:user|usuario|is_authenticated)[\w.]*(?:\(.*\))?\s*$", re.IGNORECASE)
PUEDE = re.compile(r"""(not\s+)?puede\(\s*((?:["'][\w-]+["']\s*,?\s*)*)\)""")
NIEGA = re.compile(r"\b403\b|permis|autoriz|acceso|forbidden|not allowed|solo (?:el|la|los) ", re.IGNORECASE)
# salidas que no son «ya está hecho»: ver _es_rechazo
NO_VALE = re.compile(NIEGA.pattern + r"""|['"](?:error|danger)['"]|\berror\s*=|no existe|no se (?:encontr|puede)|no encontrad|not found|inv[aá]lid|obligatori""", re.IGNORECASE)
A_ENTRAR = re.compile(r"redirect\(.*(?:login|\bentrar\b|ingresar|sign_?in|iniciar_sesion)", re.IGNORECASE)
SIN_SESION = re.compile(r"not in session\b|\bnot (?:session\b|[\w.]*(?:user|usuario|is_authenticated))|(?:user|usuario|session\.get\([^()]*\)) is None")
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
VE_TODO_EL_MENU = re.compile(r"""\.MENU\b[^%]*?\brole?\s*==\s*["'](\w+)["']""")  # el rol que la plantilla deja ver todo el menú

# m4332: lo que hace falta para mirar que quien atiende pueda dar de alta al cliente que su formulario le obliga a elegir
CLIENTE = re.compile(r"(cliente|customer|client|paciente|hu[eé]sped)(?:e?s)?", re.IGNORECASE)
ALTA = re.compile(r"\bINSERT\s+(?:OR\s+\w+\s+)?INTO\s+[\"'`\[]?(\w+)", re.IGNORECASE)
ALTA_DE_CUALQUIERA = re.compile(r"\bINSERT\s+(?:OR\s+\w+\s+)?INTO\s*[\"'`\[]?(?:\{|%s|$)", re.IGNORECASE)  # la tabla va en una variable
SELECCION = re.compile(r"<select\b[^>]*>", re.IGNORECASE)
NOMBRE_ID = re.compile(r"""\bname\s*=\s*["'](\w+?)_id["']""", re.IGNORECASE)
# solo lo que manda a quien lee: «debe registrarlo primero» o «lo registra el encargado» no le piden que lo haga él
MANDA_CREARLO = re.compile(r"\b(?:cr[eé]al[oa]|reg[ií]stral[oa]|agr[eé]gal[oa]|d[aá]l[oa] de alta|primero (?:crea|registra|agrega)(?:l[oa])?|(?:crea|registra|agrega) primero)\b", re.IGNORECASE)
COBRO = re.compile(r"abono|pago|pagar|cobr|payment|devoluc|reembols", re.IGNORECASE)
JEFE = re.compile(r"admin\w*|due[ñn][oa]|owner|propietari[oa]|gerente|manager|encargad[oa]|jef[ea]|supervisor\w*", re.IGNORECASE)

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


def guardas_de(arboles: dict[Path, ast.AST]) -> dict[str, tuple[bool, set[str]]]:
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


def _segun_metodo(test: ast.AST, metodo: str | None) -> bool | None:
    """Lo que da una condición sobre `request.method` para ese método; None si no depende solo de eso."""
    if metodo is None:
        return None
    if isinstance(test, ast.BoolOp):
        valen = [_segun_metodo(v, metodo) for v in test.values]
        corta = isinstance(test.op, ast.Or)
        return corta if corta in valen else None if None in valen else not corta
    if isinstance(test, ast.Compare) and len(test.ops) == 1 and ast.unparse(test.left).endswith("request.method"):
        if nombrados := {x.upper() for x in _constantes(test.comparators[0])}:
            if isinstance(test.ops[0], (ast.Eq, ast.In)):
                return metodo in nombrados
            if isinstance(test.ops[0], (ast.NotEq, ast.NotIn)):
                return metodo not in nombrados
    return None


def _es_rechazo(vuelve: ast.Return, rama: ast.If | None) -> bool:
    """Ese `return` no deja hacer nada: un 4xx, mandar a entrar, o la salida de «no existe / no vale»."""
    v = vuelve.value
    if isinstance(v, ast.Tuple) and any(isinstance(x, ast.Constant) and type(x.value) is int and x.value >= 400 for x in v.elts):
        return True
    texto = ast.unparse(vuelve)
    if texto.startswith("return abort(") or A_ENTRAR.search(texto) or NO_VALE.search(texto):
        return True
    if rama is None:
        return False
    falta = rama.test.op if isinstance(rama.test, ast.UnaryOp) else rama.test.ops[0] if isinstance(rama.test, ast.Compare) else None
    return isinstance(falta, (ast.Not, ast.Is)) or bool(NO_VALE.search(" ".join(map(ast.unparse, rama.body))))


def _sale_antes(cuerpo: list, metodo: str | None, rama: ast.If | None = None) -> bool:
    """Por ahí la ruta puede terminar bien: lo que venga después no la guarda entera."""
    for n in cuerpo:
        if isinstance(n, ast.Return):
            if not _es_rechazo(n, rama):
                return True
        elif isinstance(n, ast.If):
            if SIN_SESION.search(ast.unparse(n.test)):
                continue  # al que no ha entrado se le manda fuera: no es un rol que pase
            si = _segun_metodo(n.test, metodo)
            if si is not False and _sale_antes(n.body, metodo, rama if si else n) or si is not True and _sale_antes(n.orelse, metodo, rama):
                return True
        elif isinstance(n, (ast.For, ast.AsyncFor, ast.While, ast.With, ast.AsyncWith, ast.Try)):
            if any(_sale_antes(getattr(n, campo, []), metodo, rama) for campo in ("body", "orelse", "finalbody")):
                return True
    return False


def dejan_pasar(f: ast.AST, guardas: dict[str, tuple[bool, set[str]]], metodo: str | None = None, todas: bool = False) -> set[str] | None:
    """Los roles que admite una ruta; None si no distingue. Una guarda puesta después de una salida con éxito no vale
    para toda la ruta (`if nuevo != "cancelado": guardar; return …` y luego mirar el rol); con `todas`, sí cuenta."""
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
        elif not todas and _sale_antes([n], metodo):
            break
    return permitidos


def _el_dueno_siempre(arboles: dict[Path, ast.AST]) -> bool:
    """La `puede()` de la base deja pasar siempre a «admin»; la que escriba la app, solo si su definición lo dice."""
    funciones: dict[str, list[ast.AST]] = {}
    for a in arboles.values():
        for f in ast.walk(a):
            if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef)):
                funciones.setdefault(f.name, []).append(f)
    if "puede" not in funciones:
        return True
    vistas = dict.fromkeys(funciones["puede"])
    for _ in range(2):  # lo que llama: `es_jefe()`
        vistas.update(dict.fromkeys(g for h in list(vistas) for c in ast.walk(h) if isinstance(c, ast.Call)
                                    for g in funciones.get(getattr(c.func, "attr", getattr(c.func, "id", "")), [])))
    nombres = {x.id for h in vistas for x in ast.walk(h) if isinstance(x, ast.Name)}
    sueltas = [n for a in arboles.values() for n in getattr(a, "body", []) if isinstance(n, ast.Assign)
               and any(isinstance(d, ast.Name) and d.id in nombres for d in n.targets)]  # `SIEMPRE = ("admin",)`
    return any(re.search(r"admin|superus", ast.unparse(n), re.IGNORECASE) for n in (*vistas, *sueltas))


def _de_la_condicion(texto: str, todos: set[str], filas: set[str], dueno: bool = True) -> tuple[set[str] | None, bool]:
    """(quién la cumple, si habla del rol) de lo que va en un {% if %}."""
    if SIN_ENTRAR.match(texto):
        return set(), False
    quien, dice = set(todos), False
    partes = re.split(r"\s+and\s+", texto.strip())
    for parte in partes:
        if m := PUEDE.fullmatch(parte.strip()):  # la función de la base: esos roles y siempre el dueño
            nombrados = set(re.findall(r"""["']([^"']+)["']""", m[2]))
            if "admin" in todos and nombrados <= todos:
                admitidos = nombrados | {"admin"} if dueno else nombrados
                quien &= todos - admitidos if m[1] else admitidos
                dice = True
                continue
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


def _con_variables(condicion: str, puestas: list[tuple[int, str, str]], donde: int) -> str:
    """`{% set manda = user.rol in (…) %}` … `{% if manda %}` → la condición con lo que vale `manda`."""
    valen = {nombre: valor.strip() for desde, nombre, valor in puestas if desde < donde}
    for nombre, valor in valen.items():
        if ROL.search(valor) or PUEDE.fullmatch(valor):
            condicion = re.sub(rf"""(?<![\w.'"]){nombre}(?![\w.(\['"])""", lambda _, v=valor: v, condicion)
    return condicion


def _tramos(texto: str, todos: set[str], dueno: bool = True) -> Tramos:
    """Quién ve cada trozo de una plantilla según los {% if … rol … %} que lo rodean."""
    res: Tramos = [(0, set(todos), False)]
    pila: list[tuple[str, set[str] | None, bool, set[str] | None]] = []  # (clase, quién, lo dice, quién queda para el else)
    filas: list[str] = []
    puestas = [(p.start(), p[1], p[2]) for p in PUESTA.finditer(texto)]
    for m in ETIQUETA.finditer(texto):
        if m[1] == "for":
            filas += re.findall(r"\w+", m[2].split(" in ")[0])
            continue
        if m[1] == "endfor":
            continue
        condicion = _con_variables(m[2], puestas, m.start())
        if m[1] == "endif":
            if pila:
                pila.pop()
        elif m[1] == "if":
            quien, dice = _de_la_condicion(condicion, todos, set(filas), dueno)
            solo_rol = dice and quien is not None and not re.search(r"\s+and\s+", condicion)
            pila.append(("if", quien, dice, todos - quien if solo_rol else None if dice else set(todos)))
        elif pila:
            _, _, dicho, queda = pila.pop()
            quien, dice = (set(todos), False) if m[1] == "else" else _de_la_condicion(condicion, todos, set(filas), dueno)
            ahora = None if quien is None or queda is None else quien & queda
            pila.append(("if", ahora, dicho or dice, None if ahora is None else queda - quien if dice and " and " not in condicion else queda))
        visto: set[str] | None = set(todos)
        for _, quien, _, _ in pila:
            visto = None if visto is None or quien is None else visto & quien
        res.append((m.end(), visto, any(dice for _, _, dice, _ in pila)))
    return res


def roles_en(tramos: Tramos, donde: int) -> tuple[set[str] | None, bool]:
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


class Pantallas:
    def __init__(self, arboles: dict[Path, ast.AST], pantallas: dict[Path, str], todos: set[str], guardas: dict) -> None:
        plantillas = {p: t for p, t in pantallas.items() if p.suffix.lower() in (".html", ".htm", ".jinja", ".jinja2", ".j2")}
        self.textos = {p: t for p, t in plantillas.items() if "templates" in p.parts} or plantillas  # no las páginas guardadas como prueba
        self.todos = todos
        dueno = _el_dueno_siempre(arboles)
        self.tramos = {p: _tramos(t, todos, dueno) for p, t in self.textos.items()}
        self.rutas: list[tuple[Ruta, set[str], set[str] | None]] = []
        self.guardan: dict[int, set[str] | None] = {}  # con todas las guardas: para quién llega a una plantilla
        vistas = {}
        for r in (*rutas_de(arboles), *rutas_de(arboles, lecturas=True)):
            vistas[id(r.funcion), r.regla] = r
        for r in vistas.values():
            self.guardan[id(r.funcion)] = dejan_pasar(r.funcion, guardas, todas=True)
            for metodo in sorted(self._metodos(r)):
                self.rutas.append((r, {metodo}, dejan_pasar(r.funcion, guardas, metodo)))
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
        for r, _, _ in self.rutas:
            permitidos = self.guardan[id(r.funcion)]
            if any(re.search(r"\.\w+$", s) and sale_en(p, s) for s in textos_de(r.funcion)):
                res = (res or set()) | (self.todos if permitidos is None else permitidos & self.todos)
        for otra, texto in self.textos.items():
            for m in re.finditer(r"""\{%-?\s*(extends|include|import|from)\s+["']([^"']+)["']""", texto) if otra != p else ():
                if sale_en(p, m[2]) and (ellos := self.quien_ve(otra, camino | {p})) is not None:
                    aqui = roles_en(self.tramos[otra], m.start())[0] if m[1] == "include" else self.todos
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
    quien, dice = roles_en(tramos, donde)
    antes = [m for m in FUNCION_JS.finditer(texto, max(0, texto.rfind("<script", 0, donde)), donde)]
    nombre = (antes[-1][1] or antes[-1][2]) if antes else ""
    sitios = [m.start() for m in re.finditer(rf"""\bon\w+\s*=\s*["'][^"'>]*\b{nombre}\(""", texto)] if nombre else []
    if not sitios and (oyente := list(re.finditer(r"""["']#?([\w-]+)["']\s*\)\??\.addEventListener\(""", texto[:donde]))) and (not antes or oyente[-1].start() > antes[-1].start()):
        sitios = [m.start() for m in re.finditer(rf"""\bid\s*=\s*["']{re.escape(oyente[-1][1])}["']""", texto)]
    if not sitios:
        return (quien, True) if dice else (None, False)
    ellos: set[str] = set()
    for s in sitios:
        aqui = roles_en(tramos, s)[0]
        if aqui is None:
            return None, False
        ellos |= aqui
    return None if quien is None else quien & ellos, True


def todos_los_roles(arboles: dict[Path, ast.AST], pantallas: dict[Path, str], guardas: dict) -> set[str]:
    opciones = {v for t in pantallas.values() for m in OPCIONES_DE_ROL.finditer(t) for v in VALOR.findall(m[1])}
    if len(opciones) >= 2:
        return opciones
    return {v for r in (*rutas_de(arboles), *rutas_de(arboles, lecturas=True)) for v in dejan_pasar(r.funcion, guardas, todas=True) or ()}


def _lista(roles: set[str]) -> str:
    return " y ".join(f"«{r}»" for r in sorted(roles))


def permisos_pantalla(raiz: Path, arboles: dict[Path, ast.AST], pantallas: dict[Path, str], inf) -> None:
    guardas = guardas_de(arboles)
    todos = todos_los_roles(arboles, pantallas, guardas)
    if len(todos) < 2 or any(ROL_EN_JS.search(re.sub(r"\{%.*?%\}", "", t, flags=re.DOTALL)) for t in pantallas.values()):
        return  # un solo tipo de cuenta, o el rol lo mira el JavaScript
    ventanas = Pantallas(arboles, pantallas, todos, guardas)
    negado: dict[tuple[Path, int], tuple[Ruta, set[str], set[str], str, str]] = {}
    enlazada: dict[int, set[str] | None] = {}
    for p, texto in ventanas.textos.items():
        if (llegan := ventanas.quien_ve(p)) is None:
            continue
        tramos = ventanas.tramos[p]
        usos = [(m.start(), m[1] or m[2] or "", "GET", roles_en(tramos, m.start())[0]) for m in ENLACE.finditer(texto)]
        for m in FORMULARIO.finditer(texto):
            accion = re.search(r"""\baction\s*=\s*(?:"([^"]*)"|'([^']*)')""", m[1])
            metodo = METODO.search(m[1])
            if accion and metodo and metodo[1].lower() == "post":
                usos.append((m.start(), accion[1] or accion[2] or "", "POST", roles_en(tramos, m.start())[0]))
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
    _sin_quien_lo_registre(raiz, arboles, ventanas, inf)


def _lo_que_hace(f: ast.AST, funciones: dict[str, list[ast.AST]]) -> tuple[set[str], str]:
    """(en qué tablas mete filas, sus textos) la función y las de casa a las que llama."""
    vistas, tanda = dict.fromkeys([f]), [f]
    for _ in range(3):
        tanda = [g for h in tanda for c in ast.walk(h) if isinstance(c, ast.Call)
                 for g in funciones.get(getattr(c.func, "attr", getattr(c.func, "id", "")), []) if g not in vistas]
        vistas.update(dict.fromkeys(tanda))
    textos = "\n".join(n.value for h in vistas for n in ast.walk(h) if isinstance(n, ast.Constant) and isinstance(n.value, str))
    modelos = {n.func.id for h in vistas for n in ast.walk(h) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and CLIENTE.fullmatch(n.func.id)}  # `Cliente(...)`
    return {t.lower() for t in (*ALTA.findall(textos), *modelos)}, textos


def _sin_quien_lo_registre(raiz: Path, arboles: dict[Path, ast.AST], ventanas: Pantallas, inf) -> None:
    """m4332: recepción abre órdenes eligiendo un cliente y ve la lista de clientes, pero darlo de alta le da 403."""
    if any(isinstance(n, ast.Constant) and isinstance(n.value, str) and ALTA_DE_CUALQUIERA.search(n.value) for a in arboles.values() for n in ast.walk(a)):
        return  # un alta genérica: no se sabe quién puede dar de alta qué
    funciones: dict[str, list[ast.AST]] = {}
    for a in arboles.values():
        for f in ast.walk(a):
            if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef)):
                funciones.setdefault(f.name, []).append(f)
    hace = {id(r.funcion): _lo_que_hace(r.funcion, funciones) for r, _, _ in ventanas.rutas}

    def altas(clase: str) -> list[tuple[Ruta, set[str] | None]]:
        return [(r, quienes) for r, metodos, quienes in ventanas.rutas
                if "POST" in metodos and any((m := CLIENTE.fullmatch(t)) and m[1].lower() == clase or t in (clase, clase + "s", clase + "es") for t in hace[id(r.funcion)][0])]

    dichos: set[tuple[str, str]] = set()
    for p, texto in ventanas.textos.items():
        if (llegan := ventanas.quien_ve(p)) is None:
            continue
        for forma in re.finditer(r"<form\b([^>]*)>.*?</form>", texto, re.IGNORECASE | re.DOTALL):
            metodo, accion = METODO.search(forma[1]), re.search(r"""\baction\s*=\s*(?:"([^"]*)"|'([^']*)')""", forma[1])
            if not metodo or metodo[1].lower() != "post":
                continue
            obligadas = [n[1].lower() for x in SELECCION.finditer(forma[0]) if re.search(r"\brequired\b", x[0], re.IGNORECASE) and (n := NOMBRE_ID.search(x[0]))]
            elegido = next((m for x in obligadas if (m := CLIENTE.fullmatch(x))), None)
            if elegido is None:
                continue
            clase = elegido[1].lower()
            escrita = accion and (accion[1] or accion[2])
            destinos = ventanas.destinos(escrita, "POST") if escrita else [
                (r, quienes) for r, metodos, quienes in ventanas.rutas
                if "POST" in metodos and any(re.search(r"\.\w+$", t) and sale_en(p, t) for t in textos_de(r.funcion))]
            destinos = [(r, quienes) for r, quienes in destinos if any(not CLIENTE.fullmatch(t) for t in hace[id(r.funcion)][0])
                        and not COBRO.search(f"{r.regla} {r.nombre} {p.name}")]  # un cobro es a quien ya debe
            ven = roles_en(ventanas.tramos[p], forma.start())[0]
            for r, quienes in destinos:
                for rol in sorted((ven or set()) & llegan if quienes is None else (ven or set()) & llegan & quienes):
                    if JEFE.fullmatch(rol) or (rol, clase) in dichos:
                        continue
                    creadoras = altas(clase)
                    if not creadoras or any(x is None or not all(JEFE.fullmatch(q) for q in x) for _, x in creadoras):
                        continue  # si lo registra otro empleado, repartirse el trabajo así es cosa del negocio
                    colgadas = {c.regla.rstrip("/") for c, _ in creadoras} | {c.regla.rstrip("/").rsplit("/", 1)[0] for c, _ in creadoras} - {""}
                    lista = next((l for l, metodos, x in ventanas.rutas if "GET" in metodos and x is not None and rol in x and l.regla.rstrip("/") in colgadas
                                  and re.search(rf"\bFROM\s+{clase}(?:e?s)?\b", hace[id(l.funcion)][1], re.IGNORECASE)), None)
                    if lista is None:
                        continue  # ese rol no lleva clientes
                    dichos.add((rol, clase))
                    alta, admiten = creadoras[0]
                    tambien = []
                    for otra in (x for x in dict.fromkeys(obligadas) if not CLIENTE.fullmatch(x)):
                        suyas = altas(otra)
                        if suyas and all(x is not None and rol not in x for _, x in suyas) and suyas[0][0].regla.startswith(lista.regla.rstrip("/") + "/"):
                            tambien.append(f"; tampoco su {otra} (POST {suyas[0][0].regla}, {relativa(suyas[0][0].donde, raiz)}:{suyas[0][0].funcion.lineno})")
                    linea = texto.count("\n", 0, forma.start()) + 1
                    mensaje = (f"{relativa(p, raiz)}:{linea} — «{rol}» usa este formulario ({r.regla}), que obliga a elegir un {clase} ya registrado, y puede ver la "
                               f"lista ({lista.regla}), pero no puede darlo de alta: POST {alta.regla} ({relativa(alta.donde, raiz)}:{alta.funcion.lineno}) solo "
                               f"deja pasar a {_lista(admiten or set())}{''.join(tambien)}. Con un {clase} nuevo delante no puede seguir.")
                    frases = ((m, forma[0][forma[0].rfind(">", 0, m.start()) + 1:].split("<", 1)[0]) for m in MANDA_CREARLO.finditer(forma[0]))
                    if any(rol in (roles_en(ventanas.tramos[p], forma.start() + m.start())[0] or ()) for m, frase in frases
                           if re.search(clase, frase, re.IGNORECASE) and not JEFE.search(frase)):
                        inf.errores.append(mensaje + f" La propia pantalla le dice que lo cree y la ruta se lo niega: deja que «{rol}» lo registre (añade ese rol a la "
                                                     "ruta y enséñale el botón) o, si el encargo dice que no puede, cambia ese texto para decir quién lo registra.")
                    else:
                        inf.aviso_arriba(mensaje + f" Si así está pensado, di en el formulario quién lo registra; da esa alta a «{rol}» (ruta y botón) solo si el encargo lo pide.")


def _del_menu(arboles: dict[Path, ast.AST], ventanas: Pantallas) -> dict[str, set[str]]:
    """{'clientes.lista': roles} de las entradas de menú escritas en Python, `('Clientes', 'clientes.lista', ('admin', 'operario'))`: las de
    la lista y las que se le añaden con append, += o extend."""
    siempre = {m[1] for t in ventanas.textos.values() for m in VE_TODO_EL_MENU.finditer(t)}
    res: dict[str, set[str]] = {}
    for n in (n for a in arboles.values() for n in ast.walk(a) if isinstance(n, ast.Tuple) and len(n.elts) == 3):
        destino, roles = n.elts[1], n.elts[2]
        if isinstance(destino, ast.Constant) and isinstance(destino.value, str):
            dichos = _constantes(roles) if isinstance(roles, (ast.Tuple, ast.List, ast.Set)) else ventanas.todos  # en una variable: no se sabe
            res.setdefault(destino.value, set()).update(dichos | siempre)
    return res


def _sin_enlace(raiz: Path, arboles: dict[Path, ast.AST], ventanas: Pantallas, enlazada: dict[int, set[str] | None], inf) -> None:
    """Páginas que un rol puede abrir y a las que ninguna pantalla suya lo lleva."""
    codigo = "\n".join(ast.unparse(a) for a in arboles.values())
    menu = _del_menu(arboles, ventanas)
    for r, metodos, permitidos in ventanas.rutas:
        ven = enlazada.get(id(r.funcion))
        if "GET" not in metodos or not permitidos or not ven or "<" in r.regla or "{" in r.regla or f"url_for('{r.nombre}'" in codigo:
            continue
        if sin := (permitidos & ventanas.todos) - ven - menu.get(r.nombre, set()):
            inf.aviso_arriba(
                f"{_lista(sin)} puede entrar en {r.regla} ({relativa(r.donde, raiz)}:{r.funcion.lineno}) pero ninguna pantalla suya tiene el enlace: "
                "solo llegaría escribiendo la dirección. Añádelo a su menú, o quita ese rol de la ruta si no le toca.")
