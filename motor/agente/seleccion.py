"""Qué servidores MCP se ofrecen al modelo en cada tarea.

Con muchas herramientas externas el modelo se satura (más esquemas en el contexto, peor elección). Regla, sin llamar al modelo:
- un servidor sin «cuando» (o con "modo": "siempre") se ofrece siempre: es lo que ya había;
- uno con «cuando» solo se ofrece si la orden lo nombra, coincide alguna de sus «palabras» (al inicio de una palabra; las de 4
  letras o menos, solo enteras o en plural) o existe
  en el proyecto alguno de sus «archivos» (patrón glob en la raíz);
- como mucho MAX_AUTO de estos por tarea (primero los nombrados, luego los de más coincidencias);
- uno no elegido no se arranca ni ocupa contexto.
"""
import re
import unicodedata
from pathlib import Path

MAX_AUTO = 3


def _plano(texto: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", str(texto).lower()) if unicodedata.category(c) != "Mn")


def _coincide(orden: str, palabra: str) -> bool:
    p = _plano(palabra).strip()
    # una corta como principio de otra casa con cualquier cosa («vue» en «vuelve»): solo entera o en plural
    fin = r"(?:es|s)?(?!\w)" if len(p) <= 4 else ""
    return bool(p) and re.search(r"(?<!\w)" + re.escape(p) + fin, orden) is not None


def _hay_archivo(raiz: Path, patron: str) -> bool:
    try:
        return any(True for _ in raiz.glob(patron))
    except (OSError, ValueError, NotImplementedError):  # patrón absoluto o raro
        return False


def elegir(definiciones: dict, orden: str, raiz: Path, excluir=()) -> tuple[list[str], dict[str, str]]:
    """([servidores a ofrecer ahora, sin los de `excluir`], {servidor: por qué})."""
    texto = _plano(orden or "")
    fijos, auto = [], []
    razones: dict[str, str] = {}
    for nombre, d in definiciones.items():
        if nombre in excluir:
            continue
        cuando = d.get("cuando")
        if d.get("modo") == "siempre" or not isinstance(cuando, dict):
            fijos.append(nombre)
            razones[nombre] = "siempre"
            continue
        nombrado = _coincide(texto, nombre)
        palabras = [p for p in cuando.get("palabras") or [] if isinstance(p, str) and _coincide(texto, p)]
        archivos = [a for a in cuando.get("archivos") or [] if isinstance(a, str) and _hay_archivo(raiz, a)]
        if nombrado or palabras or archivos:
            razon = "lo nombraste" if nombrado else (f"la orden dice «{palabras[0]}»" if palabras else f"hay {archivos[0]}")
            auto.append((not nombrado, -(len(palabras) + len(archivos)), nombre))
            razones[nombre] = razon
    auto.sort()
    elegidos = fijos + [n for _, _, n in auto[:MAX_AUTO]]
    return elegidos, {n: razones[n] for n in elegidos}
