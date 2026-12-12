"""Ingeniería inversa con Ghidra (opcional): Ghidra + JDK 25 + pyghidra-mcp, instalados aparte y registrados como servidor MCP «ghidra».

Medido (m4294/m4295, retos propios, Qwen4 en Basalt): con Ghidra los modelos resuelven más retos difíciles y en menos tiempo.
Sin activarlo, Aura funciona igual. Se instala bajo <instalación>/complementos/ghidra (~1 GB) y no toca nada fuera de ahí salvo
la entrada «ghidra» de mcp.json. Ghidra se ejecuta con un perfil de usuario aislado (home/), así no escribe en %APPDATA%.
Descargas fijadas con su SHA-256: si no coincide, no se instala. AGENTE_RE_CACHE = carpeta con los zip ya descargados.

Uso: python -m agente.ghidra_re [estado | activar | desactivar] [--json]
"""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

from .config import RAIZ_INSTALACION
from .extensiones import guardar_mcp, leer_mcp

DIR = RAIZ_INSTALACION / "complementos" / "ghidra"
NOMBRE = "ghidra"
UA = "AgenteLocal-ghidra"
SIN_VENTANA = getattr(subprocess, "CREATE_NO_WINDOW", 0)
GHIDRA = {"archivo": "ghidra_12.2_PUBLIC_20261016.zip", "carpeta": "ghidra_12.2_PUBLIC", "bytes": 569712708,
          "url": "https://github.com/NationalSecurityAgency/ghidra/releases/download/Ghidra_12.2_build/ghidra_12.2_PUBLIC_20261016.zip",
          "sha256": "2c2cd776db3c1f6a097ba418922378ac3649cadd5e844a6f5f088ae628a7be67"}
JDK = {"archivo": "OpenJDK25U-jdk_x64_windows_hotspot_25.0.5.1_2.zip", "carpeta": "jdk-25.0.5.1+2", "bytes": 141295462,
       "url": "https://github.com/adoptium/temurin25-binaries/releases/download/jdk-25.0.5.1%2B2/"
              "OpenJDK25U-jdk_x64_windows_hotspot_25.0.5.1_2.zip",
       "sha256": "849d380ab0a64d9098e7d3a2de28beb73841c3b255c8284f019ccd8748c5eb5b"}
PAQUETE = "pyghidra-mcp==0.3.0"
CUANDO = {"archivos": ["*.exe", "*.dll", "*.elf", "*.so"],
          "palabras": ["ingenieria inversa", "descompil", "binario", "ejecutable", "desensambl", "crackme"]}


def _sha256(ruta: Path) -> str:
    h = hashlib.sha256()
    with ruta.open("rb") as f:
        for bloque in iter(lambda: f.read(1 << 20), b""):
            h.update(bloque)
    return h.hexdigest()


def _obtener(d: dict, aviso) -> Path:
    """Zip verificado: de AGENTE_RE_CACHE si ya está, y si no lo descarga a descargas/."""
    for base in filter(None, (os.environ.get("AGENTE_RE_CACHE"), str(DIR / "descargas"))):
        f = Path(base) / d["archivo"]
        if f.is_file() and f.stat().st_size == d["bytes"] and _sha256(f) == d["sha256"]:
            return f
    destino = DIR / "descargas"
    destino.mkdir(parents=True, exist_ok=True)
    f, parcial = destino / d["archivo"], destino / (d["archivo"] + ".parcial")
    aviso(f"Descargando {d['archivo']} ({d['bytes'] // 1_000_000} MB) ...")
    with urllib.request.urlopen(urllib.request.Request(d["url"], headers={"User-Agent": UA}), timeout=120) as r, \
            parcial.open("wb") as out:
        shutil.copyfileobj(r, out, 1 << 20)
    if _sha256(parcial) != d["sha256"]:
        parcial.unlink(missing_ok=True)
        raise RuntimeError(f"La SHA-256 de {d['archivo']} no coincide con la esperada: no se instala.")
    parcial.replace(f)
    return f


def _extraer(zip_: Path, destino: Path, carpeta: str) -> Path:
    """Descomprime en una carpeta temporal y la renombra al final: nunca queda a medias. Rechaza rutas fuera del destino."""
    final = destino / carpeta
    if final.is_dir():
        return final
    tmp = destino / (carpeta + ".tmp")
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    with zipfile.ZipFile(zip_) as z:
        for n in z.namelist():
            if not (tmp / n).resolve().is_relative_to(tmp.resolve()):
                raise RuntimeError(f"{zip_.name} trae una ruta fuera de la carpeta: {n}")
        z.extractall(tmp)
    (tmp / carpeta).replace(final)
    shutil.rmtree(tmp, ignore_errors=True)
    return final


