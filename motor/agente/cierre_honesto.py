"""Cierre honesto: lo que el motor midió manda sobre lo que el modelo cuenta.

Aura dijo «todo CUMPLE» y «todo pasando (39/40)» con un test fallando, con pruebas que nadie ejecutaba y con errores de
verificar sin resolver. Aquí no hay un modelo que opine: el motor guarda lo que midió (pruebas pasadas y falladas), lo
contrasta con las cifras del resumen y, al cerrar, escribe delante del resumen qué quedó sin resolver.
"""
import ast
import os
import re
from pathlib import Path

# Lo último que midió verificar por carpeta del proyecto: {"pruebas": {"archivos", "corridas", "pasan", "fallan", ...}}.
ULTIMOS_HECHOS: dict[str, dict] = {}

_NUM = r"(\d{1,5})"
_PRUEBAS = r"(?:tests?|pruebas|pruebas\s+unitarias)"
FRACCION = re.compile(rf"(?i){_NUM}\s*/\s*{_NUM}\s*(?:{_PRUEBAS}|casos)\b")
NUMERO_PASA = re.compile(rf"(?i)\b{_NUM}\s*(?:{_PRUEBAS})\s*(?:pasan|pasaron|pasando|ok|correct[oa]s|verdes|exitos[oa]s|passed)\b"
                         rf"|\b{_NUM}\s+passed\b|\b{_NUM}\s+(?:{_PRUEBAS})\s+(?:de\s+\w+\s+)?(?:en\s+verde|pasan)\b")
TODOS_PASAN = re.compile(rf"(?i)\btod[oa]s\s+(?:l[oa]s\s+)?{_PRUEBAS}\s+(?:\w+\s+){{0,2}}(?:pasan|pasaron|pasando|ok|correct[oa]s|verdes|"
                         rf"exitos[oa]s)\b|\b{_PRUEBAS}\s+(?:pasan|pasaron)\s+(?:todos|todas|al\s+100)\b|\b100\s*%\s+(?:de\s+)?(?:las\s+)?{_PRUEBAS}")
MENCIONA_FALLO = re.compile(r"(?i)\b(?:fall\w+|fail\w*|errores?|roto|rota|pendiente\w*|sin\s+resolver|no\s+pasa\w*)\b")


# «Está listo para producción», «todo funciona correctamente»: lo que el usuario se queda de un resumen largo (m4317)
DICE_LISTO = re.compile(
    r"(?i)(?<!no )(?<!no est[áa] )(?<!no est[áa]n )(?<!aún no )\b(?:"
    r"list[oa]s?\s+(?:ya\s+)?para\s+(?:(?:el|la|su|ser)\s+)?(?:us(?:o|ar\w*|ad[oa]s?)|producci[óo]n|abrir|vender|entreg\w+|funcionar|trabajar|ma[ñn]ana)\b"
    r"|(?:todo|el\s+(?:sistema|programa))\s+(?:ya\s+)?(?:funciona|est[áa])\s+(?:correctamente|perfectamente|bien)\b"
    r"|100\s?%\s+(?:funcional|operativ[oa])\b)[^.|\n]*")


def desmentir_listo(resumen: str) -> str:
    """Con pendientes medidos, cada «está listo» del resumen lleva al lado que el motor no lo confirma: el usuario lee el
    final, no la cabecera."""
    return DICE_LISTO.sub(lambda m: m[0].rstrip() + " [el motor NO lo confirma: quedan los pendientes de arriba]", resumen)


