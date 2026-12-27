"""¿La app guarda en un servidor de base de datos? Las bases sqlite se protegen en la copia; lo que llega a un MySQL o un
Postgres cambia los datos de verdad y no se puede devolver, así que ahí verificar no ejecuta nada del proyecto (arrancarlo ya
puede escribir) y el pase de deshacer no pulsa nada. Esta respuesta es toda la protección: ante la duda, servidor.

Se mira lo que correría, no cualquier mención: la rama de un if que con este entorno no se toma no cuenta, y de una URL basta
con ver cómo empieza: os.environ.get("DATABASE_URL") or f"sqlite:///{ruta}" sin la variable definida es sqlite."""
import ast
import json
import os
import re
from pathlib import Path

from .proyecto import archivos, ignorado

ESQUEMA = r"(?:postgres(?:ql)?|psycopg|asyncpg|mysql|mariadb|mssql|oracle|mongodb|rediss?|cockroachdb)(?:\+\w+)?://"
URL_ENTERA = re.compile(rf"(?i)\s*{ESQUEMA}[^\s\"']")  # con algo detrás: replace("postgres://", ...) no es una conexión
BACKEND = re.compile(r"django(?:\.contrib\.gis)?\.db\.backends\.(?:postgresql|postgis|mysql|oracle)"  # el motor de Django
                     r"|tortoise\.backends\.(?:asyncpg|psycopg|mysql|mssql|odbc)")  # y el de Tortoise
URL_EN_CONFIG = re.compile(rf"(?i)\b{ESQUEMA}[^\s\"']|{BACKEND.pattern}")
VARIABLE = re.compile(r"(?i)(?:SQLALCHEMY_DATABASE_URI|(?:DATABASE|DB|MYSQL|POSTGRES(?:QL)?|PG|MONGO(?:DB)?|SQL|REDIS)_?\w*?(?:HOST|URL|URI))$")
VARIABLE_MOTOR = re.compile(r"(?i)(?:DATABASE|DB|SQL)\w*?(?:ENGINE|BACKEND)$")
MOTOR_SERVIDOR = re.compile(r"(?i)postgres|postgis|psycopg|mysql|mariadb|oracle|mssql|sql_?server|cockroach|mongo|redshift")
LINEA_ENV = re.compile(r"(?m)^[ \t]*(?:export[ \t]+)?([A-Za-z_]\w*)[ \t]*=[ \t]*(.*)$")
# Lo que habla con un servidor de base de datos: lo que se borre allí no vuelve con la copia
SERVIDORES = {"psycopg", "psycopg2", "psycopg_pool", "pg8000", "asyncpg", "aiopg", "pymysql", "mysqldb", "mysql", "aiomysql",
              "mariadb", "flask_mysqldb", "pymongo", "motor", "mongoengine", "flask_mongoengine", "flask_pymongo", "pyodbc",
              "pymssql", "oracledb", "cx_oracle", "redis", "boto3", "firebase_admin", "supabase", "asyncmy", "aioodbc", "cassandra",
              "neo4j"}
AUXILIARES = {"redis", "boto3"}  # junto a una base sqlite son caché o ficheros, no los datos
EJEMPLO = re.compile(r"(?i)example|sample|template|ejemplo|\.dist$|compose")
CARPETA_AJENA = re.compile(r"(?i)^(?:examples?|samples?|ejemplos?|tests?|\.github)$")  # la app no carga lo que hay ahí
NO_CONFIG = re.compile(r"(?i)^(?:\.|package)|[-._]lock\.(?:json|ya?ml)$")
MAX_CONFIG = 512_000  # más grande son datos, no configuración
URI = "SQLALCHEMY_DATABASE_URI"
CREA_MOTOR = {"create_engine", "create_async_engine"}
PEEWEE = re.compile(r"\w*(?:Postgresql|MySQL|Cockroach|Psycopg3)\w*Database")  # también las de pool: PooledMySQLDatabase
ENTRADAS = ("main.py", "app.py", "juego.py", "game.py", "run.py", "manage.py", "__main__.py")  # lo que se suele arrancar
DE_CAMPOS = {"dataclass", "define", "frozen", "NamedTuple", "BaseModel", "BaseSettings"}  # sus campos entran al construirlas
DE_FUERA = {"environ", "getenv", "argv", "expanduser", "home", "input"}  # una ruta que sale de ahí no se sabe cuál es
NO_SE = object()
CUALQUIERA = ast.Starred()  # lo que se asigna sin que se pueda ver qué es


_NO_TOCAR = ("No es un fallo del código: no cambies nada por esto, no ejecutes la app ni sus pruebas contra esa base ni escribas "
             "pruebas para ella (aunque otro punto diga «pruébalo»); di que falta probarlo con una base de prueba.")


def aviso(motivo: str) -> str:
    return (f"SIN PROBAR: no arranqué la app ni ejecuté nada del proyecto, porque guarda en un servidor de base de datos ({motivo}), "
            "esos datos son de verdad y arrancarla ya puede escribir en ellos. " + _NO_TOCAR)


def aviso_al_cargar(drivers: str) -> str:
    """El mismo aviso cuando no se vio antes de ejecutar y lo paró el proceso al cargar el controlador (proteccion.py)."""
    return (f"SIN PROBAR: al ejecutarlo, el proyecto quiso cargar el controlador de un servidor de base de datos ({drivers}) y no "
            "se lo permití: lo que se escriba allí no vuelve con la copia. Lo que falló por eso no cuenta; no instales nada. "
            + _NO_TOCAR)


def _nombre(nodo) -> str | None:
    """x, a.x y a["x"] -> «x»."""
    if isinstance(nodo, ast.Subscript):
        return nodo.slice.value if isinstance(nodo.slice, ast.Constant) and isinstance(nodo.slice.value, str) else None
    return getattr(nodo, "id", None) or getattr(nodo, "attr", None)


