"""verificar(): control de calidad automático por lenguaje, sin depender del modelo.

Python: sintaxis, ruff (errores reales), vulture (código que nunca se usa = funciones sin conectar), tests,
        ejecución del programa y, si es pygame, una partida sin ventana con teclas aleatorias.
HTML/JS: referencias rotas, ids que busca el JS/TS y no existen, sintaxis JS (node --check) y prueba real en Edge
         sin ventana (errores de consola, 404, canvas vacío, animación, respuesta a teclado/ratón, capturas).
Java:   javac -Xlint y ejecución del main en modo headless (o mvn test si hay pom.xml).
.bat:   archivos llamados que no existen, falta de cd /d "%~dp0" y npm/npx (o un .cmd) sin call.
Rust, Go, .NET, Node/TypeScript, Docker/Compose y YAML: en ecosistemas.py.
"""
import ast
import difflib
import html.parser
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.parse
import urllib.request
from collections import defaultdict
from collections.abc import Callable
from functools import cache, partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from itertools import pairwise
from pathlib import Path

from . import ecosistemas, mal_pintado
from .acabado import acabado
from .barrido_hostil import sin_probar as barrido_sin_probar
from .base_en_servidor import aviso as aviso_de_servidor
from .base_en_servidor import detectar as base_en_servidor
from .base_sin_usar import base_sin_usar, pantallas_de_la_base
from .bloques_jinja import bloque_mal, js_sin_jinja
from .bloques_tirados import avisar as avisar_bloques
from .borrados import aviso, peligrosos
from .cierre_honesto import ULTIMOS_HECHOS, contar_pruebas, pruebas_vaciadas
from .controles_web import preparar, probar_controles
from .cuentas_readme import no_entran
from .cuentas_web import CAMPOS, NO_ES_CLAVE, parejas_con_etiqueta_fija, valor_etiquetado
from .datos_sin_alta import datos_sin_alta, es_prueba
from .esquemas import ESQUEMAS
from .estilo_web import paginas_sin_formato
from .filas_de_prueba import archivos_escritos, correr_vigilando, foto_de_archivos
from .guardar_igual import probar as guardar_sin_cambios
from .idiomas import verificar_idiomas
from .invariantes import documentos_sin_guardia
from .mover_archivos import probar_movimientos
from .pedido_web import CIFRAS, CORTOS, PEDIDO, VALIDA_APARTE, datos_del_pedido
from .proteccion import entorno_protegido, rechazo_ajeno, sin_servidor
from .proyecto import (
    CODIGO,
    COPIA_FUERA,
    IGNORAR,
    SALIDAS,
    WEB_PY,
    Informe,
    archivos,
    carpeta_vacia,
    cola,
    copia_de_trabajo,
    correr_texto,
    ignorado,
    importa,
    no_copiar,
    normalizar,
    relativa,
)
from .readme_miente import readme_miente
from .recorrido_web import (
    campos_sin_formulario,
    plantillas_sin_sustituir,
    recorrer,
    recursos_externos,
    url_for_sin_ruta,
    valor_de_campo,
    variables_sin_pasar,
)
from .restricciones import de_disco as restricciones_al_empezar
from .roles_mal import roles_mal
from .seguridad import modo_depuracion, pruebas_borran_la_base, seguridad_web
from .siembra_repetida import problemas as siembra_repetida
from .sin_pantalla import formularios_sin_probar
from .ui_miente import ui_que_miente
from .version_python import comprobar as version_python_pedida

BIN = Path(sys.executable).parent  # ruff.exe y vulture.exe del venv del agente
LIMITE_ORDEN = 30_000  # Windows corta una orden en 32.767 caracteres (WinError 206 si se pasa)
# vulture no acepta un archivo de argumentos: se le llama con las rutas leídas de un archivo (mismos argumentos, misma salida)
LANZAR_VULTURE = ("import sys; from vulture.core import main; rutas = open(sys.argv[1], encoding='utf-8').read().splitlines(); "
                  "sys.argv = ['vulture', *rutas, *sys.argv[2:]]; main()")
SIN_ANALISIS = "No busqué código sin usar: el análisis no pudo ejecutarse o tardó demasiado (proyecto muy grande)."
_LEIDOS: dict[Path, tuple[tuple[int, int], list]] = {}  # borrados_fuera: lo hallado en cada .py mientras no cambie
SONDA_PYGAME = Path(__file__).resolve().parent / "sondas" / "pygame_sonda.py"
SONDA_TK = Path(__file__).resolve().parent / "sondas" / "tk_sonda.py"

SIN_COPIA = "No he ejecutado el programa: no pude copiar el proyecto, y en tu carpeta no se ejecuta."
NO_ENCONTRADO = re.compile(r"FileNotFound|NoSuchFile|NotADirectoryError|No such file or directory|unable to open database|"
                           r"ModuleNotFoundError")
SALE_DE_SU_CARPETA = re.compile(r"""['"]\.\.(?:[\\/]|['"])|\.parent\.parent|os\.pardir|parents\[[1-9]\]|"""
                                r"""dirname\(\s*(?:os\.path\.)?dirname\(""")


def sin_copia(salida: str, copia: Path) -> str:
    """La salida de un programa ejecutado en la copia, con las rutas como si fueran del proyecto."""
    for ruta, barra in ((str(copia).replace("\\", "\\\\"), "\\\\"), (str(copia), os.sep), (copia.as_posix(), "/")):
        salida = salida.replace(ruta + barra, "").replace(ruta, ".")
    return salida


def sin_copia_en(dato, copia: Path):
    """sin_copia en todas las cadenas de lo que devolvió el recorrido (trazas y respuestas traen la ruta de la copia)."""
    if isinstance(dato, dict):
        return {k: sin_copia_en(v, copia) for k, v in dato.items()}
    if isinstance(dato, list):
        return [sin_copia_en(v, copia) for v in dato]
    return sin_copia(dato, copia) if isinstance(dato, str) else dato


def falta_por_la_copia(salida: str, raiz: Path, fuentes: list[Path]) -> bool:
    """¿Falló porque busca algo de fuera de su carpeta (o de dist/build/target), que en la copia no está? No es un fallo suyo."""
    if not NO_ENCONTRADO.search(salida):
        return False
    sale = (any(re.search(rf"""['"\\/]{d}[\\/]""", salida) and (raiz / d).is_dir() for d in SALIDAS)
            or any(SALE_DE_SU_CARPETA.search(p.read_text(encoding="utf-8", errors="replace")) for p in fuentes if p.is_file()))
    return sale and esta_en_tu_disco(salida, raiz, fuentes)


BUSCA_MODULO = re.compile(r"No module named '([\w.]+)'")
BUSCA_ARCHIVO = re.compile(r"""(?:FileNotFoundError|NotADirectoryError): \[(?:Errno|WinError) \d+\][^'"\n]*(['"])(.+)\1|"""
                           r"""(?:FileNotFoundException|NoSuchFileException): (.+?)(?: \([^()\n]*\))?[ \t\r]*$""", re.MULTILINE)
TOPE_CARPETAS = 3000  # al buscar un módulo alrededor del proyecto


def esta_en_tu_disco(salida: str, raiz: Path, fuentes: list[Path]) -> bool:
    """¿Lo que no encontró en la copia sí está en tu disco? Ante la duda (no se sabe qué buscaba), sí: no se acusa sin saberlo.
    Subir de carpeta («..», parent.parent) es de lo más corriente: un módulo o un archivo que no existe en ningún sitio sigue
    siendo un fallo del programa, y se callaba como «no puedo comprobar»."""
    if modulos := BUSCA_MODULO.findall(salida):
        return _hay_modulo(modulos[-1].replace(".", "/"), raiz)
    hallados = BUSCA_ARCHIVO.findall(salida)
    if not hallados:
        return True
    _, python, java = hallados[-1]
    buscado = Path(python.replace("\\\\", "\\") or java)
    if not buscado.is_absolute():
        return any(_existe(base / buscado) for base in {raiz, *(p.parent for p in fuentes)})
    sitios = [buscado]
    temporal = Path(tempfile.gettempdir()).resolve()
    if buscado.is_relative_to(temporal) and len(partes := buscado.relative_to(temporal).parts) > 1:
        # Salió de la copia: <temp>/agente_copia_x/<proyecto>/… o, por «..», sus hermanas y lo de más arriba
        sitios += [raiz.parent.joinpath(*partes[1:]), raiz.parent.parent.joinpath(*partes)]
        sitios += [raiz.joinpath(*partes[2:])] if partes[1] == raiz.name else []
    return any(_existe(s) for s in sitios)


def _existe(sitio: Path) -> bool:
    try:
        return sitio.exists()
    except OSError:  # una carpeta de fuera sin permiso: el programa tampoco la lee
        return False


def _modulo_en(carpeta: Path, ruta: str) -> bool:
    try:
        return (carpeta / f"{ruta}.py").is_file() or (carpeta / ruta).is_dir() or any(carpeta.glob(f"{ruta}*.pyd"))
    except OSError:
        return False


def _hay_modulo(ruta: str, raiz: Path) -> bool:
    """¿Hay un módulo así alrededor del proyecto, o en una salida de compilar suya, que la copia no lleva? Se miran las dos
    carpetas de encima y hasta dos niveles bajo ellas; si son demasiadas para mirarlas todas, se supone que sí."""
    nivel = list(dict.fromkeys((raiz.parent, raiz.parent.parent)))
    vistas = {raiz, *nivel}
    for hondo in range(3):
        siguiente = []
        for aqui in nivel:
            if _modulo_en(aqui, ruta):
                return True
            if hondo == 2:
                continue
            try:
                with os.scandir(aqui) as entradas:
                    hijas = [Path(e.path) for e in entradas if e.is_dir() and e.name not in IGNORAR | {"AppData"}
                             and not e.name.startswith(".")]
            except OSError:
                continue
            siguiente += [h for h in hijas if h not in vistas]
            vistas.update(hijas)
            if len(vistas) > TOPE_CARPETAS:
                return True
        nivel = siguiente
    return any(any((raiz / d).rglob(f"{ruta}.py")) or any((raiz / d).rglob(f"{ruta}*.pyd")) for d in SALIDAS)


# Atributos que leen las librerías (pygame Rect/Sprite, tkinter, unittest...), no el propio código: no son "código muerto".
ATRIBUTOS_DE_LIBRERIA = {
    "args", "kwargs", "image", "rect", "mask", "radius", "layer", "dirty", "visible", "blendmode", "source_rect",
    "x", "y", "top", "left", "bottom", "right", "topleft", "topright", "bottomleft", "bottomright", "midtop",
    "midleft", "midbottom", "midright", "center", "centerx", "centery", "size", "width", "height", "w", "h",
    "maxDiff", "longMessage", "daemon", "title", "geometry", "protocol",
    # los lee la librería al usar el objeto: sqlite3, Flask, Flask-Login, http.server/socketserver
    "row_factory", "text_factory", "isolation_level", "secret_key", "permanent_session_lifetime", "session_cookie_name",
    "json_provider_class", "template_folder", "static_folder", "login_view", "login_message", "login_message_category",
    "refresh_view", "needs_refresh_message", "session_protection", "server_version", "sys_version", "protocol_version",
    "allow_reuse_address", "daemon_threads"}
RUFF_ERRORES = {"F821", "F822", "F823", "F811", "F631", "F632", "F702", "F704", "F706", "F707", "B006", "B012"}
TEXTO_RUFF = {"F841": "variable asignada y NUNCA usada (¿lógica sin terminar?)", "F821": "nombre NO definido",
              "F811": "definición repetida que pisa a la anterior", "F401": "import sin usar",
              "B006": "argumento mutable por defecto", "E722": "except vacío (oculta errores)",
              "B018": "expresión sin efecto", "F632": "comparación 'is' con literal"}


def _traza_limpia(tb: str) -> str:
    """Traceback sin marcas ~~~^^^ ni marcos internos: archivo/línea del proyecto + la excepción final."""
    lineas = [l for l in tb.splitlines() if l.strip() and not re.fullmatch(r"\s*[~^\s]+", l)
              and "<frozen" not in l and "runpy" not in l and "pygame_sonda" not in l and "tk_sonda" not in l]
    return "\n    ".join(l.rstrip() for l in lineas[-10:])


def _sin_comprobar(que: str, detalle: str) -> str:
    return (f"{que}: no puedo comprobar si funciona. En la copia donde se ejecuta no encuentra algo que está fuera de la carpeta "
            f"del proyecto (o en dist, build o target):\n    {detalle}")


def _resumen_fallo(salida: str, n: int = 18) -> str:
    """De la salida de pytest/unittest se queda con lo útil: líneas del proyecto, asserts y errores (sin trazas internas)."""
    utiles = []
    for l in salida.splitlines():
        l = l.replace("INTERNALERROR> ", "").rstrip()
        if not l.strip() or re.search(r"site-packages|<frozen|\^{3,}|~{3,}|^=+ ", l):
            continue
        if re.match(r"\s*(E\s|FAILED|ERROR|>\s|File \"(?!.*site-packages)|.*(Error|Exception|assert))", l) or re.search(r"\.py:\d+", l):
            utiles.append(l.strip()[:220])
    return "\n    ".join((utiles or salida.strip().splitlines())[-n:])


# ---------------------------------------------------------------- Python
def borrados_fuera(raiz: Path, rutas: list[Path] | None = None) -> list[str]:
    """Cada borrado del código Python fuera de lo suyo (borrados.py), con archivo y línea. Sin rutas, todo el proyecto:
    ejecutar lo mira antes de cada comando, y solo se vuelve a leer un archivo si cambió."""
    if rutas is None:
        rutas = []
        for carpeta, dirs, nombres in os.walk(raiz):
            dirs[:] = [d for d in dirs if d not in IGNORAR]
            rutas += [Path(carpeta) / n for n in nombres if n.endswith(".py")]
    hallados = []
    for p in rutas:
        try:
            st = p.stat()
        except OSError:
            continue
        marca = (st.st_mtime_ns, st.st_size)
        if p not in _LEIDOS or _LEIDOS[p][0] != marca:
            _LEIDOS[p] = (marca, peligrosos(p.read_text(encoding="utf-8", errors="replace")))
        hallados += [aviso(relativa(p, raiz), *h) for h in _LEIDOS[p][1]]
    return hallados


def _sobre_archivos(orden: list[str], rutas: list[Path], despues: list[str], desde_lista, raiz: Path, segundos: int) -> str | None:
    """Corre un analizador sobre muchas rutas y devuelve su salida; None si no se pudo (no arrancó o no acabó a tiempo: nunca
    tira la tarea). Si la orden no cabe en Windows, las rutas van en un archivo y `desde_lista(archivo)` da la orden.
    m4197: un repositorio de 1096 .py necesitaba 122.000 caracteres, CreateProcess daba WinError 206 y ninguna tarea
    podía empezar en esa carpeta."""
    cmd, lista = [*orden, *map(str, rutas), *despues], None
    try:
        if len(subprocess.list2cmdline(cmd)) > LIMITE_ORDEN:
            with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".rutas", delete=False) as f:
                f.write("\n".join(map(str, rutas)))
                lista = Path(f.name)
            cmd = desde_lista(str(lista))
        codigo, salida = correr_texto(cmd, raiz, segundos)
    except OSError:
        return None
    finally:
        if lista:
            lista.unlink(missing_ok=True)
    return None if codigo is None else salida


def _repeticion_que_no_rompe(p: Path, num: int, raiz: Path) -> bool:
    """[F811] de un import repetido, o en una prueba: la aplicación no cambia. Una función o una ruta pisada sí es un error."""
    try:
        return es_prueba(p, raiz) or any(isinstance(n, (ast.Import, ast.ImportFrom)) and n.lineno <= num <= n.end_lineno for n in ast.walk(_arbol(p)))
    except (OSError, SyntaxError, ValueError):
        return False


def lint_python(raiz: Path, rutas: list[Path], inf: Informe, rapido: bool = False) -> None:
    ruff = BIN / "ruff.exe"
    if not ruff.exists() or not rutas:
        return
    sel = "E9,F821,F822,F823,F811,F841,F632,B006" if rapido else "E9,F,B006,B012,B018,E722,PLE"
    orden = [str(ruff), "check", "--no-cache", "--output-format", "concise", "--select", sel, "--ignore", "F403,F405,F541"]
    salida = _sobre_archivos(orden, rutas, [], lambda lista: [*orden, f"@{lista}"], raiz, 60)
    if salida is None:
        inf.avisos.append("No pude pasar ruff por el código Python (no arrancó o tardó demasiado).")
        return
    for linea in salida.splitlines():
        m = re.match(r"(.+?):(\d+):\d+: (\w+) (.*)", linea)
        if not m:
            continue
        archivo, num, codigo, msg = m.groups()
        detalle = f"{relativa(Path(archivo), raiz)}:{num} {TEXTO_RUFF.get(codigo, '')} [{codigo}: {msg}]".replace("  ", " ")
        if codigo == "F811" and _repeticion_que_no_rompe(raiz / archivo, int(num), raiz):
            inf.avisos.append(detalle)
        elif codigo.startswith(("E9", "PLE")) or codigo in RUFF_ERRORES:
            inf.errores.append(detalle)
        elif codigo != "F401":  # imports sin usar: inofensivos, y "arreglarlos" rompe código que funciona
            inf.avisos.append(detalle)


LANZAR_PYLINT = Path(__file__).with_name("lanzar_pylint.py")
TOPE_PYLINT = 200  # los 220 archivos del motor tardan 33 s: en un repositorio grande no compensa en cada verificación
TEXTO_PYLINT = {"E0611": "Se importa un nombre que ese módulo no tiene (la aplicación no arranca o falla al llegar ahí)",
                "E1101": "Se usa algo que ese módulo no tiene (falla al llegar ahí)"}
TEXTO_ARGUMENTOS = "Llamada con argumentos que no encajan con la función (falla al llegar ahí: TypeError)"


def _modulos_del_proyecto(raiz: Path) -> dict[str, list[Path]]:
    """Nombres con los que se puede importar cada .py: `nucleo/caja.py` es `nucleo.caja` y `caja`."""
    modulos = defaultdict(list)
    for p in archivos(raiz, ".py"):
        partes = p.relative_to(raiz).with_suffix("").parts
        partes = partes[:-1] if partes[-1] == "__init__" else partes
        for i in range(len(partes)):
            modulos[".".join(partes[i:])].append(p)
    return modulos


# Un módulo así recibe nombres al ejecutarse: leyendo el código no se sabe cuáles.
SE_RELLENA = re.compile(r"import \*|def __getattr__|globals\(\)|sys\.modules\[__name__\]")


def _arbol(archivo: Path) -> ast.Module:
    return ast.parse(archivo.read_text(encoding="utf-8-sig", errors="replace"))


def _funcion_llamada(archivo: Path, fila: int, col: int, modulos: dict) -> tuple[Path, ast.FunctionDef] | None:
    """La función de módulo sin decoradores llamada en esa posición, si por los import se sabe cuál es. Con decoradores
    (click, inyectar un argumento) pylint mira la firma que no es."""
    arbol = _arbol(archivo)
    llamada = next((n for n in ast.walk(arbol) if isinstance(n, ast.Call) and (n.lineno, n.col_offset) == (fila, col)), None)
    if llamada is None:
        return None
    importado = {}
    for n in ast.walk(arbol):
        if isinstance(n, (ast.Import, ast.ImportFrom)):
            base = f"{n.module}." if isinstance(n, ast.ImportFrom) and n.module else ""
            importado.update({a.asname or a.name: base + a.name for a in n.names})
    f = llamada.func
    if isinstance(f, ast.Name) and f.id not in importado:
        destino, nombre = archivo, f.id
    elif isinstance(f, (ast.Name, ast.Attribute)):
        if isinstance(f, ast.Name):
            modulo, _, nombre = importado[f.id].rpartition(".")
        else:
            modulo, nombre = importado.get(ast.unparse(f.value), ""), f.attr
        if len(modulos.get(modulo, ())) != 1:
            return None
        destino = modulos[modulo][0]
    else:
        return None
    defs = [n for n in _arbol(destino).body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == nombre]
    return (destino, defs[-1]) if defs and not defs[-1].decorator_list else None


def llamadas_imposibles(raiz: Path, rutas: list[Path], inf: Informe) -> None:
    """m4326: `caja.registrar(...)` sin que nucleo.caja tuviera `registrar` solo fallaba al pulsar el botón, y ruff no mira
    entre archivos. Pylint sí, sin ejecutar nada del proyecto (lanzar_pylint.py)."""
    if not rutas or importlib.util.find_spec("pylint") is None:
        return
    if len(rutas) > TOPE_PYLINT:
        inf.avisos.append(f"No comprobé que existan las funciones llamadas: con más de {TOPE_PYLINT} archivos .py pylint tarda demasiado.")
        return
    orden = [str(BIN / "python.exe"), "-I", "-B", "-X", "utf8", str(LANZAR_PYLINT), str(raiz)]
    salida = _sobre_archivos(orden, rutas, [], lambda lista: [*orden, f"@{lista}"], raiz, 90)
    if salida is None:
        inf.avisos.append("No pude comprobar que existan las funciones que se llaman (pylint no arrancó o tardó demasiado).")
        return
    modulos = None
    for linea in salida.splitlines():
        if not (m := re.match(r"(.+?)\|(\d+)\|(\d+)\|(E\d{4})\|(.*)", linea)):
            continue
        archivo, num, col, codigo, msg = m.groups()
        donde = f"{relativa(Path(archivo), raiz)}:{num}"
        if codigo not in TEXTO_PYLINT:  # E112x: argumentos de más, de menos o con un nombre que no existe
            modulos = modulos or _modulos_del_proyecto(raiz)
            if not (hallada := _funcion_llamada(Path(archivo), int(num), int(col), modulos)):
                continue
            destino, funcion = hallada
            a = funcion.args
            nombrado = re.search(r"[Aa]rgument '(\w+)'", msg)
            existe = nombrado and nombrado[1] in {p.arg for p in (*a.posonlyargs, *a.args, *a.kwonlyargs)}
            if nombrado and existe == (codigo == "E1123"):
                continue  # la firma no cuadra con el mensaje: pylint miraba otra función
            inf.errores.append(f"{donde} {TEXTO_ARGUMENTOS} [{msg}] — {relativa(destino, raiz)}:{funcion.lineno} "
                               f"def {funcion.name}({ast.unparse(a)})")
            continue
        # Solo módulos del proyecto: de instancias y bibliotecas pylint inventa («Instance of 'scoped_session' has no 'commit'»).
        ajeno = re.match(r"(?:Module|No name '\w+' in module) '([\w.]+)'", msg)
        if not ajeno:
            continue
        modulos = modulos or _modulos_del_proyecto(raiz)
        nombre = ajeno[1]
        # Dos `config.py` en carpetas distintas: pylint puede mirar el que no es.
        if len(modulos.get(nombre, ())) != 1 or nombre in sys.stdlib_module_names \
                or SE_RELLENA.search(modulos[nombre][0].read_text(encoding="utf-8", errors="replace")):
            continue
        define = [n.name for n in _arbol(modulos[nombre][0]).body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                  and not n.name.startswith("_")]
        tiene = f" — {nombre} define: {', '.join(define[:15])}" if define else ""
        inf.errores.append(f"{donde} {TEXTO_PYLINT[codigo]} [{msg}]{tiene}")


def _de_orm(nodo: ast.Assign | ast.AnnAssign) -> bool:
    """`precio = db.Column(…)`, `lineas = db.relationship(…)`, `nombre: Mapped[str]`, `activo = models.BooleanField(…)`."""
    if isinstance(nodo, ast.AnnAssign) and re.match(r"(?:\w+\.)*(?:Mapped|WriteOnlyMapped|DynamicMapped)\b", ast.unparse(nodo.annotation)):
        return True
    return isinstance(nodo.value, ast.Call) and bool(re.search(
        r"(?:^|\.)(?:Column|column_property|relationship|mapped_column|backref|deferred|synonym|association_proxy|\w*Field|ForeignKey)$",
        ast.unparse(nodo.value.func)))


def _usados_en_plantillas(raiz: Path) -> set[str]:
    """Nombres que las plantillas piden tras un punto: vulture solo lee Python y daba por sin usar lo que pinta el HTML."""
    usados: set[str] = set()
    for h in archivos(raiz, ".html"):
        for bloque in re.findall(r"\{\{.*?\}\}|\{%.*?%\}", h.read_text(encoding="utf-8", errors="replace"), re.DOTALL):
            usados.update(re.findall(r"\.(\w+)", bloque))
    return usados


