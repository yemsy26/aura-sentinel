"""Lo común a quienes miran o comprueban un proyecto: qué archivos cuentan como código, el informe de calidad y cómo
correr un comando sin colgarse. No depende de ningún otro módulo del agente salvo procesos."""
import ast
import re
import shutil
import subprocess
import tempfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

from . import procesos

IGNORAR = {".git", ".venv", "venv", "env", "node_modules", "__pycache__", "dist", "build", ".next", ".agente",
           "target", "out", "obj", ".idea", ".vscode", ".pytest_cache", ".mypy_cache", ".ruff_cache", "site-packages",
           "jadx_out"}  # jadx_out: Java decompilado de un APK (guía de ingeniería inversa), solo para leer
# Lo que el agente trata como código (revisión, mapa, puntos de restauración, protección contra reescrituras).
CODIGO = {".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".vue", ".svelte", ".html", ".htm", ".css", ".scss",
          ".java", ".kt", ".kts", ".gradle", ".rs", ".go", ".cs", ".fs", ".csproj", ".fsproj", ".sln", ".c", ".h",
          ".cpp", ".hpp", ".bat", ".cmd", ".ps1", ".sh", ".sql", ".proto", ".json", ".yml", ".yaml", ".toml", ".xml",
          ".sol", ".dart"}
NOMBRES_CODIGO = {"dockerfile", "makefile", "go.mod", ".dockerignore", ".gitignore", ".env.example", "procfile"}


def es_codigo(p: Path) -> bool:
    nombre = p.name.lower()
    return (p.suffix.lower() in CODIGO or nombre in NOMBRES_CODIGO or nombre.startswith("dockerfile.")
            or nombre.endswith(".dockerfile"))

SIN_VENTANA = 0x08000000  # CREATE_NO_WINDOW
VIEJOS = "PREEXISTENTES DEL CÓDIGO"  # errores que ya tenía el código ajeno que se audita: no cuentan
# Errores que estropean lo guardado: van antes que los demás, para que ni un informe largo los deje al final.
DESTRUYE = re.compile(r"(?i)estropea la fila|\bborra(?:n|r)? (?:la base|los datos|sus |todo)|escribir o borrar los datos|se pierden? "
                      r"(?:todos )?los datos|siguiente guardado lo pisa|base de datos (?:se queda )?bloqueada|transacción abierta|"
                      r"repite datos|la base de datos guarda|se descuentan dos veces|faltan datos|se pierden archivos|deshacer (?:ya )?no devuelve")


class Informe:
    def __init__(self):
        self.errores, self.avisos, self.ok, self.tipos = [], [], [], []
        self.previos: list[str] = []  # modo grande: errores que ya estaban antes de empezar (no cuentan)
        self.viejos: list[str] = []  # auditoría: errores que ya tenía el código ajeno (no cuentan, pero son hallazgos)
        self.ejecutar = True  # False en código ajeno que la tarea no ha cambiado (autoria.py): solo se lee
        self.omitido: list[str] = []  # lo que no se ejecutó por eso
        self.abrir_docker = None  # () -> (abierto, nota); lo pone Herramientas
        self.arriba: set[str] = set()  # avisos que cambian cómo se ve o funciona la web: salen antes que el ruido de ruff
        self.hechos: dict = {}  # lo que midió el motor (cierre_honesto.py): el resumen del modelo se contrasta con esto

    def aviso_arriba(self, texto: str) -> None:
        """Un aviso que no debe quedar enterrado entre veinte de «variable sin usar» (el CDN de la carpeta 33 lo ignoró así)."""
        self.avisos.append(texto)
        self.arriba.add(texto)

    def firme(self, texto: str) -> None:
        """Lo que el motor vio al usar el programa y ni el modelo ni el revisor pueden descartar (m4341: «nada se mueve» y
        la revisión lo achacó al momento de la captura): sale arriba, terminar lo devuelve una vez y queda en el estado."""
        self.aviso_arriba(texto)
        self.hechos.setdefault("firmes", []).append(texto)

    def texto(self, maximo: int) -> str:
        cab = (f"VERIFICACIÓN ({', '.join(self.tipos) or 'sin código'}): {len(self.errores)} ERRORES, "
               f"{len(self.avisos)} AVISOS")
        if self.viejos:
            cab += f" (y {len(self.viejos)} errores que ya estaban: ver {VIEJOS})"
        partes = [cab]
        if self.omitido:  # arriba: un informe recortado no puede perderlo
            partes.append(f"NO EJECUTADO ({', '.join(dict.fromkeys(self.omitido))}): este código no lo escribió Aura y la tarea no "
                          "lo ha cambiado, así que solo se ha analizado leyéndolo. No instales dependencias ni cambies lo que no "
                          "te hayan pedido; ejecútalo con ejecutar solo si el usuario lo pide.")
        viejos = (f"{VIEJOS} ({len(self.viejos)}; no son de esta tarea. Si te pidieron auditar o revisar, ponlos en tu "
                  "informe; corrígelos solo si te lo pidieron)")
        # Los viejos antes que los avisos: un informe recortado no puede perderlos.
        errores = sorted(self.errores, key=lambda e: not DESTRUYE.search(e.split("\n", 1)[0]))  # estable
        avisos = sorted(self.avisos, key=lambda a: a not in self.arriba)  # estable: el resto conserva su orden
        secciones = [("ERRORES (corrígelos todos)", errores), (viejos, self.viejos),
                     ("AVISOS (revisa cada uno)", avisos), ("OK", self.ok)]
        previos = (f"PREEXISTENTES ({len(self.previos)}; ya estaban antes de esta tarea: no los toques salvo que el usuario "
                   "lo pida):\n" + "\n".join(f"- {x[:160]}" for x in self.previos[:5])) if self.previos else ""
        enteras = [f"{titulo}:\n" + "\n".join(f"- {x}" for x in lista[:25]) for titulo, lista in secciones if lista]
        txt = "\n".join([*partes, *enteras, *([previos] if previos else [])])
        return txt if len(txt) <= maximo else _apretado(partes, secciones, previos, maximo)


