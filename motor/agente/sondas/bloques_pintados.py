"""Lo carga web_arranque con el Python del proyecto: apunta qué bloques de Jinja se pintan de verdad y cuáles de cada plantilla no lo harían.

m4325 (r13): base.html pintaba {% block content %} solo sin sesión y {% block page_content %} con ella; las hijas rellenaban content y, con la
sesión abierta, casi todas las pantallas salían con solo el menú. Jinja tira sin avisar lo escrito en un bloque que nadie pinta.

Salida: «WEB_PINTADO {hoja, bloque, sesion}» por cada bloque que se pinta y «WEB_HIJA {...}» por cada plantilla servida que extiende otra (lo lee
agente/bloques_tirados.py)."""
import json
import re

import flask
from jinja2 import nodes

CUERPO = re.compile(r"(?i)<(?:div|table|form|section|article|main|ul|ol|canvas|fieldset)\b")
# se ven aunque no lleven texto dentro
SIN_TEXTO = re.compile(r"(?i)<(?:img|select|textarea|button|iframe|video|svg)\b|<input\b(?![^<>]*\bhidden\b)")
MARCO = re.compile(r"(?i)<(?:html|body)\b|<(?:aside|nav)\b[^>]*(?:sidebar|navbar|menu|topbar)")  # el bloque trae su menú o la página entera
MARCO_INCLUIDO = re.compile(r"(?i)nav|sidebar|menu")
SESION = re.compile(r"(?i)^(?:g|current_user|session|sesion|user|usuario|logged_?in|logueado|is_authenticated|autenticado)$")
ROL = re.compile(r"(?i)admin|^rol|_rol|permis|staff|super|gerente|jefe")
CLAVE_DE_ENTRADA = re.compile(r"(?i)user|usuario|logged|logueado|empleado|^auth|^uid$"  # Flask-Login guarda _user_id
                              r"|^id$|^(?:admin|vendedor|cajer[oa])(?:_id)?$|^(?:rol|role|email|correo)$")


def _con_sesion() -> bool:
    """¿Ha entrado alguien en esta petición?"""
    try:
        return any(CLAVE_DE_ENTRADA.search(str(k)) for k in flask.session)
    except Exception:  # pintada fuera de una petición (un correo, una tarea)
        return False


def _con(nodo, tipo):
    return ([nodo] if isinstance(nodo, tipo) else []) + list(nodo.find_all(tipo))


def _sueltos(nodo):
    """Los bloques que no están dentro de otro bloque."""
    for hijo in nodo.iter_child_nodes():
        if isinstance(hijo, nodes.Block):
            yield hijo
        else:
            yield from _sueltos(hijo)


def _peso(bloque) -> tuple[bool, bool]:
    """(¿tiene etiquetas o un include que se echarían en falta?, ¿es cuerpo de pantalla, no un título o un script?)."""
    texto = re.sub(r"(?s)<!--.*?-->", "", "".join(t.data for t in bloque.find_all(nodes.TemplateData)))
    incluye = bool(list(bloque.find_all(nodes.Include)))
    sin_codigo = re.sub(r"(?is)<(script|style)\b.*?(?:</\1\s*>|$)", "", texto)
    return incluye or bool(re.search(r"<[A-Za-z]", texto)), incluye or bool(CUERPO.search(sin_codigo))


def _se_lee(bloque) -> bool:
    """¿Escribe algo que se lee en la pantalla (un h1, un párrafo, un dato, un control)? Un script, un estilo o el título de la pestaña no."""
    texto = "".join(n.data if isinstance(n, nodes.TemplateData) else "x" for s in bloque.find_all(nodes.Output) for n in s.nodes)
    texto = re.sub(r"(?is)<!--.*?-->|<(script|style|title)\b.*?(?:</\1\s*>|$)", "", texto)
    return bool(SIN_TEXTO.search(texto) or re.sub(r"<[^<>]*>", "", texto).strip())


def _fuera_de_la_vista(env, cadena: list) -> set[str]:
    """Bloques puestos dentro de <title> o de un atributo: lo que se escriba en ellos no es contenido de la pantalla."""
    nombres = set()
    for plantilla, _ in cadena:
        fuente = env.loader.get_source(env, plantilla)[0]
        for trozo in re.findall(r"(?is)<title\b[^>]*>.*?</title\s*>|<[A-Za-z][^<>]*>", fuente):
            nombres.update(re.findall(r"\{%[-+]?\s*block\s+(\w+)", trozo))
    return nombres


def _marco(bloque) -> bool:
    incluidos = [n.template.value for n in bloque.find_all(nodes.Include) if isinstance(n.template, nodes.Const)]
    return any(MARCO.search(t.data) for t in bloque.find_all(nodes.TemplateData)) or any(MARCO_INCLUIDO.search(str(n)) for n in incluidos)


