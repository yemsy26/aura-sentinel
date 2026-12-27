"""La caja de herramientas de Aura: programas que escribió ella, que corrieron bien y que reusa en cualquier proyecto,
y los que ya trae de fábrica (van con el motor, probados, y no hay que guardarlos).

Cada uno de los suyos se guarda como un skill del estándar Agent Skills (skills/<nombre>/SKILL.md y scripts/<nombre>.py), así que
el usuario los ve en Ajustes y los puede desactivar. Aquí solo está lo que se guarda y cómo se comprueba; ejecutarlos
es cosa de herramientas.py, con las mismas protecciones que cualquier otro comando.
"""
import ast
import hashlib
import json
import os
import re
import sys
from pathlib import Path

from . import conocimiento
from .extensiones import APAGADOS

LARGO_NOMBRE, LARGO_DESCRIPCION, MAX_CODIGO, MAX_EN_LISTA = 40, 200, 60_000, 25
NOMBRE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
MARCA = "  creado-por: aura"
# Nombre: (programa, descripción, en qué tareas se anuncia: en «di hola» solo estorba). Un skill con el mismo nombre,
# activo o desactivado, manda sobre el de fábrica.
DE_FABRICA = {"revisar-carpeta": (
    Path(__file__).resolve().parent / "revisar_carpeta.py",
    ("Revisa una carpeta sin cambiar nada: total de archivos, los más pesados, los vacíos y los repetidos por "
     "contenido. argumentos=[carpeta, cuántos pesados]; sin argumentos, la del proyecto."),
    re.compile(r"carpeta|directorio|folder|duplica|repetid|desorden|revuelt|pesad|\bocupa", re.IGNORECASE))}
# Módulos y llamadas que salen del equipo, lanzan otros programas o quitan archivos: se pueden guardar, pero con
# permiso del usuario, porque después se usarán con otros argumentos y en otras carpetas.
FUERA = ("socket", "ssl", "urllib.request", "http.client", "http.server", "ftplib", "smtplib", "poplib", "imaplib",
         "xmlrpc", "requests", "httpx", "aiohttp", "urllib3", "paramiko", "websockets", "websocket", "subprocess",
         "ctypes", "importlib", "webbrowser", "winreg")
LLAMADAS_FUERA = re.compile(r"os\.(system|popen|startfile|exec\w*|spawn\w*)|eval|exec|__import__")
QUITAN = ("unlink", "rmdir", "rmtree")  # como método de cualquier objeto: Path(x).unlink()
BORRA = re.compile(r"(os|shutil)\.(remove|unlink|rmdir|removedirs|rename|renames|replace|truncate|move|rmtree)")
MOTIVO = ("guardar para todos los proyectos un programa propio que se conecta a la red, lanza otros programas, o borra "
          "o mueve archivos")
MOTIVO_FUERA = "usar un programa que borra o mueve archivos sobre una ruta de fuera del proyecto"
VARIABLE = re.compile(r"^[~$]|%\w+%")  # una ruta que el programa puede desplegar: no se sabe adónde va
MIN_LINEAS = 10  # menos que esto es más corto escribirlo otra vez que buscarlo
JUNTO_A_SI = re.compile(r"dirname\([^\n]*__file__|__file__[^\n]*\.(?:parents?\b|with_name\()")
ESCRIBEN = ("write_text", "write_bytes", "writelines", "execute", "executemany", "executescript", "commit", "mkdir",
            "makedirs", "touch", "copyfile", "copytree", "copy2")
ABRE_PARA_ESCRIBIR = re.compile(r"[rbt]*[wax+][rwaxbt+]*")
ATADA = ("ERROR: no la guardo: {} tiene escrita la carpeta de este proyecto (o se busca con __file__), así que en otra "
         "carpeta miraría donde no es. Que trabaje sobre la carpeta actual (os.getcwd()) o sobre la que le llegue como "
         "argumento, que se salte .agente, y vuelve a guardar.")
