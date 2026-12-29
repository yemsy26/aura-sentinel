"""Las sondas ejecutan el programa sobre una copia del proyecto, pero si este abre, pisa o borra algo por ruta completa
(su base en %APPDATA%, un open(r"C:\\...\\proyecto\\datos.json", "w")) lo haría en lo del usuario. Aquí esas operaciones
pasan a dentro de la copia (copiar al escribir): lo del proyecto original, al mismo sitio relativo; lo de fuera, a
_bases_ajenas/<crc de su carpeta>. Lo del usuario nunca se abre para escribir ni con SQLite: como mucho se lee para
duplicarlo.

Además no deja cargar el controlador de un servidor de base de datos (_SinServidor): eso no hay copia que lo proteja.

Cubre este proceso y sus hijos de Python (proteccion/sitecustomize.py). No cubre otros programas (sqlite3.exe, node),
«python -I/-E/-S» ni extensiones en C que abran archivos por su cuenta."""
import builtins
import errno
import functools
import hashlib
import io
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import zlib
from importlib import _bootstrap
from importlib.machinery import ModuleSpec

try:
    import sqlite3
except ImportError:  # un Python sin SQLite no abre bases; los archivos se protegen igual
    sqlite3 = None

AJENAS = "_bases_ajenas"
_abrir_crudo, _escribir_crudo, _cerrar_crudo = os.open, os.write, os.close  # antes de envolverlos
SITIO = os.path.join(os.path.dirname(os.path.abspath(__file__)), "proteccion")
BASE = re.compile(r"(?i)\.(?:db3?|sqlite3?)(?:-wal|-journal|-shm)?$")
COLAS = ("-wal", "-journal", "-shm")
SIN_COPIAR = {"venv", ".venv", "node_modules"}
DISPOSITIVOS = {"nul", "con", "prn", "aux", *(f"{p}{n}" for p in ("com", "lpt") for n in range(1, 10))}
TOPE_CARPETA = 100_000_000
_RUTAS = (str, bytes, os.PathLike)
_HECHO = object()  # la operación ya se hizo en la copia: no queda nada que llamar

_SALTO = r"(?:\s|--[^\n]*\n|/\*.*?\*/)*"
_ORDEN = r"(?:attach\s+(?:database\s+)?|vacuum\s+(?:\w+\s+)?into\s+)"
_DADA = r"""('(?:[^']|'')*'|"(?:[^"]|"")*"|\?\d*|[:@$]\w+)(?=\s*(?:as\b|;|--|/\*|\Z))"""  # no un trozo de expresión
UNA_ORDEN = re.compile(rf"(?is)\A({_SALTO}{_ORDEN}){_DADA}")
GUION = re.compile(rf"(?is)((?:\A|;){_SALTO}{_ORDEN}){_DADA}")


class _Envoltura:
    """Como la función original, no se convierte en método al guardarla en una clase («class BD: connect = sqlite3.connect»)."""

    def __init__(self, funcion, original):
        self._funcion = funcion
        functools.update_wrapper(self, original)

    def __call__(self, *a, **k):
        return self._funcion(*a, **k)

    def __reduce__(self):  # multiprocessing la manda por su nombre, como a la original
        return self.__name__


def _es_enlace(ruta: str) -> bool:
    """Enlace o unión de Windows: borrarlo sí cambia la carpeta donde está."""
    try:
        e = os.lstat(ruta)
    except OSError:
        return False
    return stat.S_ISLNK(e.st_mode) or bool(getattr(e, "st_file_attributes", 0) & 0x400)


class _Entradas:
    """Lo que devuelve scandir, sin la carpeta de lo desviado (el programa no la puso ahí)."""

    def __init__(self, entradas):
        self._entradas = entradas

    def __iter__(self):
        return self

    def __next__(self):
        while os.fsdecode((e := next(self._entradas)).name) == AJENAS:
            pass
        return e

    def close(self):
        getattr(self._entradas, "close", lambda: None)()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


class _Entrada:
    """Como os.DirEntry: la ruta es la que se pidió listar y los datos salen de donde esté de verdad."""

    def __init__(self, carpeta, nombre, donde: str):
        self.name, self.path, self._donde = nombre, os.path.join(carpeta, nombre), donde

    def __fspath__(self):
        return self.path

    def stat(self, *, follow_symlinks=True):
        return os.stat(self._donde, follow_symlinks=follow_symlinks)

    def inode(self):
        return self.stat(follow_symlinks=False).st_ino

    def _es(self, clase, seguir: bool) -> bool:
        try:
            return clase(self.stat(follow_symlinks=seguir).st_mode)
        except FileNotFoundError:
            return False

    def is_dir(self, *, follow_symlinks=True):
        return self._es(stat.S_ISDIR, follow_symlinks)

    def is_file(self, *, follow_symlinks=True):
        return self._es(stat.S_ISREG, follow_symlinks)

    def is_symlink(self):
        return os.path.islink(self._donde)

    def is_junction(self):
        return getattr(os.path, "isjunction", lambda _: False)(self._donde)


