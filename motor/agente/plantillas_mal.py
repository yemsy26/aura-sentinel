"""Lo que las pruebas no miran en formularios, buscadores, rutas por número y la entrega (m4332).

El caso: un taller que pasaba la verificación sin errores y perdía lo escrito en una nota larga (el servidor no admite más de
120 letras y el campo no lo decía), pedía «Color» sin marcarlo como obligatorio, tenía un buscador que al escribir escondía
todas las filas, abría las órdenes de otra sucursal escribiendo su número y se entregaba llamándose «Mi Negocio».
Todo se mira leyendo el código, y ante la duda no se dice nada.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

from .base_negocio import ORIGEN
from .permisos_pantalla import ETIQUETA, ROL_EN_JS, Pantallas, guardas_de, roles_en, todos_los_roles
from .proyecto import archivos, relativa
from .sin_pantalla import direccion_de, rutas_de, sale_en

HTML = (".html", ".htm", ".jinja", ".jinja2", ".j2")
JINJA = re.compile(r"\{\{.*?\}\}|\{%.*?%\}|\{#.*?#\}|<!--.*?-->", re.DOTALL)
_DENTRO = r"""((?:"[^"]*"|'[^']*'|[^<>"'])*)"""  # los atributos de una etiqueta, con Jinja ya tapado
FORMULARIO = re.compile(rf"<form\b{_DENTRO}>(.*?)</form>", re.IGNORECASE | re.DOTALL)
CONTROL = re.compile(rf"<(input|textarea|select)\b{_DENTRO}>", re.IGNORECASE)
NO_SE_ESCRIBE = {"checkbox", "radio", "hidden", "submit", "button", "file", "color", "range", "image", "reset"}
TEXTO_LIBRE = re.compile(r"descripcion|diagnostico|observaci|comentario|sintoma|(?:^|_)notas?(?:$|_)", re.IGNORECASE)
TEXTO_CORTO = 500  # un límite mayor no se alcanza escribiendo
SI_NO_HAY = re.compile(r"""(?:\belse\b|\bor\b|default\(|\bd\()\s*(?:"([^"]*)"|'([^']*)'|([\w.\[\]]+))""")  # lo que trae si no hay dato
FALLAN_VACIOS = ("numero", "positivo", "dinero", "identificador", "opcion", "fecha")  # de nucleo/formulario.py, si siguen igual
ASIGNA = re.compile(r"""^[ \t]*["']?((?:--)?[A-Za-z_][\w.-]*)["']?[ \t]*(?:=(?!=)|:)[ \t]*(\S.*?)[ \t]*$""", re.MULTILINE)


def _leer(p: Path) -> str:
    try:
        return p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _linea(texto: str, donde: int) -> int:
    return texto.count("\n", 0, donde) + 1


# --- formularios: lo que el servidor exige y la pantalla no dice (F10 y F15) ---

def _tapar(t: str) -> str:
    """Las expresiones de Jinja como \\x01, sus órdenes como \\x02 y los comentarios en blanco, sin mover nada de sitio."""
    return JINJA.sub(lambda m: {"{{": "\x01", "{%": "\x02"}.get(m[0][:2], " ") * len(m[0]), t)


def _atributo(attrs: str, nombre: str) -> str | None:
    m = re.search(rf"""(?<![\w-]){nombre}\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'>]+))""", attrs, re.IGNORECASE)
    return next(g for g in m.groups() if g is not None) if m else None


def _tiene(attrs: str, palabra: str) -> bool:
    return bool(re.search(rf"(?<![\w-]){palabra}(?![\w-])", attrs, re.IGNORECASE))


def _formularios(t: str):
    """(atributos, cuerpo, controles) de cada <form method="post">; cada control es (etiqueta, nombre, atributos, sitio, resto)."""
    tapado = _tapar(t)
    for f in FORMULARIO.finditer(tapado):
        attrs, cuerpo = t[f.start(1):f.end(1)], t[f.start(2):f.end(2)]
        if (_atributo(attrs, "method") or "").lower() != "post" or "formaction" in cuerpo:
            continue
        controles = []
        for c in CONTROL.finditer(tapado, f.start(2), f.end(2)):
            suyos = t[c.start(2):c.end(2)]
            nombre = _atributo(suyos, "name")
            if nombre and re.fullmatch(r"\w+", nombre) and "\x01" not in re.sub(r""""[^"]*"|'[^']*'""", "", c[2]):
                controles.append((c[1].lower(), nombre, suyos, c.start(), t[c.end():f.end(2)]))  # {{ atributos }}: no se sabe
        yield attrs, cuerpo, controles


def _pinta(f: ast.AST, plantilla: Path) -> bool:
    return any(isinstance(n, ast.Constant) and isinstance(n.value, str) and n.value.lower().endswith(HTML) and sale_en(plantilla, n.value)
               for n in ast.walk(f))


def _destinos(attrs: str, plantilla: Path, envios: list, paginas: list) -> list[ast.AST]:
    """Las funciones que reciben ese formulario."""
    accion = (_atributo(attrs, "action") or "").strip()
    if accion:
        m = re.search(r"""url_for\(\s*["']([\w.]+)["']""", accion)
        if m:
            halladas = [r for r in envios if r.nombre == m[1] or m[1].startswith(".") and r.nombre.endswith(m[1])]
        else:
            halladas = [] if "{" in accion else [r for r in envios if direccion_de(r.regla, r.de_la_app).search(accion)]
        funciones = list({id(r.funcion): r.funcion for r in halladas}.values())
        return funciones if len(funciones) == 1 else []
    pintan = [r for r in (*envios, *paginas) if _pinta(r.funcion, plantilla)]  # sin action: a la dirección que lo enseñó
    return list({id(e.funcion): e.funcion for r in pintan for e in envios
                 if e.funcion is r.funcion or (e.donde, e.regla) == (r.donde, r.regla)}.values())


def _sin_docstring(f: ast.AST) -> str:
    cuerpo = f.body[1:] if f.body and isinstance(f.body[0], ast.Expr) and isinstance(f.body[0].value, ast.Constant) else f.body
    return ast.dump(ast.Module(body=cuerpo, type_ignores=[])) + str([a.arg for a in f.args.args])


def _validadores(arboles: dict[Path, ast.AST]) -> dict[str, dict]:
    """Las funciones de casa que rechazan lo que llega: cuáles cortan por largo y cuáles no admiten el vacío."""
    try:
        base = {f.name: _sin_docstring(f) for f in ast.parse(_leer(ORIGEN / "nucleo" / "formulario.py")).body if isinstance(f, ast.FunctionDef)}
    except SyntaxError:
        base = {}
    res: dict[str, dict] = {}
    repetidas = set()
    for arbol in arboles.values():
        for f in arbol.body:
            if not isinstance(f, ast.FunctionDef):
                continue
            params = [a.arg for a in f.args.args]
            defectos = {p: d.value for p, d in zip(params[len(params) - len(f.args.defaults):], f.args.defaults) if isinstance(d, ast.Constant)}
            rechazos = [ast.unparse(n.test) for n in ast.walk(f) if isinstance(n, ast.If)
                        and any(isinstance(x, ast.Raise) for s in n.body for x in ast.walk(s))]
            limita = isinstance(defectos.get("maximo"), int) and any(re.search(r"\blen\(\w+\) > maximo\b", c) for c in rechazos)
            exige = "obligatorio" if defectos.get("obligatorio") is True and any(re.fullmatch(r"obligatorio and (?:\(?not \w+\)?)", c) for c in rechazos) \
                else ("vacio" if "vacio" in params else "siempre") if f.name in FALLAN_VACIOS and base.get(f.name) == _sin_docstring(f) else None
            if limita or exige:
                if f.name in res:
                    repetidas.add(f.name)
                res[f.name] = {"params": params, "maximo": defectos.get("maximo") if limita else None, "exige": exige}
    return {n: v for n, v in res.items() if n not in repetidas}


def _leido(e: ast.AST, alias: set[str]) -> tuple[str, bool] | None:
    """(campo, hay otro valor si llega vacío) cuando `e` es lo que llega en un campo, sin más que recortes."""
    respaldo = False
    while True:
        if isinstance(e, ast.BoolOp) and isinstance(e.op, ast.Or):
            respaldo |= any(not (isinstance(x, ast.Constant) and x.value in ("", None)) for x in e.values[1:])
            e = e.values[0]
        elif isinstance(e, ast.Call) and isinstance(e.func, ast.Attribute) and e.func.attr in ("strip", "lower", "upper", "title", "capitalize"):
            e = e.func.value
        else:
            break
    if isinstance(e, ast.Call) and isinstance(e.func, ast.Attribute) and e.func.attr == "get" and e.args:
        de, campo = e.func.value, e.args[0]
    elif isinstance(e, ast.Subscript):
        de, campo = e.value, e.slice
    else:
        return None
    es_formulario = ast.unparse(de) == "request.form" or isinstance(de, ast.Name) and de.id in alias
    return (campo.value, respaldo) if es_formulario and isinstance(campo, ast.Constant) and isinstance(campo.value, str) else None


def _siempre(cuerpo: list):
    """Las órdenes que se ejecutan en cualquier envío: fuera de todo `if` (menos el de «es un POST») y de todo bucle."""
    for s in cuerpo:
        if isinstance(s, ast.Try):
            if not any(isinstance(x, ast.Assign) for h in s.handlers for x in ast.walk(h)):  # un `except` que pone otro valor
                yield from _siempre(s.body)
        elif isinstance(s, (ast.With, ast.AsyncWith)):
            yield from _siempre(s.body)
        elif isinstance(s, ast.If):
            if re.fullmatch(r"request\.method (?:== 'POST'|!= 'GET')", ast.unparse(s.test)):
                yield from _siempre(s.body)
        elif not isinstance(s, (ast.For, ast.AsyncFor, ast.While, ast.Match, ast.FunctionDef)):
            yield s


def _sin_condicion(n: ast.AST):
    yield n
    if isinstance(n, (ast.IfExp, ast.ListComp, ast.SetComp, ast.GeneratorExp, ast.DictComp, ast.Lambda)):
        return
    for hijo in (n.values[:1] if isinstance(n, ast.BoolOp) else ast.iter_child_nodes(n)):
        yield from _sin_condicion(hijo)


def _campos(f: ast.AST, validadores: dict) -> tuple[dict[str, int], dict[str, str]]:
    """De lo que recibe la función: {campo: letras que admite} y {campo: validador que lo rechaza vacío}."""
    alias, asignados = set(), {}
    for n in ast.walk(f):
        if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name):
            asignados.setdefault(n.targets[0].id, []).append(n.value)
            if ast.unparse(n.value) == "request.form":
                alias.add(n.targets[0].id)
    seguras = {id(x) for s in _siempre(f.body) for x in _sin_condicion(s)}
    limites, a_veces, exigidos = {}, {}, {}
    for c in ast.walk(f):
        if not isinstance(c, ast.Call) or not c.args:
            continue
        v = validadores.get(getattr(c.func, "id", None) or (c.func.attr if isinstance(c.func, ast.Attribute)
                            and ast.unparse(c.func.value).endswith("formulario") else None))
        valor = c.args[0]
        if isinstance(valor, ast.Name) and len(asignados.get(valor.id, [])) == 1:
            valor = asignados[valor.id][0]
        hallado = v and _leido(valor, alias)
        if not hallado:
            continue
        campo, respaldo = hallado

        def dado(param: str, c=c, v=v):
            i = v["params"].index(param)
            return next((k.value for k in c.keywords if k.arg == param), c.args[i] if len(c.args) > i else None)

        if v["maximo"]:
            puesto = dado("maximo")
            limite = v["maximo"] if puesto is None else puesto.value if isinstance(puesto, ast.Constant) else None
            if isinstance(limite, int) and id(c) in seguras:
                limites[campo] = min(limite, limites.get(campo, limite))
            elif isinstance(limite, int):  # cada rama de un `if` corta por lo suyo: el campo puede dejar lo que admita la más amplia
                a_veces[campo] = max(limite, a_veces.get(campo, limite))
        if v["exige"] and id(c) in seguras and not respaldo:
            puesto = dado(v["exige"]) if v["exige"] != "siempre" else None
            if puesto is None or isinstance(puesto, ast.Constant) and puesto.value is {"obligatorio": True, "vacio": None}[v["exige"]]:
                exigidos[campo] = getattr(c.func, "id", None) or c.func.attr
    return {**a_veces, **limites}, exigidos