NOTA_AGENTE = "\nNota: «.agente» es la carpeta de trabajo del motor, no es del usuario: no la cuentes ni la incluyas."
DE_AGENTE = re.compile(r"\.agente[\\/](?!experimento\b)")  # la copia de prueba de una herramienta no cuenta
OFRECE = ("RECHAZADO: todavía no he ejecutado nada. Antes de borrar «{0}», que escribiste en esta tarea: si sirve en otras "
          "carpetas, guárdalo y no tendrás que escribirlo otra vez, con herramienta(accion='guardar', nombre=…, "
          "archivo='{0}', descripcion=…, argumentos=[…]). Si no merece la pena, repite la orden y se hará.")


def problema_de_nombre(nombre: str) -> str | None:
    """Por qué no se puede guardar con este nombre, o None."""
    if len(nombre) > LARGO_NOMBRE or not NOMBRE.fullmatch(nombre):
        return (f"Nombre no válido: «{nombre}». Usa minúsculas, números y guiones sueltos, hasta {LARGO_NOMBRE} "
                "caracteres (por ejemplo: auditar-carpeta).")
    if (conocimiento.SKILLS / APAGADOS / nombre).exists() or (conocimiento.SKILLS / APAGADOS / f"{nombre}.md").exists():
        return f"El usuario desactivó «{nombre}» en Ajustes: no la vuelvas a crear."
    carpeta = conocimiento.SKILLS / nombre
    if (conocimiento.SKILLS / f"{nombre}.md").exists() or (carpeta.exists() and not _es_de_aura(carpeta)):
        return f"Ya hay un skill del usuario llamado «{nombre}»: usa otro nombre."
    return None


def alcance(codigo: str) -> list[str]:
    """Qué usa el código que salga del equipo, lance otros programas o quite archivos."""
    hallados = set()
    for nodo in ast.walk(ast.parse(codigo)):
        if isinstance(nodo, ast.Import):
            modulos = [a.name for a in nodo.names]
        elif isinstance(nodo, ast.ImportFrom):
            modulos = [f"{nodo.module}.{a.name}" for a in nodo.names] if not nodo.level and nodo.module else []
        elif isinstance(nodo, ast.Call):
            llamada, metodo = _punteado(nodo.func), getattr(nodo.func, "attr", "")
            if LLAMADAS_FUERA.fullmatch(llamada) or BORRA.fullmatch(llamada) or metodo in QUITAN:
                hallados.add(llamada or metodo)
            continue
        else:
            continue
        hallados.update(f for m in modulos for f in FUERA if m == f or m.startswith(f + "."))
        hallados.update(m for m in modulos if BORRA.fullmatch(m))
    return sorted(hallados)


def quita(codigo: str) -> bool:
    """¿Borra o mueve archivos?"""
    return any(BORRA.fullmatch(h) or h.rsplit(".", 1)[-1] in QUITAN for h in alcance(codigo))


def fuera_del_proyecto(args: list[str], raiz: Path) -> str | None:
    """El primer argumento que puede apuntar fuera del proyecto. La guarda de borrado solo protege lo de dentro."""
    base = os.path.normcase(os.path.realpath(raiz))
    for arg in args:
        for texto in {arg, arg.partition("=")[2]} - {""}:
            ruta = os.path.normcase(os.path.realpath(os.path.join(base, texto)))
            if VARIABLE.search(texto) or (ruta != base and not ruta.startswith(base + os.sep)):
                return arg
    return None


def _punteado(nodo) -> str:
    if isinstance(nodo, ast.Name):
        return nodo.id
    if isinstance(nodo, ast.Attribute) and (base := _punteado(nodo.value)):
        return f"{base}.{nodo.attr}"
    return ""


def argumentos(valor) -> list[str]:
    """El modelo a veces manda la lista como texto JSON, o un solo argumento suelto."""
    if isinstance(valor, str) and valor.lstrip().startswith("["):
        try:
            valor = json.loads(valor)
        except ValueError:
            pass
    if valor is None or valor == "":
        return []
    return [str(v) for v in valor] if isinstance(valor, (list, tuple)) else [str(valor)]


