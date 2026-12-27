"""Motores complementarios: cerebros opcionales que el usuario activa y que se obtienen de su repositorio en GitHub.

Cada motor se desarrolla y versiona en su propio repositorio; aquí solo está cómo conseguirlo, cómo comprobar que
funciona y qué herramienta añade al agente. Sin activarlo, el agente funciona igual, sin esa herramienta.

Los marcados como predeterminados se activan al instalar el motor (`asegurar`), salvo que el usuario los haya
desactivado: esa decisión se respeta en las reinstalaciones. Además, al arrancar el agente se ACTUALIZAN en segundo plano
los ya activados cuya versión no sea la fijada aquí (`actualizar_instalados`): así una versión nueva de Aura no deja el
motor viejo hasta que alguien pulse «Instalar motor».

Uso: python -m agente.complementos [listar | asegurar | activar ID | desactivar ID] [--json] [--pausa]
"""
import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from . import ghidra_re, seguridad_re
from .config import RAIZ_INSTALACION, cargar

DIR = RAIZ_INSTALACION / "complementos"
UA = "AgenteLocal-complementos"
SIN_VENTANA = getattr(subprocess, "CREATE_NO_WINDOW", 0)
CATALOGO = {
    "sat-hibrido": {
        "nombre": "Sat-hibrido-rust",
        "repo": "https://github.com/yemsy26/Sat-hibrido-rust",
        "aporta": ("Resolvedor SAT y de restricciones lineales (CDCL con paridad GF(2), congruencia y ruptura de simetrías). "
                   "Añade la herramienta resolver_sat: sudokus, horarios, coloreado, asignaciones y "
                   "optimización con coste (.opb), con la solución comprobada contra el archivo."),
        "herramientas": ["resolver_sat"],
        "predeterminado": True,  # CPU, sin VRAM, 2 MB: vale la pena tenerlo siempre
        "version": "v0.2.5",  # fija: sus órdenes cambian entre versiones, y subirla es un cambio probado de Aura
        "ejecutable": "motor.exe",
        "variable": "AGENTE_SAT",  # si el usuario la define, usa su propio motor y no se toca el instalado
        "binario_release": "motor-x86_64-pc-windows-msvc.exe",  # con su .sha256 al lado en la release
        "usa": [{"nombre": "Chronos-VFS", "repo": "https://github.com/yemsy26/Chronos-VFS",
                 "papel": "anillo en memoria y compresión zstd para las trazas de prueba del resolvedor"}],
    },
}


# Ghidra va aparte (ghidra_re): son dos zip grandes y un venv, y se registra como servidor MCP. Aquí solo su ficha, para
# que salga en la misma lista de Aura. Nunca se activa solo ni se actualiza al arrancar.
GHIDRA = "ghidra"
FICHA_GHIDRA = {
    "nombre": "Ghidra (ingeniería inversa)",
    "repo": "https://github.com/NationalSecurityAgency/ghidra",
    "aporta": ("Analiza y descompila programas (.exe, .dll, .elf, .so) para que el agente entienda cómo funcionan sin su código. "
               "Úsalo solo con programas tuyos o que tengas permiso para analizar. Descarga unos 710 MB."),
    "herramientas": ["mcp ghidra"],
    "usa": [{"nombre": "pyghidra-mcp", "repo": "https://github.com/clearbluejar/pyghidra-mcp",
             "papel": "da al agente las herramientas de Ghidra"},
            {"nombre": "JDK 25 (Temurin)", "repo": "https://github.com/adoptium/temurin25-binaries",
             "papel": "el Java que necesita Ghidra"}],
}


def _ficha_ghidra() -> dict:
    try:
        e = ghidra_re.estado()
    except ValueError as err:  # mcp.json roto: la lista (y el SAT) se sigue viendo
        return {"id": GHIDRA, **FICHA_GHIDRA, "activo": False, "origen": str(err)}
    return {"id": GHIDRA, **FICHA_GHIDRA, "activo": e["activo"] and e["instalado"], "origen": "Ghidra 12.2 y JDK 25" if e["instalado"] else ""}


