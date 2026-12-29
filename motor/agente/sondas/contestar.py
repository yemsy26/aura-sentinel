"""Arranca un programa del proyecto y contesta sus preguntas como quien quiere probarlo sobre una carpeta inventada.

m4343: un organizador con menú repetía su menú hasta agotar el tiempo (se le contestaba «s» a todo) y quedó sin probar.

Uso: python contestar.py programa.py [argumentos]. Qué se quiere hacer llega en AURA_CONTESTA_*."""

import builtins
import os
import re
import runpy
import sys
from collections import Counter

INTENCION = os.environ.get("AURA_CONTESTA_INTENCION", "ordenar")  # o «simular», «deshacer»
CARPETA = os.environ.get("AURA_CONTESTA_CARPETA", "")
DESTINO = os.environ.get("AURA_CONTESTA_DESTINO", "")
CUAL = os.environ.get("AURA_CONTESTA_CUAL", "1")
HAY_DESHACER = "[contestar] hay deshacer en el menu"

SI_NO = re.compile(r"(?i)(?<![a-záéíóú])(sí|si|yes|s|y)\s*/\s*(?:no|n)(?![a-záéíóú])|(?<![a-z])([sy])\s*=\s*(?:s[ií]|yes)")
ESCRIBE = re.compile(r"(?i)(?:escrib[ea]|teclea|type)\s+['\"«]([^'\"»]{1,20})['\"»]")
DESHACE = re.compile(r"(?i)deshacer|deshaz|undo|revert|restaurar|restore|rollback")
SIMULA = re.compile(r"(?i)simul|dry.?run|preview|previsualiz|vista.?previa|ensayo")
BORRA = re.compile(r"(?i)borr|elimin|delete|remov|vaciar")
OTRA_VEZ = re.compile(r"(?i)\botr[ao]s?\b|de nuevo|nuevamente|repetir|volver a|another|again")
PIDE_CARPETA = re.compile(r"(?i)(?<![a-záéíóú])carpeta|director|folder|(?<![a-z])(?:ruta|path)")
INTERROGA = re.compile(r"(?i)\b(?:qué|cu[aá]l|d[oó]nde|que carpeta|which|what|where)\b")
ES_DESTINO = re.compile(r"(?i)destino|(?<![a-z])dest|target|salida|output")
# «1. Organizar», «[2] Deshacer», «║ 3 - Salir ║», «a) Ver»
OPCION = re.compile(r"(?m)^[ \t│║|*>•\-]*[\[\(]?(?:(\d{1,2})[ \t]*[\]\)\.:\-–]|([A-Za-z])[ \t]*[\]\)\.])"
                    r"[ \t]*([^\s│║|].*?)[ \t│║|]*$")
PIDE_OPCION = re.compile(r"(?i)opci|elig|elij|elegi|selecc|choose|choice|option|\bmen[uú]")
SALIR = re.compile(r"(?i)\b(?:salir|exit|quit|terminar|cerrar)\b")
VOLVER = re.compile(r"(?i)volver|atr[aá]s|regresar|\bback\b|cancel")
MIRA = re.compile(r"(?i)\b(?:ver|mostrar|listar|consultar|show|view|list)\b|historial|history|configur|ayuda|help|estad[ií]st")
ORGANIZA = re.compile(r"(?i)organi[zc]|orden|clasific|\bmover\b|\bmove\b|renombr|rename|\bsort|aplicar|apply|ejecutar|"
                      r"execute|\brun\b")
ELEGIR_CARPETA = re.compile(r"(?i)(?:seleccion|elegir|elige|cambiar|indicar|choose|select|change)\w*\b.*"
                            r"(?:carpeta|director|folder|ruta)")
ANALIZAR = re.compile(r"(?i)analiz|escane|\bscan|analy[sz]")
PIDE_CUAL = re.compile(r"(?i)cu[aá]l|which|n[uú]mero")
TECLA = re.compile(r"(?i)\benter\b|\bintro\b")
CONFIRMA = re.compile(r"(?i)confirm|proceder|proceed|ejecutar|aplicar|continuar|continue")


class Eco:
    """La salida de siempre, apuntando lo impreso desde la última pregunta (ahí está el menú)."""

    def __init__(self, real, visto: list[str]):
        self.real, self.visto = real, visto

    def write(self, texto):
        self.visto.append(texto)
        return self.real.write(texto)

    def __getattr__(self, nombre):
        return getattr(self.real, nombre)


