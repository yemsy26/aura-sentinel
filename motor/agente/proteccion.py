"""Entorno para lanzar código del usuario sin que toque sus datos: ver sondas/bases_en_copia.py."""
import os

# su sitecustomize.py protege cada Python que arranque con esta carpeta delante en PYTHONPATH
SITIO = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sondas", "proteccion")


def entorno_protegido(copia: str, original: str, entorno: dict | None = None) -> dict[str, str]:
    """Copia de «entorno» (o del actual) con la que Python, y sus hijos, no escriben fuera de «copia»."""
    e = dict(os.environ if entorno is None else entorno)
    e["AGENTE_SOLO_BASES"] = str(copia)
    e["AGENTE_ORIGINAL"] = str(original)
    nuestra = os.path.normcase(SITIO)
    previas = [p for p in e.get("PYTHONPATH", "").split(os.pathsep)
               if p and os.path.normcase(os.path.abspath(p)) != nuestra]
    e["PYTHONPATH"] = os.pathsep.join([SITIO, *previas])
    return e