def codigo_muerto(raiz: Path, rutas: list[Path], inf: Informe, solo: Path | None = None, tope: int = 12,
                  previos: set[str] | None = None) -> None:
    """solo = carpeta verificada: el análisis mira todo el proyecto (los usos pueden estar fuera de ella) pero solo
    informa de lo que hay dentro. Lo que ya estaba (previos) no gasta el tope: taparía lo nuevo."""
    vulture = BIN / "vulture.exe"
    if not vulture.exists() or not rutas:
        return
    # vulture busca usos entre archivos: la lista NO se parte en lotes (inventaría «NUNCA se usa»)
    opciones = ["--min-confidence", "60"]
    # -I: con -c la carpeta de trabajo entra en sys.path y un vulture.py (o tomllib.py) del proyecto analizado se ejecutaba.
    # -I ignora PYTHONUTF8, por eso -X utf8.
    salida = _sobre_archivos([str(vulture)], rutas, opciones,
                             lambda lista: [str(BIN / "python.exe"), "-I", "-X", "utf8", "-c", LANZAR_VULTURE, lista, *opciones],
                             raiz, max(60, len(rutas) // 5))
    if salida is None:
        inf.avisos.append(SIN_ANALISIS)
        return
    decorados: dict[str, set[int]] = {}  # funciones/clases con decorador las registra un framework (rutas, eventos)
    for r in rutas:
        try:
            arbol = ast.parse(r.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError:
            continue
        lineas = set()
        for nodo in ast.walk(arbol):
            if isinstance(nodo, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and nodo.decorator_list:
                lineas |= {nodo.lineno} | {d.lineno for d in nodo.decorator_list}
            if isinstance(nodo, ast.ClassDef):  # las columnas y relaciones las usa el ORM, aunque nadie las nombre
                lineas |= {x.lineno for x in nodo.body if isinstance(x, (ast.Assign, ast.AnnAssign)) and _de_orm(x)}
        decorados[str(r.resolve()).lower()] = lineas
    en_plantillas = _usados_en_plantillas(raiz)
    n = 0
    for linea in salida.splitlines():
        m = re.match(r"(.+?):(\d+): unused (\w+(?: \w+)?) '([^']+)'", linea)
        if not m or re.search(r"(^|[\\/])(test_|tests[\\/])", m.group(1)):
            continue
        archivo, num, tipo, nombre = m.groups()
        if (tipo == "import" or nombre.startswith("_") or nombre in ATRIBUTOS_DE_LIBRERIA or nombre.isupper()
                or (tipo == "method" and re.match(r"(setUp|tearDown|do_|on_|handle_|visit_)", nombre))
                or (tipo not in ("class", "function") and nombre in en_plantillas)):
            continue
        ruta_abs = Path(archivo) if Path(archivo).is_absolute() else raiz / archivo  # vulture da rutas relativas a raiz
        if int(num) in decorados.get(str(ruta_abs.resolve()).lower(), set()):
            continue
        if solo is not None and solo not in ruta_abs.resolve().parents:
            continue
        traduccion = {"function": "función", "method": "método", "class": "clase", "variable": "variable",
                      "attribute": "atributo", "property": "propiedad"}.get(tipo, tipo)
        if tipo in ("class", "function"):  # en código generado casi siempre es una pieza que falta conectar
            lista, texto = inf.errores, (f"{relativa(Path(archivo), raiz)}:{num} {traduccion} '{nombre}' NUNCA se usa: el "
                                         f"programa no la crea ni la llama. Conéctala al flujo principal (o bórrala si sobra).")
        else:
            lista, texto = inf.avisos, (f"{relativa(Path(archivo), raiz)}:{num} {traduccion} '{nombre}' se define pero NUNCA "
                                        f"se usa (¿falta llamarla/conectarla al flujo principal?)")
        lista.append(texto)
        n += normalizar(texto) not in (previos or ())
        if n >= tope:
            break


def muertos_ahora(raiz: Path) -> set[str]:
    """El código sin usar que ya hay (normalizado). Un módulo existente puede ofrecer funciones que nadie llama dentro
    del proyecto: al empezar una tarea no son piezas por conectar, y exigir corregirlas hacía borrar código ajeno."""
    inf = Informe()
    codigo_muerto(raiz, archivos(raiz, ".py"), inf, tope=10_000)
    return {normalizar(e) for e in inf.errores + inf.avisos if e != SIN_ANALISIS}


def _modulos_proyecto(rutas: list[Path]) -> set[str]:
    return {p.stem for p in rutas if not p.stem.startswith("test")} | {p.parent.name for p in rutas}


NOMBRES_DE_PRUEBAS_SUELTOS = ("test.py", "tests.py")


def _con_pruebas(p: Path) -> bool:
    """¿Define pruebas (una clase TestCase o funciones test_*)? Un test.py que solo lanza otro archivo no cuenta."""
    try:
        arbol = ast.parse(p.read_text(encoding="utf-8", errors="replace"))
    except (SyntaxError, ValueError):
        return False
    return any((isinstance(n, ast.ClassDef) and any(ast.unparse(b).endswith("TestCase") for b in n.bases))
               or (isinstance(n, ast.FunctionDef) and n.name.startswith("test_")) for n in ast.walk(arbol))


LLEGAN_AL_CODIGO = {"subprocess", "runpy", "importlib", "playwright", "selenium", "django", "requests", "httpx", "urllib",
                    "http", "socket"}


def _toca_el_codigo(p: Path, propios: set[str], nombres: set[str]) -> bool:
    """¿La prueba llega al programa entregado? Importa un módulo suyo, lo lanza, le habla o nombra uno de sus archivos. Una
    copia de la lógica escrita dentro de la prueba no cuenta (m4342: test_motor.py rehacía en Python un motor en JavaScript)."""
    texto = p.read_text(encoding="utf-8", errors="replace")
    try:
        arbol = ast.parse(texto)
    except (SyntaxError, ValueError):
        return True  # no se puede saber
    importados, sueltos = set(), set()
    for n in ast.walk(arbol):
        if isinstance(n, ast.ImportFrom):
            if n.level:
                return True
            importados |= set((n.module or "").split(".")) | {a.name for a in n.names}
        elif isinstance(n, ast.Import):
            importados |= {parte for a in n.names for parte in a.name.split(".")}
        elif isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and ast.get_docstring(n):
            sueltos.add(id(n.body[0].value))  # un docstring que nombra un archivo no lo toca
    if importados & (propios | LLEGAN_AL_CODIGO) or re.search(r"\b(?:__import__|exec)\(|\bos\.(?:system|popen|spawn\w+)\(", texto):
        return True
    return any(isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in sueltos
               and ("*." in n.value or any(x in n.value.lower() for x in nombres)) for n in ast.walk(arbol))


PREPARACION = ("setUp", "tearDown", "setUpClass", "tearDownClass", "asyncSetUp", "asyncTearDown")


def preparacion_sin_llamar(arbol: ast.Module) -> list[tuple[int, str, str]]:
    """(línea, clase, método): setUp y compañía en una clase `Test…` sin clase base. pytest no los llama (solo unittest.TestCase),
    así que la carpeta temporal que preparan no existe y las pruebas escriben o borran los datos reales (m4241, gastos.json)."""
    avisos = []
    for c in arbol.body:
        if not (isinstance(c, ast.ClassDef) and c.name.startswith("Test")) or c.decorator_list or c.keywords:
            continue
        if any(ast.unparse(b) != "object" for b in c.bases):
            continue
        metodos = [n for n in c.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
        apagada = any(isinstance(n, ast.Assign) and any(getattr(t, "id", "") == "__test__" for t in n.targets) for n in c.body)
        if apagada or not any(m.name.startswith("test") for m in metodos):
            continue
        usados = {n.attr for n in ast.walk(c) if isinstance(n, ast.Attribute)}  # self.setUp(): lo llama el propio código
        avisos += [(m.lineno, c.name, m.name) for m in metodos if m.name in PREPARACION and m.name not in usados
                   and all(ast.unparse(d) == "classmethod" for d in m.decorator_list)]  # con @fixture sí lo llama pytest
    return avisos


APARTA = {"rename", "replace", "renames", "copy", "copy2", "copyfile", "move", "exit", "_exit"}


def _nombre_llamado(n: ast.Call) -> str:
    return getattr(n.func, "attr", getattr(n.func, "id", ""))


def _vacia_si_esta_roto(f: ast.AST) -> int:
    """Línea del `except` que devuelve [] cuando el archivo JSON no se puede leer, sin relanzar ni apartarlo. 0 si no hay."""
    for t in (n for n in ast.walk(f) if isinstance(n, ast.Try)):
        dentro = [n for s in t.body for n in ast.walk(s) if isinstance(n, ast.Call)]
        lee_json = any(ast.unparse(n.func) in ("json.load", "json.loads") for n in dentro)
        if not lee_json or not any(_nombre_llamado(n) in ("open", "read_text", "read_bytes") for n in ast.walk(f)
                                   if isinstance(n, ast.Call)):
            continue
        for h in t.handlers:
            tipos = h.type.elts if isinstance(h.type, ast.Tuple) else [h.type]
            if not any(x is None or ast.unparse(x).split(".")[-1] in ("Exception", "ValueError", "JSONDecodeError") for x in tipos):
                continue
            nodos = [n for s in h.body for n in ast.walk(s)]
            if any(isinstance(n, ast.Raise) or (isinstance(n, ast.Call) and _nombre_llamado(n) in APARTA) for n in nodos):
                continue
            if any(isinstance(n, ast.Return) and n.value is not None and ast.unparse(n.value) in ("[]", "list()") for n in nodos):
                return h.lineno
    return 0


def datos_rotos_pisados(raiz: Path, rutas: list[Path], inf: Informe) -> None:
    """Archivo de datos dañado leído como lista vacía: el siguiente guardado lo pisa y se pierde todo (m4242, gastos.json)."""
    for p in rutas:
        if p.name.startswith("test") or p.name.endswith("_test.py") or "tests" in p.relative_to(raiz).parts:
            continue
        try:
            arbol = ast.parse(p.read_text(encoding="utf-8", errors="replace"))
        except (SyntaxError, ValueError):
            continue
        funciones = [n for n in ast.walk(arbol) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
        llama = {f: {_nombre_llamado(n) for n in ast.walk(f) if isinstance(n, ast.Call)} for f in funciones}
        guardan = {f.name for f in funciones
                   if any(ast.unparse(n.func) == "json.dump" for n in ast.walk(f) if isinstance(n, ast.Call))
                   or ("dumps" in llama[f] and llama[f] & {"write", "write_text"})}
        for f in funciones:
            linea = _vacia_si_esta_roto(f)
            if linea and any(f.name in llama[g] and (g.name in guardan or llama[g] & guardan) for g in funciones if g is not f):
                inf.errores.append(f"{relativa(p, raiz)}:{linea}: si el archivo de datos está dañado, {f.name}() devuelve una lista "
                                   "vacía y el siguiente guardado lo PISA: se pierden todos los datos. En ese `except` aparta el "
                                   "archivo antes (os.replace(ruta, str(ruta) + '.roto')) o relanza el error con `raise`.")


def _cifras_validadas(arboles: list[ast.Module]) -> set[str]:
    """Datos que algún `if` compara con 0 o 1 (o pasan por max(0, x)). Un filtro de consulta (existencia > 0) no valida nada."""
    textos = []
    alias: dict[tuple, str] = {}  # (módulo, nombre) -> la conversión de la que sale: `c = int(cant)`
    for a, n in ((m, x) for m in arboles for x in ast.walk(m)):
        if (isinstance(n, ast.Assign) and isinstance(n.value, ast.Call) and len(n.targets) == 1
                and isinstance(n.targets[0], ast.Name) and _nombre_llamado(n.value) in ("int", "float", "Decimal")):
            alias[a, n.targets[0].id.lower()] = alias.get((a, n.targets[0].id.lower()), "") + ast.unparse(n.value).lower()
        pruebas = [n.test] if isinstance(n, (ast.If, ast.While, ast.IfExp, ast.Assert)) else getattr(n, "ifs", [])
        for c in (c for t in pruebas for c in ast.walk(t) if isinstance(c, ast.Compare)):
            lados = [c.left, *c.comparators]
            if (any(isinstance(o, (ast.Lt, ast.LtE, ast.Gt, ast.GtE)) for o in c.ops)
                    and any(isinstance(x, ast.Constant) and x.value in (0, 1) for x in lados)):
                t = ast.unparse(c).lower()
                textos += [t, *(v for (m, nombre), v in alias.items() if m is a and re.search(rf"\b{nombre}\b", t))]
        if isinstance(n, ast.Call) and ast.unparse(n.func) == "max" and any(isinstance(x, ast.Constant) and x.value == 0 for x in n.args):
            textos.append(ast.unparse(n).lower())
    return {c for c in CIFRAS if any(re.search(f"{c}|{CORTOS.get(c, c)}", t) for t in textos)}


FORMULARIO = re.compile(r"request\.(form|args|values)\b")  # el cuerpo JSON ya trae números tipados: no se marca (test_numeros_sin_atrapar)
FORMULARIO_ENTERO = re.compile(r"request\.form\.(?:items|values)\(")


def _cifras_del_pedido(f: ast.AST) -> dict[str, int]:
    """{dato: línea} de los campos de `request` con nombre de precio o cantidad, en una función que convierte a número."""
    if not any(isinstance(n, ast.Call) and re.search(r"int\b|float|Decimal", _nombre_llamado(n)) for n in ast.walk(f)):
        return {}
    del_pedido = set(datos_del_pedido(f))
    ajustes = {id(x) for n in ast.walk(f) if isinstance(n, ast.Assign)
               and all(re.search(r"cambio|ajuste|delta|diferencia", ast.unparse(t)) for t in n.targets) for x in ast.walk(n.value)}
    leidas = {}
    for n in (n for n in ast.walk(f) if id(n) not in ajustes):  # un ajuste de inventario sí puede ser negativo
        if isinstance(n, ast.Call) and _nombre_llamado(n) == "get" and isinstance(n.func, ast.Attribute) and n.args:
            origen, clave = ast.unparse(n.func.value), n.args[0]
        elif isinstance(n, ast.Subscript):
            origen, clave = ast.unparse(n.value), n.slice
        else:
            continue
        if not (origen.startswith("request.") or origen in del_pedido) or not isinstance(clave, (ast.Constant, ast.JoinedStr)):
            continue
        texto = ast.unparse(clave).lower()
        for cifra in CIFRAS:
            if cifra in texto:
                leidas.setdefault(cifra, n.lineno)
    return leidas


def cifras_sin_validar(raiz: Path, rutas: list[Path], inf: Informe) -> None:
    """Precio o cantidad del formulario guardados sin rechazar negativos (m4243, ferretería: venta con total -500)."""
    arboles = {}
    for p in rutas:
        if p.name.startswith("test") or p.name.endswith("_test.py") or "tests" in p.relative_to(raiz).parts:
            continue
        try:
            texto = p.read_text(encoding="utf-8", errors="replace")
            if VALIDA_APARTE.search(texto):
                return  # validado por el modelo o el formulario: no sé qué cubre
            arboles[p] = ast.parse(texto)
        except (SyntaxError, ValueError):
            return  # sin leer todo el proyecto no sé si se valida ahí
    for p in raiz.glob("*.sql"):
        if VALIDA_APARTE.search(p.read_text(encoding="utf-8", errors="replace")):
            return
    validadas = _cifras_validadas(list(arboles.values()))
    for p, arbol in arboles.items():
        halladas: dict[str, int] = {}
        for f in (n for n in ast.walk(arbol) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))):
            for cifra, linea in _cifras_del_pedido(f).items():
                if cifra not in validadas:
                    halladas.setdefault(cifra, linea)
        for cifra, linea in sorted(halladas.items(), key=lambda x: x[1]):
            inf.errores.append(f"{relativa(p, raiz)}:{linea}: «{cifra}» llega del formulario y nunca se rechaza si es negativo: se "
                               f"pueden guardar precios, existencias o ventas negativas. En el servidor, antes de guardar: `if {cifra} < 0:` "
                               "(<= 0 si debe ser positivo) y devuelve un mensaje de error; el min= del HTML no protege.")


def _es_cifra(texto: str) -> bool:
    return any(re.search(f"{c}|{CORTOS.get(c, c)}", texto) for c in CIFRAS)


def _de_la_terminal(f: ast.AST, web: bool = False) -> list[tuple[int, str]]:
    """[(línea, conversión)] de float()/Decimal() sobre un precio o cantidad escrito en la terminal (o en el formulario, con web)."""
    fuente = PEDIDO if web else re.compile(r"\bsys\.argv\b|\binput\(")
    del_usuario = {}  # variable -> texto de sys.argv o input() del que sale
    for n in (n for n in ast.walk(f) if isinstance(n, ast.Assign)):
        for t in n.targets:
            pares = zip(t.elts, n.value.elts) if isinstance(t, ast.Tuple) and isinstance(n.value, ast.Tuple) else [(t, n.value)]
            for nombre, valor in pares:
                if isinstance(nombre, ast.Name) and fuente.search(ast.unparse(valor)):
                    del_usuario[nombre.id] = ast.unparse(valor)
    if web:
        del_usuario.update(datos_del_pedido(f))
    destino = {id(x): n.targets[0].id for n in ast.walk(f) if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name)
               for x in ast.walk(n.value)}
    halladas = []
    for n in ast.walk(f):
        if not (isinstance(n, ast.Call) and _nombre_llamado(n) in ("float", "Decimal") and len(n.args) == 1):
            continue
        origen = ast.unparse(n.args[0])
        for nombre in (x.id for x in ast.walk(n.args[0]) if isinstance(x, ast.Name)):
            if nombre in del_usuario:
                origen += f" {nombre} {del_usuario[nombre]}"
        if fuente.search(origen) and _es_cifra(f"{destino.get(id(n), '')} {origen}".lower()):
            halladas.append((n.lineno, ast.unparse(n)))
    return halladas


def no_finitos_en_terminal(raiz: Path, rutas: list[Path], inf: Informe) -> None:
    """«nan» o «inf» escritos como monto: float() los acepta y `monto <= 0` no los para (m4248, gastos; ferretería, precio inf)."""
    textos = {}
    for p in rutas:
        if p.name.startswith("test") or p.name.endswith("_test.py") or "tests" in p.relative_to(raiz).parts:
            continue
        textos[p] = p.read_text(encoding="utf-8", errors="replace")
    web = any(re.search(r"(?m)^\s*(from|import)\s+(flask|django|fastapi)\b", t) for t in textos.values())
    # un proyecto que ya filtra con isfinite/isinf o con un rango de dos lados no se marca
    if any(re.search(r"\b(isfinite|isinf|is_finite|is_infinite)\b|<=?\s*(monto|precio|cantidad|valor|amount|price)\w*\s*<", t)
           for t in textos.values()):
        return
    for p, texto in textos.items():
        try:
            arbol = ast.parse(texto)
        except (SyntaxError, ValueError):
            continue
        ambitos = [n for n in ast.walk(arbol) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
        ambitos.append(ast.Module(body=[s for s in arbol.body if not isinstance(s, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))],
                                  type_ignores=[]))
        halladas = sorted({h for f in ambitos for h in _de_la_terminal(f, web)})
        if halladas:
            lineas = ", ".join(str(n) for n, _ in halladas[:6])
            inf.errores.append(f"{relativa(p, raiz)}:{halladas[0][0]}: `{halladas[0][1][:60]}` acepta «nan» e «inf» como número, y "
                               f"`<= 0` no los rechaza: se guardan y estropean los totales o dan error 500 (líneas {lineas}). Después de "
                               "convertir, rechaza con `if not math.isfinite(valor):` y un mensaje de error.")


GUARDA_UTC = re.compile(r"\bdatetime\.utcnow\b|\butcnow\(|\bnow\(\s*(?:tz\s*=\s*)?(?:datetime\.|dt\.)?(?:timezone|tz)\.utc\s*\)|\bCURRENT_TIMESTAMP\b|\bnow\(\s*UTC\s*\)")
CONVIERTE_HORA = re.compile(r"astimezone|localtime|ZoneInfo|zoneinfo|pytz|tzlocal|dateutil|toLocale|Intl\.DateTimeFormat|babel|arrow|pendulum")
# Parecen convertir y no cambian nada: una fecha sin zona ya se toma como hora local.
QUITA_ZONA_Y_CONVIERTE = re.compile(r"replace\(\s*tzinfo\s*=\s*[Nn]one\s*\)\s*\.\s*astimezone\(\s*\)")
ASTIMEZONE_DE_CAMPO = re.compile(r"\b\w+\.\w+\.astimezone\(\s*\)")
PONE_ZONA = re.compile(r"tzinfo\s*=\s*(?![Nn]one\b)\w|\blocalize\(")


def hora_utc_sin_convertir(raiz: Path, rutas: list[Path], inf: Informe) -> None:
    """Fecha guardada en UTC y mostrada con strftime en la plantilla sin convertirla: el usuario ve la hora de Greenwich (ferretería)."""
    py = {p: p.read_text(encoding="utf-8", errors="replace") for p in rutas
          if not (p.name.startswith("test") or p.name.endswith("_test.py") or "tests" in p.relative_to(raiz).parts)}
    guarda = next((p for p, x in py.items() if GUARDA_UTC.search(x)), None)
    if guarda is None:
        return
    plantillas = {h: h.read_text(encoding="utf-8", errors="replace") for h in archivos(raiz, ".html", ".htm", ".jinja", ".j2")}
    textos = {**py, **plantillas}
    # SQLite devuelve las fechas sin zona: si además nada se la pone, `campo.astimezone()` no convierte.
    sin_zona = any("sqlite" in x.lower() for x in py.values()) and not any(PONE_ZONA.search(x) for x in textos.values())
    falsa = next((p for p, x in textos.items()
                  if QUITA_ZONA_Y_CONVIERTE.search(x) or (sin_zona and ASTIMEZONE_DE_CAMPO.search(x))), None)
    if falsa is not None:
        inf.errores.append(f"{relativa(falsa, raiz)}: ese `astimezone()` no convierte nada: la fecha no lleva zona (se la quitas, o "
                           f"SQLite la devolvió sin ella) y Python la toma como si ya fuera hora local, así que se sigue viendo la "
                           f"hora que {relativa(guarda, raiz)} guarda en UTC. Ponle primero la zona: "
                           "`f.replace(tzinfo=timezone.utc).astimezone().strftime(...)`, en un filtro de Jinja hecho en Python.")
        return
    muestra = next((h for h, x in plantillas.items() if "strftime(" in x), None)
    if muestra is None or any(CONVIERTE_HORA.search(x) for x in textos.values()):
        return
    inf.errores.append(f"{relativa(muestra, raiz)}: muestra con strftime una fecha que {relativa(guarda, raiz)} guarda en UTC y nada la "
                       "convierte a la hora local: quien la lee ve la hora de Greenwich (varias horas de diferencia). Convierte al "
                       "mostrar (con SQLite la fecha vuelve sin zona: `f.replace(tzinfo=timezone.utc).astimezone().strftime(...)`, "
                       "mejor en un filtro de Jinja) o guarda con `datetime.now()`.")


LADOS_RECT = {"x", "y", "centerx", "centery", "left", "right", "top", "bottom"}
NOMBRE_DT = re.compile(r"(?i)^_?(?:dt|delta|delta_?t(?:ime|iempo)?|elapsed|tiempo_delta)$")


def esquiva_al_verificador(raiz: Path, rutas: list[Path], inf: Informe) -> None:
    """`if os.environ.get("SDL_VIDEODRIVER") == "dummy":` en el programa: se salta el menú cuando lo miran (fuego, m4350)."""
    for p in rutas:
        texto = p.read_text(encoding="utf-8", errors="replace")
        if "SDL_VIDEODRIVER" not in texto or es_prueba(p, raiz):
            continue
        try:
            arbol = ast.parse(texto)
        except (SyntaxError, ValueError):
            continue
        leidas = {t.id for a in ast.walk(arbol) if isinstance(a, ast.Assign) and "SDL_VIDEODRIVER" in ast.dump(a.value)
                  for t in a.targets if isinstance(t, ast.Name)}
        for n in ast.walk(arbol):
            if not isinstance(n, ast.Compare) or not re.search(r"'(dummy|offscreen)'", ast.dump(n)):
                continue
            if "SDL_VIDEODRIVER" in ast.dump(n) or any(isinstance(x, ast.Name) and x.id in leidas for x in ast.walk(n)):
                inf.errores.append(f"{relativa(p, raiz)}:{n.lineno}: el programa mira si SDL_VIDEODRIVER es «dummy» y entonces "
                                   "hace otra cosa: así esquiva la verificación y lo que verá el usuario queda sin probar. "
                                   "Quita esa condición: tiene que hacer lo mismo siempre.")
                break


def rect_sin_decimales(raiz: Path, rutas: list[Path], inf: Informe) -> None:
    """`rect.x += int(vel * dt)`: un pygame.Rect solo guarda enteros; lo lento no se mueve nunca (naval, m4350)."""
    def nombre(n: ast.AST) -> str:
        return n.id if isinstance(n, ast.Name) else n.attr if isinstance(n, ast.Attribute) else ""

    def es_rect(n: ast.AST) -> bool:
        return "rect" in nombre(n).lower()

    fuentes = {}
    for p in rutas:
        if p.name.startswith("test") or "tests" in p.relative_to(raiz).parts:
            continue
        fuentes[p] = p.read_text(encoding="utf-8", errors="replace")
    # pygame-ce tiene FRect, que sí guarda decimales: ahí no hay nada que decir.
    if not any("pygame" in x for x in fuentes.values()) or any("FRect" in x for x in fuentes.values()):
        return
    malas = []
    for p, x in fuentes.items():
        try:
            arbol = ast.parse(x)
        except (SyntaxError, ValueError):
            continue
        for funcion in (f for f in ast.walk(arbol) if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))):
            nodos = list(ast.walk(funcion))
            derivados: set[str] = set()  # `dx = self.vel * dt` lleva los decimales a la línea de abajo

            def por_tiempo(n: ast.AST, derivados: set[str] = derivados) -> bool:
                return any(NOMBRE_DT.match(nombre(h)) or (isinstance(h, ast.Name) and h.id in derivados) for h in ast.walk(n))

            for n in sorted((n for n in nodos if isinstance(n, ast.Assign)), key=lambda n: n.lineno):
                if por_tiempo(n.value):
                    derivados.update(t.id for t in n.targets if isinstance(t, ast.Name))
            for n in nodos:
                destino = None
                if isinstance(n, ast.AugAssign) and isinstance(n.op, (ast.Add, ast.Sub)) and por_tiempo(n.value):
                    destino = n.target
                elif isinstance(n, ast.Assign) and por_tiempo(n.value):
                    for t in n.targets:
                        if isinstance(t, ast.Attribute) and any(isinstance(h, ast.Attribute) and ast.dump(h.value) == ast.dump(t.value)
                                                                and h.attr == t.attr for h in ast.walk(n.value)):
                            destino = t
                if isinstance(destino, ast.Attribute) and destino.attr in LADOS_RECT and es_rect(destino.value):
                    malas.append((p, n.lineno))
                elif (isinstance(n, ast.Call) and nombre(n.func) == "move_ip" and es_rect(getattr(n.func, "value", n.func))
                      and any(por_tiempo(a) for a in n.args)):
                    malas.append((p, n.lineno))
    if not malas:
        return
    sitios = ", ".join(f"{relativa(p, raiz)}:{linea}" for p, linea in sorted(set(malas), key=lambda m: (str(m[0]), m[1]))[:5])
    inf.errores.append(f"{sitios}: se mueve un pygame.Rect sumándole velocidad × tiempo, y un Rect solo guarda enteros: los decimales "
                       "se pierden en cada fotograma, así que lo que vaya a menos de unos 60 píxeles por segundo no se mueve nunca (o "
                       "solo hacia un lado) y lo demás va más lento de lo pedido. Lleva la posición en decimales y cópiala al Rect: "
                       "`self.x += self.vel_x * dt` y `self.rect.x = round(self.x)`.")


FECHA_UTC_JS = re.compile(r"toISOString\(\)\s*(?:\.\s*split\(\s*['\"]T['\"]\s*\)\s*\[\s*0\s*\]|\.\s*(?:slice|substring|substr)\(\s*0\s*,\s*10\s*\))")
LOCAL_JS = re.compile(r"getTimezoneOffset|toLocaleDateString\(\s*['\"](?:en-CA|sv)|getFullYear\(\)[\s\S]{0,80}getMonth\(\)")


AJENO_DIRS = {"node_modules", "vendor", "third_party", "lib", "libs", "site-packages"}


def _es_ajeno(p: Path) -> bool:
    """Código de terceros (librerías copiadas, .min.js): no es del usuario, no se le exige."""
    return bool(AJENO_DIRS & set(p.parts)) or p.name.lower().endswith(".min.js")


def fecha_utc_en_navegador(raiz: Path, rutas: list[Path], inf: Informe) -> None:
    """`new Date().toISOString().split('T')[0]` como «hoy»: es la fecha de Greenwich, y de noche (UTC-4, desde las 20:00) ya es mañana (prueba 6, agenda)."""
    for p in rutas:
        if p.suffix.lower() not in (".js", ".mjs", ".html", ".htm") or _es_ajeno(p):
            continue
        texto = p.read_text(encoding="utf-8", errors="replace")
        m = FECHA_UTC_JS.search(texto)
        if m and not LOCAL_JS.search(texto):
            linea = texto.count("\n", 0, m.start()) + 1
            inf.errores.append(f"{relativa(p, raiz)}:{linea}: `{m.group(0)[:50]}` da la fecha de Greenwich, no la de quien usa la página: "
                               "de noche (por ejemplo UTC-4, desde las 20:00) ya es MAÑANA y el valor por defecto o el mínimo de un campo de "
                               "fecha salen un día adelantados (no se puede agendar «hoy»). Usa la fecha local: "
                               "`const d = new Date(); const hoy = d.toLocaleDateString('en-CA');` (formato AAAA-MM-DD).")
            return


def _reloj_utc(n: ast.AST) -> bool:
    """¿`n` es una llamada que da la hora UTC: utcnow() o now(<algo>.utc / UTC)?"""
    if not isinstance(n, ast.Call):
        return False
    nombre = _nombre_llamado(n)
    if nombre == "utcnow":
        return True
    if nombre != "now":
        return False
    return any(re.search(r"(?:\.|\b)utc\b|UTC", ast.unparse(a), re.I) for a in [*n.args, *(k.value for k in n.keywords)])


CORTA_FECHA = ("date", "isoformat", "strftime")
NOMBRE_DE_HOY = re.compile(r"hoy|today|dia|day|diari|daily|fecha|date|report", re.I)
SQL_UTC = re.compile(r"""(?i)\b(?:date|datetime)\(\s*['"]now['"]\s*\)|\bstrftime\([^()]*,\s*['"]now['"]\s*\)|\bCURRENT_DATE\b""")


def hoy_en_utc(raiz: Path, rutas: list[Path], inf: Informe) -> None:
    """«Hoy» sacado de un reloj UTC (`now(timezone.utc).date()`, `date('now')` de SQLite): con UTC-4 el día cambia a las 20:00 y el reporte del día sale vacío (prueba 2)."""
    for p in rutas:
        if p.name.startswith("test") or p.name.endswith("_test.py") or "tests" in p.relative_to(raiz).parts:
            continue
        texto = p.read_text(encoding="utf-8", errors="replace")
        try:
            arbol = ast.parse(texto)
        except (SyntaxError, ValueError):
            continue
        if not re.search(r"(?m)^\s*(from|import)\s+(flask|django|fastapi|sqlite3|sqlalchemy|bottle|tornado)\b", texto):
            continue  # un programa de terminal o una librería: sin una página que lo muestre
        for f in ast.walk(arbol):
            if not isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if any(isinstance(x, ast.Attribute) and x.attr in ("astimezone", "localtime") or isinstance(x, ast.Name) and x.id in ("ZoneInfo", "tzlocal")
                   for x in ast.walk(f)):
                continue  # ya convierte a la hora local
            relojes = {t.id for n in ast.walk(f) if isinstance(n, ast.Assign) and _reloj_utc(n.value)
                       for t in n.targets if isinstance(t, ast.Name)}
            for n in ast.walk(f):
                if not (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in CORTA_FECHA):
                    continue
                r = n.func.value
                if _reloj_utc(r) or (isinstance(r, ast.Name) and r.id in relojes):
                    destino = {id(x): t.id for a in ast.walk(f) if isinstance(a, ast.Assign) for t in a.targets
                               if isinstance(t, ast.Name) for x in ast.walk(a.value)}
                    if NOMBRE_DE_HOY.search(f"{f.name} {destino.get(id(n), '')}") and n.func.attr == "date":
                        inf.errores.append(f"{relativa(p, raiz)}:{n.lineno}: `{ast.unparse(n)[:60]}` calcula «hoy» con un reloj UTC: con la zona "
                                           "horaria del usuario (por ejemplo UTC-4) el día cambia a las 20:00 y quien vendió por la mañana "
                                           "no ve nada, o ve ventas de mañana. Usa `datetime.now().astimezone()` (hora local del servidor) "
                                           "para el día y los límites, y convierte al mostrar.")
                        return
        m = SQL_UTC.search(texto)
        if m and "localtime" not in texto[max(0, m.start() - 80):m.end() + 80].lower() and "sqlite" in texto.lower():
            inf.errores.append(f"{relativa(p, raiz)}:{texto.count(chr(10), 0, m.start()) + 1}: `{m.group(0)}` en SQLite es la fecha UTC: de noche "
                               "ya es mañana y el filtro «de hoy» falla. Agrega el modificador: `date('now', 'localtime')`.")
            return


TELEFONO = re.compile(r"(?i)tel[eé]fono|\bphone\b|celular|m[oó]vil|\btel\b")
CLASE_LAXA = re.compile(r"\^\s*\[([^\]]+)\]\s*[+*]\s*\$")
PATRON_HTML = re.compile(r"""(?i)\bpattern\s*=\s*["'](\[[^"'\]]+\][+*])["']""")


def telefono_laxo(raiz: Path, rutas: list[Path], inf: Informe) -> None:
    """`^[\\d\\s\\-()+]+$` como validación de teléfono: «((((» o «- -» pasan, porque nada obliga a que haya cifras (prueba 6)."""
    for p in rutas:
        if p.suffix.lower() not in (".js", ".mjs", ".html", ".htm", ".py") or _es_ajeno(p):
            continue
        texto = p.read_text(encoding="utf-8", errors="replace")
        if not TELEFONO.search(texto) or re.search(r"\\D|\[\^\\d\]|\[\^0-9\]", texto) and re.search(r"length\s*(?:>=?|<|==)|\{\s*\d+\s*,", texto):
            continue  # ya cuenta las cifras (replace(/\D/g, '').length >= 7)
        for m in [*CLASE_LAXA.finditer(texto), *PATRON_HTML.finditer(texto)]:
            clase = m.group(1)
            con_cifras = re.search(r"\\d|0-9", clase)
            con_separador = re.search(r"\\s|\\-|-|\(|\)|\+|\.| ", clase.replace("0-9", ""))
            if con_cifras and con_separador and not re.search(r"[A-Za-z]", re.sub(r"\\[a-z]", "", clase)):
                linea = texto.count("\n", 0, m.start()) + 1
                inf.errores.append(f"{relativa(p, raiz)}:{linea}: la expresión `{m.group(0)[:40]}` valida el teléfono pero acepta «((((» o «- -»: "
                                   "permite separadores y nada obliga a que haya cifras. Exige al menos 7 cifras: "
                                   "`/^(?=(?:\\D*\\d){7,})[\\d\\s\\-()+]+$/` o `valor.replace(/\\D/g, '').length >= 7`.")
                return


def _lanza_sin_argumentos(bat: Path, destino: Path) -> bool:
    """¿Alguna línea del .bat lanza `destino` sin nada detrás (ni %*)?"""
    texto = bat.read_text(encoding="utf-8", errors="replace")
    if "%*" in texto:
        return False
    for linea in texto.splitlines():
        if re.match(r"(?i)\s*@?(rem\b|::|echo\b)", linea):
            continue
        for m in OBJETIVO_PY.finditer(linea):
            citado = (m[2] or m[3] or "").replace("%~dp0", "")
            if citado and Path(citado).name == destino.name and not re.split(r"[&|)]", linea[m.end():])[0].strip():
                return True
    return False


SIN_ARGUMENTOS = re.compile(r"len\(sys\.argv\)\s*(?:<\s*2|<=\s*1|==\s*1)|not\s+sys\.argv\[1:\]")

# m4341: un organizador con --ejecutar y --deshacer se lanzaba con «python main.py %1»; run.bat tiraba las opciones.
SOLO_PRIMERO = re.compile(r'"%~?1"|%~?1')
REPARTE_ARGUMENTOS = re.compile(r"(?im)%\*|%~?[2-9]|(?:^|&|\()\s*shift\b")
DECLARA_OPCION = re.compile(r"""(?:add_argument|click\.option)\(\s*(?:['"]-\w['"]\s*,\s*)?['"](-{1,2}[A-Za-z][\w-]*)"""
                            r"""|['"](--[A-Za-z][\w-]*)['"]\s+(?:not\s+)?in\s+(?:sys\.)?argv""")
VARIOS_VALORES = re.compile(r"add_subparsers\(|sys\.argv\[\s*[2-9]")
POSICIONAL = re.compile(r"""add_argument\(\s*['"][A-Za-z_]""")


def _espera_mas(py: Path, pys: list[Path]) -> list[str] | None:
    """Lo que el programa acepta además del primer argumento: sus opciones, [] si son varios valores, None si nada."""
    texto = py.read_text(encoding="utf-8", errors="replace")
    if not re.search(r"\bargparse\b|\bargv\b|\bclick\b", texto):  # los argumentos los lee un módulo suyo
        importados = set(re.findall(r"(?m)^\s*(?:from|import)\s+\.?(\w+)", texto))
        texto = "\n".join(p.read_text(encoding="utf-8", errors="replace") for p in pys
                          if p.stem in importados and not p.name.startswith("test"))
    opciones = sorted({a or b for a, b in DECLARA_OPCION.findall(texto)} - {"-h", "--help"})
    if opciones or VARIOS_VALORES.search(texto) or len(POSICIONAL.findall(texto)) > 1:
        return opciones
    return None


def repartir_argumentos(texto: str, carpeta: Path, pys: list[Path]) -> tuple[str, list[tuple[Path, list[str]]]]:
    """Las líneas de un .bat con %* donde solo pasaban %1 a un programa que espera más; y qué programas eran."""
    if REPARTE_ARGUMENTOS.search(texto):
        return texto, []
    lineas, perdidos = texto.split("\n"), []
    for k, linea in enumerate(lineas):
        if re.match(r"(?i)\s*@?(rem\b|::|echo\b)", linea):
            continue
        for m in OBJETIVO_PY.finditer(linea):
            resto = re.split(r"\d?>|[&|<)]", linea[m.end():])[0]
            if not SOLO_PRIMERO.fullmatch(resto.strip()):
                continue
            py = next((c for c in _destinos(carpeta, m) if "%" not in str(c) and c.is_file()), None)
            opciones = _espera_mas(py, pys) if py else None
            if opciones is not None:
                lineas[k] = linea[:m.end()] + resto.replace(resto.strip(), "%*") + linea[m.end() + len(resto):]
                perdidos.append((py, opciones))
                break
    return "\n".join(lineas), perdidos


def bat_pierde_argumentos(raiz: Path, pys: list[Path], inf: Informe) -> None:
    """Un .bat de doble clic que solo pasa %1 a un programa con opciones: las demás se pierden sin aviso."""
    for bat in sorted(raiz.glob("*.bat")):
        if NO_ABRE.match(bat.stem):
            continue
        for py, opciones in repartir_argumentos(bat.read_text(encoding="utf-8", errors="replace"), raiz, pys)[1]:
            inf.errores.append(f"{relativa(bat, raiz)}: lanza `{relativa(py, raiz)}` pasándole solo `%1`, y el programa acepta "
                               f"más ({', '.join(opciones) or 'varios valores'}): lo que se escriba después se pierde sin "
                               "avisar. Cambia `%1` por `%*`.")


def redireccion_que_no_redirige(raiz: Path, pys: list[Path], inf: Informe) -> None:
    """`return redirect(...), 400`: el navegador no sigue la redirección y deja una página «Redirecting...» (m4342, gimnasio)."""
    for p in pys:
        if es_prueba(p, raiz) or _es_ajeno(p):
            continue
        try:
            arbol = ast.parse(p.read_text(encoding="utf-8", errors="replace"))
        except (SyntaxError, ValueError):
            continue
        nombres = {a.asname or a.name for n in ast.walk(arbol) if isinstance(n, ast.ImportFrom) and n.module == "flask"
                   for a in n.names if a.name == "redirect"}
        for n in ast.walk(arbol):
            if not isinstance(n, ast.Return):
                continue
            llamada, codigo = n.value, None
            if isinstance(llamada, ast.Tuple) and len(llamada.elts) > 1:
                llamada, codigo = llamada.elts[0], llamada.elts[1]
            if not (isinstance(llamada, ast.Call) and isinstance(llamada.func, ast.Name) and llamada.func.id in nombres):
                continue
            if codigo is None:
                codigo = llamada.args[1] if len(llamada.args) > 1 else next((k.value for k in llamada.keywords if k.arg == "code"), None)
            valor = codigo.value if isinstance(codigo, ast.Constant) else None
            if type(valor) is int and valor != 201 and not 300 <= valor < 400:
                inf.errores.append(f"{relativa(p, raiz)}:{n.lineno}: redirige con el código {valor} y el navegador no sigue una "
                                   "redirección así: quien usa la pantalla se queda en una página en blanco que dice «Redirecting...», "
                                   "sin ver el aviso. Quita el código (`return redirect(...)`) o, si quieres responder "
                                   f"{valor}, devuelve la pantalla misma: `return render_template(...), {valor}`.")


def bat_solo_ayuda(raiz: Path, pys: list[Path], inf: Informe) -> None:
    """run.bat lanza un programa de terminal sin argumentos y este solo imprime la ayuda (m4249, gastos)."""
    entrada = entrada_bat(raiz)
    if not entrada:
        return
    bat, py = entrada
    textos = {p: p.read_text(encoding="utf-8", errors="replace") for p in pys if not p.name.startswith("test")}
    mio = textos.get(py)
    if mio is None or not SIN_ARGUMENTOS.search(mio) or not _lanza_sin_argumentos(bat, py):
        return
    if any(re.search(r"\binput\s*\(|\b(import|from)\s+(tkinter|pygame|curses|cmd|flask|django|fastapi)\b", t) or ARRANCA.search(t)
           for t in textos.values()):
        return
    inf.errores.append(f"{relativa(bat, raiz)}: lanza `{relativa(py, raiz)}` sin argumentos y el programa, sin argumentos, solo "
                       "imprime la ayuda y termina: con doble clic nadie puede usarlo. Haz que sin argumentos muestre un menú "
                       "con input() (agregar, listar, salir...), o que el .bat pida el comando con `set /p`.")


def _convierte_sin_red(f: ast.AST) -> list[tuple[int, str]]:
    """[(línea, conversión)] de int()/float() sobre un precio o cantidad del formulario que nada protege."""
    if any(_nombre_llamado(n) in ("isdigit", "isdecimal", "isnumeric") for n in ast.walk(f) if isinstance(n, ast.Call)):
        return []
    del_pedido = datos_del_pedido(f)
    protegidas = set()
    for t in (n for n in ast.walk(f) if isinstance(n, ast.Try)):
        for h in t.handlers:
            tipos = h.type.elts if isinstance(h.type, ast.Tuple) else [h.type]
            if any(x is None or ast.unparse(x).split(".")[-1] in ("Exception", "ValueError") for x in tipos):
                protegidas |= {id(x) for s in t.body for x in ast.walk(s)}
    halladas = []
    for n in ast.walk(f):
        if not (isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in ("int", "float") and n.args) or id(n) in protegidas:
            continue
        origen = ast.unparse(n.args[0])
        for nombre in (x.id for x in ast.walk(n.args[0]) if isinstance(x, ast.Name)):
            if nombre in del_pedido:
                origen += f" {nombre} {del_pedido[nombre]}"
        # `for clave, valor in request.form.items(): int(valor)`: el nombre del campo se arma en la página (prod_12) y no dice cifra,
        # pero si se convierte a número es que lo es.
        if FORMULARIO.search(origen) and "type=" not in origen and (_es_cifra(origen.lower()) or FORMULARIO_ENTERO.search(origen)):
            halladas.append((n.lineno, ast.unparse(n)))
    return halladas


def numeros_sin_atrapar(raiz: Path, rutas: list[Path], inf: Informe) -> None:
    """«1.5» o texto en una cantidad del formulario: int() lanza ValueError y la web da error 500 (m4245, ferretería)."""
    arboles = {}
    for p in rutas:
        if p.name.startswith("test") or p.name.endswith("_test.py") or "tests" in p.relative_to(raiz).parts:
            continue
        try:
            texto = p.read_text(encoding="utf-8", errors="replace")
            if re.search(r"(errorhandler|register_error_handler)\(\s*(ValueError|Exception)\b", texto):
                return
            arboles[p] = ast.parse(texto)
        except (SyntaxError, ValueError):
            continue
    for p, arbol in arboles.items():
        halladas = sorted({h for f in ast.walk(arbol) if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))
                           and not any(isinstance(x, (ast.FunctionDef, ast.AsyncFunctionDef)) and x is not f for x in ast.walk(f))
                           for h in _convierte_sin_red(f)})
        if halladas:
            lineas = ", ".join(str(n) for n, _ in halladas[:6])
            inf.errores.append(f"{relativa(p, raiz)}:{halladas[0][0]}: `{halladas[0][1][:60]}` convierte un dato del formulario sin atrapar el "
                               f"error: con texto (o «1.5» donde se espera un entero) la web da error 500 (líneas {lineas}). Envuelve la conversión en "
                               "`try: ... except ValueError:` y devuelve un mensaje de error.")


