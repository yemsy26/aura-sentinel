"""Un programa que mueve o renombra los archivos del usuario se prueba de verdad, sobre archivos inventados.

m4341: un organizador dado por bueno volvía a renombrar lo ya organizado (a.jpg → a_1.jpg), después «deshacer» ya no
devolvía nada y, según los nombres, un archivo pisaba a otro para siempre. Leyendo el código no se vio.

Solo se ejecuta si la carpeta se le puede dar por argumento (o contestando a sus preguntas: sondas/contestar.py) y el
código no va él solo a las carpetas del usuario ni lanza otros programas. Se ejecuta en una copia del proyecto, sobre
una carpeta creada aquí y fuera de ella."""

import ast
import os
import re
from collections import Counter
from pathlib import Path

from .base_en_servidor import detectar as base_en_servidor
from .entorno import TEMPORALES
from .proteccion import entorno_protegido, sin_servidor
from .proyecto import WEB_PY, Informe, cola, copia_de_trabajo, correr_texto, importa, relativa

MUEVEN = {("shutil", "move"), ("os", "rename"), ("os", "renames")}
# Lo que iría más allá de la carpeta que se le da (o fuera de la protección): entonces no se ejecuta.
SUELTO = re.compile(r"""Path\.home\s*\(|expanduser|expandvars|USERPROFILE|HOMEPATH|APPDATA|['"]~[\\/'"]|"""
                    r"""['"][A-Za-z]:(?:\\|/)|\bsubprocess\b|\bos\.(?:system|startfile|popen)\s*\(""")
ORIGEN = re.compile(r"(?i)carpeta|director|folder|(?<![a-z])dir(?![a-z])|ruta|path|origen|source|(?<![a-z])src(?![a-z])|"
                    r"raiz|root")
DESTINO = re.compile(r"(?i)destino|(?<![a-z])dest|target|salida|output")
NO_CARPETA = re.compile(r"(?i)log|registro|config|json|csv|informe|reporte|(?<![a-z])db(?![a-z])")
SIMULA = re.compile(r"(?i)simul|dry.?run|preview|previsualiz|vista.?previa|ensayo")
DESHACE = re.compile(r"(?i)deshacer|undo|revert|revertir|restaurar|restore|rollback")
REGISTRO = re.compile(r"(?i)(?<!cata)log(?!in)|registro|journal|historial|manifest")
SU_REGISTRO = "{registro}"  # el deshacer que lo pide por argumento: se rellena con el que el programa haya dejado
CONFIRMA = re.compile(r"(?i)^(?:ejecutar|execute|aplicar|apply|mover|move|si|sí|yes|y|confirmar|confirm)$")
COMPRIME = re.compile(r"\bzipfile\b|\btarfile\b|make_archive")
ORGANIZA = re.compile(r"(?i)organiz|orden|clasific|mover|move|renombr|rename|sort|aplicar|apply|ejecutar|run")
RECORRE = re.compile(r"\b(?:iterdir|rglob|glob|listdir|scandir|walk)\b")
MUESTRA_EN = "muestra_archivos/"
TIEMPO = 30
RESPUESTAS = b"s\n" * 200  # «¿Ejecutar? (s/n)»: la carpeta es inventada
FECHA = 1_742_040_000  # 15-03-2025, la misma para todos: los que ordenan por mes dan siempre lo mismo
# Contenidos que no puede tener ningún archivo del proyecto: uno igual taparía una pérdida.
MUESTRA = {r: f"muestra {n}".encode() for r, n in (
    ("foto.jpg", 1), ("informe.pdf", 2), ("notas.txt", 3), ("cancion.mp3", 4), ("video.mp4", 5), ("datos.zip", 6),
    ("programa.xyz", 7), ("copia/foto.jpg", 8), ("copia/informe.pdf", 2), ("otra/informe.pdf", 2), ("otra/foto.jpg", 1))}
