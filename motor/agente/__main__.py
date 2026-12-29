"""CLI: python -m agente [carpeta] [--tarea "..."] [--json]"""
import argparse
import json
import os
import queue
import sys
import threading
from pathlib import Path

from . import __version__, compat, complementos, config, ecosistemas
from . import modelo as cargador
from .bucle import Agente, color
from .entorno import aislar_temporales, soltar_temporales
from .grande import INCOMPLETA
from .llm import ErrorLLM, detectar
from .prompts import LECCIONES, REGLAS_USUARIO

AYUDA = """Comandos: /plan  /contexto  /verificar  /nuevo (olvida el historial)  /salir
  /regla <texto>  corrige una conducta del agente para siempre (p. ej. /regla usa siempre pytest)
  /reglas         muestra las reglas y lecciones guardadas
  /grande <texto> cambio grande por partes (plan por módulos, contexto limpio y commit local por parte)
Texto de varias líneas: empieza y termina con una línea que tenga solo \"\"\" """


def leer_entrada() -> str:
    linea = input(color("\ntú> ", "verde"))
    if linea.strip() != '"""':
        return linea.strip()
    partes = []
    while (l := input("... ")).strip() != '"""':
        partes.append(l)
    return "\n".join(partes).strip()


def modo_json(cfg: dict, carpeta: str) -> int:
    """Protocolo para IDEs: órdenes JSON por stdin y eventos JSON por stdout, uno por línea.

    Órdenes: {"tipo": "tarea"|"regla"|"revisar", "texto": ...} ("tarea" con "revisar_plan": true pregunta por el plan
    antes de cambiar nada; con "modo": "autonomo" no pide permisos ni pregunta; "perfil" lo lee el modelo y no se guarda), {"tipo": "nuevo"|"verificar"|"plan"|
    "procesos"|"salir"}, {"tipo": "detener", "id": N}, {"tipo": "restaurar", "numero": N} y
    {"tipo": "respuesta", "si": bool} tras un evento "confirmar" (trae "comando" y "motivo") y
    {"tipo": "respuesta", "texto": "..."} tras un evento "pregunta" (trae "pregunta" y "opciones"). Cada orden acaba con un evento "fin"
    (con "datos" estructurados en "procesos"); mientras tanto llegan "paso", "archivos", "progreso",
    "aviso" y "nota". Mientras corre una "tarea" se puede mandar {"tipo": "indicacion", "texto": ...}: el modelo la
    lee antes de su siguiente paso.
    """
    canal, sys.stdout = sys.stdout, sys.stderr  # cualquier print suelto va a stderr: el canal solo lleva eventos
    try:
        return _protocolo(cfg, carpeta, canal)
    finally:
        sys.stdout = canal


def entrada_propia():
    """Las órdenes se leen en un hilo, y en Windows un hijo que herede una tubería con una lectura pendiente se queda
    colgado al arrancar: la tubería pasa a un descriptor que no se hereda y la entrada estándar queda vacía."""
    if sys.stdin is not sys.__stdin__:  # sustituida (pruebas)
        sys.stdin.reconfigure(encoding="utf-8", errors="replace")
        return sys.stdin
    propia = os.dup(0)
    vacia = os.open(os.devnull, os.O_RDONLY)
    os.dup2(vacia, 0)
    os.close(vacia)
    return open(propia, encoding="utf-8", errors="replace")


