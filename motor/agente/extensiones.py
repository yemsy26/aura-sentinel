"""Servidores MCP y skills del usuario, gestionados desde Configuración del IDE (en vez de editar mcp.json y skills/ a mano).

`python -m agente.extensiones <acción> [nombre] --json` (datos nuevos por stdin, en JSON). Escribe SOLO <instalación>/mcp.json y
<instalación>/skills: lo mismo que el motor ya lee y nada de la carpeta del proyecto. Un servidor MCP es un programa que se
ejecuta: por eso el IDE pide confirmación mostrando la orden completa antes de llamar a `mcp-agregar`. Los valores de `env`
(llaves, tokens) se guardan pero nunca se devuelven.
"""
import argparse
import json
import re
import sys
from pathlib import Path

from .config import RAIZ_INSTALACION
from .conocimiento import descripcion_skill, leer_skill

NOMBRE_MCP = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")  # sin «__»: el nombre de cada herramienta es servidor__herramienta
NOMBRE_SKILL = re.compile(r"[a-z0-9][a-z0-9.-]{0,39}")  # el mismo patrón que conocimiento._skill
MAX_SKILL = 20_000
APAGADOS = "_desactivados"  # los skills desactivados se apartan aquí; conocimiento no mira dentro

# Servidores de referencia del proyecto MCP: sirven de punto de partida. Necesitan npx (Node) o uvx (uv) instalado.
CATALOGO = [
    {"nombre": "context7", "command": "npx", "args": ["-y", "@upstash/context7-mcp"],
     "aporta": "Documentación actualizada de librerías y frameworks: evita APIs inventadas o antiguas.", "requiere": "npx",
     "cuando": {"palabras": ["libreria", "framework", "documentacion", "api de", "react", "django", "flask", "fastapi", "vue",
                              "angular", "next", "tailwind", "pandas", "numpy", "sdk"]}},
    {"nombre": "playwright", "command": "npx", "args": ["-y", "@playwright/mcp@latest"],
     "aporta": "Maneja un navegador real: abrir páginas, pulsar, rellenar formularios y comprobar una web.", "requiere": "npx",
     "cuando": {"palabras": ["navegador", "pagina web", "formulario", "scraping", "playwright", "e2e", "captura de pantalla"]}},
    {"nombre": "memoria", "command": "npx", "args": ["-y", "@modelcontextprotocol/server-memory"],
     "aporta": "Grafo de conocimiento persistente: el agente recuerda entidades y relaciones entre tareas.", "requiere": "npx",
     "cuando": {"palabras": ["recuerda", "recordar", "memoria", "de ahora en adelante", "preferencia"]}},
    {"nombre": "pensamiento", "command": "npx", "args": ["-y", "@modelcontextprotocol/server-sequential-thinking"],
     "aporta": "Razonamiento paso a paso con revisión: útil en problemas largos o de depuración difícil.", "requiere": "npx",
     "cuando": {"palabras": ["depura", "depurar", "causa raiz", "arquitectura", "disena", "planifica", "dificil"]}},
    {"nombre": "web", "command": "uvx", "args": ["mcp-server-fetch"],
     "aporta": "Descarga una página web y la convierte a texto para que el agente la lea.", "requiere": "uvx",
     "cuando": {"palabras": ["http", "url", "enlace", "descarga la pagina"]}},
    {"nombre": "git", "command": "uvx", "args": ["mcp-server-git"],
     "aporta": "Historial, diferencias y ramas de un repositorio Git.", "requiere": "uvx",
     "cuando": {"palabras": ["commit", "rama", "merge", "historial", "diff"], "archivos": [".git"]}},
    {"nombre": "hora", "command": "uvx", "args": ["mcp-server-time"],
     "aporta": "Hora actual y conversión entre zonas horarias.", "requiere": "uvx",
     "cuando": {"palabras": ["zona horaria", "huso", "que hora"]}},
]
MODOS = ("siempre", "auto")  # auto: según la tarea (seleccion.py); siempre: en todas


def _raiz(raiz: Path | None) -> Path:
    return raiz or RAIZ_INSTALACION


