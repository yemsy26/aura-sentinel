"""Arranca la web de un proyecto para recorrerla. Uso: python web_arranque.py app.py PUERTO
Se lanza sobre una copia del proyecto. Escucha solo en 127.0.0.1:PUERTO aunque el código diga otro puerto (Flask.run,
uvicorn.run y los servidores de socketserver/http.server), sin recarga automática ni depurador, y nada sale de la app:
ni el navegador (webbrowser, os.startfile) ni programas lanzados con start. Las trazas de los fallos salen por stderr.
Con Flask, antes de servir compila las plantillas del proyecto y avisa de las que no compilan (WEB_PLANTILLA)."""
import json
import os
import re
import runpy
import socketserver
import subprocess
import sys
import webbrowser

destino, PUERTO = os.path.abspath(sys.argv[1]), int(sys.argv[2])
os.chdir(os.path.dirname(destino))
sys.path.insert(0, os.path.dirname(destino))
sys.argv = [destino]
os.environ["PORT"] = str(PUERTO)
ABRE = re.compile(r"(?i)^\s*(?:start\b|explorer(?:\.exe)?\b|notepad(?:\.exe)?\b|excel(?:\.exe)?\b|"
                  r"cmd(?:\.exe)?\s+/[ck]\s+start\b|rundll32\b)")


def _nada(*a, **k):
    return True


if hasattr(os, "startfile"):
    os.startfile = _nada
webbrowser.open = webbrowser.open_new = webbrowser.open_new_tab = _nada
_sistema, _popen_init = os.system, subprocess.Popen.__init__
os.system = lambda orden: 0 if ABRE.search(str(orden)) else _sistema(orden)


def _popen_sin_abrir(self, args, *a, **k):
    if ABRE.search(args if isinstance(args, str) else " ".join(map(str, args))):
        args, k["shell"] = [sys.executable, "-c", "pass"], False
    _popen_init(self, args, *a, **k)


subprocess.Popen.__init__ = _popen_sin_abrir
_tcp_init = socketserver.TCPServer.__init__


def _tcp_en_el_puerto(self, direccion, *a, **k):
    _tcp_init(self, ("127.0.0.1", PUERTO), *a, **k)


socketserver.TCPServer.__init__ = _tcp_en_el_puerto
def _plantillas(app) -> None:
    """Compila cada plantilla del proyecto: una que no compila da 500 en cuanto una página la usa, y el recorrido puede
    no llegar a esa página (el detalle de una venta que aún no existe). Imprime 'WEB_PLANTILLA {json}' por cada una."""
    import jinja2
    env = app.jinja_env
    try:
        nombres = env.list_templates()
    except Exception:  # un cargador que no sabe listar
        return
    for nombre in nombres:
        try:
            fuente, archivo, _ = env.loader.get_source(env, nombre)
        except Exception:
            continue
        if not archivo or re.search(r"[\\/](?:site-packages|Lib)[\\/]", archivo):
            continue  # las de las librerías (Flask-Admin, Bootstrap...) no son del proyecto
        try:
            env.compile(fuente, nombre, archivo)
        except jinja2.TemplateSyntaxError as e:  # también TemplateAssertionError (filtro que no existe)
            print("WEB_PLANTILLA " + json.dumps({"plantilla": nombre, "linea": e.lineno, "error": e.message},
                                                ensure_ascii=False), flush=True)