def _sqlite(valor) -> bool:
    v = str(valor).strip().strip("\"'").lower()
    return v.startswith("sqlite") or v.endswith((".db", ".sqlite", ".sqlite3", ":memory:"))


def _url_sqlite(inicio: str) -> bool:
    return inicio.strip().strip("\"'").lower().startswith("sqlite")


def _motor_sqlite(inicio: str) -> bool:
    return "sqlite" in inicio.lower() or "spatialite" in inicio.lower()


def _solo_sqlite(destinos: set, es_sqlite) -> bool:
    """Todo lo que puede valer (sin contar el «no hay valor») es sqlite, y algo lo es."""
    con_valor = destinos - {None}
    return bool(con_valor) and all(x is not NO_SE and es_sqlite(x) for x in con_valor)


def _lectura(nodo) -> tuple[str, ast.expr | None] | None:
    """os.environ["X"], os.getenv("X", d), config("X"), env.db()... -> (X, el valor por defecto)."""
    if isinstance(nodo, ast.Subscript):
        if _nombre(nodo.value) == "environ" and isinstance(nodo.slice, ast.Constant):
            return str(nodo.slice.value), None
        return None
    if not isinstance(nodo, ast.Call):
        return None
    f, objeto = _nombre(nodo.func), _nombre(getattr(nodo.func, "value", None))
    if f == "config" and objeto == "dj_database_url":
        return "DATABASE_URL", next((k.value for k in nodo.keywords if k.arg == "default"), None)
    if not (f == "get" and objeto == "environ" or f in ("getenv", "env", "config")
            or objeto == "env" and f in ("str", "db", "db_url")):
        return None
    defecto = nodo.args[1] if len(nodo.args) > 1 else next((k.value for k in nodo.keywords if k.arg == "default"), None)
    if nodo.args and isinstance(nodo.args[0], ast.Constant) and isinstance(nodo.args[0].value, str):
        nombre = nodo.args[0].value
        return (nombre, defecto) if f not in ("env", "config") or nombre.isupper() else None  # config("x") puede ser de la app
    return ("DATABASE_URL", defecto) if f in ("db", "db_url") else None


def _retoca(n, nombre: str) -> bool:
    """«url.replace(...)»: la misma url con otra forma, no otro valor."""
    while isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in ("replace", "strip", "rstrip", "lstrip"):
        n = n.func.value
    return isinstance(n, ast.Name) and n.id == nombre


def _firmas(arboles: list) -> tuple[dict, list]:
    """(nombre -> [(archivo, parámetros por orden, todos)] de lo que el proyecto puede llamar con valores, y lo que además puede
    recibir cualquier cosa: (archivo, nombre) de lo que se pasa sin llamarlo, de una clase con hijas o de lo que se pone con setattr)."""
    firmas, ciegos, clases, sueltos, hijas = {}, [], {}, set(), set()
    for donde, arbol in arboles:
        llamados = {id(c.func) for c in ast.walk(arbol) if isinstance(c, ast.Call)}
        sueltos |= {_nombre(x) for x in ast.walk(arbol)
                    if isinstance(x, (ast.Name, ast.Attribute)) and isinstance(x.ctx, ast.Load) and id(x) not in llamados}
        clases.update({c.name: (donde, c) for c in ast.walk(arbol) if isinstance(c, ast.ClassDef)})
    de_clase = {id(f): c.name for _, c in clases.values() for f in c.body
                if isinstance(f, ast.FunctionDef) and f.name == "__init__"}
    for donde, arbol in arboles:
        for f in (x for x in ast.walk(arbol) if isinstance(x, (ast.FunctionDef, ast.AsyncFunctionDef))):
            orden = [a.arg for a in (*f.args.posonlyargs, *f.args.args)]
            orden = orden[1:] if orden[:1] in (["self"], ["cls"]) else orden
            nombre = de_clase.get(id(f), f.name)
            firmas.setdefault(nombre, []).append((donde, orden, [*orden, *(a.arg for a in f.args.kwonlyargs)]))
    for nombre, (donde, c) in clases.items():
        hijas |= {_nombre(b) for b in c.bases}
        marcas = [*c.bases, *(getattr(x, "func", x) for x in c.decorator_list)]
        campos = [a.target.id for a in c.body if isinstance(a, ast.AnnAssign) and isinstance(a.target, ast.Name)]
        if nombre not in de_clase.values() and any(_nombre(x) in DE_CAMPOS for x in marcas):
            firmas.setdefault(nombre, []).append((donde, campos, campos))
    for nombre, suyas in firmas.items():
        if nombre in hijas or nombre in sueltos and nombre not in clases:  # super().__init__(x), Thread(target=f, args=(x,))
            ciegos += [(donde, p) for donde, _, todos in suyas for p in todos]
    for donde, arbol in arboles:  # for k, v in ajustes.items(): setattr(self, k, v)
        propias = {t.id: _nombre(a.value.func) for a in ast.walk(arbol) if isinstance(a, ast.Assign)
                   and isinstance(a.value, ast.Call) for t in a.targets if isinstance(t, ast.Name)}
        for c in (x for x in ast.walk(arbol) if isinstance(x, ast.ClassDef)):
            for n in (x for x in ast.walk(c) if isinstance(x, ast.Call)):
                if (_nombre(n.func) == "update" and re.search(r"self\.__dict__|vars\(self\)", ast.unparse(n.func))
                        or _nombre(n.func) == "setattr" and n.args and _nombre(n.args[0]) == "self"
                        and not isinstance(n.args[1], ast.Constant)):
                    ciegos += _atributos(donde, c)
        for n in (x for x in ast.walk(arbol) if isinstance(x, ast.Call) and _nombre(x.func) == "setattr" and len(x.args) == 3):
            objeto = _nombre(n.args[0])
            if not isinstance(n.args[1], ast.Constant) and (suya := clases.get(propias.get(objeto, objeto))):
                ciegos += _atributos(*suya)
    return firmas, ciegos


