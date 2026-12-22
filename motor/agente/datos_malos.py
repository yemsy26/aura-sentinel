"""Lo que pasa cuando una persona rellena mal (o a medias) un formulario que con datos buenos funciona (m4313).

El recorrido enviaba cada formulario una sola vez y bien rellenado: el pedido sin ningún producto, la cantidad con letras y el
cierre de caja que por fin cuadra acababan en error 500 y `verificar` decía que todo estaba bien (panadería, m4312).

Se repite cada formulario que funcionó, cambiando solo lo que se puede cambiar desde la pantalla: lo `required` va siempre
relleno, los campos ocultos no se tocan, los desplegables solo se dejan sin elegir si ofrecen esa opción y las letras van donde
el navegador deja escribirlas. Un aviso o un 400 es una buena respuesta; lo que se apunta es el error del servidor. Al final, y
solo como aviso (`forzado`), se envía sin elegir lo que sí es obligatorio: la pantalla lo impide, pero el servidor no debe caerse.
"""
from __future__ import annotations

import re
import time
import unicodedata

VACIABLES = {"text", "number", "date", "textarea", "tel", "search", "email", "url", "time", "month", "week", "datetime-local"}
NO_CUADRA = re.compile(r"(?i)\bcuadr|descuadr|no coincide|diferencia")
CAMPO_CONTADO = re.compile(r"(?i)contad|cuadre|real|fisic|arqueo|total")
ESPERADO = re.compile(r"(?i)(?:esperad[oa]s?|deber[ií]a (?:ser|haber)|calculad[oa]s?|seg[uú]n (?:el )?sistema)\D{0,20}(\d+(?:[.,]\d+)?)")
PIDE_ELEGIR = re.compile(r"(?i)\b(?:selecciona|seleccione|elige|elija|escoge|escoja)\s+(?:un|una|el|la|tu|su)\s+([^\W\d_]{4,})")
BLOQUEADA = re.compile(r"database is locked|database table is locked")
MAX_ERRORES = 6


def _llano(texto: str) -> str:
    return unicodedata.normalize("NFD", texto.lower()).encode("ascii", "ignore").decode()


def _numero(texto: str) -> float | None:
    try:
        return float(texto.replace(",", "."))
    except ValueError:
        return None


def _cambiar(datos: list, valores: dict[str, str]) -> list:
    return [(k, valores.get(k, v)) for k, v in datos]


def _sin_elegir(form: dict, obligatorios: bool) -> dict[str, str]:
    """{desplegable: ""} de los que tienen una opción vacía («-- Selecciona --») que se puede dejar puesta."""
    return {c["name"]: "" for c in form["campos"] if c["tipo"] == "select" and c.get("name") and "disabled" not in c and ("required" in c) == obligatorios
            and any(not o["desactivada"] and not (o["texto"] if o["valor"] is None else o["valor"]).strip() for o in c["opciones"])}


def _variantes(form: dict, datos: list, es_numero) -> list[tuple[str, list]]:
    """[(cómo se rellenó, datos)] distintas de los datos buenos."""
    campos = {c["name"]: c for c in form["campos"] if c.get("name") and "disabled" not in c and "readonly" not in c}
    opcionales = [n for n, c in campos.items() if c["tipo"] in VACIABLES and "required" not in c]
    halladas = []
    if opcionales:
        nombres = ", ".join(opcionales[:4]) + (" …" if len(opcionales) > 4 else "")
        halladas.append(("rellenando solo lo obligatorio y dejando lo demás como sale en la pantalla",
                         _cambiar(datos, {n: campos[n].get("value") or "" for n in opcionales})))
        halladas.append((f"dejando vacío lo que no es obligatorio ({nombres})", _cambiar(datos, {n: "" for n in opcionales})))
    if vacios := _sin_elegir(form, obligatorios=False):
        halladas.append((f"sin elegir nada en {', '.join(list(vacios)[:4])}", _cambiar(datos, vacios)))
    letras = [n for n, c in campos.items() if c["tipo"] == "text" and "pattern" not in c and es_numero(n)]
    if letras:
        halladas.append((f"con letras en {', '.join(letras[:4])}", _cambiar(datos, {n: "abc" for n in letras})))
    distintas = []
    for como, nuevos in halladas:
        if nuevos != datos and all(nuevos != d for _, d in distintas):
            distintas.append((como, nuevos))
    return distintas


def _cuadrados(form: dict, datos: list, respuesta: str) -> list[tuple[str, list]]:
    """El mismo cierre con la cifra que la propia web dice que esperaba (o la suma de las demás)."""
    numericos = [c["name"] for c in form["campos"] if c.get("name") and c["tipo"] in ("number", "text")
                 and _numero(dict(datos).get(c["name"]) or "x") is not None]
    contados = [n for n in numericos if CAMPO_CONTADO.search(n)][-1:]
    if not contados or len(numericos) < 2:
        return []
    cifras = [m.replace(",", ".") for m in ESPERADO.findall(respuesta)[:2]]
    cifras.append(f"{sum(_numero(dict(datos)[n]) for n in numericos if n not in contados):.2f}")
    return [(f"con el total que cuadra ({contados[0]}={c})", _cambiar(datos, {contados[0]: c})) for c in dict.fromkeys(cifras)]


