"""Pulsa con el ratón, uno a uno, los botones que dibuja un juego pygame y dice cuáles no hacen NADA. Lo usa
pygame_sonda.py con SONDA_BOTONES=1.
Botón = rectángulo pequeño con un solo texto centrado. «No hace nada» = el clic no ejecuta ninguna línea propia que
cambie algo ni una línea que sea solo suya, y la pantalla y los archivos quedan igual."""
import ast
import os
import re
import sys
import time

import pygame

MAX_CLICS = 60
SALIR = re.compile(r"\b(salir|quit|exit|cerrar)\b", re.I)
AJENAS = {".venv", "venv", "env", "__pycache__", ".git", "node_modules", "site-packages"}
RATON = {"pos": (0, 0), "pulsado": False}
COLA: list = []  # eventos inventados que el juego aún no ha recogido
ESCENA = {"rects": [], "textos": [], "tapado": False}  # lo que se está dibujando en este frame
VISTA = {"rects": [], "textos": [], "tapado": False}   # el último frame dibujado
EJECUTADAS: set = set()
REGISTRO: list[dict] = []
ESTADO = {"ultimo": "", "probados": 0, "fallo": "", "raiz": "", "explorador": None}
_RUTAS: dict[str, str] = {}  # co_filename -> ruta normalizada, o "" si no es del juego


def instalar():
    """Ratón inventado. Se llama ya dentro de la carpeta del juego."""
    ESTADO["raiz"] = os.path.normcase(os.getcwd()) + os.sep
    pygame.mouse.get_pos = lambda: RATON["pos"]
    pygame.mouse.get_pressed = lambda *a, **k: (RATON["pulsado"], False, False)


def anotar_texto(texto: str, rect):
    ESCENA["textos"].append((texto.strip(), tuple(rect)))


def anotar_rect(rect, color, grosor=0, pantalla=None):
    try:
        if pantalla and not grosor:  # relleno: tapa lo que hubiera debajo
            tapar(rect, pantalla)
        ESCENA["rects"].append((tuple(pygame.Rect(rect)), color, grosor))
    except (TypeError, ValueError):
        pass


def tapar(donde, pantalla, capa=None):
    """Lo pintado encima (un velo, un cuadro) quita de la escena lo que queda debajo: ni se ve ni se puede pulsar.
    Sin esto un botón tapado salía como «NO HACE NADA». `capa` es la superficie pegada; sin ella es un relleno opaco."""
    zona = pygame.Rect(donde)
    if zona.w * zona.h * 8 < pantalla[0] * pantalla[1]:  # algo pequeño no es un velo ni un cuadro
        return

    def debajo(r):
        r = pygame.Rect(r)
        if r.w < 5 or r.h < 5 or not zona.contains(r):
            return False
        if capa is None:
            return True
        d = r.inflate(-4, -4)
        return all(_opaco(capa, (x - zona.x, y - zona.y)) for x, y in (r.center, d.topleft, (d.right - 1, d.bottom - 1)))

    for clave, sitio in (("rects", 0), ("textos", 1)):  # rects: (rect, color, grosor); textos: (texto, rect)
        queda = [x for x in ESCENA[clave] if not debajo(x[sitio])]
        if len(queda) < len(ESCENA[clave]):
            ESCENA[clave], ESCENA["tapado"] = queda, True


def _opaco(capa, punto) -> bool:
    """¿Ese punto de la capa impide ver lo de debajo? Un tinte suave o un hueco no."""
    color, entera = capa.get_at(punto), capa.get_alpha()
    return color != capa.get_colorkey() and color.a * (255 if entera is None else entera) >= 90 * 255


# ---- qué líneas del juego se ejecutan con cada clic ----
def _ruta(archivo: str) -> str:
    if archivo not in _RUTAS:
        a = os.path.normcase(os.path.abspath(archivo))
        propia = a.startswith(ESTADO["raiz"]) and not AJENAS & set(a[len(ESTADO["raiz"]):].split(os.sep))
        _RUTAS[archivo] = a if propia else ""
    return _RUTAS[archivo]


def _linea(marco, suceso, _arg):
    if suceso == "line":
        EJECUTADAS.add((_ruta(marco.f_code.co_filename), marco.f_lineno))
    return _linea


def _llamada(marco, _suceso, _arg):
    return _linea if _ruta(marco.f_code.co_filename) else None


def _trazar(si: bool):
    if not si:
        sys.settrace(None)
        return
    EJECUTADAS.clear()
    marco = sys._getframe(1)
    while marco:  # el bucle del juego ya está en marcha: hay que engancharlo a mano (como pdb)
        if _ruta(marco.f_code.co_filename):
            marco.f_trace = _linea
        marco = marco.f_back
    sys.settrace(_llamada)


