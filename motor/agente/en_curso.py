"""La tarea en curso: reconocer «continúa» y que lo pedido sobreviva a cerrar el agente.

Antes, «continúa» pasaba a ser la tarea: la revisión, el resumen y la compactación recibían esa palabra, y un agente recién
arrancado (Cancelar o reabrir) no sabía qué se había pedido y dejaba terminar sin los archivos pedidos (m4213).
Se guarda en .agente/tarea.json con un sello de equipo y carpeta: uno que llegue dentro de un proyecto copiado no se usa.
"""
import hashlib
import json
import re
import uuid
from pathlib import Path

ARCHIVO = "tarea.json"
# El mensaje EMPIEZA por una forma entera del verbo: con el prefijo suelto, «Seguridad: …» o «Terminal de ventas» seguían.
_SEGUIR = re.compile(
    r"[\s¡!]*(?:(?:ok|okey|vale|bien|bueno|s[ií]|ya|ahora|entonces|por favor|porfa|y)[\s,.:;!]+)*"
    r"(?:contin[uú](?:a|á|e|ar|emos|amos|en)|s[ií]g(?:ue|a|amos|an)|segu(?:imos|ir|í)|ret[oó]m(?:a|e|ar|emos|amos)"
    r"|rean[uú]d(?:a|e|ar|emos|amos)|term[ií]n(?:a|e|ar|emos|amos)|final[ií](?:za|zar|ce|cemos|zamos))"
    r"(?:me|nos|se)?(?:l[oa]s?|le)?(?!\w)", re.IGNORECASE)
# Una sola palabra no puede ser un encargo nuevo: así también valen las erratas («continau», «contiua»).
_UNA_PALABRA = re.compile(r"[\W_]*(?:(?:conti|sigu|sígu|segu|retom|reanud|termin|finaliz)\w*|resume)[\W_]*", re.IGNORECASE)
_SIN_CONTENIDO = re.compile(
    r"(?:[\W_]|(?:por|favor|porfa|con|la|el|lo|eso|esto|tarea|proceso|trabajo|misi[oó]n|donde|te|quedaste|que|falta|"
    r"pendiente|hasta|terminar|finalizar|final|adelante|ya|todo|desde|ah[ií]|est[aá]bas?|haciendo|anterior|plan)(?!\w))*",
    re.IGNORECASE)


def seguimiento(texto: str) -> str | None:
    """None si es una orden nueva; si pide seguir, lo que añade ("" si solo dice que siga)."""
    if _UNA_PALABRA.fullmatch(texto):
        return ""
    if not (m := _SEGUIR.match(texto)):
        return None
    return "" if _SIN_CONTENIDO.fullmatch(texto, m.end()) else texto.strip()


def sello(dir_agente: Path) -> str:
    """Marca de equipo y carpeta: el estado de .agente que llega con una carpeta ajena no la trae (m4213, m4214)."""
    return hashlib.sha256(f"{uuid.getnode()}|{str(dir_agente.resolve()).casefold()}".encode()).hexdigest()


def guardar(dir_agente: Path, tarea: str, anadidos: list[str], requeridos: set[str], lecciones: str) -> None:
    datos = {"sello": sello(dir_agente), "tarea": tarea, "anadidos": anadidos, "requeridos": sorted(requeridos),
             "lecciones": lecciones}
    try:
        dir_agente.mkdir(exist_ok=True)
        (dir_agente / ARCHIVO).write_text(json.dumps(datos, ensure_ascii=False), encoding="utf-8")
    except (OSError, UnicodeError):  # sin memoria entre arranques, pero la tarea sigue
        pass


def cargar(dir_agente: Path) -> dict | None:
    """Lo guardado aquí por este equipo, o None."""
    try:
        d = json.loads((dir_agente / ARCHIVO).read_text(encoding="utf-8"))
        if d["sello"] != sello(dir_agente) or not isinstance(d["tarea"], str) or not d["tarea"].strip():
            return None
        return {"tarea": d["tarea"], "anadidos": [a for a in d["anadidos"] if isinstance(a, str)],
                "requeridos": {r for r in d["requeridos"] if isinstance(r, str)}, "lecciones": str(d["lecciones"])}
    except (OSError, ValueError, KeyError, TypeError):
        return None
