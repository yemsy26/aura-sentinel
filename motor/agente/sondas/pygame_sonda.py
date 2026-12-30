"""Juega un programa pygame sin ventana con entradas aleatorias. Uso: python pygame_sonda.py main.py SEGUNDOS
- Semilla fija: el resultado es reproducible (si un checkpoint pasa, vuelve a pasar).
- Reloj acelerado: Clock.tick no espera, así en pocos segundos se simulan minutos de partida (choques, game over...).
Imprime una línea 'SONDA {json}' con frames, coste por frame, pantallas distintas, el error si lo hubo, las teclas y
clics enviados, los últimos textos dibujados y si la última pantalla era de un solo color.
Con SONDA_CAPTURA=ruta.png guarda la última pantalla antes de cerrar (y sus colores/brillo en 'captura') y anota el
texto de Font.render que se dibuja medio fuera de la pantalla ('textos_cortados').
Con SONDA_BOTONES=1 no juega al azar: pulsa cada botón con el ratón (pygame_botones.py) y lo cuenta en 'botones'."""
import builtins
import hashlib
import json
import os
import random
import re
import runpy
import sys
import time
import traceback
import weakref

os.environ["SDL_VIDEODRIVER"] = "dummy"
os.environ["SDL_AUDIODRIVER"] = "dummy"
destino, duracion = os.path.abspath(sys.argv[1]), float(sys.argv[2])
os.chdir(os.path.dirname(destino))
sys.path.insert(0, os.path.dirname(destino))
sys.argv = [destino]
random.seed(int(os.environ.get("SONDA_SEMILLA", "7")))

import pygame
import pygame_botones
import pygame.sysfont

TECLAS = {pygame.K_RETURN: "ENTER", pygame.K_SPACE: "ESPACIO", pygame.K_LEFT: "IZQUIERDA", pygame.K_RIGHT: "DERECHA",
          pygame.K_UP: "ARRIBA", pygame.K_DOWN: "ABAJO", pygame.K_a: "A", pygame.K_d: "D", pygame.K_w: "W",
          pygame.K_s: "S", pygame.K_p: "P", pygame.K_r: "R", pygame.K_1: "1"}
estado = {"frames": 0, "pantallas": set(), "inicio": time.time(), "quit_enviado": False, "ms_simulados": 0,
          "captura": None, "teclas": {}, "clics": 0, "ultima": b""}
ULTIMOS_TEXTOS: dict[str, None] = {}  # los últimos textos de Font.render, para decir qué se ve si no cambia nada
_get, _poll, _quit = pygame.event.get, pygame.event.poll, pygame.quit
CAPTURA = os.environ.get("SONDA_CAPTURA")
BOTONES = os.environ.get("SONDA_BOTONES") == "1"


def _capturar():
    """Una sola vez: al acabar el tiempo, si el juego llama a pygame.quit() o al terminar."""
    s = pygame.display.get_surface() if pygame.display.get_init() else None
    if not CAPTURA or estado["captura"] is not None or s is None:
        return
    try:
        pygame.image.save(s, CAPTURA)
        copia = pygame.Surface(s.get_size(), 0, 32)
        copia.blit(s, (0, 0))
        peq = pygame.transform.smoothscale(copia, (32, 24))  # promedia: los sprites pequeños también cuentan
        px = [tuple(peq.get_at((x, y)))[:3] for x in range(32) for y in range(24)]
        estado["captura"] = {"ancho": s.get_width(), "alto": s.get_height(), "colores": len(set(px)),
                             "brillo": round(sum(map(sum, px)) / (3 * len(px)))}
    except Exception as e:
        estado["captura"] = {"error": str(e)}


def _quit_capturando():
    _capturar()
    _quit()


# ---- texto cortado: el juego dibuja en una copia de la pantalla que anota dónde cae cada texto renderizado ----
TEXTOS = weakref.WeakKeyDictionary()  # superficie de Font.render -> (texto, rect de los píxeles visibles)
CORTES: dict[str, dict] = {}          # texto con los números como N -> veces dibujado, veces cortado, ejemplo
pantallas = {"real": None, "juego": None}
_set_mode, _get_surface, _flip, _update = (pygame.display.set_mode, pygame.display.get_surface, pygame.display.flip,
                                           pygame.display.update)


class FuenteSonda(pygame.font.Font):
    def render(self, texto, *a, **k):
        s = super().render(texto, *a, **k)
        t = str(texto).strip()
        if t:
            ULTIMOS_TEXTOS.pop(t, None)
            ULTIMOS_TEXTOS[t] = None
            if len(ULTIMOS_TEXTOS) > 8:
                del ULTIMOS_TEXTOS[next(iter(ULTIMOS_TEXTOS))]
            if CAPTURA or BOTONES:
                TEXTOS[s] = (str(texto), s.get_bounding_rect())  # sin el margen transparente de la fuente
        return s