def _cambia(n, propias: set, globales: set) -> bool:
    """¿La sentencia cambia algo por sí misma? Llamar a una función del juego no: se miran sus líneas."""
    if isinstance(n, (ast.Raise, ast.Delete, ast.AugAssign)):
        return True
    if isinstance(n, ast.Expr):
        if isinstance(n.value, ast.Call):
            f = n.value.func
            return getattr(f, "attr", getattr(f, "id", "")) not in propias
        return isinstance(n.value, (ast.Await, ast.Yield, ast.YieldFrom))
    if not isinstance(n, (ast.Assign, ast.AnnAssign)) or n.value is None:
        return False
    destinos = n.targets if isinstance(n, ast.Assign) else [n.target]
    if any(isinstance(x, (ast.Attribute, ast.Subscript)) or getattr(x, "id", None) in globales
           for d in destinos for x in (d.elts if isinstance(d, (ast.Tuple, ast.List)) else [d])):
        return True
    v = n.value  # variable local: cuenta si le pone un valor fijo (estado = "jugando"), no si solo calcula
    return isinstance(v, (ast.Constant, ast.Name, ast.UnaryOp)) or (
        isinstance(v, ast.Attribute) and (v.attr.isupper() or getattr(v.value, "id", "a")[0].isupper()))


def _del_juego():
    for base, carpetas, archivos in os.walk("."):
        carpetas[:] = [c for c in carpetas if c not in AJENAS]
        for n in archivos:
            yield os.path.join(base, n)


def _lineas() -> tuple[set, set, dict]:
    """(las que cambian algo, las que no dicen nada: pass, break, continue y return a secas,
    cada línea de un «if» o «case» con las de su cuerpo)."""
    arboles = {}
    for ruta in _del_juego():
        if ruta.endswith(".py"):
            try:
                with open(ruta, "rb") as f:
                    arboles[os.path.normcase(os.path.abspath(ruta))] = ast.parse(f.read())
            except (OSError, SyntaxError, ValueError):
                pass
    propias = {n.name for a in arboles.values() for n in ast.walk(a)
               if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))}
    efectos, neutras, otras, pruebas = set(), set(), set(), {}
    for ruta, arbol in arboles.items():
        globales = {x for n in ast.walk(arbol) if isinstance(n, ast.Global) for x in n.names}
        for n in ast.walk(arbol):
            if not isinstance(n, ast.stmt):
                continue
            nada = isinstance(n, (ast.Pass, ast.Break, ast.Continue)) or (isinstance(n, ast.Return) and n.value is None)
            (neutras if nada else otras).add((ruta, n.lineno))
            if _cambia(n, propias, globales):
                efectos.update((ruta, i) for i in range(n.lineno, n.end_lineno + 1))
            ramas = [(n.test, n.body)] if isinstance(n, ast.If) else []
            if isinstance(n, getattr(ast, "Match", ())):
                ramas = [(c.pattern, c.body) for c in n.cases]
            for prueba, cuerpo in ramas:
                dentro = {(ruta, i) for i in range(cuerpo[0].lineno, cuerpo[-1].end_lineno + 1)}
                pruebas.update(((ruta, i), dentro) for i in range(prueba.lineno, prueba.end_lineno + 1))
    return efectos, neutras - otras, pruebas


# ---- los botones de la pantalla ----
def _botones(ancho: int) -> dict:
    """rect -> (texto, color)."""
    textos = set(VISTA["textos"])
    rects = {}
    for r, color, grosor in VISTA["rects"]:
        if 30 <= r[2] <= ancho * 0.7 and 16 <= r[3] <= 90 and (r not in rects or not grosor):
            rects[r] = color
    sale: dict = {}  # texto en su sitio -> (el rect más pequeño que lo rodea, color)
    for r, color in rects.items():
        dentro = [t for t in textos if pygame.Rect(r).collidepoint(pygame.Rect(t[1]).center)]
        if len(dentro) != 1:
            continue
        texto, (x, y, w, h) = dentro[0]
        if len(re.findall(r"[^\W\d_]", texto)) < 2 or re.search(r":\s*\S*\d", texto):  # «Puntos: 10» es un marcador
            continue
        if abs(x + w / 2 - r[0] - r[2] / 2) > r[2] * 0.2 or abs(y + h / 2 - r[1] - r[3] / 2) > r[3] * 0.3:
            continue
        antes = sale.get(dentro[0])
        if antes is None or r[2] * r[3] < antes[0][2] * antes[0][3]:
            sale[dentro[0]] = (r, color)
    return {r: (t[0], color) for t, (r, color) in sale.items()}


def _nombre(texto: str) -> str:
    return re.sub(r"\d+", "N", " ".join(re.findall(r"\w+", texto))).lower()


def _pantalla_de(botones: dict) -> frozenset:
    return frozenset(_nombre(t) for t, _ in botones.values())