def _formularios_mal(raiz: Path, arboles: dict[Path, ast.AST], pantallas: dict[Path, str], inf) -> None:
    validadores = _validadores(arboles)
    if not validadores:
        return
    envios, paginas = rutas_de(arboles), rutas_de(arboles, lecturas=True)
    todo = "\n".join(pantallas.values())
    pone_largo = re.search(r"""\.maxLength\s*=|\battr\(\s*["']maxlength|setAttribute\(\s*["']maxlength""", todo, re.IGNORECASE)
    pone_obliga = re.search(r"""\.required\s*=|\b(?:attr|prop)\(\s*["']required|setAttribute\(\s*["']required""", todo)
    largos: list[str] = []  # m4332: un error por plantilla eran 6 de 12, delante del de acceso entre sucursales
    for p, t in pantallas.items():
        if p.suffix.lower() not in HTML:
            continue
        cortos: dict[str, tuple[int, int, str]] = {}
        sin_marca: dict[str, int] = {}
        ceros: dict[str, int] = {}
        pasados: dict[str, tuple[int, int, str]] = {}
        for attrs, _, controles in _formularios(t):
            funciones = _destinos(attrs, p, envios, paginas)
            if not funciones:
                continue
            leidos = [_campos(f, validadores) for f in funciones]
            nombres = [c[1] for c in controles]
            for etiqueta, nombre, suyos, sitio, resto in controles:
                tipo = (_atributo(suyos, "type") or "text").lower()
                if nombres.count(nombre) > 1 or tipo in NO_SE_ESCRIBE or _tiene(suyos, "disabled") or _tiene(suyos, "readonly"):
                    continue
                limites = [li[nombre] for li, _ in leidos if nombre in li]
                largo = etiqueta == "textarea" or etiqueta == "input" and tipo == "text" and TEXTO_LIBRE.search(nombre)
                if largo and limites and not pone_largo:
                    limite, puesto = min(limites), _atributo(suyos, "maxlength")
                    if limite <= TEXTO_CORTO and (not _tiene(suyos, "maxlength") or str(puesto).isdigit() and int(puesto) > limite):
                        cortos[nombre] = (_linea(t, sitio), limite, puesto or "sin límite")
                deja = str(_atributo(suyos, "maxlength"))  # m4333: maxlength="200" y el servidor cortaba en 120
                if etiqueta == "input" and tipo in ("text", "search", "tel", "email", "url", "password") and nombre not in cortos \
                        and limites and not pone_largo and deja.isdigit() and int(deja) > min(limites):
                    pasados[nombre] = (_linea(t, sitio), min(limites), deja)
                if _tiene(suyos, "required") or pone_obliga or _tiene(attrs, "novalidate") or not all(nombre in ex for _, ex in leidos):
                    continue
                if etiqueta == "select" and not re.search(r"""<option\b[^>]*\bvalue\s*=\s*(?:""|'')""", resto.split("</select>")[0]):
                    continue
                trae = resto.split("</textarea>")[0].strip() if etiqueta == "textarea" else (_atributo(suyos, "value") or "")
                if "{" in trae:  # en el formulario de uno nuevo sale lo de «si no hay dato»
                    otro = SI_NO_HAY.search(trae)
                    trae = next((g for g in otro.groups() if g is not None), "") if otro else ""
                if trae.strip() == "0" and any(ex[nombre] == "positivo" for _, ex in leidos):
                    ceros[nombre] = _linea(t, sitio)
                elif not trae.strip():
                    sin_marca[nombre] = _linea(t, sitio)
        rel = relativa(p, raiz)
        if cortos:
            cuales = ", ".join(f"«{n}» (el servidor admite {tope}, el campo {deja if deja == 'sin límite' else 'deja ' + deja})"
                               for n, (_, tope, deja) in cortos.items())
            largos.append(f"{rel}:{min(li for li, _, _ in cortos.values())}: {cuales}")
        for nombre, (linea, tope, deja) in pasados.items():
            inf.avisos.append(f"{rel}:{linea}: «{nombre}» deja escribir {deja} letras pero el servidor admite {tope}: al guardar uno más largo "
                              f"sale un error. Pon maxlength=\"{tope}\" o sube el límite en el servidor (maximo={deja})")
        if sin_marca:
            inf.avisos.append(f"{rel}:{min(sin_marca.values())}: el servidor rechaza vacío {', '.join(f'«{n}»' for n in sin_marca)} y el campo "
                              "no lo dice: el error sale al guardar. Añade `required` a cada uno")
        if ceros:
            inf.avisos.append(f"{rel}:{min(ceros.values())}: {', '.join(f'«{n}»' for n in ceros)} sale con un 0 que el servidor rechaza (tiene "
                              "que ser mayor que cero): quita ese 0 y pon `required`, o acepta el 0 en el servidor")
    if largos:
        mas = f" y {len(largos) - 10} plantillas más" if len(largos) > 10 else ""
        inf.errores.append(f"{'; '.join(largos[:10])}{mas}: al guardar un texto más largo sale un error y lo escrito se puede perder. Pon en "
                           "cada campo `maxlength` con lo que admite el servidor; si es un texto largo, súbelo en el servidor (p. ej. "
                           "`maximo=500`) y pon el mismo en `maxlength`")