def _protocolo(cfg: dict, carpeta: str, canal) -> int:
    entrada = entrada_propia()
    cerrojo = threading.Lock()
    cola: queue.Queue = queue.Queue()
    indicaciones: queue.Queue = queue.Queue()

    def emitir(tipo: str, **datos) -> None:
        with cerrojo:
            canal.write(json.dumps({"tipo": tipo, **datos}, ensure_ascii=False) + "\n")
            canal.flush()

    def leer() -> None:
        try:
            for linea in entrada:
                if not linea.strip():
                    continue
                try:
                    orden = json.loads(linea)
                    tipo = orden.get("tipo")
                except (ValueError, AttributeError):
                    cola.put({"invalida": linea[:200]})
                    continue
                if tipo == "indicacion":
                    if texto := str(orden.get("texto", "")).strip():
                        indicaciones.put(texto)
                    continue
                if tipo == "tarea":  # una que llegó tarde para la anterior no se cuela en esta
                    _vaciar(indicaciones)
                cola.put(orden)
        finally:
            cola.put(None)

    def leer_ordenes():
        for orden in iter(cola.get, None):
            if "invalida" in orden:
                emitir("error", texto=f"Orden JSON inválida: {orden['invalida']}")
            else:
                yield orden

    ordenes = leer_ordenes()
    threading.Thread(target=leer, daemon=True).start()

    def responder(tipo: str, **datos) -> dict:
        emitir(tipo, **datos)
        for orden in ordenes:
            if orden.get("tipo") == "respuesta":
                return orden
            emitir("error", texto=f"Esperaba la respuesta a '{tipo}' y llegó '{orden.get('tipo')}'.")
        return {}

    try:
        cargador.preparar(cfg, lambda texto: emitir("aviso", texto=texto), detectar)  # el pedido o el cargado
        agente = Agente(cfg, Path(carpeta), interactivo=True)
    except ErrorLLM as e:
        emitir("error", texto=str(e))
        return 2
    aislar_temporales(agente.h.dir_agente / "tmp", ecosistemas.ENTORNO)
    agente.emitir, agente.responder, agente.indicaciones = emitir, responder, indicaciones
    info = getattr(agente.llm, "info", {})  # ficha del modelo en Bionic/LM Studio
    for aviso in compat.avisos(info, agente.llm.contexto, int(cfg["carga"]["contexto_min"])):
        emitir("aviso", texto=aviso)
    emitir("listo", version=__version__, modelo=agente.llm.modelo, contexto=agente.llm.contexto,
           servidor=agente.llm.base, proyecto=str(agente.h.raiz), entorno=agente.entorno,
           capacidades=compat.resumen(info))
    try:
        for orden in ordenes:
            tipo, texto, estado, datos = orden.get("tipo"), str(orden.get("texto", "")), "ok", None
            if tipo == "salir":
                break
            try:
                if tipo == "tarea":
                    agente.autonomo = orden.get("modo") == "autonomo"
                    agente.revisar_plan = bool(orden.get("revisar_plan")) and not agente.autonomo
                    agente.perfil = nota_perfil(orden.get("perfil"))
                    respuesta = agente.tarea(texto)
                    estado = "incompleta" if INCOMPLETA.match(respuesta) else "ok"
                elif tipo == "nuevo":
                    agente.ctx.vaciar()
                    respuesta = "Historial borrado (los archivos y el plan se conservan)."
                elif tipo == "regla":
                    respuesta = agente.nueva_regla(texto)
                elif tipo == "verificar":
                    respuesta = agente.h.verificar_cmd()
                elif tipo == "plan":
                    respuesta = agente.h.plan_texto() or "(sin plan)"
                elif tipo == "revisar":
                    respuesta = agente.h.revisar_cmd(pedido=texto)
                elif tipo == "procesos":  # los que el agente lanzó con fondo=true (servidores, juegos...)
                    respuesta = agente.h.procesos_cmd("listar")
                    datos = [{"id": n, "vivo": p["proc"].poll() is None, "comando": p["comando"]}
                             for n, p in agente.h.procesos.items()]
                elif tipo == "detener":
                    respuesta = agente.h.procesos_cmd("detener", int(orden.get("id") or 0))
                elif tipo == "restaurar":  # vuelve a un punto de restauración (0 = el último que funcionaba)
                    respuesta = agente.h.restaurar(int(orden.get("numero") or 0))
                    emitir("archivos", rutas=[])
                else:
                    respuesta, estado = f"Orden desconocida: {tipo}", "error"
            except Exception as e:
                agente.ctx.reparar()
                respuesta, estado = f"Error interno: {type(e).__name__}: {e}", "error"
            if tipo == "tarea" and (sin_leer := _vaciar(indicaciones)):
                emitir("aviso", texto="La tarea acabó antes de leer lo que escribiste; envíalo otra vez: "
                                      + " | ".join(sin_leer))
            emitir("fin", orden=tipo, estado=estado, respuesta=respuesta, uso=agente.ctx.uso(), datos=datos)
    finally:
        agente.cerrar()
        soltar_temporales()
    return 0


def nota_perfil(perfil) -> str:
    """La nota que acompaña a la tarea en el mensaje al modelo; vacía si Aura no manda perfil."""
    texto = str(perfil or "").strip()
    return f"\n\n(Perfil del usuario, tenlo en cuenta: {texto})" if texto else ""


def _vaciar(cola: queue.Queue) -> list:
    sacadas = []
    while not cola.empty():
        sacadas.append(cola.get())
    return sacadas