def _anotar(pantalla, fuente, destino, area=None):
    if area is not None or fuente not in TEXTOS:
        return
    texto, visible = TEXTOS[fuente]
    try:
        r = visible.move(int(destino[0]), int(destino[1]))
    except (TypeError, IndexError, ValueError):
        return
    if BOTONES and pantalla is pantallas["juego"]:
        pygame_botones.anotar_texto(texto, r)
    ancho, alto = pantalla.get_size()
    c = CORTES.setdefault(re.sub(r"\d+", "N", texto.strip())[:60], {"veces": 0, "cortado": 0})
    c["veces"] += 1
    lados = [n for n, fuera in (("izquierdo", r.left < 0), ("derecho", r.right > ancho), ("superior", r.top < 0),
                                ("inferior", r.bottom > alto)) if fuera]
    if lados and r.colliderect(pantalla.get_rect()):  # del todo fuera no cuenta: entra o sale de escena
        c["cortado"] += 1
        c.setdefault("ejemplo", {"texto": texto[:60], "x": r.x, "y": r.y, "ancho": r.w, "alto": r.h,
                                 "borde": " y ".join(lados)})


# ---- lo que nunca se ve: cada dibujo en la pantalla, por clase de sprite o línea del programa, cayó dentro o fuera ----
VISTO: dict = {}  # clase de sprite, o (archivo, línea, clase) -> [veces fuera, veces visible, px al borde]
_DE_PYGAME = os.path.dirname(pygame.__file__)


def _contar(superficie, rect, quien=None, donde=None):
    """rect es la parte que de verdad se pintó; donde, el sitio pedido (los draw ya lo dan en rect).
    Uno de cada 4 frames, para no frenar la partida."""
    if superficie is not pantallas["juego"] or estado["frames"] % 4 or (quien is None and estado.get("en_grupo")):
        return
    if quien is None:
        f = sys._getframe(1)
        while f and (f.f_code.co_filename == __file__ or f.f_code.co_filename.startswith(_DE_PYGAME)):
            f = f.f_back
        if f is None:
            return
        yo = f.f_locals.get("self")
        quien = (f.f_code.co_filename, f.f_lineno, "" if yo is None else type(yo).__name__)
    v = VISTO.setdefault(quien, [0, 0, 10 ** 9])
    if rect.w and rect.h:
        v[1] += 1
        return
    d = rect if donde is None else donde
    v[0] += 1
    v[2] = min(v[2], max(-d.right, d.left - superficie.get_width(), -d.bottom, d.top - superficie.get_height(), 0))


def _sitio(fuente, destino):
    return pygame.Rect((destino[0], destino[1]), fuente.get_size())


def visto() -> dict:
    """Lo que queda lejos del borde no cuenta: puede ser el resto de un nivel que la cámara aún no enseña."""
    sale: dict[str, list[int]] = {}
    margen = max(pantallas["juego"].get_size()) / 4 if pantallas["juego"] else 0
    for quien, (fuera, dentro, lejos) in list(VISTO.items())[:300]:
        if not dentro and lejos > margen:
            continue
        if isinstance(quien, str):
            nombre = f"los sprites «{quien}»"
        else:
            archivo, linea, clase = quien
            nombre = f"lo que dibuja {clase + ' en ' if clase else ''}{os.path.relpath(archivo)}:{linea}"
        v = sale.setdefault(nombre, [0, 0])
        v[0] += fuera
        v[1] += dentro
    return sale


class PantallaSonda(pygame.Surface):
    def blit(self, fuente, destino, area=None, special_flags=0):
        _anotar(self, fuente, destino, area)
        r = super().blit(fuente, destino, area, special_flags)
        _contar(self, r, donde=_sitio(fuente, destino))
        if BOTONES and self is pantallas["juego"] and area is None and not special_flags and fuente not in TEXTOS:
            pygame_botones.tapar(_sitio(fuente, destino), self.get_size(), fuente)
        return r

    def blits(self, secuencia, doreturn=True):
        secuencia = list(secuencia)
        for item in secuencia:
            _anotar(self, item[0], item[1], item[2] if len(item) > 2 else None)
        rects = super().blits(secuencia, True)
        for item, r in zip(secuencia, rects):
            _contar(self, r, donde=_sitio(item[0], item[1]))
        return rects if doreturn else None

    def fill(self, color, rect=None, special_flags=0):
        r = super().fill(color, rect, special_flags)
        if rect is not None:
            _contar(self, r, donde=pygame.Rect(rect))
        if BOTONES and self is pantallas["juego"]:
            tapa = None if special_flags else self.get_size()  # un resalte mezclado no tapa nada
            if rect is not None:
                pygame_botones.anotar_rect(rect, color, pantalla=tapa)
            elif tapa:
                pygame_botones.tapar(self.get_rect(), tapa)
        return r

    if hasattr(pygame.Surface, "fblits"):
        def fblits(self, secuencia, special_flags=0):
            secuencia = list(secuencia)
            for item in secuencia:
                _anotar(self, item[0], item[1])
                sitio = _sitio(item[0], item[1])
                _contar(self, self.get_rect().clip(sitio), donde=sitio)
            return super().fblits(secuencia, special_flags)