# --- lo que el dueño no ve aunque su ruta le deje (m4333) ---

ENVIA = re.compile(rf"<form\b{_DENTRO}>", re.IGNORECASE)
PREGUNTA_EL_ROL = re.compile(r"\brole?\s*(?:==|!=|in\b|not\s+in\b)")


def _condiciones(t: str, donde: int) -> str:
    """Los {% if %} (con sus elif y else) que rodean ese punto."""
    pila: list[str] = []
    for m in ETIQUETA.finditer(t, 0, donde):
        if m[1] == "if":
            pila.append(m[2])
        elif m[1] == "endif" and pila:
            pila.pop()
        elif m[1] in ("elif", "else") and pila:
            pila[-1] += m[2]
    return " ".join(pila)


def _sin_el_dueno(raiz: Path, arboles: dict[Path, ast.AST], pantallas: dict[Path, str], inf) -> None:
    guardas = guardas_de(arboles)
    todos = todos_los_roles(arboles, pantallas, guardas) | {"admin"}
    if len(todos) < 2 or any(ROL_EN_JS.search(re.sub(r"\{%.*?%\}", "", t, flags=re.DOTALL)) for t in pantallas.values()):
        return  # el rol lo mira el JavaScript
    ventanas = Pantallas(arboles, pantallas, todos, guardas)
    a_la_vista: set[int] = set()  # rutas a las que el dueño llega desde algún formulario
    ocultos: list[tuple[Path, int, set[str], set[int]]] = []
    for p, t in ventanas.textos.items():
        llegan = ventanas.quien_ve(p)
        for m in ENVIA.finditer(_tapar(t)):
            attrs = t[m.start(1):m.end(1)]
            if (_atributo(attrs, "method") or "").lower() != "post":
                continue
            rutas = ventanas.destinos(_atributo(attrs, "action") or "", "POST")
            quien, dice = roles_en(ventanas.tramos[p], m.start())
            ids = {id(r.funcion) for r, _ in rutas}
            if quien is None or "admin" in quien:
                a_la_vista |= ids
                continue
            cuando = _condiciones(t, m.start())
            if dice and quien and rutas and llegan and "admin" in llegan and PREGUNTA_EL_ROL.search(cuando) \
                    and not re.search(r"admin|due[nñ]o", cuando) \
                    and all(permitidos and "admin" in permitidos for _, permitidos in rutas) \
                    and not any(re.search(r"""["']admin["']""", ast.unparse(n)) for r, _ in rutas for n in r.funcion.body):
                ocultos.append((p, _linea(t, m.start()), quien, ids))
    por_pantalla: dict[str, list[str]] = {}
    for p, linea, quien, ids in ocultos:
        if not ids & a_la_vista:
            rel = relativa(p, raiz)
            roles = " y ".join(f"«{r}»" for r in sorted(quien))
            por_pantalla.setdefault(rel, []).append(f"{rel}:{linea} (solo {roles})")
    for sitios in por_pantalla.values():
        inf.aviso_arriba(f"El dueño (admin) no ve formularios que su ruta sí le deja usar: {', '.join(sitios[:6])}. Añade 'admin' a la "
                         "lista de roles del {% if %} que los rodea, p. ej. current_user.rol in ('admin', 'gerente')")