def _es_cero(n: ast.AST) -> bool:
    if isinstance(n, ast.Call) and _nombre_llamado(n) in ("Decimal", "float", "int") and len(n.args) == 1:
        n = n.args[0]
        if isinstance(n, ast.Constant) and isinstance(n.value, str):
            return n.value.strip() in ("0", "0.0", "0.00")
    return isinstance(n, ast.Constant) and type(n.value) in (int, float) and n.value == 0


def _atrapa_numero(t: ast.Try) -> list[ast.ExceptHandler]:
    """Los `except` de un try que convierte a número y que atrapan el texto que no lo es."""
    if not any(isinstance(x, ast.Call) and _nombre_llamado(x) in ("int", "float", "Decimal") for s in t.body for x in ast.walk(s)):
        return []
    return [h for h in t.handlers if h.type is None or re.search(r"Exception\b|ValueError|InvalidOperation", ast.unparse(h.type))]


def _da_cero(f: ast.FunctionDef) -> bool:
    """¿Función de conversión que, con texto que no es un número, devuelve 0?"""
    ceros = {a.arg for a, d in zip(reversed(f.args.args), reversed(f.args.defaults)) if _es_cero(d)}
    for t in (n for n in ast.walk(f) if isinstance(n, ast.Try)):
        for h in _atrapa_numero(t):
            fin = h.body[-1]
            if isinstance(fin, ast.Return) and fin.value is not None and (_es_cero(fin.value) or ast.unparse(fin.value) in ceros):
                return True
    return False


def _queda_en_cero(f: ast.AST, convierten: set[str]) -> list[tuple[int, str]]:
    """[(línea, expresión)] de precios o cantidades del formulario que con texto quedan en 0 y nadie rechaza el 0."""
    del_pedido = {t.id: ast.unparse(n.value) for n in ast.walk(f) if isinstance(n, ast.Assign)
                  and re.match(r"request\.form\b", ast.unparse(n.value)) for t in n.targets if isinstance(t, ast.Name)}

    def origen(x: ast.AST) -> str:
        for nombre in (y.id for y in ast.walk(x) if isinstance(y, ast.Name)):
            if nombre in del_pedido:
                return f"{nombre} {del_pedido[nombre]}"
        return ast.unparse(x)

    def del_formulario(x: ast.AST) -> bool:
        return bool(re.search(r"request\.form\b", origen(x))) and _es_cifra(origen(x).lower())

    destino = {id(x): n.targets[0].id for n in ast.walk(f) if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name)
               for x in ast.walk(n.value)}
    halladas = []  # (línea, expresión, variable)
    for n in ast.walk(f):
        if isinstance(n, ast.Call) and n.args and _nombre_llamado(n) in convierten and del_formulario(n.args[0]):
            halladas.append((n.lineno, ast.unparse(n), destino.get(id(n))))
        elif isinstance(n, ast.Call) and ast.unparse(n.func) == "request.form.get" and n.args:
            kw = {k.arg: k.value for k in n.keywords}
            tipo = kw.get("type") or (n.args[2] if len(n.args) > 2 else None)
            defecto = kw.get("default") or (n.args[1] if len(n.args) > 1 else None)
            if (tipo is not None and ast.unparse(tipo) in ("int", "float", "Decimal") and defecto is not None
                    and _es_cero(defecto) and _es_cifra(ast.unparse(n.args[0]).lower())):
                halladas.append((n.lineno, ast.unparse(n), destino.get(id(n))))
        elif isinstance(n, ast.Try):
            puestas = {t.id for h in _atrapa_numero(n) for a in h.body if isinstance(a, ast.Assign) and _es_cero(a.value)
                       for t in a.targets if isinstance(t, ast.Name)}
            for a in (a for s in n.body for a in ast.walk(s) if isinstance(a, ast.Assign)):
                if isinstance(a.targets[0], ast.Name) and a.targets[0].id in puestas and del_formulario(a.value):
                    halladas.append((a.lineno, ast.unparse(a), a.targets[0].id))
    cuerpo = ast.unparse(f)
    return [(linea, texto) for linea, texto, v in halladas if not (v and re.search(
        rf"\b{v} (<=|==) 0(\.0)?\b|\b{v} < 1\b|\b{v} > 0\b|\b{v} >= 1\b|\bnot {v}\b|\b0(\.0)? >= {v}\b|valid\w*\([^)]*\b{v}\b", cuerpo))]


def texto_guardado_como_cero(raiz: Path, rutas: list[Path], inf: Informe) -> None:
    """«abc» en el precio se guarda como 0 sin avisar (m4246, ferretería: `_float` devolvía 0.0)."""
    arboles = {}
    for p in rutas:
        if p.name.startswith("test") or p.name.endswith("_test.py") or "tests" in p.relative_to(raiz).parts:
            continue
        try:
            arboles[p] = ast.parse(p.read_text(encoding="utf-8", errors="replace"))
        except (SyntaxError, ValueError):
            continue
    funciones = [(p, f) for p, a in arboles.items() for f in ast.walk(a) if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))]
    convierten = {f.name for _, f in funciones if _da_cero(f)}
    for p in arboles:
        halladas = sorted({h for q, f in funciones if q == p
                           and not any(isinstance(x, (ast.FunctionDef, ast.AsyncFunctionDef)) and x is not f for x in ast.walk(f))
                           for h in _queda_en_cero(f, convierten)})
        if halladas:
            lineas = ", ".join(str(n) for n, _ in halladas[:6])
            inf.errores.append(f"{relativa(p, raiz)}:{halladas[0][0]}: `{halladas[0][1][:60]}`: si en el formulario llega texto («abc»), se "
                               f"guarda 0 sin avisar (líneas {lineas}). La conversión debe devolver None o lanzar ValueError, y la ruta mostrar "
                               "un mensaje de error sin guardar nada.")


EXISTENCIAS = re.compile(r"stock|existencia", re.IGNORECASE)
DESCUENTA_SQL = re.compile(r"(stock|existencia)\w*\s*=\s*\w*(stock|existencia)\w*\s*-", re.IGNORECASE)
JUNTA_REPETIDOS = re.compile(r"\]\s*\+=|\.get\([^()]*,\s*0\)\s*\+|\bCounter\(|\bdefaultdict\(|\blen\(set\(|(?<!session)(?<!db)\.add\(\w*(id|prod)\w*\)", re.IGNORECASE)


def _compara_existencia(bucle: ast.AST) -> bool:
    """¿Algún `if` del bucle compara el stock con una cantidad (no con un número fijo)?"""
    for c in (c for n in ast.walk(bucle) if isinstance(n, ast.If) for c in ast.walk(n.test) if isinstance(c, ast.Compare)):
        lados = [c.left, *c.comparators]
        if (any(isinstance(o, (ast.Lt, ast.LtE, ast.Gt, ast.GtE)) for o in c.ops)
                and not any(isinstance(x, ast.Constant) for x in lados)
                and sum(bool(EXISTENCIAS.search(ast.unparse(x))) for x in lados) == 1):
            return True
    return False


def _descuenta(bucle: ast.AST) -> int:
    """Línea donde el bucle resta del stock (0 si no resta o si la propia sentencia SQL lo protege)."""
    for n in ast.walk(bucle):
        if isinstance(n, ast.AugAssign) and isinstance(n.op, ast.Sub) and EXISTENCIAS.search(ast.unparse(n.target)):
            return n.lineno
        if isinstance(n, ast.Constant) and isinstance(n.value, str) and DESCUENTA_SQL.search(n.value) and ">=" not in n.value:
            return n.lineno
    return 0


def lineas_repetidas(raiz: Path, rutas: list[Path], inf: Informe) -> None:
    """Stock comprobado línea a línea y descontado después: repetir el producto lo deja negativo (m4244)."""
    arboles = {}
    for p in [*rutas, *raiz.glob("*.sql")]:
        if p.name.startswith("test") or p.name.endswith("_test.py") or "tests" in p.relative_to(raiz).parts:
            continue
        try:
            texto = p.read_text(encoding="utf-8", errors="replace")
            if re.search(r"(CHECK\s*\(|CheckConstraint\([\"'])\s*\w*(stock|existencia)", texto, re.IGNORECASE):
                return  # la base de datos no deja que quede negativo
            if p.suffix == ".py":
                arboles[p] = ast.parse(texto)
        except (SyntaxError, ValueError):
            continue
    for p, arbol in arboles.items():
        for f in (n for n in ast.walk(arbol) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))):
            if any(isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n is not f for n in ast.walk(f)):
                continue  # fábrica de rutas: cada función de dentro se mira sola
            if JUNTA_REPETIDOS.search(ast.unparse(f)):
                continue
            bucles = [n for n in ast.walk(f) if isinstance(n, (ast.For, ast.While))]
            comprueban = [b for b in bucles if _compara_existencia(b) and not _descuenta(b)]
            for b in bucles:
                linea = _descuenta(b)
                if re.search(r"\.(items|values|keys)\(\)", ast.unparse(b.iter if isinstance(b, ast.For) else b.test)):
                    continue  # recorrer un diccionario: cada producto sale una sola vez
                if linea and not _compara_existencia(b) and any(c.end_lineno < b.lineno for c in comprueban):
                    inf.errores.append(f"{relativa(p, raiz)}:{linea}: el stock se comprueba línea por línea en un bucle y se resta en otro: "
                                       "con el mismo producto en dos líneas cada una pasa y el stock queda negativo. Suma las cantidades "
                                       "por producto (`pedido[prod_id] = pedido.get(prod_id, 0) + cantidad`) y comprueba esa suma.")
                    break


def _pruebas_sin_recoger(raiz: Path, rutas: list[Path], tests: list[Path]) -> list[str]:
    """Archivos con pruebas (TestCase o test_*) cuyo nombre ni pytest ni unittest recogen: nadie las ejecuta."""
    if any(t.name in NOMBRES_DE_PRUEBAS_SUELTOS for t in tests):
        return []  # pytest recibe todas las pruebas por su nombre
    return [relativa(p, raiz) for p in rutas
            if p.stem not in ("conftest", "setup", "__init__") and not (p.name.startswith("test_") or p.name.endswith("_test.py"))
            and p.name not in NOMBRES_DE_PRUEBAS_SUELTOS and _con_pruebas(p) and _es_de_pruebas(p, raiz)]


def _es_de_pruebas(p: Path, raiz: Path) -> bool:
    """Por el nombre (check_, prueba, spec) o la carpeta; un módulo cualquiera con una clase TestCase suelta no cuenta."""
    return bool(re.search(r"(?i)(check|prueba|spec|tests?)", p.stem)) or "test" in "/".join(p.relative_to(raiz).parts[:-1]).lower()


# dist y build se copian: alguna prueba puede necesitarlos.
FUERA_DE_PRUEBAS = (".venv", "venv", "env", "node_modules", ".git", "__pycache__", ".agente", "target", ".pytest_cache")


