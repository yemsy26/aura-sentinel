"""Entorno para lanzar código del usuario sin que toque sus datos: ver sondas/bases_en_copia.py. Y el respaldo de
base_en_servidor: su análisis no lo ve todo, así que esos procesos tampoco cargan un controlador de servidor."""
import functools
import os
import re
import tempfile
from contextvars import ContextVar

from .base_en_servidor import AUXILIARES, SERVIDORES, aviso_al_cargar
from .proyecto import archivos

# su sitecustomize.py protege cada Python que arranque con esta carpeta delante en PYTHONPATH
SITIO = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sondas", "proteccion")
DRIVERS = ",".join(sorted(SERVIDORES - AUXILIARES))
_RECHAZOS: ContextVar[str] = ContextVar("rechazos", default="")  # dónde apuntan los rechazos los procesos de este paso
# Los avisos que piden escribir o arreglar pruebas: tras un rechazo sobran, como en modo servidor (un modelo obediente las
# corre contra la base de verdad).
PIDE_PRUEBAS = re.compile(r"^No hay tests|^Las pruebas no envían|esas pruebas no se ejecutan nunca|NO prueba tu código|"
                          r"no tiene ningún assert")


def entorno_protegido(copia: str, original: str, entorno: dict | None = None) -> dict[str, str]:
    """Copia de «entorno» (o del actual) con la que Python, y sus hijos, no escriben fuera de «copia»."""
    e = dict(os.environ if entorno is None else entorno)
    e["AGENTE_SOLO_BASES"] = str(copia)
    e["AGENTE_ORIGINAL"] = str(original)
    e["AGENTE_DRIVERS"], e["AGENTE_RECHAZOS"] = DRIVERS, _RECHAZOS.get()
    nuestra = os.path.normcase(SITIO)
    previas = [p for p in e.get("PYTHONPATH", "").split(os.pathsep)
               if p and os.path.normcase(os.path.abspath(p)) != nuestra]
    e["PYTHONPATH"] = os.pathsep.join([SITIO, *previas])
    return e


def _nombra(texto: str, drivers: list[str]) -> bool:
    return any(re.search(rf"(?i)\b{re.escape(d)}\b", texto) for d in drivers)


def _rechazados(marca: str, errores: list[str]) -> tuple[list[str], bool]:
    """(controladores que el proyecto quiso cargar, si lo que falle sin ellos se descarta). Un «sondeo» (una biblioteca
    tanteando, o el proyecto con su «except ImportError») solo cuenta si algún error del paso lo nombra. «nombre» (cargado
    por su nombre dentro de ese «except») cuenta, pero puede ser un extra: por sí solo no descarta los fallos."""
    try:
        with open(marca, encoding="utf-8") as f:
            lineas = [x.split() for x in f if x.strip()]
    except OSError:
        return [], False
    cuentan = [(clase, d) for clase, d in lineas if clase != "sondeo" or any(_nombra(e, [d]) for e in errores)]
    return sorted({d for _, d in cuentan}), any(clase != "nombre" for clase, _ in cuentan)


def _base_propia(raiz) -> bool:
    """¿Usa sqlite? Entonces lo cargado por nombre puede ser un extra; si no, lo probable es que ahí esté su base."""
    return any(b"sqlite" in p.read_bytes().lower() for p in archivos(raiz, ".py", ".pyw"))


def rechazo_ajeno(salida: str) -> "tuple[str, str] | None":
    """(controlador, plugin) si es un plugin de pytest quien quiso cargarlo: sin código del proyecto en la pila no hay nada
    apuntado que cubra ese fallo. El plugin, «» si no se sabe cuál es; None si no es el caso."""
    visto = re.search(r"Aura no carga «(\w+)", salida)
    al_cargar = re.search(r"(loading|importing) plugin|load_setuptools_entrypoints", salida)  # la última: pytest viejo
    if not visto or not al_cargar or _rechazados(_RECHAZOS.get(), [salida])[0]:
        return None
    plugin = re.search(r"lo carga el plugin de pytest «([^»{}]+)»", salida)
    return visto[1], plugin[1] if plugin else ""


def sin_servidor(que: str):
    """Para un paso de verificar que ejecuta el proyecto: si quiso cargar el controlador de un servidor, lo que falló no es
    de fiar (no se manda arreglar nada) y se dice SIN PROBAR, como cuando base_en_servidor lo ve antes de ejecutar."""
    def envolver(paso):
        @functools.wraps(paso)
        def con_respaldo(raiz, rutas, python, inf, *resto):
            descriptor, marca = tempfile.mkstemp(prefix="agente_rechazos_")  # fuera de la carpeta del usuario
            os.close(descriptor)
            ficha, errores, bien = _RECHAZOS.set(marca), len(inf.errores), len(inf.ok)
            pruebas = inf.hechos.get("pruebas")
            try:
                paso(raiz, rutas, python, inf, *resto)
                cargados, descarta = _rechazados(marca, inf.errores[errores:])
                if drivers := ", ".join(cargados):
                    propia = not descarta and _base_propia(raiz)
                    sueltos = [e for e in inf.errores[errores:]
                               if not _nombra(e, cargados) and not PIDE_PRUEBAS.search(e)] if propia else []
                    del inf.errores[errores:], inf.ok[bien:]  # ni lo que falló ni lo que «salió bien» sin esa base
                    inf.avisos = [a for a in inf.avisos if not PIDE_PRUEBAS.search(a)]
                    if (aviso := aviso_al_cargar(drivers)) not in inf.avisos:  # las pruebas y el programa: una vez
                        inf.aviso_arriba(aviso)
                    inf.avisos += [f"Falló sin {drivers} y no lo nombra; corrígelo solo si no viene de no haberlo cargado: {e}"
                                   for e in sueltos]
                    inf.hechos.setdefault("sin_probar_servidor", []).append(f"{que} (quiso cargar el controlador {drivers})")
                    if inf.hechos.get("pruebas") is not pruebas:  # las corrió este paso: sus cifras tampoco valen
                        medidas = ("pasan", "fallan", "saltadas", "base_vigilada")
                        for clave in medidas:
                            inf.hechos["pruebas"].pop(clave, None)
                        inf.hechos["pruebas"]["corridas"] = False
            finally:
                _RECHAZOS.reset(ficha)
                try:
                    os.unlink(marca)
                except OSError:
                    pass
        return con_respaldo
    return envolver