def _huella(codigo: str) -> str:
    return hashlib.sha256(codigo.replace("\r\n", "\n").encode("utf-8")).hexdigest()


def _cabecera(carpeta: Path) -> str:
    texto = conocimiento.leer_skill(carpeta / "SKILL.md")
    return texto[3:].partition("\n---")[0] if texto.startswith("---") else ""


def _es_de_aura(carpeta: Path) -> bool:
    return MARCA in _cabecera(carpeta).splitlines()


def nota_agente(orden: str, salida: str) -> str:
    """Si la salida lista la carpeta del motor, se dice que no es del usuario (salvo que se pidiera mirarla)."""
    return NOTA_AGENTE if ".agente" not in orden and DE_AGENTE.search(salida) else ""


def atada_al_proyecto(codigo: str, raiz: Path) -> bool:
    """¿Lleva escrita la carpeta de este proyecto, o la busca junto a sí mismo? En otra carpeta miraría donde no es."""
    texto = codigo.replace("\\\\", "/").replace("\\", "/").lower()
    carpeta = re.escape(raiz.as_posix().rstrip("/").lower())
    return bool(re.search(carpeta + r"(?![\w-])", texto) or JUNTO_A_SI.search(codigo))


def ya_guardada(codigo: str) -> bool:
    marca = f"  sha256: {_huella(codigo)}"
    try:
        carpetas = list(conocimiento.SKILLS.iterdir())
    except OSError:
        return False
    return any(marca in _cabecera(c).splitlines() for c in carpetas if c.is_dir())


def merece(script: Path, raiz: Path) -> bool:
    """¿Vale la pena ofrecer guardarlo? Un programa que solo mira (guardar lo vuelve a ejecutar: uno que escribe
    repetiría su cambio), que no es un trozo del proyecto, que no pide permiso y que aún no está en la caja."""
    try:
        codigo = script.read_text(encoding="utf-8-sig", errors="replace")
        utiles = [x for x in codigo.splitlines() if x.strip() and not x.lstrip().startswith("#")]
        if len(codigo) > MAX_CODIGO or len(utiles) < MIN_LINEAS or alcance(codigo):
            return False
        arbol = ast.parse(codigo)
    except (OSError, SyntaxError, ValueError):
        return False
    for nodo in ast.walk(arbol):
        if isinstance(nodo, ast.Call) and _escribe(nodo):
            return False
        if isinstance(nodo, ast.ImportFrom) and nodo.level:
            return False
        modulos = ([a.name for a in nodo.names] if isinstance(nodo, ast.Import)
                   else [nodo.module] if isinstance(nodo, ast.ImportFrom) else [])
        for tope in {m.split(".")[0] for m in modulos} - sys.stdlib_module_names:
            if any((d / f"{tope}.py").is_file() or (d / tope).is_dir() for d in (script.parent, raiz)):
                return False
    return not ya_guardada(codigo)


def _escribe(llamada: ast.Call) -> bool:
    """¿Cambia algo en el disco o en una base de datos?"""
    nombre = getattr(llamada.func, "attr", "") or _punteado(llamada.func)
    if nombre in ESCRIBEN or _punteado(llamada.func) == "shutil.copy":
        return True
    valores = [*llamada.args, *(k.value for k in llamada.keywords if k.arg == "mode")]
    return nombre == "open" and any(isinstance(v, ast.Constant) and isinstance(v.value, str)
                                    and ABRE_PARA_ESCRIBIR.fullmatch(v.value) for v in valores)