@sin_servidor("las pruebas del proyecto")
def tests_python(raiz: Path, rutas: list[Path], python: str, inf: Informe) -> None:
    # test.py y tests.py también, si definen pruebas: el nombre que eligió Aura en una entrega con 17 pruebas, que así nunca se
    # corrieron. Un test.py que solo lanza test_app.py (m4133_neg3, p3_neg3) no es una prueba: pytest lo importaría y fallaría.
    tests = [p for p in rutas if p.name.startswith("test_") or p.name.endswith("_test.py") or "tests" in p.parts
             or (p.name in NOMBRES_DE_PRUEBAS_SUELTOS and _con_pruebas(p))]
    sin_recoger = _pruebas_sin_recoger(raiz, rutas, tests)
    hechos = inf.hechos["pruebas"] = {"archivos": len(tests), "corridas": False, "sin_recoger": sin_recoger}
    env = dict(os.environ, SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy", PYTHONUTF8="1", MPLBACKEND="Agg")
    # Con los datos en un servidor no se pide escribir ni arreglar pruebas: un modelo obediente las corre contra la base de verdad.
    servidor = base_en_servidor(raiz, env)
    for rel in [] if servidor else sin_recoger:
        inf.avisos.append(f"{rel} define pruebas pero pytest no lo recoge (el nombre debe ser test_*.py o *_test.py): "
                          "esas pruebas no se ejecutan nunca, y un «todos pasan» no las incluye.")
    if not tests:
        if not servidor and len([p for p in rutas if p.stem not in ("setup", "conftest")]) >= 1:
            inf.avisos.append("No hay tests (test_*.py). Crea tests que importen tu código y comprueben los requisitos.")
        return
    propios = _modulos_proyecto(rutas)
    programa = [p for p in archivos(raiz, *(CODIGO - {".json"})) if p not in tests and p.name not in ("setup.py", "conftest.py")]
    nombres = {p.name.lower() for p in programa}
    accesorios = any(_toca_el_codigo(p, propios, nombres) for p in archivos(raiz, ".py") if p.name == "conftest.py")
    sin_llamar, vaciadas, ajenas, llegan = [], [], [], accesorios
    for t in tests:
        try:
            arbol = ast.parse(t.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError:
            continue
        if t.name.startswith("test_") or t.name.endswith("_test.py") or t.name in NOMBRES_DE_PRUEBAS_SUELTOS:  # lo que recoge
            sin_llamar += [(relativa(t, raiz), *x) for x in preparacion_sin_llamar(arbol)]
            vaciadas += [f"{relativa(t, raiz)}::{x}" for x in pruebas_vaciadas(arbol)]
        if t.name in ("__init__.py", "conftest.py") or servidor:  # acompañan a las pruebas: no son una
            continue
        asserts = sum(isinstance(n, ast.Assert) for n in ast.walk(arbol)) + len(re.findall(r"\.assert\w+\(|pytest\.raises", t.read_text(encoding="utf-8", errors="replace")))
        if _toca_el_codigo(t, propios, nombres):
            llegan = True
            if asserts == 0:
                inf.avisos.append(f"{relativa(t, raiz)} no tiene ningún assert: no comprueba nada.")
        elif not accesorios:
            ajenas.append((relativa(t, raiz), bool(asserts) or _con_pruebas(t)))
    # Ninguna llega al programa: que pasen no dice nada de él, y el cierre no puede contarlas. Django las descubre solo.
    falsas = not llegan and programa and any(prueba for _, prueba in ajenas) and not (raiz / "manage.py").is_file()
    if falsas:
        hechos["ajenas"] = True
        inf.errores.append(f"{', '.join(rel for rel, _ in ajenas[:4])}: NO prueba tu código. Ninguna prueba importa, ejecuta ni "
                           "lee los archivos del programa, así que pasan aunque esté roto. Haz que usen el código real, sin copiar "
                           "su lógica a otro archivo. Si el código no es de Python (por ejemplo JavaScript) y no puedes ejecutarlo "
                           "desde la prueba, borra las pruebas que creaste en esta tarea y di que no hay pruebas automáticas.")
    else:
        inf.avisos += [f"{rel} no importa ningún módulo del proyecto: NO prueba tu código." for rel, _ in ajenas]
    if not servidor and (aviso := formularios_sin_probar(raiz, rutas, tests)):
        inf.avisos.append(aviso)
    if vaciadas:
        hechos["vaciadas"] = vaciadas
        inf.avisos.append(f"Pruebas que se saltan siempre y no comprueban nada: {', '.join(vaciadas[:8])}. No cuentan como probado.")
    for rel, linea, clase, metodo in sin_llamar:
        inf.errores.append(f"{rel}:{linea}: pytest NO llama a {clase}.{metodo}() porque la clase no hereda de unittest.TestCase: "
                           "las pruebas pueden escribir o borrar los datos reales. Haz `class " + clase + "(unittest.TestCase):` "
                           "(o usa setup_method). No he ejecutado las pruebas.")
    if sin_llamar:
        return  # correrlas aquí es correrlas sobre el proyecto real
    if servidor:  # sus tablas son de verdad: un setUp o un tearDown puede vaciarlas
        inf.aviso_arriba(f"SIN PROBAR las pruebas del proyecto: no las ejecuté porque la app guarda en un servidor de base de datos "
                         f"({servidor}) y podrían borrar o cambiar datos de verdad. No es un fallo del código: no cambies nada por "
                         "esto, ni escribas ni corras pruebas contra esa base; di que falta probarlo con una base de prueba.")
        inf.hechos.setdefault("sin_probar_servidor", []).append("las pruebas del proyecto (podrían borrar datos de verdad)")
        return
    # pytest solo recoge test_*.py y *_test.py: un test.py hay que dárselo por su nombre (y entonces, todos).
    suelto = [relativa(t, raiz) for t in tests] if any(t.name in NOMBRES_DE_PRUEBAS_SUELTOS for t in tests) else []

    def protegido(orden: list[str], donde: Path, segundos: float, entorno: dict) -> tuple:
        res = correr_texto(orden, donde, segundos, entorno_protegido(str(donde), str(raiz), entorno))
        shutil.rmtree(Path(donde) / "_bases_ajenas", ignore_errors=True)  # no es del proyecto: que no se cuente como suya
        return res

    en_archivos = [""]

    def vigilado(orden: list[str], donde: Path, segundos: float, entorno: dict) -> tuple:
        antes = foto_de_archivos(donde)
        res = protegido(orden, donde, segundos, entorno)
        en_archivos[0] = archivos_escritos(donde, antes)
        return res

    with copia_de_trabajo(raiz, FUERA_DE_PRUEBAS) as copia:
        if copia is None:
            inf.avisos.append(SIN_COPIA)
            return
        codigo, _ = protegido([python, "-c", "import pytest"], copia, 30, env)
        cmd = ([python, "-m", "pytest", "-q", "-x", "--no-header", "-p", "no:cacheprovider", *suelto] if codigo == 0
               else [python, "-m", "unittest", "discover", "-p", "test*.py"])
        codigo, salida, escritas, _ = correr_vigilando(copia, cmd, 180, env, FUERA_DE_PRUEBAS, vigilado)
        # Un plugin instalado que importa un controlador sin «try» tumba pytest sin ejecutar nada del proyecto: se apaga ese
        # y solo ese, que los demás pueden recoger pruebas o apuntarlas a otra base.
        omitidos, ajeno = {}, None  # {plugin: controlador}
        while "pytest" in cmd and codigo != 0 and (ajeno := rechazo_ajeno(salida)) and ajeno[1] and ajeno[1] not in omitidos:
            omitidos[ajeno[1]] = ajeno[0]
            cmd += ["-p", f"no:{ajeno[1]}"]
            codigo, salida, escritas, _ = correr_vigilando(copia, cmd, 180, env, FUERA_DE_PRUEBAS, vigilado)
        salida = sin_copia(salida, copia)
    sin = ", ".join(f"«{p}»" for p in omitidos)
    if escritas is not None:
        hechos["base_vigilada"] = bool(escritas) or codigo == 0
    if escritas:
        inf.errores.append(f"Las pruebas escriben en la base del programa ({'; '.join(escritas[:4])}). "
                           "Las corrí sobre una copia, así que tus datos no cambiaron, pero cada vez que alguien las ejecute "
                           "los ensuciará. Haz que las pruebas usen una base aparte: cambia la ruta de la base por una temporal "
                           "ANTES de crear la app, y comprueba que el programa lee esa ruta y no una fija.")
    if en_archivos[0]:
        inf.errores.append(en_archivos[0])
    if codigo != 0 and (omitidos or ajeno):
        drivers = ", ".join(sorted({*omitidos.values(), *(ajeno[:1] if ajeno else ())}))
        # Sin el plugin pueden fallar porque lo usan; si fallan por otra cosa, se enseña en vez de tirarlo.
        if codigo == 1 and not ajeno and not re.search(r"fixture '[^']+' not found|unrecognized arguments|unknown option", salida):
            inf.aviso_arriba(f"SIN PROBAR del todo las pruebas del proyecto: sin el plugin de pytest {sin} (carga {drivers}, que "
                             "no permito) fallan estas. Corrige solo lo que no venga de que falte ese plugin, y no instales ni "
                             f"quites nada:\n    {_resumen_fallo(salida)}")
        else:  # las pruebas usan ese plugin: que fallen sin él no dice nada del código
            inf.aviso_arriba("SIN PROBAR las pruebas del proyecto: un plugin de pytest instalado carga el controlador de un "
                             f"servidor de base de datos ({drivers}) y no se lo permito, y sin él no pasan. No es un fallo del "
                             "código: no cambies, instales ni quites nada por esto; di que falta probarlo.")
        inf.hechos.setdefault("sin_probar_servidor", []).append(f"las pruebas del proyecto (un plugin quiso cargar {drivers})")
        return
    if codigo not in (0, None) and falta_por_la_copia(salida, raiz, rutas):
        inf.avisos.append(_sin_comprobar("Las pruebas", _resumen_fallo(salida)))
        return
    if codigo is not None:
        hechos["corridas"] = True
        hechos.update(contar_pruebas(salida))
        hechos["corrida"] = ("-x" if "-x" in cmd else "", codigo, salida)  # para pruebas_rotas.py
    if codigo is None:
        inf.errores.append("Los tests no terminan en 180 s (¿bucle infinito o esperan input()?).")
    elif codigo == 5 and "pytest" in cmd:
        inf.avisos.append("pytest no encontró tests (las funciones deben llamarse test_*).")
    elif codigo == 5 or "Ran 0 tests" in salida:
        inf.errores.append("unittest no encontró tests: si son funciones sueltas (estilo pytest), añade pytest a "
                           "requirements.txt e instálalo en el .venv.")
    elif codigo != 0:
        inf.errores.append(f"Tests FALLAN ({' '.join(cmd[2:4])}):\n    {_resumen_fallo(salida)}")
    else:
        resumen = next((l for l in reversed(salida.splitlines()) if re.search(r"passed|OK|Ran \d+", l)), "OK")
        inf.ok.append(f"tests: {resumen.strip()}" + (f" (sin el plugin de pytest {sin}, que carga un controlador de "
                                                     "servidor)" if omitidos else ""))


def entrada_python(raiz: Path, rutas: list[Path]) -> Path | None:
    # main.py puede ser solo un blueprint (carpeta 33) y el servidor arrancar en app.py: primero el que tiene __main__.
    for nombre in ("main.py", "app.py", "juego.py", "game.py", "run.py", "__main__.py"):
        c = [p for p in rutas if p.name == nombre and "__main__" in p.read_text(encoding="utf-8", errors="replace")]
        if c:
            return min(c, key=lambda p: len(p.parts))
    for nombre in ("main.py", "app.py", "juego.py", "game.py", "run.py", "__main__.py"):
        c = [p for p in rutas if p.name == nombre]
        if c:
            return min(c, key=lambda p: len(p.parts))
    con_main = [p for p in rutas if not p.name.startswith("test")
                and "__main__" in p.read_text(encoding="utf-8", errors="replace")]
    return con_main[0] if len(con_main) == 1 else None


def _pantalla_fija(d: dict) -> str:
    """Por qué la pantalla no cambia, con lo que la sonda pulsó y vio: el modelo debe mirar su lógica, no el driver."""
    if d["un_color"]:
        return (f"la pantalla NUNCA cambia y está VACÍA (un solo color en {d['segundos_de_juego']} s de juego simulado): "
                "no dibuja nada, lo tapa con fill() después de dibujar o dibuja en una Surface que nunca copia (blit) a "
                "la de set_mode().")
    if not d["teclas"]:
        return ("la pantalla NUNCA cambia y no se pudo pulsar ninguna tecla: el bucle principal no llama a "
                "pygame.event.get() en cada frame (usa 'for evento in pygame.event.get():').")
    teclas =", ".join(f"{k}×{n}" for k, n in d["teclas"].items())
    textos = f" Textos en pantalla: {', '.join(repr(t[:60]) for t in d['textos'])}." if d["textos"] else ""
    return (f"la pantalla NUNCA cambia: en {d['segundos_de_juego']} s de juego simulado se pulsaron {teclas} y "
            f"{d['clics']} clics, y la imagen fue siempre la misma.{textos} El juego se queda ATASCADO en la primera "
            "pantalla: revisa el código que trata esas teclas (KEYDOWN) y que el cambio de estado no se deshaga en el "
            "mismo frame (p. ej. llamar a reiniciar()/reset() DESPUÉS de cambiar el estado, si ese método vuelve a "
            "poner el estado inicial). No es cosa del driver de vídeo: no toques SDL_VIDEODRIVER ni set_mode().")


def pulsar_botones_pygame(raiz: Path, rutas: list[Path], entrada: Path, python: str, env: dict, tramo: float,
                          inf: Informe) -> None:
    """Una partida más que pulsa con el ratón cada botón dibujado: con clics al azar se aciertan por suerte (m4343)."""
    duracion = max(10.0, tramo)
    with copia_de_trabajo(raiz) as copia:
        if copia is None:
            return
        destino = copia / entrada.relative_to(raiz)
        codigo, salida = correr_texto([python, str(SONDA_PYGAME), str(destino), str(duracion)], destino.parent,
                                      duracion + 25,
                                      entorno_protegido(str(copia), str(raiz), dict(env, SONDA_BOTONES="1")))
        salida = sin_copia(salida, copia)
    m = re.search(r"^SONDA (\{.*\})$", salida, re.MULTILINE)
    if codigo is None or not m:
        return
    d = json.loads(m.group(1))
    _sin_teclado(d)
    botones, rel = d.get("botones") or {}, relativa(entrada, raiz)
    if d["error"] and botones.get("ultimo") and not falta_por_la_copia(d["error"], raiz, rutas):
        inf.errores.append(f"{rel}: al pulsar «{botones['ultimo']}» con el ratón el juego FALLA:\n    "
                           + _traza_limpia(d["error"]))
    for b in botones.get("muertos", [])[:4]:
        junto = ", ".join(f"«{t}»" for t in b["junto_a"])
        inf.firme(f"{rel}: el botón «{b['texto']}»" + (f" (en la pantalla con {junto})" if junto else "") +
                  " NO HACE NADA al pulsarlo con el ratón: ni cambia nada ni ejecuta nada suyo. Conecta su acción (mira si "
                  "falta su rama en el código del clic, o si otro botón que no se ve ocupa el mismo sitio y se lo lleva).")
    if botones.get("probados"):
        inf.ok.append(f"{botones['probados']} botón(es) pulsado(s) con el ratón, uno a uno")


def _sin_teclado(d: dict) -> bool:
    """Un input() sin nadie que conteste (menú de consola) no es un fallo del programa. True si no se llegó a jugar."""
    if (d.get("error") or "").rstrip().endswith("EOFError: EOF when reading a line"):
        d["error"] = None
    return bool(d.get("pide_datos")) and not d["frames"] and not d["error"]


@sin_servidor("el programa")
def ejecutar_python(raiz: Path, rutas: list[Path], python: str, inf: Informe, segundos: int) -> None:
    entrada = entrada_python(raiz, rutas)
    if entrada is None:
        return
    fuente = entrada.read_text(encoding="utf-8", errors="replace")
    rel = relativa(entrada, raiz)
    env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8", SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy")
    es_web = any(WEB_PY.search(p.read_text(encoding="utf-8", errors="replace")) for p in rutas if not p.name.startswith("test"))
    # Con los datos en un servidor no hay copia que los proteja y arrancar ya puede escribir en ellos: no se ejecuta nada,
    # sea web, ventana, juego o consola.
    if servidor := base_en_servidor(raiz, env):
        inf.aviso_arriba(f"{rel}: {aviso_de_servidor(servidor)}")
        inf.hechos.setdefault("sin_probar_servidor", []).append(f"el programa (guarda en un servidor de datos: {servidor})")
        return
    if importa(rutas, "pygame"):  # por el import: con la palabra en un comentario, una web iba tres veces a la sonda (m4325)
        if "pygame" not in inf.tipos:
            inf.tipos.append("pygame")
        tramo = max(2.0, segundos / 3)
        total = {"frames": 0, "juego": 0, "pantallas": 0}
        visto: dict[str, list[int]] = {}  # lo dibujado en la pantalla: [veces fuera, veces visible]
        for semilla in (1, 2, 3):  # tres partidas distintas pero reproducibles, cada una desde cero
            with copia_de_trabajo(raiz) as copia:
                if copia is None:
                    inf.avisos.append(SIN_COPIA)
                    return
                destino = copia / entrada.relative_to(raiz)
                codigo, salida = correr_texto(
                    [python, str(SONDA_PYGAME), str(destino), str(tramo)], destino.parent, tramo + 25,
                    entorno_protegido(str(copia), str(raiz), dict(env, SONDA_SEMILLA=str(semilla))))
                salida = sin_copia(salida, copia)
            m = re.search(r"^SONDA (\{.*\})$", salida, re.MULTILINE)
            if codigo is None or not m:
                if "No module named 'pygame'" in salida:
                    inf.errores.append("pygame no está instalado en el entorno del proyecto: añade pygame-ce a "
                                       "requirements.txt e instálalo en .venv.")
                elif codigo is None:
                    inf.errores.append(f"{rel}: el juego NO se cierra al recibir QUIT (o se bloquea). Maneja pygame.QUIT "
                                       "en el bucle de eventos.")
                elif falta_por_la_copia(salida, raiz, rutas):
                    inf.avisos.append(_sin_comprobar(rel, cola(salida)))
                else:
                    inf.errores.append(f"{rel}: falló al arrancar:\n    {cola(salida)}")
                return
            d = json.loads(m.group(1))
            if _sin_teclado(d):
                inf.avisos.append(f"{rel} pide datos con input() antes de abrir el juego: la parte gráfica NO se ha probado; "
                                  "pruébala con tests.")
                return
            if d["error"] and falta_por_la_copia(d["error"], raiz, rutas):
                inf.avisos.append(_sin_comprobar(rel, _traza_limpia(d["error"])))
                return
            if d["error"]:
                inf.errores.append(f"{rel}: EXCEPCIÓN en la partida simulada nº {semilla} (tras {d['segundos_de_juego']} s "
                                   f"de juego con teclas aleatorias):\n    " + _traza_limpia(d["error"]))
                return
            if not d["termino_por_quit"] and d["segundos"] < tramo - 1:
                inf.avisos.append(f"{rel}: el juego se cerró solo a los {d['segundos_de_juego']} s de juego sin que nadie "
                                  "lo cerrara.")
            if d["driver"] != "dummy" and semilla == 1:
                inf.avisos.append(f"{rel}: el juego cambia SDL_VIDEODRIVER y abre una ventana de verdad al verificar. "
                                  "Quita ese código: verificar ya simula la pantalla.")
            if d["pantallas_distintas"] <= 1:
                inf.errores.append(f"{rel}: {_pantalla_fija(d)}")
                return
            if d["frames"] > 200 and d["segundos_de_juego"] == 0:
                inf.errores.append(f"{rel}: el bucle principal NUNCA llama a reloj.tick(60): el juego irá a velocidad máxima "
                                   "(injugable) y usará el 100 % de la CPU. Llama a self.reloj.tick(60) en cada vuelta.")
                return
            if d["ms_por_frame"] > 33 and d["frames"] > 0:
                inf.avisos.append(f"{rel}: cada frame tarda {d['ms_por_frame']} ms (>33 ms = menos de 30 FPS). No recrees "
                                  "superficies/degradados/fuentes en cada frame.")
            total["frames"] += d["frames"]
            total["juego"] += d["segundos_de_juego"]
            total["pantallas"] += d["pantallas_distintas"]
            for nombre, (fuera, dentro) in d.get("visto", {}).items():
                v = visto.setdefault(nombre, [0, 0])
                v[0] += fuera
                v[1] += dentro
        if any(re.search(r"MOUSEBUTTON|mouse\.get_(pressed|pos)", r.read_text(encoding="utf-8", errors="replace"))
               for r in rutas if r.suffix == ".py"):  # sin ratón no hay botón que pulsar
            pulsar_botones_pygame(raiz, rutas, entrada, python, env, tramo, inf)
        # Fuera de la pantalla las tres partidas enteras: barcos que nacen fuera y no llegan a entrar (m4341).
        nunca = sorted(((n, v[0]) for n, v in visto.items() if not v[1] and v[0] >= 30), key=lambda x: -x[1])
        for nombre, veces in nunca[:4]:
            inf.firme(f"{rel}: en las 3 partidas simuladas se dibuja SIEMPRE fuera de la pantalla: {nombre} "
                      f"({veces * 4} dibujos o más). El jugador nunca lo ve. Revisa dónde nace y hacia dónde se mueve (un "
                      "pygame.Rect solo guarda enteros: lleva la posición en decimales y cópiala al rect).")
        inf.ok.append(f"3 partidas simuladas: {total['juego']} s de juego ({total['frames']} frames, teclas aleatorias "
                      f"reproducibles), {total['pantallas']} pantallas distintas, sin excepciones")
        return
    if importa(rutas, "tkinter", "customtkinter"):  # también «import os, tkinter», que antes se ejecutaba como consola
        lanzado = entrada_bat(raiz)
        probar_tk(raiz, lanzado[1] if lanzado else entrada, python, inf, segundos, lanzado[0] if lanzado else None)
        return
    if re.search(r"\b(PyQt|PySide|wx)\b", fuente):
        inf.avisos.append(f"{rel}: app con ventana (GUI): no se abre aquí; prueba su lógica con tests.")
        return
    web, lanzado = False, None
    if es_web:
        web, lanzado = True, entrada_bat(raiz)
        if probar_web(raiz, lanzado[1] if lanzado else entrada, python, inf):
            if SIN_COPIA not in inf.avisos:
                inf.errores += siembra_repetida(raiz, lanzado[1] if lanzado else entrada, python, COPIA_FUERA)
            return
    with copia_de_trabajo(raiz) as copia:  # aunque la web no escuche o se caiga en la copia: nunca en la carpeta del usuario
        if copia is None:
            inf.avisos.append(SIN_COPIA)
            return
        destino = copia / entrada.relative_to(raiz)
        codigo, salida = correr_texto([python, str(destino)], destino.parent, segundos,
                                      entorno_protegido(str(copia), str(raiz), env))
        salida = sin_copia(salida, copia)
    if codigo is None:
        inf.ok.append(f"{rel} sigue en ejecución tras {segundos} s (servidor o bucle): arrancó sin errores")
    elif "EOFError" in salida:
        inf.avisos.append(f"{rel} pide datos con input(): pruébalo con tests o con 'echo datos| python {entrada.name}'.")
    elif codigo != 0 and falta_por_la_copia(salida, raiz, rutas):
        inf.avisos.append(_sin_comprobar(rel, cola(salida)))
    elif codigo != 0:
        inf.errores.append(f"{rel} termina con error (exit {codigo}):\n    {cola(salida)}")
    elif not (web and WEB_PY.search(fuente) and (lanzado is None or lanzado[1] == entrada)
              and servidor_ausente(raiz, entrada, lanzado, inf)):
        inf.ok.append(f"{rel} se ejecuta sin errores")


# Una web de negocio daba 500 al registrar una venta y verificar solo veía que el servidor arrancaba: se usa de verdad.
POR_ESTADO = {0: "nada (el servidor se cayó)", 404: "404: esa ruta no existe", 405: "405: esa ruta no acepta ese método",
              200: "200 (parece que fue bien), pero la página enseña un error de programa"}


def _ya_dicho(inf: Informe) -> set[tuple[str, int]]:
    """Las líneas en las que el análisis estático ya dice que un dato que no es número tira la ruta."""
    lineas = set()
    for e in inf.errores:
        if m := re.match(r"(.+?):(\d+): .*convierte un dato del formulario sin atrapar.*?\(líneas ([\d, ]+)\)", e, re.DOTALL):
            lineas |= {(m[1].replace("\\", "/"), int(n)) for n in [m[2], *m[3].split(",")]}
    return lineas


def _por_sitio(formularios: list[dict], hostiles: list[dict], dichas: set[tuple[str, int]]) -> list[list[dict]]:
    """Los fallos agrupados por el archivo:línea y el error en que acaba su traza: un float() sin atrapar salía 16 veces
    (m4325). Sin línea, cada uno por su lado; lo que el análisis estático ya dijo de esa línea no se repite."""
    grupos: dict[tuple, list[dict]] = {}
    for n, e in enumerate([*formularios, *hostiles]):
        marcos = re.findall(r'File "([^"\n]+)", line (\d+)', e["traza"])
        if not marcos:
            grupos[("", n)] = [e]
            continue
        archivo, linea = marcos[-1][0].replace("\\", "/"), int(marcos[-1][1])
        error = re.sub(r"'[^'\n]*'|\"[^\"\n]*\"", "''", e["traza"].strip().splitlines()[-1])  # sin el valor que se mandó
        if (archivo, linea) in dichas and re.match(r"(?:\w+\.)*(?:ValueError|InvalidOperation)\b", error) and not e.get("bloquea"):
            continue
        grupos.setdefault((archivo, linea, error), []).append(e)
    return list(grupos.values())


def probar_web(raiz: Path, entrada: Path, python: str, inf: Informe) -> bool:
    """Recorre la web de verdad sobre una copia (recorrido_web.py). False si no llegó a escuchar: entonces se prueba
    como un programa más."""
    accesos = accesos_del_proyecto(raiz)
    with copia_de_trabajo(raiz) as copia:
        if copia is None:
            inf.avisos.append(SIN_COPIA)
            return True  # nada más que probar: sin copia no se ejecuta
        r = recorrer(copia / entrada.relative_to(raiz), python, accesos, abrir_navegador=canal_navegador, raiz=copia,
                     al_explorar=guardar_sin_cambios, env=entorno_protegido(str(copia), str(raiz)))
    if r is None:
        return False
    r = sin_copia_en(r, copia)
    rel = relativa(entrada, raiz)
    nav, antes = r["navegador"], len(inf.errores)
    with copia_de_trabajo(raiz) as limpia:  # otra copia, sin lo que dejó el recorrido: como recién instalado
        if limpia is not None:
            inf.errores += no_entran(raiz, limpia, entrada, python, accesos)
    for p in r["plantillas"][:4]:
        pista = (" En Jinja se escribe {{ '%.2f' % x }} o {{ '{:.2f}'.format(x) }}, no {{ x:.2f }}."
                 if "got ':'" in p["error"] else "")
        if mal := next((m for h in archivos(raiz, ".html", ".htm", ".jinja", ".j2")
                        if h.as_posix().endswith("/templates/" + p["plantilla"])
                        and (m := bloque_mal(h.read_text(encoding="utf-8", errors="replace")))), None):
            pista += f" Causa: {mal[1]}"
        inf.errores.append(f"la plantilla {p['plantilla']} no compila (línea {p['linea']}: {p['error']}): toda página que "
                           f"la use da error 500.{pista}")
    avisar_bloques(r.get("bloques_tirados") or [], inf, rel)  # pantallas sin su contenido (m4325)
    for p in plantillas_sin_sustituir(entrada.parent, raiz)[:2]:
        inf.aviso_arriba(f"la plantilla {p['plantilla']} (línea {p['linea']}) enseña «{p['texto']}» tal cual: Jinja no lo sustituye (es sintaxis "
                          "de Python o de JavaScript) y quien abre la página ve el marcador escrito, no el valor. En una plantilla Jinja se escribe "
                          "{{ '%.2f'|format(x) }} (con el $ delante si es dinero).")
    externos = recursos_externos(entrada.parent, raiz)
    if externos:  # Bootstrap o jQuery de un CDN en un sistema de doble clic (ferretería 22): sin red la web pierde el estilo
        hosts = ", ".join(sorted({e["host"] for e in externos}))
        donde = ", ".join(f"{e['recurso']} ({e['archivo']})" for e in externos[:4]) + (" y más" if len(externos) > 4 else "")
        cuantos = "1 archivo se carga" if len(externos) == 1 else f"{len(externos)} archivos se cargan"
        inf.aviso_arriba(f"{cuantos} de internet ({hosts}): {donde}. Un sistema que se abre con doble clic en una computadora de negocio no debería depender de la "
                          "red: sin conexión la web pierde el estilo, o los menús y los scripts dejan de funcionar. Copia esos archivos a static/ (bájalos una vez con curl) "
                          "y enlázalos con url_for('static', filename=...), o escribe tu propio CSS; si la web necesita internet por otra razón, ignora este aviso.")
    for p in url_for_sin_ruta(entrada.parent, raiz)[:3]:
        sugerencia = f" (¿quisiste decir «{p['sugerencia']}»?)" if p["sugerencia"] else ""
        inf.errores.append(f"la plantilla {p['plantilla']} (línea {p['linea']}) usa url_for('{p['endpoint']}'), pero ninguna ruta de la web se llama así"
                           f"{sugerencia}: cuando esa parte de la página se muestre, Flask da un error 500 (BuildError); si está dentro de un «if» que no se "
                           "cumple, el botón o el enlace no se verá nunca.")
    faltan: dict[tuple, list[dict]] = {}
    for p in campos_sin_formulario(entrada.parent, raiz):
        faltan.setdefault((p["plantilla"], p["linea"], p["ruta"], p["funcion"]), []).append(p)
    for (plantilla, linea, ruta, funcion), hallados in list(faltan.items())[:3]:
        campos = [p["campo"] for p in hallados if p["tipo"] == "indexa"]
        if campos:
            leidos = " y ".join('request.form["' + c + '"]' for c in campos)
            inf.errores.append(f"el formulario de {plantilla} (línea {linea}) envía a {ruta}, pero la ruta «{funcion}» lee {leidos} y el formulario no tiene "
                               f"{'ese campo' if len(campos) == 1 else 'esos campos'}: Flask responde 400 Bad Request en cada envío y esa acción no se puede "
                               f"hacer desde la pantalla. Añade el campo al formulario (<input name=\"{campos[0]}\">) o lee el valor con "
                               f"request.form.get(\"{campos[0]}\").")
        validados = [p for p in hallados if p["tipo"] == "valida"]
        if validados:  # lo lee con .get y rechaza el envío si viene vacío: el formulario nunca lo trae y cada envío acaba en «campo obligatorio»
            campos = [p["campo"] for p in validados]
            leidos = " y ".join('request.form.get("' + c + '")' for c in campos)
            suyos = ", ".join(validados[0]["formulario"])
            inf.errores.append(f"el formulario de {plantilla} (línea {linea}) envía a {ruta}, pero la ruta «{funcion}» lee {leidos} y rechaza el envío si "
                               f"viene vacío, y el formulario no tiene {'ese campo' if len(campos) == 1 else 'esos campos'}"
                               f"{f' (sus campos son: {suyos})' if suyos else ''}: cada envío acaba en el aviso de campo obligatorio y esa acción no se "
                               f"puede hacer desde la pantalla. Usa el mismo nombre en el formulario y en la ruta (<input name=\"{campos[0]}\"> o "
                               f"request.form.get(\"<el nombre del formulario>\")).")
    efecto = {"for": "el bucle sale siempre vacío", "if": "esa parte nunca se muestra", "salida": "sale en blanco",
              "atributo": "da error 500 al pintar esa parte"}
    sin_pasar: dict[str, list[dict]] = {}
    for v in variables_sin_pasar(r.get("variables") or [], entrada.parent, raiz):
        sin_pasar.setdefault(v["plantilla"], []).append(v)
    for plantilla, vs in list(sin_pasar.items())[:3]:
        detalle = ", ".join(f"«{v['nombre']}» (línea {v['linea']}: {efecto[v['uso']]})" for v in vs[:4])
        quisiste = "; ".join(f"en vez de «{v['nombre']}» ¿«{v['sugerencia']}»?" for v in vs[:4] if v["sugerencia"])
        pasan = ", ".join(vs[0]["pasan"]) or "nada"
        texto = (f"la plantilla {plantilla} lee {detalle}, pero ninguna ruta se lo pasa: render_template solo le pasa {pasan}"
                 f"{' (' + quisiste + ')' if quisiste else ''}. Jinja no da error por una variable sin definir: la lista sale vacía, el «if» es falso "
                 "y el texto sale en blanco.")
        # un bucle sobre algo sin definir en una página que rellena JavaScript puede ser código sobrante: solo aviso
        (inf.errores if any(v["uso"] == "atributo" or v["uso"] == "for" and not v["con_js"] for v in vs) else inf.avisos).append(texto)
    por_texto: dict[str, list[str]] = {}
    for x in r.get("etiquetas") or []:
        por_texto.setdefault(x["texto"], []).append(f"{x['que']} de {x['pagina']}")
    for texto, donde in list(por_texto.items())[:2]:
        otros = f" (y {len(donde) - 1} más: {', '.join(donde[1:3])})" if len(donde) > 1 else ""
        inf.avisos.append(f"{rel}: un {donde[0]} dice «{texto}»{otros}: la plantilla pinta el valor de una variable de Python en vez de un texto, "
                          "y quien lo ve no sabe qué hace. Suele ser {{ form.submit.data }} (el valor del campo, False hasta que se envía): "
                          "usa {{ form.submit.label.text }} o escribe el texto del botón.")
    # las caídas primero; los rechazos de un botón o formulario traen su explicación (agente/rechazos.py)
    for e in [x for x in r["errores"] if "pista" not in x][:4] + [x for x in r["errores"] if "pista" in x][:4]:
        traza = e["traza"].replace(str(copia) + os.sep, "").replace("\n", "\n    ")
        inf.errores.append(f"{rel}: al {e['que']}" + (f" con {e['datos']}" if e["datos"] else "") + (f", {e['pista']}." if "pista" in e else
                           f", la web responde {POR_ESTADO.get(e['estado'], e['estado'])}" + (f":\n    {traza}" if traza else ".")))
    for e in [e for e in r.get("malos") or [] if e.get("forzado")][:2]:
        inf.avisos.append(f"{rel}: al {e['que']}, que es obligatorio, la web responde {POR_ESTADO.get(e['estado'], e['estado'])}: la pantalla no lo deja enviar, "
                          "pero el servidor se fía de ella" + (f" ({e['traza'].strip().splitlines()[-1]})" if e["traza"] else "")
                          + ". Compruébalo también en la ruta, ANTES de convertirlo con int(), y contesta con un mensaje.")
    # Los formularios con datos flojos (con datos buenos funciona: el recorrido de siempre no lo veía, m4313) y los valores que
    # ninguna pantalla manda (m4321): un mensaje por fallo, no uno por vía y por ruta.
    flojos, raros = [e for e in r.get("malos") or [] if not e.get("forzado")], (r.get("hostiles") or {}).get("fallos", [])
    grupos = _por_sitio(flojos, raros, _ya_dicho(inf))
    callados = sum(map(len, grupos)) < len(flojos) + len(raros)  # fallan líneas ya señaladas arriba: no es «sin errores»
    for fallos in grupos[:9]:
        g = fallos[0]
        traza = g["traza"].replace("\n", "\n    ")
        rutas = list(dict.fromkeys(x for e in fallos for x in (e.get("rutas") or re.findall(r"\((POST [^)]*)\)", e["que"]))))
        otras = rutas[1:]
        tambien = f" (lo mismo en {', '.join(otras[:6])}{f' y {len(otras) - 6} más' if len(otras) > 6 else ''})" if otras else ""
        bloquea = " y deja la base de datos bloqueada: después ya no se puede guardar nada" if any(e.get("bloquea") for e in fallos) else ""
        if "que" in g:  # de un formulario
            inf.errores.append(f"{rel}: al {g['que']} (datos: {g['datos']}), la web responde {POR_ESTADO.get(g['estado'], g['estado'])}"
                               + bloquea + tambien
                               + (". Con esos datos tiene que guardarse" if "que cuadra" in g["que"] else
                                  ". A quien se equivoca hay que decirle qué está mal, no enseñarle un error")
                               + (f":\n    {traza}" if traza else "."))
            continue
        if g.get("bloquea"):  # un error a mitad de guardar dejó la transacción abierta y ya no se puede guardar nada (m4323)
            inf.errores.append(f"{rel}: al probar la web con valores raros, {g['ejemplo']}. Una ruta que falla a mitad de guardar deja la conexión con la "
                               "transacción abierta: después ninguna otra ruta puede guardar nada hasta reiniciar la web. Abre la base en cada petición y "
                               "ciérrala siempre (`with sqlite3.connect(...) as con:` o `try/finally` con `con.close()`, o `teardown_appcontext`), y "
                               "captura el error (`sqlite3.IntegrityError`) para avisar al usuario en vez de dejar que caiga.")
            continue
        normal = "valores corrientes" in g["ejemplo"] or "dejó el recorrido" in g["ejemplo"]  # ya cae sin ningún valor raro (m4322)
        inf.errores.append(f"{rel}: al probar la web con {'los datos que dejó el recorrido' if normal else 'valores raros'}, {g['ejemplo']}, la web responde "
                           f"{POR_ESTADO.get(g['estado'], g['estado'])}" + tambien
                           + (". Con datos normales tiene que abrir y funcionar" if normal else
                              ". A quien se equivoca o prueba un valor raro hay que decirle qué está mal (400 con un mensaje, o un 404), no enseñarle un error")
                           + (f":\n    {traza}" if traza else "."))
    for i in (r.get("hostiles") or {}).get("invariantes", [])[:3]:
        col, _, que = i["columna"].partition("|")
        inf.errores.append(f"{rel}: al probar valores raros, {i['ejemplo']}, la base de datos guarda {'un número enorme' if que == 'enorme' else 'un negativo'} en {col}: "
                           "con cantidades o dinero eso es imposible. Rechaza ese valor en la ruta, antes de guardar, y contesta con un mensaje.")
    for x in (r.get("imposibles") or [])[:2]:
        inf.avisos.append(f"{rel}: al guardar el formulario de {x['ruta']} como administrador, la web contesta «{x['pide']}», pero esa página no "
                          "tiene ningún campo para elegirlo: el administrador no puede terminar. Añade el desplegable al formulario.")
    # Una entrega no dejaba entrar a nadie: sus tests escribían en la base real un admin de prueba y, como ya había un
    # admin, el del README no se creaba. Era un aviso y el agente terminó así.
    otro_puerto = nav and nav.get("otro_puerto")
    if (r["sin_entrar"] or (nav and nav["sin_entrar"] and accesos)) and otro_puerto:
        inf.avisos.append(f"{rel}: no pude entrar: la página llama a {otro_puerto}, con el puerto escrito, y aquí la web "
                          "escuchaba en otro. Si ese puerto está ocupado o cambia, la web deja de funcionar: usa rutas "
                          "relativas (/api/...).")
    elif (r["sin_entrar"] or (nav and nav["sin_entrar"] and accesos)) and (r.get("registro") or nav and nav.get("registro")):
        inf.avisos.append(f"{rel}: no pude entrar con los usuarios y contraseñas que da el proyecto; la web tiene "
                          "registro. Si la primera cuenta se crea registrándose, dilo en el README.")
    elif r["sin_entrar"] or (nav and nav["sin_entrar"] and accesos):
        inf.errores.append(f"{rel}: nadie puede entrar en la web con los usuarios y contraseñas que da el proyecto "
                           f"(probé {min(len(accesos), 12)}, entre ellos {', '.join(u for u, _ in accesos[:3])})."
                           + (' El formulario de entrar se envía por GET: le falta method="post".' if r.get("entrar_get")
                              else " Comprueba que la base de datos que se entrega tiene ese usuario con esa contraseña "
                              "(si los tests escriben en la base real, dejan sus usuarios y el admin no se crea) y que "
                              "la pantalla de entrar funciona."))
    elif r["entrar_js"] and not nav:
        inf.avisos.append(f"{rel}: la pantalla de entrar se envía con JavaScript y no hay navegador para usarla: solo "
                          "recorrí lo que se ve sin entrar. Prueba lo de dentro con tests que inicien sesión.")
    elif nav and nav["sin_entrar"]:
        inf.avisos.append(f"{rel}: no pude entrar (con el navegador): el proyecto no da usuarios ni contraseñas.")
    for s in r.get("sin_formulario", [])[:3]:
        inf.errores.append(f"{rel}: el enlace «{s['texto']}» de {s['desde']} no abre ningún formulario: {s['a']} vuelve a "
                           f"{s['desde']}, también con datos ya creados. Nadie puede hacer eso desde la web: {s['a']} "
                           "tiene que enseñar su formulario (GET) y guardarlo (POST).")
    if r.get("sin_enlace"):
        inf.errores.append(f"{rel}: {r['sin_enlace']}")
    inf.errores.extend(f"{rel}: {falta}" for falta in r.get("campos_sin_dato", []))
    for frase in r.get("guardar_igual", []):
        inf.errores.append(f"{rel}: {frase}")
    if r.get("login_vacio"):
        inf.errores.append(f"{rel}: la web manda a {r['login_vacio']} para entrar, pero esa página sale vacía (sin formulario, "
                           "campos, botones ni enlaces): nadie puede entrar. Mira que la plantilla de entrar rellene el bloque "
                           "que pide la plantilla base (el nombre del {% block %} tiene que ser el mismo en las dos).")
    for s in r.get("sin_permiso", [])[:3]:
        cierre = "la web le responde 403" if s["a"] is None else f"la web lo manda a {s['a']} con «{s['frase']}»"
        inf.errores.append(f"{rel}: el administrador «{s['usuario']}» entra, pero al abrir {s['ruta']} {cierre}: no puede usar "
                           "su propia sección (crear, vender...). Revisa cómo se carga el usuario en cada petición (¿el rol "
                           "llega bien al construirlo?) y que el administrador tenga el rol que piden esas rutas.")
    emp = r.get("empleado") or {}
    cuentas = r.get("cuentas") or {}
    if no := cuentas.get("no_existen"):
        inf.errores.append(f"{rel}: el README da para entrar las cuentas {', '.join(no['cuentas'])}, pero no existen en la base que "
                           f"usa la web (solo hay {', '.join(no['hay'])}) y la prueba no pudo entrar con {no['cuentas'][0]}: quien "
                           "siga el README no puede entrar con esos roles. Créalas al arrancar si no existen (con su rol, su local "
                           "si lo tiene y la contraseña con hash) o quítalas del README y de tu respuesta.")
    if emp.get("costo"):
        inf.errores.append(f"{rel}: un empleado (creado con rol de empleado desde la pantalla de usuarios) ve el costo de un producto "
                           f"(el precio de compra 7.77 que puso la prueba) en {', '.join(emp['costo'][:4])}. El costo es del "
                           "administrador: quítalo de lo que recibe el empleado en el servidor (que la plantilla o el JSON no lo "
                           "incluyan, también en atributos data-* o scripts; ocultarlo con CSS o JavaScript no sirve, el dato ya viajó).")
    for s in emp.get("abre", [])[:3]:
        que = {"ganancias": "y enseña ganancias, utilidades o costos", "alta de usuarios": "y puede dar de alta usuarios"}.get(
            s["motivo"], f"y la ve igual que el administrador (parecido {s.get('parecido')})")
        inf.errores.append(f"{rel}: un empleado (creado con rol de empleado desde la pantalla de usuarios) abre {s['ruta']} {que}: "
                           "es una sección de gestión del administrador. Ciérrala al rol de empleado en la propia ruta (403, o "
                           "redirigir con un aviso), no solo quitando el enlace del menú: el empleado escribe la URL.")
    if emp.get("error"):
        inf.errores.append(f"{rel}: un empleado (creado con rol de empleado desde la pantalla de usuarios) recibe un error de programa "
                           f"(500) al abrir {', '.join(emp['error'][:4])}, donde el administrador la abre bien. Revisa lo que esa ruta "
                           "hace con un usuario que no es administrador: ¿lee una columna o una clave que no se carga para ese rol, o "
                           "una variable que solo existe para el administrador? Mira la traza en la consola de la web.")
    ajenas = emp.get("ajenas") or []
    if ajenas:  # los pedidos y las cuentas de la base los ve quien atiende: sus pantallas sin tocar no se discuten
        de_la_base = pantallas_de_la_base(raiz, [a["ruta"] for a in ajenas])
        ajenas = [a for a in ajenas if a["ruta"] not in de_la_base]
    abiertas = [a for a in ajenas if a["motivo"] not in ("vendedor", "tabla")]
    if abiertas:
        inf.avisos.append(f"{rel}: un empleado (creado con rol de empleado desde la pantalla de usuarios) abre "
                          f"{', '.join(a['ruta'] for a in abiertas[:4])}: ventas o facturas de otros usuarios (él no ha vendido "
                          "nada). Si cada empleado solo debe ver lo suyo, filtra por el vendedor en la lista y comprueba de quién es "
                          "en el detalle (403 o 404 si no es suyo); si en este negocio los empleados ven todas las ventas, ignora "
                          "este aviso.")
    en_tabla = [a for a in ajenas if a["motivo"] == "vendedor" and all(a["ruta"] != x["ruta"] for x in abiertas)]
    if en_tabla:  # el panel de inicio con «Últimas ventas» de todos aunque /ventas ya filtre por vendedor
        donde = ", ".join(f"{a['ruta']} (vendedor {', '.join(f'«{v}»' for v in a['vendedores'])})" for a in en_tabla[:4])
        inf.avisos.append(f"{rel}: un empleado (creado con rol de empleado desde la pantalla de usuarios) ve en {donde} una lista de "
                          "ventas de otros vendedores (él no ha vendido nada). Si cada empleado solo debe ver lo suyo, filtra también "
                          "esa lista por el vendedor (el panel de inicio suele enseñar «Últimas ventas» de todos aunque /ventas ya "
                          "filtre); si en este negocio los empleados ven todas las ventas, ignora este aviso.")
    sin_columna = [a for a in ajenas if a["motivo"] == "tabla" and all(a["ruta"] != x["ruta"] for x in abiertas + en_tabla)]
    if sin_columna:  # la pantalla de venta con «ventas recientes» de todos (ferretería 22): sin columna de vendedor ni enlaces de detalle
        donde = ", ".join(f"{a['ruta']} ({a['filas']} {'fila' if a['filas'] == 1 else 'filas'}, por ejemplo con importe {a['importe']})"
                          for a in sin_columna[:4])
        inf.avisos.append(f"{rel}: un empleado (creado con rol de empleado desde la pantalla de usuarios) ve en {donde} una tabla con ventas "
                          "de otros usuarios (él no ha vendido nada). Si cada empleado solo debe ver lo suyo, filtra esa lista por el "
                          "vendedor en la consulta (la pantalla de venta suele enseñar «ventas recientes» de todos); si en este negocio "
                          "los empleados ven todas las ventas, ignora este aviso.")
    modulo = (' Esta pantalla carga un <script type="module">: las funciones de un módulo no son globales y un onclick="función()" no las ve; '
              "engancha los botones con addEventListener dentro del módulo o asigna window.función = función.")
    for e in (r.get("venta") or {}).get("errores", [])[:2]:
        if e["tipo"] == "vacio":
            inf.errores.append(f"{rel}: en la pantalla de venta {e['pagina']}, el desplegable de productos queda vacío aunque hay productos "
                               f"creados (error de JavaScript: «{e['js']}»): nadie puede vender desde esta pantalla. Mira la consola del "
                               "navegador: ¿la lista de productos que usa el script llega a la página (una variable que se define, "
                               "un fetch a la API)?")
        elif e["tipo"] == "no_registrada":
            fallo = f" (error de JavaScript: «{e['js']}»)" if e["js"] else ""
            inf.errores.append(f"{rel}: en la pantalla de venta {e['pagina']}, tras elegir un producto y una cantidad y pulsar guardar, no se "
                               f"registra la venta ({e['mensaje']}): la pantalla se queda igual sin decir nada y ni la lista de ventas ni "
                               f"las existencias cambian{fallo}. ¿El formulario no valida por un campo obligatorio que la plantilla no pinta "
                               "(el vendedor, un id), o el servidor no guarda? Una venta guardada redirige a otra pantalla o dice que se registró.")
        elif e["tipo"] == "por_get":
            inf.errores.append(f"{rel}: en la pantalla de venta {e['pagina']}, al pulsar guardar el navegador envía los datos por GET (la dirección "
                               f"acaba en «{e['mensaje']}») en vez de por POST: el <form> no lleva method=\"post\" (o el script lo envía con "
                               "this.submit() sin cambiarlo) y la ruta solo guarda con POST, así que la venta no se guarda nunca. Añade "
                               "method=\"post\" al <form>.")
        elif e["tipo"] == "sin_desplegable":
            inf.errores.append(f"{rel}: en la pantalla de venta {e['pagina']} no aparece ningún desplegable de productos aunque hay productos "
                               f"creados (error de JavaScript al cargar: «{e['js']}»): nadie puede vender desde esta pantalla. Mira la consola "
                               "del navegador: ¿la lista de productos que usa el script llega bien a la página (datos mal envueltos, una "
                               "variable sin definir)?" + (modulo if e.get("modulo") else ""))
        elif e["tipo"] == "sin_envio":
            inf.errores.append(f"{rel}: en la pantalla de venta {e['pagina']}, tras elegir un producto y pulsar guardar no se envía nada al "
                               f"servidor y el script de la página falla (error de JavaScript: «{e['js']}»): nadie puede vender desde esta "
                               "pantalla. ¿Los datos que la plantilla mete en el script llegan bien? En Jinja, JSON.parse('{{ datos }}') se rompe en "
                               "cuanto hay un producto (las comillas salen como &#34;): usa {{ datos|tojson }}."
                               + (modulo if e.get("modulo") else ""))
        elif e["tipo"] == "js_roto":
            inf.errores.append(f"{rel}: la pantalla de venta {e['pagina']} tiene un error de JavaScript («{e['js']}») y ningún desplegable de "
                               "productos: lo que el script debía pintar no aparece y es probable que no se pueda armar la venta desde ahí "
                               "(la prueba no pudo crear productos para verlo con datos). Mira la consola del navegador: ¿esa función o "
                               "variable existe y está donde la usa el script?" + (modulo if e.get("modulo") else ""))
        elif e["tipo"] == "rechazada":
            inf.errores.append(f"{rel}: en la pantalla de venta {e['pagina']}, tras elegir un producto y una cantidad y pulsar guardar, la web "
                               f"responde «{e['mensaje']}» y la venta no se registra (ni la lista de ventas ni las existencias cambian). "
                               "Quien vende no puede vender desde esta pantalla: busca ese error en el código que guarda la venta.")
        elif e["tipo"] == "sin_derecho":
            quien = f"«{e['usuario']}»" if e.get("usuario") else "quien entra"
            inf.errores.append(f"{rel}: en la pantalla de venta {e['pagina']}, {quien} ve los productos y el botón de cobrar, pero al cobrar la web responde "
                               f"«{e['mensaje']}»: no puede vender. O la pantalla le deja elegir lo que le falta (el local, por ejemplo) y la venta se guarda, o esa "
                               "cuenta nace ya con ello; y si de verdad no debe vender, que no vea el botón. Vende una vez entrando con esa cuenta.")
        elif e["tipo"] == "defecto":
            inf.errores.append(f"{rel}: en la pantalla de venta {e['pagina']}, la venta se registra eligiendo otra opción, pero con {e['defecto']} tal como "
                               f"viene (lo que hace quien no toca el desplegable) la web responde «{e['mensaje']}» y no se registra. ¿Un id vacío llega a "
                               "la base como texto ('') en vez de NULL (usa `valor or None`), o la ruta exige el campo y no avisa? Vende una vez sin tocar "
                               "ese desplegable.")
        else:
            inf.errores.append(f"{rel}: en la pantalla de venta {e['pagina']}, tras elegir un producto y una cantidad y pulsar guardar, la "
                               f"web responde «{e['mensaje']}»: la venta no se guarda desde la pantalla. ¿El campo con las líneas va fuera "
                               "del <form> (un formulario solo envía sus propios campos), el JavaScript no lo rellena antes de enviar, o manda las "
                               "líneas en otro formato del que lee el servidor?")
    neg = r.get("negocio") or {}
    for ruta in neg.get("informe_cero", [])[:2]:
        inf.avisos.append(f"{rel}: el informe {ruta} enseña todos sus importes en 0 aunque hay ventas ({neg['ventas'][1]} en "
                          f"{neg['ventas'][0]}). ¿El filtro por defecto deja fuera las ventas de hoy (una fecha de fin sin la hora, el "
                          "mes mal calculado, UTC frente a la hora local)? Quien abre el informe quiere ver cuánto ha ganado, sin tocar "
                          "ningún filtro.")
    for ruta in neg.get("facturas_vacias", [])[:2]:
        inf.avisos.append(f"{rel}: hay ventas ({neg['ventas'][1]} en {neg['ventas'][0]}), pero la lista de facturas {ruta} está vacía y "
                          "no hay ningún botón para generarlas: ¿se crea la factura y no se guarda (falta el commit) o no se crea?")
    mal_pintado.contar(rel, r.get("mal_pintado"), inf, raiz)
    if nav and nav.get("login_invisible"):
        etiqueta, ident, clases, como = nav["login_invisible"]
        quien = etiqueta + (f"#{ident}" if ident else "") + "".join("." + c for c in clases.split())
        inf.errores.append(f"{rel}: la pantalla de entrar sale en blanco: el formulario está en la página, pero {quien} lo "
                           f"oculta ({como}) y no se ve ningún campo, botón ni texto. Nadie puede entrar. Revisa el CSS de "
                           "esa clase (¿existe la regla que la enseña, como .active o .visible?).")
    if nav and nav.get("sin_autorizacion"):
        s = nav["sin_autorizacion"]
        rutas = ", ".join(f"GET {x['ruta']} ({x['estado']})" for x in s[:4])
        inf.errores.append(f"{rel}: después de entrar como {s[0]['usuario']}, la pantalla pide {rutas}"
                           + (f" y {len(s) - 4} más" if len(s) > 4 else "") + " y la API le responde que no está autorizada, "
                           "recién entrado: o la petición sale sin su credencial (la cabecera Authorization o la cookie), o "
                           "el servidor no acepta la que le llega (¿se compara con el valor que se guardó al entrar?). De "
                           "las dos formas las listas salen vacías. Llama a la API con una sola función que ponga siempre la "
                           "credencial, en vez de un fetch suelto en cada pantalla.")
    if nav and nav.get("clave_a_la_vista"):
        inf.errores.append(f"{rel}: después de entrar como {nav['usuario']}, la pantalla de entrar sigue a la vista y la "
                           "aplicación aparece debajo: quien la usa cree que no ha entrado. Revisa cómo se oculta (una "
                           "regla CSS con display puede ganar a la clase que la oculta).")
    if nav and nav.get("menu_quieto"):
        inf.errores.append(f"{rel}: al pulsar en el menú {', '.join('«' + t + '»' for t in nav['menu_quieto'][:6])}, la "
                           "pantalla no cambia: no carga otra página ni enseña otra sección. Revisa que cada entrada "
                           "lleve a una página que existe o enseñe una sección que está en esa misma página.")
    for b in (nav or {}).get("nuevo_sin_campos", [])[:3]:
        inf.errores.append(f"{rel}: en «{b['seccion']}», el botón «{b['texto']}» no abre nada para rellenar"
                           + (f" (error de JavaScript: {b['js'][0]})" if b["js"] else "") + ".")
    if nav and nav["avisos_js"]:
        inf.avisos.append(f"{rel}: errores de JavaScript en la página: " + " | ".join(nav["avisos_js"][:3]))
    if r["rotos"]:
        inf.avisos.append(f"{rel}: enlaces que dan 404: {', '.join(r['rotos'][:5])}")
    if nav and nav.get("cambio_clave"):
        inf.avisos.append(f"{rel}: NO CONCLUYENTE: al entrar como {nav['usuario']} la web pide cambiar la contraseña antes de "
                          "seguir, y esta prueba no la cambia: lo de dentro (menús, formularios) no se pudo recorrer, así que "
                          "no se sabe si funciona. Pruébalo tú, o con una prueba que cambie la contraseña y siga.")
    elif len(inf.errores) == antes and not callados:
        hecho = (f"{nav['secciones']} secciones y {nav['formularios']} formularios guardados con el navegador" if nav
                 else f"{r['paginas']} páginas y {r['formularios']} formularios enviados")
        inf.ok.append(f"{rel}: usé la web de verdad: {hecho}" + (f" entrando como {r['usuario']}" if r["usuario"] else "")
                      + (" y como un empleado creado desde la pantalla de usuarios (no ve el costo ni las secciones de gestión)"
                         if emp.get("entro") else "")
                      + (f"; también abrí sus páginas como {', '.join(f'{u} ({rol})' for u, rol in cuentas['entraron'])}"
                         if cuentas.get("entraron") else "") + ", sin errores")
    # Lo que la prueba no pudo hacer se dice, y terminar no lo da por comprobado: callado parecía que todo estaba bien (m4311).
    sin_probar = [f"la venta: {r['venta_motivo']}"] if r.get("venta_motivo") else []
    sin_probar += cuentas.get("sin_entrar", [])
    if nav and nav.get("cortado"):
        sin_probar.append(f"todas las secciones de la web: la prueba con el navegador se cortó ({nav['cortado']})")
    elif nav and nav.get("sin_tiempo"):
        sin_probar.append(f"las secciones {', '.join(f'«{t}»' for t in nav['sin_tiempo'][:8])}: se acabó el tiempo de la "
                          "prueba con el navegador antes de abrirlas")
    if barrido := barrido_sin_probar(r.get("hostiles") or {}):
        sin_probar.append(barrido)
    for que in reversed(sin_probar):
        inf.aviso_arriba(f"{rel}: SIN PROBAR {que}. Esta prueba no sabe si funciona, y puede que no sea un fallo: compruébalo tú con esa "
                         "cuenta (test_client o ver_pantalla) y arregla solo lo que falle de verdad; no metas datos ni cambies el programa "
                         "solo para contentar a esta prueba.")
    if nav and nav.get("cambio_clave"):  # su aviso ya está arriba
        sin_probar.append(f"lo de dentro de la web: al entrar como {nav['usuario']} pide cambiar la contraseña")
    if sin_probar:
        inf.hechos.setdefault("sin_probar", []).extend(sin_probar)
    return True


# Una entrega acababa su run.bat en «python app.py», pero app.py solo definía create_app(): nadie la llamaba ni hacía
# app.run, no se abría ningún servidor y verificar decía «se ejecuta sin errores». Sin .bat puede arrancarse con
# `flask run` o un servidor de producción: entonces solo se avisa, y nada si el proyecto lo nombra.
OTRO_ARRANQUE = re.compile(r"(?i)\bflask\s+(?:--app\b|run\b)|\b(?:uvicorn|gunicorn|waitress|hypercorn)\b|\bfastapi\s+(?:dev|run)\b")
# Un gestor de consola con un modo web opcional también crea un HTTPServer: si el programa pone algo a servir en algún sitio
# (aunque sea en un modo), no se marca.
SIRVE = re.compile(r"\.run\s*\(|\bserve_forever\b|\brun_simple\s*\(|\bwaitress\.serve\b|\.serve\s*\(")


def servidor_ausente(raiz: Path, entrada: Path, lanzado: tuple[Path, Path] | None, inf: Informe) -> bool:
    """Marca una web cuyo programa termina sin servir nada. False si el proyecto se arranca de otra forma."""
    if SIRVE.search(entrada.read_text(encoding="utf-8", errors="replace")):
        return False
    rel = relativa(entrada, raiz)
    consejo = 'Llama a app.run(...) (Flask) o uvicorn.run(...) (FastAPI) al final, dentro de `if __name__ == "__main__":`.'
    if lanzado:
        inf.errores.append(f"{rel}: crea la aplicación web pero nunca la pone a servir: `python {entrada.name}` (lo que abre "
                           f"{lanzado[0].name}) termina sin abrir ningún servidor, así que con doble clic no se ve nada. {consejo}")
        return True
    for p in (*raiz.glob("*.bat"), *raiz.glob("*.cmd"), *raiz.glob("*.sh"), *raiz.glob("*.md"), raiz / "Procfile"):
        try:
            if OTRO_ARRANQUE.search(p.read_text(encoding="utf-8", errors="replace")[:20000]):
                return False
        except OSError:
            continue
    inf.avisos.append(f"{rel}: crea la aplicación web pero al ejecutarlo termina sin abrir ningún servidor. Si se arranca con "
                      f"`flask run` o un servidor de producción, ignóralo; si no, {consejo[0].lower() + consejo[1:]}")
    return True


# Una peluquería en tkinter terminó con verificar en verde y fallaba nada más entrar (ttk.Notebook.add de un frame
# nieto): la app solo se ejecutaba hasta su bucle de eventos. La sonda la usa sin enseñar ventanas, sobre una copia.
FASE_TK = {"arranque": "abrir la ventana", "entrar": "entrar (usuario y contraseña)", "pestanas": "cambiar de pestaña"}


# Una peluquería terminó con run.bat lanzando «python -m app»: app.py solo definía funciones y la ventana se abría en
# __main__.py. Con doble clic no se veía nada y verificar, que había elegido app.py por su nombre, decía «se ejecuta sin
# errores». La app se prueba por donde la abre el .bat de doble clic.
NO_ABRE = re.compile(r"(?i)^(test|prueba|instal|setup|build|compil)")
OBJETIVO_PY = re.compile(r'(?i)(?:\b(?:python[w3]?|pyw?)(?:\.exe)?(?:\s+-3(?:\.\d+)?)?|%PY%)"?\s+'
                         r'(?:-m\s+([\w.]+)|"([^"]+\.pyw?)"|([^\s"&|<>]+\.pyw?)\b|(\.)(?=[\s"]|$))')


# Lo que deja la app abierta: un servidor o una ventana. Un run.bat hacía «python seed.py» y luego «python app.py»;
# verificar probaba seed.py (siembra datos y termina) y la web, con el login roto, nunca se usó.
ARRANCA = re.compile(r"\bFlask\s*\(|\bFastAPI\s*\(|\.run\s*\(|uvicorn\.run|serve_forever|mainloop\s*\(|\.exec_?\s*\(")


def _destinos(carpeta: Path, m: re.Match) -> list[Path]:
    """Los archivos que puede abrir un lanzamiento encontrado con OBJETIVO_PY."""
    modulo, citado, suelto, punto = m.groups()
    if modulo:
        base = carpeta / modulo.replace(".", "/")
        return [base.with_name(base.name + ".py"), base / "__main__.py"]
    return [carpeta / ("__main__.py" if punto else (citado or suelto).replace("%~dp0", ""))]


def entrada_bat(raiz: Path) -> tuple[Path, Path] | None:
    """(.bat, .py que abre) para el .bat de doble clic: python app.py, "%PY%" -m app, python . (su __main__.py). Si el
    .bat lanza varios (preparar datos y después la app), el que arranca algo; si no se distingue, el último."""
    lotes = sorted((b for b in raiz.glob("*.bat") if not NO_ABRE.match(b.stem)),
                   key=lambda b: (not re.match(r"(?i)(run|abrir|iniciar|ejecutar|start|app|main)", b.stem), b.name.lower()))
    for b in lotes:
        encontrados: list[Path] = []
        for linea in b.read_text(encoding="utf-8", errors="replace").splitlines():
            if re.match(r"(?i)\s*@?(rem\b|::|echo\b)", linea):
                continue
            for m in OBJETIVO_PY.finditer(linea):
                encontrados += [c for c in _destinos(raiz, m) if "%" not in str(c) and c.is_file()
                                and not c.name.startswith("test") and c not in encontrados][:1]
        if encontrados:
            arrancan = [c for c in encontrados if ARRANCA.search(c.read_text(encoding="utf-8", errors="replace"))]
            return b, (arrancan or encontrados)[-1]
    return None


def _sonda_tk(raiz: Path, entrada: Path, python: str, tramo: int, claves: list[str], usuarios: list[str],
              excluir: list[str]) -> tuple[int | None, str, dict | None]:
    """Una pasada de la sonda sobre una copia nueva del proyecto: (código, salida, lo que imprime la sonda)."""
    with copia_de_trabajo(raiz) as copia:
        if copia is None:
            return None, SIN_COPIA, None
        dialogos = copia / ".agente_dialogos"  # lo que la app «guarda» con un diálogo: dentro, que es donde puede escribir
        dialogos.mkdir()
        env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8", SONDA_CLAVES=json.dumps(claves),
                   SONDA_USUARIOS=json.dumps(usuarios), SONDA_EXCLUIR=json.dumps(excluir), SONDA_SALIDA=str(dialogos))
        destino = copia / entrada.relative_to(raiz)
        codigo, salida = correr_texto([python, str(SONDA_TK), str(destino), str(tramo)], destino.parent, tramo + 25,
                                      entorno_protegido(str(copia), str(raiz), env))  # nunca se escribe en la del usuario
    salida = salida.replace(str(copia) + os.sep, "")
    m = re.search(r"^SONDA_TK (\{.*\})$", salida, re.MULTILINE)
    if not m:
        return codigo, salida, None
    d = json.loads(m.group(1))
    for e in d["errores"]:  # sin la carpeta de la copia ni los marcos de dentro de tkinter (su línea de código va detrás)
        e["traza"] = re.sub(r'\n\s*File "[^"\n]*[\\/]tkinter[\\/][^\n]*\n[^\n]*', "",
                            _traza_limpia(e["traza"]).replace(str(copia) + os.sep, ""))
    return codigo, salida, d


