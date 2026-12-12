"""Orientación actualizada: guías de buenas prácticas, versiones reales de paquetes e investigación web en un paso."""
import json
import re
import subprocess
import time
import urllib.parse
from pathlib import Path

from . import pasajes
from .config import RAIZ_INSTALACION

MAX_PYPI = 64_000_000  # bytes: la ficha de un paquete con muchas versiones pasa de los 3 MB de una página
DIR_GUIAS = Path(__file__).resolve().parent / "guias"
APRENDIDO = RAIZ_INSTALACION / "aprendido"  # recetas comprobadas por tema que guarda el agente con aprender(tema=...)
SKILLS = RAIZ_INSTALACION / "skills"  # skills del usuario: texto de orientación propio, nunca de la carpeta del proyecto
MAX_SKILL = 20_000  # caracteres que se leen de un skill
MAX_APRENDIDO = 60  # líneas por tema, las más recientes
ALIAS = {"juego": "pygame", "pygame-ce": "pygame", "canvas": "html-juego", "javascript": "html-juego", "js": "web",
         "html": "web", "css": "web", "flask": "api", "fastapi": "api", "rest": "api", "test": "tests",
         "pytest": "tests", "junit": "tests", "py": "python", "bats": "bat", "cmd": "bat",
         "rs": "rust", "cargo": "rust", "golang": "go", "typescript": "node", "ts": "node", "nodejs": "node",
         "node.js": "node", "npm": "node", "express": "node", "csharp": "dotnet", "c#": "dotnet", ".net": "dotnet",
         "net": "dotnet", "aspnet": "dotnet", "contenedor": "docker", "contenedores": "docker", "compose": "docker",
         "docker-compose": "docker", "podman": "docker", "servidor": "despliegue", "servidores": "despliegue",
         "deploy": "despliegue", "desplegar": "despliegue", "ssh": "despliegue", "kubernetes": "despliegue",
         "k8s": "despliegue", "matematica": "matematicas", "matemática": "matematicas", "matemáticas": "matematicas",
         "mates": "matematicas", "math": "matematicas", "sat": "matematicas", "cnf": "matematicas",
         "dimacs": "matematicas", "sympy": "matematicas", "algebra": "matematicas", "álgebra": "matematicas",
         "calculo": "matematicas", "cálculo": "matematicas", "ecuaciones": "matematicas",
         "restricciones": "matematicas", "combinatoria": "matematicas", "sudoku": "matematicas",
         "cripto": "blockchain", "crypto": "blockchain", "web3": "blockchain", "dapp": "blockchain", "defi": "blockchain",
         "solidity": "evm", "ethereum": "evm", "foundry": "evm", "forge": "evm", "hardhat": "evm", "erc20": "evm",
         "contratos": "evm", "smart-contracts": "evm", "arbitrum": "evm", "polygon": "evm", "bsc": "evm",
         "anchor": "solana", "spl": "solana", "arbitraje": "mev", "flashbots": "mev", "jito": "mev",
         "liquidaciones": "mev", "kotlin": "android", "jetpack-compose": "android", "jetpack": "android", "apk": "android",
         "gradle": "android", "dart": "flutter", "bd": "bases-de-datos", "bases": "bases-de-datos",
         "base-de-datos": "bases-de-datos", "basedatos": "bases-de-datos", "sql": "bases-de-datos",
         "postgres": "bases-de-datos", "postgresql": "bases-de-datos", "mysql": "bases-de-datos",
         "mongodb": "bases-de-datos", "mongo": "bases-de-datos", "redis": "bases-de-datos",
         "migraciones": "bases-de-datos", "tauri2": "tauri", "tauri-app": "tauri",
         "inversa": "ingenieria-inversa", "ingeniería-inversa": "ingenieria-inversa", "apktool": "ingenieria-inversa",
         "jadx": "ingenieria-inversa", "smali": "ingenieria-inversa", "decompilar": "ingenieria-inversa",
         "descompilar": "ingenieria-inversa", "parchear-apk": "ingenieria-inversa", "parche-apk": "ingenieria-inversa",
         "js-minificado": "ingenieria-inversa", "minificado": "ingenieria-inversa", "reverse": "ingenieria-inversa",
         "reverse-engineering": "ingenieria-inversa", "rol": "roles", "permisos": "roles", "permiso": "roles",
         "empleados": "roles", "usuarios": "roles", "login": "roles", "auth": "roles", "autenticacion": "roles",
         "autenticación": "roles", "autorizacion": "roles", "autorización": "roles", "flask-login": "roles",
         "acceso": "roles", "negocio": "roles", "diseño": "diseno", "ux": "diseno", "ui": "diseno",
         "estilo": "diseno", "estilos": "diseno", "visual": "diseno", "apariencia": "diseno",
         "responsive": "diseno", "movil": "diseno", "móvil": "diseno"}