class _Copia:
    def __init__(self, copia: str, original: str):
        self.dentro = os.path.realpath(copia)
        self.proyecto = os.path.realpath(original) if original else ""
        self.temporal = os.path.realpath(tempfile.gettempdir())
        # El temporal del motor dentro del proyecto (.agente/tmp) no guarda datos de nadie: desviado, un programa
        # externo (git, node) no veía lo que el probado dejaba ahí y la prueba fallaba sola.
        borrador = bool(self.proyecto) and self.en(self.temporal, os.path.join(self.proyecto, ".agente"))
        self.borrador = self.temporal if borrador else ""
        libres =[sys.prefix, sys.base_prefix, sys.exec_prefix, os.environ.get("SONDA_SALIDA"), os.environ.get("SONDA_CAPTURA")]
        try:
            import site
            libres.append(site.getuserbase())
        except (ImportError, AttributeError):
            pass
        self.libres = [os.path.realpath(r) for r in libres if r]
        self.ajenas = os.path.join(self.dentro, AJENAS)
        self.cerrojo, self.hilo = threading.RLock(), threading.local()
        self.drivers, self.rechazos = os.environ.get("AGENTE_DRIVERS", ""), os.environ.get("AGENTE_RECHAZOS", "")

    # ---- dónde cae cada ruta

    def ocupado(self) -> bool:
        return getattr(self.hilo, "ocupado", False)

    def calculando(self, funcion, *a):
        """Lo que hace el propio motor para decidir (realpath, duplicar en la copia) pasa tal cual por las envolturas."""
        antes, self.hilo.ocupado = self.ocupado(), True
        try:
            return funcion(*a)
        finally:
            self.hilo.ocupado = antes

    @staticmethod
    def en(ruta: str, carpeta: str) -> bool:
        r, c = os.path.normcase(ruta), os.path.normcase(carpeta)
        return bool(c) and (r == c or r.startswith(os.path.join(c, "")))

    def del_proyecto(self, real: str) -> "str | None":
        """Ruta relativa al proyecto original; None si no es suya o está en su venv o node_modules."""
        if not self.en(real, self.proyecto):
            return None
        rel = os.path.relpath(real, self.proyecto)
        return None if SIN_COPIAR & {p.lower() for p in rel.split(os.sep)} else rel

    def libre(self, real: str) -> bool:
        """Dispositivos, el Python que corre y las salidas de las sondas: no son datos del usuario."""
        if os.name == "nt":
            if real.startswith("\\\\.\\") or os.path.basename(real).rstrip(" :").lower() in DISPOSITIVOS:
                return True
        elif real.startswith(("/dev/", "/proc/", "/sys/")):
            return True
        return any(self.en(real, r) for r in self.libres)

    def a_mano(self, real: str) -> bool:
        """En la copia o en el temporal del motor: se usa tal cual."""
        return self.en(real, self.dentro) or self.en(real, self.borrador)

    def protegida(self, real: str) -> bool:
        return not self.a_mano(real) and (self.del_proyecto(real) is not None or not self.libre(real))

    def redirige(self, real: str) -> bool:
        """Si escribir en «real» tiene que ir a la copia."""
        return self.protegida(real) and (self.del_proyecto(real) is not None or not self.en(real, self.temporal)
                                         or self.mapeada(real))

    def carpeta(self, real: str) -> str:
        """Dónde vive en la copia lo que hay dentro de la carpeta «real»."""
        rel = self.del_proyecto(real)
        if rel is not None:
            return os.path.normpath(os.path.join(self.dentro, rel))
        arriba, tramo = os.path.dirname(real), os.path.basename(real)
        while tramo:  # cuelga de una ya desviada (a cualquier hondura): vive dentro de ella
            if self.marcada("_carpetas", arriba):
                return os.path.join(self.carpeta(arriba), tramo)
            nombre = os.path.basename(arriba)
            arriba, tramo = os.path.dirname(arriba), os.path.join(nombre, tramo) if nombre else ""
        return os.path.join(self.ajenas, f"{zlib.crc32(os.path.normcase(real).encode('utf-8', 'surrogatepass')):08x}")

    def sombra(self, real: str) -> str:
        if self.del_proyecto(real) is not None or self.marcada("_carpetas", real):
            return self.carpeta(real)
        return os.path.join(self.carpeta(os.path.dirname(real)), os.path.basename(real))

    # Las marcas están en la copia para que valgan también en los procesos hijos.
    def marca(self, clase: str, real: str) -> str:
        return os.path.join(self.ajenas, clase, hashlib.sha1(os.path.normcase(real).encode("utf-8", "surrogatepass")).hexdigest())

    def marcada(self, clase: str, real: str) -> bool:
        return os.path.isfile(self.marca(clase, real))

    def marcar(self, clase: str, real: str) -> None:
        marca = self.marca(clase, real)
        os.makedirs(os.path.dirname(marca), exist_ok=True)
        with open(marca, "w", encoding="utf-8", errors="surrogatepass") as f:
            f.write(real)

    def mapeada(self, real: str) -> bool:
        """Si «real» ya vive en la copia: se duplicó, o cuelga de una carpeta que se creó o borró allí."""
        if self.marcada("_marcas", real):
            return True
        if os.path.isdir(os.path.join(self.ajenas, "_carpetas")):
            carpeta = real
            while not self.marcada("_carpetas", carpeta):
                if os.path.dirname(carpeta) == carpeta:
                    return False
                carpeta = os.path.dirname(carpeta)
            return True
        return False

    def hay_carpeta(self, real: str) -> bool:
        return os.path.isdir(self.carpeta(real) if self.mapeada(real) else real)

    def duplicar(self, real: str) -> str:
        """Pasa «real» a la copia (solo la primera vez: lo que el programa borre no reaparece) y dice dónde quedó."""
        with self.cerrojo:
            if not self.mapeada(real):
                destino, padre = self.sombra(real), os.path.dirname(real)
                if self.hay_carpeta(padre):  # sin esa carpeta, el programa también falla de verdad
                    os.makedirs(os.path.dirname(destino), exist_ok=True)
                cola = next((c for c in COLAS if real.endswith(c)), "")
                if not (cola and self.mapeada(real[:-len(cola)])):  # con su base ya duplicada, un -wal viejo la estropearía
                    for c in ("",) if cola else ("", "-wal", "-journal"):
                        if os.path.isfile(real + c) and not os.path.exists(destino + c):
                            shutil.copyfile(real + c, destino + c)
                self.marcar("_marcas", real)
                self.marcar("_tocadas", padre)
            return self.sombra(real)

    def cambiados(self, real: str) -> list[str]:
        """Lo desviado que cuelga de la carpeta «real», de lo menos hondo a lo más."""
        hallados = {}
        for clase in ("_marcas", "_carpetas"):
            marcas = os.path.join(self.ajenas, clase)
            for nombre in os.listdir(marcas) if os.path.isdir(marcas) else []:
                with open(os.path.join(marcas, nombre), encoding="utf-8", errors="surrogatepass") as f:
                    hijo = f.read()
                if os.path.normcase(hijo) != os.path.normcase(real) and self.en(hijo, real):
                    hallados[os.path.normcase(hijo)] = hijo
        return sorted(hallados.values(), key=len)

    def vista(self, real: str) -> "list[tuple[str, str]]":
        """(nombre, dónde está) de una carpeta de fuera: la del usuario con los cambios del programa encima."""
        hay = {os.path.normcase(n): (n, os.path.join(real, n)) for n in os.listdir(real)}
        for hijo in self.cambiados(real):
            if os.path.normcase(os.path.dirname(hijo)) != os.path.normcase(real):
                continue
            donde, nombre = self.sombra(hijo), os.path.basename(hijo)
            clave = os.path.normcase(nombre)
            if os.path.lexists(donde):
                hay[clave] = (hay.get(clave, (nombre, ""))[0], donde)
            else:
                hay.pop(clave, None)
        return sorted(hay.values(), key=lambda v: os.path.normcase(v[0]))

    def duplicar_carpeta(self, real: str) -> None:
        destino = self.carpeta(real)
        fuera = self.del_proyecto(real) is None
        if not self.mapeada(real) and (fuera or not os.path.isdir(destino)):
            total = 0
            for actual, _, nombres in os.walk(real):
                total += sum(os.path.getsize(os.path.join(actual, n)) for n in nombres)
                if total > TOPE_CARPETA:
                    raise OSError(errno.EACCES, "Carpeta del usuario demasiado grande para duplicarla en la copia", real)
            if not fuera:
                shutil.copytree(real, destino)
            else:  # la del usuario y, encima, lo que el programa ya había escrito o borrado en ella
                cambios = [(os.path.relpath(h, real), self.sombra(h)) for h in self.cambiados(real)]
                nueva = destino + "~"
                if os.path.isdir(real):
                    shutil.copytree(real, nueva)
                os.makedirs(nueva, exist_ok=True)
                for rel, donde in cambios:
                    alli = os.path.join(nueva, rel)
                    if os.path.isdir(alli):
                        shutil.rmtree(alli)
                    elif os.path.isfile(alli):
                        os.remove(alli)
                    if os.path.isdir(donde):
                        shutil.copytree(donde, alli)
                    elif os.path.isfile(donde):
                        os.makedirs(os.path.dirname(alli), exist_ok=True)
                        shutil.copyfile(donde, alli)
                shutil.rmtree(destino, ignore_errors=True)
                os.replace(nueva, destino)
        self.marcar("_carpetas", real)

    # ---- qué hace cada operación (devuelven la ruta que hay que usar, o None si es la dada)

    def al_escribir(self, ruta: str) -> "str | None":
        real = os.path.realpath(ruta)
        if not self.redirige(real):
            return None
        # Abrir, borrar o recortar una carpeta falla sin tocarla; duplicada como archivo, lo de dentro dejaba de existir
        # («tempfile» da al open la carpeta y su «opener» elige el nombre; «try: os.remove(x) except: rmtree(x)»).
        if not self.mapeada(real) and os.path.isdir(real) and not _es_enlace(ruta):
            return None
        return self.duplicar(real)

    def es_raiz_con_ajenas(self, ruta) -> bool:
        return os.path.isdir(self.ajenas) and os.path.normcase(os.path.realpath(os.fsdecode(ruta))) == os.path.normcase(self.dentro)

    def al_leer(self, ruta: str) -> "str | None":
        if not BASE.search(ruta) and not os.path.isdir(self.ajenas):
            return None  # aún no se ha desviado nada
        try:
            junta = os.path.abspath(ruta)
            if self.en(junta, self.dentro) or (self.del_proyecto(junta) is None and self.libre(junta)):
                return None
            real = os.path.realpath(ruta)
            if not self.protegida(real):
                return None
            if self.mapeada(real):
                return self.sombra(real)
            # una base que aún no se ha abierto: «existe» tiene que contestar lo mismo antes y después de crearla
            if BASE.search(real) and self.redirige(real) and not os.path.isdir(real):
                return self.duplicar(real)
        except (OSError, ValueError):
            pass  # leer lo del usuario no lo cambia, y «exists» no puede reventar
        return None

    def al_listar(self, ruta: str) -> "list[tuple[str, str]] | None":
        """(nombre, dónde está) de lo que hay que enseñar al listar «ruta»; None si vale lo del disco."""
        if not os.path.isdir(self.ajenas):
            return None
        real = os.path.realpath(ruta)
        if not self.protegida(real):
            return None
        fuera = self.del_proyecto(real) is None
        if self.mapeada(real) or (not fuera and self.marcada("_tocadas", real)):
            donde = self.carpeta(real)
            return [(n, os.path.join(donde, n)) for n in os.listdir(donde)]
        if fuera and self.marcada("_tocadas", real) and os.path.isdir(real):
            return self.vista(real)
        return None

    def al_crear_carpeta(self, ruta: str) -> "str | None":
        real = os.path.realpath(ruta)
        if not self.protegida(real):
            return None
        padre = os.path.dirname(real)
        if self.mapeada(real):
            if os.path.isfile(self.sombra(real)):
                return self.sombra(real)  # hay un archivo con ese nombre: que falle como siempre
            if not self.hay_carpeta(padre):
                return os.path.join(self.ajenas, "_no_esta", os.path.basename(real))
        elif os.path.lexists(real) or not self.redirige(real) or not self.hay_carpeta(padre):
            return None  # el original contesta (ya existe, falta la de arriba) sin crear nada del usuario
        self.marcar("_carpetas", real)
        self.marcar("_tocadas", padre)
        destino = self.carpeta(real)
        os.makedirs(os.path.dirname(destino), exist_ok=True)
        return destino

    def al_quitar_carpeta(self, ruta: str) -> "str | None":
        real = os.path.realpath(ruta)
        if not self.protegida(real):
            return None
        if self.mapeada(real):
            return self.carpeta(real)
        if not self.redirige(real) or not os.path.isdir(real):
            return None
        sombra = self.carpeta(real)
        if self.del_proyecto(real) is None:
            quedan = self.vista(real)
        else:
            quedan = os.listdir(sombra) if os.path.isdir(sombra) else []
        if quedan:
            raise OSError(errno.ENOTEMPTY, os.strerror(errno.ENOTEMPTY), ruta)
        shutil.rmtree(sombra, ignore_errors=True)
        self.marcar("_carpetas", real)
        self.marcar("_tocadas", os.path.dirname(real))
        return _HECHO

    def al_borrar_arbol(self, ruta: str) -> "str | None":
        real = os.path.realpath(ruta)
        if os.path.islink(ruta) or not self.redirige(real):
            return None
        mapeada = self.mapeada(real)
        if not os.path.isdir(self.carpeta(real) if mapeada else real):
            return self.sombra(real) if mapeada else None  # no es una carpeta: que falle como siempre
        if self.del_proyecto(real) is None:  # las subcarpetas y archivos de fuera están en la copia cada uno por su lado
            for hijo in self.cambiados(real):
                donde = self.sombra(hijo)
                if os.path.isdir(donde):
                    shutil.rmtree(donde, ignore_errors=True)
                elif os.path.isfile(donde):
                    os.remove(donde)
        shutil.rmtree(self.carpeta(real), ignore_errors=True)
        self.marcar("_carpetas", real)
        self.marcar("_tocadas", os.path.dirname(real))
        return _HECHO

    def al_mover(self, origen: str, destino: str) -> "tuple[str, str] | None":
        a, b = os.path.realpath(origen), os.path.realpath(destino)
        saca, mete = self.redirige(a), self.redirige(b)
        if not saca and not mete:
            return None
        es_carpeta = os.path.isdir(self.carpeta(a) if self.mapeada(a) else a)
        if es_carpeta:
            if saca:
                self.duplicar_carpeta(a)
                origen = self.carpeta(a)
            if mete:
                if self.hay_carpeta(os.path.dirname(b)):
                    os.makedirs(os.path.dirname(self.carpeta(b)), exist_ok=True)
                self.marcar("_carpetas", b)
                self.marcar("_tocadas", os.path.dirname(b))
                destino = self.carpeta(b)
            if saca:
                self.marcar("_tocadas", os.path.dirname(a))
            return origen, destino
        return self.duplicar(a) if saca else origen, self.duplicar(b) if mete else destino

    def al_copiar_arbol(self, destino: str, existe_vale: bool) -> "str | None":
        real = os.path.realpath(destino)
        if not self.redirige(real):
            return None
        mapeada = self.mapeada(real)
        if os.path.exists(self.carpeta(real) if mapeada else real):
            if not existe_vale:
                raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), destino)
            self.duplicar_carpeta(real)
        self.marcar("_carpetas", real)
        self.marcar("_tocadas", os.path.dirname(real))
        os.makedirs(os.path.dirname(self.carpeta(real)), exist_ok=True)
        return self.carpeta(real)

    # ---- las envolturas

    def cambiar(self, como, ruta):
        """«ruta» tal como hay que dársela a la función original."""
        if self.ocupado() or not isinstance(ruta, _RUTAS):
            return ruta
        otra = self.calculando(como, os.fsdecode(ruta))
        if otra is None:
            return ruta
        if otra is _HECHO:
            return otra
        return os.fsencode(otra) if isinstance(os.fspath(ruta), bytes) else otra

    def envolver(self, modulo, nombre: str, funcion) -> None:
        original = getattr(modulo, nombre, None)
        if original is None:
            return
        nueva = _Envoltura(functools.partial(funcion, original), original)
        nueva.__module__ = modulo.__name__
        nueva.__name__ = nueva.__qualname__ = nombre  # ntpath.exists se llama «_path_exists» por dentro
        setattr(modulo, nombre, nueva)
        for admite in ("supports_dir_fd", "supports_fd", "supports_follow_symlinks", "supports_effective_ids"):
            if original in getattr(os, admite, ()):
                getattr(os, admite).add(nueva)

    def instalar(self) -> None:
        yo = self
        escribe = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND

        def leyendo(original, path, *a, **k):
            if k.get("dir_fd") is None:
                path = yo.cambiar(yo.al_leer, path)
            return original(path, *a, **k)

        def escribiendo(original, path, *a, **k):
            if k.get("dir_fd") is None:
                path = yo.cambiar(yo.al_escribir, path)
            return original(path, *a, **k)

        def retocando(original, path, *a, **k):  # permisos y fechas
            if k.get("dir_fd") is None and isinstance(path, _RUTAS) and not yo.ocupado():
                real = yo.calculando(os.path.realpath, os.fsdecode(path))
                if yo.calculando(lambda: yo.redirige(real) and not yo.mapeada(real) and os.path.isdir(real)):
                    return None  # los de una carpeta del usuario se quedan como están
                path = yo.cambiar(yo.al_escribir, path)
            return original(path, *a, **k)

        def abriendo(original, file, mode="r", *a, **k):
            cambia = isinstance(mode, str) and any(c in mode for c in "wax+")
            return original(yo.cambiar(yo.al_escribir if cambia else yo.al_leer, file), mode, *a, **k)

        def abriendo_os(original, path, flags, *a, **k):
            if k.get("dir_fd") is None:
                path = yo.cambiar(yo.al_escribir if flags & escribe else yo.al_leer, path)
            return original(path, flags, *a, **k)

        def listando(original, path=None):
            aqui = "." if path is None else path
            if yo.ocupado() or not isinstance(aqui, _RUTAS):
                return original(path)
            vista = yo.calculando(yo.al_listar, os.fsdecode(aqui))
            if vista is None:
                hallado = original(path)
                if not yo.calculando(yo.es_raiz_con_ajenas, aqui):
                    return hallado
                if isinstance(hallado, list):
                    return [n for n in hallado if os.fsdecode(n) != AJENAS]
                return _Entradas(hallado)
            carpeta = os.fspath(aqui)
            if isinstance(carpeta, bytes):
                vista = [(os.fsencode(n), donde) for n, donde in vista]
            if original.__name__ == "listdir":
                return [n for n, _ in vista if os.fsdecode(n) != AJENAS]
            return _Entradas(iter([_Entrada(carpeta, n, donde) for n, donde in vista]))

        def creando(original, path, *a, **k):
            if k.get("dir_fd") is None:
                path = yo.cambiar(yo.al_crear_carpeta, path)
            return original(path, *a, **k)

        def quitando(original, path, *a, **k):
            if k.get("dir_fd") is None:
                path = yo.cambiar(yo.al_quitar_carpeta, path)
            return None if path is _HECHO else original(path, *a, **k)

        def vaciando(original, path, *a, **k):
            if k.get("dir_fd") is None:
                path = yo.cambiar(yo.al_borrar_arbol, path)
            return None if path is _HECHO else original(path, *a, **k)

        def pareja(src, dst):
            if yo.ocupado() or not isinstance(src, _RUTAS) or not isinstance(dst, _RUTAS):
                return None
            return yo.calculando(yo.al_mover, os.fsdecode(src), os.fsdecode(dst))

        def renombrando(original, src, dst, *a, **k):
            if k.get("src_dir_fd") is None and k.get("dst_dir_fd") is None and (otras := pareja(src, dst)):
                src, dst = [os.fsencode(r) for r in otras] if isinstance(os.fspath(src), bytes) else otras
            return original(src, dst, *a, **k)

        def enlazando(original, src, dst, *a, **k):
            if k.get("dir_fd") is None and k.get("dst_dir_fd") is None:
                dst = yo.cambiar(yo.al_escribir, dst)
            return original(src, dst, *a, **k)

        def copiando(original, src, dst, *a, a_carpeta=True, **k):
            if yo.ocupado() or not isinstance(src, _RUTAS) or not isinstance(dst, _RUTAS):
                return original(src, dst, *a, **k)
            if a_carpeta and os.path.isdir(dst):
                dst = os.path.join(dst, os.path.basename(src))
            original(yo.cambiar(yo.al_leer, src), yo.cambiar(yo.al_escribir, dst), *a, **k)
            return dst

        def moviendo(original, src, dst, *a, **k):
            if not yo.ocupado() and isinstance(src, _RUTAS) and isinstance(dst, _RUTAS):
                final = dst
                if os.path.isdir(dst):
                    final = os.path.join(dst, os.path.basename(os.fsdecode(src).rstrip("/\\")))
                if otras := pareja(src, final):
                    if final != dst and os.path.exists(final):
                        raise shutil.Error(f"Destination path '{final}' already exists")
                    original(*otras, *a, **k)
                    return final
            return original(src, dst, *a, **k)

        def copiando_arbol(original, src, dst, *a, **k):
            if not yo.ocupado() and isinstance(dst, _RUTAS):
                otra = yo.calculando(yo.al_copiar_arbol, os.fsdecode(dst), k.get("dirs_exist_ok", False))
                if otra:
                    original(yo.cambiar(yo.al_leer, src), otra, *a, **k)
                    return dst
            return original(src, dst, *a, **k)

        def copiando_en_windows(original, src, dst, *a):
            return original(yo.cambiar(yo.al_leer, src), yo.cambiar(yo.al_escribir, dst), *a)

        if os.name == "nt":  # «copy2» copia con esta, sin abrir: el copytree y el move guardan el copy2 de antes
            import _winapi
            self.envolver(_winapi, "CopyFile2", copiando_en_windows)
        for modulo, nombres, funcion in (
                (os, ("stat", "lstat", "access", "chdir"), leyendo), (os.path, ("exists", "isfile", "isdir", "lexists"), leyendo),
                (os, ("remove", "unlink", "truncate"), escribiendo), (os, ("chmod", "utime"), retocando),
                (os, ("open",), abriendo_os), (os, ("listdir", "scandir"), listando), (os, ("mkdir",), creando),
                (os, ("rmdir",), quitando), (os, ("rename", "replace"), renombrando), (os, ("link", "symlink"), enlazando),
                (shutil, ("copy", "copy2"), copiando), (shutil, ("copyfile",), functools.partial(copiando, a_carpeta=False)),
                (shutil, ("move",), moviendo), (shutil, ("copytree",), copiando_arbol), (shutil, ("rmtree",), vaciando)):
            for nombre in nombres:
                self.envolver(modulo, nombre, funcion)
        if os.name == "nt":  # «os» sacó sus funciones de «nt»: las que borran o escriben, también desde ahí
            import nt
            for nombre in ("remove", "unlink", "truncate", "open", "rmdir", "rename", "replace"):
                setattr(nt, nombre, getattr(os, nombre))
        abrir, crudo = io.open, io.FileIO
        self.envolver(io, "open", abriendo)
        builtins.open = io.open
        self.repartir(abrir, io.open)
        self.instalar_crudo(crudo)
        if sqlite3 is not None:
            conectar, conexion = sqlite3.connect, sqlite3.Connection
            self.instalar_sqlite()
            self.repartir(conectar, sqlite3.connect)
            self.repartir(conexion, sqlite3.Connection)
        self.instalar_hijos()

    @staticmethod
    def repartir(viejo, nuevo) -> None:
        """Quien se guardó el original antes de llegar aquí usa el nuevo («bz2» y «tarfile» hacen «_builtin_open = open»
        al importarse, y «_io.open» es el mismo)."""
        for modulo in list(sys.modules.values()):
            for nombre, valor in list(getattr(modulo, "__dict__", {}).items()):
                if valor is viejo:
                    setattr(modulo, nombre, nuevo)

    def instalar_crudo(self, real) -> None:
        """io.FileIO abre sin pasar por «open»."""
        yo = self

        class Meta(type):  # lo que abre «open» sigue siendo un io.FileIO
            def __instancecheck__(cls, obj):
                return isinstance(obj, real) if cls is Crudo else super().__instancecheck__(obj)

            def __subclasscheck__(cls, otra):
                return issubclass(otra, real) if cls is Crudo else super().__subclasscheck__(otra)

        class Crudo(real, metaclass=Meta):
            def __init__(self, file, mode="r", closefd=True, opener=None):
                cambia = isinstance(mode, str) and any(c in mode for c in "wax+")
                super().__init__(yo.cambiar(yo.al_escribir if cambia else yo.al_leer, file), mode, closefd, opener)

        Crudo.__name__ = Crudo.__qualname__ = "FileIO"
        Crudo.__module__ = "io"
        self.repartir(real, Crudo)

    # ---- SQLite

    def base(self, ruta: str) -> str:
        """La base que se abre en lugar de «ruta» (la misma si ya está en la copia)."""
        def calcular():
            real = os.path.realpath(ruta)
            if self.a_mano(real) or (self.del_proyecto(real) is None and self.libre(real)):
                return ruta
            return self.duplicar(real)

        try:
            return self.calculando(calcular)
        except OSError as e:  # sin duplicado no se abre nada: nunca la del usuario
            raise sqlite3.OperationalError(f"unable to open database file ({e})") from e

    def nombre_de_base(self, texto: str, es_uri: bool) -> str:
        if es_uri and texto.startswith("file:"):
            from urllib.parse import urlsplit
            from urllib.request import pathname2url, url2pathname
            u = urlsplit(texto)
            if "mode=memory" in u.query or u.path in ("", ":memory:"):
                return texto
            ruta = url2pathname(u.path)
            otra = self.base(ruta)
            return texto if otra == ruta else "file:" + pathname2url(otra) + (f"?{u.query}" if u.query else "")
        return texto if texto in ("", ":memory:") else self.base(texto)

    def argumentos(self, a: tuple, k: dict) -> "tuple[tuple, dict]":
        """Los de connect(), con la base cambiada."""
        es_uri = bool(k.get("uri") or len(a) > 7 and a[7])
        dada = a[0] if a else k.get("database")
        if isinstance(dada, _RUTAS):
            otra = self.nombre_de_base(os.fsdecode(dada), es_uri)
            if otra != os.fsdecode(dada):
                if a:
                    a = (otra, *a[1:])
                else:
                    k = {**k, "database": otra}
        return a, k

    def adjuntando(self, funcion, sql, params: tuple, patron):
        """Ejecuta «sql»; si trae ATTACH o VACUUM INTO, con su archivo cambiado. «params» es () o (parámetros,)."""
        if not isinstance(sql, str) or not re.search("(?i)attach|vacuum", sql):
            return funcion(sql, *params)
        params = list(params)

        def cambia(m):
            dada = m.group(2)
            if dada[0] in "'\"":
                texto = self.nombre_de_base(dada[1:-1].replace(dada[0] * 2, dada[0]), True)
                return m.group(1) + "'" + texto.replace("'", "''") + "'"
            if params:
                clave = (int(dada[1:] or 1) - 1) if dada[0] == "?" else dada[1:]
                try:
                    valores = dict(params[0]) if isinstance(clave, str) else list(params[0])
                    if isinstance(valores[clave], str):
                        valores[clave] = self.nombre_de_base(valores[clave], True)
                        params[0] = valores
                except (KeyError, IndexError, TypeError, ValueError):
                    pass  # SQLite dará su error
            return m.group(0)

        sql, hallados = patron.subn(cambia, sql)
        antes, self.hilo.revisado = getattr(self.hilo, "revisado", False), bool(hallados)
        try:
            return funcion(sql, *params)
        finally:
            self.hilo.revisado = antes

    def instalar_sqlite(self) -> None:
        yo, real, cursor, abre = self, sqlite3.Connection, sqlite3.Cursor, sqlite3.connect
        adjuntar = getattr(sqlite3, "SQLITE_ATTACH", 24)

        def autorizar(accion, archivo, *resto):
            """Por si un ATTACH llega por otro camino: ninguno de fuera de la copia."""
            if accion != adjuntar:
                return sqlite3.SQLITE_OK
            if archivo is None:  # parámetro o expresión: solo vale lo que ya cambiamos arriba
                return sqlite3.SQLITE_OK if getattr(yo.hilo, "revisado", False) else sqlite3.SQLITE_DENY
            if archivo in ("", ":memory:") or "mode=memory" in archivo:
                return sqlite3.SQLITE_OK
            if archivo.startswith("file:"):
                from urllib.parse import urlsplit
                from urllib.request import url2pathname
                archivo = url2pathname(urlsplit(archivo).path)
            donde = yo.calculando(os.path.realpath, archivo)
            return sqlite3.SQLITE_OK if yo.en(donde, yo.dentro) else sqlite3.SQLITE_DENY

        class Cursor(cursor):
            def execute(self, sql, *params):
                return yo.adjuntando(super().execute, sql, params, UNA_ORDEN)

            def executescript(self, script):
                return yo.adjuntando(super().executescript, script, (), GUION)

        class Meta(type):  # las conexiones de una fábrica propia siguen siendo sqlite3.Connection (pandas lo mira)
            def __instancecheck__(cls, obj):
                return isinstance(obj, real) if cls is Conexion else super().__instancecheck__(obj)

            def __subclasscheck__(cls, otra):
                return issubclass(otra, real) if cls is Conexion else super().__subclasscheck__(otra)

        class Conexion(real, metaclass=Meta):
            def __init__(self, *a, **k):
                a, k = yo.argumentos(a, k)
                super().__init__(*a, **k)
                self.set_authorizer(autorizar)

            def cursor(self, factory=Cursor):
                return super().cursor(factory)

            def execute(self, sql, *params):
                return yo.adjuntando(super().execute, sql, params, UNA_ORDEN)

            def executescript(self, script):
                return yo.adjuntando(super().executescript, script, (), GUION)

        Conexion.__name__ = Conexion.__qualname__ = "Connection"
        Conexion.__module__ = "sqlite3"

        def conectar(*a, **k):
            a, k = yo.argumentos(a, k)
            if len(a) <= 5:
                k.setdefault("factory", Conexion)
            con = abre(*a, **k)
            if isinstance(con, real) and Conexion not in type(con).__mro__:  # las nuestras ya lo llevan puesto
                con.set_authorizer(autorizar)
            return con

        envuelta = _Envoltura(conectar, abre)
        envuelta.__module__ = "sqlite3"
        sqlite3.connect = sqlite3.dbapi2.connect = envuelta
        sqlite3.Connection = sqlite3.dbapi2.Connection = Conexion

    # ---- procesos hijos

    def entorno(self, env) -> dict:
        """«env» con lo que hace falta para que un Python hijo cargue también esta protección."""
        env = dict(env)
        claves = {(k.upper() if os.name == "nt" else k): k for k in env}
        env[claves.get("AGENTE_SOLO_BASES", "AGENTE_SOLO_BASES")] = self.dentro
        env[claves.get("AGENTE_ORIGINAL", "AGENTE_ORIGINAL")] = self.proyecto
        ruta = claves.get("PYTHONPATH", "PYTHONPATH")
        previas = [p for p in os.fsdecode(env.get(ruta) or "").split(os.pathsep)
                   if p and os.path.normcase(p) != os.path.normcase(SITIO)]
        env[ruta] = os.pathsep.join([SITIO, *previas])
        for nombre, valor in (("AGENTE_DRIVERS", self.drivers), ("AGENTE_RECHAZOS", self.rechazos)):
            if valor:
                env[claves.get(nombre, nombre)] = valor
        return env

    def instalar_hijos(self) -> None:
        nuevo = self.entorno(os.environ)
        for nombre in ("AGENTE_SOLO_BASES", "AGENTE_ORIGINAL", "PYTHONPATH"):
            os.environ[nombre] = nuevo[nombre]  # los hijos que heredan el entorno
        yo, iniciar = self, subprocess.Popen.__init__

        @functools.wraps(iniciar)
        def iniciar_protegido(popen, *a, **k):  # y los que reciben uno propio
            if k.get("env") is not None:
                k["env"] = yo.entorno(k["env"])
            elif len(a) > 10 and a[10] is not None:
                a = (*a[:10], yo.entorno(a[10]), *a[11:])
            iniciar(popen, *a, **k)

        subprocess.Popen.__init__ = iniciar_protegido


