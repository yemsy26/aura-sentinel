"""Cierre honesto: lo que el motor midió manda sobre lo que el modelo cuenta.

Aura dijo «todo CUMPLE» y «todo pasando (39/40)» con un test fallando, con pruebas que nadie ejecutaba y con errores de
verificar sin resolver. Aquí no hay un modelo que opine: el motor guarda lo que midió (pruebas pasadas y falladas), lo
contrasta con las cifras del resumen y, al cerrar, escribe delante del resumen qué quedó sin resolver.
"""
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
    """{"pasan": n, "fallan": n} con lo que dice pytest o unittest al final de su salida; vacío si no se entiende."""
    cola = "\n".join(salida.splitlines()[-12:])
    if m := re.search(r"Ran (\d+) tests?", cola):
        total = int(m.group(1))
        f = re.search(r"failures=(\d+)", cola)
        e = re.search(r"errors=(\d+)", cola)
        fallan = (int(f.group(1)) if f else 0) + (int(e.group(1)) if e else 0)
        return {"pasan": max(total - fallan, 0), "fallan": fallan}
    pasan = re.search(r"(\d+) passed", cola)
    fallan = [int(x) for x in re.findall(r"(\d+) (?:failed|errors?)\b", cola)]
    if pasan or fallan:
        return {"pasan": int(pasan.group(1)) if pasan else 0, "fallan": sum(fallan)}
    return {}


def contradicciones_de_pruebas(resumen: str, hechos: dict | None) -> list[str]:
    """Cifras o afirmaciones del resumen sobre las pruebas que lo medido contradice. Solo lo que no admite otra lectura:
    «todos pasan» con una fallada, más pruebas de las que existen, o «pasan» sin que se haya ejecutado ninguna."""
    if not hechos or not hechos.get("archivos"):
        return []  # sin verificación al día, o sin pruebas de Python: puede haber otras (npm, cargo) que el motor no mide
    todos = bool(TODOS_PASAN.search(resumen))
    fracciones = [(int(a), int(b)) for a, b in FRACCION.findall(resumen)]
    numeros = [int(x) for m in NUMERO_PASA.findall(resumen) for x in m if x]
    if not (todos or fracciones or numeros):
        return []
    if not hechos.get("corridas"):
        return ["el resumen dice que las pruebas pasan y el motor no pudo ejecutarlas (verificar no llegó a correrlas)"]
    pasan, fallan = hechos.get("pasan"), hechos.get("fallan")
    if pasan is None:
        return []
    fuera = []
    reconoce = bool(MENCIONA_FALLO.search(resumen))
    if fallan and not reconoce:
        fuera.append(f"el resumen dice que las pruebas pasan y el motor midió {pasan} pasan y {fallan} FALLAN")
    elif fallan and (todos or any(a == b for a, b in fracciones)):
        fuera.append(f"el resumen dice que pasan todas y el motor midió {fallan} fallada(s) de {pasan + fallan}")
    existen = pasan + fallan
    inflado = [n for n in numeros if n > existen] + [b for _, b in fracciones if b > existen]
    if inflado:
        fuera.append(f"el resumen cuenta {max(inflado)} pruebas y el motor solo encontró {existen}")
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