REEMPLAZOS = {"pygame": "pygame-ce", "pypdf2": "pypdf", "fuzzywuzzy": "rapidfuzz", "pycrypto": "pycryptodome",
              "sklearn": "scikit-learn", "bs4": "beautifulsoup4", "opencv": "opencv-python", "pil": "pillow"}


def _clave(tema: str) -> str:
    clave = tema.strip().lower().replace(" ", "-")
    return re.sub(r"[\\/:]+", "-", ALIAS.get(clave, clave))  # es un nombre de archivo: nunca una ruta


def _aprendido(clave: str) -> str:
    f = APRENDIDO / f"{clave}.md"
    if not f.is_file():
        return ""
    return "\n\nAPRENDIDO EN TAREAS ANTERIORES (comprobado):\n" + f.read_text(encoding="utf-8").strip()


def _skill(nombre: str) -> Path | None:
    if not re.fullmatch(r"[a-z0-9][a-z0-9.-]{0,39}", nombre):
        return None
    for ruta in (SKILLS / nombre / "SKILL.md", SKILLS / f"{nombre}.md"):
        if ruta.is_file():
            return ruta
    return None


def leer_skill(ruta: Path) -> str:
    try:
        with ruta.open(encoding="utf-8-sig", errors="replace") as fh:
            return fh.read(MAX_SKILL).strip()
    except OSError:
        return ""


def descripcion_skill(texto: str) -> str:
    cuerpo = texto
    if texto.startswith("---") and "\n---" in texto[3:]:
        cabecera, _, cuerpo = texto[3:].partition("\n---")
        for linea in cabecera.splitlines():
            if linea.strip().lower().startswith("description:"):
                return linea.split(":", 1)[1].strip().strip("\"'")[:120]
    return next((linea.strip().lstrip("# ").strip()[:120] for linea in cuerpo.splitlines() if linea.strip()), "")


def _lista_skills() -> str:
    if not SKILLS.is_dir():
        return ""
    try:
        nombres = sorted({p.stem if p.is_file() else p.name for p in SKILLS.iterdir()
                          if (p.is_file() and p.suffix == ".md") or (p.is_dir() and (p / "SKILL.md").is_file())})
    except OSError:
        return ""
    lineas = [f"{n}: {descripcion_skill(leer_skill(r))}" for n in nombres if (r := _skill(n))]
    if not lineas:
        return ""
    return "\n\nSKILLS DEL USUARIO (guia('<nombre>') los abre): " + "; ".join(lineas)


def guia(tema: str) -> str:
    clave = _clave(tema)
    propio = _skill(clave)
    texto = _guia_aura(tema, hay_skill=propio is not None)
    if propio and (cuerpo := leer_skill(propio)):
        texto += f"\n\nSKILL DEL USUARIO '{clave}':\n{cuerpo}"
    return texto + _lista_skills()


