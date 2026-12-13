"""Análisis de seguridad (opcional): nuclei, httpx, subfinder, katana, ffuf y sqlmap, instalados aparte y registrados
como servidor MCP «seguridad». Son herramientas de pentesting con autores y mantenimiento propios (ProjectDiscovery,
ffuf, sqlmap): cada una individual y sin denuncias de uso malicioso masivo, a diferencia de frameworks como ARTEX
(ver ARQUITECTURA.md: ese se descartó por estar activamente armado por atacantes reales y tener un RCE conocido).

Solo para sistemas propios o programas de bug bounty con permiso. Sin activarlo, Aura funciona igual. Se instala bajo
<instalación>/complementos/seguridad (~140 MB) y no toca nada fuera de ahí salvo la entrada «seguridad» de mcp.json.
Las herramientas se ejecutan con un perfil de usuario aislado (home/), así no escriben en %APPDATA%. nmap no se
descarga: necesita instalar Npcap con permisos de administrador, así que si está en el PATH del sistema se ofrece,
y si no, no. Descargas fijadas con su SHA-256: si no coincide, no se instala. AGENTE_RE_CACHE = carpeta con los zip
ya descargados (la misma que usa ghidra_re).

Uso: python -m agente.seguridad_re [estado | activar | desactivar] [--json]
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

DIR = RAIZ_INSTALACION / "complementos" / "seguridad"
NOMBRE = "seguridad"
UA = "AgenteLocal-seguridad"
SIN_VENTANA = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# Binarios Go (ProjectDiscovery + ffuf): un .exe suelto en la raíz del zip de Windows amd64.
HERRAMIENTAS = {
    "nuclei": {"archivo": "nuclei_3.11.1_windows_amd64.zip", "exe": "nuclei.exe", "bytes": 46067128,
               "sha256": "bb6cb9ff8939b753f6fcab06fd30a15f5bc61d8382a597871334c007a85ff9d2", "version": "v3.11.1",
               "url": "https://github.com/projectdiscovery/nuclei/releases/download/v3.11.1/nuclei_3.11.1_windows_amd64.zip"},
    "httpx": {"archivo": "httpx_1.13.1_windows_amd64.zip", "exe": "httpx.exe", "bytes": 18566774,
              "sha256": "fcc86df0f8d72e98c9e14f2c43f8022f947edf08e90885124b1af04add69605e", "version": "v1.13.1",
              "url": "https://github.com/projectdiscovery/httpx/releases/download/v1.13.1/httpx_1.13.1_windows_amd64.zip"},
    "subfinder": {"archivo": "subfinder_2.17.0_windows_amd64.zip", "exe": "subfinder.exe", "bytes": 10578907,
                  "sha256": "a3fd612928d591fb31c1e59a2e06055e364421ba32251e553073f5673a2d3103", "version": "v2.17.0",
                  "url": "https://github.com/projectdiscovery/subfinder/releases/download/v2.17.0/subfinder_2.17.0_windows_amd64.zip"},
    "katana": {"archivo": "katana_1.9.0_windows_amd64.zip", "exe": "katana.exe", "bytes": 16664976,
               "sha256": "9e74ba15955c6dcff1548d027f0b2bbad9addffba2c6817cc2a237754d6e62bd", "version": "v1.9.0",
               "url": "https://github.com/projectdiscovery/katana/releases/download/v1.9.0/katana_1.9.0_windows_amd64.zip"},
    "ffuf": {"archivo": "ffuf_2.3.0_windows_amd64.zip", "exe": "ffuf.exe", "bytes": 4497208,
             "sha256": "091c8a22d0c7fbe07d343b3ae2c213dbd37b38a8a2ed40631fcd3128ea1764fb", "version": "v2.3.0",
             "url": "https://github.com/ffuf/ffuf/releases/download/v2.3.0/ffuf_2.3.0_windows_amd64.zip"},
}
# sqlmap es un script Python puro (sin binario de Windows): se baja el código fuente de la etiqueta.
SQLMAP = {"archivo": "sqlmap-1.10.zip", "carpeta": "sqlmap-1.10", "bytes": 7550854,
          "sha256": "97b8fe8e06ed8b6c75c234f111393bae79e2c3d3283c086351354716277dfff1", "version": "1.10",
          "url": "https://github.com/sqlmapproject/sqlmap/archive/refs/tags/1.10.zip"}
TAMANO_MB = (sum(h["bytes"] for h in HERRAMIENTAS.values()) + SQLMAP["bytes"]) // 1_000_000
CUANDO = {"palabras": ["pentest", "bug bounty", "bugbounty", "vulnerabilidad web", "analisis de seguridad",
                       "escaneo de puertos", "inyeccion sql", "sqli", "fuzzing web", "subdominios", "nuclei",
                       "sqlmap", "httpx", "subfinder", "katana", "ffuf", "owasp", "recon web"]}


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


def _extraer_exe(zip_: Path, nombre_exe: str, destino: Path) -> None:
    """Saca solo nombre_exe de la raíz del zip a destino (rechaza rutas fuera o con subcarpetas)."""
    with zipfile.ZipFile(zip_) as z:
        if nombre_exe not in z.namelist():
            raise RuntimeError(f"{zip_.name} no trae {nombre_exe}.")
        tmp = destino.with_suffix(".nuevo")
        with z.open(nombre_exe) as origen, tmp.open("wb") as out:
            shutil.copyfileobj(origen, out)
    tmp.replace(destino)


def _extraer_carpeta(zip_: Path, destino: Path, carpeta: str) -> Path:
    """Como ghidra_re._extraer: descomprime en una carpeta temporal y la renombra al final; rechaza zip-slip."""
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


def nmap_detectado() -> str:
    """Ruta de nmap si ya está instalado en el sistema (necesita Npcap con permisos de administrador: no se instala
    desde aquí); "" si no está."""
    return shutil.which("nmap") or ""


def definicion(raiz: Path | None = None) -> dict:
    """Entrada del servidor para mcp.json (rutas con / para que valgan igual en JSON)."""
    d = Path(raiz) if raiz else DIR
    p = lambda *x: str(d.joinpath(*x)).replace("\\", "/")  # noqa: E731
    entorno = {h: p("bin", c["exe"]) for h, c in HERRAMIENTAS.items()}
    entorno["SQLMAP_PY"] = p("sqlmap", SQLMAP["carpeta"], "sqlmap.py")
    entorno["PYTHON_EXE"] = sys.executable.replace("\\", "/")
    entorno["NMAP_EXE"] = nmap_detectado().replace("\\", "/")
    entorno.update({"USERPROFILE": p("home"), "APPDATA": p("home", "AppData", "Roaming"),
                     "LOCALAPPDATA": p("home", "AppData", "Local")})
    return {"command": sys.executable.replace("\\", "/"), "args": ["-m", "agente.seguridad_mcp"],
            "env": {k.upper(): v for k, v in entorno.items()},
            "cwd": p(),  # irrelevante aquí: lo pone activar() como RAIZ_INSTALACION
            "cuando": CUANDO}


def estado(raiz: Path | None = None) -> dict:
    mcp = leer_mcp(RAIZ_INSTALACION).get("mcpServers", {}).get(NOMBRE)
    instalado = all((DIR / "bin" / c["exe"]).is_file() for c in HERRAMIENTAS.values()) and \
        (DIR / "sqlmap" / SQLMAP["carpeta"] / "sqlmap.py").is_file()
    return {"id": NOMBRE, "instalado": instalado, "activo": bool(mcp) and not (mcp or {}).get("disabled"),
            "tamano_mb": TAMANO_MB, "nmap": bool(nmap_detectado()),
            "aporta": "Analizar la seguridad de sitios y aplicaciones propios o de un programa de bug bounty autorizado: "
                      "puertos y servicios (nmap, si ya está instalado), sondeo HTTP, subdominios, rastreo de "
                      "endpoints, vulnerabilidades conocidas (nuclei) e inyección SQL real (sqlmap)."}


def activar(aviso=print) -> str:
    DIR.mkdir(parents=True, exist_ok=True)
    (DIR / "bin").mkdir(exist_ok=True)
    for nombre, c in HERRAMIENTAS.items():
        destino = DIR / "bin" / c["exe"]
        if not destino.is_file():
            _extraer_exe(_obtener(c, aviso), c["exe"], destino)
    (DIR / "sqlmap").mkdir(exist_ok=True)
    _extraer_carpeta(_obtener(SQLMAP, aviso), DIR / "sqlmap", SQLMAP["carpeta"])
    for sub in ("home/AppData/Roaming", "home/AppData/Local"):
        (DIR / sub).mkdir(parents=True, exist_ok=True)
    datos = leer_mcp(RAIZ_INSTALACION)
    servidores = datos.setdefault("mcpServers", {})
    previo = servidores.get(NOMBRE)
    if previo and not previo.get("_aura"):
        raise RuntimeError("Ya hay un servidor «seguridad» tuyo en mcp.json: no lo piso. Quítalo o renómbralo y repite.")
    d = definicion()
    d["cwd"] = str(RAIZ_INSTALACION).replace("\\", "/")
    servidores[NOMBRE] = {**d, "_aura": True}
    guardar_mcp(RAIZ_INSTALACION, datos)
    return ("Análisis de seguridad activado: el agente lo ofrece solo cuando pidas expresamente revisar la "
            "seguridad de un sistema tuyo o de un programa de bug bounty con permiso.")


def desactivar() -> str:
    datos = leer_mcp(RAIZ_INSTALACION)
    s = datos.get("mcpServers", {}).get(NOMBRE)
    if s and s.get("_aura"):
        del datos["mcpServers"][NOMBRE]
        guardar_mcp(RAIZ_INSTALACION, datos)
    return "Análisis de seguridad desactivado (los archivos instalados se quedan; se vuelve a activar sin descargar)."


def main() -> int:
    for flujo in (sys.stdout, sys.stderr):
        flujo.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="Análisis de seguridad (opcional)")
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
