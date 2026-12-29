"""Cliente mínimo (solo stdlib) para la API de chat de LM Studio / Bionic / Basalt (`/v1/chat/completions`)."""
import http.client
import json
import re
import sys
import time
import urllib.error
import urllib.request

from . import perfiles

# Basalt (el cerebro por defecto: Aura lo enciende, pero no le carga modelos), Bionic y LM Studio
BASALT = "http://127.0.0.1:8088"
SERVIDORES = [BASALT, "http://127.0.0.1:1235", "http://127.0.0.1:1234"]


class ErrorLLM(Exception):
    pass


# Fallos que suelen pasar solos: otro programa se llevó la memoria, la GPU tardó o se cortó la conexión. Los de
# contexto lleno no se repiten aquí: los resuelve bucle.py compactando.
PASAJERO = re.compile(r"RAM (?:low|critical)|timed out|Conexión perdida|HTTP (?:429|502|503|504)\b", re.I)
SIN_REPETIR = re.compile(r"context|kv pool had no room", re.I)
ESPERAS = (15, 45, 90)  # segundos antes de cada reintento


def http_json(url: str, cuerpo: dict | None = None, timeout: float = 10, metodo: str | None = None) -> dict:
    datos = json.dumps(cuerpo).encode() if cuerpo is not None else None
    req = urllib.request.Request(url, datos, {"Content-Type": "application/json"}, method=metodo)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as e:
        raise ErrorLLM(f"HTTP {e.code}: {e.read().decode('utf-8', 'replace')[:500]}") from e
    except (urllib.error.URLError, TimeoutError, ConnectionError, http.client.HTTPException) as e:
        raise ErrorLLM(f"Sin conexión con {url}: {e}") from e


# Modelos cuya ficha dice que no usan herramientas y, medidos con el agente, sí las usan.
USAN_HERRAMIENTAS = {"qwen/qwen4-35b-a3b"}


def modelos_basalt(base: str) -> list[dict]:
    """Los de un servidor Basalt, con la forma de las fichas de LM Studio; [] si no es Basalt. El que aún no está en
    memoria cuenta como cargado: Basalt lo carga con el primer pedido."""
    filas = http_json(f"{base}/v1/models", timeout=4).get("data") or []
    modelos = []
    for f in sorted((f for f in filas if f.get("owned_by") == "basalt"),
                    key=lambda f: (f.get("status") or {}).get("value") != "loaded"):
        # Basalt no dice la arquitectura, que elige el perfil: se deduce del nombre; si no, el perfil se llama como el modelo
        arquitectura = "qwen35moe" if re.search(r"qwen3\.[56].*a3b", f["id"], re.I) else f["id"]
        ctx = int(f.get("context_length") or 0)
        usable = (f.get("status") or {}).get("value") not in ("failed", "starting")
        caps = {"vision": "image" in ((f.get("architecture") or {}).get("input_modalities") or []),
                "trained_for_tool_use": True}
        if esfuerzos := (f.get("reasoning") or {}).get("supported_efforts"):
            caps["reasoning"] = {"allowed_options": ["off", *(e for e in esfuerzos if e != "none"), "on"]}
        modelos.append({"type": "llm", "key": f["id"], "display_name": f["id"], "format": "basalt", "architecture": arquitectura,
                        "estado": (f.get("status") or {}).get("value"),
                        "max_context_length": ctx, "capabilities": caps,
                        "loaded_instances": [{"id": f["id"], "config": {"context_length": ctx}}] if usable else []})
    return modelos


def listar_modelos(base: str) -> list[dict]:
    try:
        modelos = http_json(f"{base}/api/v1/models", timeout=4).get("models", [])
    except ErrorLLM as e:
        if not str(e).startswith("HTTP 404") or not (modelos := modelos_basalt(base)):
            raise
    for m in modelos:
        if m.get("key") in USAN_HERRAMIENTAS:
            m["capabilities"] = {**(m.get("capabilities") or {}), "trained_for_tool_use": True}
    return modelos


def info_modelo(base: str, modelo: str) -> dict:
    """Ficha del modelo (por su clave o por el id de su instancia cargada): capacidades, tamaño, contexto máximo..."""
    try:
        modelos = listar_modelos(base)
    except ErrorLLM:
        return {}
    return next((m for m in modelos if modelo == m.get("key")
                 or any(i.get("id") == modelo for i in m.get("loaded_instances") or [])), {})


def opciones_razonar(info: dict) -> list[str] | None:
    """['off', 'on'], ['on'] (razona siempre)... o None si el servidor no lo dice."""
    razon = (info.get("capabilities") or {}).get("reasoning")
    return list(razon.get("allowed_options") or []) if isinstance(razon, dict) else None