def _fallo_grave(rel: str, d: dict, inf: Informe) -> bool:
    """Excepción al abrir, entrar o cambiar de pestaña, o ninguna ventana a la vista: ERROR."""
    como = f" (como «{d['entrar']['usuario']}»)" if d.get("entrar") and d["entrar"]["usuario"] is not None else ""
    graves = [e for e in d["errores"] if e["fase"] in FASE_TK]
    if graves:
        e = graves[0]
        inf.errores.append(f"{rel}: EXCEPCIÓN al {FASE_TK[e['fase']]}{como if e['fase'] != 'arranque' else ''}: el "
                           "usuario se queda ahí sin poder seguir (verificar usa la app sin enseñar la ventana):\n    "
                           f"{e['traza']}")
        return True
    if d.get("sin_ventana"):
        cuando = "al abrir el programa" if d["sin_ventana"] == "arranque" else f"después de entrar{como}"
        inf.errores.append(f"{rel}: {cuando} no queda ninguna ventana a la vista: la app oculta o cierra la que el "
                           "usuario tiene que ver (withdraw(), iconify() o destroy()) y no ve nada. Si la ventana "
                           "principal se construye en la misma raíz que la de entrar, no la ocultes: quita solo los "
                           "widgets del formulario de entrar.")
        return True
    return False


# Dos peluquerías con dueña y empleada terminaron con roles que no limitaban nada: en una, la empleada veía las
# ganancias; en otra, cualquiera pulsaba «Entrar como Dueña» sin contraseña. La sonda entra como cada usuario del código
# y compara lo que ve y puede hacer cada uno (pestañas, botones, menús y mensajes al usarlos).
ROLES = re.compile(r"(?i)\b(?:rol|role|roles|perfil|permisos?|es_admin|is_admin)\b")


def _vista(d: dict, usuarios: list[str]) -> tuple:
    # Rutas (cada pasada usa otra carpeta temporal), usuarios y números no distinguen un rol de otro.
    quitar = re.compile("|".join([r"[A-Za-z]:[\\/][^\s'\"]*", *map(re.escape, sorted(usuarios, key=len, reverse=True)),
                                  r"\d+"]), re.IGNORECASE)
    v = d.get("vista") or {}
    limpio = [{quitar.sub("", str(t)).strip() for t in v.get(k, [])} - {""} for k in ("pestanas", "botones", "menus")]
    limpio.append({quitar.sub("", m["texto"]).strip() for m in d["mensajes"] if m["fase"] in ("pestanas", "botones")})
    return tuple(tuple(sorted(s)) for s in limpio)


def probar_tk(raiz: Path, entrada: Path, python: str, inf: Informe, segundos: int, bat: Path | None = None) -> None:
    rel = relativa(entrada, raiz)
    tramo = min(20, max(5, segundos))
    claves = claves_del_proyecto(raiz)
    usuarios = usuarios_del_proyecto(raiz, claves)
    codigo, salida, d = _sonda_tk(raiz, entrada, python, tramo, claves, usuarios, [])
    if d is None:
        if salida == SIN_COPIA:
            inf.avisos.append(SIN_COPIA)
        elif codigo is None and "SONDA_TK_VENTANA" in salida:
            inf.avisos.append(f"{rel}: la ventana no se pudo recorrer en {tramo} s (¿espera algo sin volver al bucle de "
                              "eventos?).")
        elif codigo is None:
            inf.ok.append(f"{rel} sigue en ejecución tras {tramo} s (servidor o bucle): arrancó sin errores")
        elif "No module named 'tkinter'" in salida or "No module named '_tkinter'" in salida:
            inf.avisos.append(f"{rel}: el Python del proyecto no tiene tkinter: la ventana no se ha probado.")
        elif falta_por_la_copia(salida, raiz, archivos(raiz, ".py", ".pyw")):
            inf.avisos.append(_sin_comprobar(rel, cola(salida)))
        else:
            inf.errores.append(f"{rel}: falló al arrancar:\n    {cola(salida)}")
        return
    if _fallo_grave(rel, d, inf):
        return
    for e in [e for e in d["errores"] if e["fase"] == "botones"][:2]:
        inf.avisos.append(f"{rel}: EXCEPCIÓN al pulsar un botón o una opción del menú con los campos vacíos (la sonda "
                          f"pulsa cada uno una vez):\n    {e['traza']}")
    if not d["bucle"]:
        ventanas = [p for p in archivos(raiz, ".py", ".pyw") if not p.name.startswith("test")
                    and re.search(r"\bmainloop\s*\(", p.read_text(encoding="utf-8", errors="replace"))]
        if bat and ventanas:
            otros = [relativa(p, raiz) for p in ventanas if p.resolve() != entrada.resolve()]
            inf.errores.append(f"{relativa(bat, raiz)} abre {rel}, que termina sin abrir ninguna ventana: con doble clic el "
                               "usuario no ve nada. " + (f"La ventana se abre en {', '.join(otros[:2])}: haz que {bat.name} "
                               "ejecute ese archivo." if otros else "Su mainloop() nunca se ejecuta: llama a lo que crea "
                               "la ventana."))
            return
        inf.ok.append(f"{rel} se ejecuta sin errores (no llega a abrir el bucle de la ventana)")
        return
    hecho = []
    # Una peluquería creaba la base de datos antes de mirar si era la primera vez y nunca creaba admin/admin123: con lo
    # que decían el código y el resumen no entraba nadie. Si el proyecto da un usuario y su contraseña juntos y la
    # pantalla de entrar los rechaza, el usuario no podrá usar la app.
    if (ent := d["entrar"]) is not None and ent["usuario"] is None and ent.get("campo_usuario"):
        pares = {}  # el primer usuario de cada contraseña
        for u, c in pares_del_proyecto(raiz, claves, usuarios):
            if u in usuarios[:12] and c in claves[:6]:
                pares.setdefault(c, u)
        pares = [(u, c) for c, u in pares.items()]
        if pares:
            dice = next((m["texto"] for m in d["mensajes"] if m["fase"] == "entrar"), "")
            inf.errores.append(f"{rel}: con los usuarios y contraseñas que da el proyecto ("
                               + ", ".join(f"«{u}» / «{c}»" for u, c in pares[:2]) + ") no se puede entrar"
                               + (f" (la app dice «{dice[:120]}»)" if dice else "") + ": nadie podrá usar la app. "
                               "Comprueba que esos usuarios existen de verdad al abrirla, también cuando la base de "
                               "datos ya estaba creada.")
            return
    if ent is not None:
        hecho.append(f"entró como «{ent['usuario']}»" if ent["usuario"] is not None else
                     f"pantalla de entrar: no dio con usuario y contraseña del código (probó {ent['intentos']}); lo de "
                     "después no se probó")
    hecho.append(f"{d['pestanas']} pestañas y {d['botones']} botones pulsados, {len(d['mensajes'])} mensajes")
    con_roles = any(ROLES.search(p.read_text(encoding="utf-8", errors="replace"))
                    for p in archivos(raiz, ".py", ".pyw") if not p.name.startswith("test"))
    if con_roles and ent is not None and ent["usuario"] is not None:
        vistas = [(ent["usuario"], _vista(d, usuarios))]
        for _ in range(2):  # hasta 3 usuarios distintos
            _, _, d2 = _sonda_tk(raiz, entrada, python, tramo, claves, usuarios, [u for u, _ in vistas])
            if d2 is None or not d2.get("entrar") or d2["entrar"]["usuario"] is None:
                break
            if _fallo_grave(rel, d2, inf):
                return
            vistas.append((d2["entrar"]["usuario"], _vista(d2, usuarios)))
        nombres = " y ".join(f"«{u}»" for u, _ in vistas)
        if len(vistas) >= 2 and all(v == vistas[0][1] for _, v in vistas[1:]):
            p, b, m, _ = vistas[0][1]
            inf.errores.append(f"{rel}: como {nombres} se ve y se puede hacer exactamente lo mismo ({len(p)} pestañas, "
                               f"{len(b)} botones y {len(m)} órdenes de menú, con los mismos mensajes): los roles no "
                               "limitan nada. Haz que cada rol vea y use solo lo suyo.")
            return
        if len(vistas) >= 2:
            hecho.append(f"entró también como {' y '.join(f'«{u}»' for u, _ in vistas[1:])}: cada uno ve distinto")
    elif con_roles and ent is None and len(set(d.get("como_rol", []))) >= 2:
        botones = ", ".join(f"«{t}»" for t in sorted(set(d["como_rol"]))[:3])
        inf.errores.append(f"{rel}: deja elegir el rol con botones ({botones}) sin pedir contraseña: cualquiera entra con "
                           "el rol que quiera y ve lo que ese rol tiene prohibido. Pide usuario y contraseña al abrir y "
                           "aplica el rol de quien entra.")
        return
    if d.get("abiertos"):
        hecho.append(f"{len(d['abiertos'])} archivos o programas que abriría fuera de la app (no se abrieron)")
    inf.ok.append(f"{rel}: ventana usada sin enseñarla, sin excepciones ({'; '.join(hecho)})")


# ---------------------------------------------------------------- HTML / JS
# Lo único que el navegador ejecuta como JavaScript: sin type, module y los tipos MIME de JavaScript. Otro type es un
# bloque de datos (importmap, ld+json, text/babel, plantillas, shaders) y node --check acusaba código correcto.
TIPOS_JS = frozenset(
    {"", "module"} | {f"application/{t}" for t in ("javascript", "ecmascript", "x-javascript", "x-ecmascript")}
    | {f"text/{t}" for t in ("javascript", "ecmascript", "x-javascript", "x-ecmascript", "jscript", "livescript")}
    | {f"text/javascript1.{n}" for n in range(6)})


class _HtmlInfo(html.parser.HTMLParser):
    VACIOS = frozenset({"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source",
                        "track", "wbr", "param", "!doctype"})

    def __init__(self):
        super().__init__()
        self.ids, self.refs, self.scripts, self.pila, self.mal_cerradas = [], [], [], [], []
        self._tipo, self._en_script = "", False  # scripts: (type, código) de cada <script> en línea

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if a.get("id"):
            self.ids.append(a["id"])
        for k in ("src", "href"):
            v = (a.get(k) or "").strip()
            if v and not re.match(r"(https?:|//|data:|#|mailto:|javascript:|tel:|\{|\$)", v) and not (tag == "a" and not v.endswith((".html", ".htm"))):
                self.refs.append(v.split("?")[0].split("#")[0])
        if tag == "script":
            self._en_script = not a.get("src")
            self._tipo = (a.get("type") or "").strip().lower()
        if tag not in self.VACIOS and not tag.startswith("!"):
            self.pila.append(tag)

    def handle_endtag(self, tag):
        if tag == "script":
            self._en_script = False
        if tag in self.pila:
            while self.pila and self.pila[-1] != tag:
                self.mal_cerradas.append(self.pila.pop())
            self.pila.pop()

    def handle_data(self, data):
        if self._en_script and data.strip():
            self.scripts.append((self._tipo, data))


CDN = re.compile(r"cdnjs\.cloudflare\.com/ajax/libs/([\w.-]+)/(r?\d[\d.]*)|"
                 r"(?:cdn\.jsdelivr\.net/npm|unpkg\.com)/(@?[\w.-]+(?:/[\w.-]+)?)@(\d[\d.]*)")
_ULTIMAS: dict[str, str | None] = {}


def ultima_npm(paquete: str) -> str | None:
    """Versión actual en npm (None sin red o si no existe); se recuerda durante la sesión."""
    if paquete not in _ULTIMAS:
        url = f"https://registry.npmjs.org/{urllib.parse.quote(paquete, safe='@/')}/latest"
        try:
            with urllib.request.urlopen(url, timeout=5) as r:
                _ULTIMAS[paquete] = json.loads(r.read())["version"]
        except Exception:
            _ULTIMAS[paquete] = None
    return _ULTIMAS[paquete]


def _atrasada(usada: str, actual: str) -> bool:
    u, a = ([int(x) for x in re.findall(r"\d+", v)[:2]] + [0, 0] for v in (usada, actual))
    return a[0] - u[0] >= 2 if a[0] >= 1 else a[1] - u[1] >= 30  # 0.x (three): 30 versiones menores


def librerias_cdn(raiz: Path, htmls: list[Path], inf: Informe) -> None:
    """Librerías cargadas desde un CDN con una versión muy antigua (p. ej. three.js r128 de 2021)."""
    vistas = set()
    for h in htmls:
        for m in CDN.finditer(h.read_text(encoding="utf-8", errors="replace")):
            nombre, usada = (m.group(1), m.group(2)) if m.group(1) else (m.group(3), m.group(4))
            if usada.startswith("r"):  # cdnjs publica three.js como r128 = 0.128.0
                usada = f"0.{usada[1:]}.0"
            if (nombre, usada) in vistas:
                continue
            vistas.add((nombre, usada))
            # cdnjs "three.js" es npm "three" (en npm hay un "three.js" abandonado): gana la versión más alta
            candidatos = [(p, v) for p in dict.fromkeys((nombre, re.sub(r"\.js$", "", nombre, flags=re.IGNORECASE).lower()))
                          if (v := ultima_npm(p))]
            paquete, actual = max(candidatos, key=lambda c: [int(x) for x in re.findall(r"\d+", c[1])],
                                  default=(None, None))
            if actual and _atrasada(usada, actual):
                consejo = (' como módulo ES: <script type="importmap"> + import * as THREE from "three" (guia web)'
                           if paquete == "three" else "")
                inf.errores.append(f"{relativa(h, raiz)}: {nombre} {usada} está DESACTUALIZADA (la actual es {actual}). "
                                   f"Usa la versión actual{consejo}.")


def es_plantilla(h: Path, raiz: Path) -> bool:
    """Plantilla de servidor (Jinja, Django): {{ url_for(...) }} y {% %} no son HTML ni JS hasta que el servidor la entrega."""
    return "templates" in h.relative_to(raiz).parts or "{%" in h.read_text(encoding="utf-8", errors="replace")


def html_estatico(raiz: Path, htmls: list[Path], jss: list[Path], inf: Informe) -> None:
    for h in htmls:
        p = _HtmlInfo()
        p.feed(h.read_text(encoding="utf-8", errors="replace"))
        for i in {x for x in p.ids if p.ids.count(x) > 1}:
            inf.avisos.append(f"{relativa(h, raiz)}: id '{i}' repetido.")
        for ref in p.refs:
            if not ((raiz / ref.lstrip("/")) if ref.startswith("/") else (h.parent / ref)).exists():
                inf.errores.append(f"{relativa(h, raiz)} referencia '{ref}' y NO existe.")
        abiertas = [t for t in p.mal_cerradas + p.pila if t not in ("html", "body", "head", "p", "li", "td", "tr", "option")]
        if abiertas:
            inf.avisos.append(f"{relativa(h, raiz)}: etiquetas sin cerrar: {', '.join(sorted(set(abiertas)))[:120]}")
        for i, (tipo, s) in enumerate(p.scripts):
            nombre = f"{relativa(h, raiz)} <script> #{i + 1}"
            if tipo in TIPOS_JS:
                if (js := js_sin_jinja(s) if es_plantilla(h, raiz) else s) is not None:
                    _node_check(raiz, js, nombre, inf, tipo == "module")
            elif tipo in ("importmap", "speculationrules") or tipo.endswith(("/json", "+json")):
                try:
                    json.loads(s)
                except json.JSONDecodeError as e:
                    # un importmap roto deja la página sin sus módulos: error. El resto son datos: aviso.
                    (inf.errores if tipo == "importmap" else inf.avisos).append(
                        f'{nombre} (type="{tipo}"): JSON mal escrito en su línea {e.lineno}: {e.msg}')
    cargas = cache(partial(_cargas_html, raiz))  # solo se miran los .html si algún .js tiene JSX, y una vez
    jsx = [relativa(j, raiz) for j in jss if _node_check(raiz, j, relativa(j, raiz), inf, cargas=cargas)]
    if jsx:
        inf.avisos.append(f"{len(jsx)} archivo(s) .js con JSX ({', '.join(jsx[:3])}{', …' if len(jsx) > 3 else ''}): Node no "
                          "entiende JSX y no se comprobó su sintaxis. Es normal en React o Docusaurus: no los cambies por esto.")


# getElementById("x") / querySelector("#x ...") con texto literal: una plantilla (${...}), una variable o una suma
# no encajan (no se sabe qué id será) y no se miran.
BUSCA_ID = re.compile(r"""getElementById\(\s*['"`]([\w-]+)['"`]\s*\)|querySelector(?:All)?\s*(?:<[^<>()]*>)?"""
                      r"""\(\s*['"`]#([\w-]+)(?:[\s>+~.:\[,][^'"`$]*)?['"`]\s*\)""")
# Ids que crea el código: el.id = "x", setAttribute("id", "x"), id="x" en innerHTML o JSX, id={"x"}, {id: "x"}.
CREA_ID = re.compile(r"""\.id\s*=\s*['"`]([\w-]+)['"`]|setAttribute\(\s*['"`]id['"`]\s*,\s*['"`]([\w-]+)['"`]|"""
                     r"""(?<![\w.-])id\s*[=:]\s*\{?\s*\\?['"`]([\w-]+)\\?['"`]""")
SCRIPT_EN_LINEA = re.compile(r"<script\b[^>]*>(.*?)</script>", re.IGNORECASE | re.DOTALL)
FUENTES_DOM = (".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx")
# Dos webs tenían «+ Nuevo producto» con onclick="abrirModalProducto()" y esa función no existía: al pulsar no pasaba
# nada (el navegador lo dice en una consola que nadie mira). También vale el HTML que construyen los scripts.
MANEJADOR = re.compile(r"""\bon(?:click|submit|change|input|keyup|keydown|keypress|blur|focus|dblclick|load)\s*=\s*"""
                       r"""\\?(["'])(.*?)\\?\1""", re.IGNORECASE | re.DOTALL)
LLAMADA_SUELTA = re.compile(r"(?<![\w$.])([A-Za-z_$][\w$]*)\s*\(")
DEFINE_FUNCION = re.compile(r"""\bfunction\s*\*?\s*([A-Za-z_$][\w$]*)\s*\(|\b(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*="""
                            r"""|\b(?:window|globalThis|self)\s*(?:\.\s*([A-Za-z_$][\w$]*)|\[\s*['"]([\w$]+)['"]\s*\])\s*="""
                            r"""|^\s*([A-Za-z_$][\w$]*)\s*=\s*(?:async\b|function\b|\()""", re.MULTILINE)
A_WINDOW = re.compile(r"Object\.assign\(\s*(?:window|globalThis|self)\s*,\s*\{([^}]*)\}")
SCRIPT_SRC = re.compile(r"""<script\b([^>]*?)\bsrc\s*=\s*(?:"([^"]*)"|'([^']*)')([^>]*)>""", re.IGNORECASE)
SCRIPT_CON_ATRIBUTOS = re.compile(r"<script\b([^>]*)>(.*?)</script>", re.IGNORECASE | re.DOTALL)
PLANTILLA_EN_CODIGO = re.compile(r"\{\{.*?\}\}|\{%.*?%\}|\$\{[^}]*\}|'(?:\\.|[^'\\])*'|\"(?:\\.|[^\"\\])*\"|"
                                 r"`(?:\\.|[^`\\])*`|&\w+;", re.DOTALL)  # plantillas, textos entre comillas y &quot;
GLOBALES_JS = {"if", "for", "while", "switch", "return", "function", "typeof", "new", "catch", "await", "void", "delete",
               "alert", "confirm", "prompt", "setTimeout", "setInterval", "clearTimeout", "clearInterval", "fetch", "open",
               "close", "print", "eval", "parseInt", "parseFloat", "Number", "String", "Boolean", "Array", "Object",
               "Date", "JSON", "Math", "isNaN", "isFinite", "encodeURIComponent", "decodeURIComponent", "encodeURI",
               "decodeURI", "requestAnimationFrame", "scrollTo", "scrollBy", "structuredClone", "queueMicrotask",
               "Promise", "Error", "RegExp", "Symbol", "BigInt", "Intl", "URL", "URLSearchParams", "FormData", "Blob",
               "Event", "CustomEvent", "Audio", "Image", "atob", "btoa", "require", "$", "jQuery", "_"}


def _id_parecido(i: str, ids: set[str]) -> str:
    """El id existente más parecido: primero entre los que empiezan igual (cpu-percent -> cpu-usage), si no, entre
    todos los muy parecidos."""
    inicio = re.split(r"[-_]", i)[0]
    mismos = [x for x in sorted(ids) if re.split(r"[-_]", x)[0] == inicio]
    return next(iter(difflib.get_close_matches(i, mismos, 1, 0.4) or difflib.get_close_matches(i, sorted(ids), 1, 0.6)),
                "")


def ids_dom(raiz: Path, base: Path, inf: Informe) -> None:
    """El JS/TS de base busca con texto literal un id que no tiene ningún HTML del proyecto ni crea ningún script:
    getElementById devolverá null (fuera de la app, p. ej. en Tauri, init() vuelve antes y la prueba no lo ve)."""
    todos = archivos(raiz, *FUENTES_DOM, ".vue", ".svelte", ".html", ".htm")
    if not any(p.suffix.lower() in (".html", ".htm") for p in todos):
        return  # sin páginas (una librería) no hay DOM con el que comparar
    definidos, usos = set(), {}  # usos: id -> ["archivo:línea", ...]
    for p in todos:
        texto, suf = p.read_text(encoding="utf-8", errors="replace"), p.suffix.lower()
        definidos |= {m[m.lastindex] for m in CREA_ID.finditer(texto)}
        if suf in (".html", ".htm"):
            info = _HtmlInfo()
            info.feed(texto)
            definidos |= set(info.ids)
            trozos = [(m.start(1), m[1]) for m in SCRIPT_EN_LINEA.finditer(texto)]
        else:
            trozos = [(0, texto)]
        if suf in (".vue", ".svelte") or p.name.endswith(".min.js") or base not in (p, *p.parents):
            continue
        for desde, codigo in trozos:
            for m in BUSCA_ID.finditer(codigo):
                antes = codigo[codigo.rfind("\n", 0, m.start()) + 1:m.start()]
                if "//" in antes or antes.lstrip().startswith(("*", "/*")):
                    continue  # comentado
                linea = texto.count("\n", 0, desde + m.start()) + 1
                usos.setdefault(m[m.lastindex], []).append(f"{relativa(p, raiz)}:{linea}")
    for i, sitios in usos.items():
        if i in definidos:
            continue
        parecido = _id_parecido(i, definidos)
        inf.errores.append(f"{sitios[0]} busca el elemento id='{i}' pero no existe en ningún HTML ni lo crea ningún "
                           "script (devolverá null)." + (f" ¿Querías '{parecido}', que sí existe?" if parecido else "")
                           + (f" También en {', '.join(sitios[1:4])}." if len(sitios) > 1 else ""))


# Lo justo para contar llaves en JavaScript sin confundirse con las de comentarios, textos, plantillas y expresiones
# regulares.
JS_FICHA = re.compile(r"""//[^\n]*|/\*.*?(?:\*/|\Z)|'(?:\\.|[^'\\\n])*'|"(?:\\.|[^"\\\n])*"|[A-Za-z_$][\w$]*|\d[\w.]*|=>|\S""",
                      re.DOTALL)
JS_REGEX = re.compile(r"/(?![*/])(?:\\.|\[(?:\\.|[^\]\\\n])*\]|[^/\\\[\n])+/[a-z]*")
JS_PLANTILLA = re.compile(r"(?:\\.|\$(?!\{)|[^`\\$])*(?:`|\$\{)", re.DOTALL)  # el resto de un `texto`, o hasta su ${
ANTES_DE_REGEX = {"return", "typeof", "case", "delete", "void", "throw", "new", "in", "of", "else", "do", "yield", "await",
                  "instanceof"}
ABRE_BLOQUE = {"if", "for", "while", "switch", "catch", "with", "await"}  # «if (x) {» no es el cuerpo de una función