# --- el buscador que compara minúsculas con lo que viene tal cual (R13) ---

def _comparados(js: str) -> set[str]:
    """Los `data-*` que se comparan tal como vienen con algo pasado a minúsculas."""
    if "toLowerCase" not in js:
        return set()
    bajas = set(re.findall(r"\b(?:const|let|var)\s+(\w+)\s*=[^;\n]*\.toLowerCase\(\)", js))
    baja = rf"(?:(?:{'|'.join(map(re.escape, bajas))})\b|[\w.]+\.toLowerCase\(\))" if bajas else r"[\w.]+\.toLowerCase\(\)"
    compara = rf"(?:\s*\|\|\s*(?:\"\"|'')\s*\))?\s*\.\s*(?:includes|indexOf|startsWith|search)\(\s*{baja}"
    dato = r"""\.(?:dataset\.(\w+)|getAttribute\(\s*["']data-([\w-]+)["']\s*\))"""
    res = {m[1] and re.sub(r"[A-Z]", lambda x: "-" + x[0].lower(), m[1]) or m[2] for m in re.finditer(dato + compara, js)}
    for m in re.finditer(r"\b(?:const|let|var)\s+(\w+)\s*=\s*[\w.]+" + dato + r"""(?:\s*\|\|\s*(?:""|''))?\s*;""", js):
        if re.search(rf"(?<![\w.]){m[1]}{compara}", js):
            res.add(m[2] and re.sub(r"[A-Z]", lambda x: "-" + x[0].lower(), m[2]) or m[3])
    return res