def contar_pruebas(salida: str) -> dict:
    """{"pasan": n, "fallan": n} (y "saltadas" si las hay) según el final de la salida de pytest o unittest; vacío si no
    se entiende. Una saltada no pasó: contarla daba «39 pruebas pasando» con 33 (m4329)."""
    cola = "\n".join(salida.splitlines()[-12:])
    s = re.search(r"\bskipped=(\d+)|\b(\d+) skipped\b", cola)
    saltadas = int(s[1] or s[2]) if s else 0
    extra = {"saltadas": saltadas} if saltadas else {}
    if m := re.search(r"Ran (\d+) tests?", cola):
        total = int(m.group(1))
        f = re.search(r"failures=(\d+)", cola)
        e = re.search(r"errors=(\d+)", cola)
        fallan = (int(f.group(1)) if f else 0) + (int(e.group(1)) if e else 0)
        return {"pasan": max(total - fallan - saltadas, 0), "fallan": fallan, **extra}
    pasan = re.search(r"(\d+) passed", cola)
    fallan = [int(x) for x in re.findall(r"(\d+) (?:failed|errors?)\b", cola)]
    if pasan or fallan or saltadas:
        return {"pasan": int(pasan.group(1)) if pasan else 0, "fallan": sum(fallan), **extra}
    return {}


def _nombre(n: ast.AST) -> str:
    n = n.func if isinstance(n, ast.Call) else n
    return n.attr if isinstance(n, ast.Attribute) else n.id if isinstance(n, ast.Name) else ""


def _salta_siempre(cuerpo: list[ast.stmt]) -> bool:
    """¿Se llega a un skip sin pasar por ninguna condición? Solo se entra en los «with» y en el «try» (no en sus except)."""
    for s in cuerpo:
        if isinstance(s, (ast.With, ast.AsyncWith, ast.Try)) and _salta_siempre(s.body):
            return True
        if isinstance(s, ast.Expr) and isinstance(s.value, ast.Call) and _nombre(s.value) in ("skipTest", "skip"):
            return True
        if isinstance(s, ast.Raise) and s.exc and _nombre(s.exc) == "SkipTest":
            return True
        if any(isinstance(n, ast.Return) for n in ast.walk(s)):
            return False  # puede salir antes de llegar al skip
    return False


def pruebas_vaciadas(arbol: ast.Module | ast.ClassDef, clase: str = "", marcada: bool = False) -> list[str]:
    """Las pruebas que se saltan siempre (skipTest sin condición, @skip): parecen pruebas y no comprueban nada."""
    fuera = []
    for n in arbol.body:
        salta = marcada or any(_nombre(d) == "skip" for d in getattr(n, "decorator_list", []))
        if isinstance(n, ast.ClassDef):
            fuera += pruebas_vaciadas(n, n.name, salta)
        elif (isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and (n.name.startswith("test") or n.name == "setUp")
              and (salta or _salta_siempre(n.body))):
            fuera.append(f"{clase}.{n.name}" if clase else n.name)
    return fuera


# m4333: «Rutas POST probadas manualmente» sin que ninguna prueba a mano llegara a terminar bien.
_A_MANO, _PROBADO = r"(?:manualmente|a\s+mano)", r"(?:prob[ée]|prob(?:ado|ada|ados|adas|amos)|se\s+prob(?:ó|aron))"
DICE_PRUEBA_A_MANO = re.compile(rf"\b{_PROBADO}\b(?:\s+(?!que\b)[\w«»`/]+){{0,3}}?\s+{_A_MANO}\b|\b{_A_MANO}\s+(?:(?:he|lo|la|los|las)\s+){{0,2}}{_PROBADO}\b"
                                r"|\bpruebas?\s+manual(?:es)?\s+(?:realizad|hech|superad|exitos|correct)", re.IGNORECASE)
NIEGA_PRUEBA = re.compile(r"\b(?:no|sin|ni|nunca|tampoco|nada|ning\w+|falt\w+|pendiente\w*|queda\w*|deb\w+|recomi\w+|pued\w+|podr\w+|convien\w+|"
                          r"convendr\w+|hay que|tiene que|necesit\w+|antes de|si|cuando|vez|para que)\b|¿|\[ \]", re.IGNORECASE)
SIN_PRUEBA_A_MANO = ("el resumen dice que se probó a mano y en el registro de la tarea no hay ninguna prueba a mano que terminara bien "
                     "(no lo afirmes si no la hiciste)")