def _atributos(donde: str, clase: ast.ClassDef) -> list:
    """(archivo, atributo) de los que tiene una clase del proyecto."""
    cuerpo = [a for a in clase.body if isinstance(a, (ast.Assign, ast.AnnAssign))]
    puestos = [a for a in ast.walk(clase) if isinstance(a, ast.Assign) and a not in cuerpo]
    return [(donde, _nombre(t)) for a in (*cuerpo, *puestos) for t in (a.targets if isinstance(a, ast.Assign) else [a.target])
            if a in cuerpo or _nombre(getattr(t, "value", None)) == "self"]


class _Arranque:
    """Lo que valen las expresiones al arrancar con un entorno, y por tanto qué ramas corren."""

    def __init__(self, entorno: dict, asignado: dict, jsons: list = ()):
        self.entorno, self.asignado, self.jsons = entorno, asignado, jsons
        self.nombres: dict = {}  # (nombre, estricto) -> lo que vale: cada uno se mira una vez
        self.sitios: dict = {}  # (archivo o None, nombre) -> [(archivo, lo que se le asigna)], solo de lo que corre
        self.funciones: dict = {}  # nombre -> [(archivo, lo que devuelve)]
        self.tocados: set = set()  # nombres cuyo diccionario puede cambiar después de leerlo

    def origen(self, n, visto: frozenset = frozenset()) -> int:
        """1: escrito ahí; 2: sale del entorno; 0: de otra parte (un objeto, un parámetro, un archivo...), que al arrancar puede
        valer otra cosa que lo que se ve."""
        if isinstance(n, ast.Constant):
            return 1
        if _nombre(n) == "environ":
            return 2
        if leida := _lectura(n):
            nombre, defecto = leida
            return 2 if nombre in self.entorno or defecto is None or self.origen(defecto, visto) else 0
        if isinstance(n, ast.Name):
            suyos = [x for x in self.asignado.get(n.id, []) if not _retoca(x, n.id)]
            if n.id in visto or len(suyos) > 4:
                return 0
            de = [self.origen(x, visto | {n.id}) for x in suyos]
            return max(de) if de and all(de) else 0  # solo literales da 1: no basta para podar, la configuración puede cambiarla
        if isinstance(n, (ast.Attribute, ast.Subscript)):  # dataclass, setattr, __init__: el que se ve no es el que manda
            return 0
        if isinstance(n, ast.Call):
            partes = [*n.args, *(k.value for k in n.keywords), *([n.func.value] if isinstance(n.func, ast.Attribute) else [])]
        else:
            partes = [x for x in ast.iter_child_nodes(n) if isinstance(x, ast.expr)]
        de = [self.origen(x, visto) for x in partes]
        return max(de) if de and all(de) else 0

    def valor(self, n, hondo: int = 0, estricto: bool = True):
        """Con `estricto` (lo que decide un if) un nombre solo vale algo si sale del entorno."""
        v = lambda x: self.valor(x, hondo + 1, estricto)
        if hondo > 8 or n is None:
            return NO_SE
        if leida := _lectura(n):
            nombre, defecto = leida
            if nombre in self.entorno or defecto is None:
                return self.entorno.get(nombre)
            if estricto and not self.origen(defecto):
                return NO_SE
            return self.valor(defecto, hondo + 1, False)  # el defecto de una variable sí puede ser una constante con nombre
        if isinstance(n, ast.Constant):
            return n.value
        if isinstance(n, (ast.Name, ast.Attribute, ast.Subscript)):
            nombre = _nombre(n)
            if estricto and self.origen(n) != 2:
                return NO_SE
            if (clave := (nombre, estricto)) not in self.nombres:
                self.nombres[clave] = NO_SE  # mientras se mira: a = b y b = a no dan vueltas
                suyos = self.asignado.get(nombre, [])
                if len(suyos) <= 4:  # con más sitios que lo asignan no se sabe cuál es (y mirarlos todos no acaba)
                    # «url = url.replace(...)» no dice de dónde sale url
                    vistos = [v(x) for x in suyos if not any(_nombre(m) == nombre for m in ast.walk(x)
                                                             if isinstance(m, (ast.Name, ast.Attribute)))]
                    if vistos and all(x is not NO_SE and x == vistos[0] for x in vistos):
                        self.nombres[clave] = vistos[0]
            return self.nombres[clave]
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, ast.Not):
            x = v(n.operand)
            return x if x is NO_SE else not x
        if isinstance(n, ast.BoolOp):
            es_y, dudas = isinstance(n.op, ast.And), False
            for parte in n.values:
                x = v(parte)
                if x is NO_SE:
                    dudas = True
                elif bool(x) != es_y and (es_y or not dudas):
                    return x
            return NO_SE if dudas else x
        if isinstance(n, ast.Compare) and len(n.ops) == 1:
            a, b, op = v(n.left), n.comparators[0], n.ops[0]
            if _nombre(b) == "environ" and isinstance(op, (ast.In, ast.NotIn)):
                return NO_SE if a is NO_SE else (a in self.entorno) == isinstance(op, ast.In)
            b = tuple(v(x) for x in b.elts) if isinstance(b, (ast.Tuple, ast.List, ast.Set)) else v(b)
            if a is NO_SE or b is NO_SE:
                return NO_SE
            if isinstance(op, (ast.Eq, ast.Is)):
                return a == b
            if isinstance(op, (ast.NotEq, ast.IsNot)):
                return a != b
            if isinstance(op, (ast.In, ast.NotIn)) and isinstance(b, (str, tuple)) and (isinstance(b, tuple) or isinstance(a, str)):
                return (a in b) == isinstance(op, ast.In)
            return NO_SE
        if isinstance(n, ast.Call):
            f = _nombre(n.func)
            if f in ("bool", "str") and len(n.args) == 1:
                x = v(n.args[0])
                return x if x is NO_SE else bool(x) if f == "bool" else str(x)
            if f in ("startswith", "endswith", "lower") and isinstance(n.func, ast.Attribute):
                x, args = v(n.func.value), [v(a) for a in n.args]
                if x is None:  # la variable no está: ese if no se toma
                    return False if f != "lower" else None
                if isinstance(x, str) and all(isinstance(a, (str, tuple)) for a in args):
                    return getattr(x, f)(*args)
        return NO_SE

    def corren(self, nodo):
        """Los nodos que pueden ejecutarse: sin la rama muerta de cada if ni lo que sigue a un return ya seguro."""
        if isinstance(nodo, (ast.If, ast.IfExp)):
            x = self.valor(nodo.test)
            yield from self.corren(nodo.test)
            for campo, toma in (("body", x is NO_SE or bool(x)), ("orelse", x is NO_SE or not x)):
                ramas = getattr(nodo, campo)
                if toma:
                    yield from self.seguidos(ramas) if isinstance(ramas, list) else self.corren(ramas)
            return
        if isinstance(nodo, ast.Expr) and isinstance(nodo.value, ast.Constant):
            return  # una cadena suelta (la documentación) no conecta con nada
        yield nodo
        if isinstance(nodo, ast.BoolOp):  # url or "postgresql://...": con url puesta, lo de detrás no corre
            for parte in nodo.values:
                yield from self.corren(parte)
                if (x := self.valor(parte)) is not NO_SE and bool(x) != isinstance(nodo.op, ast.And):
                    return
            return
        if (leida := _lectura(nodo)) and leida[0] in self.entorno:
            return  # la variable está puesta: el valor por defecto no se usa
        for _, valor in ast.iter_fields(nodo):
            if isinstance(valor, list) and valor and isinstance(valor[0], ast.stmt):
                yield from self.seguidos(valor)
            else:
                for hijo in valor if isinstance(valor, list) else [valor]:
                    if isinstance(hijo, ast.AST):
                        yield from self.corren(hijo)

    def seguidos(self, sentencias: list):
        for s in sentencias:
            yield from self.corren(s)
            if isinstance(s, ast.If) and (x := self.valor(s.test)) is not NO_SE:
                rama = s.body if x else s.orelse
                if rama and isinstance(rama[-1], (ast.Return, ast.Raise)):
                    return

    def recoger(self, arboles: list) -> None:
        """Lo que se asigna, lo que entra en cada función y lo que devuelve en el código que corre: de ahí salen las URL."""
        firmas, ciegos = _firmas(arboles)
        for donde, nombre in ciegos:
            self._sitio(donde, nombre, CUALQUIERA)
        for donde, arbol in arboles:
            for n in ast.walk(arbol):  # CFG["x"] = ..., CFG.update(...): el .json ya no dice lo que vale
                if isinstance(n, ast.Subscript) and not isinstance(n.ctx, ast.Load):
                    self.tocados.add(_nombre(n.value))
                elif isinstance(n, ast.Call) and _nombre(n.func) in ("update", "setdefault", "pop", "clear", "__setitem__"):
                    self.tocados.add(_nombre(getattr(n.func, "value", None)))
            for n in self.corren(arbol):
                if isinstance(n, (ast.Assign, ast.AnnAssign)) and n.value is not None:
                    for t in n.targets if isinstance(n, ast.Assign) else [n.target]:
                        self._sitio(donde, _nombre(t), n.value)
                elif isinstance(n, ast.withitem):
                    self._sitio(donde, _nombre(n.optional_vars), n.context_expr)
                elif isinstance(n, ast.Call) and (suyas := firmas.get(_nombre(n.func))):
                    abierta = any(isinstance(a, ast.Starred) for a in n.args) or any(k.arg is None for k in n.keywords)
                    self.tocados |= {a.id for a in n.args if isinstance(a, ast.Name)}
                    for en, orden, todos in suyas:
                        dados = [*zip(orden, n.args), *((k.arg, k.value) for k in n.keywords if k.arg in todos)]
                        for p, v in dados + [(p, CUALQUIERA) for p in todos if abierta]:
                            self._sitio(donde, p, v, en)
                elif isinstance(n, ast.Dict):
                    for k, v in zip(n.keys, n.values):
                        if isinstance(k, ast.Constant) and k.value == URI:
                            self._sitio(donde, URI, v)
                elif isinstance(n, ast.keyword) and n.arg == URI:
                    self._sitio(donde, URI, n.value)
                elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    con_orden = [*n.args.posonlyargs, *n.args.args]
                    for a, v in [*zip(con_orden[::-1], n.args.defaults[::-1]), *zip(n.args.kwonlyargs, n.args.kw_defaults)]:
                        if v is not None:  # un parámetro vale, mientras no se sepa más, lo que trae por defecto
                            self._sitio(donde, a.arg, v)
                    self.funciones.setdefault(n.name, []).extend(
                        (donde, r.value) for r in self.seguidos(n.body) if isinstance(r, ast.Return) and r.value)

    def _sitio(self, donde: str, nombre: str | None, valor, en: str | None = None) -> None:
        """`donde` es el archivo en que se lee `valor`; `en`, el del nombre si es otro (un parámetro de otro archivo)."""
        if nombre:
            for clave in ((en or donde, nombre), (None, nombre)):
                self.sitios.setdefault(clave, []).append((donde, valor))

    def _ficheros_json(self, n, donde: str, hondo: int = 0) -> set | None:
        """Los .json que nombra esta expresión; None si la ruta puede salir de fuera del proyecto."""
        nombres: set = set()
        for x in ast.walk(n):
            if _nombre(x) in DE_FUERA or _lectura(x):
                return None
            if isinstance(x, ast.Constant) and isinstance(x.value, str) and x.value.lower().endswith(".json"):
                nombres.add(x.value.replace("\\", "/").rsplit("/", 1)[-1])
            elif isinstance(x, ast.Name) and hondo < 3:
                for f, v in self.sitios.get((donde, x.id)) or self.sitios.get((None, x.id)) or []:
                    if (mas := self._ficheros_json(v, f, hondo + 1)) is None:
                        return None
                    nombres |= mas
        return nombres

    def _json(self, n, donde: str) -> dict | None:
        """El diccionario que `n` trae de un .json del proyecto; None si no se sabe cuál es o el código lo cambia."""
        if isinstance(n, ast.Subscript) and isinstance(n.slice, ast.Constant):
            dato = (self._json(n.value, donde) or {}).get(n.slice.value)
            return dato if isinstance(dato, dict) else None
        if not isinstance(n, ast.Name) or n.id in self.tocados:
            return None
        sitios = self.sitios.get((donde, n.id)) or self.sitios.get((None, n.id)) or []
        if not sitios or any(not (isinstance(v, ast.Call) and _nombre(v.func) in ("load", "loads")
                                  and _nombre(getattr(v.func, "value", None)) == "json") for _, v in sitios):
            return None
        nombres = [self._ficheros_json(v, f) for f, v in sitios]
        if None in nombres or len(nombres := set().union(*nombres)) != 1:
            return None
        rutas = [p for p in self.jsons if p.name in nombres]
        if len(rutas) != 1:
            return None
        try:
            dato = json.loads(rutas[0].read_text(encoding="utf-8-sig"))
        except ValueError:
            return None
        return dato if isinstance(dato, dict) else None

    def destinos(self, n, donde: str, visto: frozenset = frozenset()) -> set:
        """Cómo puede empezar la URL que sale de esta expresión: texto, None (no hay valor) o NO_SE. Con el principio basta
        para saber si es sqlite: "sqlite:///" + lo_que_sea lo es."""
        d = lambda x: self.destinos(x, donde, visto)
        if len(visto) > 12:
            return {NO_SE}
        if leida := _lectura(n):
            nombre, defecto = leida
            if nombre in self.entorno:
                return {self.entorno[nombre] or None}
            return {None} if defecto is None else d(defecto)
        if isinstance(n, ast.Constant):
            return {n.value or None} if isinstance(n.value, (str, type(None))) else {NO_SE}
        if isinstance(n, ast.Subscript) and isinstance(n.slice, ast.Constant) and (dato := self._json(n.value, donde)) is not None:
            x = dato.get(n.slice.value)
            return {x or None} if isinstance(x, str) else {NO_SE}
        if isinstance(n, (ast.Name, ast.Attribute, ast.Subscript)):
            nombre = _nombre(n)
            if (donde, nombre) in visto:  # url = url.replace(...): no dice nada nuevo
                return set()
            sitios = self.sitios.get((donde, nombre)) or self.sitios.get((None, nombre))  # primero los de su archivo
            if not sitios:
                return {NO_SE}
            return set().union(*(self.destinos(v, f, visto | {(donde, nombre)}) for f, v in sitios))
        if isinstance(n, ast.JoinedStr):
            junto = ""
            for parte in n.values:
                if isinstance(parte, ast.Constant):
                    junto += str(parte.value)
                elif isinstance(x := self.valor(parte.value), str):
                    junto += x
                else:
                    return {junto} if junto else d(parte.value)
            return {junto or None}
        if isinstance(n, ast.BoolOp) and isinstance(n.op, ast.Or):
            salida: set = set()
            for parte in n.values:
                x = d(parte)
                salida |= x - {None}
                if x and None not in x and NO_SE not in x:  # seguro que tiene valor: lo de detrás no se usa
                    break
            return salida or {None}
        if isinstance(n, ast.IfExp):
            x = self.valor(n.test)
            return d(n.body) | d(n.orelse) if x is NO_SE else d(n.body if x else n.orelse)
        if isinstance(n, ast.BinOp) and isinstance(n.op, ast.Add):
            if isinstance(izquierda := self.valor(n.left), str):  # entera: se puede seguir con lo que va detrás
                return {izquierda + (x if isinstance(x, str) else "") or NO_SE for x in d(n.right) or {""}}
            return d(n.left)
        if isinstance(n, ast.BinOp) and isinstance(n.op, ast.Mod):
            return {x.split("%")[0] or NO_SE if isinstance(x, str) else x for x in d(n.left)}
        if isinstance(n, ast.Call):
            return self._de_llamada(n, donde, visto)
        return {NO_SE}

    def _de_llamada(self, n: ast.Call, donde: str, visto: frozenset) -> set:
        d = lambda x: self.destinos(x, donde, visto)
        f, de = _nombre(n.func), getattr(n.func, "value", None)
        if f == "get" and n.args and isinstance(n.args[0], ast.Constant) and (dato := self._json(de, donde)) is not None:
            if n.args[0].value not in dato:
                return d(n.args[1]) if len(n.args) > 1 else {None}
            x = dato[n.args[0].value]
            return {x or None} if isinstance(x, str) else {NO_SE}
        if f == "format" and de is not None:
            salida: set = set()
            for x in d(de):
                if isinstance(x, str) and x.startswith("{") and n.args:
                    salida |= d(n.args[0])
                else:
                    salida.add(x.split("{")[0] or NO_SE if isinstance(x, str) else x)
            return salida
        if f in ("str", "make_url") and len(n.args) == 1:
            return d(n.args[0])
        if f in ("replace", "strip", "rstrip", "lstrip", "lower") and de is not None:
            return d(de)
        if f == "create" and _nombre(de) == "URL":
            driver = n.args[0] if n.args else next((k.value for k in n.keywords if k.arg == "drivername"), None)
            return {NO_SE} if driver is None else d(driver)
        if (devuelve := self.funciones.get(f)) and f"{f}()" not in visto:  # una función del proyecto
            return set().union(*(self.destinos(v, a, visto | {f"{f}()"}) for a, v in devuelve))
        return {NO_SE}