def _falta_elegir(antes: str, despues: str, visible) -> str:
    """Lo que la web pide elegir tras guardar («Selecciona una panadería») y el formulario no ofrece; vacío si no pasa."""
    formularios = _llano(" ".join(re.findall(r"(?is)<form\b.*?</form>", antes)))
    ya_estaba = _llano(visible(antes))
    for m in PIDE_ELEGIR.finditer(visible(despues)):
        if formularios and _llano(m.group(0)) not in ya_estaba and _llano(m.group(1))[:5] not in formularios:
            return m.group(0)
    return ""


def probar(r, rellenar, clave_de, es_numero, traza_de, visible, limite: float) -> tuple[list[dict], list[dict]]:
    """(errores, imposibles) de repetir con datos flojos los formularios de `r.hechos` [(ruta, clave, datos, respuesta)].

    `r` es el recorrido, con la sesión del jefe abierta. Las ayudas llegan como argumentos: este módulo no importa el suyo."""
    errores, imposibles = [], []
    vistas = {e["traza"] for e in r.errores if e["traza"]}

    def abrir(ruta: str, clave: tuple) -> tuple[dict, str, str] | None:
        estado, final, texto = r.pedir(ruta)
        if estado != 200:
            return None
        for form in r._leer(texto).formularios:
            accion = r.dentro(form["accion"] or final, final)
            if accion and clave_de(form, accion) == clave:
                return form, accion, texto
        return None

    def bloqueada(sin: tuple) -> bool:
        """Tras el fallo, otro formulario que antes guardaba: ¿sigue pudiendo guardar?"""
        probados = 0
        for ruta, clave, _, respuesta in r.hechos:
            if clave == sin or NO_CUADRA.search(respuesta):
                continue
            if probados == 3:  # uno solo no basta: puede rechazar los datos sin llegar a escribir
                break
            abierto = abrir(ruta, clave)
            datos = abierto and rellenar(abierto[0], r.hoy)
            if not datos:
                continue
            _, _, texto = r.pedir(abierto[1], datos, "post")
            if BLOQUEADA.search(r.salida + texto):
                return True
            probados += 1
        return False

    def enviar(ruta: str, clave: tuple, accion: str, como: str, datos: list, forzado: bool = False) -> str | None:
        """La respuesta, o None si hay que dejarlo (la base quedó bloqueada: lo que falle después ya no es culpa del formulario)."""
        estado, _, texto = r.pedir(accion, datos, "post")
        traza = traza_de(r.salida) or traza_de(texto)
        if not (estado >= 500 or estado == 0 or traza):
            return texto
        if BLOQUEADA.search(traza):
            return None
        if traza in vistas and traza:
            return ""
        vistas.add(traza)
        enviado = ", ".join(f"{k}={v}" for k, v in datos[:8] if not re.search(r"(?i)csrf|token", k))
        bloquea = bloqueada(clave)
        errores.append({"que": f"enviar el formulario de {ruta} (POST {accion}) {como}", "estado": estado, "traza": traza,
                        "datos": enviado, "bloquea": bloquea, "forzado": forzado})
        return None if bloquea else ""

    al_final = []  # el cierre que cuadra puede dejar la base bloqueada: va después de todo lo demás
    for ruta, clave, _, respuesta in r.hechos:
        if time.time() >= limite or len(errores) >= MAX_ERRORES:
            break
        abierto = abrir(ruta, clave)
        if not abierto or any(c["tipo"] == "password" for c in abierto[0]["campos"]):
            continue
        pide = _falta_elegir(abierto[2], respuesta, visible)
        if pide and all(x["pide"] != pide for x in imposibles):
            imposibles.append({"ruta": ruta, "pide": pide})
        datos = rellenar(abierto[0], r.hoy)
        if not datos:
            continue
        if NO_CUADRA.search(visible(respuesta)) and not NO_CUADRA.search(visible(abierto[2])):
            al_final.append((ruta, clave, visible(respuesta)))
        for i in range(len(_variantes(abierto[0], datos, es_numero))):
            if i:  # otra vez la página: un token de un solo uso, o un cliente que ya no está en la lista
                abierto = abrir(ruta, clave)
                datos = abierto and rellenar(abierto[0], r.hoy)
                if not datos:
                    break
            variantes = _variantes(abierto[0], datos, es_numero)
            if i < len(variantes) and enviar(ruta, clave, abierto[1], *variantes[i]) is None:
                return errores, imposibles
    for ruta, clave, respuesta in al_final:
        for i in range(3):
            abierto = abrir(ruta, clave) if time.time() < limite else None
            datos = abierto and rellenar(abierto[0], r.hoy)
            intentos = _cuadrados(abierto[0], datos, respuesta) if datos else []
            if i >= len(intentos):
                break
            texto = enviar(ruta, clave, abierto[1], *intentos[i])
            if texto is None:
                return errores, imposibles
            if not NO_CUADRA.search(visible(texto)):
                break
    for ruta, clave, _, _ in r.hechos:
        if time.time() >= limite or sum(e["forzado"] for e in errores) == 2:
            break
        abierto = abrir(ruta, clave)
        vacios = _sin_elegir(abierto[0], obligatorios=True) if abierto else {}
        datos = vacios and rellenar(abierto[0], r.hoy)
        if datos and enviar(ruta, clave, abierto[1], f"sin elegir nada en {', '.join(list(vacios)[:4])}", _cambiar(datos, vacios), forzado=True) is None:
            break
    return errores, imposibles
