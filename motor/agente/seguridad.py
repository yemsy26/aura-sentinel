"""Dos cosas de una web entregada que se ven leyendo el código (sin ejecutarlo) y que ponen en riesgo los datos de quien
la usa. Salieron de la entrega de un negocio que funcionaba (la prueba del usuario con la 4.13.4):
- los tests borran la base o el archivo de datos real de la app (un os.remove en setUp): quien pulsa test.bat pierde todo
  lo que guardó;
- una ruta de registro sin entrar, en un sistema con roles: cualquiera se crea una cuenta y ve lo de dentro.
El modo debug encendido es error desde m4247 (decisión del usuario, 2026-12-05), aunque es un hábito del modelo.
Para no dar avisos falsos, solo se marca lo que se ve claro: la ruta de lo borrado tiene que resolverse a un archivo de datos
con el mismo nombre que usa el código de la app (lo que sale de tempfile o de un parámetro de la prueba no cuenta)."""
import ast
import re
from pathlib import Path

from .proyecto import Informe, relativa

ES_BASE = re.compile(r"(?i)\.(?:db|sqlite3?)$")
# No solo bases: una biblioteca guardó sus libros en un .json y sus pruebas lo borraban sin que nada avisara.
EXT_DATOS = r"\.(?:db|sqlite3?|json|csv|txt|dat|xml|pkl|pickle|xlsx|ya?ml)"
ES_DATOS = re.compile(rf"(?i){EXT_DATOS}$")
NOMBRE_DATOS = re.compile(rf"(?i)[\w.\-]+{EXT_DATOS}\b")
APARTA = re.compile(r"\bchdir\((?![^\n]*__file__)")  # tras cambiar de carpeta, un nombre suelto ya no es el de la app
TEMPORALES = {"mkdtemp", "TemporaryDirectory", "NamedTemporaryFile", "gettempdir", "mktemp"}
DE_PYTEST = {"tmp_path", "tmpdir", "tmp_path_factory"}  # carpetas temporales que pytest le pasa a la prueba
PARCHEA = {"setattr", "patch", "object"}  # monkeypatch.setattr, patch("m.X"), patch.object(m, "X")
SIN_CAMBIO = {"abspath", "realpath", "normpath", "Path", "PurePath", "str", "fspath", "resolve", "absolute", "expanduser"}
RUTA_REGISTRO = re.compile(r"(?i)(?:^|/)(?:register|registro|registrar|registrarse|signup|sign-up|crear[-_]?cuenta|nueva[-_]?cuenta)/?$")
PIDE_ENTRAR = re.compile(r"(?i)login|requer|auth|admin|permiso|permission|\brol|role|protect|jwt|restrict")
CREA_USUARIO = re.compile(r"(?i)INSERT\s+INTO\s+(?:usuarios?|users?)\b")
# Crear la cuenta dentro de un «if» que mira quién es (o cuántos usuarios hay: solo el primero) no deja entrar a cualquiera.
GUARDA = re.compile(r"(?i)is_authenticated|current_user|session|\brol\b|role|admin|\bg\.user|authorization|total|count|cnt|"
                    r"primer|first|\blen\(")
HAY_ROLES = re.compile(r"(?i)\b(?:rol|roles|role)\b")


def _punto(n) -> str | None:
    if isinstance(n, ast.Name):
        return n.id
    if isinstance(n, ast.Attribute) and (base := _punto(n.value)):
        return f"{base}.{n.attr}"
    return None


def _fin(func) -> str:
    return func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else ""


def _ruta(n, env: dict[str, str]) -> str | None:
    """El texto de una ruta, con «?» donde no se sabe y «<temp>» si sale de tempfile. None si no se puede leer."""
    if any(isinstance(x, ast.Name) and x.id in DE_PYTEST for x in ast.walk(n)):
        return "<temp>"
    if isinstance(n, ast.Constant) and isinstance(n.value, str):
        return n.value
    if isinstance(n, ast.Name):
        return env.get(n.id)
    if isinstance(n, ast.Attribute):
        if n.attr == "name" and _ruta(n.value, env) == "<temp>":  # t = TemporaryDirectory(); t.name
            return "<temp>"
        return env.get(_punto(n) or "")
    if isinstance(n, ast.JoinedStr):
        return "".join(p.value if isinstance(p, ast.Constant) else "?" for p in n.values)
    if isinstance(n, ast.BinOp) and isinstance(n.op, ast.Div | ast.Add):
        return "/".join((_ruta(x, env) or "?") for x in (n.left, n.right))
    if isinstance(n, ast.Call):
        nombre = _fin(n.func)
        if nombre in TEMPORALES:
            return "<temp>"
        if nombre == "join" or (nombre in SIN_CAMBIO and len(n.args) > 1):
            return "/".join((_ruta(a, env) or "?") for a in n.args)
        if nombre in SIN_CAMBIO and n.args:
            return _ruta(n.args[0], env)
        if nombre in SIN_CAMBIO and isinstance(n.func, ast.Attribute):  # ruta.resolve()
            return _ruta(n.func.value, env)
        if nombre == "dirname":
            return "?"
    return None


