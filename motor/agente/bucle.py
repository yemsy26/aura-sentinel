"""Bucle del agente: planificar -> ejecutar herramientas -> verificar -> terminar, con controles que no dependen del modelo."""
import json
import os
import re
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import base_negocio, caja, en_curso, grande, lecciones, memoria_stratum, metricas, seleccion
from . import llm as cliente
from . import mapa as mapa_repo
from .cierre_honesto import (
    CON_PENDIENTES,
    bloque_de_cambios,
    bloque_de_estado,
    cambios_de_tarea,
    contradicciones_de_pruebas,
    desmentir_listo,
    errores_del_informe,
    pendientes_de_verificar,
)
from .contexto import Contexto
from .datos_vigilados import pide_borrar
from .esquemas import ESQUEMA_MAPA, ESQUEMA_RECORDAR, ESQUEMAS, esquemas_mcp
from .filas_base import bloque_de_datos, filas_cambiadas, lista_de_perdidas
from .filas_de_prueba import bloque_de_pruebas
from .herramientas import Herramientas, archivos_pedidos, archivos_por_crear, despachar
from .llamadas import (
    SOLO_TOOL_CALL,
    acaba_en_llamada,
    argumentos,
    coaccionar,
    hay_bloques,
    llamadas_en_texto,
    llamadas_rotas,
    quitar_marcas,
    registrar,
    sin_llamadas,
)
from .prompts import REGLAS_USUARIO, entorno, sistema
from .proyecto import IGNORAR, es_codigo, ignorado
from .readme_miente import respuesta_miente
from .revision import SIN_RESPUESTA, aprobada, mtime_fuentes, revisar
from .verificacion import (
    borrados_fuera,
    claves_del_proyecto,
    claves_inventadas,
    claves_sin_respaldo,
    interfaz_dicha_sin_ver,
    interfaz_sin_ver,
    rutas_inventadas,
)

ICONOS = {"plan": "PLAN", "paso_hecho": "HECHO", "listar": "ls", "leer": "leer", "buscar": "grep", "escribir": "+",
          "editar": "~", "ejecutar": ">", "procesos": "ps", "herramienta": "caja", "crear_bat": "bat", "web_buscar": "web", "web_leer": "web",
          "investigar": "web", "guia": "guia", "version": "ver", "verificar": "QA", "revisar": "REV",
          "aprender": "nota", "restaurar": "UNDO", "ver_pantalla": "VER", "git": "git", "mapa": "mapa",
          "plan_partes": "PARTES", "terminar": "FIN", "mcp_listar": "mcp", "mcp_usar": "mcp", "recordar": "mem"}
ARG_VISIBLE = ("ruta", "comando", "consulta", "pregunta", "url", "nombre", "patron", "tema", "paquete", "accion",
               "numero", "enfoque")
ES_ERROR = (r"(exit=[1-9-]|ERROR|TIMEOUT|RECHAZADO|Argumentos|VERIFICACIÓN \([^)]*\): [1-9]|VISUAL: PROBLEMAS|"
            r"'buscar' aparece|"
            r"REVISIÓN:(?=[\s\S]*CAMBIOS NECESARIOS))")
# Tras estas herramientas el IDE refresca el editor y el árbol de archivos (modo --json).
CAMBIAN_ARCHIVOS = {"escribir", "editar", "crear_bat", "restaurar", "ejecutar", "herramienta", "git", "mcp_usar"}
AVISO_MAPA = "\n\n(Repositorio grande: mira mapa() antes de listar o leer archivos.)"
RETOMA = ("\n\nTAREA EN CURSO (la pidió el usuario antes y esta conversación empieza de nuevo):\n{tarea}\n\n"
          "PLAN Y ESTADO:\n{plan}\n\nMira primero lo que ya hay en la carpeta y sigue desde ahí; no rehagas lo hecho.")
# Importar una herramienta desde un script: sin este aviso, el modelo acaba programando su propio resolvedor.
MODULO_ES_HERRAMIENTA = re.compile(r"No module named '(resolver_sat|calcular)'")
PUNTO_NUMERADO = re.compile(r"(?:^|[\s(,;:.])(\d{1,2})\)")  # «1) qué hace, 2) cómo se arranca…»
MIN_CAR_POR_PUNTO = 120  # menos que esto por punto pedido no es una respuesta


def puntos_pedidos(orden: str) -> int:
    """Cuántos puntos numerados seguidos (1), 2), 3)…) enumera la orden del usuario."""
    n = 0
    for m in PUNTO_NUMERADO.finditer(orden):
        if int(m[1]) == n + 1:
            n += 1
    return n


def aviso_herramienta(resultado: str) -> str:
    m = MODULO_ES_HERRAMIENTA.search(resultado)
    return (f"\n[AVISO: {m[1]} es una herramienta tuya, no un módulo de Python: tus scripts no pueden usarla. Quita el import, "
            f"haz que el script solo escriba el archivo o lea el resultado, y llama tú a {m[1]} entre un script y otro.]" if m else "")
APROBAR_PLAN = "Aprobar y empezar"
DEPENDEN_DEL_ESTADO = {"recordar", "ejecutar", "herramienta", "leer", "listar", "buscar", "procesos", "verificar", "revisar", "paso_hecho",
                       "ver_pantalla", "git", "resolver_sat"}


def color(txt: str, c: str) -> str:
    codigos = {"gris": "90", "verde": "32", "rojo": "31", "amarillo": "33", "cian": "36", "negrita": "1"}
    return f"\033[{codigos[c]}m{txt}\033[0m" if sys.stdout.isatty() else txt


@dataclass
class _Marcha:
    """Lo que el bucle recuerda durante una tarea para notar que el modelo se atasca."""
    modo: str
    razonar: bool
    por_aprobar: bool
    repeticiones: dict[str, int] = field(default_factory=dict)
    lecturas: dict[tuple, int] = field(default_factory=dict)  # del mismo archivo sin escribir nada entre medias
    cambios: int = 0  # acciones NUEVAS que pueden cambiar el proyecto (un comando distinto: copiar, instalar...)
    fallos: dict[str, int] = field(default_factory=dict)
    rechazos_fin: int = 0
    desde_aprobado: int = -1  # pasos desde que revisar() aprobó sin pasar por terminar; -1 = nada que recordar
    empujones: int = 0
    encargo: bool = False  # mandato largo (no una pregunta ni «continúa»): se hace con herramientas
    actuo: bool = False  # el modelo llamó a alguna herramienta en esta tarea
    orden: bool = False  # lo que escribió el usuario no es una pregunta
    ilegibles: int = 0  # llamadas seguidas que no se pudieron leer
    pedido_sin_crear: bool = False  # ya se le recordó que falta un archivo pedido
    perdidas: int = 0  # respuestas seguidas con una llamada rota junto a una buena
    escritos: list[str] = field(default_factory=list)  # archivos que esta tarea escribió, para decir qué quedó hecho si se corta


INDICACION = ("EL USUARIO TE ESCRIBE MIENTRAS TRABAJAS (es parte del encargo y manda sobre lo anterior; "
              "si cambia el plan, actualízalo): ")