# Seguridad (análisis de seguridad / pentesting) también va aparte (seguridad_re): varios binarios y se registra
# como servidor MCP. Solo su ficha aquí, para que salga en la misma lista. Nunca se activa solo ni se actualiza al arrancar.
SEGURIDAD = "seguridad"
FICHA_SEGURIDAD = {
    "nombre": "Análisis de seguridad (pentesting)",
    "repo": "https://github.com/projectdiscovery",
    "aporta": ("Analiza la seguridad de sitios y aplicaciones propios o de un programa de bug bounty autorizado: "
               "puertos y servicios (nmap, si ya está en el sistema), sondeo HTTP, subdominios, rastreo de "
               "endpoints, vulnerabilidades conocidas (nuclei) e inyección SQL real (sqlmap). Solo contra sistemas "
               "con permiso. Descarga unos 95 MB."),
    "herramientas": ["mcp seguridad"],
    "usa": [{"nombre": "nuclei/httpx/subfinder/katana", "repo": "https://github.com/projectdiscovery",
             "papel": "escaneo de vulnerabilidades, sondeo HTTP, subdominios y rastreo de endpoints"},
            {"nombre": "ffuf", "repo": "https://github.com/ffuf/ffuf", "papel": "fuzzing de rutas y parámetros"},
            {"nombre": "sqlmap", "repo": "https://github.com/sqlmapproject/sqlmap", "papel": "inyección SQL real"}],
}


def _ficha_seguridad() -> dict:
    try:
        e = seguridad_re.estado()
    except ValueError as err:
        return {"id": SEGURIDAD, **FICHA_SEGURIDAD, "activo": False, "origen": str(err)}
    return {"id": SEGURIDAD, **FICHA_SEGURIDAD, "activo": e["activo"] and e["instalado"],
            "origen": f"nuclei/httpx/subfinder/katana/ffuf/sqlmap" if e["instalado"] else ""}


# Stratum-KV viaja dentro de Aura (agente/stratum_kv): no se descarga nada, activarlo solo enciende la memoria.
STRATUM = "stratum"
FICHA_STRATUM = {
    "nombre": "Memoria Stratum-KV",
    "repo": "https://github.com/yemsy26/Stratum-KV",
    "aporta": ("Guarda el texto exacto de la conversación (lo que pides, los archivos leídos y las salidas) y el agente lo "
               "recupera con la herramienta recordar. Solo CPU y ya viene con Aura: no descarga nada. Experimental: aún no "
               "se ha medido cuánto ayuda."),
    "herramientas": ["recordar"],
    "usa": [],
}


def stratum_activo(cfg: dict) -> bool:
    """Manda el botón de Aura; si nunca se ha pulsado, lo que diga agente.json (apagada de fábrica)."""
    return bool(_estado().get(STRATUM, {}).get("activo", cfg.get("memoria_stratum")))


def _cambiar_stratum(activo: bool) -> str:
    estado = _estado()
    estado[STRATUM] = {"activo": activo}
    _guardar(estado)
    return (f"Memoria Stratum-KV {'activada' if activo else 'desactivada'}. "
            "Cierra y vuelve a abrir Aura para que el agente lo note.")


def _ficha_stratum() -> dict:
    return {"id": STRATUM, **FICHA_STRATUM, "activo": stratum_activo(cargar()), "origen": "incluida en Aura (v0.1.0)"}