def _contando(dibujar):
    def envuelta(*a, **k):
        r = dibujar(*a, **k)
        _contar(a[0] if a else k.get("surface"), r)
        return r
    return envuelta


def _anotando_rect(dibujar):
    def envuelta(*a, **k):
        r = dibujar(*a, **k)
        dado = dict(zip(("surface", "color", "rect", "width"), a), **k)
        if dado.get("surface") is pantallas["juego"]:
            pygame_botones.anotar_rect(dado.get("rect"), dado.get("color"), dado.get("width", 0),
                                       dado["surface"].get_size())
        return r
    return envuelta


_dibujar_grupo = pygame.sprite.AbstractGroup.draw


def dibujar_grupo(grupo, superficie, *a, **k):
    """Por sprite: así se sabe qué clase es la que nunca llega a la pantalla."""
    estado["en_grupo"] = True
    try:
        return _dibujar_grupo(grupo, superficie, *a, **k)
    finally:
        estado["en_grupo"] = False
        if superficie is pantallas["juego"] and not estado["frames"] % 4:
            marco = superficie.get_rect()
            for s in grupo.sprites():
                sitio = pygame.Rect(s.rect.topleft, s.image.get_size())
                _contar(superficie, marco.clip(sitio), type(s).__name__, sitio)


def set_mode(*a, **k):
    real = _set_mode(*a, **k)
    if real.get_flags() & pygame.OPENGL:
        return real
    pantallas["real"], pantallas["juego"] = real, PantallaSonda(real.get_size(), 0, real)
    return pantallas["juego"]


def get_surface():
    real = _get_surface()
    return pantallas["juego"] if real is not None and real is pantallas["real"] else real


def _volcar():
    if pantallas["juego"] is not None and _get_surface() is pantallas["real"]:
        pantallas["real"].blit(pantallas["juego"], (0, 0))


def flip():
    _volcar()
    return _flip()


def update(*a, **k):
    _volcar()
    return _update(*a, **k)


def textos_cortados() -> list[dict]:
    """Los que salen cortados en al menos la mitad de las veces (un HUD mal colocado, no un rótulo que pasa)."""
    malos = [dict(c["ejemplo"], veces=c["cortado"], de=c["veces"]) for c in CORTES.values()
             if c["cortado"] >= 2 and c["cortado"] * 2 >= c["veces"]]
    return sorted(malos, key=lambda m: -m["veces"])[:6]


class RelojRapido:
    """Sustituye a pygame.time.Clock: devuelve 16 ms por frame sin dormir (60 FPS simulados, a toda velocidad)."""

    def __init__(self):
        self._ultimo = 16

    def tick(self, fps=0):
        estado["ms_simulados"] += 16
        return 16

    tick_busy_loop = tick

    def get_fps(self):
        return 60.0

    def get_time(self):
        return self._ultimo

    get_rawtime = get_time


def _muestrear():
    s = pygame.display.get_surface()
    if s is not None and estado["frames"] % 25 == 0:
        try:
            estado["ultima"] = pygame.image.tobytes(s, "RGB")
            estado["pantallas"].add(hashlib.md5(estado["ultima"][::97]).hexdigest())
        except Exception:
            pass


def _falsos():
    t = time.time() - estado["inicio"]
    if t > duracion:
        _capturar()
        estado["quit_enviado"] = True
        return [pygame.event.Event(pygame.QUIT)]
    evs = []
    if estado["frames"] > 20 and random.random() < 0.12:  # tras los primeros frames (menú visible)
        k = random.choice(list(TECLAS))
        estado["teclas"][TECLAS[k]] = estado["teclas"].get(TECLAS[k], 0) + 1
        evs += [pygame.event.Event(pygame.KEYDOWN, key=k, mod=0, unicode="", scancode=0),
                pygame.event.Event(pygame.KEYUP, key=k, mod=0, unicode="", scancode=0)]
    if estado["frames"] > 20 and random.random() < 0.02:
        pos = (random.randint(0, 799), random.randint(0, 599))
        estado["clics"] += 1
        evs += [pygame.event.Event(pygame.MOUSEBUTTONDOWN, pos=pos, button=1),
                pygame.event.Event(pygame.MOUSEBUTTONUP, pos=pos, button=1)]
    return evs


