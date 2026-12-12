"""Servidor MCP 'agente-local': las mismas herramientas del agente para usarlas desde Bionic / LM Studio.

Carpeta inicial: variable AGENTE_RAIZ. El modelo puede cambiarla con la herramienta proyecto(ruta).
"""
import atexit
import functools
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
try:  # mcp 2.x renombró FastMCP a MCPServer (misma API de decoradores)
    from mcp.server.mcpserver import MCPServer as FastMCP
except ImportError:
    from mcp.server.fastmcp import FastMCP

from agente import ecosistemas
from agente.entorno import aislar_temporales
from agente.esquemas import ESQUEMAS
from agente.herramientas import Herramientas

D = {e["function"]["name"]: e["function"]["description"] for e in ESQUEMAS}
MAX_CHARS = int(os.environ.get("AGENTE_MAX_CHARS", "6000"))
H = Herramientas(os.environ.get("AGENTE_RAIZ") or Path.home() / "Proyectos", MAX_CHARS)
if os.environ.get("AGENTE_RAIZ"):  # sin ella es la carpeta de todos los proyectos: se aísla al elegir uno
    aislar_temporales(H.dir_agente / "tmp", ecosistemas.ENTORNO)
mcp = FastMCP("agente-local")
atexit.register(lambda: H.detener_todos())


def herramienta(descripcion: str):
    """Como mcp.tool, contando cada llamada como un paso: sin bucle, «probado después de escribir» no significaba nada."""
    def registrar(funcion):
        @functools.wraps(funcion)
        def con_paso(*args, **kwargs):
            H.paso += 1
            return funcion(*args, **kwargs)
        return mcp.tool(description=descripcion)(con_paso)
    return registrar


@herramienta("Muestra la carpeta del proyecto actual o la cambia (ruta absoluta; se crea si no existe). "
                      "Llámala primero con la carpeta que indique el usuario.")
def proyecto(ruta: str = "") -> str:
    global H
    if ruta:
        H.detener_todos()
        H = Herramientas(ruta, MAX_CHARS)
        aislar_temporales(H.dir_agente / "tmp", ecosistemas.ENTORNO)  # TEMP propio: ver entorno.aislar_temporales
    plan = H.plan_texto()
    return f"Proyecto: {H.raiz}\n{H.listar('.', 1)}" + (f"\nPlan:\n{plan}" if plan else "")


@herramienta(D["plan"])
def plan(pasos: list[str]) -> str:
    return H.plan(pasos)


@herramienta(D["paso_hecho"])
def paso_hecho(numero: int, nota: str = "") -> str:
    return H.paso_hecho(numero, nota)


@herramienta(D["listar"])
def listar(ruta: str = ".", profundidad: int = 2) -> str:
    return H.listar(ruta, profundidad)


@herramienta(D["leer"])
def leer(ruta: str, desde: int = 1, lineas: int = 200) -> str:
    return H.leer(ruta, desde, lineas)


@herramienta(D["buscar"])
def buscar(patron: str, ruta: str = ".", extension: str = "") -> str:
    return H.buscar(patron, ruta, extension)


@herramienta(D["escribir"])
def escribir(ruta: str, contenido: str, anadir: bool = False) -> str:
    return H.escribir(ruta, contenido, anadir)


@herramienta(D["editar"])
def editar(ruta: str, buscar: str, reemplazar: str) -> str:
    return H.editar(ruta, buscar, reemplazar)


@herramienta(D["ejecutar"])
def ejecutar(comando: str, segundos: int = 120, fondo: bool = False) -> str:
    return H.ejecutar(comando, segundos, fondo)


@herramienta(D["procesos"])
def procesos(accion: str = "listar", id: int = 0) -> str:
    return H.procesos_cmd(accion, id)


@herramienta(D["crear_bat"])
def crear_bat(nombre: str, comandos: list[str], descripcion: str = "", usar_venv: bool = False) -> str:
    return H.crear_bat(nombre, comandos, descripcion, usar_venv)


@herramienta(D["web_buscar"])
def web_buscar(consulta: str) -> str:
    return H.web_buscar(consulta)


@herramienta(D["web_leer"])
def web_leer(url: str, buscar: str = "") -> str:
    return H.web_leer(url, buscar)


@herramienta(D["investigar"])
def investigar(pregunta: str, web: bool = False) -> str:
    return H.investigar(pregunta, web)


@herramienta(D["guia"])
def guia(tema: str) -> str:
    return H.guia(tema)


@herramienta(D["version"])
def version(paquete: str, ecosistema: str = "pypi") -> str:
    return H.version(paquete, ecosistema)


@herramienta(D["verificar"])
def verificar(ruta: str = ".", segundos: int = 8) -> str:
    return H.verificar_cmd(ruta, segundos)


def _revisor(requisitos: str, enfoque: str) -> tuple[str, bool]:
    from agente import config, llm
    from agente.revision import revisar as revisar_codigo
    cfg = config.cargar()
    base, modelo, ctx = llm.detectar(cfg)
    if not modelo:
        return "Revisión no disponible: no hay modelo cargado.", True
    return revisar_codigo(llm.LLM(base, modelo, ctx, cfg), H.raiz, requisitos, H.verificacion["informe"], enfoque,
                          H.evidencia_texto())


@herramienta(D["revisar"] + " En 'requisitos' copia lo que pidió el usuario.")
def revisar(requisitos: str, enfoque: str = "") -> str:
    H.revisar_cb = _revisor
    return H.revisar_cmd(requisitos, enfoque)


@herramienta(D["restaurar"])
def restaurar(checkpoint: int = 0) -> str:
    return H.restaurar(checkpoint)


@herramienta(D["calcular"])
def calcular(codigo: str, segundos: int = 30) -> str:
    return H.calcular(codigo, segundos)


@herramienta(D["resolver_sat"])
def resolver_sat(archivo: str, segundos: int = 60, modelo: str = "") -> str:
    return H.resolver_sat(archivo, segundos, modelo)


@herramienta(D["aprender"])
def aprender(leccion: str, tema: str = "") -> str:
    return H.aprender(leccion, tema)


@herramienta(D["experimentar"])
def experimentar(codigo: str, lenguaje: str = "python", segundos: int = 60) -> str:
    return H.experimentar(codigo, lenguaje, segundos)


@herramienta(D["abrir_android_studio"])
def abrir_android_studio(ruta: str = ".") -> str:
    return H.abrir_android_studio(ruta)


@herramienta(D["ver_pantalla"])
def ver_pantalla(ruta: str = "", pregunta: str = "", segundos: int = 2) -> str:
    return H.ver_pantalla(ruta, pregunta, segundos)


@herramienta(D["git"] + " Sin consola para confirmar: lo destructivo se bloquea.")
def git(accion: str = "estado", mensaje: str = "", nombre: str = "", ruta: str = "", comando: str = "") -> str:
    return H.git(accion, mensaje, nombre, ruta, comando)


if __name__ == "__main__":
    mcp.run()