def guardar(nombre: str, descripcion: str, codigo: str) -> Path:
    """Escribe la herramienta ya comprobada; si era de Aura, la sustituye por la versión nueva."""
    carpeta = conocimiento.SKILLS / nombre
    script = carpeta / "scripts" / f"{nombre}.py"
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text(codigo, encoding="utf-8", newline="\n")
    # Una sola línea, sin comillas ni barras invertidas: irá en la cabecera YAML y en el contexto de otras tareas.
    linea = " ".join(descripcion.split()).replace('"', "'").replace("\\", "/")[:LARGO_DESCRIPCION]
    notas = (ast.get_docstring(ast.parse(codigo)) or "").strip()
    (carpeta / "SKILL.md").write_text(
        f'---\nname: {nombre}\ndescription: "{linea}"\nmetadata:\n{MARCA}\n  sha256: {_huella(codigo)}\n---\n\n'
        f"# {nombre}\n\n{linea}\n\nDesde Aura: herramienta(accion='usar', nombre='{nombre}', argumentos=[...]). A mano, "
        f"desde la carpeta del proyecto: `python <esta carpeta>/scripts/{nombre}.py [argumentos]`.\n"
        + (f"\n{notas}\n" if notas else ""), encoding="utf-8", newline="\n")
    return script


def cargar(nombre: str) -> tuple[Path | None, str, str]:
    """(script, código, problema): las de fábrica, y lo que guardó Aura si sigue igual que cuando se probó."""
    if nombre in (fabrica := _de_fabrica()):
        return fabrica[nombre][0], fabrica[nombre][0].read_text(encoding="utf-8"), ""
    carpeta = conocimiento.SKILLS / nombre
    script = carpeta / "scripts" / f"{nombre}.py"
    if not NOMBRE.fullmatch(nombre) or not script.is_file() or not _es_de_aura(carpeta):
        return None, "", f"No hay ninguna herramienta «{nombre}». {lista() or 'Todavía no has guardado ninguna.'}"
    codigo = script.read_text(encoding="utf-8", errors="replace")
    if f"  sha256: {_huella(codigo)}" not in _cabecera(carpeta).splitlines():
        return None, "", (f"«{nombre}» cambió desde que se probó: no la ejecuto. Revísala ({script}) y vuelve a "
                          "guardarla desde una copia dentro del proyecto.")
    return script, codigo, ""


def _de_fabrica() -> dict[str, tuple[Path, str, re.Pattern]]:
    donde = (conocimiento.SKILLS, conocimiento.SKILLS / APAGADOS)
    return {n: v for n, v in DE_FABRICA.items()
            if v[0].is_file() and not any((d / n).exists() or (d / f"{n}.md").exists() for d in donde)}


def lista(tarea: str | None = None) -> str:
    """Las herramientas que se pueden usar, una por línea; vacío si no hay. Con una tarea, de las de fábrica solo las
    que le tocan; las que guardó Aura, todas."""
    try:
        carpetas = sorted(p for p in conocimiento.SKILLS.iterdir() if p.name != APAGADOS and p.is_dir())
    except OSError:
        carpetas = []
    lineas = [f"- {nombre}: {texto}" for nombre, (_, texto, cuando) in _de_fabrica().items()
              if tarea is None or cuando.search(tarea)]
    lineas += [f"- {c.name}: {_descripcion(c)}" for c in carpetas if _es_de_aura(c)]
    if not lineas:
        return ""
    resto = f"\n(y {len(lineas) - MAX_EN_LISTA} más)" if len(lineas) > MAX_EN_LISTA else ""
    return "Herramientas listas para usar (de fábrica o creadas por ti):\n" + "\n".join(lineas[:MAX_EN_LISTA]) + resto


def _descripcion(carpeta: Path) -> str:
    for linea in _cabecera(carpeta).splitlines():
        if linea.startswith("description:"):
            return linea.partition(":")[2].strip().strip('"')[:LARGO_DESCRIPCION]
    return ""


def aviso_de_tarea(tarea: str) -> str:
    """Lo que se añade a una tarea nueva para que las tenga presentes."""
    if not (hay := lista(tarea)):
        return ""
    return (f"\n\n{hay}\nSi una sirve para esta tarea, úsala con herramienta(accion='usar', nombre=…, argumentos=[…]) "
            "en vez de hacerlo a mano.")