def _es_prueba(p: Path) -> bool:
    return (any(x.lower() in ("tests", "test") for x in p.parts[:-1])
            or re.match(r"(?i)(?:test_.*|.*_test|tests?|conftest)\.pyw?$", p.name) is not None)


def _ajeno(rel: Path) -> bool:
    return bool(EJEMPLO.search(rel.name)) or any(CARPETA_AJENA.match(x) for x in rel.parts[:-1])


def _ficheros_env(raiz: Path, cadenas: set) -> list:
    """(archivo, sus variables) de los .env que la app carga: .env y .flaskenv siempre; los demás (.env.production, prod.env),
    solo si el código los nombra. load_dotenv pone sus variables si no estaban ya."""
    nombrados = {c.replace("\\", "/").rsplit("/", 1)[-1] for c in cadenas}
    a_trozos = any(c.endswith(".env.") for c in cadenas)  # f".env.{entorno}": puede ser cualquiera
    salida = []
    for p in sorted(raiz.rglob("*env*"), key=lambda p: (p.name == ".env", p.as_posix())):  # .env manda: va el último
        n = p.name
        if not (n in (".env", ".flaskenv") or (n.startswith(".env.") or n.endswith(".env")) and n in nombrados
                or a_trozos and n.startswith(".env.")):
            continue
        if not p.is_file() or ignorado(p, raiz) or _ajeno(p.relative_to(raiz)):
            continue
        pares = LINEA_ENV.findall(p.read_text(encoding="utf-8-sig", errors="replace"))
        salida.append((p.relative_to(raiz).as_posix(), {k: re.sub(r"\s+#.*$", "", v.strip()).strip("\"'") for k, v in pares}))
    return salida