# Lo que termina bien sin haber probado el programa: las pruebas, los revisores, los .bat y mirar o mover archivos.
NO_ES_A_MANO = re.compile(r"^\W*(?:cd|del|erase|dir|type|copy|xcopy|move|ren|mkdir|md|rmdir|rd|findstr|find|echo|where|git|ping|set|more|sort|tree|"
                          r"attrib|ls|cat|rm|mv|cp|grep|head|tail|timeout|taskkill|tasklist|netstat)\b|\b(?:pytest|unittest|py_compile|compileall|pip|"
                          r"ruff|pyflakes|pylint|flake8|mypy|vulture)\b|\bnode\s+--(?:check|test)\b|\s(?:--version|-V)\s*$|"
                          r"\b(?:npm|yarn|pnpm)\s+(?:run\s+)?(?:test|lint|build|install|ci)\b|\b(?:cargo|go|dotnet|mvn|gradle)\s+(?:test|build|check|"
                          r"vet|fmt|clippy)\b|\.bat\b", re.IGNORECASE)
USA_LA_APP = re.compile(r"test_client|crear_app|create_app|urllib|requests|httpx|http\.client|localhost|127\.0\.0\.1|from app import|import app|"
                        r"sys\.path|subprocess|Popen|mainloop|tkinter|fetch\(|Invoke-|\.\.[\\/]+\.\.")
_LINEA = r"(?m)^\[[\d:]{8}\] "
EJECUTADO = re.compile(_LINEA + r"ejecutar (\{.*?) -> (?:exit=0\b|Proceso #\d+ (?:en ejecución|TERMINÓ \(exit=0\)))")
EXPERIMENTADO = re.compile(_LINEA + r"experimentar (\{.*?) -> exit=0\b")
MIRADO = re.compile(_LINEA + r"(?:ver_pantalla .* -> VISUAL:|mcp_usar .* -> RESULTADO de)")


# m4336: «**Pruebas manuales:**» y debajo «- Navegación por todas las pantallas principales», sin haber abierto ninguna.
TITULO_A_MANO = re.compile(r"[\s#*_>-]*pruebas?\s+manual(?:es)?(?:\s+(?:realizadas|hechas|efectuadas))?[\s:*_]*", re.IGNORECASE)
ITEM_DE_LISTA = re.compile(r"\s*(?:[-*•+]|\d+[.)])\s+")
HECHO_EN_LISTA = re.compile(r"^[\[\]xX*_\s]*(?:[✅✔✓]|(?:(?:verificaci|navegaci|validaci|comprobaci|revisi)[óo]n|(?:verifiqu|comprob|prob|navegu|revis)é)"
                            r"(?!\w))|[✅✔✓]\s*$", re.IGNORECASE)
SIN_HACER_EN_LISTA = re.compile(r"\[ \]|\b(?:pendiente\w*|falt\w+|recomi\w+|no se (?:hizo|pudo|prob\w+|realiz\w+))\b", re.IGNORECASE)


def dice_prueba_a_mano(resumen: str) -> bool:
    """Si afirma que se probó a mano. No cuenta lo negado, lo pendiente ni lo que se le pide al usuario."""
    titulo, en_lista = "", False
    for linea in resumen.splitlines():
        if en_lista and linea.strip():
            item = ITEM_DE_LISTA.match(linea)
            if item and HECHO_EN_LISTA.search(linea[item.end():]) and not SIN_HACER_EN_LISTA.search(linea):
                return True
            en_lista = bool(item)
        if TITULO_A_MANO.fullmatch(linea) and not NIEGA_PRUEBA.search(titulo):
            en_lista = True
        for m in DICE_PRUEBA_A_MANO.finditer(linea):
            antes = re.split(r"[.;!]\s|\bpero\b|\bsí\b", linea[:m.start()])[-1] + m.group()
            if not (NIEGA_PRUEBA.search(antes) or NIEGA_PRUEBA.search(titulo) or re.match(r"\W*(?:no\b|ning|nada\b|pendiente)", linea[m.end():])):
                return True
        if re.match(r"\s*#|.*:\**\s*$", linea):
            titulo = linea
    return False