def _variables(app) -> None:
    """Nombres que una plantilla lee del contexto y que ni el entorno ni un procesador de contexto definen: Jinja no da error por
    una variable sin definir (la lista sale vacía, el «if» es falso, el texto sale en blanco). Imprime 'WEB_VARIABLE {json}' por plantilla,
    con {nombre: {linea, uso}}; si no se puede saber qué da el contexto (un procesador falla), no imprime nada. Los nombres que la plantilla
    comprueba a propósito (`is defined`, `|default`) no salen. Qué rutas pasan esos nombres lo ve el motor leyendo las render_template."""
    from jinja2 import meta, nodes
    env = app.jinja_env
    try:
        nombres = env.list_templates()
    except Exception:
        return
    proveen = set(env.globals)
    try:
        with app.test_request_context():
            for lista in app.template_context_processors.values():
                for funcion in lista:
                    datos = funcion()
                    if not isinstance(datos, dict):
                        return
                    proveen.update(datos)
    except Exception:
        return
    subir = (nodes.Not, nodes.And, nodes.Or, nodes.Compare, nodes.Operand, nodes.Filter, nodes.Test, nodes.Concat, nodes.Neg)
    for nombre in nombres:
        try:
            fuente, archivo, _ = env.loader.get_source(env, nombre)
            if not archivo or re.search(r"[\\/](?:site-packages|Lib)[\\/]", archivo):
                continue
            arbol = env.parse(fuente, nombre, archivo)
            sin = meta.find_undeclared_variables(arbol) - proveen
        except Exception:  # una plantilla que no compila ya sale por su cuenta
            continue
        if not sin:
            continue
        padres = {}
        pila = [arbol]
        while pila:
            n = pila.pop()
            for hijo in n.iter_child_nodes():
                padres[id(hijo)] = n
                pila.append(hijo)
        a_proposito, usos, en_if = set(), {}, set()
        for n in arbol.find_all(nodes.Name):
            if n.name not in sin or n.ctx != "load":
                continue
            p = padres.get(id(n))
            if isinstance(p, nodes.Test) and p.name in ("defined", "undefined") or isinstance(p, nodes.Filter) and p.name in ("default", "d"):
                a_proposito.add(n.name)
                continue
            uso, hijo, p = "salida", n, padres.get(id(n))
            if isinstance(p, (nodes.Getattr, nodes.Getitem, nodes.Call)) and p.node is n:
                uso = "atributo"
            else:
                while p is not None and isinstance(p, subir):
                    hijo, p = p, padres.get(id(p))
                if isinstance(p, nodes.For) and p.iter is hijo:
                    uso = "for"
                elif isinstance(p, (nodes.If, nodes.CondExpr)) and p.test is hijo:
                    uso = "if"
                    en_if.add(n.name)
            orden = ("salida", "if", "for", "atributo")
            previo = usos.get(n.name)
            if previo is None or orden.index(uso) > orden.index(previo["uso"]):
                usos[n.name] = {"linea": previo["linea"] if previo else n.lineno, "uso": uso}
        for k in en_if:  # `x.algo if x else ''`: el atributo solo se lee si x existe
            if usos.get(k, {}).get("uso") == "atributo":
                usos[k]["uso"] = "if"
        usos = {k: v for k, v in usos.items() if k not in a_proposito}
        if usos:
            print("WEB_VARIABLE " + json.dumps({"plantilla": nombre, "nombres": usos}, ensure_ascii=False), flush=True)


SIN_BARRIDO = re.compile(r"(?i)logout|logoff|salir|cerrar.?sesion|shutdown|reset|restaur|vaciar|wipe|drop|init.?db|inicializ")
PETICION = r"request\.(?:form|args|values|json|get_json\([^)]*\))"