def _cuerpos_de_funcion(codigo: str) -> list[tuple[int, int]]:
    """(inicio, fin) de cada cuerpo de función de un script. Si las llaves no cuadran (no se supo leer, o Jinja abre
    dos veces la misma), ninguno: es preferible callar que acusar código correcto."""
    cuerpos, llaves, parentesis = [], [], []  # llaves: (inicio, ¿cuerpo de función?), o None si es un ${
    pos, antes, ante_parentesis = 0, "", ""
    while m := JS_FICHA.search(codigo, pos):
        t, pos = m[0], m.end()
        if t.startswith(("//", "/*")):
            continue
        divide = antes not in ANTES_DE_REGEX and (antes[-1:].isalnum() or antes[-1:] in ("_", "$", ")", "]", "}", "'", '"'))
        if t == "/" and not divide and (regex := JS_REGEX.match(codigo, m.start())):
            pos, antes = regex.end(), "]"
            continue
        if t == "`" or (t == "}" and llaves and llaves[-1] is None):
            if t == "}":
                llaves.pop()
            if not (resto := JS_PLANTILLA.match(codigo, pos)):
                return []
            pos, antes = resto.end(), "]"
            if resto[0].endswith("${"):
                llaves.append(None)
                antes = "{"
            continue
        if t == "(":
            parentesis.append(antes)
        elif t == ")":
            if not parentesis:
                return []
            ante_parentesis = parentesis.pop()
        elif t == "{":
            llaves.append((m.start(), antes == "=>" or (antes == ")" and ante_parentesis not in ABRE_BLOQUE)))
        elif t == "}":
            if not llaves:
                return []
            inicio, es_funcion = llaves.pop()
            if es_funcion:
                cuerpos.append((inicio, pos))
        antes = t
    return [] if llaves or parentesis else cuerpos


def _globales(codigo: str, modulo: bool, cuerpos: list[tuple[int, int]] | tuple = ()) -> set[str]:
    """Las funciones que un script deja a la vista de onclick: en un módulo (type="module") solo las de window, también
    las de Object.assign(window, {abrir, cerrar: cerrarModal}). Una function, const, let o var escrita dentro de uno de
    esos cuerpos de función es local y onclick no la ve."""
    nombres = {next(g for g in m.groups() if g) for m in DEFINE_FUNCION.finditer(codigo)
               if (not modulo or m[3] or m[4])
               and not ((m[1] or m[2]) and any(a < m.start() < b for a, b in cuerpos))}
    for m in A_WINDOW.finditer(codigo):
        nombres |= {re.split(r"\s*:", n.strip())[0] for n in m[1].split(",") if n.strip()}
    return nombres


def funciones_de_botones(raiz: Path, base: Path, inf: Informe) -> None:
    """Cada manejador (onclick="abrir()"...) de base llama a una función suelta que existe en algún script del proyecto
    (archivos o <script> de las páginas y plantillas) o en el navegador. Dos webs cargaban app.js con type="module":
    sus funciones no se ven desde onclick y «+ Nuevo producto» no hacía nada."""
    todos = archivos(raiz, *FUENTES_DOM, ".html", ".htm")
    if not any(p.suffix.lower() in (".html", ".htm") for p in todos):
        return
    clasicos, modulos = set(), set()  # scripts que alguna página carga como script normal / como módulo
    for p in todos:
        if p.suffix.lower() in (".html", ".htm"):
            for m in SCRIPT_SRC.finditer(p.read_text(encoding="utf-8", errors="replace")):
                src = m[2] if m[2] is not None else m[3]
                if (flask := re.search(r"""filename\s*=\s*['"]([^'"]+)""", src)):  # url_for('static', filename=...)
                    src = "static/" + flask[1]
                src = src.split("?")[0]
                destino = next((c for c in (p.parent / src, raiz / src.lstrip("/")) if c.is_file()), p.parent / src)
                es_modulo = re.search(r"""type\s*=\s*["']?module""", m[1] + m[4], re.IGNORECASE)
                (modulos if es_modulo else clasicos).add(destino.resolve())
    definidas, en_modulo, encerradas = set(GLOBALES_JS), {}, {}
    usos = {}  # función -> ["archivo:línea", ...]
    for p in todos:
        texto = p.read_text(encoding="utf-8", errors="replace")
        if p.suffix.lower() in FUENTES_DOM:
            trozos = [(p.resolve() in modulos and p.resolve() not in clasicos, texto)]
        else:
            trozos = [(bool(re.search(r"""type\s*=\s*["']?module""", m[1], re.IGNORECASE)), m[2])
                      for m in SCRIPT_CON_ATRIBUTOS.finditer(texto)]
        for modulo, codigo in trozos:
            cuerpos = [] if modulo else _cuerpos_de_funcion(codigo)
            definidas |= _globales(codigo, modulo, cuerpos)
            if modulo:
                en_modulo.update(dict.fromkeys(_globales(codigo, False) - _globales(codigo, True), relativa(p, raiz)))
            elif cuerpos:
                locales = _globales(codigo, False) - _globales(codigo, False, cuerpos)
                encerradas.update(dict.fromkeys(locales, relativa(p, raiz)))
        if p.name.endswith(".min.js") or base not in (p, *p.parents):
            continue
        for m in MANEJADOR.finditer(texto):
            linea = texto.count("\n", 0, m.start()) + 1
            for llamada in LLAMADA_SUELTA.finditer(PLANTILLA_EN_CODIGO.sub("0", m[2])):
                usos.setdefault(llamada[1], []).append(f"{relativa(p, raiz)}:{linea}")
    for nombre, sitios in sorted(usos.items()):
        if nombre in definidas:
            continue
        if nombre in en_modulo:
            motivo = (f"está en {en_modulo[nombre]}, que se carga como módulo (type=\"module\"), y las funciones de un "
                      f"módulo no se ven desde onclick. Quita type=\"module\" o añade window.{nombre} = {nombre};")
        elif nombre in encerradas:
            motivo = (f"en {encerradas[nombre]} está declarada dentro de otra función (p. ej. la de DOMContentLoaded) y "
                      f"onclick no la ve. Declárala fuera de ella o añade dentro window.{nombre} = {nombre};")
        else:
            parecida = difflib.get_close_matches(nombre, sorted(definidas - GLOBALES_JS), 1, 0.7)
            motivo = "no está en ningún script del proyecto." + (f" ¿Querías {parecida[0]}()?" if parecida else "")
        inf.errores.append(f"{sitios[0]} un botón llama a {nombre}() y al pulsarlo no pasa nada (el navegador dice "
                           f"«{nombre} is not defined»): {motivo}"
                           + (f" También en {', '.join(dict.fromkeys(sitios[1:4]))}." if len(sitios) > 1 else ""))


# React, Docusaurus o Next escriben JSX dentro de .js y node no lo entiende: en la documentación de un repo ajeno daba «ERROR DE SINTAXIS JS» en
# cinco archivos correctos, y el modelo habría «arreglado» código ajeno (m4198).
LIBRERIAS_JSX = {"react", "react-dom", "react-native", "preact", "solid-js", "next", "ink", "gatsby", "expo", "react-scripts",
                 "@docusaurus/core", "@babel/preset-react"}
IMPORTA_JSX = re.compile(r"""(?:\bfrom|\brequire\(|^[ \t]*import)\s*['"](?:(?:react|react-dom|react-native|preact|solid-js|next|"""
                         r"""ink|gatsby|expo)(?:/[^'"\n]*)?|(?:@docusaurus|@theme|@theme-original|@site)/[^'"\n]*)['"]""",
                         re.MULTILINE)
ABRE_JSX = re.compile(r"<(?:>|[A-Za-z_$][\w$.:-]*(?=[\s/>{]|$))")  # <p, <Foo.Bar, <>; no <!DOCTYPE, «< 1» ni <?xml


def _senala_jsx(salida: str) -> bool:
    """¿El «Unexpected token '<'» de node apunta al principio de una etiqueta o de un fragmento?"""
    if "SyntaxError: Unexpected token '<'" not in salida:
        return False
    for fuente, marca in pairwise(salida.splitlines()):
        if marca.strip() and not marca.strip().strip("^"):
            # node cuenta la columna en UTF-16: un emoji antes del «<» ocupa dos
            antes = fuente.encode("utf-16-le", "surrogatepass")[:2 * marca.index("^")]
            return bool(ABRE_JSX.match(fuente, len(antes.decode("utf-16-le", "replace"))))
    return False


def _cargas_html(raiz: Path) -> dict[Path, set[str]]:
    """Con qué type carga cada .html del proyecto cada script ('' = sin type)."""
    cargas: dict[Path, set[str]] = {}
    for h in archivos(raiz, ".html", ".htm"):
        for m in SCRIPT_SRC.finditer(h.read_text(encoding="utf-8", errors="replace")):
            antes, doble, simple, despues = m.groups()
            src = (doble or simple or "").split("?")[0].split("#")[0].strip()
            if not src or re.match(r"(?i)(https?:|//|data:)", src):
                continue
            tipo = re.search(r"""\btype\s*=\s*["']?([\w/+.-]+)""", f"{antes} {despues}", re.IGNORECASE)
            destino = (raiz / src.lstrip("/")) if src.startswith("/") else h.parent / src
            cargas.setdefault(destino.resolve(), set()).add(tipo.group(1).lower() if tipo else "")
    return cargas


def _dependencias_cerca(carpeta: Path, raiz: Path) -> set[str]:
    """Lo que declaran los package.json desde la carpeta del archivo hasta la raíz del proyecto."""
    deps: set[str] = set()
    for d in (carpeta, *carpeta.parents):
        try:
            pkg = json.loads((d / "package.json").read_text(encoding="utf-8", errors="replace"))
            deps |= {k for clave in ("dependencies", "devDependencies", "peerDependencies") for k in pkg.get(clave) or ()}
        except (OSError, ValueError, AttributeError, TypeError):
            pass
        if d == raiz or raiz not in d.parents:
            break
    return deps


def _es_jsx_legitimo(raiz: Path, ruta: Path, salida: str, cargas) -> bool:
    """Un .js que node rechaza por JSX y que algo transforma antes de ejecutarlo. Ante la duda, no (se acusa)."""
    if not _senala_jsx(salida):
        return False
    texto = ruta.read_text(encoding="utf-8", errors="replace")
    if texto.lstrip("﻿ \t\r\n").startswith("<"):  # una página HTML guardada como .js
        return False
    tipos = cargas().get(ruta.resolve(), set())
    if tipos & {"text/babel", "text/jsx"}:
        return True
    deps = _dependencias_cerca(ruta.parent, raiz)
    # script corriente en un .html: el navegador lo recibe tal cual (salvo que Parcel empaquete desde ese .html)
    if tipos and not deps & {"parcel", "parcel-bundler"}:
        return False
    return bool(deps & LIBRERIAS_JSX or IMPORTA_JSX.search(texto))


def _node_check(raiz: Path, codigo_o_ruta, nombre: str, inf: Informe, modulo: bool = False, cargas=None) -> bool:
    """Devuelve True si era JSX en un .js: node no puede comprobar su sintaxis y no se acusa."""
    if not shutil.which("node"):
        return False
    if isinstance(codigo_o_ruta, Path):
        ruta, temporal = codigo_o_ruta, None
    else:
        fd, temporal = tempfile.mkstemp(suffix=".mjs" if modulo else ".js")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(codigo_o_ruta)
        ruta = Path(temporal)
    try:
        codigo, salida = correr_texto(["node", "--check", str(ruta)], raiz, 30)
    finally:
        if temporal:
            os.unlink(temporal)
    if codigo not in (0, None):
        if temporal is None and _es_jsx_legitimo(raiz, ruta, salida, cargas or partial(_cargas_html, raiz)):
            return True
        lineas = [l for l in salida.splitlines() if l.strip()]
        detalle = next((l for l in lineas if "Error" in l), lineas[-1] if lineas else "")
        donde = next((l.rsplit(":", 1)[-1] for l in lineas if re.search(r":\d+$", l)), "?")
        inf.errores.append(f"{nombre}:{donde} ERROR DE SINTAXIS JS: {detalle[:160]}")
    return False