def _guia_aura(tema: str, hay_skill: bool = False) -> str:
    disponibles = sorted(p.stem for p in DIR_GUIAS.glob("*.md"))
    clave = _clave(tema)
    archivo = DIR_GUIAS / f"{clave}.md"
    if not archivo.exists():
        candidatos = [d for d in disponibles if clave in d or d in clave]
        if len(candidatos) != 1:
            if hay_skill:
                return f"Guía '{clave}' (solo el skill del usuario)."
            if (propio := _aprendido(clave)):
                return f"Guía '{clave}' (solo lo aprendido):{propio}"
            return f"No hay guía '{tema}'. Disponibles: {', '.join(disponibles)}. Para otros temas usa investigar."
        clave = candidatos[0]
        archivo = DIR_GUIAS / f"{clave}.md"
    return archivo.read_text(encoding="utf-8") + _aprendido(clave)


def aprender_tema(tema: str, receta: str) -> str:
    """Añade una receta comprobada a lo aprendido de un tema; guia(tema) la mostrará en las próximas tareas."""
    clave = _clave(tema)
    if not re.fullmatch(r"[a-z0-9][a-z0-9.-]{0,40}", clave):
        return "Tema no válido: usa una palabra o dos (android, evm, docker, bases-de-datos...)."
    receta = " ".join(receta.split())[:400]
    if len(receta) < 15:
        return "La receta debe ser concreta: qué hacer, con qué comando o versión, y por qué."
    f = APRENDIDO / f"{clave}.md"
    previas = f.read_text(encoding="utf-8").splitlines() if f.is_file() else []
    if any(receta.lower() in linea.lower() for linea in previas):
        return "Eso ya estaba guardado."
    APRENDIDO.mkdir(parents=True, exist_ok=True)
    f.write_text("\n".join([*previas, f"- {receta} ({time.strftime('%Y-%m-%d')})"][-MAX_APRENDIDO:]) + "\n",
                 encoding="utf-8")
    return f"Guardado en lo aprendido de '{clave}': guia('{clave}') lo mostrará en las próximas tareas."


def _etiqueta_python(python: str) -> str:
    try:
        r = subprocess.run([python, "-c", "import sys; print(f'cp{sys.version_info[0]}{sys.version_info[1]}')"],
                           capture_output=True, text=True, timeout=15, creationflags=subprocess.CREATE_NO_WINDOW, check=False)
        return r.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


ECOSISTEMAS = {"crates": ("crates", "crates.io", "cargo", "rust"), "go": ("go", "golang"),
               "nuget": ("nuget", "dotnet", ".net", "csharp", "c#"), "docker": ("docker", "dockerhub", "imagen", "contenedor"),
               "google": ("google", "android", "androidx", "agp"), "pub": ("pub", "pub.dev", "dart", "flutter")}
PREVIA = re.compile(r"(alpha|beta|rc|dev|snapshot|eap|-m\d)", re.IGNORECASE)
ETIQUETA_VERSION = re.compile(r"^(\d+(?:\.\d+)*)(?:-([a-z][\w.]*))?$")


def _numeros(v: str) -> tuple[int, ...]:
    return tuple(int(x) for x in re.findall(r"\d+", v))


def _crates(h, nombre: str) -> str:
    d = json.loads(h._descargar(f"https://crates.io/api/v1/crates/{urllib.parse.quote(nombre)}")[0])["crate"]
    ultima = d.get("max_stable_version") or d["max_version"]
    txt = (f"crates.io {d['name']} {ultima}: {(d.get('description') or '').strip()[:150]}\n"
           f"Instalar: cargo add {d['name']} (o en Cargo.toml: {d['name']} = \"{ultima}\")")
    return txt + (f"\nDocumentación: {d['documentation']}" if d.get("documentation") else "")