def _rutas(app):
    """Una línea WEB_RUTAS con las rutas de la web y los campos que lee el código de cada una (m4321: barrido de valores raros)."""
    import inspect
    rutas = []
    for regla in app.url_map.iter_rules():
        if len(rutas) >= 200:
            break
        vista = app.view_functions.get(regla.endpoint)
        metodos = sorted(set(regla.methods or ()) - {"HEAD", "OPTIONS"})
        if vista is None or not metodos or regla.endpoint == "static" or SIN_BARRIDO.search(regla.endpoint + regla.rule):
            continue
        try:
            fuente = inspect.getsource(vista)
        except (OSError, TypeError):
            fuente = ""
        # los nombres que guardan lo que llega (`datos = request.get_json()`) y los campos que se leen de ellos
        nombres = re.findall(r"\b(\w+)\s*(?::[^=\n]+)?=\s*\(?\s*" + PETICION, fuente)
        duenos = [None] + [re.escape(n) for n in nombres]
        # `for item in items: item.get("x")`: el cuerpo es una lista de líneas y los campos se leen de cada línea (m4322)
        origen = "|".join([PETICION] + [r"\b" + re.escape(n) + r"\b" for n in nombres])
        vueltas = re.findall(r"\bfor\s+(\w+)\s+in\s+(?:" + origen + ")", fuente)
        lista = bool(vueltas) or any(re.search(r"isinstance\(\s*" + re.escape(n) + r"\s*,\s*\(?\s*list", fuente) for n in nombres)
        # `data = request.get_json(); data.get("cliente_id")` y `items = data.get("items")`: el cuerpo es un objeto, la lista va dentro (m4322)
        if lista and any(re.search(r"\b" + re.escape(n) + r"\s*(?:\.get\(|\[)\s*[\"']\w+[\"']", fuente) for n in nombres):
            lista = False
        # `items = datos.get("items", [])` y `for it in items: it.get("cantidad")`: un objeto con las líneas dentro de una clave (m4322)
        lineas = None
        for v, n in ([] if lista else re.findall(r"\bfor\s+(\w+)\s+in\s+(\w+)\s*:", fuente)):
            m = re.search(r"\b" + re.escape(n) + r"\s*=\s*\(?\s*(\w+)(?:\.get\(|\[)\s*[\"'](\w+)[\"']", fuente)
            if m and m.group(1) in nombres:
                campos = list(dict.fromkeys(re.findall(r"\b" + re.escape(v) + r"(?:\.get(?:list)?\(|\[)\s*[\"'](\w+)[\"']", fuente)))
                if campos:
                    lineas = {"clave": m.group(2), "campos": campos[:8]}
                    vueltas = [x for x in vueltas if x != v]
                    break
        duenos += [re.escape(v) for v in vueltas]
        claves = []
        for d in duenos:
            for k in re.findall((PETICION if d is None else r"\b" + d) + r"(?:\.get(?:list)?\(|\[)\s*[\"'](\w+)[\"']", fuente):
                if k not in claves and k not in regla.arguments:
                    claves.append(k)
        claves += [k for k in re.findall(r"\bform\.(\w+)\.data\b", fuente) if k not in claves and k not in ("csrf_token", "submit")]
        rutas.append({"regla": regla.rule, "metodos": metodos, "claves": claves[:12], "json": bool(re.search(r"get_json|request\.json", fuente)), "lista": lista, **({"lineas": lineas} if lineas else {})})
    if rutas:
        print("WEB_RUTAS " + json.dumps({"rutas": rutas}, ensure_ascii=False), flush=True)


try:
    import flask

    def _flask_run(self, host=None, port=None, debug=None, load_dotenv=True, **opciones):
        opciones.pop("use_reloader", None)
        opciones.pop("use_debugger", None)
        try:
            _plantillas(self)
        except Exception:  # comprobar no debe impedir que arranque
            pass
        try:
            _variables(self)
        except Exception:
            pass
        try:
            _rutas(self)
        except Exception:
            pass
        try:  # qué bloques de Jinja se pintan (agente/bloques_tirados.py)
            runpy.run_path(os.path.join(os.path.dirname(os.path.abspath(__file__)), "bloques_pintados.py"))["vigilar"](self)
        except Exception:
            pass
        try:  # datos que una plantilla pide y la fila no trae (agente/campos_sin_dato.py)
            runpy.run_path(os.path.join(os.path.dirname(os.path.abspath(__file__)), "campos_de_fila.py"))["vigilar"](self)
        except Exception:
            pass
        return _run(self, "127.0.0.1", PUERTO, False, load_dotenv, use_reloader=False, use_debugger=False, **opciones)

    _run, flask.Flask.run = flask.Flask.run, _flask_run
except ImportError:
    pass
try:
    import uvicorn

    def _uvicorn_run(app, *a, **k):
        k.update(host="127.0.0.1", port=PUERTO, reload=False, workers=1)
        return _uvicorn(app, **k)

    _uvicorn, uvicorn.run = uvicorn.run, _uvicorn_run
except ImportError:
    pass


if os.environ.get("AGENTE_SOLO_BASES"):  # ninguna base de fuera de la copia se abre: ver bases_en_copia.py
    runpy.run_path(os.path.join(os.path.dirname(os.path.abspath(__file__)), "bases_en_copia.py"))["redirigir"](
        os.environ["AGENTE_SOLO_BASES"], os.environ.get("AGENTE_ORIGINAL", ""))

print(f"WEB_ARRANQUE {PUERTO}", flush=True)
runpy.run_path(destino, run_name="__main__")