def _abreviar(linea: str, cupo: int) -> str:
    """El principio (qué falla) y el final (dónde o cómo se arregla) de una línea que no cabe entera."""
    if len(linea) <= cupo:
        return linea
    fin = cupo // 4
    return linea[:cupo - fin - 5] + " […] " + linea[-fin:]


def _reparto(lineas: list[str], sitio: int) -> int:
    """Letras para cada línea: las cortas caben enteras y las largas se reparten lo que sobra (nunca menos de 80)."""
    quedan = len(lineas)
    for largo in sorted(map(len, lineas)):
        if largo * quedan > sitio:
            return max(80, sitio // quedan)
        sitio, quedan = sitio - largo, quedan - 1
    return max(map(len, lineas), default=80)


def _apretado(partes: list[str], secciones: list[tuple[str, list[str]]], previos: str, maximo: int) -> str:
    """El informe cuando no cabe entero: cortarlo por el final se comía los últimos errores y los AVISOS. Primero se
    reserva la primera línea de cada error y cada SIN PROBAR; con lo que sobra van las trazas (acortadas, y la repetida
    una sola vez) y después los demás avisos."""
    (t_errores, errores), (t_viejos, viejos), (t_avisos, avisos), (t_ok, ok) = secciones
    cola_informe = "[... informe recortado]"
    # El consejo común de cada SIN PROBAR se dice una vez, no en todos.
    sin_probar = [a.split(". Esta prueba", 1)[0] for a in avisos if "SIN PROBAR" in a]
    otros = [a for a in avisos if "SIN PROBAR" not in a]
    consejo = next((". Esta prueba" + a.split(". Esta prueba", 1)[1] for a in avisos
                    if "SIN PROBAR" in a and ". Esta prueba" in a), "")
    sin_probar = [_abreviar(a, 300) for a in sin_probar]
    primeras = [e.split("\n", 1)[0] for e in [*errores, *viejos]]
    fijo = sum(len(p) + 1 for p in partes) + sum(len(t) + 3 for t, lista in secciones if lista) + len(cola_informe) + 60
    fijo += sum(len(a) + 3 for a in sin_probar)
    cupo = _reparto(primeras, maximo - fijo - 3 * len(primeras)) if primeras else 0
    primeras = [_abreviar(x, cupo) for x in primeras]
    libre = maximo - fijo - sum(len(x) + 3 for x in primeras)

    # Las trazas: de cada una sus últimas líneas (ahí está la excepción); la que se repite, una vez.
    detalles: list[str] = []
    vistas: dict[tuple, int] = {}
    trazas =[[x.strip() for x in e.split("\n")[1:] if x.strip()] for e in [*errores, *viejos]]
    for lineas_n in (8, 3, 1):
        vistas, detalles = {}, []
        for i, traza in enumerate(trazas):
            if not traza:
                detalles.append("")
            elif (igual := vistas.get(tuple(traza[-3:]))) is not None:  # mismo sitio y misma excepción
                detalles.append(f"\n    (misma traza que el error {igual})")
            else:
                vistas[tuple(traza[-3:])] = i + 1
                detalles.append("".join(f"\n    {_abreviar(x, 160)}" for x in traza[-lineas_n:]))
        if sum(map(len, detalles)) <= libre:
            break
    for i, d in enumerate(detalles):
        if len(d) > libre:
            detalles[i] = ""
        libre -= len(detalles[i])

    visibles = []
    for a in otros:
        corto = _abreviar(a.split("\n", 1)[0], 240)
        if libre < len(corto) + 3 + 40:
            visibles.append(f"(y {len(otros) - len(visibles)} avisos más: no caben aquí)")
            break
        visibles.append(corto)
        libre -= len(corto) + 3
    bloques = list(partes)
    if errores:
        bloques.append(f"{t_errores}:\n" + "\n".join(f"- {primeras[i]}{detalles[i]}" for i in range(len(errores))))
    if viejos:
        bloques.append(f"{t_viejos}:\n" + "\n".join(f"- {x}" for x in primeras[len(errores):]))
    if sin_probar or visibles:
        lineas = [f"- {a}" for a in sin_probar]
        if consejo and lineas:
            lineas[-1] += consejo if len(consejo) + 3 <= libre else ""
            libre -= len(consejo)
        lineas += [a if a.startswith("(y ") else f"- {a}" for a in visibles]
        bloques.append(f"{t_avisos}:\n" + "\n".join(lineas))
    for extra in ([f"{t_ok}:\n" + "\n".join(f"- {x}" for x in ok[:25])] if ok else []) + ([previos] if previos else []):
        if len(extra) + 1 <= libre:
            bloques.append(extra)
            libre -= len(extra) + 1
    txt = "\n".join([*bloques, cola_informe])
    return txt if len(txt) <= maximo else txt[:maximo - 40] + "\n" + cola_informe


def ignorado(p: Path, raiz: Path) -> bool:
    """Carpetas que no son código del proyecto: entornos, compilados y dependencias (también lib/ de Foundry, con
    forge-std y OpenZeppelin, que traen sus propios scripts y package.json, y sus cache/ y broadcast/; y gen/ e icons/
    junto a tauri.conf.json, que Tauri regenera al compilar: sus esquemas, ~300 KB, tapaban el código al revisor)."""
    partes = p.relative_to(raiz).parts[:-1]
    if IGNORAR & set(partes):
        return True
    return any((parte in ("lib", "cache", "broadcast") and (raiz.joinpath(*partes[:i]) / "foundry.toml").exists())
               or (parte in ("gen", "icons") and (raiz.joinpath(*partes[:i]) / "tauri.conf.json").exists())
               for i, parte in enumerate(partes))


def archivos(raiz: Path, *exts: str) -> list[Path]:
    return sorted(p for p in raiz.rglob("*") if p.suffix.lower() in exts and p.is_file() and not ignorado(p, raiz))


SALIDAS = ("dist", "build", "target")  # solo sobran en una copia si son salida de compilar
_NOMBRA_SALIDA = re.compile(r"""['"](?:[^'"\n]*[\\/])?(dist|build|target)(?:[\\/][^'"\n]*)?['"]|"""
                            r"""^\s*(?:from|import)\s+(dist|build|target)\b""", re.MULTILINE)


def no_copiar(raiz: Path, fuera: tuple[str, ...]) -> Callable[[str, list[str]], list[str]]:
    """El «ignore» de shutil.copytree para ejecutar un proyecto en una copia. De `fuera`, dist, build y target solo se
    saltan si son salida de compilar (junto a Cargo.toml, pom.xml o build.gradle, o en la raíz sin que ningún .py ni .html
    los nombre) y «env» solo si es un entorno de Python: una app que sirve build/ o static/dist, o un paquete llamado
    «build», son parte del programa, y sin ellos fallaba en la copia sin estar rota."""
    nombradas = {m[1] or m[2] for p in archivos(raiz, ".py", ".pyw", ".html")
                 for m in _NOMBRA_SALIDA.finditer(p.read_text(encoding="utf-8", errors="replace"))}

    def saltar(carpeta: str, nombres: list[str]) -> list[str]:
        aqui = Path(carpeta)
        compila = not {"Cargo.toml", "pom.xml", "build.gradle", "build.gradle.kts"}.isdisjoint(nombres)

        def sobra(n: str) -> bool:
            if n in SALIDAS:
                return compila or (aqui == raiz and n not in nombradas)
            if n == "env":
                return (aqui / n / "pyvenv.cfg").is_file() or (aqui / n / "conda-meta").is_dir()
            return True

        return [n for n in nombres if n in fuera and sobra(n)]

    return saltar


# El código del usuario nunca se ejecuta en su carpeta: una consola que vaciaba inventario.db la vació al verificar (m4325).
COPIA_FUERA = (".venv", "venv", "node_modules", ".git", "__pycache__", ".agente", "dist", "build", "target", ".pytest_cache")
WEB_PY = re.compile(r"\bFlask\s*\(|\bFastAPI\s*\(|\b(?:Threading)?HTTPServer\s*\(|\bsocketserver\.\w*TCPServer\s*\(")


@contextmanager
def copia_de_trabajo(raiz: Path, fuera: tuple[str, ...] = COPIA_FUERA) -> Iterator[Path | None]:
    """Una copia del proyecto donde ejecutar su código, que se borra al salir. None si no se pudo copiar."""
    base = Path(tempfile.mkdtemp(prefix="agente_copia_")).resolve()
    try:
        copia = base / (raiz.resolve().name or "p")  # el mismo nombre: hay programas que se importan a sí mismos por él
        try:
            shutil.copytree(raiz, copia, ignore=no_copiar(raiz, fuera))
        except OSError:
            copia = None
        yield copia
    finally:
        shutil.rmtree(base, ignore_errors=True)


def importa(rutas: list[Path], *modulos: str) -> bool:
    """¿Algún .py del programa (no las pruebas) importa uno de esos módulos? Por el árbol: la palabra en un comentario no cuenta."""
    for p in rutas:
        if p.name.startswith("test"):
            continue
        try:
            arbol = ast.parse(p.read_text(encoding="utf-8-sig", errors="replace"))
        except (SyntaxError, ValueError):
            continue
        for n in ast.walk(arbol):
            nombres = ([a.name for a in n.names] if isinstance(n, ast.Import)
                       else [n.module or ""] if isinstance(n, ast.ImportFrom) and not n.level else [])
            if any(x.split(".")[0] in modulos for x in nombres):
                return True
    return False


def relativa(p: Path, raiz: Path) -> str:
    try:
        return str(p.resolve().relative_to(raiz))
    except ValueError:
        return str(p)


def carpeta_vacia(carpeta: Path) -> Path:
    """Carpeta sin nada dentro donde ejecutar: la pedida y, si no queda vacía (solo lectura que el borrado deja, un
    enlace a otro sitio), una nueva al lado. Nada de lo que ya estaba se ejecuta ni se fuerza su borrado."""
    shutil.rmtree(carpeta, ignore_errors=True)
    try:
        carpeta.mkdir(parents=True, exist_ok=True)  # en Windows el borrado puede tardar: mkdir fallaba a veces
        if carpeta.resolve() == carpeta.parent.resolve() / carpeta.name and not any(carpeta.iterdir()):
            return carpeta
    except OSError:
        pass  # un archivo con ese nombre, o un enlace roto
    return Path(tempfile.mkdtemp(prefix=f"{carpeta.name}_", dir=carpeta.parent))


def correr(cmd, cwd, timeout, entorno=None, quedan: list | None = None,
           entrada: bytes | None = None) -> tuple[int | None, bytes]:
    """(código o None si se pasó del tiempo, salida en bruto). Si se pasa del tiempo, cierra su trabajo entero (solo
    sus procesos: ver procesos.py).

    La salida va a un archivo temporal y no a una tubería: si el comando deja algo en segundo plano (`start /b`, un
    servidor), ese proceso hereda la salida y con una tubería la espera no acabaría nunca. Lo que deje abierto (una
    ventana con `start`, el demonio de Gradle o el compilador de .NET, que aceleran la siguiente compilación) sigue
    abierto como antes, también si el motor acaba; con `quedan`, su trabajo se añade ahí para poder cerrarlo."""
    with tempfile.TemporaryFile() as archivo, tempfile.TemporaryFile() as teclado:
        teclado.write(entrada or b"")
        teclado.seek(0)
        stdin = subprocess.DEVNULL if entrada is None else teclado
        proc, trabajo = procesos.lanzar(cmd, cwd=cwd, env=entorno, stdin=stdin, stdout=archivo,
                                        stderr=subprocess.STDOUT, creationflags=SIN_VENTANA, shell=isinstance(cmd, str))
        try:
            codigo = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            procesos.detener(proc, trabajo)
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                pass
            codigo = None
        if trabajo:
            trabajo.matar_al_cerrar(False)  # lo que quede abierto sobrevive al motor, como antes
            if quedan is not None and trabajo.pids():
                quedan.append((proc, trabajo))
            else:
                trabajo.cerrar()
        archivo.seek(0)
        return codigo, archivo.read()


def correr_texto(cmd, cwd, timeout=60, entorno=None, entrada: bytes | None = None) -> tuple[int | None, str]:
    """(código o None si timeout, salida como texto)."""
    codigo, salida = correr(cmd, cwd, timeout, entorno, entrada=entrada)
    try:
        texto = salida.decode("utf-8")
    except UnicodeDecodeError:
        texto = salida.decode("cp850", "replace")
    return codigo, texto.strip()


def cola(texto: str, n: int = 12) -> str:
    return "\n    ".join(texto.strip().splitlines()[-n:])


def normalizar(error: str) -> str:
    """Un error sin números (líneas, recuentos): reconoce los que ya estaban aunque el código se mueva."""
    return re.sub(r"\d+", "N", error)
