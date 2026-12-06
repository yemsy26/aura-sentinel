"""Perfiles por modelo: muestreo y nivel de razonamiento propios de cada arquitectura (datos, no código).

Prioridad: lo que el usuario cambie en agente.json > perfil del usuario (<instalación>/perfiles/<arquitectura>.json) >
perfil de Aura (agente/perfiles/<arquitectura>.json) > valores por defecto. Un modelo sin perfil usa los defectos, y un
perfil roto se ignora con aviso: nunca rompe el agente.

Claves de un perfil: {"muestreo": {temperature, top_p, top_k, min_p, presence_penalty, repeat_penalty},
"razonamiento_nivel": "low" | "medium" | "high" | "xhigh"}. Con el nivel, al razonar se pide ese esfuerzo si el modelo lo admite.
"""
import json
import os
from pathlib import Path

from .config import DEFECTO, RAIZ_INSTALACION

DIR_AURA = Path(__file__).resolve().parent / "perfiles"
DIR_USUARIO = Path(os.environ.get("AGENTE_PERFILES") or RAIZ_INSTALACION / "perfiles")  # la variable la usa el banco para probar un perfil
NIVELES = ("low", "medium", "high", "xhigh")
_NUMEROS = {k for k, v in DEFECTO["muestreo"].items() if isinstance(v, (int, float))}


def _leer(carpeta: Path, arquitectura: str, avisos: list[str]) -> dict:
    archivo = carpeta / f"{arquitectura}.json"
    if not archivo.is_file():
        return {}
    try:
        datos = json.loads(archivo.read_text(encoding="utf-8-sig"))
        if not isinstance(datos, dict):
            raise TypeError("no es un objeto JSON")
    except (OSError, ValueError, TypeError) as e:
        avisos.append(f"perfil {archivo.name} ignorado: {e}")
        return {}
    limpio = {}
    muestreo = datos.get("muestreo", {})
    if isinstance(muestreo, dict):
        limpio["muestreo"] = {k: v for k, v in muestreo.items()
                              if k in _NUMEROS and isinstance(v, (int, float)) and not isinstance(v, bool)}
    if datos.get("razonamiento_nivel") in NIVELES:
        limpio["razonamiento_nivel"] = datos["razonamiento_nivel"]
    return limpio


def perfil(info: dict, cfg: dict, avisos: list[str] | None = None) -> dict:
    """{'muestreo': {...completo...}, 'razonamiento_nivel': str | None} para el modelo descrito por `info`."""
    avisos = [] if avisos is None else avisos
    arquitectura = str(info.get("architecture") or "")
    if not arquitectura.replace("_", "").replace("-", "").replace(".", "").isalnum():
        arquitectura = ""  # el nombre sale del servidor: solo letras, cifras y _-. para formar una ruta
    elegido = {}
    for carpeta in (DIR_AURA, DIR_USUARIO) if arquitectura else ():
        propio = _leer(carpeta, arquitectura, avisos)
        elegido = {**elegido, **{k: v for k, v in propio.items() if k != "muestreo"},
                   "muestreo": {**elegido.get("muestreo", {}), **propio.get("muestreo", {})}}
    muestreo = dict(cfg["muestreo"])
    for clave, valor in elegido.get("muestreo", {}).items():
        if cfg["muestreo"].get(clave) == DEFECTO["muestreo"].get(clave):  # el usuario no lo tocó en agente.json
            muestreo[clave] = valor
    return {"muestreo": muestreo, "razonamiento_nivel": elegido.get("razonamiento_nivel")}