def _con_respaldo(archivo: str, linea: int, escrito: str = "") -> bool:
    """¿La línea está en un «try» que atrapa ImportError? Quien importa trae su alternativa (sqlite) y sigue. Con «escrito»
    (un archivo del proyecto) solo vale si ahí pone «import escrito», que el análisis previo ve: cargado por su nombre, ese
    «except» no prueba que haya alternativa (sys.exit «instala los requisitos», driver = None)."""
    try:
        import ast
        with open(archivo, "rb") as f:
            arbol = ast.parse(f.read())
    except (ImportError, OSError, SyntaxError, ValueError):
        return False
    if escrito and not any(isinstance(n, (ast.Import, ast.ImportFrom)) and n.lineno <= linea <= n.end_lineno and escrito in
                           [x.split(".")[0] for x in ([n.module or ""] if isinstance(n, ast.ImportFrom) else
                                                      [a.name for a in n.names])] for n in ast.walk(arbol)):
        return False
    atrapa = {"ImportError", "ModuleNotFoundError"}
    return any(isinstance(n, ast.Try) and n.body[0].lineno <= linea <= n.body[-1].end_lineno
               and any(atrapa & {getattr(t, "id", "") for t in getattr(h.type, "elts", [h.type])} for h in n.handlers)
               for n in ast.walk(arbol))