def _estado() -> dict:
    try:
        return json.loads((DIR / "estado.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _guardar(estado: dict) -> None:
    DIR.mkdir(parents=True, exist_ok=True)
    (DIR / "estado.json").write_text(json.dumps(estado, indent=1, ensure_ascii=False), encoding="utf-8")


def ruta(id_: str) -> Path | None:
    """Ejecutable del complemento si está activado y en su sitio; None si no."""
    if not _estado().get(id_, {}).get("activo"):
        return None
    exe = DIR / id_ / CATALOGO[id_]["ejecutable"]
    return exe if exe.is_file() else None


def listar() -> list[dict]:
    estado = _estado()
    return [{"id": i, **{k: c[k] for k in ("nombre", "repo", "aporta", "herramientas", "usa")},
             "activo": ruta(i) is not None, "origen": estado.get(i, {}).get("origen", "")} for i, c in CATALOGO.items()
            ] + [_ficha_stratum(), _ficha_ghidra(), _ficha_seguridad()]


def _descargar(url: str) -> bytes:
    pedido = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(pedido, timeout=60) as r:  # solo URLs del catálogo y de sus releases
        return r.read()


def _desde_release(c: dict, destino: Path) -> str | None:
    """Binario de la versión fijada en el catálogo; None si no está publicada con ese archivo."""
    api = c["repo"].replace("https://github.com/", "https://api.github.com/repos/") + f"/releases/tags/{c['version']}"
    try:
        release = json.loads(_descargar(api))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise
    archivos = {a["name"]: a["browser_download_url"] for a in release.get("assets", [])}
    nombre = c["binario_release"]
    if nombre not in archivos or f"{nombre}.sha256" not in archivos:
        return None
    esperado = _descargar(archivos[f"{nombre}.sha256"]).decode("utf-8", "replace").split()[0].lower()
    datos = _descargar(archivos[nombre])
    if hashlib.sha256(datos).hexdigest() != esperado:
        raise RuntimeError(f"La SHA-256 de {nombre} no coincide con la publicada: no se instala.")
    destino.write_bytes(datos)
    return f"versión {release.get('tag_name', '?')} de {c['repo']}"


def _probar(exe: Path) -> None:
    """Debe decir satisfacible (10), insatisfacible (20) y óptimo (30) en tres problemas conocidos."""
    with tempfile.TemporaryDirectory(prefix="complemento_prueba_") as tmp:
        for nombre, texto, esperado in (("f.cnf", "p cnf 2 2\n1 2 0\n-1 0\n", 10), ("f.cnf", "p cnf 1 2\n1 0\n-1 0\n", 20),
                                        ("f.opb", "min: +1 x1 ;\n+1 x1 +1 x2 >= 1 ;\n", 30)):
            f = Path(tmp) / nombre
            f.write_text(texto, encoding="utf-8")
            r = subprocess.run([str(exe), "solve", str(f), "--no-verify", "--timeout", "20"], capture_output=True, timeout=60,
                               creationflags=SIN_VENTANA, check=False)
            if r.returncode != esperado:
                raise RuntimeError(f"{exe.name} no funciona: devolvió {r.returncode} y se esperaba {esperado}.")


def activar(id_: str, aviso=print) -> str:
    if id_ == STRATUM:
        return _cambiar_stratum(True)
    if id_ == GHIDRA:
        return ghidra_re.activar(aviso)
    if id_ == SEGURIDAD:
        return seguridad_re.activar(aviso)
    if id_ not in CATALOGO:
        raise ValueError(f"No existe el complemento '{id_}'. Disponibles: {', '.join(CATALOGO)}")
    c = CATALOGO[id_]
    carpeta = DIR / id_
    carpeta.mkdir(parents=True, exist_ok=True)
    nuevo = carpeta / (c["ejecutable"] + ".nuevo")
    aviso(f"Descargando {c['nombre']} {c['version']} de GitHub ...")
    origen = _desde_release(c, nuevo)
    if not origen:
        raise RuntimeError(f"La versión {c['version']} de {c['repo']} no está publicada con {c['binario_release']}.")
    _probar(nuevo)
    os.replace(nuevo, carpeta / c["ejecutable"])
    estado = _estado()
    estado[id_] = {"activo": True, "origen": origen, "version": c["version"], "fecha": time.strftime("%Y-%m-%d %H:%M"),
                   "sha256": hashlib.sha256((carpeta / c["ejecutable"]).read_bytes()).hexdigest()}
    _guardar(estado)
    return f"{c['nombre']} activado ({origen}). Herramientas nuevas del agente: {', '.join(c['herramientas'])}."


def asegurar(aviso=print) -> list[str]:
    """Activa los predeterminados que nunca se han configurado o cuya versión no es la del catálogo. Nunca falla: sin red,
    el motor sigue funcionando sin ellos y se pueden activar después desde Aura."""
    estado, mensajes = _estado(), []
    for id_, c in CATALOGO.items():
        if not c.get("predeterminado"):
            continue
        if id_ in estado and (not estado[id_].get("activo") or (ruta(id_) and estado[id_].get("version") == c["version"])):
            mensajes.append(f"{c['nombre']}: {'activo' if ruta(id_) else 'desactivado por el usuario'}.")
            continue
        try:
            mensajes.append(activar(id_, aviso))
        except (RuntimeError, ValueError, OSError, subprocess.SubprocessError) as e:
            mensajes.append(f"{c['nombre']} no se pudo activar ahora ({e}). Actívalo después en Aura: Configuración "
                            "→ Motor → Motores complementarios.")
    return mensajes


CANDADO = "actualizando.lock"
CANDADO_VIEJO_S = 600  # un candado de más de 10 minutos es de un proceso que murió


def _tomar_candado(candado: Path) -> bool:
    """Un solo agente a la vez descarga e instala (dos proyectos abiertos arrancan casi juntos)."""
    try:
        if candado.exists() and time.time() - candado.stat().st_mtime > CANDADO_VIEJO_S:
            candado.unlink(missing_ok=True)
        os.close(os.open(candado, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
        return True
    except OSError:
        return False


def actualizar_instalados() -> list[str]:
    """Al arrancar el agente: actualiza los complementos YA activados cuya versión no es la fijada en el catálogo.

    No activa los que nunca se configuraron ni los que el usuario desactivó, respeta la variable de entorno que sustituye
    al ejecutable (AGENTE_SAT) y nunca lanza ni escribe en stdout (en `--json` son eventos). Sin red, con una suma distinta,
    con un 404 o con el ejecutable en uso se queda con el anterior, que sigue activo, y reintenta en el próximo arranque.
    Devuelve lo actualizado."""
    hechos = []
    for id_, c in CATALOGO.items():
        e = _estado().get(id_)
        if not e or not e.get("activo") or ruta(id_) is None or e.get("version") == c["version"]:
            continue
        if c.get("variable") and os.environ.get(c["variable"]):
            continue
        candado = DIR / id_ / CANDADO
        if not _tomar_candado(candado):
            continue
        try:
            hechos.append(activar(id_, aviso=lambda _: None))
        except Exception:  # red, 404, suma, motor que no pasa la prueba, ejecutable en uso: se queda con el anterior
            (DIR / id_ / (c["ejecutable"] + ".nuevo")).unlink(missing_ok=True)
        finally:
            candado.unlink(missing_ok=True)
    return hechos


def actualizar_en_segundo_plano() -> threading.Thread:
    """Lanza `actualizar_instalados` sin retrasar el arranque; el hilo no impide salir."""
    hilo = threading.Thread(target=actualizar_instalados, name="actualizar-complementos", daemon=True)
    hilo.start()
    return hilo


def desactivar(id_: str) -> str:
    if id_ == STRATUM:
        return _cambiar_stratum(False)
    if id_ == GHIDRA:
        return ghidra_re.desactivar()
    if id_ == SEGURIDAD:
        return seguridad_re.desactivar()
    if id_ not in CATALOGO:
        raise ValueError(f"No existe el complemento '{id_}'.")
    estado = _estado()
    if id_ in estado:
        estado[id_]["activo"] = False
        _guardar(estado)
    return f"{CATALOGO[id_]['nombre']} desactivado: el agente deja de usar {', '.join(CATALOGO[id_]['herramientas'])}."


def main() -> int:
    for flujo in (sys.stdout, sys.stderr):  # tildes en el JSON aunque la salida vaya a una tubería
        flujo.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="Motores complementarios del agente")
    ap.add_argument("accion", choices=["listar", "asegurar", "actualizar", "activar", "desactivar"])
    ap.add_argument("id", nargs="?")
    ap.add_argument("--json", action="store_true", help="salida JSON (para Aura)")
    ap.add_argument("--pausa", action="store_true", help="espera Intro al terminar (consola de Aura)")
    a = ap.parse_args()
    codigo = 0
    try:
        if a.accion == "listar":
            datos = listar()
            print(json.dumps(datos, ensure_ascii=False) if a.json else "\n".join(
                f"{'[activo] ' if d['activo'] else '[ -- ]   '}{d['id']}: {d['nombre']} — {d['repo']}" for d in datos))
        elif a.accion == "asegurar":
            mensajes = asegurar(aviso=(lambda _: None) if a.json else print)
            print(json.dumps(listar(), ensure_ascii=False) if a.json else "\n".join(f"[info] {m}" for m in mensajes))
        elif a.accion == "actualizar":  # al abrir Aura: pone los instalados en la versión del catálogo
            mensajes = actualizar_instalados()
            print(json.dumps(listar(), ensure_ascii=False) if a.json else "\n".join(f"[info] {m}" for m in mensajes))
        elif not a.id:
            ap.error("falta el ID del complemento")
        else:
            texto = activar(a.id) if a.accion == "activar" else desactivar(a.id)
            print(json.dumps(listar(), ensure_ascii=False) if a.json else f"[OK] {texto}")
    except (RuntimeError, ValueError, OSError, subprocess.SubprocessError) as e:
        print(f"[ERROR] {e}", file=sys.stderr if a.json else sys.stdout)
        codigo = 1
    if a.pausa:
        input("\nPulsa Intro para cerrar esta ventana...")
    return codigo


if __name__ == "__main__":
    sys.exit(main())