def _cadenas(dato):
    """Los textos de un JSON."""
    if isinstance(dato, str):
        yield dato
    elif isinstance(dato, (dict, list)):
        for x in dato.values() if isinstance(dato, dict) else dato:
            yield from _cadenas(x)


def _urls_en_config(raiz: Path):
    """(archivo, URL de servidor) de la configuración que la app puede cargar."""
    for p in archivos(raiz, ".ini", ".cfg", ".conf", ".toml", ".yaml", ".yml", ".json"):
        rel = p.relative_to(raiz)
        oculta = any(x.startswith(".") for x in rel.parts[:-1])  # .circleci y parecidas: la app no carga lo que hay ahí
        if oculta or _ajeno(rel) or NO_CONFIG.search(p.name) or p.stat().st_size > MAX_CONFIG:
            continue
        texto = p.read_text(encoding="utf-8-sig", errors="replace")
        urls = None
        if p.suffix.lower() == ".json":
            try:
                urls = [v for v in _cadenas(json.loads(texto)) if URL_ENTERA.match(v) or BACKEND.match(v)]
            except ValueError:  # con comentarios: se mira por líneas, como los demás
                pass
        if urls is None:
            urls = [m[0] for x in texto.splitlines() if not x.lstrip().startswith(("#", ";", "//"))
                    for m in URL_EN_CONFIG.finditer(x)]
        yield from ((rel.as_posix(), u.strip()) for u in urls)


