"""Presupuesto de contexto: el historial nunca supera la ventana cargada.

Estrategia (de barata a cara):
1. Los resultados de herramientas ya llegan recortados (max_chars).
2. Al pasar el 60 % del contexto: se acortan resultados y archivos escritos antiguos (sin llamar al modelo).
3. Si sigue por encima del 45 %: el modelo resume lo antiguo y se reinicia con TAREA + RESUMEN + PLAN + últimos mensajes.
   Un resumen nunca se vuelve a resumir: se guarda tal cual y el modelo solo resume lo que vino después.
El historial es de solo-añadir entre compactaciones para aprovechar la caché de prompt del servidor.
"""
import json

from .llamadas import argumentos
from .prompts import RESUMIR

MAX_SALIDA = 16384  # tokens por respuesta (razonamiento incluido): un archivo grande en una sola llamada cabe


def json_valido(crudo: str | None) -> str:
    """Los argumentos para el historial: tal cual si ya son un objeto en JSON estricto (byte a byte, por la caché de
    prompt del servidor); si solo se leen con tolerancia, reescritos; si no (llamada cortada por longitud, una lista
    suelta), "{}". El servidor del modelo responde HTTP 500 a todo historial que lleve una llamada con JSON roto, y la
    conversación quedaría inservible."""
    try:
        if isinstance(json.loads(crudo or "{}"), dict):
            return crudo or "{}"
    except ValueError:
        pass
    try:
        return json.dumps(argumentos(crudo), ensure_ascii=False)
    except ValueError:
        return "{}"


COLA = 6  # mensajes recientes que nunca se tocan
MARCA_RECORTE = "[...resultado antiguo recortado]"  # escribir y editar no la dejan llegar a un archivo
PARTE_AVANCE = 0.1  # de la ventana: lo que pueden ocupar los resúmenes guardados (se sueltan los más antiguos)
OTRA_ORDEN = "(Lo anterior es de órdenes anteriores del usuario.)"
AVISO_MEMORIA = ("\n\nAVISO: esto es un resumen; un dato exacto de antes (número, nombre, línea) puede faltar o estar mal. "
                 "Si necesitas uno, llama a recordar(consulta) o vuelve a leer el archivo antes de usarlo: no lo supongas.")


def _largo(m: dict) -> int:
    n = len(m.get("content") or "")
    for tc in m.get("tool_calls") or []:
        n += len(tc["function"]["name"]) + len(tc["function"]["arguments"]) + 20
    return n + 12