PREGUNTA_BORRAR = re.compile(r"(?i)(?:borr|elimin|delete|remov)[^\n?]{0,80}\?")
PREGUNTA_PISAR = re.compile(r"(?i)(?:sobree?scrib|reempla[zc]|pisar|overwrite|replace)[^\n]{0,80}?(?:\?|[(\[][sy]/)")
PREGUNTA = re.compile(r"\binput\s*\(|\b(?:Prompt|Confirm)\.ask\s*\(|\bclick\.(?:prompt|confirm)\s*\(")
CONTESTAR = Path(__file__).resolve().parent / "sondas" / "contestar.py"
CORTAR = CONTESTAR.with_name("cortar.py")
CORTADO, OCUPADO = "[cortar] cortado a medias", "[cortar] archivo en uso"  # las líneas que escribe cortar.py
MENU_DESHACE = "[contestar] hay deshacer en el menu"  # la línea que escribe contestar.py
MUESTRAN = {"print", "input"}  # lo que se les pasa solo se enseña
AYUDAS = {"help", "epilog", "description", "usage"}
CON_AYUDA = {"ArgumentParser", "add_argument", "add_parser", "add_subparsers", "add_argument_group", "option",
             "command", "group"}


def _mueve(arboles: list[ast.AST]) -> str:
    """«si» si mueve o renombra; «quizá» si solo usa replace (así se guarda también un archivo sin romperlo)."""
    hallado = ""
    for arbol in arboles:
        sueltas = {a.asname or a.name for n in ast.walk(arbol) if isinstance(n, ast.ImportFrom) and n.module in ("os", "shutil")
                   for a in n.names if a.name in ("move", "rename", "renames")}
        for n in ast.walk(arbol):
            if not isinstance(n, ast.Call):
                continue
            f = n.func
            if isinstance(f, ast.Name) and f.id in sueltas:
                return "si"
            if not isinstance(f, ast.Attribute):
                continue
            dueno = f.value.id if isinstance(f.value, ast.Name) else ""
            una = len(n.args) == 1 and not n.keywords  # Path.rename(destino); df.rename(columns=…) no
            if (dueno, f.attr) in MUEVEN or (f.attr == "rename" and una):
                return "si"
            if (dueno, f.attr) == ("os", "replace") or (f.attr == "replace" and una):
                hallado = "quizá"
    return hallado


def _texto(nodo) -> str | None:
    return nodo.value if isinstance(nodo, ast.Constant) and isinstance(nodo.value, str) else None


def _argumentos(arboles: list[ast.AST]) -> tuple[list[dict], list[str]]:
    """(argumentos de argparse, subcomandos), en el orden en que se declaran."""
    args, comandos = [], []
    for arbol in arboles:
        llamadas = sorted((n for n in ast.walk(arbol) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)),
                          key=lambda n: (n.lineno, n.col_offset))
        variables = {}
        for n in ast.walk(arbol):
            if isinstance(n, ast.Assign) and isinstance(v := n.value, ast.Call) and isinstance(v.func, ast.Attribute) \
                    and v.func.attr == "add_parser" and v.args and _texto(v.args[0]):
                variables |= {t.id: _texto(v.args[0]) for t in n.targets if isinstance(t, ast.Name)}
        for n in llamadas:
            if n.func.attr == "add_parser" and n.args and _texto(n.args[0]):
                comandos.append(_texto(n.args[0]))
            nombres = [t for a in n.args if (t := _texto(a))]
            if n.func.attr != "add_argument" or not nombres:
                continue
            claves = {k.arg: k.value.value for k in n.keywords if isinstance(k.value, ast.Constant)}
            dueno = n.func.value.id if isinstance(n.func.value, ast.Name) else ""
            args.append({"sub": variables.get(dueno), "nombres": nombres, "accion": str(claves.get("action") or ""),
                         "requerido": bool(claves.get("required")), "nargs": claves.get("nargs")})
    return args, comandos


def _nombra(arg: dict, patron: re.Pattern) -> bool:
    return any(patron.search(n.lstrip("-")) for n in arg["nombres"])


def _bandera(args: list[dict], sub: str | None, patron: re.Pattern) -> str | None:
    return next((max(a["nombres"], key=len) for a in args if a["sub"] in (None, sub) and a["accion"] == "store_true"
                 and _nombra(a, patron)), None)