class _SinServidor:
    """No deja cargar el controlador de un servidor de base de datos: lo que se escriba allí no vuelve con la copia. El
    análisis previo (base_en_servidor) no ve un nombre que llega de un fichero de configuración. Envuelve la búsqueda de
    «import» y no ocupa un puesto de sys.meta_path, que el proyecto y pytest reordenan («insert(0)», «pop(0)», reasignar)."""

    def __init__(self, copia: _Copia):
        self.copia = copia
        self.drivers = set(copia.drivers.split(",")) - {""}

    def instalar(self) -> None:
        buscar = _bootstrap._find_spec

        def buscando(nombre, path, target=None):
            ficha = buscar(nombre, path, target)  # solo se rechaza lo que de verdad se cargaría: sin instalar, como siempre
            if (ficha is None or nombre.split(".")[0].lower() not in self.drivers
                    # de un paquete de espacio de nombres se mira cada submódulo
                    or ficha.origin in (None, "namespace") and ficha.submodule_search_locations is not None
                    or self.propio(ficha.origin or "")):
                return ficha
            return ModuleSpec(nombre, self, origin=ficha.origin)  # falla al cargar, no al preguntar si está

        self.copia.repartir(buscar, buscando)  # en «_frozen_importlib» y en quien ya la tenía («importlib.util»)

    def propio(self, ruta: str) -> bool:
        """¿Es un fichero del proyecto (en la copia o en el original)? Un motor.py suyo sí; lo instalado en su .venv, no."""
        if not ruta or ruta.startswith("<") or ruta in ("built-in", "frozen"):
            return False
        real = self.copia.calculando(os.path.realpath, ruta)
        if self.copia.en(real, os.path.dirname(SITIO)):  # las sondas, si lo que se verifica es el propio Aura
            return False
        return any(self.copia.en(real, raiz) and not {"site-packages", "dist-packages"}
                   & set(os.path.relpath(real, raiz).lower().split(os.sep)) for raiz in (self.copia.dentro, self.copia.proyecto))

    def create_module(self, ficha):
        self.anotar(ficha.name)
        marco = sys._getframe(1)
        while marco and marco.f_code.co_name != "load_setuptools_entrypoints":  # ¿lo está cargando un plugin de pytest?
            marco = marco.f_back
        ep = marco.f_locals.get("ep") if marco else None
        plugin = f" (lo carga el plugin de pytest «{ep.name}»)" if ep else ""
        raise ModuleNotFoundError(f"Aura no carga «{ficha.name}» al verificar{plugin}: habla con un servidor de base de datos "
                                  "y lo que se escriba allí no vuelve con la copia.", name=ficha.name)

    def exec_module(self, modulo):  # create_module nunca deja llegar aquí; sin este método no es un cargador
        pass

    def anotar(self, nombre: str) -> None:
        """Apunta el rechazo para verificar si en la pila hay código del proyecto. «sondeo»: una biblioteca tanteando al
        importarse, o hay un «except ImportError» que lo recoge (en el proyecto, solo alrededor de un «import» escrito);
        «nombre»: el proyecto lo carga por su nombre dentro de un «except ImportError»; «firme»: el resto. Sin código
        suyo (un plugin) no se apunta."""
        marco, pila, suyos = sys._getframe(1), [], []
        while marco is not None:
            archivo = marco.f_code.co_filename
            if self.propio(archivo):
                suyos.append(len(pila))
            pila.append((archivo, marco.f_lineno, marco.f_code.co_name))
            marco = marco.f_back
        if not suyos or not self.copia.rechazos:
            return
        driver = nombre.split(".")[0]

        def recoge(escrito):  # ¿un «except ImportError»? En el proyecto, «escrito» pide además ese «import» a la vista
            return any(a != __file__ and self.copia.calculando(_con_respaldo, a, n, escrito if i in suyos else "")
                       for i, (a, n, _) in enumerate(pila[:suyos[-1] + 1]))

        tanteo = any(f == "<module>" and not a.startswith("<") for a, _, f in pila[:suyos[0]]) or recoge(driver)
        clase = "sondeo" if tanteo else "nombre" if recoge("") else "firme"
        try:
            descriptor = _abrir_crudo(self.copia.rechazos, os.O_WRONLY | os.O_APPEND)
            try:
                _escribir_crudo(descriptor, f"{clase} {driver}\n".encode())
            finally:
                _cerrar_crudo(descriptor)
        except OSError:
            pass


def redirigir(copia: str, original: str = "") -> None:
    """Desde aquí, este proceso y sus hijos no escriben fuera de «copia». Llamarla otra vez no hace nada."""
    if getattr(sys, "_agente_proteccion", None) is None:
        sys._agente_proteccion = _Copia(copia, original)
        sys._agente_proteccion.instalar()
        _SinServidor(sys._agente_proteccion).instalar()  # si falla, no se ejecuta nada