# lo que escribe una persona y lleva mayúsculas; un estado o un campo armado para buscar ya suele venir en minúsculas
TEXTO_DE_PERSONA = re.compile(r"(?<![a-z])(?:nombre|apellido|cliente|placa|patente|matricula|titulo|descripcion|marca|modelo|contacto|correo|"
                              r"email|direccion|proveedor|producto|empleado|mecanico|propietario|paciente|mascota)s?(?![a-z])", re.IGNORECASE)


def _buscadores_mal(raiz: Path, pantallas: dict[Path, str], inf) -> None:
    html = {p: t for p, t in pantallas.items() if p.suffix.lower() in HTML}
    guiones = [(p, t, None) for p, t in pantallas.items() if p.suffix.lower() == ".js"]
    guiones += [(p, m[1], p) for p, t in html.items() for m in re.finditer(r"<script\b[^>]*>(.*?)</script>", t, re.IGNORECASE | re.DOTALL)]
    for de, js, solo in guiones:
        for dato in sorted(_comparados(js)):
            marcas = {a for s in re.finditer(r"""querySelector(?:All)?\(\s*(["'`])(.*?)\1""", js)
                      for a in re.findall(r"\[data-([\w-]+)", s[2]) if a != dato}  # solo las tablas que ese guion filtra
            donde = []
            for p, t in html.items():
                if solo and p != solo or marcas and not any(re.search(rf"(?<![\w-])data-{a}(?![\w-])", t) for a in marcas):
                    continue
                for m in re.finditer(rf"""(?<![\w-])data-{dato}\s*=\s*"([^"]*)\"""", t):
                    if any(TEXTO_DE_PERSONA.search(e) and not re.search(r"lower|busc|(?:\bid|_id)\s*(?:\||$)|\|\s*(?:int|float|length)\b",
                                                                        e.strip()) for e in re.findall(r"\{\{(.*?)\}\}", m[1])):
                        donde.append(f"{relativa(p, raiz)}:{_linea(t, m.start())}")
                        break
            if donde:
                inf.errores.append(f"{', '.join(donde[:4])}: el buscador ({relativa(de, raiz)}) pasa a minúsculas lo que se escribe y compara "
                                   f"con data-{dato} tal como viene: la fila de un nombre con mayúsculas se esconde aunque coincida. Pon `.toLowerCase()` "
                                   "al leerlo en el JavaScript, o `|lower` en el dato de cada lista")


# --- el registro de otra sucursal, abierto por su número (R4) ---

