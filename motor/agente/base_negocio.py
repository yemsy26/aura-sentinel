"""Base probada de negocio: se copia en una carpeta sin código cuando el encargo es un sistema de ventas.

El modelo local escribía cada sistema de negocio desde cero, y los fallos graves (cobro, permisos, existencias) volvían en
cada mandato. Con la base solo escribe lo propio del encargo; BASE.md es el mapa que se le da.
"""
import re
import shutil
import unicodedata
from pathlib import Path

from .autoria import es_ejecutable
from .proyecto import ignorado

ORIGEN = Path(__file__).resolve().parent / "bases" / "negocio"

TIPOS = (".py", ".sql", ".html", ".css", ".js", ".txt", ".md", ".bat")

VENTA = re.compile(r"\b(ventas?|vend[a-z]*|cobr[a-z]*|factur[a-z]*)\b")


def _patrones(*grupos: str) -> list[re.Pattern]:
    return [re.compile(rf"\b(?:{g})\b") for g in grupos]


# Además de vender: dos señales, y al menos una de llevar el día a día. Una página que enseña los productos de una tienda
# o una calculadora de ventas no son un negocio entero.
OPERACION = _patrones(
    r"cajas?|arqueo",
    r"inventarios?|stock|existencias?|almacen(?:es)?|repuestos?|insumos?|ingredientes?",
    r"emplead[oa]s?|vendedor(?:es|as?)?|cajer[oa]s?|personal|encargad[oa]s?",
)
SENALES = OPERACION + _patrones(
    r"productos?|articulos?|mercaderias?|mercancias?",
    r"sucursal(?:es)?|tiendas?|local(?:es)?|negocios?",
    r"pedidos?|encargos?|ordenes de (?:trabajo|compra|servicio)",
)
PIDE_UN_SISTEMA = re.compile(r"\b(sistema|programa|aplicacion|app|web|pagina|software|hazme|haz|crea[a-z]*|construye)\b")
OTRA_TECNICA = re.compile(
    r"(?<![a-z])(react|angular|vue|svelte|next\.?js|node|express|typescript|java|spring|kotlin|android|ios|apk|flutter|"
    r"dart|c#|\.net|asp\.net|php|laravel|django|fastapi|tauri|electron|rust|golang|ruby|rails|swift|unity|escritorio|"
    r"tkinter|mysql|postgres[a-z]*|mongo[a-z]*|sql server|firebase|supabase)(?![a-z])")

MENSAJE = ("\n\n[BASE COPIADA] La carpeta no tenía código, así que Aura puso en ella un sistema de negocio ya probado. "
           "Empieza por leer el mapa que sigue; no vuelvas a escribir lo que ya está: ajusta y añade lo que pide el "
           "encargo.\n\n")


def _llano(texto: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", texto.lower()) if not unicodedata.combining(c))


def pide_negocio(texto: str) -> bool:
    """¿Es un encargo de construir un sistema de ventas, sin pedir otra técnica?"""
    llano = _llano(texto).strip()
    return (not llano.endswith("?") and bool(VENTA.search(llano)) and bool(PIDE_UN_SISTEMA.search(llano))
            and any(s.search(llano) for s in OPERACION) and sum(bool(s.search(llano)) for s in SENALES) >= 2
            and not OTRA_TECNICA.search(llano))


def sin_codigo(raiz: Path) -> bool:
    """Un README, unas fotos o una hoja de datos no cuentan: código es lo que se ejecuta o decide qué se instala."""
    return not any(es_ejecutable(p) and not ignorado(p, raiz) and p.is_file() for p in raiz.rglob("*"))


def corresponde(texto: str, raiz: Path) -> bool:
    return pide_negocio(texto) and sin_codigo(raiz)


def archivos_base() -> list[Path]:
    """Los de la base, por tipo: nunca los datos ni la clave que deja quien la haya arrancado en su carpeta."""
    return sorted(p for p in ORIGEN.rglob("*") if p.suffix.lower() in TIPOS and p.name != "clave_secreta.txt"
                  and "__pycache__" not in p.parts and p.is_file())


def copiar(raiz: Path) -> list[Path]:
    """Copia la base sin pisar nada de lo que ya había. Devuelve los archivos creados."""
    creados = []
    for origen in archivos_base():
        destino = raiz / origen.relative_to(ORIGEN)
        # Un enlace plantado en la carpeta no saca la escritura fuera del proyecto.
        if destino.exists() or destino.is_symlink() or not destino.resolve().is_relative_to(raiz.resolve()):
            continue
        destino.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(origen, destino)
        creados.append(destino)
    return creados


def mensaje() -> str:
    return MENSAJE + (ORIGEN / "BASE.md").read_text(encoding="utf-8")
