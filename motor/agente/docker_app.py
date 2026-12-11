"""Docker instalado pero cerrado: con permiso del usuario, abrir Docker Desktop y esperar a que responda."""

from __future__ import annotations

import os
import re
import subprocess
import time
from pathlib import Path

from . import ecosistemas

ESPERA, PAUSA = 180, 3  # segundos: un arranque en frío tarda más de un minuto
MOTIVO = "abrir Docker Desktop, que está instalado pero cerrado"

# docker en posición de orden (al principio o tras && || ; | ( ), con o sin ruta; no «pip install docker».
USA = re.compile(r"""(?ix) (?:^|[&|;\n]|(?<![^\s&|])\() \s* @? (?:call\s+)? ["']? (?:[^"'&|;\s]*[\\/])? docker(?:-compose)? (?:\.exe)? ["']? (?=\s|$|[&|;)])""")
# Solo estas necesitan el servicio: «docker --version» o «docker compose config» funcionan con Docker cerrado.
SIN_SERVICIO = re.compile(r"(?i)docker(?:\.exe)?[\"']?\s+(--version|--help|-v|help|version|context|login|logout|compose\s+(config|version))\b")


def usa_docker(comando: str) -> bool:
    return bool(USA.search(comando)) and not SIN_SERVICIO.search(comando)


def repetible(comando: str) -> bool:
    """El motor solo repite lo que es llamar a docker: «migrar && docker compose up» no se ejecuta dos veces."""
    limpio = comando.replace("2>&1", "")
    partes = [p.strip() for p in re.split(r"&&|\|\||[&|;]", limpio) if p.strip()]
    return ">" not in limpio and all(USA.match(p) or re.match(r"(?i)(cd|findstr)\b", p) for p in partes)


def programa() -> Path | None:
    """Docker Desktop de la carpeta de instalación del sistema; nunca uno que venga con el proyecto."""
    base = os.environ.get("ProgramFiles")
    ruta = Path(base) / "Docker" / "Docker" / "Docker Desktop.exe" if base else None
    return ruta if ruta and ruta.is_file() else None


def lanzar(ruta: Path) -> None:
    """Lo abre el Explorador: así no cuelga de los procesos del agente y no se cierra con la tarea ni con «Detener»."""
    explorador = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "explorer.exe"
    subprocess.Popen([str(explorador), str(ruta)])


def abrir(avisar=None) -> str:
    """'' cuando Docker ya responde; si no, qué decirle al modelo."""
    ruta = programa()
    if not ruta:
        return ("Docker no está en marcha y no encuentro Docker Desktop en este equipo. "
                "Pide al usuario que arranque Docker.")
    if avisar:
        avisar("Abriendo Docker Desktop; puede tardar un par de minutos…")
    try:
        lanzar(ruta)
    except OSError as e:
        return f"No pude abrir Docker Desktop ({e}). Pide al usuario que lo abra."
    limite = time.monotonic() + ESPERA
    while time.monotonic() < limite:
        if ecosistemas.docker_activo():
            return ""
        time.sleep(PAUSA)
    return (f"He abierto Docker Desktop pero no ha respondido en {ESPERA} s. Pide al usuario que mire su ventana "
            "(puede pedir iniciar sesión o aceptar algo) y vuelve a intentarlo cuando esté en marcha.")