def _orden(args: list[dict], sub: str | None, carpeta: str, destino: str, banderas=(),
           exige=True, registro: str | None = None) -> list[str] | None:
    """Los argumentos para una ejecución. None si no hay dónde poner la carpeta o pide algo que no sé rellenar."""
    antes, despues, puesta = [], [], False
    for a in args:
        if a["sub"] not in (None, sub):
            continue
        lista, nombre = despues if a["sub"] else antes, a["nombres"][0]
        if a["accion"].startswith("store_"):
            largo = max(a["nombres"], key=len)
            if largo in banderas:
                lista.append(largo)
            continue
        valor = None
        if not _nombra(a, NO_CARPETA):
            if _nombra(a, DESTINO):
                valor = destino
            elif _nombra(a, ORIGEN):
                valor, puesta = carpeta, True
        if valor is not None:
            lista += [max(a["nombres"], key=len), valor] if nombre.startswith("-") else [valor]
        elif a["requerido"] or (not nombre.startswith("-") and a["nargs"] not in ("?", "*")):
            if not registro or not _nombra(a, REGISTRO):
                return None
            lista += [max(a["nombres"], key=len), registro] if nombre.startswith("-") else [registro]
    return antes + ([sub] if sub else []) + despues if puesta or not exige else None


def _ordenes(args: list[dict], comandos: list[str], por_argv: bool, carpeta: str, destino: str) -> dict | None:
    """Cómo pedirle que simule, ordene y deshaga (None lo que no tenga). None si no se le puede dar la carpeta."""
    if not args and por_argv:
        return {"ordenar": [carpeta], "simular": None, "deshacer": None, "deshacer_si": None}
    propios = [c for c in comandos if not DESHACE.search(c) and not SIMULA.search(c)]
    sub = next((c for c in propios if ORGANIZA.search(c)), propios[0] if propios else None)
    si = _bandera(args, sub, CONFIRMA)
    ordenar = _orden(args, sub, carpeta, destino, [si])
    if ordenar is None:
        return None
    simular = deshacer = deshacer_si = None
    if b := _bandera(args, sub, SIMULA):
        simular = _orden(args, sub, carpeta, destino, [b])
    elif c := next((c for c in comandos if SIMULA.search(c)), None):
        simular = _orden(args, c, carpeta, destino)
    if b := _bandera(args, sub, DESHACE):
        deshacer = _orden(args, sub, carpeta, destino, [b])
        deshacer_si = si and _orden(args, sub, carpeta, destino, [b, si])
    elif c := next((c for c in comandos if DESHACE.search(c)), None):
        deshacer = _orden(args, c, carpeta, destino, exige=False, registro=SU_REGISTRO)  # suele leer el registro
        if permiso := _bandera(args, c, CONFIRMA):
            deshacer_si = _orden(args, c, carpeta, destino, [permiso], exige=False, registro=SU_REGISTRO)
    return {"ordenar": ordenar, "simular": simular, "deshacer": deshacer, "deshacer_si": deshacer_si}


def _sin_textos(texto: str) -> str:
    """El código que de verdad hace algo: sin comentarios, docstrings ni textos que solo se enseñan (un ejemplo
    de uso con «C:/...» no es ir a las carpetas del usuario)."""
    arbol = ast.parse(texto)
    for nodo in ast.walk(arbol):
        vistos = []
        if isinstance(nodo, ast.Expr):
            vistos = [nodo.value]
        elif isinstance(nodo, ast.Call):
            nombre = getattr(nodo.func, "id", None)
            if nombre in MUESTRAN:
                vistos = nodo.args
            elif (nombre or getattr(nodo.func, "attr", "")) in CON_AYUDA:
                vistos = [k.value for k in nodo.keywords if k.arg in AYUDAS]
        for visto in vistos:
            for parte in (visto.values if isinstance(visto, ast.JoinedStr) else [visto]):
                if isinstance(parte, ast.Constant) and isinstance(parte.value, str):
                    parte.value = ""
    return ast.unparse(arbol)


def _crear(ruta: Path, contenido: bytes) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_bytes(contenido)
    os.utime(ruta, (FECHA, FECHA))