def _leer_mcp(raiz: Path) -> dict:
    archivo = raiz / "mcp.json"
    if not archivo.is_file():
        return {}
    try:
        datos = json.loads(archivo.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as e:
        raise ValueError(f"mcp.json no se puede leer ({type(e).__name__}); arréglalo o bórralo a mano antes de seguir: "
                         "no lo sobrescribo para no perder lo que haya.") from e
    if not isinstance(datos, dict) or not isinstance(datos.get("mcpServers", {}), dict):
        raise ValueError("mcp.json no tiene el formato {\"mcpServers\": {...}}; arréglalo a mano.")  # noqa: TRY004
    return datos


def _guardar_mcp(raiz: Path, datos: dict) -> None:
    archivo = raiz / "mcp.json"
    temporal = archivo.with_name("mcp.json.tmp")
    temporal.write_text(json.dumps(datos, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    temporal.replace(archivo)  # el archivo nunca queda a medias


def _nombre_mcp(nombre: str) -> str:
    if not isinstance(nombre, str) or not NOMBRE_MCP.fullmatch(nombre):
        raise ValueError("Nombre de servidor no válido: minúsculas, números y guiones (máximo 40, sin «__»).")
    return nombre


def _nombre_skill(nombre: str) -> str:
    if not isinstance(nombre, str) or not NOMBRE_SKILL.fullmatch(nombre):
        raise ValueError("Nombre de skill no válido: minúsculas, números, puntos y guiones (máximo 40).")
    return nombre


def mcp_agregar(definicion: dict, raiz: Path | None = None) -> None:
    """definicion = {nombre, command, args: [..], env: {..}}. Falla si el nombre ya existe (no pisa lo del usuario)."""
    raiz = _raiz(raiz)
    nombre = _nombre_mcp(definicion.get("nombre"))
    comando, args, env = definicion.get("command"), definicion.get("args", []), definicion.get("env", {})
    if not isinstance(comando, str) or not comando.strip():
        raise ValueError("Falta el programa («command») del servidor.")
    if not isinstance(args, list) or not all(isinstance(a, str) for a in args):
        raise ValueError("Los argumentos deben ser una lista de textos.")
    if not isinstance(env, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in env.items()):
        raise ValueError("Las variables de entorno deben ser pares texto → texto.")
    cuando = definicion.get("cuando")
    if cuando is None:  # el del catálogo (misma orden): hereda cuándo sirve
        cuando = next((c["cuando"] for c in CATALOGO if c["nombre"] == nombre and c["command"] == comando.strip()
                       and c["args"] == args), None)
    if cuando is not None and not (isinstance(cuando, dict) and all(
            isinstance(cuando.get(k, []), list) and all(isinstance(x, str) for x in cuando.get(k, []))
            for k in ("palabras", "archivos"))):
        raise ValueError("«cuando» debe ser {\"palabras\": [textos], \"archivos\": [patrones]}.")
    datos = _leer_mcp(raiz)
    servidores = datos.setdefault("mcpServers", {})
    if nombre in servidores:
        raise ValueError(f"Ya hay un servidor «{nombre}». Quítalo primero si quieres reemplazarlo.")
    servidores[nombre] = {"command": comando.strip(), "args": args, **({"env": env} if env else {}),
                          **({"cuando": cuando} if cuando else {})}
    _guardar_mcp(raiz, datos)


def _servidor(datos: dict, nombre: str) -> dict:
    servidor = datos.get("mcpServers", {}).get(nombre)
    if not isinstance(servidor, dict):
        raise ValueError(f"No hay un servidor «{nombre}» en mcp.json.")  # noqa: TRY004
    return servidor


def mcp_activar(nombre: str, activo: bool, raiz: Path | None = None) -> None:
    raiz = _raiz(raiz)
    datos = _leer_mcp(raiz)
    servidor = _servidor(datos, nombre)
    if activo:
        servidor.pop("disabled", None)
    else:
        servidor["disabled"] = True
    _guardar_mcp(raiz, datos)


def mcp_modo(nombre: str, modo: str, raiz: Path | None = None) -> None:
    """siempre: el servidor se ofrece en todas las tareas; auto: solo cuando la tarea lo pide (necesita «cuando»)."""
    raiz = _raiz(raiz)
    if modo not in MODOS:
        raise ValueError(f"Modo no válido: {' o '.join(MODOS)}.")
    datos = _leer_mcp(raiz)
    servidor = _servidor(datos, nombre)
    if modo == "siempre":
        servidor["modo"] = "siempre"
    else:
        servidor.pop("modo", None)
    _guardar_mcp(raiz, datos)


def mcp_quitar(nombre: str, raiz: Path | None = None) -> None:
    raiz = _raiz(raiz)
    datos = _leer_mcp(raiz)
    _servidor(datos, nombre)
    del datos["mcpServers"][nombre]
    _guardar_mcp(raiz, datos)


def _ruta_skill(raiz: Path, nombre: str, apagado: bool) -> Path | None:
    base = raiz / "skills" / (APAGADOS if apagado else "")
    for ruta in (base / nombre / "SKILL.md", base / f"{nombre}.md"):
        if ruta.is_file():
            return ruta
    return None


def skill_agregar(nombre: str, texto: str, raiz: Path | None = None) -> None:
    raiz = _raiz(raiz)
    _nombre_skill(nombre)
    if not isinstance(texto, str) or not texto.strip():
        raise ValueError("El skill está vacío.")
    if len(texto) > MAX_SKILL:
        raise ValueError(f"El skill pasa de {MAX_SKILL} caracteres: el agente solo lee ese principio.")
    if _ruta_skill(raiz, nombre, False) or _ruta_skill(raiz, nombre, True):
        raise ValueError(f"Ya hay un skill «{nombre}». Quítalo primero si quieres reemplazarlo.")
    destino = raiz / "skills" / f"{nombre}.md"
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text(texto.strip() + "\n", encoding="utf-8")


def skill_activar(nombre: str, activo: bool, raiz: Path | None = None) -> None:
    raiz = _raiz(raiz)
    _nombre_skill(nombre)
    origen = _ruta_skill(raiz, nombre, activo)
    if origen is None:
        raise ValueError(f"No hay un skill «{nombre}» {'desactivado' if activo else 'activo'}.")
    carpeta = origen.parent if origen.name == "SKILL.md" else None
    pieza = carpeta or origen
    destino_base = raiz / "skills" / ("" if activo else APAGADOS)
    destino = destino_base / pieza.name
    if destino.exists():
        raise ValueError(f"Ya existe «{pieza.name}» en el destino; no lo pisó.")
    destino_base.mkdir(parents=True, exist_ok=True)
    pieza.replace(destino)


def skill_quitar(nombre: str, raiz: Path | None = None) -> None:
    """Quita un skill de UN archivo. Los de carpeta (con recursos propios) se dejan a mano: borrar carpetas no es de aquí."""
    raiz = _raiz(raiz)
    _nombre_skill(nombre)
    for apagado in (False, True):
        ruta = _ruta_skill(raiz, nombre, apagado)
        if ruta is not None:
            if ruta.name == "SKILL.md":
                raise ValueError("Ese skill es una carpeta con sus propios archivos: bórrala tú a mano si quieres.")
            ruta.unlink()
            return
    raise ValueError(f"No hay un skill «{nombre}».")


def _descripcion(ruta: Path) -> str:
    return descripcion_skill(leer_skill(ruta))


def listar(raiz: Path | None = None) -> dict:
    raiz = _raiz(raiz)
    servidores = _leer_mcp(raiz).get("mcpServers", {})
    mcp = [{"nombre": n, "command": str(d.get("command", "")), "args": len(d.get("args") or []),
            "claves": sorted((d.get("env") or {}).keys()) if isinstance(d.get("env"), dict) else [],
            "activo": not d.get("disabled"),
            "modo": "auto" if isinstance(d.get("cuando"), dict) and d.get("modo") != "siempre" else "siempre"} for n, d in sorted(servidores.items()) if isinstance(d, dict)]
    skills = []
    for apagado in (False, True):
        base = raiz / "skills" / (APAGADOS if apagado else "")
        if not base.is_dir():
            continue
        for p in sorted(base.iterdir()):
            nombre = p.stem if p.is_file() and p.suffix == ".md" else p.name if p.is_dir() and (p / "SKILL.md").is_file() else ""
            if nombre and (ruta := _ruta_skill(raiz, nombre, apagado)):
                skills.append({"nombre": nombre, "descripcion": _descripcion(ruta), "activo": not apagado,
                               "carpeta": ruta.name == "SKILL.md"})
    return {"mcp": mcp, "skills": skills, "catalogo": [c for c in CATALOGO if c["nombre"] not in servidores]}


def main(argv: list[str] | None = None) -> int:
    for flujo in (sys.stdout, sys.stderr):
        flujo.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="MCP y skills del usuario")
    ap.add_argument("accion", choices=["listar", "mcp-agregar", "mcp-activar", "mcp-desactivar", "mcp-quitar",
                                       "mcp-modo", "skill-agregar", "skill-activar", "skill-desactivar", "skill-quitar"])
    ap.add_argument("nombre", nargs="?")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    try:
        if a.accion == "mcp-agregar":
            mcp_agregar(json.loads(sys.stdin.read()))
        elif a.accion == "mcp-modo":
            if not a.nombre:
                ap.error("falta el nombre")
            mcp_modo(a.nombre, json.loads(sys.stdin.read()).get("modo"))
        elif a.accion == "skill-agregar":
            cuerpo = json.loads(sys.stdin.read())
            skill_agregar(cuerpo.get("nombre"), cuerpo.get("texto"))
        elif a.accion != "listar":
            if not a.nombre:
                ap.error("falta el nombre")
            {"mcp-activar": lambda n: mcp_activar(n, True), "mcp-desactivar": lambda n: mcp_activar(n, False),
             "mcp-quitar": mcp_quitar, "skill-activar": lambda n: skill_activar(n, True),
             "skill-desactivar": lambda n: skill_activar(n, False), "skill-quitar": skill_quitar}[a.accion](a.nombre)
        print(json.dumps(listar(), ensure_ascii=False))
        return 0
    except (ValueError, OSError, TypeError, AttributeError) as e:
        print(f"[ERROR] {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