def _asignaciones(nodos, env: dict[str, str] | None = None) -> dict[str, str]:
    env = dict(env or {})
    pasos = []  # (línea, destinos, valor)
    for n in nodos:
        if isinstance(n, ast.Assign | ast.AnnAssign) and n.value:
            pasos.append((n.lineno, n.targets if isinstance(n, ast.Assign) else [n.target], n.value))
        elif isinstance(n, ast.With):  # with TemporaryDirectory() as d
            pasos += [(n.lineno, [i.optional_vars], i.context_expr) for i in n.items if i.optional_vars]
    for _, destinos, expr in sorted(pasos, key=lambda x: x[0]):
        valor = _ruta(expr, env)
        if valor is None:
            continue
        for t in destinos:
            if (nombre := _punto(t)):
                env[nombre] = valor
    return env


def _fuera_de_funciones(nodo: ast.AST):
    """Lo que corre al importar un archivo: todo menos el interior de funciones y clases."""
    for hijo in ast.iter_child_nodes(nodo):
        if not isinstance(hijo, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            yield hijo
            yield from _fuera_de_funciones(hijo)


def _modulo(partes: tuple[str, ...], modulos: dict[tuple[str, ...], Path]) -> Path | None:
    """El archivo de la app que se importa con ese nombre; también si está en una carpeta (src/) y solo hay uno."""
    if partes in modulos:
        return modulos[partes]
    hay = [p for nombre, p in modulos.items() if nombre[-len(partes):] == partes]
    return hay[0] if len(hay) == 1 else None


def _valores(raiz: Path, p: Path, modulos: dict, vistos: dict) -> tuple[dict[str, str], set[str]]:
    """Las rutas que deja definidas un módulo de la app y los nombres que alguna función suya cambia («global»)."""
    if p not in vistos:
        vistos[p] = ({}, set())  # corta los ciclos de importación
        try:
            arbol = ast.parse(p.read_text(encoding="utf-8", errors="replace"))
        except (SyntaxError, ValueError):
            return vistos[p]
        env = _asignaciones(_fuera_de_funciones(arbol), _importadas(raiz, p, arbol, modulos, vistos))
        vistos[p] = (env, {x for n in ast.walk(arbol) if isinstance(n, ast.Global) for x in n.names})
    return vistos[p]


def _importadas(raiz: Path, origen: Path, arbol: ast.AST, modulos: dict, vistos: dict) -> dict[str, str]:
    """Las rutas que un archivo trae de la app, con el nombre que usa: «DB_PATH» o «modelo.DB_PATH»."""
    env: dict[str, str] = {}
    aqui = origen.relative_to(raiz).parts[:-1]

    def por_modulo(partes: tuple[str, ...], prefijo: str) -> bool:
        if not (p := _modulo(partes, modulos)):
            return False
        valores, cambian = _valores(raiz, p, modulos, vistos)
        env.update({f"{prefijo}.{k}": v for k, v in valores.items() if k not in cambian})
        return True

    for n in ast.walk(arbol):
        if isinstance(n, ast.Import):
            for a in n.names:
                por_modulo(tuple(a.name.split(".")), a.asname or a.name)
        elif isinstance(n, ast.ImportFrom):
            base = aqui[:len(aqui) - n.level + 1] if n.level else ()
            base += tuple(n.module.split(".")) if n.module else ()
            p = _modulo(base, modulos)
            valores = _valores(raiz, p, modulos, vistos)[0] if p else {}
            for a in n.names:
                if a.name == "*":
                    env.update(valores)
                elif not por_modulo((*base, a.name), a.asname or a.name) and a.name in valores:
                    env[a.asname or a.name] = valores[a.name]
    return env


def _rutas_de_la_prueba(raiz: Path, prueba: Path, arbol: ast.AST, modulos: dict, vistos: dict) -> dict[str, str]:
    """Las rutas que conoce una prueba: las suyas y las que importa de la app, salvo las que cambia por otra."""
    traidas = _importadas(raiz, prueba, arbol, modulos, vistos)
    asignadas = {k for n in ast.walk(arbol)
                 if isinstance(n, ast.Name | ast.Attribute) and isinstance(n.ctx, ast.Store) and (k := _punto(n))}
    parcheadas = {a.value.split(".")[-1] for n in ast.walk(arbol) if isinstance(n, ast.Call) and _fin(n.func) in PARCHEA
                  for a in n.args if isinstance(a, ast.Constant) and isinstance(a.value, str)}
    # «modelo.X = otra» ANTES de «from modelo import X»: ese nombre ya trae la otra.
    antes = [(n.attr, n.lineno) for n in _fuera_de_funciones(arbol)
             if isinstance(n, ast.Attribute) and isinstance(n.ctx, ast.Store)]
    fuera = {k for k in asignadas if "." not in k}
    fuera |= {a.asname or a.name for n in ast.walk(arbol) if isinstance(n, ast.ImportFrom) for a in n.names
              if any(x == a.name and linea < n.lineno for x, linea in antes)}
    # Lo que la prueba recibe como parámetro (un fixture) no se sabe dónde está: suele ser una carpeta temporal.
    recibidas = {a.arg: "<temp>" for f in ast.walk(arbol) if isinstance(f, ast.FunctionDef | ast.AsyncFunctionDef)
                 for a in f.args.posonlyargs + f.args.args + f.args.kwonlyargs if a.arg not in ("self", "cls")}
    env = _asignaciones(ast.walk(arbol), recibidas | {
        k: v for k, v in traidas.items() if k not in fuera and not ("." in k and k.rsplit(".", 1)[1] in parcheadas)})
    for k in asignadas & traidas.keys():
        if "." in k:  # la prueba la cambia: su valor de la app ya no vale, ni aunque luego la devuelva
            env.pop(k, None)
    return env


def _datos_de_la_app(codigos: list[str]) -> set[str]:
    return {m.group(0).lower() for c in codigos for m in NOMBRE_DATOS.finditer(c)}


def _es_test(p: Path) -> bool:
    nombre = p.name.lower()
    return nombre.startswith("test") or nombre.endswith("_test.py") or nombre == "conftest.py" or any(
        parte.lower() in ("tests", "test") for parte in p.parts[:-1])


def pruebas_borran_la_base(raiz: Path, pys: list[Path], inf: Informe) -> None:
    """Error si un test borra la base o el archivo de datos que usa la app."""
    tests = [p for p in pys if _es_test(p)]
    if not tests:
        return
    app = [p.read_text(encoding="utf-8", errors="replace") for p in pys if not _es_test(p)]
    usadas = _datos_de_la_app(app)
    if not usadas:
        return
    modulos = {}
    for p in pys:
        if not _es_test(p):
            partes = p.relative_to(raiz).with_suffix("").parts
            modulos[partes[:-1] if partes[-1] == "__init__" else partes] = p
    vistos: dict = {}
    aparta_todo = any(APARTA.search(p.read_text(encoding="utf-8", errors="replace"))
                      for p in tests if p.name.lower() == "conftest.py")
    for t in tests:
        texto = t.read_text(encoding="utf-8", errors="replace")
        try:
            arbol = ast.parse(texto)
        except (SyntaxError, ValueError):
            continue
        env = _rutas_de_la_prueba(raiz, t, arbol, modulos, vistos)
        for n in sorted((x for x in ast.walk(arbol) if isinstance(x, ast.Call)), key=lambda x: x.lineno):
            nombre, objetivo = _fin(n.func), None
            if nombre in ("remove", "unlink") and isinstance(n.func, ast.Attribute) and _punto(n.func.value) == "os" and n.args:
                objetivo = n.args[0]
            elif nombre == "unlink" and isinstance(n.func, ast.Attribute):
                objetivo = n.func.value
            elif nombre == "remove" and isinstance(n.func, ast.Name) and n.args:
                objetivo = n.args[0]
            ruta = _ruta(objetivo, env) if objetivo is not None else None
            if not ruta or "<temp>" in ruta or not ES_DATOS.search(ruta):
                continue
            if not re.search(r"[\\/]", ruta) and (aparta_todo or APARTA.search(texto)):  # no se sabe cuál es
                continue
            archivo = re.split(r"[\\/]", ruta)[-1]
            if archivo.lower() in usadas:
                base = ES_BASE.search(archivo)
                que = "la base de datos real" if base else "el archivo de datos real"
                propio = ("una base propia (un archivo temporal con tempfile, o \":memory:\") y no toquen la" if base
                          else "un archivo propio (uno temporal, con tempfile o tmp_path) y no toquen el")
                inf.errores.append(
                    f"{relativa(t, raiz)}:{n.lineno} borra {archivo}, {que} que usa la aplicación: quien ejecute los tests "
                    f"(test.bat, un doble clic) pierde todo lo que haya guardado. Haz que los tests usen {propio} de la aplicación.")
                return


def _rutas_de_registro(arbol: ast.AST):
    """(función, ruta) de cada ruta de registro sin ningún decorador que pida entrar."""
    for f in ast.walk(arbol):
        if not isinstance(f, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        camino, otros = None, []
        for d in f.decorator_list:
            if (isinstance(d, ast.Call) and _fin(d.func) in ("route", "get", "post") and d.args
                    and isinstance(d.args[0], ast.Constant) and isinstance(d.args[0].value, str)):
                camino = camino or d.args[0].value
            else:
                otros.append(ast.unparse(d))
        if camino and RUTA_REGISTRO.search(camino) and not any(PIDE_ENTRAR.search(o) for o in otros):
            yield f, camino


def _crea_sin_guarda(f: ast.AST) -> bool:
    """¿Crea el usuario (hash de la contraseña o INSERT) fuera de cualquier «if» que mire quién es?"""
    padre = {c: n for n in ast.walk(f) for c in ast.iter_child_nodes(n)}
    for n in ast.walk(f):
        if not (isinstance(n, ast.Call) and (_fin(n.func) == "generate_password_hash" or (
                _fin(n.func) in ("execute", "executemany") and n.args and isinstance(n.args[0], ast.Constant)
                and isinstance(n.args[0].value, str) and CREA_USUARIO.search(n.args[0].value)))):
            continue
        guardado, arriba = False, padre.get(n)
        while arriba is not None and arriba is not f:
            guardado |= isinstance(arriba, ast.If) and bool(GUARDA.search(ast.unparse(arriba.test)))
            arriba = padre.get(arriba)
        if not guardado:
            return True
    return False


def seguridad_web(raiz: Path, pys: list[Path], inf: Informe) -> None:
    """Aviso: registro abierto a cualquiera en un sistema con roles."""
    codigos = {p: p.read_text(encoding="utf-8", errors="replace") for p in pys if not _es_test(p)}
    if not any(HAY_ROLES.search(c) for c in codigos.values()):
        return
    for p, codigo in codigos.items():
        try:
            arbol = ast.parse(codigo)
        except (SyntaxError, ValueError):
            continue
        for f, camino in _rutas_de_registro(arbol):
            if _crea_sin_guarda(f):
                inf.avisos.append(f"{relativa(p, raiz)}:{f.lineno} la ruta {camino} deja que cualquiera se cree una cuenta sin "
                                  "entrar, y el sistema tiene roles: si es para tu equipo, que solo el administrador cree "
                                  "usuarios (o quita el registro).")
                return


def modo_depuracion(raiz: Path, pys: list[Path], inf: Informe) -> None:
    """`debug=True` en una web Flask entregada: enseña el código al fallar y, abierta a la red, da una consola (m4247)."""
    codigos = {p: p.read_text(encoding="utf-8", errors="replace") for p in pys if not _es_test(p)}
    if not any(re.search(r"(?m)^\s*(?:from|import)\s+flask\b", c) for c in codigos.values()):
        return
    for p, codigo in codigos.items():
        try:
            arbol = ast.parse(codigo)
        except (SyntaxError, ValueError):
            continue
        for n in ast.walk(arbol):
            if isinstance(n, ast.Call) and _fin(n.func) == "run" and _punto(n.func) != "asyncio.run":
                valor = next((k.value for k in n.keywords if k.arg == "debug"), None)
            elif isinstance(n, ast.Assign) and any(isinstance(t, ast.Attribute) and t.attr == "debug" for t in n.targets):
                valor = n.value
            else:
                continue
            if isinstance(valor, ast.Constant) and valor.value is True:
                inf.errores.append(f"{relativa(p, raiz)}:{n.lineno}: la web arranca con el modo debug encendido: cuando algo falla "
                                   "enseña el código y, abierta a la red, da una consola. Cambia a `debug=False`.")