def _cadena(env, nombre: str) -> list | None:
    """[(plantilla, árbol)] desde la servida hasta la raíz. None si no se puede saber: extends con variable o condicional, o plantillas de una
    librería."""
    cadena, vistas = [], set()
    while nombre:
        if nombre in vistas or len(cadena) >= 8:
            return None
        vistas.add(nombre)
        fuente, archivo, _ = env.loader.get_source(env, nombre)
        if "site-packages" in str(archivo or ""):
            return None
        arbol = env.parse(fuente)
        extiende = list(arbol.find_all(nodes.Extends))
        if extiende and (len(extiende) > 1 or extiende[0] not in arbol.body or not isinstance(extiende[0].template, nodes.Const)):
            return None
        cadena.append((nombre, arbol))
        nombre = extiende[0].template.value if extiende else None
    return cadena


def _de_sesion(prueba) -> bool:
    """¿La condición mira solo si se ha entrado? Una sobre el rol (comparar, es_admin) separa las pantallas a propósito."""
    if any(not (isinstance(c.expr, nodes.Const) and all(o.op in ("in", "notin") for o in c.ops)) for c in _con(prueba, nodes.Compare)):
        return False  # «'user_id' in session» sí es haber entrado; «current_user.rol == 'admin'» no
    nombres = [n.name for n in _con(prueba, nodes.Name)] + [n.attr for n in _con(prueba, nodes.Getattr)]
    textos = [c.value for c in _con(prueba, nodes.Const) if isinstance(c.value, str)]
    return not any(ROL.search(n) for n in nombres + textos) and any(SESION.match(n) for n in nombres)


def _otra_rama(arbol, nombre: str) -> list[str] | None:
    """Si el bloque está dentro de una rama de un «if» sobre la sesión, los bloques de las otras ramas."""
    for si in arbol.find_all(nodes.If):
        if not any(_de_sesion(p) for p in [si.test, *(e.test for e in si.elif_)]):
            continue
        ramas = [{b.name for n in rama for b in _con(n, nodes.Block)} for rama in (si.body, *(e.body for e in si.elif_), si.else_)]
        if any(nombre in r for r in ramas):
            otros = sorted({x for r in ramas if nombre not in r for x in r})
            if otros:
                return otros
    return None


def analizar(env, hoja: str) -> dict | None:
    cadena = _cadena(env, hoja)
    if not cadena or len(cadena) < 2:
        return None
    propios = {a.attr for _, arbol in cadena for a in arbol.find_all(nodes.Getattr)  # self.x() pinta un bloque aunque nadie más lo tenga
               if isinstance(a.node, nodes.Name) and a.node.name == "self"}
    cuerpos, visibles, huerfanos, otra_rama = set(), set(), [], {}
    fuera = _fuera_de_la_vista(env, cadena)
    for i, (plantilla, arbol) in enumerate(cadena[:-1]):
        antepasados = {b.name for _, a in cadena[i + 1:] for b in a.find_all(nodes.Block)}
        for bloque in _sueltos(arbol):
            visible, cuerpo = _peso(bloque)
            if cuerpo:
                cuerpos.add(bloque.name)
            se_lee = cuerpo or (bloque.name not in fuera and _se_lee(bloque))  # solo h1 y párrafos también es contenido (m4325)
            if se_lee:
                visibles.add(bloque.name)
            if bloque.name in propios or not visible:
                continue
            if bloque.name not in antepasados:
                huerfanos.append([plantilla, bloque.name, cadena[i + 1][0], cuerpo, sorted(antepasados), _marco(bloque)])
                continue
            for padre, arbol_padre in cadena[i + 1:]:
                if se_lee and (otros := _otra_rama(arbol_padre, bloque.name)):
                    otra_rama[bloque.name] = [padre, otros, _marco(bloque)]
    return {"hoja": hoja, "cuerpos": sorted(cuerpos), "visibles": sorted(visibles), "huerfanos": huerfanos, "otra_rama": otra_rama}


def vigilar(app) -> None:
    env, pintados, vistas = app.jinja_env, set(), set()

    def renderizada(remitente, template, context, **resto):
        hoja = template.name
        if not hoja or hoja in vistas:
            return
        vistas.add(hoja)
        try:
            dicho = analizar(env, hoja)
            if dicho:
                print("WEB_HIJA " + json.dumps(dicho), flush=True)
        except Exception:  # comprobar no debe romper la página
            pass

    def envolver(funcion, nombre):
        def bloque(contexto):
            par = (contexto.name, nombre, _con_sesion())
            if par not in pintados:
                pintados.add(par)
                print("WEB_PINTADO " + json.dumps({"hoja": par[0], "bloque": nombre, "sesion": par[2]}), flush=True)
            return funcion(contexto)
        return bloque

    class Vigilada(env.template_class):
        @classmethod
        def _from_namespace(cls, environment, namespace, globals):
            # también block_x: super() se busca con esa función en la lista de bloques, y sin cambiarla la página daría 500
            for n, f in list(namespace.get("blocks", {}).items()):
                namespace["blocks"][n] = namespace["block_" + n] = envolver(f, n)
            return super()._from_namespace(environment, namespace, globals)

    flask.template_rendered.connect(renderizada, app, weak=False)
    env.template_class = Vigilada
    if env.cache is not None:
        env.cache.clear()  # las ya cargadas no llevan la vigilancia