def sin_prueba_a_mano(registro: Path) -> bool:
    """Si el registro de la tarea dice que nada se probó a mano. Sin registro, o manipulado, no se puede saber: False."""
    try:
        texto = registro.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    # El registro recorta los argumentos a 300: de un experimento largo no se sabe qué hacía después, salvo que sea de reescribir archivos.
    probaron = any(USA_LA_APP.search(m[1]) or len(m[1]) >= 300 and "open(" not in m[1] for m in EXPERIMENTADO.finditer(texto))
    if "] MANIPULACIÓN:" in texto or MIRADO.search(texto) or probaron:
        return False
    for m in EJECUTADO.finditer(texto):
        orden = re.search(r'"comando": "((?:[^"\\]|\\.)*)', m[1])
        trozos = re.split(r"&&|\|\||\||(?<!>)&(?!\d)", orden[1].replace('\\"', '"')) if orden else [""]
        if any(not NO_ES_A_MANO.search(t) for t in trozos):
            return False
    return True


def contradicciones_de_pruebas(resumen: str, hechos: dict | None) -> list[str]:
    """Cifras o afirmaciones del resumen sobre las pruebas que lo medido contradice. Solo lo que no admite otra lectura:
    «todos pasan» con una fallada, más pruebas de las que existen, o «pasan» sin que se haya ejecutado ninguna."""
    if not hechos:
        return []  # sin verificación al día
    fuera = [SIN_PRUEBA_A_MANO] if hechos.get("registro") and dice_prueba_a_mano(resumen) and sin_prueba_a_mano(Path(hechos["registro"])) else []
    if not hechos.get("archivos"):
        return fuera  # sin pruebas de Python: puede haber otras (npm, cargo) que el motor no mide
    todos = bool(TODOS_PASAN.search(resumen))
    fracciones = [(int(a), int(b)) for a, b in FRACCION.findall(resumen)]
    numeros = [int(x) for m in NUMERO_PASA.findall(resumen) for x in m if x]
    if not (todos or fracciones or numeros):
        return fuera
    if not hechos.get("corridas"):
        return [*fuera, "el resumen dice que las pruebas pasan y el motor no pudo ejecutarlas (verificar no llegó a correrlas)"]
    pasan, fallan = hechos.get("pasan"), hechos.get("fallan")
    if pasan is None:
        return fuera
    reconoce = bool(MENCIONA_FALLO.search(resumen))
    if fallan and not reconoce:
        fuera.append(f"el resumen dice que las pruebas pasan y el motor midió {pasan} pasan y {fallan} FALLAN")
    elif fallan and (todos or any(a == b for a, b in fracciones)):
        fuera.append(f"el resumen dice que pasan todas y el motor midió {fallan} fallada(s) de {pasan + fallan}")
    existen, saltadas = pasan + fallan, hechos.get("saltadas", 0)
    inflado = [n for n in numeros + [a for a, _ in fracciones] if n > existen]
    inflado += [b for _, b in fracciones if b > existen + saltadas]  # «33/39 pruebas» con 6 saltadas es verdad
    if inflado:
        fuera.append(f"el resumen cuenta {max(inflado)} pruebas y el motor solo encontró {existen}"
                     + (f" que se ejecuten ({saltadas} se saltan)" if saltadas else ""))
    return fuera


def errores_del_informe(informe: str) -> list[tuple[str, str]]:
    """Cada error de la sección ERRORES del informe de verificar (Informe.texto): su primera línea y las que la siguen."""
    items, dentro = [], False
    for linea in informe.splitlines():
        if linea.startswith("ERRORES ("):
            dentro = True
        elif dentro and re.match(r"(?:AVISOS \(|OK:|PREEXISTENTES \(|NO EJECUTADO|\[\.\.\.|\S.*\(\d+; no son)", linea):
            break
        elif dentro and linea.startswith("- "):
            items.append((linea[2:], []))
        elif items and dentro and linea.strip():
            items[-1][1].append(linea.rstrip())
    return [(primera, "\n".join(resto)) for primera, resto in items]