def _explorando():
    evs = pygame_botones.paso(lambda: pantallas["juego"], estado["inicio"] + duracion)
    estado["quit_enviado"] = estado["quit_enviado"] or any(e.type == pygame.QUIT for e in evs)
    pygame_botones.COLA.extend(evs)


def get(*a, **k):
    estado["frames"] += 1
    _muestrear()
    if BOTONES:
        _explorando()
        return list(_get(*a, **k)) + pygame_botones.sacar(a[0] if a else k.get("eventtype"))
    return list(_get(*a, **k)) + _falsos()


def _uno():
    """El siguiente evento del explorador, para los juegos que usan event.wait o event.poll."""
    if not pygame_botones.COLA:
        _explorando()
    return pygame_botones.COLA.pop(0) if pygame_botones.COLA else None


def wait(*a, **k):
    if BOTONES:
        return _uno() or pygame.event.Event(pygame.NOEVENT)
    ev = _falsos()
    return ev[0] if ev else pygame.event.Event(pygame.KEYDOWN, key=pygame.K_RETURN, mod=0, unicode="", scancode=0)


def poll():
    if BOTONES:
        return _uno() or _poll()
    ev = _falsos()
    return ev[0] if ev else _poll()


class Pulsadas:
    def __getitem__(self, i):
        return not BOTONES and random.random() < 0.3

    def __len__(self):
        return 512


pygame.event.get, pygame.event.wait, pygame.event.poll = get, wait, poll
pygame.key.get_pressed = lambda: Pulsadas()
pygame.time.Clock = RelojRapido
pygame.time.delay = pygame.time.wait = lambda ms: 0
pygame.quit = _quit_capturando
pygame.font.Font = pygame.sysfont.Font = FuenteSonda  # SysFont crea la fuente con pygame.sysfont.Font
pygame.display.set_mode, pygame.display.get_surface = set_mode, get_surface
pygame.display.flip, pygame.display.update = flip, update
for _n in ("rect", "circle", "aacircle", "ellipse", "polygon", "line", "lines", "aaline", "aalines", "arc"):
    if hasattr(pygame.draw, _n):
        setattr(pygame.draw, _n, _contando(getattr(pygame.draw, _n)))
pygame.sprite.AbstractGroup.draw = dibujar_grupo
if BOTONES:
    pygame_botones.instalar()
    pygame.draw.rect = _anotando_rect(pygame.draw.rect)

# Menú de consola delante del juego: se elige la primera opción una vez, para poder jugarlo (fuego, m4350).
_input, _pedidos = builtins.input, []


def _entrada_menu(prompt=""):
    _pedidos.append(str(prompt))
    if len(_pedidos) == 1 and re.search(r"(?i)opci[oó]n|elig|elij|selecciona|option|choice|choose", str(prompt)):
        print(f"{prompt}1")
        return "1"
    return _input(prompt)  # sin teclado: EOFError


builtins.input = _entrada_menu
resultado = {"error": None}
try:
    runpy.run_path(destino, run_name="__main__")
except SystemExit:
    pass
except Exception:
    resultado["error"] = "\n".join(traceback.format_exc().strip().splitlines()[-14:])
_capturar()
t = max(0.1, time.time() - estado["inicio"])
ultima = estado["ultima"]
resultado.update(frames=estado["frames"], segundos=round(t, 1), ms_por_frame=round(1000 * t / max(1, estado["frames"]), 1),
                 segundos_de_juego=round(estado["ms_simulados"] / 1000), pantallas_distintas=len(estado["pantallas"]),
                 termino_por_quit=estado["quit_enviado"], captura=estado["captura"], textos_cortados=textos_cortados(),
                 teclas={n: estado["teclas"][n] for n in TECLAS.values() if n in estado["teclas"]}, clics=estado["clics"], textos=list(ULTIMOS_TEXTOS)[-4:],
                 un_color=bool(ultima) and ultima == ultima[:3] * (len(ultima) // 3),
                 driver=os.environ.get("SDL_VIDEODRIVER"), visto=visto(), pide_datos=bool(_pedidos))
if BOTONES:
    resultado["botones"] = pygame_botones.resultado()
# Línea aparte: un input() deja su texto sin salto de línea y la marca quedaba pegada detrás.
print("\nSONDA " + json.dumps(resultado, ensure_ascii=False), flush=True)