def _go(h, modulo: str) -> str:
    modulo = modulo.strip().rstrip("/")
    if "." not in modulo.split("/")[0]:  # sin dominio: biblioteca estándar o nombre suelto
        return (f"'{modulo}' no es una ruta de módulo de Go. Si es de la biblioteca estándar (net/http, "
                "encoding/json...) no se instala; si no, indica la ruta completa, p. ej. github.com/gin-gonic/gin.")
    ruta = re.sub(r"[A-Z]", lambda m: "!" + m.group(0).lower(), modulo)  # escape del proxy para mayúsculas
    d = json.loads(h._descargar(f"https://proxy.golang.org/{ruta}/@latest")[0])
    txt = f"Go {modulo} {d['Version']} ({d.get('Time', '')[:10]})\nInstalar: go get {modulo}@{d['Version']}"
    mod = h._descargar(f"https://proxy.golang.org/{ruta}/@v/{d['Version']}.mod")[0]
    obsoleto = re.search(r"^//\s*Deprecated:\s*(.+)$", mod, re.MULTILINE)
    return txt + (f"\nOBSOLETO: {obsoleto.group(1).strip()}" if obsoleto else "")


def _nuget(h, paquete: str) -> str:
    versiones = json.loads(h._descargar(f"https://api.nuget.org/v3-flatcontainer/{paquete.lower()}/index.json")[0])["versions"]
    estables = [v for v in versiones if "-" not in v]
    ultima = max(estables or versiones, key=_numeros)
    return f"NuGet {paquete} {ultima}\nInstalar: dotnet add package {paquete} --version {ultima}"


def _google(h, coordenada: str) -> str:
    if ":" not in coordenada:
        return ("En el Maven de Google indica grupo:artefacto, p. ej. com.android.tools.build:gradle (plugin de "
                "Android) o androidx.core:core-ktx.")
    g, a = coordenada.strip().split(":")[:2]
    meta = h._descargar(f"https://dl.google.com/android/maven2/{g.replace('.', '/')}/{a}/maven-metadata.xml")[0]
    versiones = re.findall(r"<version>([^<]+)</version>", meta)
    estables = [v for v in versiones if not PREVIA.search(v)]
    ultima = max(estables or versiones, key=_numeros)
    texto = f"Maven de Google {g}:{a}:{ultima}\nGradle (Kotlin DSL): implementation(\"{g}:{a}:{ultima}\")"
    if (g, a) == ("com.android.tools.build", "gradle"):
        texto = (f"Plugin de Android (AGP) {ultima}: plugins {{ id(\"com.android.application\") version \"{ultima}\" }}. "
                 f"Necesita una versión mínima de Gradle y JDK 17: compruébalo con investigar('AGP {ultima} "
                 "compatibilidad Gradle') antes de fijar gradle-wrapper.properties.")
    return texto


def _pub(h, paquete: str) -> str:
    d = json.loads(h._descargar(f"https://pub.dev/api/packages/{urllib.parse.quote(paquete.strip())}")[0])
    ultima = d["latest"]
    sdk = ultima.get("pubspec", {}).get("environment", {}).get("sdk", "?")
    texto = f"pub.dev {d['name']} {ultima['version']} (SDK de Dart {sdk})\nInstalar: flutter pub add {d['name']}"
    if d.get("isDiscontinued"):
        texto += "\nOBSOLETO" + (f": usa {d['replacedBy']}" if d.get("replacedBy") else "")
    return texto


def _docker(h, imagen: str) -> str:
    nombre, _, variante = imagen.strip().partition(":")
    repo = nombre if "/" in nombre else f"library/{nombre}"
    url = f"https://hub.docker.com/v2/repositories/{repo}/tags?page_size=100&ordering=last_updated"
    etiquetas = [r["name"] for r in json.loads(h._descargar(url)[0])["results"]]
    versiones = [(m.group(1), m.group(2) or "", t) for t in etiquetas if (m := ETIQUETA_VERSION.match(t))]
    if variante:
        versiones = [v for v in versiones if variante.lower() in v[1]]
    if not versiones:
        return f"No encontré etiquetas con versión de '{imagen}' en Docker Hub (¿nombre correcto? p. ej. python, node, bitnami/redis)."
    maxima = max((v[0] for v in versiones), key=_numeros)
    misma = sorted({t for num, _, t in versiones if num == maxima}, key=lambda t: (len(t), t))
    corta = ".".join(maxima.split(".")[:2])
    lineas = [f"Docker Hub {nombre}: versión más reciente {maxima}.",
              "Etiquetas para FROM: " + ", ".join(f"{nombre}:{t}" for t in misma[:6]),
              f"Con {nombre}:{corta}[-variante] recibes los parches de {corta}. Evita latest.",
              "Para producción, si el lenguaje tiene versión LTS (Node: las pares), usa la LTS aunque no sea la más reciente."]
    return "\n".join(lineas)