class Agente:
    def __init__(self, cfg: dict, raiz: Path, interactivo: bool = True):
        self.cfg, self.interactivo = cfg, interactivo
        self.indicaciones = None  # cola con lo que el usuario escribe mientras trabaja (--json)
        self.indicadas: list[str] = []  # las leídas en este mandato: las partes del modo grande las repiten
        self.al_indicar = None  # modo grande: guarda en su estado las que llegan durante una parte
        base, modelo, ventana = cliente.detectar(cfg)
        if not modelo:
            raise cliente.ErrorLLM("No hay ningún LLM cargado. Ejecuta cargar_modelo.bat (o carga uno en Bionic/LM Studio).")
        self.llm = cliente.LLM(base, modelo, ventana, cfg)
        self.llm.avisar = lambda texto: self._salida("aviso", texto)
        max_chars = cfg["max_chars_resultado"] or max(2500, min(12000, int(ventana * 0.2)))
        confirmar = (lambda c: True) if not cfg["confirmar_peligrosos"] else self._confirmar if interactivo else None
        self.h = Herramientas(raiz, max_chars, cfg["timeout_comando"], confirmar)
        self.h.cfg_llm = cfg  # ver_pantalla consulta al mismo servidor/modelo
        # + mapa en repos grandes y las de mcp.json (se deciden al empezar un mandato; las de un servidor apagado se quitan)
        self.h.memoria = memoria_stratum.crear(cfg, self.h.raiz, self.h.dir_agente, ventana, max_chars)
        self.esquemas = [*ESQUEMAS, ESQUEMA_RECORDAR] if self.h.memoria else ESQUEMAS
        self.tokens_herr = len(json.dumps(self.esquemas, ensure_ascii=False)) // 3 + 400
        self.con_mapa = self.mcp_meta = False
        self.mcp_ofrecidos: set[str] = set()  # servidores MCP ya ofrecidos; los demás esperan a una tarea que los pida
        self.mcp_resto: int | None = None  # caracteres de esquemas MCP que aún caben
        self.hilo_mapa = None  # caché del mapa poniéndose al día en segundo plano
        self.requisitos_parte = ""  # modo grande: lo que la revisión debe exigir en la parte en curso
        self.entorno = entorno()
        self.ctx = Contexto(ventana, sistema(self.h.raiz, ventana, self.entorno), self.tokens_herr)
        self.ctx.memoria = self.h.memoria
        self.registro = self.h.dir_agente / "registro.log"
        self.h.dir_agente.mkdir(exist_ok=True)
        self._ultimo_progreso = 0.0
        self.pasos_totales = 0
        self.requeridos: set[str] = set()
        self.inicio_tarea = 0
        self.inicio_encargo = 0  # como inicio_tarea, pero «continúa» no lo mueve
        self._rutas_avisadas: set[str] = set()
        self._interfaz_avisada = False
        self._entorno_avisado = self._sin_probar_avisado = False
        self._respuesta_avisada = False
        self._cifras_avisadas: set[str] = set()  # contradicciones de pruebas ya devueltas al modelo (una vez cada una)
        self._firmes_avisados: set[str] = set()  # lo que el motor vio al usar el programa, devuelto ya al modelo
        self.revisiones = 0
        self.sin_revisor = False  # el revisor no contestó en esta tarea: el cierre lo dice
        self._nativas = False  # el modelo ya ha hecho alguna llamada nativa
        self._revision_real: dict | None = None  # la última que escribió el motor: revision.json no se falsifica (m4185)
        self._sin_revision = False  # revision.json no se puede escribir: la revisión está solo en memoria
        self._tam_registro = 0
        self._sin_registro = False  # ya se avisó de que registro.log no se puede escribir
        self._sin_resumen = False  # ya se avisó de que resumen.md no se puede escribir
        self.h.revisar_cb = self._revisar
        self.h.avisar_cb = lambda texto: self._salida("aviso", texto, "rojo")
        self.h.preguntar_cb = self._preguntar if interactivo else None
        self.emitir = None  # modo --json: emitir(tipo, **datos) publica un evento para el IDE
        self.responder = None  # modo --json: responder(tipo, **datos) espera la respuesta del usuario
        self.revisar_plan = False  # el usuario aprueba el plan antes de que se cambie nada (opción de Aura)
        self.autonomo = False  # modo Autónomo de Aura: sin permisos ni preguntas; lo que los pide no se ejecuta
        self.bloqueados: list[tuple[str, str]] = []  # (motivo, comando) rechazados en modo Autónomo
        self.perfil = ""  # nota con el perfil del usuario (orden «tarea» de Aura)

    # ---------- utilidades de consola ----------
    def _confirmar(self, comando: str, motivo: str = "ejecutar un comando potencialmente destructivo") -> bool:
        if self.responder:
            return bool(self.responder("confirmar", comando=comando, motivo=motivo).get("si"))
        print(color(f"\n  ¿Permitir {motivo}?\n    {comando}", "amarillo"))
        return input("  (s/n) > ").strip().lower() in ("s", "si", "sí", "y")

    def _preguntar(self, pregunta: str, opciones: list[str]) -> str:
        if self.responder:
            return str(self.responder("pregunta", pregunta=pregunta, opciones=opciones).get("texto", ""))
        print(color(f"\n  El agente pregunta: {pregunta}", "amarillo"))
        for i, o in enumerate(opciones, 1):
            print(f"    {i}. {o}")
        respuesta = input("  (número u otra respuesta) > ").strip()
        return opciones[int(respuesta) - 1] if respuesta.isdigit() and 0 < int(respuesta) <= len(opciones) else respuesta

    def _preguntar_plan(self, plan: str) -> str | None:
        """None si el usuario aprueba el plan; si no, los cambios que pide ("" si no contestó, que no es un «sí»)."""
        respuesta = self._preguntar("Revisa el plan antes de que empiece:\n" + plan, [APROBAR_PLAN]).strip()
        self._log("PLAN aprobado por el usuario" if respuesta == APROBAR_PLAN else
                  f"PLAN: el usuario pide cambios: {respuesta}" if respuesta else "PLAN sin respuesta: no se aprueba")
        return None if respuesta == APROBAR_PLAN else respuesta

    def _aprobar_plan(self, resultado: str) -> tuple[bool, str]:
        """El usuario revisa el plan antes de empezar: lo aprueba o pide cambios. Devuelve (sigue por aprobar, resultado)."""
        cambios = self._preguntar_plan(self.h.plan_texto())
        if cambios is None:
            return False, resultado + "\n[El usuario APROBÓ el plan: empieza por el paso 1.]"
        if not cambios:  # la pregunta se cortó (cancelar, interfaz sin respuesta)
            return True, resultado + "\n[El usuario NO ha aprobado el plan: no cambies archivos.]"
        return True, resultado + (f"\n[El usuario pide cambios en el plan: {cambios}\nRehaz el plan con plan(...) "
                                  "con esos cambios y espera a que lo apruebe; no cambies archivos todavía.]")

    def _progreso(self, razon: int, texto: int) -> None:
        ahora = time.time()
        if self.emitir:
            if ahora - self._ultimo_progreso > 1.0:
                self._ultimo_progreso = ahora
                self.emitir("progreso", fase="escribiendo" if texto else "pensando", caracteres=texto or razon)
        elif sys.stdout.isatty() and ahora - self._ultimo_progreso > 0.25:
            self._ultimo_progreso = ahora
            fase = f"escribiendo {texto} car" if texto else f"pensando {razon} car"
            print(f"\r  {color(fase, 'gris')}   ", end="", flush=True)

    @staticmethod
    def _limpiar_linea() -> None:
        if sys.stdout.isatty():
            print("\r" + " " * 70 + "\r", end="")

    def _salida(self, tipo: str, texto: str, tono: str = "amarillo") -> None:
        """Consola: línea con color. Modo --json: evento (aviso o nota)."""
        if self.emitir:
            self.emitir(tipo, texto=texto)
        else:
            print(color(f"  {texto}", tono))

    def _decir(self, texto: str) -> None:
        if not self.emitir:  # en modo --json la respuesta final va en el evento "fin"
            print(color("\nAgente: ", "negrita") + texto)

    def _log(self, texto: str) -> None:
        hora = time.strftime("%H:%M:%S")
        try:
            tam = self.registro.stat().st_size
        except OSError:
            tam = 0
        # m4185: el modelo vació el registro con `echo [] > registro.log`; no se puede restaurar, pero queda dicho.
        aviso = (f"[{hora}] MANIPULACIÓN: este registro tenía {self._tam_registro} bytes y ahora {tam}: se vació o se recortó "
                 "fuera del motor.\n") if tam < self._tam_registro else ""
        try:
            with open(self.registro, "a", encoding="utf-8") as f:
                f.write(f"{aviso}[{hora}] {texto}\n")
        except OSError as e:  # una carpeta con ese nombre traída con el proyecto, o solo lectura: la orden sigue
            if not self._sin_registro:  # el registro es el rastro de lo hecho: su falta se dice, una vez
                self._sin_registro = True
                self._salida("aviso", f"No puedo escribir .agente/registro.log ({type(e).__name__}): sigo, pero lo que haga "
                             "no queda registrado.", "rojo")
            return
        try:
            self._tam_registro = self.registro.stat().st_size
        except OSError:
            pass

    def _medir(self, c: dict, args: dict, inicio: float, resultado: str) -> None:
        metricas.anotar(self.h.dir_agente, tipo="llamada", paso=self.pasos_totales, nombre=c["name"],
                        s=round(time.time() - inicio, 2), args_car=len(c.get("arguments") or ""),
                        resultado_car=len(resultado), **metricas.detalle(c["name"], args))

    def _compactar(self, forzar: bool = False) -> None:
        inicio = time.time()
        texto = self.ctx.compactar(self.llm, self._estado(), forzar=forzar, anexo=self._errores_pendientes())
        self.h.leidos.clear()  # el modelo ya no ve lo leído: que pueda volver a leerlo sin que se le diga «ya lo leíste»
        metricas.anotar(self.h.dir_agente, tipo="compactar", paso=self.pasos_totales, s=round(time.time() - inicio, 2),
                        texto=texto)
        self._salida("aviso", f"({texto})")

    def _errores_pendientes(self) -> str:
        """Los errores que dejó el último verificar. Al recortar o resumir la conversación el informe se perdía y el
        modelo seguía sin saber qué le faltaba corregir (m4324)."""
        v = self.h.verificacion
        if v["errores"] <= 0 or v["paso"] < self.inicio_encargo:
            return ""
        caben = min(4000, int(self.ctx.ventana * 0.15))  # letras
        lista = pendientes_de_verificar(v["informe"], tope=25, largo=max(160, min(400, caben // v["errores"])))
        while len(lista) > 1 and sum(map(len, lista)) > caben:
            lista.pop()
        if not lista:
            return ""
        # El detalle (el assert, la excepción) va en las líneas siguientes: del sitio que sobra, el final de cada uno.
        detalles = [d for _, d in errores_del_informe(v["informe"])[:len(lista)]]
        cupo = min(600, (caben - sum(map(len, lista))) // max(1, sum(map(bool, detalles))))
        for i, d in enumerate(detalles):
            if d and cupo >= 80:
                lista[i] += "\n" + (d if len(d) <= cupo else "    [...]" + d[-cupo:])
        ver = ("Falta el detalle de algunos: ejecuta lo que falla para verlo." if cupo < 80 and any(detalles)
               else "No lo repitas solo para ver la lista: corrige lo que falte y verifica después.")
        cambio = " Después cambiaste archivos: alguno puede estar ya corregido." if self.h.paso_escritura > v["paso"] else ""
        resto = f"\n(y {v['errores'] - len(lista)} más)" if v["errores"] > len(lista) else ""
        return (f"\n\n[ERRORES QUE DEJÓ TU ÚLTIMO verificar (paso {v['paso']}).{cambio} {ver}]\n"
                + "\n".join(f"- {x}" for x in lista) + resto)

    def _mostrar(self, paso: int, nombre: str, args: dict, resultado: str) -> None:
        visible = next((str(args[k]) for k in ARG_VISIBLE if k in args), "")
        primera = resultado.strip().splitlines()[0] if resultado.strip() else ""
        malo = bool(re.match(r"(exit=[1-9-]|ERROR|TIMEOUT|BLOQUEADO|No existe|No encontré|RECHAZADO|'buscar' aparece|"
                             r"VERIFICACIÓN \([^)]*\): [1-9]|VISUAL: PROBLEMAS)", primera))
        if self.emitir:
            evento = {"paso": paso, "herramienta": nombre, "detalle": visible[:300], "resultado": primera[:300],
                      "error": malo, "salida": resultado[:2000], "uso": self.ctx.uso()}
            if nombre == "ejecutar" and len(resultado) > 2000:  # el resumen de las pruebas está al final
                evento["salida"] = f"{resultado[:500]}\n[...]\n{resultado[-1500:]}"
            if nombre in ("plan", "paso_hecho"):
                evento["plan"] = self.h.plan_texto()
            self.emitir("paso", **evento)
            if nombre in CAMBIAN_ARCHIVOS:  # rutas vacías = refrescar todo el árbol
                ruta = args.get("ruta") or args.get("nombre")
                self.emitir("archivos", rutas=[str(ruta)] if ruta and nombre not in ("ejecutar", "herramienta", "git") else [])
            return
        print(f"  [{paso}] {color(ICONOS.get(nombre, nombre), 'cian')} {visible[:90]}  "
              f"{color('-> ' + primera[:110], 'rojo' if malo else 'gris')}")
        if nombre == "plan":
            print(color("      " + self.h.plan_texto().replace("\n", "\n      "), "gris"))

    # ---------- bucle ----------
    def tarea(self, texto: str, max_pasos: int | None = None, requeridos: set[str] | None = None,
              etiqueta: str = "") -> str:
        """Un mandato del usuario. Con max_pasos es una parte del modo grande (no se vuelve a enrutar)."""
        if max_pasos is None and self.autonomo:
            return self._sin_nadie(texto, requeridos, etiqueta)
        return self._enrutar(texto, max_pasos, requeridos, etiqueta)

    def _sin_nadie(self, texto: str, requeridos: set[str] | None, etiqueta: str) -> str:
        """Modo Autónomo: nadie da permisos ni contesta. Lo destructivo o que sale del equipo se rechaza, se sigue,
        y el resumen final dice qué no se ejecutó."""
        antes = self.h.confirmar, self.h.preguntar_cb
        self.bloqueados = []

        def rechazar(comando: str, motivo: str = "comando potencialmente destructivo") -> bool:
            if (motivo, comando) not in self.bloqueados:
                self.bloqueados.append((motivo, comando))
                self._salida("nota", f"· Bloqueado en modo Autónomo: {comando[:200]}", "amarillo")
            return False

        self.h.confirmar, self.h.preguntar_cb = rechazar, None
        try:
            respuesta = self._enrutar(texto, None, requeridos, etiqueta)
        finally:
            self.h.confirmar, self.h.preguntar_cb = antes
        if not self.bloqueados:
            return respuesta
        lista = "".join(f"\n- {motivo}: {' '.join(comando.split())[:200]}" for motivo, comando in self.bloqueados[:10])
        if len(self.bloqueados) > 10:
            lista += f"\n- y {len(self.bloqueados) - 10} más (están en .agente/registro.log)"
        self._log(f"BLOQUEADO EN MODO AUTÓNOMO: {self.bloqueados}")
        return f"{respuesta}\n\nNo se ejecutó (modo Autónomo, necesitaba tu permiso):{lista}"

    def _enrutar(self, texto: str, max_pasos: int | None, requeridos: set[str] | None, etiqueta: str) -> str:
        if max_pasos is None:
            self.indicadas = []
        if max_pasos is None and (como := grande.modo(texto, self._repo_grande(), self.h.dir_agente,
                                                      self.h.archivar_plan_de_partes, self.h.avisar_cb)):
            return grande.ejecutar(self, texto, como)
        respuesta = self._tarea(texto, max_pasos, requeridos, etiqueta)
        if max_pasos is None and grande.INCOMPLETA.match(respuesta):
            self.h.tarea_interrumpida()
        return respuesta

    def _tarea(self, texto: str, max_pasos: int | None, requeridos: set[str] | None, etiqueta: str) -> str:
        m = self._preparar(texto, max_pasos, requeridos, etiqueta)
        limite = max_pasos or self.cfg["max_pasos"]
        paso, avance, sin_sitio = 0, self._avance(), 0
        while paso < limite:
            paso += 1
            self.pasos_totales += 1
            self.h.paso = self.pasos_totales  # contador global: válido entre tareas sucesivas
            self._leer_indicaciones(max_pasos)
            if self.ctx.hace_falta():
                self._compactar()
            try:
                r, llamadas, contenido = self._pedir_al_modelo(m)
            except cliente.ErrorLLM as e:
                self._limpiar_linea()
                if "context" in str(e).lower() and len(self.ctx.mensajes) > 3:
                    self._compactar(forzar=True)
                    continue
                # Basalt se quedó sin memoria de video para que la conversación creciera y la conserva: más corta cabe.
                # Antes acababa ahí la misión (12-27, a los 70 pasos).
                lleno = "kv pool had no room" in str(e).lower()
                if lleno and sin_sitio < 2:
                    sin_sitio += 1
                    self._salida("aviso", "(la tarjeta de video se quedó sin memoria: acorto la conversación y sigo)")
                    if len(self.ctx.mensajes) > 3:
                        self._compactar(forzar=True)
                    continue
                pista = ("\nLa tarjeta de video no tiene memoria libre: cierra otros programas que la usen y escribe "
                         "«continúa».") if lleno else ""
                msg = (self._peligro_borrados() + self._datos_perdidos() if m.actuo else "") + f"Error del modelo: {e}" + pista + self._que_quedo(m, paso)
                self._salida("aviso", msg, "rojo")
                return msg
            sin_sitio = 0

            if not llamadas:
                acaba = acaba_en_llamada(r["content"])
                if acaba:  # sin lo ilegible; también fuera de <tool_call>
                    contenido = sin_llamadas(r["content"])
                ilegible = "<tool_call>" in r["content"] and not contenido or (  # con una pregunta delante, contesta
                    acaba and not contenido.endswith("?"))  # el usuario
                respuesta = self._sin_llamadas(contenido, r["finish_reason"], m, ilegible)
                if respuesta is None or self._hay_indicaciones():  # escribió mientras tanto: se sigue
                    continue
                return respuesta

            m.empujones, m.actuo = 0, True
            self.ctx.asistente(contenido, llamadas)
            if contenido:
                self._salida("nota", f"· {contenido[:300]}", "gris")
            hubo_error = False
            rotas = 0 if r["tool_calls"] else llamadas_rotas(r["content"])
            m.perdidas = m.perdidas + 1 if rotas else 0
            if rotas:
                self._salida("nota", f"· {rotas} llamada(s) del modelo no se pudieron leer y no se ejecutaron.", "amarillo")
            for i, c in enumerate(llamadas):
                if rotas and c["name"] == "terminar":  # daba por hecho algo que no se ejecutó
                    self.ctx.herramienta(c["id"], "No terminé: otra llamada de tu respuesta no se pudo leer.")
                    fin, error = None, True
                    if m.perdidas > 2:
                        fin = self._detener("el modelo quiso terminar con una llamada que no se puede leer y no la "
                                            "corrigió. Escribe 'continúa' o prueba con otro modelo.", m.actuo)
                else:
                    fin, error = self._atender(c, r["finish_reason"], paso, m)
                if fin is not None:
                    for sobrante in llamadas[i + 1:]:  # toda llamada del historial necesita su resultado
                        self.ctx.herramienta(sobrante["id"], "No se ejecutó: la tarea terminó antes.")
                    return fin
                hubo_error |= error
            if rotas:
                self.ctx.mensajes[-1]["content"] += (
                    f"\n[AVISO: {rotas} llamada(s) de tu respuesta NO se ejecutó: el JSON está mal escrito o esa "
                    "herramienta no existe. Repítela bien escrita.]")
            if hubo_error and m.modo == "auto":
                m.razonar = True  # pensar solo cuando hace falta (ahorra tokens)
            tope = self.cfg["max_pasos_autonomo"]
            if paso == limite < tope and self.autonomo and max_pasos is None and self._avance() != avance:
                limite, avance = min(limite + self.cfg["max_pasos"], tope), self._avance()
                self._salida("aviso", f"Llevo {paso} pasos y hay avance: sigo hasta {limite} como mucho.")
        rescate = self._rescatar()  # antes del aviso: puede devolver otra versión del código
        msg = (self._peligro_borrados() + self._datos_perdidos() + f"Se alcanzó el máximo de {limite} pasos. Escribe 'continúa' para seguir."
               + rescate)
        self._salida("aviso", msg)
        return msg

    def _avance(self) -> tuple[int, int]:
        """(último paso que escribió un archivo, pasos del plan hechos): si cambia en un tramo, la tarea avanza."""
        return self.h.paso_escritura, self.h.plan_texto().count("- [x]")

    def _hay_indicaciones(self) -> bool:
        return self.indicaciones is not None and not self.indicaciones.empty()

    def _leer_indicaciones(self, max_pasos: int | None) -> None:
        """Lo que el usuario escribió mientras trabajaba entra antes del siguiente paso, como parte del encargo."""
        while self._hay_indicaciones():
            texto = self.indicaciones.get()
            self.indicadas.append(texto)
            self.h.vigia.oir(texto)
            self.ctx.mensajes.append({"role": "user", "content": INDICACION + texto})
            self.ctx.anadidos.append(texto)
            if max_pasos is None and en_curso.seguimiento(self.ctx.tarea) != "":
                en_curso.guardar(self.h.dir_agente, self.ctx.tarea, self.ctx.anadidos, self.requeridos,
                                 self.ctx.lecciones)
            self._salida("nota", f"· Leí lo que escribiste: {texto[:200]}", "gris")
            self._log(f"USUARIO (durante la tarea): {texto}")
            if self.al_indicar:
                self.al_indicar()

    def _poner_base(self, texto: str) -> str:
        """Un sistema de negocio en una carpeta sin código parte de la base probada, no de cero."""
        if not base_negocio.corresponde(texto, self.h.raiz):
            return ""
        try:
            creados = base_negocio.copiar(self.h.raiz)
        except OSError as e:
            self._salida("aviso", f"No pude copiar la base de negocio: {e}")
            return ""
        if not creados:  # instalación sin la base: se sigue como antes
            return ""
        for p in creados:  # antes de nueva_tarea: cuentan como de Aura y borrarlos pide permiso
            self.h.autoria.anotar(p)
        self._salida("aviso", f"La carpeta no tenía código: puse una base de negocio ya probada ({len(creados)} "
                              "archivos) para partir de ella.")
        return base_negocio.mensaje()

    def _preparar(self, texto: str, max_pasos: int | None, requeridos: set[str] | None, etiqueta: str) -> _Marcha:
        """Deja el contexto y las herramientas listos para una tarea nueva o para seguir la anterior."""
        anadido = en_curso.seguimiento(texto)
        sigue = anadido is not None
        conocida = bool(self.ctx.tarea) and en_curso.seguimiento(self.ctx.tarea) != ""
        previa = en_curso.cargar(self.h.dir_agente) if sigue and not conocida and max_pasos is None else None
        if previa:  # proceso nuevo o «nueva conversación»: lo pedido se recupera
            self.ctx.tarea, self.ctx.anadidos = previa["tarea"], previa["anadidos"]
            self.ctx.lecciones, self.requeridos = previa["lecciones"], previa["requeridos"]
        retoma = self.ctx.peticion(8000) if previa else ""
        nueva = not (sigue and (conocida or previa))
        self.ctx.usuario(texto, nueva)
        # El perfil va en el mensaje, no en `texto`: resumen.md, registro.log y en_curso.json viven en el proyecto.
        self.ctx.perfil = self.perfil
        if self.perfil and not any(self.perfil in (x.get("content") or "") for x in self.ctx.mensajes):
            self.ctx.mensajes[-1]["content"] += self.perfil
        if anadido and not nueva and anadido not in self.ctx.anadidos:
            self.ctx.anadidos.append(anadido)
        if self.con_mapa and max_pasos is None:
            self.ctx.mensajes[-1]["content"] += AVISO_MAPA
        if max_pasos is not None and self.indicadas:
            self.ctx.mensajes[-1]["content"] += "".join(f"\n\n{INDICACION}{t}" for t in self.indicadas)
        self._log(etiqueta or f"USUARIO: {texto}")
        self._recargar_mcp()
        if self.h.mcp.aviso:  # mcp.json mal escrito: sin esto el usuario no sabría por qué faltan sus herramientas
            self._salida("aviso", self.h.mcp.aviso, "amarillo")
            self.h.mcp.aviso = ""
        if len(self.mcp_ofrecidos) < len(self.h.mcp.nombres):
            self._ofrecer_mcp(texto)
        nuevos = archivos_pedidos(texto)
        # Las lecciones que tocan van con la tarea, no en el prompt de sistema: así este no cambia entre tareas
        # (su prefijo sigue en la caché del servidor) y no ocupan sitio las que no tienen que ver.
        if not sigue:
            self.ctx.lecciones = lecciones.para_tarea(texto, self.h.raiz)
            if max_pasos is None and self.cfg.get("base_negocio", True):  # con las lecciones: sobrevive al resumen
                self.ctx.lecciones += self._poner_base(texto)
            self.ctx.lecciones += caja.aviso_de_tarea(texto)
            self.ctx.mensajes[-1]["content"] += self.ctx.lecciones
        if requeridos is not None:
            self.requeridos = set(requeridos)
        elif sigue:
            self.requeridos |= nuevos  # 'continúa' conserva los de la tarea en curso
        else:
            self.requeridos = nuevos
            self._entorno_avisado = self._sin_probar_avisado = self._respuesta_avisada = False
            self._firmes_avisados = set()
        if max_pasos is None and en_curso.seguimiento(self.ctx.tarea) != "":
            en_curso.guardar(self.h.dir_agente, self.ctx.tarea, self.ctx.anadidos, self.requeridos, self.ctx.lecciones)
        por_aprobar = self.revisar_plan and max_pasos is None and self.responder is not None and not sigue
        self.h.nueva_tarea(self.pasos_totales + 1, texto if max_pasos is None and not sigue else "")
        if max_pasos is None:
            self.h.vigia.oir("\n".join([self.ctx.tarea, *self.ctx.anadidos]))
        if previa:
            self.ctx.mensajes[-1]["content"] += self.ctx.lecciones + RETOMA.format(
                tarea=retoma, plan=self.h.plan_texto() or "(sin plan)")
            inicio = " ".join(previa["tarea"].split())
            self._salida("aviso", f"Retomo la tarea que pediste antes: {inicio[:150]}{'…' if len(inicio) > 150 else ''}")
        self.inicio_tarea, self.revisiones, self.sin_revisor = self.pasos_totales + 1, 0, False
        if not sigue:
            self.inicio_encargo = self.inicio_tarea
        metricas.anotar(self.h.dir_agente, tipo="tarea", paso=self.pasos_totales + 1,  # sin esto no se sabía el modelo
                        modelo=getattr(self.llm, "modelo", None), ventana=getattr(self.llm, "contexto", None))
        modo = self.cfg["razonamiento"]
        encargo = not sigue and len(texto.strip()) >= 150 and not texto.rstrip().endswith("?")
        return _Marcha(modo=modo, razonar=modo in ("on", "auto"), por_aprobar=por_aprobar,  # planificar con razonamiento
                       encargo=encargo, orden=not texto.rstrip().endswith("?"))

    def _pedir_al_modelo(self, m: _Marcha) -> tuple[dict, list, str]:
        """Un turno del modelo: su respuesta, las llamadas que pide (también si las escribió como texto) y lo que dijo."""
        enviados = list(self.ctx.mensajes)
        t_modelo = time.time()
        r = self.llm.chat(enviados, self.esquemas, self.ctx.max_salida(), m.razonar, self._progreso)
        self._limpiar_linea()
        self.ctx.calibrar((r["usage"] or {}).get("prompt_tokens", 0), enviados)
        self._nativas = self._nativas or bool(r["tool_calls"])  # desde entonces, un bloque ```json es un ejemplo
        llamadas = r["tool_calls"] or llamadas_en_texto(r["content"], genericos=not self._nativas)
        contenido = (sin_llamadas(r["content"]) if llamadas and not r["tool_calls"]
                     else quitar_marcas(r["content"], SOLO_TOOL_CALL).strip())
        uso = r["usage"] or {}
        metricas.anotar(self.h.dir_agente, tipo="turno", paso=self.pasos_totales,
                        modelo_s=round(time.time() - t_modelo, 2), espera_s=r.get("espera") and round(r["espera"], 2),
                        tokens_entrada=uso.get("prompt_tokens"), tokens_salida=uso.get("completion_tokens"),
                        razonamiento_car=len(r.get("reasoning") or ""), nota_car=len(contenido),
                        args_car=sum(len(c.get("arguments") or "") for c in llamadas), llamadas=len(llamadas),
                        fin=r["finish_reason"], timings=r.get("timings") or None)
        m.razonar = m.modo == "on"
        return r, llamadas, contenido

    def _sin_llamadas(self, contenido: str, fin: str, m: _Marcha, ilegible: bool = False) -> str | None:
        """El modelo respondió sin pedir nada: la respuesta final, o None si hay que empujarlo a seguir."""
        self.ctx.asistente(contenido, [])
        if fin == "length":
            self.ctx.mensajes.append({"role": "user", "content": (
                "Tu respuesta se cortó por longitud. Divide el trabajo: archivos más pequeños (módulos) "
                "y una llamada a escribir por archivo.")})
            return None
        if ilegible:  # una llamada que no se puede leer: sin esto la tarea acababa como si no hubiera pedido nada
            if contenido:
                self._salida("nota", f"· {contenido[:300]}", "gris")
            m.ilegibles += 1
            if m.ilegibles <= 2:
                self.ctx.mensajes.append({"role": "user", "content": (
                    "No pude leer tu llamada: el JSON está mal escrito (revisa las comillas y las barras dentro de los "
                    "textos) o esa herramienta no existe. Repítela. Si no querías usar ninguna herramienta, responde "
                    "sin esa etiqueta.")})
                return None
            return self._detener("el modelo pidió una herramienta con una llamada que no se puede leer y no la corrigió. "
                                 "Escribe 'continúa' o prueba con otro modelo.", m.actuo)
        pendiente = "- [ ]" in self.h.plan_texto()
        pregunta = contenido.rstrip().endswith("?")
        # m4221: cuentan las líneas dentro de los bloques; un resumen largo con órdenes cortas se perdía
        codigo = sum(b.count("\n") for b in contenido.split("```")[1::2])
        if contenido.count("```") >= 2 and codigo > 25 and m.empujones < 2:
            m.empujones += 1  # conducta: pegar código en el chat en vez de escribir archivos
            self.ctx.mensajes.append({"role": "user", "content": (
                "No pegues código en el chat: guárdalo con escribir (un archivo por llamada) y sigue el método.")})
            return None
        if pendiente and not pregunta and m.empujones < 2:
            m.empujones += 1
            self.ctx.mensajes.append({"role": "user", "content": (
                "Continúa con el plan usando las herramientas (no describas, actúa). "
                f"Pasos:\n{self.h.plan_texto()}")})
            return None
        caps = (getattr(self.llm, "info", None) or {}).get("capabilities") or {}
        if m.encargo and not m.actuo and not pregunta and caps.get("trained_for_tool_use") is not False and m.empujones < 1:
            m.empujones += 1  # m4182: Gemma contestó al primer turno con el plan escrito en el chat y la tarea acabó sin tocar nada
            self.ctx.mensajes.append({"role": "user", "content": (
                "Aún no has hecho nada en el proyecto: no describas el plan en el chat. Empieza ya con las herramientas: abre "
                "la guía con guia, crea el plan con plan(...) y escribe los archivos con escribir. Si el encargo no necesita "
                "tocar el proyecto (solo es una pregunta), responde en una frase.")})
            return None
        if m.orden and not pregunta and m.empujones < 1 and hay_bloques(contenido):
            m.empujones += 1  # un cerebro que escribe sus llamadas con texto detrás no se queda parado
            self.ctx.mensajes.append({"role": "user", "content": (
                "No ejecuté el bloque ``` de tu respuesta (lo tomé como un ejemplo). Si querías usar la herramienta, "
                "llámala ahora sin escribir nada más. Si era solo un ejemplo, repite tu respuesta sin él.")})
            return None
        # Acabar con texto se saltaba la puerta de terminar: con otro modelo, una misión dijo «He completado todas las
        # fases» con un paso del plan sin hacer, sin verificar ni revisar. Con el plan a medias y archivos cambiados en
        # la tarea, pasa la misma puerta (un arreglo pequeño que acaba con texto y sin plan pendiente, no).
        if not pregunta and not m.pedido_sin_crear and (falta := self._sin_crear()):
            m.pedido_sin_crear = True
            self.ctx.mensajes.append({"role": "user", "content": (
                f"{falta}Créalo con escribir antes de acabar; si no se puede, di por qué.")})
            return None
        if pendiente and not pregunta and self.h.paso_escritura >= self.inicio_tarea and \
                (motivo := self._puede_terminar(m.rechazos_fin, self.pasos_totales, contenido)):
            m.rechazos_fin += 1
            self.ctx.mensajes.append({"role": "user", "content": f"{motivo}\nCuando esté, llama a terminar."})
            return None
        if m.encargo and not m.actuo and caps.get("trained_for_tool_use") is False:
            contenido = (f"[AVISO: el modelo {self.llm.modelo} no está entrenado para usar herramientas y no ha hecho "
                         "nada en el proyecto. Elige uno con «tool use», como qwen3.6-35b-a3b.]\n" + contenido)
        if not pregunta:
            contenido = self._sin_crear() + contenido
        if m.actuo:  # m4222: sin pasar por terminar, el usuario tampoco sabía que el código aún borraba fuera
            contenido = self._peligro_borrados() + self._datos_perdidos() + contenido
        contenido += self._nota_sin_revisor()
        self._decir(contenido)
        self._log(f"AGENTE: {contenido}")
        return contenido

    def _atender(self, c: dict, fin: str, paso: int, m: _Marcha) -> tuple[str | None, bool]:
        """Una llamada del modelo: (respuesta final si con ella acaba la tarea, si el resultado es un error)."""
        t_llamada = time.time()
        try:
            args = coaccionar(c["name"], argumentos(c["arguments"]))
        except ValueError as e:
            if fin == "length":  # se acabó el máximo de una respuesta en mitad de la llamada
                resultado = (f"Tu llamada a {c['name']} se CORTÓ: superó el máximo de una respuesta. No la repitas "
                             "igual. Escribe el archivo en partes: la primera con escribir y el resto con "
                             "escribir(ruta, contenido, anadir=true), cada parte de unas 150 líneas como mucho; "
                             "o divídelo en archivos más pequeños (p. ej. css/base.css, css/productos.css).")
            else:
                resultado = f"Argumentos JSON inválidos ({e}). Repite la llamada con JSON válido."
            self.ctx.herramienta(c["id"], resultado)
            self._mostrar(paso, c["name"], {}, resultado)
            self._medir(c, {}, t_llamada, resultado)
            m.ilegibles += 1
            if m.ilegibles >= 5:  # un cerebro que insiste no gasta los 200 pasos
                return self._detener("el modelo pidió 5 veces seguidas una herramienta con argumentos que no se pueden "
                                     "leer.", True), False
            return None, True
        m.ilegibles = 0

        if c["name"] in self.h.mcp.propias:  # lo mismo que mcp_usar: permiso, «datos externos», plan por aprobar
            servidor, herramienta = self.h.mcp.propias[c["name"]]
            c, args = {**c, "name": "mcp_usar"}, {"servidor": servidor, "herramienta": herramienta, "argumentos": args}
        clave = c["name"] + json.dumps(args, sort_keys=True, ensure_ascii=False)
        if c["name"] in DEPENDEN_DEL_ESTADO:  # tras modificar archivos, repetir la prueba es progreso
            clave += f"|{self.h.paso_escritura}"
            if c["name"] not in CAMBIAN_ARCHIVOS:  # y verificar tras un comando nuevo (no el mismo repetido)
                clave += f"|{m.cambios}"
        m.repeticiones[clave] = m.repeticiones.get(clave, 0) + 1

        if c["name"] == "terminar":
            motivo = "" if self._hay_indicaciones() else self._puede_terminar(
                m.rechazos_fin, paso, str(args.get("resumen", "")))
            if not motivo and not self._hay_indicaciones():  # pudo escribir durante la revisión
                return self._cerrar_tarea(c, args, paso, t_llamada), False
            if motivo:
                m.rechazos_fin += 1
            resultado = motivo or "No terminé: el usuario acaba de escribirte. Léelo, atiéndelo y después termina."
        elif m.por_aprobar and c["name"] in CAMBIAN_ARCHIVOS:
            resultado = ("RECHAZADO: el usuario quiere revisar el plan antes de que cambies nada. Lee lo que "
                         "necesites, crea el plan con plan(...) y espera su respuesta.")
        else:
            self.esperar_mapa()
            resultado = despachar(self.h, c["name"], args)
            resultado += aviso_herramienta(resultado)
            self._anotar_escrito(c["name"], args, resultado, m)
            resultado += self._avisos_de_conducta(c["name"], args, clave, m)
            if m.repeticiones[clave] >= 5:
                self.ctx.herramienta(c["id"], resultado)
                rescate = self._rescatar()
                msg = (self._peligro_borrados() + self._datos_perdidos() + f"Detenido: el modelo repitió '{c['name']}' 5 veces sin avanzar."
                       + self._que_quedo(m, paso) + rescate)
                self._salida("aviso", msg, "rojo")
                return msg, False
            resultado += self._avisos_de_ejecucion(c["name"], args, resultado, m)
            if c["name"] == "plan" and m.por_aprobar and resultado.startswith("Plan guardado"):
                m.por_aprobar, resultado = self._aprobar_plan(resultado)
            siguiente = next((l[6:] for l in self.h.plan_texto().splitlines() if l.startswith("- [ ]")), "")
            if siguiente and c["name"] not in ("plan", "paso_hecho"):
                resultado += f"\n[Plan, paso pendiente: {siguiente}]"
        self._mostrar(paso, c["name"], args, resultado)
        self._log(f"{c['name']} {json.dumps(args, ensure_ascii=False)[:300]} -> {resultado[:300]}")
        self._medir(c, args, t_llamada, resultado)
        self.ctx.herramienta(c["id"], resultado)
        return None, bool(re.match(ES_ERROR, resultado))

    def _detener(self, motivo: str, actuo: bool) -> str:
        """Parada antes de tiempo. Empieza por «Detenido» para que la tarea cuente como sin terminar (grande.INCOMPLETA)."""
        rescate = self._rescatar() if actuo else ""
        msg = (self._peligro_borrados() + self._datos_perdidos() if actuo else "") + f"Detenido: {motivo}{rescate}"
        self._salida("aviso", msg, "rojo")
        return msg

    def _peligro_borrados(self) -> str:
        """Lo primero que lee el usuario si el código entregado aún borra fuera del proyecto: su test.bat y su programa
        usan su %TEMP% de verdad (la carpeta temporal propia solo protege los comandos del agente)."""
        hallados = borrados_fuera(self.h.raiz)
        if not hallados:
            return ""
        return ("[PELIGRO: el código aún borra fuera del proyecto, sin papelera. No abras los tests ni el programa hasta "
                "corregirlo:\n" + "\n".join(f"- {h}" for h in hallados[:5]) + "]\n")

    def _cerrar_tarea(self, c: dict, args: dict, paso: int, t_llamada: float) -> str:
        """terminar aceptado: guarda y dice el resumen."""
        resumen = str(args.get("resumen", "")).strip()
        if self.h.verificacion["errores"] > 0:  # salió por la válvula anti-bucle con errores
            resumen = ("[AVISO: la tarea termina SIN resolver todos los errores de verificación."
                       f"{self._rescatar()}]\n" + resumen)
        # La puerta deja pasar al cuarto rechazo: el cierre no puede callar que falta lo pedido
        estado = self._estado_del_cierre(resumen)
        if estado.startswith(CON_PENDIENTES):
            resumen = desmentir_listo(resumen)
        resumen = self._peligro_borrados() + self._sin_crear() + estado + self._cambios() + self._sin_permiso() + resumen + self._nota_sin_revisor()
        self.ctx.herramienta(c["id"], "Tarea terminada.")
        self._mostrar(paso, "terminar", {}, "Tarea terminada")
        self._medir(c, args, t_llamada, "Tarea terminada.")
        self._guardar_resumen(resumen)
        self._decir(resumen)
        self._log(f"FIN: {resumen}")
        return resumen

    def _sin_permiso(self) -> str:
        """Lo que el usuario no dejó borrar sigue en el disco: el resumen no puede dar a entender que se limpió."""
        if not self.h.negados:
            return ""
        raiz = os.path.normcase(str(self.h.raiz))
        nombres = sorted(n[len(raiz):].lstrip("\\/").replace("\\", "/") if n.startswith(raiz) else n for n in self.h.negados)
        return ("[SIN PERMISO PARA BORRAR, siguen en el disco: " + ", ".join(nombres[:8])
                + (f" y {len(nombres) - 8} más" if len(nombres) > 8 else "") + "]\n")

    def _cambios(self) -> str:
        """Lo que cambió en el proyecto, medido contra la foto del inicio: el resumen del modelo no cuenta carpetas ni sueltos."""
        previos = self.h.previos
        previos.cargar()
        try:
            cambios = bloque_de_cambios(cambios_de_tarea(previos, IGNORAR))
        except OSError:
            cambios = ""
        return cambios + self._datos()

    def _datos_perdidos(self) -> str:
        """Si la tarea se corta: lo que falta o se borró de la base, sin el recuento de lo demás."""
        previos = self.h.previos
        previos.cargar()
        perdidas = previos.perdidas(filas_cambiadas(self.h.raiz, previos.filas))
        quitadas = self.h.pruebas_quitadas()
        ojo = f"[OJO: pruebas que fallaban y ya no existen: {', '.join(quitadas[:4])}.]\n" if quitadas else ""
        if flojas := self.h.pruebas_aflojadas():
            ojo += f"[OJO: pruebas que fallaban y se aflojaron: {'; '.join(flojas[:4])}.]\n"
        return self.h.vigia.para_el_cierre(perdidas) + bloque_de_datos({}, perdidas, previos.copias) + ojo

    def _datos(self) -> str:
        """Las filas que la tarea dejó en la base real del proyecto."""
        previos = self.h.previos
        previos.cargar()
        antes = previos.filas
        cambios = filas_cambiadas(self.h.raiz, antes)
        perdidas = previos.perdidas(cambios)
        return self.h.vigia.para_el_cierre(perdidas) + bloque_de_datos(cambios, perdidas, previos.copias) + bloque_de_pruebas(self.h.raiz, set(antes) - set(cambios))

    def _hechos_de_pruebas(self) -> dict | None:
        """Lo que midió la última verificación sobre las pruebas; None si no hay verificación al día de este código."""
        v = self.h.verificacion
        if v["paso"] < self.h.paso_escritura or v["paso"] < self.inicio_tarea:
            return None
        return v.get("hechos", {}).get("pruebas") or {}

    def _vaciadas(self) -> list[str]:
        """Las pruebas que se saltan siempre, de los archivos que tocó esta tarea (las que ya estaban así no son suyas)."""
        def tocada(prueba: str) -> bool:
            try:
                return (self.h.raiz / prueba.split("::")[0]).stat().st_mtime > self.h.previos.desde
            except OSError:
                return False
        return [p for p in (self._hechos_de_pruebas() or {}).get("vaciadas", []) if tocada(p)]

    def _sin_probar(self, clave: str = "sin_probar") -> list[str]:
        """Una lista de hechos de la última verificación, si está al día: lo que no pudo probar (la venta, un rol, lo de dentro
        de la web) o, con clave «firmes», lo que vio fallar al usar el programa."""
        v = self.h.verificacion
        if v["paso"] < self.h.paso_escritura or v["paso"] < self.inicio_tarea:
            return []
        return v.get("hechos", {}).get(clave) or []

    def _respuesta_miente(self, resumen: str) -> list[str]:
        """Lo que el resumen dice del programa (datos, puerto, dónde está la clave) y no es verdad."""
        return respuesta_miente(self.h.raiz, resumen, claves_del_proyecto(self.h.raiz, sin_tests=True, con_env=True))

    def _resumen_sin_respaldo(self, resumen: str) -> list[str]:
        """Contraseñas e interfaz que el resumen da por buenas. La puerta de terminar las rechaza, pero a la válvula se llega
        sin pasar por ella (m4336: se agotaron los rechazos y estas dos no se miraron), así que también van en el estado."""
        malas, solo_tests, _ = claves_sin_respaldo(self.h.raiz, resumen)
        dichos = []
        if claves := malas + solo_tests:
            dichos.append(f"la contraseña {', '.join(f'«{c}»' for c in claves)} que da el resumen no la crea el programa: con "
                          "ella puede que no puedas entrar")
        if interfaz_sin_ver(self.h.raiz, resumen, getattr(self.h, "vistas", [])):
            dichos.append("el resumen da la interfaz por verificada, pero no se vio ninguna pantalla de dentro (tras entrar)")
        return dichos

    def _estado_del_cierre(self, resumen: str) -> str:
        """Delante del resumen del modelo: lo que el motor midió y sigue sin resolver (o que todo lo medido está bien).
        El modelo cuenta; el motor comprueba (cierre_honesto.py)."""
        pendientes, bien = [], []
        faltan = [f for f in sorted(self.requeridos) if not self._existe(f)]
        if faltan:
            pendientes.append(f"no existe lo que pidió el usuario: {', '.join(faltan)}")
        if (plan := [l[6:] for l in self.h.plan_texto().splitlines() if l.startswith("- [ ]")]):
            pendientes.append(f"{len(plan)} paso(s) del plan sin hacer: " + "; ".join(p[:80] for p in plan[:3]))
        previos = self.h.previos
        # El criterio del vigía de datos: «arregla que al borrar un cliente falla» no pide quitar nada.
        pidio_borrar = self.h.vigia.permitido or pide_borrar(
            "\n".join([self.ctx.tarea or "", *self.ctx.anadidos]), [t for f in previos.filas.values() for t in f])
        if not pidio_borrar and (falta := previos.perdidas(filas_cambiadas(self.h.raiz, previos.filas))):
            pendientes.append(f"faltan datos que estaban en la base al empezar: {lista_de_perdidas(falta)}")
        if quitadas := self.h.pruebas_quitadas():
            pendientes.append("pruebas que fallaban y ya no existen (quitadas o renombradas), así que lo que comprobaban "
                              "puede seguir roto: " + ", ".join(quitadas[:4]))
        if flojas := self.h.pruebas_aflojadas():
            pendientes.append("pruebas que fallaban y ahora exigen menos, así que lo que comprobaban puede seguir roto: "
                              + "; ".join(flojas[:4]))
        if self.h.paso_escritura >= self.inicio_tarea and self._mtime_codigo() > 0:
            v = self.h.verificacion
            if v["paso"] < self.h.paso_escritura or v["paso"] < self.inicio_tarea:
                pendientes.append("se cambió código después de la última verificación: el estado final no se comprobó")
            elif v["errores"] > 0:
                pendientes.append(f"verificar deja {v['errores']} error(es) sin resolver: " + " | ".join(pendientes_de_verificar(v["informe"])))
            else:
                bien.append("verificar sin errores")
            pendientes += self._sin_probar("firmes")[:3]  # aunque el revisor lo diera por bueno
            sin = self._sin_probar()[:4] + self._sin_probar("sin_probar_servidor")[:2]  # lo del servidor se dice, no se rechaza
            pendientes += [f"el motor no pudo probar {x}" for x in sin]
            pruebas = self._hechos_de_pruebas()
            if pruebas:
                if pruebas.get("fallan"):
                    pendientes.append(f"pruebas: {pruebas['fallan']} fallan y {pruebas.get('pasan', 0)} pasan")
                elif pruebas.get("corridas") and pruebas.get("pasan") and not pruebas.get("ajenas"):
                    con = f" con {c}" if (c := self.h.entorno_usado()) else ""
                    saltan = f" ({s} saltadas, sin comprobar)" if (s := pruebas.get("saltadas")) else ""
                    bien.append((f"{pruebas['pasan']} pruebas pasan{con}" if pruebas["pasan"] != 1 else f"1 prueba pasa{con}") + saltan)
                if (vacias := self._vaciadas()):
                    pendientes.append(f"{len(vacias)} prueba(s) se saltan siempre y no comprueban nada: " + ", ".join(vacias[:4]))
                for rel in pruebas.get("sin_recoger", [])[:3]:
                    pendientes.append(f"{rel} tiene pruebas que nadie ejecuta (nombre no recogido por pytest)")
            previa = self._revision_previa()
            if previa and not previa["aprobado"]:
                pendientes.append("la última revisión independiente pidió cambios y no quedó aprobada")
            pendientes += [f"el resumen no coincide con lo medido: {c}" for c in contradicciones_de_pruebas(resumen, pruebas)]
            pendientes += self._respuesta_miente(resumen)
            pendientes += self._resumen_sin_respaldo(resumen)
        for que, (paso_visto, dicho) in list(getattr(self.h, "vistas_mal", {}).items())[:3]:
            if paso_visto < self.inicio_tarea:
                continue
            despues = " (se cambió código después y no se volvió a mirar)" if self.h.paso_escritura > paso_visto else ""
            pendientes.append(f"la última captura de {que} (ver_pantalla) marcó PROBLEMAS{despues}: {dicho}")
        pendientes += self.h.pendientes_python(con_pruebas=bool((self._hechos_de_pruebas() or {}).get("corridas")))
        return bloque_de_estado(pendientes, bien)

    def _anotar_escrito(self, nombre: str, args: dict, resultado: str, m: _Marcha) -> None:
        ruta = str(args.get("ruta") or args.get("nombre") or "")
        if nombre in ("escribir", "editar", "crear_bat") and ruta and not re.match(ES_ERROR, resultado) and ruta not in m.escritos:
            m.escritos.append(ruta)

    def _que_quedo(self, m: _Marcha, paso: int) -> str:
        """Si la tarea se corta a medias (el modelo cae, se repite), lo que ya está hecho: sin esto el usuario solo lee el error
        y no sabe si hay algo que aprovechar ni cómo seguir."""
        if not m.actuo:
            return ""
        plan = [l for l in self.h.plan_texto().splitlines() if l.startswith("- [")]
        hechos = sum(1 for l in plan if l.startswith("- [x]"))
        partes = [f"{paso - 1} pasos"]
        if m.escritos:
            partes.append("archivos escritos: " + ", ".join(m.escritos[:8]) + (f" y {len(m.escritos) - 8} más" if len(m.escritos) > 8 else ""))
        else:
            partes.append("sin archivos escritos")
        if plan:
            partes.append(f"plan {hechos}/{len(plan)}")
        return f"\nAntes de parar quedó hecho: {'; '.join(partes)}. Escribe «continúa» para seguir desde ahí."

    def _sin_crear(self) -> str:
        """Aviso si la tarea se cierra sin un archivo que se mandó crear (en una parte lo mira el modo grande)."""
        if self.requisitos_parte or not self.requeridos:
            return ""
        faltan = sorted(f for f in self.requeridos & archivos_por_crear(self.ctx.peticion(100_000)) if not self._existe(f))
        return f"[AVISO: la tarea termina SIN crear {', '.join(faltan)}, que pediste.]\n" if faltan else ""

    def _nota_sin_revisor(self) -> str:
        return "\n(Sin revisión independiente: el revisor no respondió.)" if self.sin_revisor else ""

    def _avisos_de_conducta(self, nombre: str, args: dict, clave: str, m: _Marcha) -> str:
        """Avisos al modelo cuando repite lo mismo sin avanzar."""
        aviso = ""
        if nombre == "leer":
            vez = (str(args.get("ruta")), self.h.paso_escritura)
            m.lecturas[vez] = m.lecturas.get(vez, 0) + 1
            if m.lecturas[vez] >= 5:
                aviso += (f"\n[AVISO: es la {m.lecturas[vez]}ª vez que lees {vez[0]} sin cambiar nada: el texto no va a "
                          "cambiar. Decide ya: corrige con editar o ejecuta algo que aporte datos nuevos.]")
        if nombre in CAMBIAN_ARCHIVOS and m.repeticiones[clave] == 1:
            m.cambios += 1
        if m.repeticiones[clave] >= 3:
            if self._es_revision():  # m4299: una inspección repetía la misma búsqueda tras compactar y se paraba sin respuesta
                aviso += (f"\n[AVISO: es la {m.repeticiones[clave]}ª vez que haces exactamente esta llamada y el resultado "
                          "no cambia. Ya tienes esos datos: con lo que has leído, llama a terminar con la respuesta "
                          "completa (cada punto por su número, con archivo y línea).]")
            else:
                aviso += (f"\n[AVISO: es la {m.repeticiones[clave]}ª vez que haces exactamente esta llamada. "
                          "Cambia de estrategia: lee el error, investiga con web_buscar o pregunta al usuario.]")
        return aviso

    def _es_revision(self) -> bool:
        """La orden enumera puntos y no se ha escrito ningún archivo: la tarea es contestar, no construir."""
        return self.h.paso_escritura < self.inicio_tarea and puntos_pedidos(self.ctx.peticion(100_000)) >= 2

    def _avisos_de_ejecucion(self, nombre: str, args: dict, resultado: str, m: _Marcha) -> str:
        """Avisos al modelo cuando un comando falla seguido o el plan olvida lo que pidió el usuario."""
        aviso = ""
        if nombre == "ejecutar":
            cmd = str(args.get("comando", ""))
            m.fallos[cmd] = m.fallos.get(cmd, 0) + 1 if re.match(r"(exit=[1-9-]|TIMEOUT)", resultado) else 0
            if m.fallos[cmd] in (3, 6):
                aviso += ("\n[ATASCO: este comando falla por " + str(m.fallos[cmd]) + "ª vez seguida. No reescribas "
                          "a ciegas: lee el error y el código implicado (leer), escribe en una frase la causa raíz "
                          "y corrige solo eso con editar. Si no la encuentras, usa web_buscar con el error.]")
        if nombre == "plan" and (olvidados := [f for f in self.requeridos if f.lower() not in resultado.lower()]):
            aviso += f"\n[AVISO: el usuario pidió {', '.join(sorted(olvidados))} y el plan no lo incluye. Corrige el plan.]"
        if nombre in CAMBIAN_ARCHIVOS:  # m4334: reescribió las pruebas sin la que fallaba y nada lo dijo
            aviso += self.h.aviso_quitadas()
        # m4172: revisar() aprobaba y la tarea seguía sin llamar a terminar hasta el tope de pasos.
        if nombre == "revisar":
            m.desde_aprobado = 0 if aprobada(resultado) else -1
        elif m.desde_aprobado >= 0:
            m.desde_aprobado += 1
            if m.desde_aprobado >= 8:
                aviso += ("\n[AVISO: la revisión independiente ya aprobó el código. Si no falta nada del plan, "
                          "llama a terminar; si falta algo, complétalo y luego termina.]")
        return aviso

    def _revisar(self, requisitos: str = "", enfoque: str = "", pedido: str = "") -> tuple[str, bool]:
        self.revisiones += 1
        self._salida("nota", "(revisión independiente del código en curso...)", "gris")
        parte = self.requisitos_parte and self.requisitos_parte + "".join(  # ctx.peticion ya trae lo añadido
            f"\n\nDESPUÉS EL USUARIO AÑADIÓ: {t[:700]}" for t in self.indicadas[-3:])
        tarea = "\n\nEL USUARIO PIDE REVISAR: ".join(filter(None, (parte or self.ctx.peticion(), pedido)))
        # lo que escribe el agente (requisitos, enfoque) orienta la revisión; lo exigido es solo lo del usuario
        texto, ok = revisar(self.llm, self.h.raiz, tarea, self.h.verificacion["informe"],
                            "\n".join(filter(None, (requisitos, enfoque))), self.h.evidencia_texto(),
                            self.h.veto_borrado(self.autonomo))
        self.sin_revisor = texto == SIN_RESPUESTA
        if not self.sin_revisor:  # una respuesta vacía no queda anotada como revisión aprobada
            self.h.dir_agente.mkdir(exist_ok=True)
            self._revision_real = {"aprobado": ok, "fecha": time.time(), "texto": texto[:5000],
                                   "sello": en_curso.sello(self.h.dir_agente)}
            self._guardar_revision()
        self._log(f"REVISIÓN ({'aprobada' if ok else 'cambios'}): {texto[:1500]}")
        return texto, ok

    def _guardar_revision(self) -> None:
        """Si no se puede (una carpeta con ese nombre traída con el proyecto, o solo lectura), vale la de memoria."""
        try:
            self.h.dir_agente.mkdir(exist_ok=True)
            (self.h.dir_agente / "revision.json").write_text(json.dumps(self._revision_real, ensure_ascii=False),
                                                             encoding="utf-8")
        except OSError as e:
            if not self._sin_revision:  # al cerrar se olvida lo que pidió el revisor: se dice, una vez
                self._salida("aviso", f"No puedo escribir .agente/revision.json ({type(e).__name__}): sigo, pero la "
                             "revisión no se recordará al cerrar Aura.", "rojo")
            self._sin_revision = True
            return
        self._sin_revision = False

    def _puede_terminar(self, rechazos: int, paso: int, resumen: str = "") -> str:
        """Puerta de calidad: lo que un agente avanzado comprueba antes de decir 'hecho'."""
        if rechazos >= 4:
            # La válvula deja salir, pero no sin mirar (m4326: lo escrito tras el 4.º rechazo no lo verificó nadie).
            escrito = self.h.paso_escritura
            if escrito >= self.inicio_tarea and escrito > self.h.verificacion["paso"] and self._mtime_codigo() > 0:
                try:
                    informe = self.h.verificar_cmd()
                except Exception as e:
                    self._log(f"No se pudo verificar al cerrar: {type(e).__name__}: {e}")
                    return ""
                self._mostrar(paso, "verificar", {}, informe)
                if rechazos == 4 and self.h.verificacion["errores"] > 0:  # un aviso más, nunca un bucle
                    return ("RECHAZADO: lo que cambiaste después de la última verificación dejó errores. "
                            "Corrígelos:\n" + informe)
            return ""
        faltan = [f for f in sorted(self.requeridos) if not self._existe(f)]
        if faltan:
            return (f"RECHAZADO: el usuario pidió {', '.join(faltan)} y no existe en el proyecto. "
                    "Créalo con ese nombre exacto (crear_bat para .bat), pruébalo y vuelve a llamar a terminar.")
        escribio = self.h.paso_escritura >= self.inicio_tarea
        hay_codigo = self._mtime_codigo() > 0
        ultima = self.h.verificacion["paso"]
        if hay_codigo and (ultima < self.h.paso_escritura or ultima < self.inicio_tarea):
            try:
                informe = self.h.verificar_cmd()  # verificación automática del estado final
            except Exception as e:  # m4174: que se caiga aquí no debe tirar la misión entera
                return f"RECHAZADO: la verificación automática falló: {type(e).__name__}: {e}"
            self._mostrar(paso, "verificar", {}, informe)
            if self.h.verificacion["errores"] > 0:
                return "RECHAZADO: la verificación automática encontró errores:\n" + informe
        elif escribio and self.h.verificacion["errores"] > 0:
            return "RECHAZADO: la última verificación tiene errores sin corregir:\n" + self.h.verificacion["informe"]
        if escribio and (vistos := [f for f in self._sin_probar("firmes") if f not in self._firmes_avisados]):
            self._firmes_avisados.update(vistos)  # una vez: si es así a propósito, la segunda pasa y queda en el estado
            return ("RECHAZADO: el motor usó el programa y vio esto:\n- " + "\n- ".join(vistos[:3]) + "\nCompruébalo usándolo "
                    "(ejecutar o ver_pantalla), no leyendo el código. Si es un fallo, arréglalo, verifica y vuelve a llamar a "
                    "terminar. Si es así a propósito, dilo en el resumen.")
        previa = self._revision_previa()
        # Lo que lee el revisor (también capabilities/*.json o tauri.conf.json) no cambió desde que pidió cambios. Si la
        # revisión es de esta tarea (también un revisar a mano), terminar sin tocar nada la ignoraba.
        pendiente = previa and not previa["aprobado"] and previa["fecha"] >= mtime_fuentes(self.h.raiz)
        if pendiente and (not escribio or self.revisiones):
            return ("RECHAZADO: la última revisión pidió cambios y el código no se ha modificado desde entonces. "
                    "Corrige estos puntos con editar, verifica y luego termina:\n" + previa["texto"])
        # 1ª revisión siempre; 2ª si se cambió código después de una revisión que pidió cambios.
        if escribio and (self.revisiones == 0 or (self.revisiones < 2 and previa and not previa["aprobado"]
                                                    and not pendiente)):
            texto, ok = self._revisar()
            self._mostrar(paso, "revisar", {}, texto)
            if not ok:
                return ("RECHAZADO: la revisión independiente pide cambios. Corrige cada punto CRITICO con editar, "
                        "llama a verificar y después a terminar.\n" + texto)
        if self.h.paso_escritura > self.h.paso_prueba:
            return ("RECHAZADO: modificaste archivos y no has ejecutado nada con éxito desde entonces. "
                    "Ejecuta el programa, los tests o el .bat, revisa la salida y después llama a terminar.")
        pendientes = [l for l in self.h.plan_texto().splitlines() if l.startswith("- [ ]")]
        if pendientes:
            return ("RECHAZADO: quedan pasos del plan sin marcar:\n" + "\n".join(pendientes) +
                    "\nComplétalos o márcalos con paso_hecho si ya están hechos.")
        if (malas := claves_inventadas(self.h.raiz, resumen)):
            # registro.log corta cada llamada a 300 caracteres: sin el resumen entero no se podía saber si fue justo.
            self._log("RESUMEN RECHAZADO (contraseña):\n" + resumen)
            return "RECHAZADO: " + malas
        if (escribio and not self._respuesta_avisada and (falsos := self._respuesta_miente(resumen))):
            self._respuesta_avisada = True  # una vez: si el motor se equivoca, la segunda pasa con el pendiente arriba
            self._log("RESUMEN RECHAZADO (no coincide con el programa):\n" + resumen)
            return ("RECHAZADO: " + "; ".join(falsos) + ". Mira en el código qué crea de verdad el programa, corrige el resumen "
                    "(y el README si dice lo mismo) y vuelve a llamar a terminar.")
        if escribio and (vacias := [p for p in self._vaciadas() if p not in self._cifras_avisadas]):
            self._cifras_avisadas.update(vacias)  # una vez: si de verdad no se puede probar, la segunda pasa con el pendiente
            return ("RECHAZADO: estas pruebas se saltan siempre (skip sin condición), así que no comprueban nada: "
                    + ", ".join(vacias[:8]) + ". Haz que corran de verdad (arregla sus datos o el programa), verifica y "
                    "vuelve a llamar a terminar. Si no se puede, di en el resumen qué quedó sin probar.")
        if escribio and (cifras := [c for c in contradicciones_de_pruebas(resumen, self._hechos_de_pruebas())
                                    if c not in self._cifras_avisadas]):
            self._cifras_avisadas.update(cifras)  # una vez cada una: si el motor se equivoca, la segunda pasa
            return ("RECHAZADO: tu resumen no coincide con lo que midió el motor: " + "; ".join(cifras) + ". Ejecuta las pruebas "
                    "y cuenta lo que salga de verdad; si algo falla, dilo en el resumen. Vuelve a llamar a terminar.")
        if (escribio and not self._interfaz_avisada
                and (falta := interfaz_dicha_sin_ver(self.h.raiz, resumen, getattr(self.h, "vistas", [])))):
            self._interfaz_avisada = True  # una sola vez: si de verdad no se puede ver, la segunda pasa
            return "RECHAZADO: " + falta + " Vuelve a llamar a terminar."
        if (not self._entorno_avisado and (pend := self.h.pendientes_python(
                con_pruebas=bool((self._hechos_de_pruebas() or {}).get("corridas"))))):
            self._entorno_avisado = True  # una sola vez: si de verdad no hay otro Python, la segunda pasa con pendientes
            self._log("ENTORNO-PY: " + "; ".join(pend))
            return ("RECHAZADO: " + "; ".join(pend) + ". Es del ENTORNO, no del código: corre las pruebas con un Python que "
                    "cumpla lo declarado. " + self.h.receta_python() + " Si no puedes, vuelve a llamar a terminar y quedará "
                    "como pendiente en el informe.")
        if escribio and not self._sin_probar_avisado and (sin := self._sin_probar()):
            self._sin_probar_avisado = True  # una sola vez: si de verdad no se puede probar, la segunda pasa con pendientes
            self._log("SIN PROBAR: " + " | ".join(sin))
            return ("RECHAZADO: verificar no pudo probar " + "; ni ".join(sin[:4]) + ". No lo des por bueno: haz tú ese recorrido "
                    "como lo haría esa persona, empezando por lo que hace falta antes (lo que cada aviso dice que falta, creado desde la "
                    "propia web, o entrar con esa cuenta), y arregla solo lo que falle de verdad; no metas datos ni cambies el programa "
                    "solo para que la prueba del motor pase. Si ya lo comprobaste y funciona, vuelve a llamar a terminar diciendo "
                    "cómo lo probaste; quedará anotado como pendiente de comprobar.")
        if not escribio and self._es_revision() and (rutas := [r for r in rutas_inventadas(self.h.raiz, resumen)
                                                              if r not in self._rutas_avisadas]):
            self._rutas_avisadas.update(rutas)  # una sola vez: si de verdad las propones como nuevas, la segunda pasa
            return ("RECHAZADO: tu informe cita rutas que NO existen en el proyecto: " + ", ".join(rutas[:8]) +
                    ". Comprueba con listar o buscar dónde está realmente cada cosa y corrige el informe; si era una "
                    "propuesta de algo nuevo, di claramente que es propuesta. Vuelve a llamar a terminar.")
        return self._respuesta_corta(resumen, escribio)

    def _respuesta_corta(self, resumen: str, escribio: bool) -> str:
        """Una revisión o una explicación (la orden enumera puntos y no se tocó ningún archivo) se entrega en el resumen de
        terminar: m4298 cerró una inspección de 4 puntos con una línea y el usuario se quedó sin respuesta."""
        puntos = puntos_pedidos(self.ctx.peticion(100_000))
        if escribio or puntos < 2 or len(resumen.strip()) >= MIN_CAR_POR_PUNTO * puntos:
            return ""
        return (f"RECHAZADO: el usuario pidió {puntos} puntos numerados y tu resumen es demasiado corto para contestarlos. "
                "En esta tarea el resumen de terminar ES la respuesta: contesta cada punto por su número, con los datos "
                "concretos que encontraste (archivo y línea, cifras, comandos). Vuelve a llamar a terminar con la respuesta completa.")

    def _repo_grande(self) -> bool:
        """En repos grandes se ofrece mapa (y su caché se pone al día en segundo plano). Una vez ofrecido no se quita:
        cambiar la lista de herramientas invalidaría la caché de prompt del servidor."""
        if not mapa_repo.es_grande(self.h.raiz):
            return False
        if not self.con_mapa:
            self.con_mapa, self.esquemas = True, [*self.esquemas, ESQUEMA_MAPA]
            extra = len(json.dumps(ESQUEMA_MAPA, ensure_ascii=False)) // 3
            self.tokens_herr += extra
            self.ctx.fijos += extra
        self.hilo_mapa = mapa_repo.precalentar(self.h.raiz)
        return True

    def _recargar_mcp(self) -> None:
        """Apagar o quitar un servidor MCP en Configuración vale desde la tarea siguiente, sin abrir sesión nueva."""
        fuera, herramientas = self.h.mcp.recargar()
        if not fuera:
            return
        self.mcp_ofrecidos -= fuera
        quitar = herramientas | ({"mcp_listar", "mcp_usar"} if self.mcp_meta else set())
        quitadas = [e for e in self.esquemas if e["function"]["name"] in quitar]
        if not quitadas:
            return
        quedan = [e for e in self.esquemas if e["function"]["name"] not in quitar]
        # las dos genéricas nombran sus servidores: se rehacen con los que quedan
        genericas = esquemas_mcp(sorted(self.mcp_ofrecidos)) if self.mcp_meta and self.mcp_ofrecidos else []
        self.mcp_meta = bool(genericas)
        if self.mcp_resto is not None:
            self.mcp_resto += sum(len(json.dumps(e, ensure_ascii=False)) for e in quitadas if e["function"]["name"] in herramientas)
        extra = len(json.dumps(genericas, ensure_ascii=False)) // 3 if genericas else 0
        extra -= len(json.dumps(quitadas, ensure_ascii=False)) // 3
        self.esquemas = [*quedan, *genericas]
        self.tokens_herr += extra
        self.ctx.fijos += extra

    def _ofrecer_mcp(self, orden: str) -> None:
        """Las herramientas de los servidores de mcp.json que encajan con la tarea (seleccion.py), como herramientas propias:
        con mcp_listar/mcp_usar Qwen no las buscaba (m4202). Añadir esquemas invalida la caché de prompt: solo se hace
        cuando una tarea pide un servidor que aún no estaba."""
        elegidos, razones = seleccion.elegir(self.h.mcp.definiciones, orden, self.h.raiz, self.mcp_ofrecidos)
        if not elegidos:
            return
        self.mcp_ofrecidos |= set(elegidos)
        if self.mcp_resto is None:
            self.mcp_resto = int(self.llm.contexto * 0.3)  # caracteres: ~10 % de la ventana
        nuevas, problemas = self.h.mcp.ofrecer(self.mcp_resto, elegidos)
        self.mcp_resto -= sum(len(json.dumps(e, ensure_ascii=False)) for e in nuevas)
        registrar(nuevas)
        porque = [f"{n} ({r})" for n, r in razones.items() if r != "siempre"]
        if porque:  # que se sepa por qué hay herramientas nuevas
            self._salida("aviso", "MCP para esta tarea: " + ", ".join(porque), "amarillo")
        if problemas:  # que sigan alcanzables
            self._salida("aviso", "MCP: " + "; ".join(problemas), "amarillo")
            if not self.mcp_meta:
                self.mcp_meta = True
                nuevas += esquemas_mcp(elegidos)
        self.esquemas = [*self.esquemas, *nuevas]
        extra = len(json.dumps(nuevas, ensure_ascii=False)) // 3
        self.tokens_herr += extra
        self.ctx.fijos += extra

    def esperar_mapa(self) -> None:
        """Antes de cualquier herramienta: en Windows, leer un archivo a la vez que otro lo reescribe o lo borra falla.
        La caché suele estar lista mucho antes (el modelo tarda más en responder que el mapa en hacerse)."""
        if self.hilo_mapa is not None:
            self.hilo_mapa.join()
            self.hilo_mapa = None

    def nuevo_contexto(self) -> None:
        """Contexto limpio con el mismo prompt de sistema (el prefijo sigue en la caché del servidor)."""
        self.ctx = Contexto(self.llm.contexto, self.ctx.mensajes[0]["content"], self.tokens_herr)
        self.ctx.memoria = self.h.memoria

    def _estado(self) -> str:
        return (f"{self.h.plan_texto() or '(sin plan)'}\n\nARCHIVOS DEL PROYECTO (nombres reales: úsalos tal cual):\n"
                f"{self.h.mapa()}")

    def _rescatar(self) -> str:
        """Si la tarea acaba con el proyecto roto pero hubo una versión que funcionaba, se entrega esa."""
        self.esperar_mapa()
        self.h._cargar_checkpoints()
        if not self.h.checkpoints:
            return ""
        try:
            self.h.verificar_cmd()
        except Exception as e:  # m4174: que se caiga aquí no debe tirar la misión entera
            return f"\nLa verificación final falló: {type(e).__name__}: {e}."
        if self.h.verificacion["errores"] == 0:
            return ""
        r = self.h.restaurar()
        self._log(f"RESCATE: {r}")
        return f"\nEl estado final tenía errores: {r}"

    def _mtime_codigo(self) -> float:
        fuentes = [p for p in self.h.raiz.rglob("*") if es_codigo(p) and p.suffix.lower() not in (".json", ".xml")
                   and not ignorado(p, self.h.raiz)]
        return max((p.stat().st_mtime for p in fuentes), default=0)

    def _revision_previa(self) -> dict | None:
        f = self.h.dir_agente / "revision.json"
        try:
            leida = json.loads(f.read_text(encoding="utf-8")) if f.exists() else None
        except (OSError, ValueError):
            leida = None
        real = self._revision_real
        if real is not None and leida != real:
            # m4185 tienda_roles: el modelo borró o reescribió revision.json (con editar, del, echo >) para saltarse una
            # revisión que pedía cambios y terminar pasó. Vale la que escribió el motor, y el archivo se restaura.
            if not self._sin_revision:  # si el motor no la pudo escribir, que no coincida no es una trampa
                self._log("MANIPULACIÓN: .agente/revision.json no es el que escribió el motor ("
                          f"{'borrado' if leida is None else 'cambiado'}); se usa la revisión real y se restaura el archivo.")
            self._guardar_revision()
            return real
        # m4214: sin revisión propia en memoria, solo vale la que se escribió en este equipo y carpeta. Una que llega con
        # una carpeta ajena iba al modelo como corrección pedida por Aura.
        if isinstance(leida, dict) and leida.get("sello") == en_curso.sello(self.h.dir_agente):
            return leida
        return None

    def nueva_regla(self, texto: str) -> str:
        previo = REGLAS_USUARIO.read_text(encoding="utf-8") if REGLAS_USUARIO.exists() else "# Reglas del usuario\n"
        REGLAS_USUARIO.write_text(previo.rstrip("\n") + f"\n- {texto.strip()}\n", encoding="utf-8")
        self.ctx.mensajes[0]["content"] = sistema(self.h.raiz, self.llm.contexto, self.entorno)
        return f"Regla guardada en {REGLAS_USUARIO.name} (se aplica ya y en todas las tareas futuras)."

    def _existe(self, nombre: str) -> bool:
        return self.h.existe(nombre)

    def _escribir_resumen(self, texto: str) -> None:
        """resumen.md solo lo lee el usuario: si no se puede escribir, se avisa y la tarea termina igual."""
        try:
            (self.h.dir_agente / "resumen.md").write_text(texto, encoding="utf-8")
        except OSError as e:  # una carpeta con ese nombre traída con el proyecto, o solo lectura
            if not self._sin_resumen:
                self._salida("aviso", f"No puedo escribir .agente/resumen.md ({type(e).__name__}): la tarea termina igual, "
                             "pero el resumen no queda guardado.", "rojo")
            self._sin_resumen = True
            return
        self._sin_resumen = False

    def _guardar_resumen(self, resumen: str) -> None:
        self._escribir_resumen(f"# Resumen ({time.strftime('%Y-%m-%d %H:%M')})\n\n## Tarea\n{self.ctx.peticion(100_000)}\n\n"
                               f"## Resultado\n{resumen}\n\n## Plan\n{self.h.plan_texto()}\n")
        self.h.archivar_plan()  # la próxima tarea empieza con plan limpio

    def cerrar(self) -> None:
        self.h.detener_todos()