def probar_modelo(cfg: dict, clave: str) -> int:
    """Avisos de la carga en líneas sueltas; la última línea es el resultado en JSON (lo lee Aura)."""
    from .prueba_modelo import probar
    try:
        r = probar(cfg, clave, avisar=lambda texto: print(texto, flush=True))
    except ErrorLLM as e:
        r = {"modelo": clave, "veredicto": "no apto", "motivos": [str(e)], "limites": [], "detalles": {}}
    print(json.dumps(r, ensure_ascii=False), flush=True)
    return 0 if r["veredicto"] != "no apto" else 1


def main() -> int:
    for flujo in (sys.stdout, sys.stderr):
        flujo.reconfigure(encoding="utf-8", errors="replace")
    os.system("")  # activa colores ANSI en la consola de Windows
    ap = argparse.ArgumentParser(prog="agente", description="Agente de programación local para LM Studio / Bionic")
    ap.add_argument("carpeta", nargs="?", default=".", help="carpeta del proyecto (se crea si no existe)")
    ap.add_argument("--tarea", help="ejecuta una sola tarea y sale")
    ap.add_argument("--razonamiento", choices=["auto", "on", "off"])
    ap.add_argument("--max-pasos", type=int)
    ap.add_argument("--json", action="store_true", help="protocolo de eventos JSON por stdin/stdout (para IDEs)")
    ap.add_argument("--modelo", help="clave del modelo (en vez de la de agente.json); lo carga si falta")
    ap.add_argument("--probar-modelo", metavar="CLAVE", help="prueba si ese modelo sirve para el agente (lo carga) y sale")
    a = ap.parse_args()

    cfg = config.cargar()
    if a.razonamiento:
        cfg["razonamiento"] = a.razonamiento
    if a.max_pasos:
        cfg["max_pasos"] = a.max_pasos
    if a.modelo:
        cfg["modelo"] = a.modelo
    if a.probar_modelo:
        return probar_modelo(cfg, a.probar_modelo)
    complementos.actualizar_en_segundo_plano()  # el motor SAT nuevo no espera a que alguien pulse «Instalar motor»
    if a.json:
        return modo_json(cfg, a.carpeta)
    try:
        cargador.preparar(cfg, detectar=detectar)
        agente = Agente(cfg, Path(a.carpeta), interactivo=a.tarea is None)
    except ErrorLLM as e:
        print(color(f"[ERROR] {e}", "rojo"))
        return 2
    aislar_temporales(agente.h.dir_agente / "tmp", ecosistemas.ENTORNO)

    print(color(f"Agente Local {__version__}", "negrita") +
          color(f"  modelo={agente.llm.modelo}  contexto={agente.llm.contexto}  servidor={agente.llm.base}", "gris"))
    print(color(f"Proyecto: {agente.h.raiz}\nEntorno: {agente.entorno}", "gris"))
    try:
        if a.tarea:
            agente.tarea(a.tarea)
            return 0
        print(color(AYUDA, "gris"))
        while True:
            try:
                texto = leer_entrada()
            except EOFError:
                break
            if not texto:
                continue
            if texto in ("/salir", "/exit", "salir"):
                break
            if texto == "/plan":
                print(agente.h.plan_texto() or "(sin plan)")
            elif texto == "/contexto":
                print(agente.ctx.uso())
            elif texto.startswith("/regla "):
                print(agente.nueva_regla(texto[7:]))
            elif texto == "/reglas":
                for f in (REGLAS_USUARIO, LECCIONES):
                    print(f.read_text(encoding="utf-8") if f.exists() else f"({f.name} vacío)")
            elif texto == "/verificar":
                print(agente.h.verificar_cmd())
            elif texto == "/nuevo":
                agente.ctx.vaciar()
                print("Historial borrado (los archivos y el plan se conservan).")
            elif texto.startswith("/") and not texto.startswith("/grande "):
                print(AYUDA)
            else:
                try:
                    agente.tarea(texto)
                except KeyboardInterrupt:
                    agente.ctx.reparar()
                    print(color("\n  (interrumpido; escribe 'continúa' para seguir)", "amarillo"))
                print(color(f"  [{agente.ctx.uso()}]", "gris"))
    except KeyboardInterrupt:
        pass
    finally:
        agente.cerrar()
        soltar_temporales()
    return 0


if __name__ == "__main__":
    sys.exit(main())