class Respuestas:
    def __init__(self, visto: list[str]):
        self.visto, self.menus, self.hecho = visto, {}, set()
        self.principal, self.repetidas, self.total = None, Counter(), 0

    def __call__(self, pregunta=""):
        antes = "".join(self.visto)
        respuesta = self.contestar(antes + str(pregunta))
        self.total += 1
        self.repetidas[antes, str(pregunta), respuesta] += 1
        print(f"{pregunta}{respuesta}", flush=True)
        self.visto.clear()
        if self.total > 200:  # el programa se traga el SystemExit y sigue preguntando
            os._exit(0)
        if self.total > 60 or max(self.repetidas.values()) > 3:
            raise SystemExit(0)
        return respuesta

    def si_no(self, pregunta: str, si: str = "s") -> str:
        if INTENCION == "simular":
            return "n"
        if DESHACE.search(pregunta):
            return si if INTENCION == "deshacer" else "n"
        return "n" if OTRA_VEZ.search(pregunta) else si

    def contestar(self, texto: str) -> str:
        lineas = [x for x in texto.splitlines() if x.strip()]
        linea = lineas[-1].strip() if lineas else ""
        entera = linea
        if "?" not in linea and len(lineas) > 1 and lineas[-2].rstrip().endswith("?"):
            entera = f"{lineas[-2].strip()} {linea}"
        if m := ESCRIBE.search(linea):
            return m[1]
        if m := SI_NO.search(linea):
            return self.si_no(entera, (m[1] or m[2]).lower())
        if PIDE_CARPETA.search(linea) and ("?" not in linea or INTERROGA.search(linea)) \
                and not re.search(r"(?i)opci|option|\bmen[uú]", linea):
            return DESTINO if ES_DESTINO.search(linea) else CARPETA
        opciones = {m[1] or m[2]: m[3] for m in OPCION.finditer(texto)}
        valores = opciones.values()
        if len(opciones) > 1 and (any(map(SALIR.search, valores)) or PIDE_OPCION.search(linea)
                                  or any(map(DESHACE.search, valores)) and any(map(ORGANIZA.search, valores))):
            self.menus[linea] = opciones
        if linea in self.menus:  # aunque el menú solo se imprima una vez
            return self.menu(self.menus[linea])
        if PIDE_CUAL.search(linea):
            primera = "cual" not in self.hecho
            self.hecho.add("cual")
            return CUAL if primera else "s"
        if TECLA.search(linea):
            return ""
        if "?" in entera or CONFIRMA.search(linea):
            return self.si_no(entera)
        return ""  # lo que ofrezca por defecto

    def menu(self, opciones: dict[str, str]) -> str:
        etiquetas = frozenset(opciones.values())
        self.principal = self.principal or etiquetas
        propio = etiquetas == self.principal  # o un submenú
        if any(map(DESHACE.search, etiquetas)):
            print(HAY_DESHACER)

        def busca(si, *no):
            return next((k for k, v in opciones.items() if si.search(v) and not any(p.search(v) for p in no)), None)

        def elige(paso, clave):
            self.hecho.add(paso)
            return clave

        salir = busca(SALIR)
        if not ("accion" in self.hecho and propio):
            if INTENCION == "deshacer":
                if k := busca(DESHACE):
                    return elige("accion", k)
                if not propio and CUAL in opciones:  # la lista de operaciones guardadas
                    return CUAL
            elif INTENCION == "simular":
                if k := busca(SIMULA):
                    return elige("accion", k)
            else:
                for paso, patron in (("carpeta", ELEGIR_CARPETA), ("analizar", ANALIZAR)):
                    if paso not in self.hecho and (k := busca(patron, DESHACE)):
                        return elige(paso, k)
                if k := busca(ORGANIZA, DESHACE, SIMULA, BORRA, SALIR, MIRA) or busca(ORGANIZA, DESHACE, SIMULA, BORRA,
                                                                                      SALIR):
                    return elige("accion", k)
            if not propio:  # «por tipo / por fecha»: la primera que no salga, vuelva, borre ni deshaga
                for k, v in opciones.items():
                    if not any(p.search(v) for p in (SALIR, VOLVER, BORRA, DESHACE)):
                        return k
        if salir is None:
            raise SystemExit(0)
        return salir


def main() -> None:
    programa = os.path.abspath(sys.argv[1])
    sys.argv = [programa, *sys.argv[2:]]
    sys.path[0] = os.path.dirname(programa)
    visto: list[str] = []
    imprimir = builtins.print

    def apuntar(*cosas, sep=" ", end="\n", file=None, flush=False):
        # Si el programa cambia sys.stdout (para los acentos), lo que imprime ya no pasa por el Eco.
        if file is None and not isinstance(sys.stdout, Eco):
            visto.append((" " if sep is None else sep).join(map(str, cosas)) + ("\n" if end is None else end))
        imprimir(*cosas, sep=sep, end=end, file=file, flush=flush)

    sys.stdout = Eco(sys.stdout, visto)
    builtins.print = apuntar
    builtins.input = Respuestas(visto)
    runpy.run_path(programa, run_name="__main__")


if __name__ == "__main__":
    main()
