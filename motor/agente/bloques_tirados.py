"""Pantallas que salen sin su contenido porque está escrito en un bloque de Jinja que nunca se pinta (lo apunta sondas/bloques_pintados.py).

m4325 (r13): base.html tenía {% block content %} solo en la rama sin sesión; con la sesión abierta pintaba {% block page_content %} y las hijas
rellenaban content: solo el menú. recorrido_web._pagina_vacia no lo veía (el menú tiene enlaces). Dos casos: el bloque no existe en ningún
antepasado (seguro) o existe solo en la otra rama de un «if» de sesión: la rama que se pintó con alguien dentro no lo tiene y en todo el
recorrido no se pintó ni una vez."""
import json
import re

PUBLICA = re.compile(r"(?i)log[io]n|signin|sign_?up|regist|forgot|reset|recuper|entrar|acceso")  # solo para quien no ha entrado
HABITUAL = re.compile(r"(?i)^(?:page_)?(?:content|contenido|body|main|cuerpo)(?:_block)?$")


def bloques_tirados(registro: str) -> list[dict]:
    """De la salida del servidor: [{hoja, tipo, plantilla, bloque, padre, en_blanco, sitio, hay, marco}]."""
    hijas, pintados, dentro = [], set(), set()  # dentro: lo pintado con alguien que había entrado
    for tipo, linea in re.findall(r"^WEB_(HIJA|PINTADO) (\{.*\})\s*$", registro, re.MULTILINE):
        try:
            d = json.loads(linea)
        except ValueError:
            continue
        if tipo == "HIJA":
            hijas.append(d)
        else:
            pintados.add((d["hoja"], d["bloque"]))
            if d.get("sesion"):
                dentro.add((d["hoja"], d["bloque"]))
    usados = [b for h in hijas for b in h["cuerpos"] if (h["hoja"], b) in pintados]  # donde escriben las pantallas que sí salen
    tirados = []
    for h in hijas:
        hoja = h["hoja"]
        sin_cuerpo = not any((hoja, b) in pintados for b in h["cuerpos"])
        visibles = h.get("visibles", h["cuerpos"])  # lo que se lee: también un h1 o un párrafo sueltos (m4325)
        sin_texto = not any((hoja, b) in pintados for b in visibles)
        for plantilla, bloque, padre, cuerpo, hay, marco in h["huerfanos"]:
            tirados.append({"hoja": hoja, "tipo": "no_existe", "plantilla": plantilla, "bloque": bloque, "padre": padre,
                            "en_blanco": (cuerpo and sin_cuerpo) or (bloque in visibles and sin_texto), "sitio": "", "hay": hay,
                            "marco": marco})
        if not sin_cuerpo or PUBLICA.search(hoja.rsplit("/", 1)[-1]):
            continue
        for bloque, (padre, otros, marco) in h["otra_rama"].items():
            if bloque not in h["cuerpos"] and not sin_texto:  # solo texto, y la pantalla ya enseña algo suyo
                continue
            sitios = [o for o in otros if (hoja, o) in dentro]
            if sitios:
                sitio = max(sitios, key=lambda o: (usados.count(o), bool(HABITUAL.match(o))))
                if usados.count(sitio) or HABITUAL.match(sitio):  # si no, no se sabe cuál es el hueco de la pantalla
                    tirados.append({"hoja": hoja, "tipo": "otra_rama", "plantilla": hoja, "bloque": bloque, "padre": padre,
                                    "en_blanco": True, "sitio": sitio, "hay": [], "marco": marco})
                    break
    return tirados


def _b(nombre: str) -> str:
    return "{% block " + nombre + " %}"


def avisar(tirados: list[dict], inf, rel: str) -> None:
    """Un mensaje por causa, con las pantallas que la sufren: error si salen sin contenido, aviso si pierden un trozo.
    Las entradas {"aviso": texto} son avisos sueltos de recorrido_web: se escriben tal cual (verificacion.py solo le pasa esta lista)."""
    inf.avisos.extend(f"{rel}: {t['aviso']}" for t in tirados if "aviso" in t)
    causas: dict = {}
    for t in (t for t in tirados if "aviso" not in t):
        causas.setdefault((t["en_blanco"], t["tipo"], t["bloque"], t["padre"], t["sitio"], t["marco"]), []).append(t)
    for (en_blanco, tipo, bloque, padre, sitio, marco), grupo in sorted(causas.items(), key=lambda c: (not c[0][0], -len(c[1])))[:4]:
        hojas = sorted({t["plantilla"] for t in grupo})
        cuales = ", ".join(hojas[:4]) + (f" y {len(hojas) - 4} más" if len(hojas) > 4 else "")
        if tipo == "otra_rama":
            # con su propio menú dentro, meterlo en el hueco del marco lo pintaría dos veces
            arreglo = (f"lo escrito trae su propio menú: en la rama con sesión pon {{% if self.{bloque}()|trim %}}{{{{ self.{bloque}() }}}}"
                       f"{{% else %}}, después el menú y {_b(sitio)} como están, y cierra con {{% endif %}}" if marco else
                       f"entre {_b(sitio)} y su {{% endblock %}} pon {{{{ self.{bloque}() }}}}")
            inf.errores.append(
                f"{rel}: con la sesión abierta {cuales} {'salen' if len(hojas) > 1 else 'sale'} SIN SU CONTENIDO (solo el menú): lo escrito en "
                f"{_b(bloque)} no se pinta, porque {padre} solo tiene ese bloque en la otra rama de su «if»; en la rama con sesión pinta "
                f"{_b(sitio)}, que queda vacío, y Jinja no avisa. Arreglo en {padre}: {arreglo}")
            continue
        hay = ", ".join(_b(n) for n in grupo[0]["hay"][:8]) or "ninguno"
        texto = (f"{rel}: lo que {cuales} {'escriben' if len(hojas) > 1 else 'escribe'} en {_b(bloque)} no sale nunca: ni {padre} ni sus "
                 f"antepasados tienen ese bloque, y Jinja lo tira sin avisar (bloques que sí hay: {hay}). ")
        if en_blanco:
            inf.errores.append(texto + "La pantalla sale sin su contenido: cambia el nombre del bloque por el que la base pinta" +
                               (" (y quita de él su propio menú, o saldrá dos veces)" if marco else ""))
        else:
            inf.avisos.append(texto + f"Muévelo a uno de esos o añade {_b(bloque)}{{% endblock %}} en {padre}")