class Contexto:
    def __init__(self, ventana: int, sistema: str, tokens_herramientas: int):
        self.ventana = ventana
        self.mensajes = [{"role": "system", "content": sistema}]
        self.fijos = tokens_herramientas  # esquemas de herramientas + plantilla
        self.chars_por_token = 3.0         # se calibra con el uso real
        self.tarea = ""
        self.anadidos: list[str] = []  # lo que el usuario añadió al pedir que siguiera
        self.lecciones = ""  # las de la tarea (lecciones.para_tarea): van en su mensaje y sobreviven al resumen
        self.perfil = ""  # el del usuario: lo lee el modelo, pero no es parte de la tarea ni se guarda en .agente
        self.tras_compactar = 0
        self.avance: list[str] = []  # un resumen por compactación, tal como salió
        self._resumido = None  # el mensaje que dejó la última: su contenido ya está en `avance`
        self._anexado = None  # (mensaje, texto) que añadió la última compactación y quita la siguiente
        self.memoria = None  # memoria_stratum.Memoria si está activada

    # ---- medición ----
    def tokens(self, mensajes=None) -> int:
        return int(sum(map(_largo, mensajes or self.mensajes)) / self.chars_por_token) + self.fijos

    def calibrar(self, prompt_tokens: int, mensajes_enviados: list) -> None:
        chars = sum(map(_largo, mensajes_enviados))
        if prompt_tokens and prompt_tokens > self.fijos + 50:
            real = chars / (prompt_tokens - self.fijos)
            self.chars_por_token = max(1.8, min(5.0, 0.7 * self.chars_por_token + 0.3 * real))

    def max_salida(self) -> int:
        libre = self.ventana - self.tokens() - 256
        return max(256, min(MAX_SALIDA, libre))

    def uso(self) -> str:
        t = self.tokens()
        return f"{t}/{self.ventana} tokens ({100 * t // self.ventana}%)"

    # ---- historial ----
    def usuario(self, texto: str, nueva: bool = True) -> None:
        """Con nueva=False («continúa») la tarea sigue siendo la que era."""
        if self.memoria:
            self.memoria.usuario(texto)
        if nueva:
            self.tarea, self.anadidos = texto, []
            if self.avance and self.avance[-1] != OTRA_ORDEN:
                self.avance.append(OTRA_ORDEN)
        self.mensajes.append({"role": "user", "content": texto})

    def peticion(self, tope: int = 3000) -> str:
        """Lo que el usuario pidió: la tarea (hasta `tope`) y lo que añadió después."""
        return self.tarea[:tope] + "".join(f"\n\nDESPUÉS EL USUARIO AÑADIÓ: {a[:700]}" for a in self.anadidos[-3:])

    def vaciar(self) -> None:
        """Nueva conversación: se olvidan el historial y la tarea (el prompt de sistema se queda)."""
        self.mensajes, self.tarea, self.anadidos, self.lecciones = self.mensajes[:1], "", [], ""
        self.tras_compactar = 0
        self.avance, self._resumido, self._anexado = [], None, None
        if self.memoria:
            self.memoria.olvidar_conversacion()

    def asistente(self, contenido: str, llamadas: list) -> None:
        m = {"role": "assistant", "content": contenido or ""}
        if llamadas:
            m["tool_calls"] = [{"id": c["id"], "type": "function",
                                "function": {"name": c["name"], "arguments": json_valido(c["arguments"])}}
                               for c in llamadas]
        self.mensajes.append(m)

    def herramienta(self, id_llamada: str, resultado: str) -> None:
        self.mensajes.append({"role": "tool", "tool_call_id": id_llamada, "content": resultado})
        if self.memoria:
            self.memoria.resultado(id_llamada, resultado, self.mensajes)

    def reparar(self) -> None:
        """Tras una interrupción: toda llamada de herramienta debe tener su resultado."""
        respondidas = {m.get("tool_call_id") for m in self.mensajes if m["role"] == "tool"}
        for m in list(self.mensajes):
            for tc in m.get("tool_calls") or []:
                if tc["id"] not in respondidas:
                    self.herramienta(tc["id"], "Interrumpido por el usuario.")

    # ---- compactación ----
    def hace_falta(self, salida_minima: int = 2048) -> bool:
        t = self.tokens()
        sin_espacio = self.ventana - t < salida_minima + 512
        # Instrucciones y herramientas ocupan ~5.800 tokens fijos: con 16K y el 60 % quedaban ~4.000 para trabajar y un
        # modelo que no cabía en VRAM compactaba cada pocos pasos (30-40 s cada vez). Con ventana pequeña, al 75 %.
        umbral = 0.6 if self.ventana >= 32768 else 0.75
        # Tras compactar no se repite hasta que el historial crezca otro 10 % (no rehacer en cada paso).
        return sin_espacio or (t > self.ventana * umbral and t > self.tras_compactar + self.ventana * 0.1)

    def compactar(self, llm, plan: str, forzar: bool = False, anexo: str = "") -> str:
        """anexo: lo que no puede perderse al recortar o resumir (los errores que dejó el último verificar)."""
        antes = self.tokens()
        if self._anexado:  # el de la vez anterior se cambia por el de ahora: nunca se acumulan
            mensaje, texto = self._anexado
            mensaje["content"] = mensaje["content"].replace(texto, "", 1)
            self._anexado = None
        self._acortar_antiguos(COLA)
        if self.tokens() > self.ventana * 0.45 or forzar:
            self._acortar_antiguos(2)  # los archivos ya están en disco: no hace falta su contenido
        if self.tokens() > self.ventana * 0.45 or forzar:
            self._resumir(llm, plan)
        if self.memoria:  # tras resumir o recortar, Aura busca por el modelo; los errores quedan los últimos
            anexo = (self.memoria.pistas(self.peticion()) or "") + anexo
        if anexo:  # fuera del resumen y sin recortar, al final: es lo último que lee el modelo
            ultimo = next((m for m in reversed(self.mensajes[1:]) if m["role"] in ("tool", "user")), None)
            if ultimo:
                ultimo["content"] += anexo
                self._anexado = (ultimo, anexo)
        self.tras_compactar = self.tokens()
        return f"contexto compactado: {antes} -> {self.tras_compactar} tokens"

    def _acortar_antiguos(self, conservar: int) -> None:
        for m in self.mensajes[1:len(self.mensajes) - conservar]:
            if m["role"] == "tool" and len(m["content"]) > 300:
                m["content"] = m["content"][:240] + " " + MARCA_RECORTE
            for tc in m.get("tool_calls") or []:
                f = tc["function"]
                if len(f["arguments"]) <= 400:
                    continue
                # Se QUITAN los textos largos (contenido de archivos ya guardados en disco). Nunca se deja un marcador
                # tipo "[N líneas omitidas]": el modelo imita su historial y lo escribiría como contenido real.
                try:
                    args = json.loads(f["arguments"])
                    args = {k: v for k, v in args.items() if not (isinstance(v, str) and len(v) > 300)}
                    f["arguments"] = json.dumps(args, ensure_ascii=False)
                except ValueError:
                    f["arguments"] = "{}"

    def _corte(self) -> int:
        """Índice donde empieza la cola conservada: debe ser un mensaje de asistente (nunca un 'tool' huérfano)."""
        for i in range(max(1, len(self.mensajes) - COLA), len(self.mensajes)):
            if self.mensajes[i]["role"] == "assistant":
                return i
        return len(self.mensajes)

    def _resumir(self, llm, plan: str) -> None:
        corte = self._corte()
        viejos = [m for m in self.mensajes[1:corte] if m is not self._resumido]
        if not viejos:
            return
        lineas = []
        for m in viejos:
            if m["role"] == "user":
                lineas.append(f"USUARIO: {m['content'][:1500]}")
            elif m["role"] == "assistant":
                if m["content"]:
                    lineas.append(f"AGENTE: {m['content'][:400]}")
                for tc in m.get("tool_calls") or []:
                    lineas.append(f"AGENTE llamó {tc['function']['name']}({tc['function']['arguments'][:200]})")
            else:
                lineas.append(f"RESULTADO: {m['content'][:300]}")
        transcripcion = "\n".join(lineas)[-int(self.ventana * 0.4 * self.chars_por_token):]
        # Sin el mensaje del resumen anterior, quien resume ya no ve la tarea: se le repite.
        encargo = f"TAREA: {self.peticion(1500)}\n\n" if self.avance else ""
        try:
            r = llm.chat([{"role": "system", "content": "Eres un asistente que resume registros de trabajo."},
                          {"role": "user", "content": f"{encargo}{transcripcion}\n\n{RESUMIR}"}], None, 700, False)
            resumen = r["content"].strip() or transcripcion[-1500:]
        except Exception:  # sin modelo: conservar el final de la transcripción
            resumen = transcripcion[-1500:]
        self.avance.append(resumen)
        tope = int(self.ventana * PARTE_AVANCE * self.chars_por_token)
        while len(self.avance) > 1 and sum(map(len, self.avance)) > tope:
            del self.avance[0]
        titulo = ("resumen" if len(self.avance) == 1 else
                  "resúmenes por tramos, del más antiguo al más reciente; lo pendiente lo marca el último")
        progreso = "\n\n".join(self.avance)
        nuevo = {"role": "user", "content": (f"TAREA: {self.peticion()}{self.perfil}{self.lecciones}"
                                             f"\n\nPROGRESO HASTA AHORA ({titulo}):\n{progreso}"
                                             f"\n\nPLAN Y ESTADO:\n{plan or '(sin plan)'}"
                                             f"{AVISO_MEMORIA if self.memoria else ''}\n\nContinúa desde donde quedaste.")}
        self.mensajes = [self.mensajes[0], nuevo] + self.mensajes[corte:]
        self._resumido = nuevo