def _gris(color) -> bool:
    try:
        c = pygame.Color(color)
    except (TypeError, ValueError):
        return False
    return max(c.r, c.g, c.b) - min(c.r, c.g, c.b) <= 25 and 40 <= (c.r + c.g + c.b) / 3 <= 190


# ---- el explorador: un paso por frame ----
def _raton(tipo, pos):
    extra = {"rel": (0, 0), "buttons": (0, 0, 0)} if tipo == pygame.MOUSEMOTION else {"button": 1}
    return pygame.event.Event(tipo, pos=pos, **extra)


def _mover(pos) -> list:
    RATON["pos"] = pos
    return [_raton(pygame.MOUSEMOTION, pos)]


def _ventana(pos, clic: bool):
    """Traza tres frames (con clic: pulsa en el primero y suelta en el segundo) y devuelve las líneas ejecutadas."""
    _trazar(True)
    if clic:
        RATON["pulsado"] = True
        yield [_raton(pygame.MOUSEBUTTONDOWN, pos)]
        RATON["pulsado"] = False
        yield [_raton(pygame.MOUSEBUTTONUP, pos)]
    else:
        yield []
        yield []
    yield []
    _trazar(False)
    return {x for x in EJECUTADAS if x[0]}


def _hueco(r, ocupados: list, ancho: int, alto: int) -> tuple:
    """Un punto junto al botón que no sea ningún botón: lo que ejecuta un clic ahí no es cosa suya."""
    x, y, w, h = r
    for d in (3, 14, 40, 90):
        for p in ((x + w // 2, y + h + d), (x + w // 2, y - d), (x - d, y + h // 2), (x + w + d, y + h // 2)):
            if 0 <= p[0] < ancho and 0 <= p[1] < alto and not any(o.collidepoint(p) for o in ocupados):
                return p
    return (1, 1)


def _camino(caminos: dict, aqui, pendientes: dict):
    """El primer botón a pulsar para llegar a una pantalla que aún tenga botones sin probar."""
    cola, vistas = [(aqui, None)], {aqui}
    while cola:
        pantalla, primero = cola.pop(0)
        for rect, destino in caminos.get(pantalla, {}).items():
            if destino not in vistas:
                if pendientes.get(destino):
                    return primero or rect
                vistas.add(destino)
                cola.append((destino, primero or rect))
    return None


def _explorar(superficie):
    for _ in range(25):
        yield []
    hechos, caminos, pendientes, sin_hueco, escapadas = set(), {}, {}, set(), set()
    despertar = [pygame.K_RETURN, pygame.K_SPACE]
    viajes = escapes = 0
    flojos = set()  # no se vio nada: se repiten tras los demás («Modo rampa» ya elegido, «Deshacer» sin nada que deshacer)

    def tecla(k):
        return [pygame.event.Event(t, key=k, mod=0, unicode="", scancode=0) for t in (pygame.KEYDOWN, pygame.KEYUP)]

    def foto():
        return pygame.image.tobytes(superficie(), "RGB")

    while ESTADO["probados"] < MAX_CLICS and viajes < MAX_CLICS:
        ancho, alto = superficie().get_size()
        botones = _botones(ancho)
        if not botones:
            if despertar:
                yield tecla(despertar.pop(0))
            elif VISTA["tapado"] and escapes < 3:  # algo encima: primero esperar (un fundido), luego ESC
                escapes += 1
                yield tecla(pygame.K_ESCAPE) if escapes > 1 else []
            else:
                return
            for _ in range(10):
                yield []
            continue
        escapes = 0
        aqui = _pantalla_de(botones)
        claves = {r: (aqui, _nombre(t), r[0] // 6, r[1] // 6) for r, (t, _c) in botones.items()}
        libres = [(r, t) for r, (t, _c) in botones.items() if claves[r] not in hechos]
        repetir = [(r, t) for r, (t, _c) in botones.items() if claves[r] in flojos]
        pendientes[aqui] = {r for r, t in libres + repetir if not SALIR.search(t)}
        candidatos = [(r, t) for r, t in libres if not SALIR.search(t)] or repetir
        if not candidatos:
            paso_a = _camino(caminos, aqui, pendientes)
            if paso_a in botones:
                viajes += 1
                centro = pygame.Rect(paso_a).center
                yield _mover(centro)
                yield from _ventana(centro, True)
                yield []
                continue
            if aqui not in escapadas:
                escapadas.add(aqui)
                yield tecla(pygame.K_ESCAPE)
                for _ in range(5):
                    yield []
                continue
            if not libres:
                return
            candidatos = libres  # al final, el de salir
        r, texto = candidatos[0]
        clave = claves[r]
        otra_vez = clave in flojos
        flojos.discard(clave)
        fuera = set()
        if aqui not in sin_hueco:
            ocupados = [pygame.Rect(o) for o, _c, _g in VISTA["rects"] if o[2] <= ancho * 0.7 and o[3] <= 90]
            p = _hueco(r, ocupados, ancho, alto)
            yield _mover(p)
            fuera = yield from _ventana(p, True)
            yield []
            if _pantalla_de(_botones(ancho)) != aqui:  # aquí un clic en cualquier sitio ya hace algo
                sin_hueco.add(aqui)
                continue
        centro = pygame.Rect(r).center
        yield _mover(centro)
        yield []
        ahora = _botones(ancho)
        if r not in ahora:
            hechos.add(clave)
            continue
        inicio = foto()
        encima = yield from _ventana(centro, False)
        quieta = foto() == inicio

        def estado_visible():
            textos = {t if quieta else re.sub(r"\d+", "N", t) for t, _ in VISTA["textos"]}
            archivos = []
            for ruta in _del_juego():
                try:
                    s = os.stat(ruta)
                    archivos.append((ruta, s.st_size, s.st_mtime_ns))
                except OSError:
                    pass
            return (textos, sorted(t for t, _c in _botones(ancho).values()), sorted(archivos),
                    foto() if quieta else b"")

        antes = estado_visible()
        hechos.add(clave)
        ESTADO["ultimo"] = texto
        ESTADO["probados"] += 1
        pulsado = yield from _ventana(centro, True)
        yield []
        signo = estado_visible() != antes
        if not (signo or otra_vez or SALIR.search(texto)):
            flojos.add(clave)
        REGISTRO.append({"texto": texto, "rect": r, "color": ahora[r][1], "signo": signo,
                         "pulsado": pulsado, "fuera": fuera, "encima": encima,
                         "junto_a": sorted(t for t, _c in ahora.values() if t != texto)[:3]})
        despues = _pantalla_de(_botones(ancho))
        if despues != aqui:
            caminos.setdefault(aqui, {})[r] = despues


def paso(superficie, limite: float) -> list:
    """Los eventos de este frame; al terminar (o al pasar el límite) manda QUIT."""
    if ESCENA["rects"] or ESCENA["textos"] or ESCENA["tapado"]:
        VISTA.update(ESCENA)
        ESCENA["rects"], ESCENA["textos"], ESCENA["tapado"] = [], [], False
    if superficie() is None:
        return []
    if ESTADO["explorador"] is None:
        ESTADO["explorador"] = _explorar(superficie)
    try:
        if time.time() <= limite:
            return next(ESTADO["explorador"])
    except StopIteration:
        pass
    except Exception as e:  # un fallo del explorador no es un fallo del juego
        ESTADO["fallo"] = repr(e)
    _trazar(False)
    return [pygame.event.Event(pygame.QUIT)]


def sacar(tipos=None) -> list:
    """Los eventos pendientes; con tipos (event.get(tipo)), los demás esperan."""
    tipos = [tipos] if isinstance(tipos, int) else tipos
    sale, queda = [], []
    for e in COLA:
        (sale if tipos is None or e.type in tipos else queda).append(e)
    COLA[:] = queda
    return sale


def resultado() -> dict:
    _trazar(False)
    efectos, neutras, pruebas = _lineas()

    def dice(lineas):  # un «if» que no entra en su cuerpo solo preguntó: no es algo que haga el botón
        return {x for x in lineas if x not in pruebas or pruebas[x] & lineas}

    for b in REGISTRO:
        b["lineas"] = dice(b["pulsado"]) - dice(b["fuera"]) - dice(b["encima"])
    for b in REGISTRO:
        otras = set().union(*[o["lineas"] for o in REGISTRO if (o["texto"], o["rect"]) != (b["texto"], b["rect"])])
        b["vive"] = b["signo"] or bool(b["lineas"] & efectos) or bool(b["lineas"] - otras - neutras)
    vivos = [b for b in REGISTRO if b["vive"]]
    muertos = {}
    for b in REGISTRO:
        if b["vive"] or any((v["texto"], v["rect"]) == (b["texto"], b["rect"]) for v in vivos):
            continue
        # Solo si otro del mismo tamaño sí responde: un rótulo o un marcador enmarcado no es un botón.
        iguales = [v for v in vivos if abs(v["rect"][2] - b["rect"][2]) <= 4 and abs(v["rect"][3] - b["rect"][3]) <= 4]
        if not iguales or (_gris(b["color"]) and not any(_gris(v["color"]) for v in iguales)):  # gris: desactivado
            continue
        muertos.setdefault(b["texto"][:40], {"texto": b["texto"][:40], "junto_a": b["junto_a"]})
    return {"probados": len({(b["texto"], b["rect"]) for b in REGISTRO}), "ultimo": ESTADO["ultimo"][:40], "muertos": list(muertos.values())[:6],
            "fallo": ESTADO["fallo"]}