def _tablas_con_sucursal(textos: list[str]) -> set[str]:
    res = set()
    for t in textos:
        res |= {m[1].lower() for m in re.finditer(r"ALTER\s+TABLE\s+(\w+)\s+ADD\s+(?:COLUMN\s+)?sucursal_id\b", t, re.IGNORECASE)}
        for m in re.finditer(r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?(\w+)\s*\(", t, re.IGNORECASE):
            abiertos, i = 1, m.end()
            while i < len(t) and abiertos:
                abiertos += {"(": 1, ")": -1}.get(t[i], 0)
                i += 1
            if re.search(r"(?:^|,)\s*sucursal_id\b", t[m.end():i], re.IGNORECASE):
                res.add(m[1].lower())
    return res


def _cadenas(n: ast.AST) -> str:
    return " ".join(c.value for c in ast.walk(n) if isinstance(c, ast.Constant) and isinstance(c.value, str))


POR_SUCURSAL = re.compile(r"\bsucursal_id\s*(?:=\s*[?:]|IN\s*\()", re.IGNORECASE)


def _mira_la_sucursal(f: ast.AST, rol: bool = True) -> bool:
    """¿Comprueba de alguna forma de quién es lo que toca? Ante cualquier señal, sí. Pedir la sucursal para guardarla no es mirarla,
    y en un decorador (`rol=False`) tampoco mirar el rol, que es lo que hace `exige`."""
    por_rol = r"|\.rol\b|\bes_admin\b|\bis_admin\b" if rol else ""
    for n in ast.walk(f):
        if isinstance(n, ast.Call) and re.search(r"(?:mi_|verificar_|validar_|comprobar_|exigir_|es_de_|puede_)\w*(?:sucursal|local|ver)\b",
                                                 ast.unparse(n.func), re.IGNORECASE):
            return True
        if isinstance(n, ast.Compare) and re.search("sucursal" + por_rol, ast.unparse(n)):
            return True
        if isinstance(n, ast.Attribute) and n.attr == "sucursal_id":
            return True
    return bool(POR_SUCURSAL.search(_cadenas(f)))


def _viene(e: ast.AST, sucios: set[str]) -> bool:
    if isinstance(e, ast.Call) and getattr(e.func, "id", None) in ("int", "str") and len(e.args) == 1:
        e = e.args[0]
    return isinstance(e, ast.Name) and e.id in sucios


def _por_numero(f: ast.AST, sucios: set[str], tablas: set[str]):
    """(tabla, cambia) de las órdenes SQL que buscan solo por el id que llega en la dirección."""
    for c in ast.walk(f):
        if not (isinstance(c, ast.Call) and len(c.args) >= 2 and isinstance(c.args[0], ast.Constant) and isinstance(c.args[0].value, str)
                and isinstance(c.args[1], (ast.Tuple, ast.List))):
            continue
        sql = c.args[0].value
        m = re.match(r"\s*(SELECT\b.*?\bFROM|UPDATE|DELETE\s+FROM)\s+(\w+)(?:\s+(?:AS\s+)?(?!(?:WHERE|SET|JOIN|LEFT|INNER|ORDER)\b)([A-Za-z_]\w*))?",
                     sql, re.IGNORECASE | re.DOTALL)
        donde = re.search(r"\bWHERE\b", sql, re.IGNORECASE)
        if not m or not donde or m[2].lower() not in tablas or len(re.findall(r"\bSELECT\b", sql, re.IGNORECASE)) > 1 \
                or re.search(r"\bsucursal_id\b", sql[donde.end():]):
            continue
        ident = re.compile(rf"(?:\b{m[3] or m[2]}\.|(?<![\w.]))id\s*=\s*\?", re.IGNORECASE).search(sql, donde.end())
        if ident:
            i = sql.count("?", 0, ident.end()) - 1
            if i < len(c.args[1].elts) and _viene(c.args[1].elts[i], sucios):
                yield m[2].lower(), not m[1].upper().startswith("SELECT")


def _se_filtra(tabla: str, cadenas: list[str]) -> bool:
    """¿Alguna consulta de la función filtra ESA tabla por sucursal? El filtro de un JOIN es de su tabla, no de las unidas."""
    junto = " ".join(cadenas)  # una consulta se arma a trozos: `+= " AND o.sucursal_id = ?"`
    alias = {tabla, *(a.lower() for a in re.findall(
        rf"\b(?:FROM|JOIN|UPDATE)\s+{tabla}\s+(?:AS\s+)?(?!(?:WHERE|SET|JOIN|LEFT|INNER|ON|ORDER|GROUP)\b)([A-Za-z_]\w*)", junto, re.IGNORECASE))}
    filtro = re.compile(r"(?:\b(\w+)\.)?" + POR_SUCURSAL.pattern, re.IGNORECASE)
    if any(m[1] and m[1].lower() in alias for m in filtro.finditer(junto)):
        return True
    return any({x.lower() for x in re.findall(r"\b(?:FROM|JOIN|UPDATE)\s+(?!SET\b)(\w+)", q, re.IGNORECASE)} == {tabla}
               and any(not m[1] for m in filtro.finditer(q)) for q in (*cadenas, junto))  # sin prefijo: solo si no hay otra tabla


def _solo_del_jefe(d: ast.expr) -> bool:
    """El decorador ya deja fuera a quien es de una sucursal: `exige()`, `exige("admin")`, `@solo_admin`."""
    llamada = isinstance(d, ast.Call)
    nombre = ast.unparse(d.func if llamada else d)
    roles = [getattr(a, "value", None) for a in d.args] if llamada else []
    if roles:  # con "admin" entre otros entra también quien no lo es
        return all(r in ("admin", "duenio", "dueño") for r in roles)
    return bool(llamada and nombre.split(".")[-1] == "exige" or re.search(r"sucursal|_local\b|admin|due[nñ]o", nombre))


def _otra_sucursal(raiz: Path, arboles: dict[Path, ast.AST], sql: list[str], inf) -> None:
    propio = "\n".join([*sql, *(_cadenas(a) for a in arboles.values())])
    de_la_base = _tablas_con_sucursal([_leer(p) for p in ORIGEN.rglob("*.sql")])
    todas = [f for a in arboles.values() for f in ast.walk(a) if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))]
    textos = [[c.value for c in ast.walk(f) if isinstance(c, ast.Constant) and isinstance(c.value, str)] for f in todas]
    tablas = {t for t in _tablas_con_sucursal([propio]) - de_la_base  # y que el programa las filtre por sucursal en algún sitio
              if any(_se_filtra(t, x) for x in textos)}
    if not tablas or any(any("before_request" in ast.unparse(d) for d in f.decorator_list) and re.search(r"sucursal|mi_local", ast.unparse(f))
                         and f.name not in ("proteger",) for f in todas):
        return
    defs: dict[str, list] = {}
    for p, a in arboles.items():
        for f in a.body:
            if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef)):
                defs.setdefault(f.name, []).append((p, f))

    def a_quien(p: Path, llamada: ast.expr):
        if isinstance(llamada, ast.Name):
            hay = defs.get(llamada.id, [])
            suyas = [x for x in hay if x[0] == p] or hay
        elif isinstance(llamada, ast.Attribute) and isinstance(llamada.value, ast.Name):
            suyas = [x for x in defs.get(llamada.attr, []) if x[0].stem == llamada.value.id]
        else:
            suyas = []
        return suyas[0] if len(suyas) == 1 else None

    def alcance(p: Path, f: ast.AST, sucios: set[str], nivel: int, vistas: set[int]):
        sucios = sucios | {n.targets[0].id for n in ast.walk(f) if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name)
                           and _viene(n.value, sucios)}
        yield f, sucios
        for c in (n for s in f.body for n in ast.walk(s)) if nivel < 3 else ():  # los decoradores no
            hallada = isinstance(c, ast.Call) and a_quien(p, c.func)
            if hallada and id(hallada[1]) not in vistas:
                vistas.add(id(hallada[1]))
                params = [a.arg for a in hallada[1].args.args]
                pasan = {params[i] for i, a in enumerate(c.args[:len(params)]) if _viene(a, sucios)}
                yield from alcance(hallada[0], hallada[1], pasan | {k.arg for k in c.keywords if _viene(k.value, sucios)}, nivel + 1, vistas)

    ayuda = "`de_mi_sucursal(registro)` de vistas" if "de_mi_sucursal" in defs else "compara su sucursal_id con la del usuario y responde 404"
    nombres_base: dict[Path, set[str]] = {}
    halladas: dict[tuple[Path, str], dict[str, tuple[int, bool]]] = {}
    for r in (*rutas_de(arboles), *rutas_de(arboles, lecturas=True)):
        datos = set(re.findall(r"<(?:[^<>:]+:)?(\w+)>|\{(\w+)\}", r.regla))
        sucios = {a or b for a, b in datos}
        marcas = r.funcion.decorator_list
        if not sucios or any(_solo_del_jefe(d) for d in marcas):
            continue
        propias = [a_quien(r.donde, d.func if isinstance(d, ast.Call) else d) for d in marcas]
        if any(x and _mira_la_sucursal(x[1], rol=False) for x in propias):  # `@propia`, que compara la sucursal
            continue
        if r.donde not in nombres_base:
            original = ORIGEN / relativa(r.donde, raiz)
            nombres_base[r.donde] = set(re.findall(r"^\s*def (\w+)", _leer(original), re.MULTILINE)) if original.is_file() else set()
        if r.funcion.name in nombres_base[r.donde]:
            continue
        nodos = list(alcance(r.donde, r.funcion, sucios, 0, {id(r.funcion)}))
        if any(_mira_la_sucursal(f) for f, _ in nodos):
            continue
        for f, s in nodos:
            for tabla, cambia in _por_numero(f, s, tablas):
                antes = halladas.setdefault((r.donde, tabla), {}).get(r.funcion.name, (r.funcion.lineno, False))
                halladas[(r.donde, tabla)][r.funcion.name] = (r.funcion.lineno, antes[1] or cambia)
    for (p, tabla), rutas in halladas.items():
        cuales = ", ".join(f"{n}()" for n in list(rutas)[:4]) + (f" y {len(rutas) - 4} más" if len(rutas) > 4 else "")
        inf.errores.append(f"{relativa(p, raiz)}:{min(li for li, _ in rutas.values())}: {cuales} "
                           f"{'abren o cambian' if any(c for _, c in rutas.values()) else 'abren'} un registro de «{tabla}» por el número de la "
                           f"dirección sin mirar de qué sucursal es: quien trabaja en otra lo consigue escribiendo ese número. Al leerlo, {ayuda}")