def version(h, paquete: str, ecosistema: str = "pypi") -> str:
    """h: Herramientas (para descargar y conocer el Python del proyecto)."""
    paquete, eco = paquete.strip(), ecosistema.strip().lower()
    consulta = {"crates": _crates, "go": _go, "nuget": _nuget, "docker": _docker, "google": _google, "pub": _pub}
    try:
        for clave, alias in ECOSISTEMAS.items():
            if eco in alias:
                return consulta[clave](h, paquete)
        if eco in ("npm", "node", "js"):
            d = json.loads(h._descargar(f"https://registry.npmjs.org/{urllib.parse.quote(paquete, safe='@/')}/latest")[0])
            txt = f"npm {d['name']} {d['version']}: {d.get('description', '')[:150]}\nInstalar: npm install {d['name']}"
            if d.get("deprecated"):
                txt += f"\nOBSOLETO: {d['deprecated']}"
            return txt
        if eco in ("maven", "java", "gradle"):
            if ":" in paquete:
                coordenadas = [tuple(paquete.split(":")[:2])]
            else:
                url = "https://search.maven.org/solrsearch/select?" + urllib.parse.urlencode({"q": f'a:"{paquete}"', "rows": 5, "wt": "json"})
                coordenadas = [(x["g"], x["a"]) for x in json.loads(h._descargar(url)[0])["response"]["docs"]]
            if not coordenadas:
                return f"No encontré '{paquete}' en Maven Central."
            lineas = ["Maven Central (versión estable más reciente):"]
            for g, a in coordenadas[:4]:
                meta = h._descargar(f"https://repo1.maven.org/maven2/{g.replace('.', '/')}/{a}/maven-metadata.xml")[0]
                versiones = re.findall(r"<version>([^<]+)</version>", meta)
                estables = [v for v in versiones if not re.search(r"(alpha|beta|rc|m\d|snapshot|cr\d|ea)", v, re.IGNORECASE)]
                ultima = (estables or versiones or ["?"])[-1]
                lineas.append(f"- {g}:{a}:{ultima}   (pom.xml: <groupId>{g}</groupId><artifactId>{a}</artifactId><version>{ultima}</version>)")
            return "\n".join(lineas)
        nombre = REEMPLAZOS.get(paquete.lower(), paquete)
        d = json.loads(h._descargar(f"https://pypi.org/pypi/{urllib.parse.quote(nombre)}/json", maximo=MAX_PYPI)[0])
    except Exception as e:
        return f"No pude consultar {paquete} ({eco}): {e}"
    info = d["info"]
    lineas = [(f"PyPI {info['name']} {info['version']} (requiere Python {info.get('requires_python') or '?'}): "
               f"{(info.get('summary') or '')[:150]}")]
    if nombre != paquete:
        lineas.insert(0, f"'{paquete}' está desaconsejado hoy: usa '{nombre}'.")
    etiqueta = _etiqueta_python(h.python_proyecto())
    archivos = [u["filename"] for u in d.get("urls", [])]
    if etiqueta and archivos:
        puro = any(f.endswith("none-any.whl") or "abi3" in f for f in archivos)
        compatible = puro or any(f"-{etiqueta}-" in f and "win_amd64" in f for f in archivos)
        lineas.append(f"Wheel para tu Python ({etiqueta}, Windows): {'SÍ' if compatible else 'NO -> la instalación probablemente fallará; usa otra librería o py -3.12 -m venv .venv'}")
    urls = info.get("project_urls") or {}
    docs = next((v for k, v in urls.items() if re.search(r"doc", k, re.IGNORECASE)), info.get("home_page") or "")
    if docs:
        lineas.append(f"Documentación: {docs}")
    lineas.append(f"requirements.txt: {info['name']}>={info['version'].split('.')[0]}.{info['version'].split('.')[1] if '.' in info['version'] else '0'}")
    return "\n".join(lineas)