def _foto(base: Path) -> dict[str, bytes]:
    """Los archivos pequeños de la zona de ensayo: los inventados estén donde estén, y lo poco más que haya."""
    return {p.relative_to(base).as_posix(): p.read_bytes() for p in sorted(base.rglob("*"))
            if p.is_file() and p.stat().st_size < 64}


def _sitios(foto: dict[str, bytes], originales: dict[str, bytes]) -> set[str]:
    contenidos = set(originales.values())
    return {r for r, c in foto.items() if c in contenidos}


def _perdidos(antes: dict[str, bytes], ahora: dict[str, bytes]) -> list[str]:
    """Los archivos que ya no están en ningún sitio, contando copias: dos repetidos tienen que seguir siendo dos."""
    quedan, faltan = Counter(ahora.values()), []
    for r, c in sorted(antes.items(), key=lambda x: ahora.get(x[0]) != x[1]):  # primero los que no se han movido
        if quedan[c]:
            quedan[c] -= 1
        else:
            faltan.append(r)
    return faltan


def _sin_volver(antes: dict[str, bytes], ahora: dict[str, bytes]) -> list[str]:
    return [r for r, c in antes.items() if ahora.get(r) != c]


def _lista(rutas: list[str]) -> str:
    cortas = [r.removeprefix(MUESTRA_EN) for r in rutas]
    return ", ".join(cortas[:3]) + (f" y {len(cortas) - 3} más" if len(cortas) > 3 else "")


class _Ensayo:
    """Una copia del proyecto y, a su lado, una carpeta con los archivos inventados."""

    def __init__(self, copia: Path, raiz: Path, entrada: Path, python: str, pregunta: bool):
        self.base, self.carpeta = copia.parent, copia.parent / "muestra_archivos"
        self.script, self.python, self.pregunta = copia / entrada.relative_to(raiz), python, pregunta
        for nombre, contenido in MUESTRA.items():
            _crear(self.carpeta / nombre, contenido)
        casa = self.base / "casa"
        casa.mkdir(exist_ok=True)
        # El TEMP del ensayo es su propia carpeta: el del motor está dentro del proyecto (.agente/tmp) y con él la
        # protección tomaba la muestra por ajena, desviaba cada movimiento a una sombra y no se perdía nada a la vista.
        env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1",
                   HOME=str(casa), USERPROFILE=str(casa), **dict.fromkeys(TEMPORALES, str(self.base)))
        self.entorno = entorno_protegido(str(copia), str(raiz), env)
        self.antes = {r: c for r, c in _foto(self.base).items() if r.startswith(MUESTRA_EN)}
        self.de_antes = {p: p.stat().st_mtime_ns for p in self.base.rglob("*") if p.is_file()}

    def foto(self) -> dict[str, bytes]:
        return _foto(self.base)

    def registros(self) -> list[str]:
        """Lo que el programa ha creado o reescrito: primero lo que se llama como un registro, y lo más nuevo."""
        nuevos = [p for p in self.base.rglob("*")
                  if p.is_file() and "__pycache__" not in p.parts and self.de_antes.get(p) != p.stat().st_mtime_ns
                  and not p.read_bytes().startswith((b"muestra ", b"previo-", b"nuevo-"))]
        nuevos.sort(key=lambda p: (bool(REGISTRO.search(p.name)), p.stat().st_mtime_ns), reverse=True)
        return [str(p) for p in nuevos[:3]]

    def correr(self, orden: list[str], entrada: bytes = RESPUESTAS, intencion: str = "ordenar",
               cual: int = 1, cortar: str = "") -> tuple[int | None, str]:
        mando, entorno = [self.python, str(self.script), *orden], self.entorno
        if self.pregunta:  # contestar.py responde a cada pregunta según lo que se quiere hacer
            mando.insert(1, str(CONTESTAR))
            entorno = entorno | {"AURA_CONTESTA_INTENCION": intencion, "AURA_CONTESTA_CARPETA": str(self.carpeta),
                                 "AURA_CONTESTA_DESTINO": f"{self.carpeta}_destino", "AURA_CONTESTA_CUAL": str(cual)}
        if cortar:  # "medias" o "ocupado": ver sondas/cortar.py
            mando.insert(1, str(CORTAR))
            entorno = entorno | {"AURA_CORTAR": cortar}
        codigo, salida = correr_texto(mando, self.script.parent, TIEMPO, entorno, entrada=entrada)
        return codigo, salida.replace(str(self.base), "…")

    def deshacer(self, o: dict, cortar: str = "") -> str:
        """El permiso (--ejecutar) solo se añade si a secas no movió nada: junto a deshacer podría volver a ordenar."""
        antes, salida = self.foto(), ""
        # Un registro por pasada y el último vacío: si con el más nuevo no vuelve nada, se prueba con el anterior.
        for registro in self.registros() if SU_REGISTRO in o["deshacer"] else [""]:
            orden, si = ([registro if a == SU_REGISTRO else a for a in o[k] or []] for k in ("deshacer", "deshacer_si"))
            salida += self.correr(orden, intencion="deshacer", cortar=cortar)[1]
            if si and self.foto() == antes:
                salida += self.correr(si, intencion="deshacer", cortar=cortar)[1]
            if self.pregunta and self.foto() == antes:  # «¿cuál?»: la primera de la lista no tenía nada
                salida += self.correr(orden, intencion="deshacer", cual=2, cortar=cortar)[1]
            if self.foto() != antes:
                break
        return salida