# --- la entrega: el nombre y el README de la base (F9 y R9) ---

def _nombre_del_negocio(ruta: Path) -> str | None:
    try:
        arbol = ast.parse(_leer(ruta))
    except (SyntaxError, ValueError):
        return None
    return next((n.value.value for n in arbol.body if isinstance(n, ast.Assign) and isinstance(n.value, ast.Constant)
                 and any(getattr(t, "id", "") == "NOMBRE" for t in n.targets)), None)


def _sin_bautizar(raiz: Path, inf) -> None:
    """Un programa hecho sobre la base, con partes propias, que todavía se presenta como el ejemplo. Aviso y no error: el
    encargo puede no dar ningún nombre."""
    if not (raiz / "nucleo" / "formulario.py").is_file() or not (raiz / "negocio.py").is_file():
        return
    propias = any(p.name != "__init__.py" for p in archivos(raiz / "propio", ".py")) \
        or any(not (ORIGEN / "plantillas" / p.name).is_file() for p in archivos(raiz / "plantillas", ".html"))
    if not propias:
        return
    faltan = []
    nombre = _nombre_del_negocio(raiz / "negocio.py")
    if nombre and nombre == _nombre_del_negocio(ORIGEN / "negocio.py"):
        faltan.append(f"negocio.py sigue con el nombre de ejemplo «{nombre}» (pon en NOMBRE el de este negocio, si el encargo lo dice, y revisa MONEDA)")
    readme = raiz / "README.md"
    if readme.is_file() and _leer(readme).split() == _leer(ORIGEN / "README.md").split():
        faltan.append("README.md es el de la base sin cambios (escribe qué hace este programa, sus roles y cómo se arranca)")
    if faltan:
        inf.aviso_arriba("Falta ponerle nombre a lo entregado: " + "; ".join(faltan))


