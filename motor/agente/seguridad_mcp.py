"""Servidor MCP del complemento «seguridad» (ver seguridad_re.py). Aura lo lanza como
`python -m agente.seguridad_mcp`, con las rutas de cada herramienta ya puestas en el entorno por
seguridad_re.definicion(). Cada llamada pasa antes por la confirmación del usuario en Aura (mcp.json no trae
"confirmar": False para este servidor): esto solo ejecuta lo que ya se aprobó.

Son herramientas reales de pentesting: solo para sistemas propios o programas de bug bounty con permiso explícito.
"""
import os
import subprocess
import sys

from mcp.server.mcpserver import MCPServer

SIN_VENTANA = getattr(subprocess, "CREATE_NO_WINDOW", 0)
TOPE_SALIDA = 20_000  # caracteres: no inundar el contexto del modelo con una salida enorme
TIEMPO_MAX = 300  # segundos por defecto

server = MCPServer(name="seguridad", version="1.0",
                    instructions="Análisis de seguridad (nuclei, httpx, subfinder, katana, ffuf, sqlmap, y nmap si "
                                 "ya está en el sistema). Úsalo solo contra sistemas propios o programas de bug "
                                 "bounty con permiso explícito del dueño del objetivo.")


def _recortar(texto: str) -> str:
    return texto if len(texto) <= TOPE_SALIDA else texto[:TOPE_SALIDA] + "\n[... salida recortada ...]"


def _correr(args: list, tiempo: int = TIEMPO_MAX, cwd: str | None = None) -> str:
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=tiempo, errors="replace",
                            creationflags=SIN_VENTANA, cwd=cwd)
    except subprocess.TimeoutExpired:
        return f"[Tiempo agotado tras {tiempo}s: puede que el objetivo responda lento o el alcance sea muy grande.]"
    except FileNotFoundError:
        return "[La herramienta no está instalada: activa primero el complemento «seguridad».]"
    salida = (r.stdout or "") + (("\n" + r.stderr) if r.stderr else "")
    return _recortar(salida.strip()) or "(sin salida)"


def _ruta(var: str) -> str | None:
    v = os.environ.get(var)
    return v if v and os.path.isfile(v) else None


@server.tool()
def nuclei_scan(objetivo: str, plantillas: str = "") -> str:
    """Busca vulnerabilidades conocidas (CVE, mala configuración, exposiciones) en una URL u host con nuclei.
    `objetivo`: URL o host propio o autorizado. `plantillas`: etiqueta opcional (p. ej. "cves,exposures")."""
    exe = _ruta("NUCLEI")
    if not exe:
        return "[nuclei no está instalado: activa el complemento «seguridad».]"
    args = [exe, "-u", objetivo, "-silent"]
    if plantillas:
        args += ["-tags", plantillas]
    return _correr(args, tiempo=600)


@server.tool()
def httpx_probe(objetivos: str) -> str:
    """Comprueba qué hosts/URLs responden por HTTP(S) y con qué datos (título, estado, tecnologías).
    `objetivos`: uno o varios hosts/URLs separados por coma o salto de línea."""
    exe = _ruta("HTTPX")
    if not exe:
        return "[httpx no está instalado: activa el complemento «seguridad».]"
    lista = [o.strip() for o in objetivos.replace(",", "\n").splitlines() if o.strip()]
    r = subprocess.run([exe, "-silent", "-title", "-status-code", "-tech-detect"], capture_output=True, text=True,
                        input="\n".join(lista), timeout=TIEMPO_MAX, errors="replace", creationflags=SIN_VENTANA)
    return _recortar((r.stdout or r.stderr or "(sin salida)").strip())


@server.tool()
def subfinder_enum(dominio: str) -> str:
    """Enumera subdominios de un dominio propio o autorizado con subfinder (fuentes públicas, pasivo)."""
    exe = _ruta("SUBFINDER")
    if not exe:
        return "[subfinder no está instalado: activa el complemento «seguridad».]"
    return _correr([exe, "-d", dominio, "-silent"], tiempo=180)


@server.tool()
def katana_crawl(url: str, profundidad: int = 2) -> str:
    """Rastrea una web propia o autorizada y lista los endpoints/enlaces que encuentra (katana)."""
    exe = _ruta("KATANA")
    if not exe:
        return "[katana no está instalado: activa el complemento «seguridad».]"
    return _correr([exe, "-u", url, "-silent", "-depth", str(max(1, min(profundidad, 5)))], tiempo=300)


@server.tool()
def ffuf_fuzz(url_con_FUZZ: str, wordlist: str, filtro_codigo: str = "") -> str:
    """Fuerza rutas, parámetros o subdominios ocultos sustituyendo la palabra FUZZ en la URL (ffuf).
    `url_con_FUZZ`: p. ej. "https://ejemplo.com/FUZZ". `wordlist`: ruta a un diccionario de texto, una por línea.
    `filtro_codigo`: opcional, p. ej. "404" para ocultar esas respuestas."""
    exe = _ruta("FFUF")
    if not exe:
        return "[ffuf no está instalado: activa el complemento «seguridad».]"
    if "FUZZ" not in url_con_FUZZ:
        return "[La URL debe contener la palabra FUZZ donde se prueba cada entrada del diccionario.]"
    if not os.path.isfile(wordlist):
        return f"[No encuentro el diccionario: {wordlist}]"
    args = [exe, "-u", url_con_FUZZ, "-w", wordlist, "-s"]
    if filtro_codigo:
        args += ["-fc", filtro_codigo]
    return _correr(args, tiempo=600)


@server.tool()
def sqlmap_test(url: str, datos: str = "", opciones: str = "") -> str:
    """Comprueba si una URL (con parámetros) es vulnerable a inyección SQL real, con sqlmap. Solo contra
    sistemas propios o autorizados: sqlmap puede leer o modificar datos de la base de datos si la hay.
    `url`: con sus parámetros (p. ej. "https://ejemplo.com/item?id=1"). `datos`: cuerpo POST opcional.
    `opciones`: flags extra de sqlmap separados por espacio (p. ej. "--batch --level=2")."""
    script = _ruta("SQLMAP_PY")
    python = os.environ.get("PYTHON_EXE") or sys.executable
    if not script:
        return "[sqlmap no está instalado: activa el complemento «seguridad».]"
    args = [python, script, "-u", url, "--batch"]
    if datos:
        args += ["--data", datos]
    if opciones:
        args += opciones.split()
    return _correr(args, tiempo=600, cwd=os.path.dirname(script))


@server.tool()
def nmap_scan(objetivo: str, opciones: str = "-sV") -> str:
    """Escanea puertos y servicios con nmap, solo si ya está instalado en este equipo (no se instala desde aquí:
    necesita Npcap con permisos de administrador). `objetivo`: IP u host propio o autorizado."""
    exe = os.environ.get("NMAP_EXE")
    if not exe or not os.path.isfile(exe):
        return "[nmap no está instalado en este equipo. Instálalo tú (necesita permisos de administrador) y vuelve a intentarlo.]"
    return _correr([exe, *opciones.split(), objetivo], tiempo=600)


def main() -> None:
    server.run("stdio")


if __name__ == "__main__":
    main()