def _importados(n) -> list[str]:
    if isinstance(n, ast.Import):
        return [a.name for a in n.names]
    if isinstance(n, ast.ImportFrom):
        return [n.module] if n.module and not n.level else []
    if isinstance(n, ast.Call) and _nombre(n.func) in ("__import__", "import_module") and n.args:
        return [str(getattr(n.args[0], "value", ""))]
    return []


def _motores_django(n) -> list:
    """Lo que se pone de ENGINE en una base de Django: {"ENGINE": x, "NAME": ...}, dict(ENGINE=x, ...) o DATABASES[...] = x."""
    claves = {}
    if isinstance(n, ast.Dict):
        claves = {k.value: v for k, v in zip(n.keys, n.values) if isinstance(k, ast.Constant)}
    elif isinstance(n, ast.Call) and _nombre(n.func) == "dict":
        claves = {k.arg: k.value for k in n.keywords}
    elif isinstance(n, ast.Assign):
        for t in n.targets:
            if isinstance(t, ast.Subscript) and _nombre(t) == "ENGINE" and any(getattr(x, "id", "") == "DATABASES" for x in ast.walk(t)):
                return [n.value]
    return [claves["ENGINE"]] if "ENGINE" in claves and claves.keys() & {"NAME", "HOST"} else []


def _trae(donde: str, arbol, base: str, hay: set) -> set:
    """Los archivos del proyecto que importa este, con los __init__ de sus paquetes. `base` es la carpeta de manage.py."""
    salida: set = set()
    for n in ast.walk(arbol):
        if isinstance(n, ast.Import):
            rutas = [base + a.name.replace(".", "/") for a in n.names]
        elif isinstance(n, ast.ImportFrom):
            de = donde.rsplit("/", n.level)[0] + "/" if n.level else base
            modulo = (de + (n.module or "").replace(".", "/")).rstrip("/")
            rutas = [modulo, *(f"{modulo}/{a.name}" for a in n.names)]
        else:
            continue
        for partes in (r.split("/") for r in rutas):
            for i in range(1, len(partes) + 1):
                salida |= {"/".join(partes[:i]) + ".py", "/".join(partes[:i]) + "/__init__.py"} & hay
    return salida


