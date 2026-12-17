"""Lo que el proyecto DECLARABA pedir de Python al empezar la tarea (m4307, m4308).

m4307: ante un proyecto que pide `<3.14` con Python 3.14 en el PATH, el modelo aflojó `requires-python` (y el README) en vez de
usar un Python que cumpliera; como el aviso de ENTORNO se calcula con el pyproject de AHORA, al aflojarlo el aviso desaparecía
y el cierre decía «todo bien». Aquí se guarda lo declarado al empezar (en .agente/restricciones.json, que el modelo no escribe)
para que el aviso, la guardia al editar y el cierre honesto juzguen contra eso y no contra lo que el modelo dejó.
"""
import json
import re
import time
from pathlib import Path

from . import version_python as vp
from .en_curso import sello

ARCHIVO = "restricciones.json"
# Una orden que habla de versiones de Python: ahí cambiar el manifiesto puede ser lo pedido y no se bloquea nada.
PIDE_VERSION = re.compile(r"requires-python|python_requires|\.python-version|runtime\.txt|pyproject|versi[oó]n(?:es)? de python|"
                          r"python\s*3\.\d|soport|compatib", re.IGNORECASE)


class Base:
    def __init__(self, raiz: Path, dir_agente: Path):
        self.raiz, self.archivo = raiz, dir_agente / ARCHIVO
        self.req: dict[str, str] | None = None  # None: no hay foto (carpeta ajena, archivo roto)
        self.pide_cambiarla = False
        self.avisados: set[str] = set()

    def tomar(self, orden: str) -> None:
        self.req = {n: e for n in vp.MANIFIESTOS if (e := vp.declarado(n, vp._leer(self.raiz / n)))}
        self.pide_cambiarla = bool(PIDE_VERSION.search(orden))
        self.avisados.clear()
        datos = {"sello": sello(self.archivo.parent), "raiz": str(self.raiz), "desde": time.time(), "req": self.req,
                 "pide_cambiarla": self.pide_cambiarla}
        try:
            self.archivo.parent.mkdir(exist_ok=True)
            self.archivo.write_text(json.dumps(datos, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass

    def cargar(self) -> None:
        """«continúa» tras reabrir Aura sigue con la foto de la tarea."""
        if self.req is not None:
            return
        try:
            datos = json.loads(self.archivo.read_text(encoding="utf-8"))
            if datos["sello"] == sello(self.archivo.parent) and isinstance(datos["req"], dict):
                self.req = {str(k): str(v) for k, v in datos["req"].items()}
                self.pide_cambiarla = bool(datos.get("pide_cambiarla"))
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
            pass

    def requisitos(self) -> list[vp.Requisito]:
        """Lo que pedía al empezar (vacío si la orden pedía tocar versiones: ahí lo nuevo manda)."""
        if not self.req or self.pide_cambiarla:
            return []
        return [r for n, e in self.req.items() if (r := vp.requisito(n, e))]

    def aflojada(self, nombre: str, texto_nuevo: str) -> str:
        """«antes → ahora» si `texto_nuevo` (contenido nuevo de ese archivo) afloja lo que había al empezar."""
        if not self.req or self.pide_cambiarla or nombre not in self.req:
            return ""
        return vp.aflojada(nombre, self.req[nombre], texto_nuevo)

    def aflojadas_ahora(self) -> list[str]:
        """Lo que ya está aflojado en disco (lo vea el cierre o verificar, lo haya hecho un comando o una edición)."""
        salida = []
        for n in self.req or {}:
            if (r := self.aflojada(n, vp._leer(self.raiz / n))):
                salida.append(f"{n}: {r}")
        return salida


def mensaje_bloqueo(nombre: str, cambio: str, receta: str) -> str:
    return (f"BLOQUEADO: {nombre} afloja el Python que pide el proyecto ({cambio}) y la orden no lo pidió: eso esconde un fallo "
            f"del ENTORNO, no lo arregla. {receta} Si crees que ya no hace falta esa restricción, dilo en el resumen y la "
            f"orden decidirá; si aun así lo quieres, repite el mismo cambio y se hará (queda anotado como pendiente).")


def de_disco(raiz: Path) -> Base:
    """La foto guardada en .agente (vacía si no hay o es de otra carpeta)."""
    b = Base(raiz, raiz / ".agente")
    b.cargar()
    return b