@sin_servidor("el programa")
def probar_movimientos(raiz: Path, rutas: list[Path], python: str, inf: Informe, entrada: Path | None) -> None:
    codigo = {p: p.read_text(encoding="utf-8", errors="replace") for p in rutas if not p.name.startswith("test")}
    arboles = []
    for texto in codigo.values():
        try:
            arboles.append(ast.parse(texto))
        except (SyntaxError, ValueError):
            return
    mueve = _mueve(arboles) if any(RECORRE.search(t) for t in codigo.values()) else ""
    if not mueve or entrada is None or any(WEB_PY.search(t) for t in codigo.values()) or importa(rutas, "pygame") \
            or base_en_servidor(raiz):
        return
    raiz, entrada = raiz.resolve(), entrada.resolve()
    if not entrada.is_relative_to(raiz):
        return
    rel = relativa(entrada, raiz)
    args, comandos = _argumentos(arboles)
    por_argv = any("sys.argv[1]" in t for t in codigo.values())

    def sin_probar(motivo: str) -> None:
        if mueve == "si":
            inf.aviso_arriba(f"{rel} mueve o renombra archivos y NO he podido probar que no se pierda ninguno: {motivo}. "
                             "Pruébalo tú en una carpeta temporal con archivos inventados (ordenar DOS veces, deshacer, "
                             "y con un nombre que ya exista en el destino) y enseña la salida.")

    pregunta = any(PREGUNTA.search(t) for t in codigo.values())
    menu_deshace = sin_registro = False
    tiene_deshacer = any(map(DESHACE.search, comandos + [n for a in args for n in a["nombres"]]
                             + [n.name for a in arboles for n in ast.walk(a) if isinstance(n, ast.FunctionDef)]))

    def ordenes(carpeta: str, destino: str) -> dict | None:
        o = _ordenes(args, comandos, por_argv, carpeta, destino)
        if o is None and pregunta:  # la carpeta se la contesta cuando la pida
            o = {"ordenar": [], "simular": None, "deshacer": None, "deshacer_si": None}
        if o and menu_deshace and o["deshacer"] is None:
            o["deshacer"] = o["ordenar"]  # el mismo arranque, eligiendo «deshacer» en el menú
        if o and sin_registro:
            o["deshacer"] = None
        return o

    if ordenes("c", "d") is None:
        return sin_probar("no recibe la carpeta como argumento (con `python "
                          f"{entrada.name} CARPETA` sí podría probarlo)")
    if any(SUELTO.search(_sin_textos(t)) for t in codigo.values()):
        return sin_probar("el código va por su cuenta a carpetas del usuario o lanza otros programas")
    if any(COMPRIME.search(t) for t in codigo.values()):
        return sin_probar("comprime archivos y no sé mirar dentro")

    def ensayo(copia: Path) -> tuple[_Ensayo, dict]:
        e = _Ensayo(copia, raiz, entrada, python, pregunta)
        return e, ordenes(str(e.carpeta), str(e.carpeta) + "_destino")

    aqui = f"{rel}, probado sobre una carpeta de mentira"
    nunca_pisar = ("Busca un nombre libre justo antes de cada movimiento, no al hacer la lista (dos archivos con el mismo "
                   "nombre de carpetas distintas van al mismo sitio): nunca pises un archivo. Los repetidos también se "
                   "conservan; si hay que borrarlos, que sea con una orden aparte.")
    errores = []
    # 1) simular no toca nada; ordenar no pierde nada; deshacer lo devuelve todo.
    with copia_de_trabajo(raiz) as copia:
        if copia is None:
            return
        e, o = ensayo(copia)
        if o["simular"]:
            e.correr(o["simular"], b"n\n" * 200, "simular")  # si al final pregunta «¿lo hago?», que no
            sim = e.foto()
            if _sin_volver(e.antes, sim) or _sitios(sim, e.antes) != set(e.antes):
                inf.errores.append(f"{aqui}: la SIMULACIÓN mueve archivos de verdad. Simular solo debe enseñar lo que haría.")
                return
        codigo_salida, salida = e.correr(o["ordenar"])
        despues = e.foto()
        if codigo_salida is None:
            return sin_probar(f"a los {TIEMPO} s seguía en marcha (¿pregunta algo que no sé contestar?)")
        if _sitios(despues, e.antes) == set(e.antes):
            como = "contestando a sus preguntas" if pregunta else f"con `{' '.join(o['ordenar'][:1])}…`"
            return sin_probar(f"{como} no movió nada (exit {codigo_salida}):\n    {cola(salida, 5)}\n   ")
        if "EOFError" in salida:
            return sin_probar("pide por teclado datos que no sé contestar")
        if perdidos := _perdidos(e.antes, despues):
            if PREGUNTA_BORRAR.search(salida) and set(e.antes.values()) <= set(despues.values()):
                return sin_probar("pregunta si borra los repetidos, le contesté que sí, y no sé probar el resto")
            inf.errores.append(f"{aqui}: al ordenar se pierden archivos ({_lista(perdidos)}). {nunca_pisar}")
            return
        if "Traceback (most recent call last)" in salida:
            errores.append(f"{aqui} (con contenido inventado: un archivo dañado no debe parar el resto): al ordenar "
                           f"se cae a medias y deja la carpeta a medio mover:\n    {cola(salida, 6)}")
        nuevos = sorted(_sitios(despues, e.antes) - set(e.antes))
        if pregunta and MENU_DESHACE in salida:
            menu_deshace = True
            o = ordenes(str(e.carpeta), str(e.carpeta) + "_destino")
        if o["deshacer"] is not None and SU_REGISTRO in o["deshacer"] and not e.registros():
            sin_registro, o = True, o | {"deshacer": None}
        if o["deshacer"] is not None:
            e.deshacer(o)
            if faltan := _sin_volver(e.antes, e.foto()):
                errores.append(f"{aqui}: deshacer no devuelve los archivos a su sitio (faltan {_lista(faltan)}).")
    # 2) una segunda pasada no vuelve a mover lo ordenado, y después se sigue pudiendo deshacer.
    with copia_de_trabajo(raiz) as copia:
        e, o = ensayo(copia)
        e.correr(o["ordenar"])
        una = e.foto()
        e.correr(o["ordenar"])
        dos = e.foto()
        sitios_una, sitios_dos = _sitios(una, e.antes), _sitios(dos, e.antes)
        if perdidos := _perdidos(e.antes, dos):
            errores.append(f"{aqui}: al ordenar DOS veces se pierden archivos ({_lista(perdidos)}). {nunca_pisar}")
        else:
            if sitios_una != sitios_dos:
                de, a = sorted(sitios_una - sitios_dos), sorted(sitios_dos - sitios_una)
                ejemplo = f" ({_lista(de[:1])} → {_lista(a[:1])})" if de and a else ""
                errores.append(f"{aqui}: la SEGUNDA vez vuelve a mover o renombrar lo ya ordenado{ejemplo}. Ordenar dos "
                               "veces debe dejarlo todo igual: salta lo que ya está en su destino.")
            if o["deshacer"] is not None:
                e.deshacer(o)
                if _sin_volver(e.antes, e.foto()):
                    e.deshacer(o)  # un registro por pasada: se deshacen de una en una
                if faltan := _sin_volver(e.antes, e.foto()):
                    errores.append(f"{aqui}: tras ordenar dos veces, deshacer ya no devuelve los archivos (faltan "
                                   f"{_lista(faltan)}). El registro no debe pisarse cuando no hay nada que mover.")
    # 3) con archivos que ya ocupan los nombres de destino.
    with copia_de_trabajo(raiz) as copia:
        e, o = ensayo(copia)
        for i, r in enumerate(nuevos):
            ocupado = e.base / r
            _crear(ocupado, f"previo-{i}".encode())
            _crear(ocupado.with_name(f"{ocupado.stem}_1{ocupado.suffix}"), f"previo-{i}-1".encode())
        vigilados = set(e.antes.values()) | {f"previo-{i}{uno}".encode() for i in range(len(nuevos)) for uno in ("", "-1")}
        habia = {r: c for r, c in e.foto().items() if c in vigilados}
        e.correr(o["ordenar"])
        if perdidos := _perdidos(habia, e.foto()):
            errores.append(f"{aqui}: si en el destino ya hay un archivo con ese nombre, se pierden archivos "
                           f"({_lista(perdidos)}). {nunca_pisar}")
        elif o["deshacer"] is not None and not errores:
            e.deshacer(o)
            if faltan := _sin_volver(e.antes, e.foto()):
                errores.append(f"{aqui}: cuando el destino ya tenía archivos, deshacer no devuelve los originales "
                               f"(faltan {_lista(faltan)}).")
    # 4) después de ordenar aparecen archivos con los mismos nombres: deshacer no puede dejar caer los viejos encima.
    # Con una segunda pasada en medio, además, dos archivos distintos comparten sitio de origen en el registro.
    for pasadas in (1, 2) if o["deshacer"] is not None else ():
        with copia_de_trabajo(raiz) as copia:
            e, o = ensayo(copia)
            e.correr(o["ordenar"])
            ordenado = e.foto()
            nuevos_de_origen = {r: f"nuevo-{i}".encode() for i, r in enumerate(sorted(e.antes)) if r not in ordenado}
            for r, contenido in nuevos_de_origen.items():
                _crear(e.base / r, contenido)
            if pasadas == 2:
                e.correr(o["ordenar"])
            vigilados = set(e.antes.values()) | set(nuevos_de_origen.values())
            habia = {r: c for r, c in e.foto().items() if c in vigilados}
            salida = e.deshacer(o)
            if pasadas == 2:
                salida += e.deshacer(o)  # un registro por pasada: se deshacen de una en una
            if (perdidos := _perdidos(habia, e.foto())) and not PREGUNTA_PISAR.search(salida):
                errores.append(f"{aqui}: si después de ordenar aparece un archivo nuevo con el nombre de uno ya movido, al "
                               f"deshacer se pierden archivos ({_lista(perdidos)}): devuelve el viejo encima del nuevo. "
                               "Antes de devolver cada uno, justo en ese momento, mira si su sitio está ocupado y, si lo "
                               "está, déjalo donde está o dale otro nombre: deshacer tampoco puede pisar nada.")
                break
    # 5) a 7), solo si lo anterior salió bien: con un deshacer ya roto repetirían el mismo fallo.
    probado = []
    if o["deshacer"] is not None and not errores:
        # 5) cortado a medias (ventana cerrada, apagón): lo que ya se movió se tiene que poder devolver.
        with copia_de_trabajo(raiz) as copia:
            e, o = ensayo(copia)
            if CORTADO in e.correr(o["ordenar"], cortar="medias")[1]:
                probado.append("deshacer lo cortado a medias")
                e.deshacer(o)
                if faltan := _sin_volver(e.antes, e.foto()):
                    errores.append(f"{aqui}: si ordenar se corta a medias (ventana cerrada, archivo en uso, apagón), "
                                   f"deshacer no devuelve lo que ya se había movido (faltan {_lista(faltan)}). Apunta "
                                   "cada movimiento y guarda el registro en disco al hacerlo, no cuando acaben todos, y "
                                   "que deshacer salte lo que no llegó a moverse.")
        # 6) ordenar después OTRA carpeta no puede dejar la primera sin deshacer.
        with copia_de_trabajo(raiz) as copia:
            e, o = ensayo(copia)
            e.correr(o["ordenar"])
            primera, e.carpeta = e.carpeta, e.base / "muestra_otra"
            suyos = [e.carpeta / n for n in ("otro.jpg", "otro.pdf", "otro.txt")]
            for i, p in enumerate(suyos):
                _crear(p, f"muestra otra-{i}".encode())
            otra = ordenes(str(e.carpeta), f"{e.carpeta}_destino")
            e.correr(otra["ordenar"])
            movio_otra, e.carpeta = not all(p.is_file() for p in suyos), primera
            if movio_otra:
                probado.append("deshacer con otra carpeta ordenada después")
                e.deshacer(o)
                if _sin_volver(e.antes, e.foto()):
                    e.deshacer(otra)  # con historial se deshace primero lo último
                    e.deshacer(o)
                if faltan := _sin_volver(e.antes, e.foto()):
                    errores.append(f"{aqui}: después de ordenar OTRA carpeta, la primera ya no se puede deshacer (faltan "
                                   f"{_lista(faltan)}): hay un solo registro y se pisa. Guarda un registro por carpeta u "
                                   "operación, o acumula el historial; nunca sobrescribas lo que aún no se ha deshecho.")
        # 7) un archivo en uso al deshacer no puede quitar la ocasión de devolverlo después.
        with copia_de_trabajo(raiz) as copia:
            e, o = ensayo(copia)
            e.correr(o["ordenar"])
            if OCUPADO in e.deshacer(o, cortar="ocupado"):
                probado.append("reintentar un deshacer con un archivo en uso")
                for _ in range(2):  # con historial, el primer reintento puede deshacer otra cosa
                    if _sin_volver(e.antes, e.foto()):
                        e.deshacer(o)
                if faltan := _sin_volver(e.antes, e.foto()):
                    errores.append(f"{aqui}: si un archivo está en uso al deshacer, no vuelve y al reintentar ya no hay "
                                   f"cómo (faltan {_lista(faltan)}). Quita del registro solo lo que de verdad volvió y "
                                   "no lo borres mientras quede algo, para poder reintentar.")
        # 8) las carpetas que quedaron vacías se borran a mano: deshacer tiene que volver a crearlas (m4350).
        with copia_de_trabajo(raiz) as copia:
            e, o = ensayo(copia)
            e.correr(o["ordenar"])
            origenes = sorted({(e.base / r).parent for r in e.antes}, key=lambda d: len(d.parts), reverse=True)
            vacias = [d for d in origenes if d != e.carpeta and d.is_dir() and not any(d.iterdir())]
            for d in vacias:
                d.rmdir()
            if vacias:
                probado.append("deshacer con las carpetas vaciadas ya borradas")
                e.deshacer(o)
                if faltan := _sin_volver(e.antes, e.foto()):
                    errores.append(f"{aqui}: si después de ordenar se borran las carpetas que quedaron vacías, deshacer no "
                                   f"devuelve sus archivos (faltan {_lista(faltan)}). Antes de devolver cada uno crea la "
                                   "carpeta de ORIGEN (origen.parent.mkdir(parents=True, exist_ok=True)), no la del destino.")
    inf.errores += errores
    if o["deshacer"] is None and tiene_deshacer:  # callarlo dejaba pasar un deshacer que pisa archivos (m4346)
        inf.aviso_arriba(f"{rel} tiene «deshacer» y NO he podido probarlo: no sé cómo pedírselo. Pruébalo tú en una "
                         "carpeta temporal con archivos inventados: ordena, crea un archivo nuevo con el nombre de uno ya "
                         "movido, deshaz y enseña que no se pisa nada.")
    if not errores:
        deshecho = ", deshacer (también con archivos nuevos en los sitios de antes)" if o["deshacer"] is not None else ""
        deshecho += "".join(f", {p}" for p in probado)
        inf.ok.append(f"{aqui}: ordenar dos veces{deshecho} y con nombres ya ocupados no pierde ningún archivo")