def detectar(cfg: dict, carga: bool = False) -> tuple[str, str | None, int]:
    """Devuelve (url_servidor, modelo_cargado, contexto). modelo=None si no hay LLM cargado.
    carga=True: solo servidores a los que se les puede cargar y descargar modelos (Basalt no)."""
    bases = SERVIDORES if cfg["servidor"] == "auto" else [cfg["servidor"].rstrip("/")]
    vivos, basalt = [], False
    for base in bases:
        try:
            modelos = listar_modelos(base)
        except (ErrorLLM, ValueError, AttributeError):  # lo último: otro programa en el puerto, sin respuesta de modelos
            continue
        if base == BASALT and cfg["servidor"] == "auto" and not any(m.get("format") == "basalt" for m in modelos):
            continue
        if carga and any(m.get("format") == "basalt" for m in modelos):
            basalt = True
            continue
        vivos.append(base)
        for m in modelos:
            if m.get("type") != "llm" or not m.get("loaded_instances"):
                continue
            if cfg["modelo"] not in ("auto", m.get("key")):
                continue
            inst = m["loaded_instances"][0]
            return base, inst["id"], int(inst.get("config", {}).get("context_length") or 8192)
    if not vivos and basalt:
        raise ErrorLLM("Basalt carga su modelo solo, con el primer pedido: no se le carga ni descarga desde Aura. "
                       "Para otros modelos abre Bionic o LM Studio.")
    if not vivos:
        raise ErrorLLM("No responde ningún servidor (Basalt :8088 / Bionic :1235 / LM Studio :1234). "
                       "Enciende Basalt en Aura (Configuración → Cerebro) o abre Bionic o LM Studio.")
    return vivos[0], None, 0


class LLM:
    def __init__(self, base: str, modelo: str, contexto: int, cfg: dict, info: dict | None = None):
        self.base, self.modelo, self.contexto, self.cfg = base, modelo, contexto, cfg
        self.info = info_modelo(base, modelo) if info is None else info
        self.razonar_opciones = opciones_razonar(self.info)
        self.avisar = lambda texto: print(f"[aviso] {texto}", file=sys.stderr)  # bucle.py lo cambia por el suyo
        avisos: list[str] = []
        self.perfil = perfiles.perfil(self.info, cfg, avisos)
        for aviso in avisos:
            print(f"[aviso] {aviso}", file=sys.stderr)

    def chat(self, mensajes: list, herramientas: list | None, max_tokens: int, razonar: bool, al_progreso=None) -> dict:
        """Pide la respuesta; si el servidor falla un momento, espera y la vuelve a pedir."""
        for espera in (*ESPERAS, None):
            try:
                return self._pedir(mensajes, herramientas, max_tokens, razonar, al_progreso)
            except ErrorLLM as e:
                if espera is None or SIN_REPETIR.search(str(e)) or not PASAJERO.search(str(e)):
                    raise
                self.avisar(f"El servidor del modelo falló ({str(e)[:160]}). Vuelvo a pedirlo en {espera} s.")
                time.sleep(espera)

    def _pedir(self, mensajes: list, herramientas: list | None, max_tokens: int, razonar: bool, al_progreso=None) -> dict:
        cuerpo = {
            "model": self.modelo,
            "messages": mensajes,
            "max_tokens": max_tokens,
            "stream": True,
            "stream_options": {"include_usage": True},
            **self.perfil["muestreo"],
        }
        if herramientas:
            cuerpo["tools"] = herramientas
        # Apagar el razonamiento solo si el modelo lo permite: a uno que razona siempre (Flint) se le pedía igual.
        if not razonar and (self.razonar_opciones is None or "off" in self.razonar_opciones):
            cuerpo["reasoning_effort"] = "none"
        elif razonar and (nivel := self.perfil["razonamiento_nivel"]) and nivel in (self.razonar_opciones or ()):
            cuerpo["reasoning_effort"] = nivel
        req = urllib.request.Request(f"{self.base}/v1/chat/completions", json.dumps(cuerpo).encode(),
                                     {"Content-Type": "application/json"})
        texto, razon, llamadas, fin, uso, tiempos = [], [], {}, None, {}, {}
        t0, espera = time.time(), None  # espera: hasta el primer token (cola y lectura del prompt)
        try:
            with urllib.request.urlopen(req, timeout=600) as r:
                for linea in r:
                    linea = linea.decode("utf-8", "replace").strip()
                    if not linea.startswith("data:"):
                        continue
                    dato = linea[5:].strip()
                    if dato == "[DONE]":
                        break
                    ev = json.loads(dato)
                    if ev.get("error"):
                        raise ErrorLLM(str(ev["error"]))
                    uso = ev.get("usage") or uso
                    tiempos = ev.get("timings") or tiempos  # llama.cpp: tokens del prompt leídos y generados, ms
                    for ch in ev.get("choices", []):
                        d = ch.get("delta", {})
                        if espera is None and (d.get("reasoning_content") or d.get("content") or d.get("tool_calls")):
                            espera = time.time() - t0
                        if d.get("reasoning_content"):
                            razon.append(d["reasoning_content"])
                        if d.get("content"):
                            texto.append(d["content"])
                        for tc in d.get("tool_calls") or []:
                            acc = llamadas.setdefault(tc.get("index", 0), {"id": "", "name": "", "arguments": ""})
                            acc["id"] = tc.get("id") or acc["id"]
                            f = tc.get("function") or {}
                            acc["name"] += f.get("name") or ""
                            acc["arguments"] += f.get("arguments") or ""
                        fin = ch.get("finish_reason") or fin
                    if al_progreso:
                        al_progreso(sum(map(len, razon)), sum(map(len, texto)) + sum(len(c["arguments"]) for c in llamadas.values()))
        except urllib.error.HTTPError as e:
            raise ErrorLLM(f"HTTP {e.code}: {e.read().decode('utf-8', 'replace')[:500]}") from e
        except (urllib.error.URLError, TimeoutError, ConnectionError, http.client.HTTPException) as e:
            raise ErrorLLM(f"Conexión perdida con el modelo: {e}") from e
        return {
            "content": "".join(texto),
            "reasoning": "".join(razon),
            "tool_calls": [llamadas[i] for i in sorted(llamadas)],
            "finish_reason": fin,
            "usage": uso,
            "espera": espera,
            "timings": tiempos,
        }