def _crear_venv(venv: Path, aviso) -> Path:
    exe = venv / "Scripts" / "pyghidra-mcp.exe"
    if exe.is_file():
        return exe
    aviso(f"Instalando {PAQUETE} ...")
    uv = shutil.which("uv")
    py = venv / "Scripts" / "python.exe"
    if uv:
        pasos = [[uv, "venv", "--python", "3.12", str(venv)], [uv, "pip", "install", "--python", str(py), PAQUETE]]
    else:
        pasos = [[sys.executable, "-m", "venv", str(venv)], [str(py), "-m", "pip", "install", PAQUETE]]
    for p in pasos:
        r = subprocess.run(p, capture_output=True, text=True, creationflags=SIN_VENTANA, check=False, timeout=900)
        if r.returncode:
            raise RuntimeError(f"{' '.join(p[:3])} falló: {(r.stderr or r.stdout)[-300:]}")
    if not exe.is_file():
        raise RuntimeError("pyghidra-mcp no quedó instalado.")
    return exe


def definicion(raiz: Path | None = None) -> dict:
    """Entrada del servidor para mcp.json (rutas con / para que valgan igual en JSON)."""
    d = Path(raiz) if raiz else DIR
    p = lambda *x: str(d.joinpath(*x)).replace("\\", "/")  # noqa: E731
    jdk = p("jdk", JDK["carpeta"])
    return {"command": p("venv", "Scripts", "pyghidra-mcp.exe"),
            "args": ["--project-path", p("proyectos"), "--wait-for-analysis"],
            "env": {"JAVA_HOME": jdk, "GHIDRA_INSTALL_DIR": p("ghidra", GHIDRA["carpeta"]), "USERPROFILE": p("home"),
                    "APPDATA": p("home", "AppData", "Roaming"), "LOCALAPPDATA": p("home", "AppData", "Local")},
            "confirmar": False,  # el usuario lo activó a propósito; solo lee los binarios y escribe en su propio proyecto
            "cuando": CUANDO}


def estado(raiz: Path | None = None) -> dict:
    mcp = leer_mcp(RAIZ_INSTALACION).get("mcpServers", {}).get(NOMBRE)
    instalado = (DIR / "venv" / "Scripts" / "pyghidra-mcp.exe").is_file() and (DIR / "ghidra" / GHIDRA["carpeta"]).is_dir() \
        and (DIR / "jdk" / JDK["carpeta"]).is_dir()
    return {"id": NOMBRE, "instalado": instalado, "activo": bool(mcp) and not (mcp or {}).get("disabled"),
            "tamano_mb": (GHIDRA["bytes"] + JDK["bytes"]) // 1_000_000,
            "aporta": "Descompilar y analizar binarios con Ghidra: el agente lee el código C de las funciones, sus llamadas y cadenas."}


def activar(aviso=print) -> str:
    DIR.mkdir(parents=True, exist_ok=True)
    for d, sub in ((GHIDRA, "ghidra"), (JDK, "jdk")):
        (DIR / sub).mkdir(exist_ok=True)
        _extraer(_obtener(d, aviso), DIR / sub, d["carpeta"])
    for sub in ("home/AppData/Roaming", "home/AppData/Local", "proyectos"):
        (DIR / sub).mkdir(parents=True, exist_ok=True)
    _crear_venv(DIR / "venv", aviso)
    datos = leer_mcp(RAIZ_INSTALACION)
    servidores = datos.setdefault("mcpServers", {})
    previo = servidores.get(NOMBRE)
    if previo and not previo.get("_aura"):
        raise RuntimeError("Ya hay un servidor «ghidra» tuyo en mcp.json: no lo piso. Quítalo o renómbralo y repite.")
    servidores[NOMBRE] = {**definicion(), "_aura": True}  # _aura: lo puso Aura (se puede quitar/reemplazar sin pisar uno del usuario)
    guardar_mcp(RAIZ_INSTALACION, datos)
    return "Ghidra activado: el agente lo ofrece cuando la tarea trata de binarios o ingeniería inversa."


def desactivar() -> str:
    datos = leer_mcp(RAIZ_INSTALACION)
    s = datos.get("mcpServers", {}).get(NOMBRE)
    if s and s.get("_aura"):
        del datos["mcpServers"][NOMBRE]
        guardar_mcp(RAIZ_INSTALACION, datos)
    return "Ghidra desactivado (los archivos instalados se quedan; se vuelve a activar sin descargar)."


def main() -> int:
    for flujo in (sys.stdout, sys.stderr):
        flujo.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="Ingeniería inversa con Ghidra (opcional)")
    ap.add_argument("accion", choices=["estado", "activar", "desactivar"])
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    try:
        texto = activar(aviso=(lambda _: None) if a.json else print) if a.accion == "activar" \
            else desactivar() if a.accion == "desactivar" else ""
    except (RuntimeError, ValueError, OSError, subprocess.SubprocessError) as e:
        print(f"[ERROR] {e}", file=sys.stderr if a.json else sys.stdout)
        return 1
    print(json.dumps(estado(), ensure_ascii=False) if a.json else (f"[OK] {texto}" if texto else json.dumps(estado(), ensure_ascii=False)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