def _ajustes_sin_usar(raiz: Path, arboles: dict, entorno: dict) -> set:
    """Con ajustes separados (dev, producción) Django carga uno: los demás archivos con DATABASES no cuentan. Solo si el código
    y el entorno dicen sin duda cuál es; ante la duda cuentan todos."""
    manage = [d for d in arboles if d.rsplit("/", 1)[-1] == "manage.py"]
    if len(manage) != 1:
        return set()
    de_fabrica, forzados = [], []  # setdefault(...) respeta el del entorno; os.environ[...] = x no
    for n in (x for a in arboles.values() for x in ast.walk(a)):
        if isinstance(n, ast.Call) and _nombre(n.func) == "setdefault" and len(n.args) == 2:
            if getattr(n.args[0], "value", None) == "DJANGO_SETTINGS_MODULE":
                de_fabrica.append(getattr(n.args[1], "value", None))
        elif isinstance(n, ast.Assign) and any(isinstance(t, ast.Subscript) and _nombre(t) == "DJANGO_SETTINGS_MODULE"
                                               for t in n.targets):
            forzados.append(getattr(n.value, "value", None))
    puesto = entorno.get("DJANGO_SETTINGS_MODULE")
    elegidos = set(forzados or ([puesto] if puesto else de_fabrica))
    if len(elegidos) != 1 or not isinstance(elegido := elegidos.pop(), str):
        return set()
    if any(re.search(r"DJANGO_SETTINGS_MODULE|--settings", p.read_text(encoding="utf-8", errors="replace"))
           for p in archivos(raiz, ".bat", ".cmd", ".ps1", ".sh")):
        return set()
    base, hay = manage[0][:-len("manage.py")], set(arboles)
    ruta = base + elegido.replace(".", "/")
    if not {ruta + ".py", ruta + "/__init__.py"} & hay:
        return set()
    partes = ruta.split("/")
    pendientes = {f for f in (ruta + ".py", ruta + "/__init__.py",
                              *("/".join(partes[:i]) + "/__init__.py" for i in range(1, len(partes)))) if f in hay}
    cargados: set = set()
    while pendientes:
        cargados.add(d := pendientes.pop())
        pendientes |= _trae(d, arboles[d], base, hay) - cargados
    con_bases = {d for d, a in arboles.items() if any(isinstance(n, ast.Name) and n.id == "DATABASES" and
                                                      isinstance(n.ctx, ast.Store) or isinstance(n, ast.Subscript) and
                                                      isinstance(n.ctx, ast.Store) and _nombre(n.value) == "DATABASES"
                                                      for n in ast.walk(a))}
    if not con_bases & cargados or any(isinstance(n, ast.Call) and _nombre(n.func) in ("import_module", "__import__", "exec")
                                       for d in cargados for n in ast.walk(arboles[d])):
        return set()
    fuera = con_bases - cargados
    while usados := {t for d, a in arboles.items() if d not in fuera for t in _trae(d, a, base, hay)} & fuera:
        fuera -= usados
    return fuera


def detectar(raiz: Path, entorno: dict | None = None) -> str | None:
    """El motivo por el que la app guarda (o muy probablemente guarda) en un servidor de datos, sin copiar la URL ni claves;
    None si no."""
    try:
        return _detectar(raiz, entorno)
    except Exception as exc:  # sin saber dónde guarda no se ejecuta
        return f"no se pudo comprobar dónde guarda: {type(exc).__name__}"