def plantillas_mal(raiz: Path, base: Path, arboles: dict[Path, ast.AST], sql: list[str], pantallas: dict[Path, str], inf) -> None:
    _formularios_mal(raiz, arboles, pantallas, inf)
    _sin_el_dueno(raiz, arboles, pantallas, inf)
    _buscadores_mal(raiz, pantallas, inf)
    _otra_sucursal(raiz, arboles, sql, inf)
    if base == raiz:
        _sin_bautizar(raiz, inf)


# --- un paso dado por hecho después de un `editar` que no entró (paso_hecho) ---

def _asignaciones(t: str) -> dict[str, list[str]]:
    res: dict[str, list[str]] = {}
    for m in ASIGNA.finditer(t.replace("\r", "")):  # lo que se va a escribir lleva los finales del archivo
        res.setdefault(m[1], []).append(re.sub(r"\s+(?:#|//)[^\"']*$", "", m[2]).rstrip(",; "))
    return res


def cambios_pedidos(buscar: str, reemplazar: str) -> list[tuple[str, str, str]]:
    """(nombre, valor de antes, valor nuevo) de lo que un `editar` quería cambiar."""
    antes, despues = _asignaciones(buscar), _asignaciones(reemplazar)
    return [(k, v[0], despues[k][0]) for k, v in antes.items() if len(v) == 1 and len(despues.get(k, [])) == 1 and despues[k][0] != v[0]]


def quitar_hechos(fallidos: list[tuple[Path, list]], contenido: str) -> list[tuple[Path, list]]:
    """Lo que un archivo escrito después ya pone: el `editar` que falló iba a otro sitio."""
    hay = _asignaciones(contenido)
    quedan = ((p, [c for c in cambios if c[2] not in hay.get(c[0], [])]) for p, cambios in fallidos)
    return [(p, cambios) for p, cambios in quedan if cambios]


def aviso_sin_hacer(fallidos: list[tuple[Path, list]], raiz: Path) -> str:
    """De los `editar` que fallaron, lo que sigue como estaba."""
    faltan: dict[str, str] = {}
    for p, cambios in fallidos:
        hay = _asignaciones(_leer(p))
        for nombre, antes, _ in cambios:
            if hay.get(nombre) == [antes]:
                faltan[f"{relativa(p, raiz)}: {nombre}"] = antes[:60]
    if not faltan:
        return ""
    cuales = "; ".join(f"{k} sigue siendo {v}" for k, v in list(faltan.items())[:3])
    return f"\nOJO: un `editar` falló y ese cambio no está en el archivo ({cuales}). Comprueba si hacía falta y, si sí, hazlo antes de seguir."