class Silencioso(SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


def canal_navegador(p, **opciones):
    for canal in ("msedge", "chrome", None):
        try:
            return p.chromium.launch(headless=True, **({"channel": canal} if canal else {}), **opciones)
        except Exception:
            continue
    return None


JS_CANVAS = """() => [...document.querySelectorAll('canvas')].map(c => {
  let colores = -1;
  try { const ctx = c.getContext('2d'); if (ctx) { const d = ctx.getImageData(0, 0, c.width, c.height).data; const s = new Set();
    for (let i = 0; i < d.length; i += 4 * 97) s.add(d[i] + ',' + d[i+1] + ',' + d[i+2] + ',' + d[i+3]); colores = s.size; } } catch (e) {}
  return {id: c.id, w: c.width, h: c.height, colores};
})"""

# Cuenta las vueltas (requestAnimationFrame, temporizadores) que da la página: separa «corre y nada cambia» de una quieta.
JS_BUCLE = """(() => {
  window.__auraVueltas = 0;
  for (const n of ['requestAnimationFrame', 'setTimeout', 'setInterval']) {
    const original = window[n].bind(window);
    window[n] = (f, ...r) => original(typeof f !== 'function' ? f : function (...a) { window.__auraVueltas++; return f.apply(this, a); }, ...r);
  }
})()"""

VUELTAS = "window.__auraVueltas || 0"
BOTON_INICIO = re.compile(r"^\W*(iniciar|empezar|comenzar|jugar|simular|encender|start|play)\b(?!\s+(sesi[oó]n|session))", re.IGNORECASE)


def pulsar_inicio(pag) -> str:
    """Pulsa el botón de empezar, si lo hay: el clic en el lienzo y la tecla Enter no lo activan (m4341: el incendio nunca se
    llegaba a encender y la revisión achacó el «nada se mueve» a la captura). Devuelve su texto."""
    try:
        boton = pag.get_by_role("button", name=BOTON_INICIO).first
        if boton.count() == 0:
            return ""
        preparar(pag, BOTON_INICIO, pag.wait_for_timeout)
        texto = boton.evaluate("b => (b.innerText || b.value || b.getAttribute('aria-label') || '').trim()")
        boton.click(timeout=1500)
        pag.evaluate("document.activeElement && document.activeElement.blur()")  # que Enter/Espacio no lo pulsen otra vez
        return texto[:40]
    except Exception:
        return ""


VITE_FUENTE = re.compile(r"""<script\b[^>]*\bsrc=["']([^"']+\.(?:ts|tsx|jsx|vue|svelte))["']""", re.IGNORECASE)


def fuente_vite(h: Path) -> str:
    """El script de la página es .ts/.tsx/.jsx/.vue: solo funciona servida por Vite o compilada (dist/)."""
    try:
        m = VITE_FUENTE.search(h.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return ""
    return m.group(1) if m else ""


def paginas_vite(raiz: Path, fuentes: list[Path], inf: Informe) -> None:
    """Prueba en el navegador la versión compilada de cada página fuente de Vite (la deja npm run build en dist/)."""
    for h in fuentes:
        paquete = next((d for d in (h.parent, *h.parent.parents) if (d / "package.json").exists()), None)
        compilada = paquete / "dist" / h.relative_to(paquete) if paquete and raiz in (paquete, *paquete.parents) else None
        if compilada and compilada.exists():
            antes = len(inf.ok)
            navegador(raiz, [compilada], inf, raiz_web=paquete / "dist")
            if (paquete / "src-tauri" / "tauri.conf.json").exists():  # el agente tomaba los «--» por un fallo
                inf.ok[antes:] = [o + " (en un navegador normal, FUERA de Tauri: invoke no existe y sin sus datos es lo "
                                  "esperado; la app de verdad se prueba aparte)" for o in inf.ok[antes:]]
        else:
            inf.avisos.append(f"{relativa(h, raiz)}: es la página fuente de Vite (carga {fuente_vite(h)}) y no se abre tal cual; "
                              "se prueba la compilada de dist/ cuando `npm run build` funciona.")


# Rutas que define el servidor del proyecto (@app.route("/api/me"), @router.get("/x/{id}"), url_prefix, o
# `if path == "/api/x"` en http.server). Abierta como archivo, sin el servidor, la página no puede pedirlas: daban 404
# falsos que una misión persiguió hasta quedarse sin pasos.
RUTA_PY = re.compile(r"""\.(?:route|get|post|put|patch|delete|api_route)\(\s*[rRuU]?['"](/[^'"]*)['"]"""
                     r"""|add_url_rule\(\s*['"](/[^'"]*)['"]|\b(?:path|ruta|url)\s*==\s*['"](/[^'"]*)['"]""")
EMPIEZA_PY = re.compile(r"""\b(?:path|ruta|url)\.startswith\(\s*['"](/[^'"]+)['"]""")
PREFIJO_PY = re.compile(r"""(?:url_prefix|prefix)\s*=\s*['"](/[^'"]*)['"]""")
JSON_ROTO = re.compile(r"not valid JSON|Unexpected token '<'|Unexpected end of JSON|Failed to fetch|NetworkError")


def rutas_servidor(raiz: Path) -> list[re.Pattern]:
    rutas, empiezan, prefijos = set(), set(), {""}
    for p in archivos(raiz, ".py"):
        texto = p.read_text(encoding="utf-8", errors="replace")
        rutas |= {next(x for x in grupos if x) for grupos in RUTA_PY.findall(texto)}
        empiezan |= set(EMPIEZA_PY.findall(texto))
        prefijos |= set(PREFIJO_PY.findall(texto))
    return ([re.compile("[^/]+".join(map(re.escape, re.split(r"<[^>]*>|\{[^}]*\}", (pre + r).strip("/")))))
             for r in rutas for pre in prefijos]
            + [re.compile(re.escape(e.strip("/")) + ".*") for e in empiezan])


def del_servidor(ruta: str, rutas: list[re.Pattern]) -> bool:
    """¿La pide la página a su servidor? Un {{ url_for }} sin procesar, o una ruta que define el servidor del proyecto."""
    ruta = urllib.parse.unquote(ruta.split("?")[0].split("#")[0])
    return "{{" in ruta or "{%" in ruta or any(p.fullmatch(ruta.strip("/")) for p in rutas)


JS_CAMPO = """e => ({tag: e.tagName.toLowerCase(), tipo: (e.type || '').toLowerCase(), name: e.name || e.id || e.placeholder || '',
  value: e.value || '', min: e.min || '', max: e.max || '', required: e.required, readonly: e.readOnly || e.disabled,
  marcado: !!e.checked, opciones: e.tagName === 'SELECT' ? [...e.options].map(o => ({texto: o.text, valor: o.value, desactivada: o.disabled})) : []})"""
JS_ESTADO = """() => ({texto: document.body.innerText, url: location.href, guardado: JSON.stringify(Object.assign({}, localStorage)),
  nodos: document.getElementsByTagName('*').length})"""
BOTON_ENVIAR = re.compile(r"(?i)guardar|agregar|a[ñn]adir|enviar|registrar|reservar|crear|confirmar|agendar|aceptar|\badd\b|save|submit|send|book|create|register")
BOTON_PELIGRO = re.compile(r"(?i)borrar|eliminar|vaciar|limpiar|delete|remove|clear|reset|cancelar")
RECHAZO_PAGINA = re.compile(r"(?i)inv[aá]lid|no v[aá]lid|incorrect|\berror\b|debe (?:ser|tener|ingresar|seleccionar)|obligatori|requerid|\brequired\b|must be|failed|no se pudo")


def formularios_estaticos(pag, rel: str, capturas: Path, estilo: str, problemas: list, inf: Informe) -> None:
    """Una página sin servidor con un formulario (agenda, lista, calculadora): lo rellena con datos corrientes, lo envía y mira
    si pasó algo. Antes el navegador solo la abría: un botón de reservar que no hacía nada salía «abierta en el navegador» y OK."""
    import datetime as _dt

    def visible(e) -> bool:
        try:
            return e.is_visible()
        except Exception:
            return False
    try:
        pag.reload(wait_until="load", timeout=20000)  # limpio: la prueba de teclas ya pudo tocarla
        pag.wait_for_timeout(500)
        hoy = _dt.date.today().isoformat()
        ambitos = [f for f in pag.query_selector_all("form") if visible(f)]
        if not ambitos:  # JavaScript sin <form>: la página entera si tiene campos y un botón de enviar
            cuerpo = pag.query_selector("body")
            ambitos = [cuerpo] if cuerpo and any(visible(i) for i in cuerpo.query_selector_all("input, textarea, select")) else []
        for ambito in ambitos[:2]:
            campos = [(e, e.evaluate(JS_CAMPO)) for e in ambito.query_selector_all("input, textarea, select") if visible(e)]
            if not campos or any(c["tipo"] == "password" for _, c in campos):
                continue  # sin campos, o es entrar: eso lo prueba el recorrido con servidor
            botones = [b for b in ambito.query_selector_all("button, input[type=submit], input[type=button]") if visible(b)]

            def texto_boton(b) -> str:
                return (b.inner_text() or b.get_attribute("value") or "").strip()

            boton = next((b for b in botones if b.get_attribute("type") == "submit" and not BOTON_PELIGRO.search(texto_boton(b))), None)
            boton = boton or next((b for b in botones if BOTON_ENVIAR.search(texto_boton(b)) and not BOTON_PELIGRO.search(texto_boton(b))), None)
            if boton is None and (ambito.evaluate("e => e.tagName") != "FORM" or botones):
                continue  # no se sabe cuál es el de enviar: no se adivina (podría ser borrar)
            radios, puestos = set(), 0
            for e, c in campos:
                if c["readonly"] or c["tipo"] in ("submit", "button", "image", "reset", "file", "hidden"):
                    continue
                if c["tipo"] == "radio":
                    if c["name"] not in radios:
                        radios.add(c["name"])
                        e.check(timeout=1500)
                        puestos += 1
                    continue
                if c["tipo"] == "checkbox":
                    if c["required"] and not c["marcado"]:
                        e.check(timeout=1500)
                    continue
                c["tipo"] = "select" if c["tag"] == "select" else ("text" if c["tag"] == "textarea" else c["tipo"] or "text")
                valor = valor_de_campo(c, hoy)
                if valor is None or valor == c["value"]:
                    puestos += bool(valor)
                    continue
                (e.select_option(value=next((o["valor"] for o in c["opciones"] if not o["desactivada"] and o["valor"].strip() == valor.strip()), valor))
                 if c["tipo"] == "select" else e.fill(valor, timeout=1500))
                puestos += 1
            if not puestos:
                continue
            malos = ambito.evaluate("f => f.tagName === 'FORM' && !f.checkValidity() ? [...f.querySelectorAll(':invalid')].map(e => e.name || e.id).slice(0, 3) : []")
            if malos:
                inf.avisos.append(f"{rel}: no pude enviar el formulario con datos corrientes: el campo {', '.join(map(str, malos))} no aceptó el valor de prueba "
                                  "(¿pattern, min o max demasiado estrictos?).")
                continue
            dialogos, antes_p = [], len(problemas)

            def alerta(d, dialogos=dialogos) -> None:
                dialogos.append(d.message)
                d.accept()

            pag.on("dialog", alerta)
            antes = pag.evaluate(JS_ESTADO)
            pag.screenshot(path=str(capturas / f"{estilo}_4_formulario_antes.png"))
            try:
                (boton.click(timeout=2000) if boton else pag.keyboard.press("Enter"))
                pag.wait_for_timeout(900)
                despues = pag.evaluate(JS_ESTADO)
            finally:
                pag.remove_listener("dialog", alerta)
            pag.screenshot(path=str(capturas / f"{estilo}_5_formulario_despues.png"))
            nuevas = [li for li in despues["texto"].splitlines() if li.strip() and li not in antes["texto"].splitlines()]
            dicho = next((li for li in [*dialogos, *nuevas] if RECHAZO_PAGINA.search(li)), "")
            cambio = (despues["url"] != antes["url"] or despues["guardado"] != antes["guardado"] or despues["nodos"] != antes["nodos"]
                      or bool(nuevas) or bool(dialogos))
            if len(problemas) > antes_p:
                continue  # la excepción de JavaScript ya la cuenta quien recoge los problemas
            if dicho:
                inf.avisos.append(f"{rel}: al enviar el formulario con datos corrientes la página dijo «{dicho.strip()[:120]}»: "
                                  "¿rechaza datos válidos?")
            elif not cambio:
                inf.avisos.append(f"{rel}: rellené y envié el formulario con datos corrientes y no pasó nada (ni texto nuevo, ni datos "
                                  "guardados, ni aviso): ¿el botón está conectado a algo?")
            else:
                inf.ok.append(f"{rel}: formulario enviado con datos de prueba; la página reaccionó "
                              f"({'se guardó algo' if despues['guardado'] != antes['guardado'] else 'cambió lo que se ve'}). "
                              "Capturas antes/después en .agente/capturas/")
            return
    except Exception as e:
        inf.avisos.append(f"{rel}: no pude probar el formulario en el navegador ({type(e).__name__}: {str(e)[:100]}).")


def navegador(raiz: Path, htmls: list[Path], inf: Informe, raiz_web: Path | None = None) -> None:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        inf.avisos.append("Prueba en navegador no disponible (falta playwright en el agente: ejecuta instalar.bat).")
        return
    paginas = sorted(htmls, key=lambda p: (p.name != "index.html", len(p.parts)))[:2]
    rutas = rutas_servidor(raiz) if raiz_web is None else []
    web = raiz_web or raiz  # dist/ de Vite se sirve desde su carpeta: sus rutas /assets/... son absolutas
    servidor = ThreadingHTTPServer(("127.0.0.1", 0), partial(Silencioso, directory=str(web)))
    threading.Thread(target=servidor.serve_forever, daemon=True).start()
    capturas = raiz / ".agente" / "capturas"
    capturas.mkdir(parents=True, exist_ok=True)
    try:
        with sync_playwright() as p:
            nav = canal_navegador(p)
            if nav is None:
                inf.avisos.append("No se pudo abrir Edge/Chrome sin ventana para probar la página.")
                return
            for h in paginas:
                rel, url = relativa(h, raiz).replace("\\", "/"), h.relative_to(web).as_posix()
                pag = nav.new_page(viewport={"width": 1024, "height": 768})
                problemas = []
                pag.on("pageerror", lambda e, problemas=problemas: problemas.append(("error", f"EXCEPCIÓN JS: {e}")))
                pag.on("console", lambda m, problemas=problemas: problemas.append(("error" if m.type == "error" else "aviso", f"consola.{m.type}: {m.text[:200]}"))
                       if m.type in ("error", "warning") else None)
                pag.on("requestfailed", lambda r, problemas=problemas: problemas.append(("error", f"no cargó {r.url.split('/', 3)[-1]}")))
                pag.on("response", lambda r, problemas=problemas: problemas.append(("error", f"HTTP {r.status}: {r.url.split('/', 3)[-1]}"))
                       if r.status >= 400 and not r.url.endswith("favicon.ico") else None)
                pag.add_init_script(JS_BUCLE)
                try:
                    pag.goto(f"http://127.0.0.1:{servidor.server_port}/{url}", wait_until="load", timeout=20000)
                except Exception as e:
                    inf.errores.append(f"{rel}: no se pudo abrir: {e}")
                    continue
                pag.wait_for_timeout(1200)
                c1 = pag.screenshot()
                pag.wait_for_timeout(1300)
                c2 = pag.screenshot(path=str(capturas / f"{h.stem}_1_inicio.png"))
                canvas = pag.evaluate(JS_CANVAS)
                objetivo = pag.query_selector("canvas") or pag.query_selector("button") or pag.query_selector("body")
                try:
                    objetivo.click(timeout=2000)
                except Exception:
                    pass
                antes_boton = pag.evaluate(VUELTAS)
                boton = pulsar_inicio(pag) if canvas else ""
                for tecla in ["Enter", "Space"] + ["ArrowLeft"] * 4 + ["ArrowRight"] * 4 + ["ArrowUp", "ArrowDown", "Space", "KeyA", "KeyD"]:
                    pag.keyboard.down(tecla)
                    pag.wait_for_timeout(60)
                    pag.keyboard.up(tecla)
                if canvas:  # pulsar el botón puede haber dejado el lienzo fuera de la captura
                    try:
                        pag.locator("canvas").first.scroll_into_view_if_needed(timeout=1000)
                    except Exception:
                        pass
                pag.wait_for_timeout(800)
                c3 = pag.screenshot(path=str(capturas / f"{h.stem}_2_tras_teclas.png"))
                en_c3 = pag.evaluate(VUELTAS)
                pag.wait_for_timeout(2500)  # ya en juego: ¿se mueve algo sin tocar nada?
                c4 = pag.screenshot(path=str(capturas / f"{h.stem}_3_jugando.png"))
                en_c4 = pag.evaluate(VUELTAS)
                sigue, dadas = en_c4 - en_c3 >= 3, en_c4 - antes_boton
                try:
                    texto = re.sub(r"\s+", " ", pag.inner_text("body"))
                except Exception:
                    texto = ""
                juego = bool(canvas) and len(texto) < 600  # mucho texto = web con canvas decorativo, no un juego
                texto = texto[:160]
                if not juego:
                    formularios_estaticos(pag, rel, capturas, h.stem, problemas, inf)
                vistos = set()
                con_http = {m.split(": ", 1)[1] for _, m in problemas if m.startswith("HTTP ")}
                pedidas = sorted({m.split(": ", 1)[1] if m.startswith("HTTP ") else m[9:] for _, m in problemas
                                  if (m.startswith("HTTP ") and del_servidor(m.split(": ", 1)[1], rutas))
                                  or (m.startswith("no cargó ") and del_servidor(m[9:], rutas))})
                for nivel, msg in problemas:
                    if (msg in vistos or "Failed to load resource" in msg
                            or (msg.startswith("no cargó ") and msg[9:] in con_http)
                            or (msg.startswith(("HTTP ", "no cargó ")) and (msg.split(": ", 1)[-1] in pedidas or msg[9:] in pedidas))):
                        continue
                    vistos.add(msg)
                    if pedidas and JSON_ROTO.search(msg):
                        nivel = "aviso"  # le llegó la página de error de una ruta que sí sirve el servidor
                    (inf.errores if nivel == "error" else inf.avisos).append(f"{rel}: {msg}")
                if pedidas:
                    inf.avisos.append(f"{rel}: abierta como archivo, sin tu servidor, no pudo pedir "
                                      f"{', '.join(urllib.parse.unquote(x) for x in pedidas[:4])}: esas rutas las sirve tu servidor. "
                                      "Pruébalas con el servidor en marcha (ejecutar en segundo plano y ver_pantalla).")
                for c in canvas:
                    if c["colores"] == 1:
                        inf.errores.append(f"{rel}: el canvas '{c['id']}' está VACÍO (no se dibuja nada).")
                if juego and c1 == c2 == c3:
                    inf.errores.append(f"{rel}: la página no se anima ni reacciona a teclado/ratón (¿falla el bucle "
                                       "requestAnimationFrame o los eventos?).")
                elif juego and c2 == c3:
                    inf.avisos.append(f"{rel}: nada cambia al pulsar teclas/clic (¿listeners de teclado o estado de inicio?).")
                # Firme solo si arrancó algo (el botón puso en marcha un bucle) o el bucle sigue vivo: un juego por turnos no cuenta.
                if c3 == c4 and ((boton and dadas > 0) or (juego and sigue)):
                    inf.firme(f"{rel}: el motor " + (f"pulsó «{boton}», " if boton else "usó teclado y ratón, ") + "esperó 2,5 s y nada "
                              "se movió en la pantalla" + (" aunque el bucle sigue corriendo" if sigue else
                                                           f" (el programa dio {dadas} vueltas y se paró)")
                              + ": ¿aparece y avanza lo que debería, con los valores de partida?")
                elif juego and c3 == c4:
                    inf.avisos.append(f"{rel}: tras empezar (Enter/Espacio/clic) nada se mueve en 2,5 s: ¿aparecen y se "
                                      "mueven los objetos del juego?")
                if canvas and boton:
                    try:
                        probar_controles(nav, f"http://127.0.0.1:{servidor.server_port}/{url}", rel, boton, BOTON_INICIO, inf)
                    except Exception:
                        pass  # comprobación de más: si la página no la admite, el resto de la verificación sigue
                anima = "sí" if c1 != c2 or c3 != c4 else "no"
                inf.ok.append(f"{rel} abierta en el navegador (anima: {anima}, cambia con entrada: "
                              f"{'sí' if c2 != c3 else 'no'}). Texto: \"{texto}\". Capturas en .agente/capturas/")
                pag.close()
            nav.close()
    finally:
        servidor.shutdown()
        servidor.server_close()


# ---------------------------------------------------------------- Java
def _de_android(p: Path, base: Path) -> bool:
    """¿El .java es de un proyecto Android o de la carpeta android/ de Flutter? (javac solo no tiene sus librerías).
    También el Java que saca jadx de un APK (carpeta sources/ con resources/ al lado): es para leer, no compila."""
    for d in (a for a in p.parents if a == base or base in a.parents):
        if (d / "pubspec.yaml").exists() or (d.name == "sources" and (d.parent / "resources").is_dir()):
            return True
        for nombre in ("build.gradle", "build.gradle.kts"):
            if (d / nombre).is_file() and "com.android" in (d / nombre).read_text("utf-8", "replace"):
                return True
    return False


def java(raiz: Path, fuentes: list[Path], inf: Informe, segundos: int) -> None:
    if not inf.ejecutar:  # sin sus dependencias, javac solo daría errores falsos; mvn y java ejecutan
        inf.omitido.append("compilar y ejecutar Java")
        return
    if (raiz / "pom.xml").exists():
        if shutil.which("mvn"):
            with copia_de_trabajo(raiz) as copia:  # las pruebas son código del proyecto: en una copia
                if copia is None:
                    inf.avisos.append(SIN_COPIA)
                    return
                codigo, salida = correr_texto("mvn -q -B test", copia, 600, entorno_protegido(str(copia), str(raiz)))
                salida = sin_copia(salida, copia)
            if codigo == 0:
                inf.ok.append("mvn test OK")
            elif (falta_por_la_copia(salida, raiz, fuentes)
                  or "Non-resolvable parent POM" in salida and (raiz.parent / "pom.xml").is_file()):
                inf.avisos.append(_sin_comprobar("mvn test", cola(salida, 25)))
            else:
                inf.errores.append(f"mvn test falla:\n    {cola(salida, 25)}")
            return
        inf.avisos.append("Hay pom.xml pero Maven no está instalado: compilo con javac (sin dependencias ni JUnit).")
    if not shutil.which("javac"):
        inf.errores.append("No hay JDK (javac). Instala uno: scoop install openjdk  (o choco install temurin).")
        return
    # vacía: es el classpath con el que se ejecuta, y .agente puede venir ya con clases dentro (m4214)
    salida_dir = carpeta_vacia(raiz / ".agente" / "java_out")
    principales = [f for f in fuentes if "src\\test" not in str(f) and "/test/" not in f.as_posix()]
    lista = salida_dir / "java_fuentes.txt"
    lista.write_text("\n".join(f'"{f.as_posix()}"' for f in principales), encoding="utf-8")
    codigo, salida = correr_texto(["javac", "-encoding", "UTF-8", "-Xlint:all", "-d", str(salida_dir), f"@{lista}"], raiz, 180)
    for m in re.finditer(r"^(.+?\.java):(\d+): (error|warning): (.+)$", salida, re.MULTILINE):
        detalle = f"{relativa(Path(m.group(1)), raiz)}:{m.group(2)} {m.group(4)}"
        (inf.errores if m.group(3) == "error" else inf.avisos).append(detalle)
    if codigo != 0:
        if not inf.errores:
            inf.errores.append(f"javac falla:\n    {cola(salida)}")
        return
    inf.ok.append(f"javac: {len(principales)} archivos compilan")
    for f in principales:
        texto = f.read_text(encoding="utf-8", errors="replace")
        if re.search(r"static\s+void\s+main\s*\(", texto):
            paquete = re.search(r"^\s*package\s+([\w.]+)\s*;", texto, re.MULTILINE)
            clase = f"{paquete.group(1)}.{f.stem}" if paquete else f.stem
            with copia_de_trabajo(raiz) as copia:  # lo que escriba con rutas relativas se queda en la copia
                if copia is None:
                    inf.avisos.append(SIN_COPIA)
                    return
                codigo, salida = correr_texto(["java", "-Djava.awt.headless=true", "-cp", str(salida_dir), clase], copia,
                                              segundos, entorno_protegido(str(copia), str(raiz)))
                salida = sin_copia(salida, copia)
            if codigo is None:
                inf.ok.append(f"{clase} sigue en ejecución tras {segundos} s (bucle/servidor): arrancó sin errores")
            elif "NoSuchElementException" in salida:
                inf.avisos.append(f"{clase} pide datos por teclado (Scanner): pruébalo con 'echo datos| java -cp out {clase}'.")
            elif "HeadlessException" in salida:
                inf.avisos.append(f"{clase} abre ventana (Swing/AWT): no se prueba aquí; separa y prueba la lógica.")
            elif codigo != 0 and falta_por_la_copia(salida, raiz, fuentes):
                inf.avisos.append(_sin_comprobar(clase, cola(salida)))
            elif codigo != 0:
                inf.errores.append(f"{clase} termina con excepción:\n    {cola(salida)}")
            else:
                inf.ok.append(f"{clase} se ejecuta sin errores")
            break


# ---------------------------------------------------------------- .bat
# Programas que en Windows son un .cmd o un .bat: lanzados sin "call", el .bat termina con ellos y no ejecuta nada
# más (run.bat hacía npm install y nunca llegaba a npx tauri dev ni a su pause).
LOTES = {"npm", "npx", "yarn", "pnpm", "ng", "vite", "tauri", "tsc", "expo", "eas", "ionic", "cordova", "flutter",
         "gradle", "gradlew", "mvn", "mvnw", "conda", "az", "gcloud", "firebase", "vercel", "netlify", "code"}
SEPARADOR_BAT = re.compile(r"&&|\|\||&")
# «start "" /min cmd /k python app.py» lanza python app.py en otra ventana, que hereda el PATH de este .bat: hay que
# buscar ese programa (una misión lo escribió así y con doble clic la ventana nueva no encontraba Python).
LANZADOR = r'(?:start\s+(?:"[^"]*"\s+)?(?:/\w+\s+)*)?(?:cmd(?:\.exe)?\s+/[ck]\s+"?)?'
PYTHON_SUELTO = re.compile(r"(?i)(python3?|pip3?)(?=[\s\"]|$)")


def ordenes_bat(linea: str) -> list[str]:
    """La línea partida por &&, || y & fuera de comillas; los separadores quedan como elementos sueltos."""
    partes, actual, comillas, i = [], "", False, 0
    while i < len(linea):
        c = linea[i]
        if c == '"':
            comillas = not comillas
        elif not comillas and (m := SEPARADOR_BAT.match(linea, i)) and linea[i - 1:i] != "^":
            partes += [actual, m.group(0)]
            actual, i = "", i + len(m.group(0))
            continue
        actual += c
        i += 1
    return partes + [actual]


def es_lote(orden: str, carpeta: Path | None = None) -> bool:
    """El programa de la orden es un .cmd o un .bat: npm, npx, flutter, gradlew, otro .bat del proyecto..."""
    orden = orden.strip().lstrip("@(").strip()
    programa = orden[1:].split('"')[0] if orden.startswith('"') else (orden.split() or [""])[0]
    nombre = programa.replace("\\", "/").rsplit("/", 1)[-1].lower()
    if nombre.endswith((".bat", ".cmd")) or nombre in LOTES:
        return True
    return bool(carpeta and nombre and "." not in nombre
                and any((carpeta / f"{programa}{ext}").is_file() for ext in (".bat", ".cmd")))


def con_call(linea: str, carpeta: Path | None = None) -> str:
    """Pone call delante de cada orden de la línea que lanza un .cmd o un .bat (cd x && call npm install)."""
    partes = ordenes_bat(linea)
    for i in range(0, len(partes), 2):
        orden = partes[i].lstrip()
        if orden and not re.match(r"(?i)call\s", orden) and es_lote(orden, carpeta):
            partes[i] = partes[i][:len(partes[i]) - len(orden)] + "call " + orden
    return "".join(partes)


# Dónde escucha el programa: port=5055, WEB_PORT = 8765, PUERTO = 8765, def servir(port: int = 8765),
# os.environ.get("PORT", 5055), "port": 3000, add_argument("--port", default=8765), app.listen(3000),
# HTTPServer(("", 8000), ...), --port 8000, python -m http.server 8000, set PORT=5000. Un número de más solo calla el aviso.
ESCUCHA = re.compile(r"""\b\w*(?:port|puerto)\w*['"]?\s*(?::\s*int\s*=|[:=])\s*(?:int\(\s*)?"""
                     r"""(?:os\.(?:environ\.get|getenv)\(\s*['"]\w+['"]\s*,\s*)?['"]?(\d{2,5})"""
                     r"""|add_argument\(\s*['"]-[-\w]*port\w*['"][^)]*?\bdefault\s*=\s*(\d{2,5})"""
                     r"""|\.listen\(\s*(\d{2,5})|Server\(\s*\(\s*['"][^'"]*['"]\s*,\s*(\d{2,5})|--port[= ](\d{2,5})"""
                     r"""|-m\s+http\.server\s+(\d{2,5})|\bset\s+"?PORT=(\d{2,5})""", re.IGNORECASE)
# Sin puerto escrito: Flask 5000, uvicorn y python -m http.server 8000; las herramientas de frontend usan los suyos.
POR_DEFECTO = ((r"\bapp\.run\((?![^)]*\bport\b)", {5000}), (r"\bflask\s+run\b(?!.*--port)", {5000}),
               (r"\buvicorn\b(?!.*--port)", {8000}), (r"-m\s+http\.server(?!\s+\d)", {8000}),
               (r"\b(?:npm|npx|yarn|pnpm|vite|ng)\b", {3000, 4173, 4200, 5173, 8080}))
URL_LOCAL = re.compile(r"https?://(?:localhost|127\.0\.0\.1):(\d{2,5})", re.IGNORECASE)


def puertos_escucha(raiz: Path) -> set[int]:
    """Los puertos en los que puede escuchar el programa, según su código, su configuración y sus .bat."""
    rutas = archivos(raiz, ".py", ".js", ".mjs", ".cjs", ".ts", ".json", ".toml", ".ini", ".cfg", ".yml", ".yaml", ".bat", ".cmd")
    texto = "\n".join(p.read_text(encoding="utf-8", errors="replace") for p in rutas + [raiz / ".env"] if p.is_file())
    puertos = {int(next(g for g in m.groups() if g)) for m in ESCUCHA.finditer(texto)}
    return puertos.union(*(p for patron, p in POR_DEFECTO if re.search(patron, texto, re.IGNORECASE)))


# Un run.bat hacía «python -c "...db.drop_all(); db.create_all()"» antes de seed.py y de app.py: con cada doble clic se
# borraba todo lo que la dueña había dado de alta (m4135_neg4). Se mira el .bat que abre el usuario, no los que existen para
# borrar (reset, limpiar...) ni los de instalar/probar, y solo lo que se ejecuta siempre (sin un «if exist» que lo guarde).
BAT_QUE_BORRA = re.compile(r"(?i)^(test|prueba|instal|setup|build|compil|reset|reinici|limpi|borr|clean|demo)")
BORRA_DATOS = re.compile(r"(?i)\bdrop_all\s*\(|\bdrop\s+(?:table|database)\b|\b(?:os\.remove|\.unlink)\s*\([^)]*\.(?:db|sqlite3?)\b"
                         r"|^(?:del|erase)\b[^\n]*\.(?:db|sqlite3?)\b|^(?:rmdir|rd)\b[^\n]*\b(?:instance|data)\b")


CONSEJO_BORRAR = ("con doble clic se pierde lo que el usuario haya dado de alta. No borres nada al arrancar: usa db.create_all() "
                  "(no toca lo que ya existe), haz que seed.py solo cargue datos si la tabla está vacía y deja el borrado "
                  "para un reset.bat aparte.")
# Un seed.py o el propio app.py que borran las tablas al ejecutarse, lanzados desde el .bat: no dentro de un reset/test (se
# llama a propósito) ni tras un «if» que lo condicione (--reset, TESTING, un archivo que ya existe).
SE_BORRA_A_PROPOSITO = re.compile(r"(?i)reset|reinici|limpi|borr|clear|clean|wipe|drop|test|demo")
CONDICION_DE_BORRAR = re.compile(r"(?i)argv|args|testing|reset|confirm|input|environ|getenv|exists")
SQL_BORRA = re.compile(r"(?i)\bdrop\s+(?:table|database)\b")
ARCHIVO_BASE = re.compile(r"(?i)\.(?:db|sqlite3?)$")


def borra_al_arrancar(ruta: Path) -> tuple[str, int] | None:
    """(la llamada, su línea) si el script borra tablas o el archivo de la base cuando se ejecuta."""
    try:
        arbol = ast.parse(ruta.read_text(encoding="utf-8", errors="replace"))
    except (SyntaxError, ValueError):
        return None

    def buscar(nodo: ast.AST) -> tuple[str, int] | None:
        if isinstance(nodo, (ast.FunctionDef, ast.AsyncFunctionDef)) and SE_BORRA_A_PROPOSITO.search(nodo.name):
            return None
        if isinstance(nodo, ast.If) and CONDICION_DE_BORRAR.search(ast.unparse(nodo.test)):
            return None
        if isinstance(nodo, ast.Call):
            f = nodo.func
            nombre = f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else ""
            cadenas = [a.value for a in nodo.args if isinstance(a, ast.Constant) and isinstance(a.value, str)]
            if nombre == "drop_all":
                return "drop_all(", nodo.lineno
            if nombre in ("execute", "executescript") and any(SQL_BORRA.search(c) for c in cadenas):
                return "DROP TABLE", nodo.lineno
            if nombre in ("remove", "unlink") and any(ARCHIVO_BASE.search(c) for c in cadenas):
                return f"{nombre}({next(c for c in cadenas if ARCHIVO_BASE.search(c))!r})", nodo.lineno
        return next(filter(None, map(buscar, ast.iter_child_nodes(nodo))), None)

    return buscar(arbol)


def scripts_de_linea(carpeta: Path, linea: str) -> list[Path]:
    """Los .py que lanza la línea del .bat (python seed.py, "%PY%" -m app...) y existen junto a él."""
    rutas: list[Path] = []
    for m in OBJETIVO_PY.finditer(linea):
        modulo, citado, suelto, punto = m.groups()
        if punto:
            continue
        base = carpeta / (modulo.replace(".", "/") if modulo else (citado or suelto).replace("%~dp0", ""))
        candidatos = [base.with_name(base.name + ".py"), base / "__main__.py"] if modulo else [base]
        rutas += [c for c in candidatos if "%" not in str(c) and c.is_file() and not c.name.startswith("test")][:1]
    return rutas


def borra_datos_bat(b: Path, lineas: list[str], raiz: Path, inf: Informe) -> None:
    if BAT_QUE_BORRA.match(b.stem):
        return
    guardado, vistos, rel = 0, set(), relativa(b, raiz)
    for i, l in enumerate(lineas):
        if re.match(r"(?i)if\b.*\(\s*$", l):
            guardado += 1
        elif l.startswith(")") and not l.endswith("("):  # «) else (» sigue dentro del if
            guardado = max(0, guardado - 1)
        if guardado or not l or re.match(r"(?i)(rem\b|::|@?echo\b|if\b)", l):
            continue
        if (m := BORRA_DATOS.search(l)):
            inf.errores.append(f"{rel}:{i + 1} borra la base de datos en cada arranque (`{m[0]}`): {CONSEJO_BORRAR}")
            return
        for script in scripts_de_linea(b.parent, l):
            if script not in vistos and (hay := borra_al_arrancar(script)):
                inf.errores.append(f"{rel}:{i + 1} ejecuta {script.name}, que borra la base de datos en cada arranque "
                                   f"(`{hay[0]}` en {relativa(script, raiz)}:{hay[1]}): {CONSEJO_BORRAR}")
                return
            vistos.add(script)


# El README de una entrega mandaba ejecutar install.bat y run.bat, y ninguno existía (m4137_neg1): quien lo seguía no podía usar el
# sistema. Solo se miran los nombres sueltos o con carpetas del proyecto: no los que llevan variables (%USERPROFILE%\x.bat), ni los
# de un entorno virtual (Scripts\activate.bat), ni los de un comando conocido (npm.cmd), ni los que el README dice que se creen.
BAT_CITADO = re.compile(r"(?<![\w%$<>{}.\\/-])((?:[\w.-]+[\\/])*[\w.-]+\.(?:bat|cmd))\b", re.IGNORECASE)
BAT_AJENO = re.compile(r"(?i)(?:^|[\\/])(?:scripts|venv|\.venv|node_modules)[\\/]|^(?:de)?activate\.bat$|^(?:npm|npx|yarn|pip|pnpm)\.cmd$")
SE_CREA = re.compile(r"(?i)\b(?:crea|creas|crear|cree|creal[oa]|genera|generar|escribe|escribir|guarda|guardar|nuevo archivo)\b")


def bat_citado_que_no_existe(raiz: Path, inf: Informe) -> None:
    """Error si un README de la raíz cita un .bat o .cmd que no está en el proyecto."""
    existentes = {p.name.lower() for p in archivos(raiz, ".bat", ".cmd")}
    for readme in sorted(raiz.glob("README*")):
        if not readme.is_file() or readme.suffix.lower() not in ("", ".md", ".txt", ".rst"):
            continue
        faltan: list[str] = []
        for linea in readme.read_text(encoding="utf-8", errors="replace").splitlines():
            for m in BAT_CITADO.finditer(linea):
                nombre = m.group(1)
                if (BAT_AJENO.search(nombre) or SE_CREA.search(linea[:m.start()]) or nombre in faltan
                        or re.split(r"[\\/]", nombre)[-1].lower() in existentes):
                    continue
                faltan.append(nombre)
        if faltan:
            inf.errores.append(f"{readme.name} cita {', '.join(faltan[:4])}, pero no existe en el proyecto: quien siga el README "
                               "no puede usarlo. Crea ese archivo o cambia el README por lo que sí hay.")
            return


# El run.bat de una misión llamaba «resolver_sat problema.opb»: es una herramienta de Aura (como escribir o ejecutar), no
# un comando de Windows, y con doble clic salía «"resolver_sat" no se reconoce». `git` sí es un programa.
HERRAMIENTAS_AURA = frozenset(e["function"]["name"] for e in ESQUEMAS) - {"git"}


def herramienta_de_aura_como_orden(linea: str, carpeta: Path) -> str | None:
    """El nombre de la herramienta de Aura que una línea de .bat lanza como si fuera un comando; None si no hay."""
    for orden in ordenes_bat(linea)[::2]:
        orden = re.sub(f"(?i)^(?:call\\s+)?{LANZADOR}", "", orden.strip().lstrip("@(").strip())
        palabra = (orden.split() or [""])[0].strip('"').lower()
        if palabra in HERRAMIENTAS_AURA and not any((carpeta / f"{palabra}{ext}").is_file() for ext in (".bat", ".cmd", ".exe")):
            return palabra
    return None


# `pip install Flask-SQLAlchemy>=3.1` en cmd: el `>` sin comillas dobles es una redirección. La salida de pip va a un archivo llamado «3.1» (el modelo ve exit=0 y
# nada más) y el paquete se instala sin la versión pedida. Las comillas simples no protegen en cmd. Ferretería (23): 11 archivos sueltos en 9 de 145 carpetas.
PIP_INSTALA = re.compile(r"(?i)\bpip3?(?:\.exe)?\s+install\b|\buv\s+(?:pip\s+install|add)\b")
PIP_ESPEC = re.compile(r"^[A-Za-z0-9][\w.\-]*(?:\[[\w,.\-]+\])?[<>]=?\s*\d")
PIP_SALIDA = re.compile(r"(?m)^(?:Collecting |Requirement already satisfied|Using cached |Successfully installed |Installing collected packages"
                        r"|Defaulting to user installation)")
NOMBRE_DE_VERSION = re.compile(r"^\d+(?:\.\d+)+$")


def pip_sin_comillas(linea: str) -> str | None:
    """El requisito con < o > sin comillas dobles de una orden pip install (cmd lo toma por una redirección); None si no hay."""
    for orden in ordenes_bat(linea)[::2]:
        if PIP_INSTALA.search(orden):
            for token in re.findall(r'"[^"]*"|\S+', orden):
                if not token.startswith('"') and PIP_ESPEC.match(token.lstrip("'")):  # con comillas simples cmd tampoco protege el > ni el <
                    return token
    return None


def archivos_de_pip(raiz: Path) -> list[Path]:
    """Archivos sueltos de la raíz con nombre de versión (3.1) y contenido de salida de pip: los dejó un pip install paquete>=3.1 sin comillas."""
    hallados = []
    for f in sorted(raiz.iterdir()) if raiz.is_dir() else []:
        if f.is_file() and NOMBRE_DE_VERSION.match(f.name) and f.stat().st_size < 200_000:
            try:
                texto = f.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if PIP_SALIDA.search(texto):
                hallados.append(f)
    return hallados


def pip_suelto(raiz: Path, inf: Informe) -> None:
    """Aviso por cada archivo suelto de la raíz que es la salida de un pip install paquete>=3.1 sin comillas (máximo 3)."""
    for f in archivos_de_pip(raiz)[:3]:
        inf.avisos.append(f"{f.name}: archivo suelto en la raíz del proyecto con la salida de un pip install: lo creó un comando como "
                          f"`pip install paquete>={f.name}` sin comillas (en cmd el `>` es una redirección: la salida va a un archivo y el paquete "
                          f"se instala sin esa versión). Quítalo y escribe la versión entre comillas dobles (pip install \"paquete>={f.name}\") "
                          "o en requirements.txt.")


# El resolver.bat de una misión decía «regenera el .opb, lo resuelve y muestra el resultado», pero solo mostraba el .modelo
# que Aura había calculado con resolver_sat: con otros datos seguía enseñando la solución vieja.
PROMETE_RESOLVER = re.compile(r"(?i)\b(?:resuelve|resolver|resolviendo|resuelto|calcula|calculando|optimiza|optimizando)\b")
SOLVER_LIBRERIA = re.compile(r"(?i)\b(?:scipy|pysat|python-sat|z3|ortools|pulp|mip|cvxpy|highspy|pyomo|gurobipy|cplex|docplex)\b"
                             r"|sat-hibrido|motor\.exe")
ESCRIBE_ARCHIVO = re.compile(r"""open\([^)]*['"]w|write_text\(""")


def bat_sin_calculo(raiz: Path, lista: list[Path], inf: Informe) -> None:
    """Error si un .bat promete resolver, hay una solución guardada por resolver_sat (*.modelo) y nada la calcula."""
    modelos = sorted(raiz.glob("*.modelo"))
    if not modelos or not lista:
        return
    for p in archivos(raiz, ".py"):
        if re.match(r"(?i)(test_|tests?\.py|conftest)", p.name):
            continue
        texto = p.read_text(encoding="utf-8", errors="replace")
        if SOLVER_LIBRERIA.search(texto) or (".modelo" in texto and ESCRIBE_ARCHIVO.search(texto)):
            return
    for b in lista:
        promesa = PROMETE_RESOLVER.search(b.stem) or PROMETE_RESOLVER.search(b.read_text(encoding="utf-8", errors="replace"))
        if promesa:
            inf.errores.append(
                f"{relativa(b, raiz)} dice que {promesa[0].lower()}, pero nada del proyecto calcula la solución: solo muestra "
                f"{modelos[0].name}, que calculó Aura con resolver_sat. Si el usuario cambia los datos, el .bat le seguirá "
                "enseñando la solución vieja. O haces que el proyecto calcule (python-sat, z3 o scipy.optimize.milp, con su "
                "requirements.txt), o cambias el .bat y tu resumen a «muestra la solución calculada».")
            return


# Un run.bat de Rust estaba en la raíz y el proyecto en palabras\ (cargo new palabras): con doble clic, «could not find Cargo.toml»
# (m4185 rust_palabras). El agente probó el .exe a mano y verificar(ruta="palabras") no miraba el .bat de la raíz. Cada orden
# de construcción lee su manifiesto de la carpeta donde corre: aquí se sigue el cd del .bat y se comprueba que está.
MANIFIESTOS = (
    (re.compile(r"(?i)^cargo(?:\.exe)?\s+(?:\+\S+\s+)?(?:run|r|test|t|build|b|check|clippy|fmt|bench|doc)\b"), ("Cargo.toml",),
     re.compile(r"--manifest-path")),
    (re.compile(r"(?i)^go(?:\.exe)?\s+(?:run|test|build|vet|mod\s+(?:tidy|download|vendor))\b"), ("go.mod",),
     re.compile(r"\S\.go\b|(?:^|\s)-C\s")),
    (re.compile(r"(?i)^(?:npm|pnpm|yarn)(?:\.cmd)?\s+(?:run(?:-script)?|start|test|install|i|ci|build|dev)\b"), ("package.json",),
     re.compile(r"--prefix|--cwd|--workspace|(?:^|\s)-[Cw]\s")),
    (re.compile(r"(?i)^dotnet(?:\.exe)?\s+(?:run|build|test|publish|restore|watch|clean)\b"),
     ("*.csproj", "*.sln", "*.slnx", "*.fsproj", "*.vbproj"), re.compile(r"--project|\.(?:cs|fs|vb)proj\b|\.slnx?\b|(?:^|\s)-p\s")),
    (re.compile(r"(?i)^(?:mvn|mvnw)(?:\.cmd)?\s+(?:-\S+\s+)*(?:clean|compile|package|install|test|verify|spring-boot:\S+|exec:\S+)\b"),
     ("pom.xml",), re.compile(r"(?:^|\s)(?:-f|--file)\s")),
    (re.compile(r"(?i)^(?:gradle|gradlew)(?:\.bat)?\s+(?:-\S+\s+)*(?:run|build|test|assemble\w*|install\w*|bootRun|clean|check|jar)\b"),
     ("build.gradle", "build.gradle.kts", "settings.gradle", "settings.gradle.kts"),
     re.compile(r"(?:^|\s)(?:-p|--project-dir|-c|--settings-file)\s")),
    (re.compile(r"(?i)^flutter(?:\.bat)?\s+(?:run|build|test|pub|analyze)\b"), ("pubspec.yaml",), re.compile(r"$^")),
    (re.compile(r"(?i)^docker(?:\s+|-)compose\s+(?:-\S+\s+)*(?:up|down|build|run|start|stop|logs|ps|exec|pull)\b"),
     ("compose.yaml", "compose.yml", "docker-compose.yml", "docker-compose.yaml"), re.compile(r"(?:^|\s)(?:-f|--file)\s")),
    (re.compile(r"(?i)^forge(?:\.exe)?\s+(?:build|b|test|t|script|snapshot|coverage)\b"), ("foundry.toml",),
     re.compile(r"--root\b|--config-path\b|--contracts\b|(?:^|\s)-C\s")),
)
CREA_MANIFIESTO = re.compile(r"(?i)\b(?:cargo\s+(?:init|new)|npm\s+init|go\s+mod\s+init|dotnet\s+new|flutter\s+create|"
                             r"pnpm\s+(?:init|create)|yarn\s+init|forge\s+init)\b")
CD_BAT = re.compile(r"(?i)^(cd|chdir|pushd)(?:\s+/d)?(?:\s+(.*))?$")
SIN_MIRAR = re.compile(r"(?i)^(?:rem\b|::|:|@?echo\b|set\b|title\b|exit\b|goto\b|chcp\b|setlocal\b)")
NO_BUSCAR = {".git", ".venv", "venv", "node_modules", "target", ".agente", "__pycache__", "dist", "build"}


def _destino_cd(destino: str, cwd: Path | None, carpeta: Path) -> Path | None:
    """La carpeta a la que lleva el cd, o None si no se puede saber (variable) o no existe todavía."""
    t = destino.strip().strip('"').strip().replace("%~dp0", str(carpeta) + os.sep)
    if "%" in t or "!" in t or not t:
        return None
    p = Path(t)
    if not p.is_absolute():
        if cwd is None:
            return None
        p = cwd / p
    p = Path(os.path.normpath(p))
    return p if p.is_dir() else None


def _manifiesto_cerca(cwd: Path, nombres: tuple[str, ...]) -> list[str]:
    """Subcarpetas (hasta 2 niveles) de cwd donde está el manifiesto."""
    hallados = []
    for n in nombres:
        for patron in (f"*/{n}", f"*/*/{n}"):
            for f in sorted(cwd.glob(patron)):
                rel = f.parent.relative_to(cwd)
                if not (set(rel.parts) & NO_BUSCAR) and rel.as_posix() not in hallados:
                    hallados.append(rel.as_posix())
    return hallados[:3]


def _forge_perdido(cwd: Path) -> list[str]:
    """forge no falla fuera del proyecto: sale con 0 y «Nothing to compile», y el .bat decía [OK] sin ejecutar ni una prueba
    (m4237 evm_token). Solo se acusa con certeza: foundry.toml ni aquí ni arriba (forge lo busca hacia arriba), sin .sol en
    las carpetas por defecto y con el proyecto en una subcarpeta (lib/ trae los de las dependencias)."""
    if any((d / "foundry.toml").is_file() for d in (cwd, *cwd.parents)):
        return []
    if any(next((cwd / d).rglob("*.sol"), None) for d in ("src", "test", "script", "contracts")):
        return []
    return [c for c in _manifiesto_cerca(cwd, ("foundry.toml",)) if "lib" not in c.split("/")]


def manifiestos_bat(carpeta: Path, lineas: list[str]) -> list[tuple[int, str, str, list[str]]]:
    """(línea, orden, manifiesto que falta, subcarpetas donde sí está) de las órdenes del .bat (que vive en carpeta) cuyo
    manifiesto no está en la carpeta donde corren, siguiendo cd, pushd y popd."""
    if CREA_MANIFIESTO.search("\n".join(lineas)):
        return []
    cwd: Path | None = carpeta
    pila: list[Path | None] = []
    fallos = []
    for i, linea in enumerate(lineas):
        l = linea.strip()
        if not l or SIN_MIRAR.match(l):
            continue
        if re.match(r"(?i)(?:if|for)\b", l):
            if re.search(r"(?i)\b(?:cd|chdir|pushd|popd)\b", l):
                cwd = None  # un cd dentro de un if/for: a partir de ahí no se sabe dónde corre
            continue
        for o in ordenes_bat(l)[::2]:
            o = re.sub(f"(?i)^(?:call\\s+)?{LANZADOR}", "", o.strip().lstrip("@(").strip()).strip()
            if (m := CD_BAT.match(o)):
                if m[1].lower() == "pushd":
                    pila.append(cwd)
                if m[2]:
                    cwd = _destino_cd(m[2], cwd, carpeta)
                continue
            if re.match(r"(?i)popd\b", o):
                cwd = pila.pop() if pila else cwd
                continue
            if cwd is None:
                continue
            for patron, nombres, aparte in MANIFIESTOS:
                if patron.match(o) and not aparte.search(o):
                    if nombres == ("foundry.toml",):
                        if (cerca := _forge_perdido(cwd)):
                            fallos.append((i + 1, o[:50], nombres[0], cerca))
                    elif not any(next(cwd.glob(n), None) for n in nombres):
                        fallos.append((i + 1, o[:50], nombres[0], _manifiesto_cerca(cwd, nombres)))
                    break
    return fallos


def mensaje_manifiesto(orden: str, manifiesto: str, cerca: list[str]) -> str:
    base = (f"'{orden}' necesita {manifiesto} en la carpeta donde corre y no está: con doble clic fallará "
            f"(«could not find {manifiesto}» o similar). ")
    if manifiesto == "foundry.toml":
        base = (f"'{orden}' no corre en la carpeta del proyecto ({manifiesto}): forge no falla, dice «Nothing to compile» y el "
                ".bat acaba con [OK] sin compilar ni probar nada. ")
    if cerca:
        sub = cerca[0].replace("/", "\\")
        return base + f"Está en {', '.join(cerca)}: pon antes de esa orden 'cd /d \"%~dp0{sub}\"' o crea el .bat dentro de esa carpeta."
    return base + "Créalo, o corrige el cd que hay antes."


def manifiesto_bat(raiz: Path, b: Path, inf: Informe, lineas: list[str] | None = None) -> None:
    if lineas is None:
        lineas = b.read_text(encoding="utf-8", errors="replace").splitlines()
    for n, orden, manifiesto, cerca in manifiestos_bat(b.parent, lineas):
        inf.errores.append(f"{relativa(b, raiz)}:{n} " + mensaje_manifiesto(orden, manifiesto, cerca))


# Un test.bat creaba .venv, instalaba solo requirements.txt y lanzaba «python -m pytest»: con doble clic, «No module named
# pytest» (m4216 tienda_roles). El agente lo probó con el pytest del sistema y verificar daba 0 errores.
USA_VENV = re.compile(r"(?i)-m\s+venv\b|venv[\\/]Scripts[\\/]")
LANZA_PYTEST = re.compile(r'(?i)-m\s+pytest\b|^(?:call\s+)?"?(?:[^"\s&|]*[\\/])?pytest(?:\.exe)?"?(?:\s|$)')
PIP_DE_BAT = re.compile(r'(?i)\bpip3?(?:\.exe)?"?\s+install\b')
PAQUETE_PYTEST = re.compile(r"(?i)pytest(?![a-z0-9])")  # un plugin pytest-* trae pytest
# Lo que instala otro archivo (pyproject, uv, poetry) o el Python del sistema: no se sabe si pytest viene, no se juzga.
PYTEST_NO_SE_SABE = re.compile(r'(?i)--system-site-packages|\b(?:uv\s+(?:sync|run|add)|poetry)\b'
                               r'|\binstall\b.*?\s(?:-e\b|--editable\b|"?\.(?:[\[\\/"\s)]|$))')


def _ordenes_que_corren(bat: Path) -> list[tuple[int, str]]:
    return [(n, o.strip().lstrip("@(").strip())
            for n, l in enumerate(bat.read_text(encoding="utf-8", errors="replace").splitlines(), 1)
            if not re.match(r"(?i)\s*(?:rem\b|::|@?echo\b)", l) for o in ordenes_bat(l.strip())[::2]]


def _requisitos_traen_pytest(archivo: Path, vistos: set[Path]) -> bool | None:
    """¿Trae pytest este requirements (o los que incluye con -r)? None si no se puede saber."""
    if archivo in vistos:
        return False
    vistos.add(archivo)
    datos = archivo.read_bytes()
    texto = datos.decode("utf-16" if datos[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig", errors="replace")
    for linea in (x.split("#")[0].strip() for x in texto.splitlines()):
        if PAQUETE_PYTEST.match(linea):
            return True
        if (m := re.match(r"(?:-r|--requirement)[\s=]*(\S+)", linea)):
            otro = archivo.parent / m[1]
            if not otro.is_file() or (traido := _requisitos_traen_pytest(otro, vistos)) is None:
                return None
            if traido:
                return True
        elif re.match(r"-e\b|--editable\b|\.", linea):
            return None
    return False


def pytest_sin_instalar(bat: Path, solo: bool = False) -> int | None:
    """La línea del .bat que lanza pytest dentro de un entorno virtual en el que nadie lo instala; None si no hay (o no se sabe).
    Con «solo» no cuentan los .bat de al lado: es para el que crear_bat acaba de escribir, que prepara su propio .venv."""
    ordenes = _ordenes_que_corren(bat)
    lanza = next((n for n, o in ordenes if LANZA_PYTEST.search(o)), None)
    if lanza is None or not any(USA_VENV.search(o) for _, o in ordenes):
        return None
    vecinos = () if solo else (*bat.parent.glob("*.bat"), *bat.parent.glob("*.cmd"))
    todas = [o for b in {bat, *vecinos} for _, o in _ordenes_que_corren(b)]
    if not any(re.search(r"(?i)-m\s+venv\b|\buv\s+venv\b", o) for o in todas) or any(map(PYTEST_NO_SE_SABE.search, todas)):
        return None
    carpetas, archivos_r = [bat.parent], ["requirements.txt"]
    for o in todas:
        if (m := re.match(r'(?i)(?:cd|chdir|pushd)\s+(?:/d\s+)?"?([^"<>]+?)"?\s*$', o)) and (destino := m[1].replace("%~dp0", "")):
            if "%" in destino:
                return None
            carpetas.append(bat.parent / destino)
        if not (pip := PIP_DE_BAT.search(o)):
            continue
        piezas = [t.strip('"\')') for t in re.findall(r'"[^"]*"|\S+', o[pip.end():])]
        for i, pieza in enumerate(piezas):
            if PAQUETE_PYTEST.match(pieza):
                return None
            if (m := re.match(r"(?:-r|--requirement)=?(.*)", pieza)):
                archivos_r.append(m[1] or "".join(piezas[i + 1:i + 2]))
    for nombre in dict.fromkeys(archivos_r):
        hallados = [c / nombre for c in carpetas if (c / nombre).is_file()]
        # requirements.txt puede no existir (crear_bat lo instala con «if exist»); otro archivo que falta no deja saberlo.
        if "%" in nombre or (not hallados and nombre.lower() != "requirements.txt"):
            return None
        if any(_requisitos_traen_pytest(h, set()) is not False for h in hallados):
            return None
    return lanza


def bats(raiz: Path, lista: list[Path], inf: Informe) -> None:
    escucha = puertos_escucha(raiz) if lista else set()
    for b in lista:
        texto = b.read_text(encoding="utf-8", errors="replace")
        rel = relativa(b, raiz)
        if not re.search(r'cd\s+/d\s+"?%~dp0', texto, re.IGNORECASE) and re.search(r"\b(python|py|node|java|javac)\b", texto, re.IGNORECASE):
            inf.avisos.append(f"{rel}: no hace cd /d \"%~dp0\": fallará si se abre desde otra carpeta.")
        if (m := re.search(r"&(?:gt|lt|amp|quot);", texto)):
            inf.errores.append(f"{rel}: tiene '{m[0]}', que es código de HTML, y cmd lo ejecuta tal cual. Escribe > < & \" sin más.")
        lineas = [l.strip() for l in texto.splitlines()]
        manifiesto_bat(raiz, b, inf, lineas)
        for i, l in enumerate(lineas):
            if not l or re.match(r"(?i)(echo|rem|::|:|set|title|start|if|for|goto|exit)\b|@?echo\b", l):
                continue
            sigue = next((x for x in lineas[i + 1:] if x and not re.match(r"(?i)(rem\b|::)", x)), "")
            sin_call = [o.strip() for o in ordenes_bat(l)[::2] if o.strip() and not re.match(r"(?i)call\s", o.strip())
                        and es_lote(o, b.parent)]
            if sin_call and sigue:
                inf.errores.append(f"{rel}:{i + 1} '{sin_call[0][:50]}' sin call: es un .cmd y el .bat termina ahí, sin "
                                   f"ejecutar lo que sigue ('{sigue[:40]}'). Escribe 'call {sin_call[0][:50]}'.")
        for i, l in enumerate(lineas):
            if re.search(r"(http\.server|flask\s+run|uvicorn|npm\s+(run\s+)?(start|dev)|npx\s+serve|live-server)", l, re.IGNORECASE) \
                    and not re.match(r"(?i)(echo|rem|start)\b", l):
                despues = [x for x in lineas[i + 1:] if x and not re.match(r"(?i)(echo|rem|::|if |goto|exit|pause|:|\))", x)]
                if despues:
                    inf.errores.append(f"{rel}: '{l[:60]}' bloquea (el servidor no termina) y las líneas siguientes "
                                       f"('{despues[0][:40]}') nunca se ejecutan. Pon 'start \"\" http://...' ANTES del servidor.")
        # Un run.bat abría http://localhost:5000 y la app escuchaba en 5055: con doble clic, «no se puede acceder». La
        # revisión lo vio como MEDIO en 1 de 6 revisiones. Con Docker el puerto de fuera lo decide el mapeo: no se mira.
        if escucha and not re.search(r"\bdocker\b", texto, re.IGNORECASE):
            for i, l in enumerate(lineas):
                if re.match(r"(?i)(rem\b|::)", l):
                    continue
                for p in sorted({int(x) for x in URL_LOCAL.findall(l)} - escucha):
                    inf.errores.append(f"{rel}:{i + 1} abre http://localhost:{p}, pero el programa escucha en "
                                       f"{', '.join(map(str, sorted(escucha)))}: con doble clic el usuario no verá el "
                                       "sistema. Pon el mismo puerto en los dos sitios.")
        # Con doble clic el .bat recibe el PATH del Explorador, que puede no traer Python: crear_bat lo busca, pero una
        # misión cambió su run.bat con editar por «python main.py» y al usuario le salió «"python" no se reconoce».
        if not re.search(r"reg query HKCU\\Environment|%PY%|\.venv\\Scripts\\", texto, re.IGNORECASE):
            for i, l in enumerate(lineas):
                if re.match(r"(?i)(rem\b|::|@?echo\b)", l):
                    continue
                ordenes = [re.sub(f"(?i)^(?:call\\s+)?{LANZADOR}", "", o.strip().lstrip("@(").strip()) for o in ordenes_bat(l)[::2]]
                if (m := next(filter(None, map(PYTHON_SUELTO.match, ordenes)), None)):
                    inf.errores.append(f"{rel}:{i + 1} lanza '{m[1]}' sin buscarlo: con doble clic Windows puede no "
                                       f"tener Python en el PATH y el usuario verá «\"{m[1]}\" no se reconoce», aunque en "
                                       "tus pruebas funcione. Rehaz el .bat con crear_bat, que busca Python y recupera el PATH.")
                    break
        for i, l in enumerate(lineas):
            if re.match(r"(?i)(rem\b|::|@?echo\b)", l):
                continue
            if (t := herramienta_de_aura_como_orden(l, b.parent)):
                inf.errores.append(f"{rel}:{i + 1} lanza '{t}', que es una herramienta de Aura (como escribir o ejecutar) y no un "
                                   f"comando de Windows: con doble clic el usuario verá «\"{t}\" no se reconoce». Llámala tú con "
                                   "la herramienta y haz que el .bat lance un script del proyecto (por ejemplo python solver.py).")
                break
        patron = r'(?:\b(?:python|py(?: -3\.\d+)?|node|java -jar)|%PY%)\s+(?:"([^"]+\.(?:py|js|mjs|jar))"|(?!-)([^\s"&|<>]+\.(?:py|js|mjs|jar))\b)'
        for m in re.finditer(patron, texto, re.IGNORECASE):
            destino = (m.group(1) or m.group(2)).strip()
            if "%" not in destino and not (b.parent / destino).exists():
                inf.errores.append(f"{rel} ejecuta '{destino}' y ese archivo NO existe junto al .bat.")
        for i, l in enumerate(lineas):
            if not re.match(r"(?i)\s*(?:rem\b|::|@?echo\b)", l) and (t := pip_sin_comillas(l)):
                inf.avisos.append(f"{rel}:{i + 1} tiene `{t}` sin comillas: en un .bat el `>` (o el `<`) es una redirección, así que cada ejecución "
                                  "deja un archivo con la salida de pip y el paquete se instala sin esa versión. Ponlo entre comillas dobles "
                                  f"(pip install \"{t}\") o déjalo en requirements.txt.")
                break
        if (n := pytest_sin_instalar(b)):
            inf.errores.append(f"{rel}:{n} lanza pytest dentro del entorno virtual, pero nada lo instala (ni requirements.txt "
                               "ni un pip install del .bat): con un entorno virtual nuevo (primer doble clic, u otra PC) "
                               "saldrá «No module named pytest», aunque en tus pruebas funcione. Añade pytest a requirements.txt.")
        borra_datos_bat(b, lineas, raiz, inf)


# ---------------------------------------------------------------- resumen
# Una misión terminó diciendo «usuario admin, contraseña admin» y el programa creaba admin con admin123 (así lo decían
# el código y el README): la dueña no pudo entrar. La contraseña que da el resumen tiene que estar en el proyecto.
# «password,» o «password)» es un nombre de columna (INSERT INTO usuarios (nombre, username, password, rol) VALUES
# ('Administrador', ...)): el texto que viene después no es su contraseña (m4134_neg1 probaba admin/Administrador).
CLAVE_RESUMEN = re.compile(r"(?i)\b(?:contrase[ñn]a|clave|password|pass|pwd)\b(?!\s*[,)])[^`'\"\n]{0,15}?"
                           r"(?:`([^`\s]{1,40})`|\*\*([^*\s]{1,40})\*\*|\"([^\"\s]{1,40})\"|'([^'\s]{1,40})')")
# «Usuario inicial: admin / admin123», «Contraseña: admin123»: se daba el acceso sin comillas y no se comprobaba (m4329: con
# esa contraseña no se podía entrar). Sin comillas solo cuenta si lleva números: «contraseña: la del README» es prosa.
CLAVE_SUELTA = re.compile(r"(?i)\b(?:(?:usuario|login|acceso|credencial(?:es)?)\b[^\n`'\"(:]{0,25}?:[\s*]*[\w.@-]{2,30}\s*/\s*"
                          r"|(?:(?:contrase[ñn]a|password)\b[^\n`'\"(:]{0,25}?|clave\b\**):[\s*]*)"
                          r"([A-Za-z][\w.@!#$%*-]{2,30}\d[\w.@!#$%*-]{0,10})(?![\w/\\(=])")
# La 4.12.5 rechazó «empleada123», que estaba en hashlib.sha256("empleada123".encode()): también vale lo que se pasa a
# una función de hash (sha256(, md5(, hashpw(b"..."). Y a una que la cifra: la base propia la crea con cifrar("...") y en la
# m4335 se rechazó «solo aparece en los tests» la contraseña con la que de verdad se entraba.
CLAVE_CODIGO = re.compile(r"""(?i)(?:(?:hash\w*|passw\w*|pass|pwd|contrase\w*|clave\w*|sha\d{0,3}|md5|blake2\w?|\w*crypt\w*|"""
                          r"""pbkdf2\w*)['"]?\s*(?:\(|[:=,])|(?:cifrar|encriptar)\w*\s*\()\s*b?['"]([^'"\s]{1,40})['"]""")
# crear_usuario("Administrador", "admin", "admin123", "admin"): la contraseña va sin nombre; se toma la que lleva números.
CLAVE_LLAMADA = re.compile(r"""(?i)\b\w*(?:usuario|user|empleado|cuenta|account)\w*\s*\(([^()\n]*)\)""")
CON_NUMERO = re.compile(r"""['"]([A-Za-z][^'"\s]{2,38}\d[^'"\s]{0,10}|\d[^'"\s]{3,39})['"]""")


def _archivos_texto(raiz: Path, con_env: bool = False):
    """(archivo, texto) de los archivos de texto del proyecto. Un `.env` no tiene extensión y `archivos` no lo lista: con_env
    los añade (el recorrido sigue leyendo lo de siempre; solo claves_inventadas los mira)."""
    lista = archivos(raiz, ".py", ".js", ".ts", ".mjs", ".cjs", ".php", ".rb", ".go", ".java", ".cs", ".rs", ".sql", ".json",
                     ".toml", ".ini", ".cfg", ".yml", ".yaml", ".env", ".md", ".txt", ".html", ".bat")
    if con_env:
        lista += [p for p in sorted(raiz.rglob(".env*")) if p.is_file() and not ignorado(p, raiz) and p not in lista]
    for p in lista:
        if p.name.startswith(".") and not p.name.startswith(".env"):  # .fenix_chat.json guarda el propio resumen
            continue
        try:
            yield p, p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue


def _textos_proyecto(raiz: Path):
    for _, texto in _archivos_texto(raiz):
        yield texto


# La ferretería de una misión daba «empleado / empleado123» en el resumen: solo estaba en test_app.py, donde el test crea ese
# usuario; el programa solo creaba admin. Una contraseña que solo existe en los tests no sirve para entrar.
ES_DE_TEST = re.compile(r"(?i)(?:^|[\\/])(?:tests?|__tests__)[\\/]|(?:^|[\\/])(?:test_[^\\/]*|[^\\/]*_test\.[^\\/]+|"
                        r"[^\\/]*\.(?:test|spec)\.[^\\/]+|conftest\.py|tests?\.py)$")


def accesos_del_proyecto(raiz: Path) -> list[tuple[str, str]]:
    """(usuario, contraseña) con los que probar a entrar: primero las parejas que el proyecto da juntas."""
    claves = claves_del_proyecto(raiz)
    usuarios = usuarios_del_proyecto(raiz, claves)
    return list(dict.fromkeys(pares_del_proyecto(raiz, claves, usuarios) + [(u, c) for c in claves for u in usuarios]))


def claves_del_proyecto(raiz: Path, sin_tests: bool = False, con_env: bool = False) -> list[str]:
    """Contraseñas que da el proyecto (código, README...), en el orden en que aparecen; sin_tests las deja fuera de los tests."""
    conocidas: dict[str, None] = {}
    for p, texto in _archivos_texto(raiz, con_env):
        if sin_tests and ES_DE_TEST.search(relativa(p, raiz)):
            continue
        conocidas.update(dict.fromkeys(c for _, c in parejas_con_etiqueta_fija(texto)))
        conocidas.update(dict.fromkeys(CLAVE_CODIGO.findall(texto)))
        conocidas.update(dict.fromkeys(next(g for g in m.groups() if g) for m in CLAVE_RESUMEN.finditer(texto)))
        conocidas.update(dict.fromkeys(c for m in CLAVE_LLAMADA.finditer(texto) for c in CON_NUMERO.findall(m[1])))
    return [c for c in conocidas if not NO_ES_CLAVE.search(c)]  # text="Contraseña:").pack(anchor= no es una


LITERAL = re.compile(r"""[`'"]([A-Za-z][\w.@-]{2,30})[`'"]""")
# «usuario: admin / contraseña: admin123», «Usuario=`admin`», «login es admin»: el valor va tras la etiqueta, con o sin
# comillas. Un comentario así daba admin/admin123 y, sin comillas, no se emparejaba: la pareja caía fuera de las primeras
# que se prueban y «nadie puede entrar» saltaba en falso.
# Tras «:» (también «:** `x`» de un README) o tras «=» con comillas: «password = request.form.get(...)» es código.
_TRAS_ETIQUETA = r"\s*(?::\s*\**\s*[`'\"]?|=\s*[`'\"]|\s+es\s+[`'\"]?)"
USUARIO_ETIQ = re.compile(r"(?i)\b(?:usuario|username|user|login)\b" + _TRAS_ETIQUETA + r"([A-Za-z][\w.@-]{1,38})(?!\()")
CLAVE_ETIQ = re.compile(r"(?i)\b(?:contrase[ñn]a|clave|password|passwd|pwd)\b" + _TRAS_ETIQUETA +
                        r"([^\s`'\"<>*()\[\]{},;|]{3,39})(?!\()")


def pares_del_proyecto(raiz: Path, claves: list[str], usuarios: list[str]) -> list[tuple[str, str]]:
    """(usuario, contraseña) que el proyecto da juntos: en la misma línea o en la de al lado. Primero las parejas con
    etiqueta («usuario: X ... contraseña: Y»), que son las más fiables."""
    etiquetados: dict[tuple[str, str], None] = {}
    pares: dict[tuple[str, str], None] = {}
    candidatos = sorted(usuarios, key=lambda u: u.lower() in CAMPOS)  # {"usuario": "duena", ...}: primero «duena»
    for texto in _textos_proyecto(raiz):
        etiquetados.update(dict.fromkeys(parejas_con_etiqueta_fija(texto)))
        lineas = texto.splitlines()
        for i, linea in enumerate(lineas):
            zona2 = " ".join(lineas[max(0, i - 1):i + 2])
            for zona in (linea, zona2):  # etiquetados: usuario y contraseña con su etiqueta, en la zona
                us = [u.rstrip(".") for u in USUARIO_ETIQ.findall(zona)]
                cs = [c.rstrip(".") for c in CLAVE_ETIQ.findall(zona)]
                us = [u for u in us if len(u) >= 2 and valor_etiquetado(u)]
                cs = [c for c in cs if len(c) >= 3 and valor_etiquetado(c)]
                etiquetados.update(dict.fromkeys((u, c) for u in us for c in cs if u != c))
            for c in [c for c in claves if re.search(rf"[`'\"]{re.escape(c)}[`'\"]", linea)]:
                for zona in (linea, zona2):  # primero los de la misma línea
                    pares.update(dict.fromkeys((u, c) for u in candidatos
                                               if u != c and re.search(rf"[`'\"]{re.escape(u)}[`'\"]", zona)))
    # Las parejas sueltas con contraseña con número («duena»/«duena2026») son fiables; las de contraseña sin número son
    # coincidencias del código (('Administrador','admin'), ('rol','admin') de los INSERT). admin/admin123 es lo que dan
    # casi todas las webs de negocio: detrás de las etiquetadas y de las sueltas fiables (adivinada, no debe tapar a
    # «duena»/«duena2026» ni salir antes que ellas en los mensajes), pero DELANTE de las sueltas sin número: esas, sin
    # README, empujaban (admin,admin123) más allá de las 12 que se prueban -> «nadie puede entrar» en falso (m4133 neg1/neg3).
    fuertes = [p for p in pares if re.search(r"\d", p[1])]
    debiles = [p for p in pares if not re.search(r"\d", p[1])]
    por_defecto = ([("admin", c) for c in claves if re.search(r"\d", c) and c != "admin"][:2]
                   if "admin" in usuarios else [])
    return list(dict.fromkeys([*etiquetados, *fuertes, *por_defecto, *debiles]))


def usuarios_del_proyecto(raiz: Path, claves: list[str]) -> list[str]:
    """Posibles usuarios: los textos entre comillas cerca (6 líneas) de donde el proyecto da una contraseña."""
    cerca: dict[str, int] = {}
    for texto in _textos_proyecto(raiz):
        lineas = texto.splitlines()
        for i, linea in enumerate(lineas):
            if not any(re.search(rf"[`'\"]{re.escape(c)}[`'\"]", linea) for c in claves):
                continue
            for j in range(max(0, i - 6), min(len(lineas), i + 7)):
                for u in LITERAL.findall(lineas[j]):
                    if u not in claves and not NO_ES_CLAVE.search(u) and u.lower() not in ("utf-8", "utf8", "ascii"):
                        cerca[u] = min(cerca.get(u, 99), abs(i - j))
    usuarios = sorted(cerca, key=cerca.get)[:12]
    # «duena123» suele ser la contraseña de «duena»: también se prueba ese usuario, detrás de los de cerca.
    usuarios += [b for b in dict.fromkeys(re.sub(r"\d+$", "", c) for c in claves if re.search(r"\d$", c))
                 if len(b) >= 3 and b not in usuarios]
    usuarios = usuarios[:12]
    return usuarios if "admin" in usuarios else [*usuarios[:11], "admin"]


RUTA_DICHA = re.compile(r"(?<![\w./:@~-])((?:\.{1,2}/)?(?:[\w.-]+/)+[\w.-]+\.(?:py|js|mjs|ts|tsx|jsx|rs|go|java|kt|c|h|cpp|cs|rb|php|html|css|json|toml|yaml|yml|sol|bat|ps1|sh|md|sql))(?::\d+)?(?![\w/])")


def rutas_inventadas(raiz: Path, texto: str) -> list[str]:
    """Rutas con carpeta (a/b/c.ext) que el texto cita y no existen en el proyecto: una revisión las inventó (m4298: engine/,
    backend/, cmd/…). Solo cuenta si ni la ruta ni su final existen bajo la raíz (el usuario puede haber abierto una subcarpeta)."""
    dichas = {m.group(1).removeprefix("./") for m in RUTA_DICHA.finditer(texto)}
    dichas = {d for d in dichas if not d.startswith("..") and not d.split("/")[0].endswith((".com", ".org", ".io", ".net", ".dev"))}
    if not dichas:
        return []
    existentes = {d for d in dichas if (raiz / d).exists()}
    pendientes = dichas - existentes
    if not pendientes:
        return []
    todas = []
    for base, dirs, files in os.walk(raiz):
        dirs[:] = [d for d in dirs if d not in {".git", "node_modules", ".venv", "venv", "__pycache__", "target", "dist", "build"}]
        todas += [(Path(base) / f).relative_to(raiz).as_posix() for f in files]
        if len(todas) > 200_000:
            return []  # repositorio gigante: no se afirma nada
    return sorted(d for d in pendientes if not any(t == d or t.endswith("/" + d) for t in todas))


def claves_sin_respaldo(raiz: Path, resumen: str) -> tuple[list[str], list[str], set[str]]:
    """De las contraseñas que da el resumen: (las que no están en el proyecto, las que solo están en los tests, las que da el
    proyecto). Nada si el resumen no da ninguna o el proyecto no dice cuáles son."""
    dichas = {next(g for g in m.groups() if g) for m in CLAVE_RESUMEN.finditer(resumen)}
    dichas |= {c.rstrip(".*-") for c in CLAVE_SUELTA.findall(resumen)}
    dichas = {d for d in dichas if not NO_ES_CLAVE.search(d)}
    conocidas = set(claves_del_proyecto(raiz, con_env=True)) if dichas else set()
    if not conocidas:
        return [], [], set()
    solo_tests = (dichas & conocidas) - set(claves_del_proyecto(raiz, sin_tests=True, con_env=True))
    return sorted(dichas - conocidas), sorted(solo_tests), conocidas


def claves_inventadas(raiz: Path, resumen: str) -> str:
    """Contraseñas que el resumen da al usuario y no aparecen en el proyecto; '' si están o si no se sabe cuáles son."""
    malas, solo_tests, conocidas = claves_sin_respaldo(raiz, resumen)
    mensajes = []
    if malas:
        mensajes.append(f"el resumen da la contraseña {', '.join(f'«{c}»' for c in malas)}, pero no aparece en el proyecto (allí "
                        f"están: {', '.join(f'«{c}»' for c in sorted(conocidas)[:6])}). Con la del resumen el usuario no podrá entrar. "
                        "Busca en el código cuál crea el programa y corrige el resumen.")
    if solo_tests:
        donde = sorted({relativa(p, raiz) for p, texto in _archivos_texto(raiz) if ES_DE_TEST.search(relativa(p, raiz))
                        and any(c in texto for c in solo_tests)})
        mensajes.append(f"el resumen da la contraseña {', '.join(f'«{c}»' for c in solo_tests)}, pero solo aparece en los tests "
                        f"({', '.join(donde[:3])}): el programa no la crea, así que con ella el usuario no podrá entrar. Haz que "
                        "el programa cree ese usuario con esa contraseña, o quita la credencial del resumen y explica cómo crearlo "
                        "(por ejemplo, desde la pantalla de usuarios).")
    return " Además, ".join(mensajes) if len(mensajes) > 1 else "".join(mensajes)


DICE_INTERFAZ_VERIFICADA = re.compile(
    r"(?i)\b(interfaz|pantallas?|visual(?:mente)?|aspecto|diseño|UI)\b[^.\n]{0,40}\b(verificad|comprobad|probad|revisad|OK\b|funciona)"
    r"|\b(verificad|comprobad|probad|revisad)[oa]s?\b[^.\n]{0,40}\b(interfaz|pantallas?|visualmente)")
PIDE_ENTRAR = re.compile(r"\blogin_required\b|\bLoginManager\b|session\[[\"'](?:user|usuario|rol|role)|@(?:requiere|require)_\w+|/login\b")
PAGINA_DE_ENTRADA = re.compile(r"(?i)/(login|logout|acceso|entrar|signin|sign-in|ingresar|auth)\b")


def interfaz_sin_ver(raiz: Path, resumen: str, vistas: list[str]) -> bool:
    """¿El resumen da la interfaz por verificada en una web con inicio de sesión sin que se capturara nada de dentro?"""
    if not DICE_INTERFAZ_VERIFICADA.search(resumen):
        return False
    if not any(PIDE_ENTRAR.search(t) for p, t in _archivos_texto(raiz) if p.suffix in (".py", ".js", ".html")
               and not ES_DE_TEST.search(relativa(p, raiz))):
        return False
    return not any(not PAGINA_DE_ENTRADA.search(urllib.parse.urlparse(u).path)
                   and urllib.parse.urlparse(u).path not in ("", "/") for u in vistas)


def interfaz_dicha_sin_ver(raiz: Path, resumen: str, vistas: list[str]) -> str:
    """Un resumen que da la interfaz por verificada en una web con inicio de sesión de la que solo se capturó la pantalla de
    entrada (prueba 1, ferretería: «interfaz verificada» tras ver solo el login). '' si no aplica."""
    if not interfaz_sin_ver(raiz, resumen, vistas):
        return ""
    visto = f"solo capturaste {', '.join(dict.fromkeys(vistas))}" if vistas else "no capturaste ninguna pantalla"
    return ("tu resumen da la interfaz por verificada, pero el programa pide iniciar sesión y " + visto + ": no viste ninguna "
            "pantalla de dentro. Captura con ver_pantalla, por su dirección, al menos el panel y una pantalla de trabajo (si piden "
            "entrar, entra sola con la cuenta de ejemplo del proyecto), o di en el resumen qué NO se ha visto.")


# ---------------------------------------------------------------- entrada


def verificar(raiz: Path, python: str, ruta: str = ".", segundos: int = 8, maximo: int = 6000,
              previos: set[str] | None = None, idiomas_parcial: list[str] | None = None,
              ejecutar: bool = True, ya_estaba: Callable[[str], bool] | None = None, abrir_docker=None, foto=None) -> tuple[str, int]:
    """Devuelve (informe, número de errores). previos = errores y avisos normalizados que ya estaban: no cuentan.
    ejecutar=False: no lanza nada del proyecto, solo lo analiza (código ajeno que la tarea no ha cambiado).
    ya_estaba: en una auditoría, dice si un error lo tenía ya el código: se enseña, pero no cuenta."""
    ULTIMOS_HECHOS.pop(str(raiz), None)
    inf = informe_proyecto(raiz, python, ruta, segundos, idiomas_parcial, previos, ejecutar, abrir_docker, foto)
    if isinstance(inf, str):
        return inf, 1
    if previos:
        inf.previos = [re.sub(r"(NUNCA se usa).*", r"\1", e) for e in inf.errores + inf.avisos if normalizar(e) in previos]
        inf.errores = [e for e in inf.errores if normalizar(e) not in previos]
        inf.avisos = [a for a in inf.avisos if normalizar(a) not in previos]
    if ya_estaba:
        inf.viejos = [e for e in inf.errores if ya_estaba(e)]
        inf.errores = [e for e in inf.errores if e not in inf.viejos]
    inf.hechos.setdefault("pruebas", {})["registro"] = str(raiz / ".agente" / "registro.log")  # cierre_honesto: «probado a mano»
    ULTIMOS_HECHOS[str(raiz)] = inf.hechos
    return inf.texto(maximo), len(inf.errores)


def informe_proyecto(raiz: Path, python: str, ruta: str = ".", segundos: int = 8,
                     idiomas_parcial: list[str] | None = None, previos: set[str] | None = None,
                     ejecutar: bool = True, abrir_docker=None, foto=None) -> "Informe | str":
    """El informe estructurado de verificar (o un texto si la ruta no existe)."""
    base = (raiz / ruta).resolve() if ruta not in ("", ".") else raiz
    if not base.exists():
        return f"No existe: {ruta}"
    if base.is_file():  # verificar("index.html") debe probar el proyecto, no devolver "sin código"
        base = raiz
    inf = Informe()
    inf.ejecutar = ejecutar
    inf.abrir_docker = abrir_docker
    pys, htmls = archivos(base, ".py"), archivos(base, ".html", ".htm")
    jss, javas, bat = archivos(base, ".js", ".mjs"), archivos(base, ".java"), archivos(base, ".bat", ".cmd")
    if pys:
        inf.tipos.append("python")
        errores_antes = len(inf.errores)
        for p in pys:
            try:
                compile(p.read_text(encoding="utf-8", errors="replace"), str(p), "exec")
            except SyntaxError as e:
                inf.errores.append(f"{relativa(p, raiz)}:{e.lineno} ERROR DE SINTAXIS: {e.msg}")
        sintaxis_ok = len(inf.errores) == errores_antes
        peligro = borrados_fuera(raiz, pys)
        inf.errores += peligro
        lint_python(raiz, pys, inf)
        if sintaxis_ok:
            llamadas_imposibles(raiz, pys, inf)
        pruebas_borran_la_base(raiz, pys, inf)
        datos_rotos_pisados(raiz, pys, inf)
        cifras_sin_validar(raiz, pys, inf)
        lineas_repetidas(raiz, pys, inf)
        numeros_sin_atrapar(raiz, pys, inf)
        texto_guardado_como_cero(raiz, pys, inf)
        no_finitos_en_terminal(raiz, pys, inf)
        hora_utc_sin_convertir(raiz, pys, inf)
        hoy_en_utc(raiz, pys, inf)
        rect_sin_decimales(raiz, pys, inf)
        esquiva_al_verificador(raiz, pys, inf)
        bat_solo_ayuda(raiz, pys, inf)
        bat_pierde_argumentos(raiz, pys, inf)
        redireccion_que_no_redirige(raiz, pys, inf)
        seguridad_web(raiz, pys, inf)
        modo_depuracion(raiz, pys, inf)
        documentos_sin_guardia(raiz, pys, inf)
        al_empezar = restricciones_al_empezar(raiz)  # lo que el proyecto pedía de Python antes de la tarea (m4308)
        if inf.ejecutar:  # lanza el Python del equipo para saber su versión
            version_python_pedida(raiz, pys, python, inf, base=al_empezar.requisitos())
        if aflojadas := al_empezar.aflojadas_ahora():
            inf.aviso_arriba("RESTRICCIÓN AFLOJADA: " + "; ".join(aflojadas) + ". La orden no lo pedía: eso esconde un fallo de "
                             "ENTORNO. Restáuralo y corre las pruebas con un Python que cumpla, o explica en el resumen por qué "
                             "la tarea lo exigía.")
        ui_que_miente(raiz, pys, inf)
        if base == raiz:
            codigo_muerto(raiz, pys, inf, previos=previos)
        else:  # una subcarpeta: quien usa sus funciones puede estar fuera
            codigo_muerto(raiz, archivos(raiz, ".py"), inf, solo=base, previos=previos)
        if peligro:
            inf.avisos.append("No ejecuté los tests ni el programa: borrarían fuera del proyecto. Corrige antes esos borrados.")
        elif not inf.ejecutar:
            inf.omitido.append("pruebas y programa de Python")
        elif sintaxis_ok:  # con errores de sintaxis no tiene sentido ejecutar
            tests_python(raiz, pys, python, inf)
            ejecutar_python(raiz, pys, python, inf, segundos)
            lanzado = entrada_bat(raiz)
            probar_movimientos(raiz, pys, python, inf, lanzado[1] if lanzado else entrada_python(raiz, pys))
    if pys or jss:
        datos_sin_alta(raiz, base, inf)
    # Las páginas sueltas también son código del proyecto: su JavaScript puede mandar altas y borrados a ese servidor.
    servidor = base_en_servidor(raiz) if pys and htmls and inf.ejecutar else None
    if htmls or jss:
        inf.tipos.append("web")
        sueltas = [h for h in htmls if not es_plantilla(h, raiz)]
        html_estatico(raiz, sueltas, jss, inf)
        ids_dom(raiz, base, inf)
        funciones_de_botones(raiz, base, inf)
        fecha_utc_en_navegador(raiz, [*jss, *htmls], inf)
        telefono_laxo(raiz, [*jss, *htmls, *pys], inf)
        librerias_cdn(raiz, htmls, inf)
        paginas_sin_formato(raiz, base, inf)
        directas = [h for h in sueltas if not fuente_vite(h)]
        if directas and servidor:
            inf.avisos.append(f"SIN PROBAR las páginas en el navegador: sus botones pueden escribir en el servidor de datos que usa "
                              f"la app ({servidor}). No es un fallo del código.")
        elif directas and inf.ejecutar:
            navegador(raiz, directas, inf)
        elif directas:
            inf.omitido.append("la página en el navegador")
    javas = [p for p in javas if not _de_android(p, base)]  # esos los compila Gradle (android_gradle, flutter)
    if javas:
        inf.tipos.append("java")
        java(raiz, javas, inf, segundos)
    if bat:
        bats(raiz, bat, inf)
        bat_sin_calculo(raiz, bat, inf)
    if base != raiz:  # verificar("palabras") no miraba el run.bat de la raíz, que es el que abre el usuario (m4185)
        for b in sorted({*raiz.glob("*.bat"), *raiz.glob("*.cmd")} - set(bat)):
            manifiesto_bat(raiz, b, inf)
    if base == raiz:
        bat_citado_que_no_existe(raiz, inf)
        readme_miente(raiz, inf, claves_del_proyecto(raiz, sin_tests=True, con_env=True))
        pip_suelto(raiz, inf)
        roles_mal(raiz, inf)
    if pys:
        acabado(raiz, base, inf, foto)
        if base == raiz:
            base_sin_usar(raiz, inf)
    ecosistemas.verificar_todos(base, raiz, inf)
    if (vite := [h for h in htmls if fuente_vite(h)]):  # después de node(): su npm run build deja dist/
        if servidor:
            inf.avisos.append(f"SIN PROBAR la página de Vite en el navegador: puede escribir en el servidor de datos ({servidor}).")
        elif inf.ejecutar:
            paginas_vite(raiz, vite, inf)
        else:
            inf.omitido.append("la página en el navegador")
    # solo añade algo si el proyecto tiene archivos de idioma
    verificar_idiomas(raiz, inf, idiomas_parcial)
    if not inf.tipos and not bat:
        inf.avisos.append(f"No encontré código que verificar en '{ruta}': nada se ha comprobado.")
    return inf


def chequeo_rapido(raiz: Path, p: Path) -> str:
    """Tras escribir/editar un archivo: solo lo barato y seguro (lint del archivo, sintaxis JS, rutas de .bat)."""
    inf = Informe()
    suf = p.suffix.lower()
    if suf == ".py":
        inf.errores += borrados_fuera(raiz, [p])
        lint_python(raiz, [p], inf, rapido=True)
    elif suf in (".js", ".mjs"):
        _node_check(raiz, p, relativa(p, raiz), inf)
    elif suf in (".bat", ".cmd"):
        bats(raiz, [p], inf)
    elif suf in (".go", ".rs", ".yml", ".yaml") or p.name.lower() == "dockerfile" or ".dockerfile" in p.name.lower():
            ecosistemas.chequeo_rapido(raiz, p, inf)
    elif suf in (".html", ".htm"):
        if es_plantilla(p, raiz) and (mal := bloque_mal(p.read_text(encoding="utf-8", errors="replace"))):
            inf.errores.append(f"{relativa(p, raiz)}: {mal[1]} Así la plantilla no compila y la página da error 500.")
        html_estatico(raiz, [p], [], inf)
        # Recién escrito el HTML, el JS y el CSS pueden estar aún por crear: se recuerdan, no son errores.
        pendientes = [re.sub(r".* referencia '(.+)' y NO existe\.", r"PENDIENTE: crea '\1'", e) for e in inf.errores
                      if "y NO existe" in e]
        inf.errores = [e for e in inf.errores if "y NO existe" not in e]
        inf.avisos = pendientes + inf.avisos
    lineas = [f"ERROR: {e}" for e in inf.errores[:5]] + [f"AVISO: {a}" for a in inf.avisos[:4]]
    return ("\n" + "\n".join(lineas)) if lineas else ""