def _detectar(raiz: Path, entorno: dict | None) -> str | None:
    entorno = os.environ if entorno is None else entorno
    codigo = [p for p in archivos(raiz, ".py", ".pyw") if not _es_prueba(p.relative_to(raiz))]
    modulos = {p.relative_to(raiz).as_posix() for p in codigo}
    bases = {""}  # desde dónde importa Python lo del proyecto: la raíz y la carpeta de lo que se arranca
    arboles, rotos, cadenas = [], [], set()
    for p in codigo:
        donde = p.relative_to(raiz).as_posix()
        try:
            texto = p.read_text(encoding="utf-8-sig", errors="replace")
            arbol = ast.parse(texto)
        except OSError:
            continue
        except (SyntaxError, ValueError, RecursionError):
            rotos += [(donde, m) for m in re.findall(r"(?m)^\s*(?:from|import)\s+([\w.]+)", texto)]
            continue
        arboles.append((donde, arbol))
        cadenas |= {n.value for n in ast.walk(arbol) if isinstance(n, ast.Constant) and isinstance(n.value, str)}
        if p.name in ENTRADAS or "__main__" in texto:
            bases.add(donde[:-len(p.name)])

    ficheros = _ficheros_env(raiz, cadenas)
    entorno = {**{k: v for _, suyas in ficheros for k, v in suyas.items()}, **entorno}
    fuera = _ajustes_sin_usar(raiz, dict(arboles), entorno)
    arboles = [(d, a) for d, a in arboles if d not in fuera]
    asignado, hay_sqlite, usa_pony = {}, False, False
    for _, arbol in arboles:
        for n in ast.walk(arbol):
            if isinstance(n, (ast.Assign, ast.AnnAssign)) and n.value is not None:
                for t in n.targets if isinstance(n, ast.Assign) else [n.target]:
                    asignado.setdefault(_nombre(t), []).append(n.value)
            if isinstance(n, ast.Constant) and isinstance(n.value, str):
                hay_sqlite = hay_sqlite or n.value.lower().startswith("sqlite") or "backends.sqlite" in n.value
            usados = {x.split(".")[0] for x in _importados(n)}
            usa_pony = usa_pony or "pony" in usados
            hay_sqlite = hay_sqlite or (bool(usados & {"sqlite3", "aiosqlite"})
                                        or isinstance(n, ast.Call) and _nombre(n.func) == "SqliteDatabase")

    def cuenta(url: str) -> bool:
        return not (hay_sqlite and url.strip().lower().startswith("redis"))

    def es_url(valor: str) -> bool:
        return bool(URL_ENTERA.match(valor) and cuenta(valor) or BACKEND.match(valor))

    def de_servidor(nombre: str, valor) -> bool:
        valor = str(valor or "").strip()
        if not valor or URL_ENTERA.match(valor) or BACKEND.match(valor):
            return es_url(valor)
        if VARIABLE_MOTOR.match(nombre):
            return bool(MOTOR_SERVIDOR.search(valor)) and not _motor_sqlite(valor)
        return bool(VARIABLE.match(nombre) and not _sqlite(valor) and not (hay_sqlite and nombre.upper().startswith("REDIS")))

    arranque = _Arranque(entorno, asignado, [p for p in archivos(raiz, ".json") if not _ajeno(p.relative_to(raiz))])
    for donde, arbol in arboles:  # las variables que lee, con lo que valen en este entorno
        leidas = [(x[0], None) for n in ast.walk(arbol) if (x := _lectura(n))]
        for c in (n for n in ast.walk(arbol) if isinstance(n, ast.ClassDef)):
            if any(_nombre(b) == "BaseSettings" for b in c.bases):  # pydantic las lee por el nombre del campo
                leidas += [(a.target.id.upper(), None) for a in c.body
                           if isinstance(a, ast.AnnAssign) and isinstance(a.target, ast.Name)]
        if any(isinstance(n, ast.Call) and _nombre(n.func) == "from_prefixed_env" for n in ast.walk(arbol)):
            leidas += [(k, None) for k in entorno if k.startswith("FLASK_")]
        if not hay_sqlite:  # sin ponerla vale su valor por defecto; junto a sqlite es el respaldo que no se usa
            leidas += [x for n in arranque.corren(arbol) if (x := _lectura(n))]
        for nombre, defecto in leidas:
            # Aquí no se poda nada: el valor por defecto a través de una constante también señala al servidor
            valor = entorno[nombre] if nombre in entorno else arranque.valor(defecto, estricto=False)
            if isinstance(valor, str) and de_servidor(nombre, valor):
                return f"{donde}: la variable {nombre} apunta a un servidor"

    for donde, suyas in ficheros:  # sin verla leer, de un .env solo cuenta una URL entera
        for nombre, valor in suyas.items():
            if es_url(valor):
                return f"{donde}: {nombre} apunta a un servidor"
    for donde, url in _urls_en_config(raiz):
        if cuenta(url):
            return f"{donde}: tiene la URL de un servidor de base de datos"

    def propio(modulo: str, donde: str) -> bool:
        """Un módulo del proyecto que Python encuentra antes que el instalado, con la ruta entera: db/mysql.py no es mysql."""
        ruta = modulo.replace(".", "/")
        return any(x != donde and x in modulos for x in (b + ruta + f for b in bases for f in (".py", ".pyw", "/__init__.py")))

    def controlador(modulo: str, donde: str) -> str | None:
        primero = modulo.split(".")[0].lower()
        if not (primero in SERVIDORES or modulo.lower().startswith("flaskext.mysql")) or propio(modulo, donde):
            return None
        return None if hay_sqlite and primero in AUXILIARES else primero

    for donde, modulo in rotos:
        if motor := controlador(modulo, donde):
            return f"{donde}: usa {motor}"

    arranque.recoger(arboles)
    for donde, arbol in arboles:
        con_alias = {a.asname or a.name for n in ast.walk(arbol) if isinstance(n, ast.ImportFrom) for a in n.names
                     if a.name in CREA_MOTOR and a.asname
                     or n.module == "databases" and a.name == "Database" and not propio("databases", donde)}
        for n in arranque.corren(arbol):
            # Basta con importarlo, haya o no sqlite: los alias de connect no se pueden seguir todos
            suyo = isinstance(n, ast.ImportFrom) and all(propio(f"{n.module}.{a.name}", donde) for a in n.names)  # sin __init__
            if not suyo and (motor := next(filter(None, (controlador(m, donde) for m in _importados(n))), None)):
                return f"{donde}: usa {motor}"
            if any(not _solo_sqlite(arranque.destinos(v, donde), _motor_sqlite) for v in _motores_django(n)):
                return f"{donde}: el ENGINE de la base no es sqlite"
            if isinstance(n, ast.Constant) and isinstance(n.value, str):
                if es_url(n.value):
                    return f"{donde}: tiene escrita la URL de un servidor de base de datos"
            elif isinstance(n, ast.JoinedStr):
                entera = "".join(str(x.value) if isinstance(x, ast.Constant) else "X" for x in n.values)
                if es_url(entera):
                    return f"{donde}: arma la URL de un servidor de base de datos"
            elif isinstance(n, ast.BinOp) and isinstance(n.left, ast.Constant) and isinstance(n.left.value, str):
                if re.fullmatch(rf"(?i)\s*{ESQUEMA}", n.left.value) and cuenta(n.left.value):
                    return f"{donde}: arma la URL de un servidor de base de datos"
            elif isinstance(n, ast.Call):
                f = _nombre(n.func) or ""
                if PEEWEE.fullmatch(f):
                    return f"{donde}: {f}"
                if usa_pony and f in ("bind", "Database"):  # db.bind(provider="postgres", ...)
                    dado = next((k.value for k in n.keywords if k.arg == "provider"), n.args[0] if n.args else None)
                    if (any(k.arg is None for k in n.keywords) if dado is None else not isinstance(dado, ast.Tuple)
                            and not _solo_sqlite(arranque.destinos(dado, donde), _motor_sqlite)):
                        return f"{donde}: {f} de Pony con un proveedor que no se ve que sea sqlite"
                if (isinstance(n.func, ast.Name) and f in con_alias
                        or f == "Database" and _nombre(getattr(n.func, "value", None)) == "databases"
                        or f in CREA_MOTOR and not (isinstance(n.func, ast.Name) and f in arranque.funciones)):
                    url = n.args[0] if n.args else next((k.value for k in n.keywords if k.arg in ("url", "name_or_url")), None)
                    if url is None or not _solo_sqlite(arranque.destinos(url, donde), _url_sqlite):
                        return f"{donde}: {f} con una URL que no se ve que sea sqlite"

    usos = [(d, arranque.destinos(v, d, frozenset({(d, URI)}))) for d, v in arranque.sitios.get((None, URI), [])]
    if usos and not _solo_sqlite(set().union(*(x for _, x in usos)), _url_sqlite):
        donde = next((d for d, x in usos if not _solo_sqlite(x, _url_sqlite)), usos[0][0])
        return f"{donde}: {URI} no se ve que sea sqlite"
    return None