def _hace(momento: float) -> str:
    dias = int((time.time() - momento) // pasajes.DIA)
    return "hoy" if dias < 1 else "ayer" if dias == 1 else f"hace {dias} días"


def _de_memoria(pregunta: str, guardados: list, cupo: int, max_paginas: int) -> str:
    """Lo ya investigado que cubre la pregunta, agrupado por página como lo devuelve la web."""
    paginas: dict[str, list] = {}
    for p in guardados:
        paginas.setdefault(p.url, []).append(p)
    elegidas = list(paginas.items())[:max_paginas]
    pasajes.usar([p.id for _, ps in elegidas for p in ps])
    partes = [f"### {url} (leída {_hace(min(p.leido for p in ps))})\n"
              + "\n\n".join(p.texto for p in sorted(ps, key=lambda p: p.id))[:cupo] for url, ps in elegidas]
    return (f"Investigación: {pregunta}\nDe la memoria de lo ya investigado, sin salir a internet. Si no responde a la "
            "pregunta o necesitas lo más reciente, repite con web=true.\n\n" + "\n\n".join(partes))


def investigar(h, pregunta: str, max_paginas: int = 3, web: bool = False) -> str:
    """Busca, lee las mejores páginas y devuelve solo los párrafos relevantes, con fuentes.

    Memoria primero: si lo ya investigado (pasajes.py) cubre la pregunta, responde con ello sin salir a internet;
    web=True lee la web igualmente. Lo leído se guarda para la próxima vez."""
    cupo = max(800, h.max_chars // max_paginas - 100)
    if not web and (guardados := pasajes.buscar(pregunta)):
        return _de_memoria(pregunta, guardados, cupo, max_paginas)
    resultados = h.web_buscar(pregunta)
    urls = re.findall(r"^\s+(https?://\S+)", resultados, re.MULTILINE)
    urls = [u for u in urls if not re.search(r"youtube\.com|tiktok\.com|facebook\.com|pinterest\.|instagram\.", u)]
    if not urls:
        return resultados
    partes, vistos, leidos = [], set(), []
    for u in urls:
        if len(partes) >= max_paginas:
            break
        texto = h.web_leer(u, buscar=pregunta)
        if texto.startswith(("No se pudo", "URL inválida")):
            continue  # página bloqueada: probar la siguiente
        cuerpo = texto.split("\n", 1)[1] if "\n" in texto else texto
        utiles = []
        for par in cuerpo.split("\n\n"):
            par = par.strip()
            # fuera menús e índices: párrafos muy cortos sin código, y repetidos entre páginas
            lineas = [l for l in par.splitlines() if l.strip()]
            es_menu = len(lineas) >= 4 and sum(len(l.strip()) for l in lineas) / len(lineas) < 28 and "(" not in par
            if (len(par) < 50 and "(" not in par) or es_menu or par in vistos:
                continue
            vistos.add(par)
            utiles.append(par)
        if utiles:
            partes.append(f"### {u}\n" + "\n\n".join(utiles)[:cupo])
            # sin la marca de recortar(): ese párrafo está cortado por la mitad
            leidos.append((u, [p for p in utiles if "caracteres omitidos ...]" not in p]))
    if not partes:
        return f"No pude leer ninguna página útil. Resultados de búsqueda:\n{resultados}"
    pasajes.guardar(pregunta, leidos)
    return f"Investigación: {pregunta}\n\n" + "\n\n".join(partes)