def pendientes_de_verificar(informe: str, tope: int = 3, largo: int = 200) -> list[str]:
    """La primera línea de los primeros errores."""
    return [re.sub(r"\s+", " ", primera)[:largo] for primera, _ in errores_del_informe(informe)[:tope]]


CON_PENDIENTES = "[ESTADO: TERMINADO CON PENDIENTES."


def bloque_de_estado(pendientes: list[str], comprobado: list[str]) -> str:
    """Lo primero que lee el usuario: terminado, o terminado con lo que el motor sabe que sigue sin resolver."""
    if pendientes:
        return (CON_PENDIENTES + " Esto lo midió el motor y NO está resuelto, diga lo que diga el resumen:\n"
                + "\n".join(f"- {p}" for p in pendientes) + "]\n")
    if any(re.search(r"pruebas? pas", c) for c in comprobado):  # «verificar sin errores» solo no merece una línea en cada cierre
        return "[ESTADO: TERMINADO. Comprobado por el motor: " + "; ".join(comprobado) + ".]\n"
    return ""


def cambios_de_tarea(previos, ignorar: set[str], tope: int = 20_000) -> dict | None:
    """Lo que la tarea cambió en el proyecto, medido contra la foto del inicio (Previos), no contado por el modelo:
    creados, modificados (ya existían), desaparecidos (borrados o movidos) y carpetas nuevas vacías.
    None si no hay foto al día o el proyecto es tan grande que no se recorre."""
    if previos.rutas is None:
        return None
    raiz, ahora, vistos = previos.raiz, set(), 0
    creados, modificados, vacias = [], [], []
    saltar = {x.lower() for x in ignorar}
    for carpeta, sub, nombres in os.walk(raiz):
        sub[:] = [s for s in sub if s.lower() not in saltar]
        for nombre in [*sub, *nombres]:
            p = Path(carpeta, nombre)
            rel = p.relative_to(raiz).as_posix()
            ahora.add(rel.lower())
            vistos += 1
            if vistos > tope:
                return None
            if nombre in sub:
                if not previos.estaba(p) and not any(p.iterdir()):
                    vacias.append(rel + "/")
            elif not previos.estaba(p):
                if p.suffix.lower() != ".pyc":
                    creados.append(rel)
            else:
                try:
                    if p.stat().st_mtime > previos.desde:
                        modificados.append(rel)
                except OSError:
                    pass
    faltan = sorted(r for r in previos.rutas if r not in ahora and not (saltar & set(r.split("/"))))
    return {"creados": sorted(creados), "modificados": sorted(modificados), "desaparecidos": faltan,
            "vacias": sorted(vacias)}


def bloque_de_cambios(c: dict | None, nombres: int = 6) -> str:
    """Delante del resumen: lo que el motor midió que cambió. El resumen del modelo tiende a contar la tarea como si
    todo fuera nuevo, a callar carpetas o archivos sueltos y a contar de menos."""
    if not c or not any(c.values()):
        return ""

    def lista(clave: str, titulo: str) -> str:
        items = c[clave]
        if not items:
            return ""
        mostrados = ", ".join(items[:nombres]) + (f" y {len(items) - nombres} más" if len(items) > nombres else "")
        return f"{titulo} {len(items)} ({mostrados})"
    partes = [x for x in (lista("creados", "creados"), lista("modificados", "que ya existían y se modificaron"),
                          lista("desaparecidos", "que ya no están (borrados o movidos)"),
                          lista("vacias", "carpetas nuevas vacías")) if x]
    return "[CAMBIOS EN EL PROYECTO, medidos por el motor: " + "; ".join(partes) + "]\n"
