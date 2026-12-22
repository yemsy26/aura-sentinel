"""Lo que el servidor da bien y la pantalla enseña mal: la letra del color de su fondo y el importe sin redondear (m4318).

La panadería hecha de cero tenía un botón «Abrir caja ahora» marrón sobre marrón (`.aviso-caja a` le ganaba a `.btn-primario`)
y el panel enseñaba el total del día como salía de sumar decimales: 7.199999999999999.
"""
from __future__ import annotations

import ast
import re
import time
from pathlib import Path

from .proyecto import archivos, relativa

JS_MAL_PINTADO = r"""() => {
  const rgba = (c) => { const m = (c || '').match(/^rgba?\(([^)]+)\)$/); if (!m) return null;
    const v = m[1].split(/[ ,\/]+/).filter(Boolean).map(Number); return v.length < 3 || v.some(isNaN) ? null : [v[0], v[1], v[2], v[3] ?? 1]; };
  const luz = (c) => { const [r, g, b] = c.map((v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; }); return 0.2126 * r + 0.7152 * g + 0.0722 * b; };
  const detras = (el) => { for (let e = el; e; e = e.parentElement) {  // null: no se puede saber
    const s = getComputedStyle(e), f = rgba(s.backgroundColor);
    if (!f || s.backgroundImage !== 'none' || s.filter !== 'none' || s.mixBlendMode !== 'normal' || +s.opacity < 0.9) return null;
    if (f[3] > 0.98) return f;
    if (f[3] > 0.02 || ['absolute', 'fixed', 'sticky'].includes(s.position)) return null;
  } return [255, 255, 255, 1]; };
  const iguales = [], crudos = [];
  for (const el of document.body ? document.body.querySelectorAll('*') : []) {
    if (['SCRIPT', 'STYLE', 'NOSCRIPT', 'OPTION', 'CODE', 'PRE', 'TEXTAREA'].includes(el.tagName) || el.closest('svg, pre, code, [aria-hidden=true]')) continue;
    const texto = [...el.childNodes].filter((n) => n.nodeType === 3).map((n) => n.textContent).join(' ').replace(/\s+/g, ' ').trim();
    const caja = el.getBoundingClientRect(), s = getComputedStyle(el);
    if (texto.length < 2 || caja.width < 10 || caja.height < 10 || caja.right < 0 || s.visibility !== 'visible') continue;
    const n = texto.match(/(?<![\w.])\d+[.,]\d{9,}(?!\w)/);
    if (n) crudos.push([n[0], (el.parentElement ? el.parentElement.innerText : texto).replace(/\s+/g, ' ').trim().slice(0, 60)]);
    const letra = rgba(s.webkitTextFillColor || s.color);
    if (!/\p{L}{2}/u.test(texto) || !letra || letra[3] < 0.5 || s.textShadow !== 'none' || el.matches(':hover, :disabled') || parseFloat(s.fontSize) < 9) continue;
    const f = detras(el);
    if (!f) continue;
    const a = luz(letra.slice(0, 3)), b = luz(f.slice(0, 3));
    if ((Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05) < 1.1 && Math.hypot(letra[0] - f[0], letra[1] - f[1], letra[2] - f[2]) < 24)
      iguales.push([texto.slice(0, 40), el.closest('a, button') ? (el.closest('button') ? 'el botón' : 'el enlace') : 'el texto', el.closest('a, button') ? (el.closest('a, button').className || '') + '' : el.className + '']);
  }
  return [iguales.slice(0, 5), crudos.slice(0, 5)];
}"""

DINERO = re.compile(r"total|importe|precio|monto|subtotal|coste|costo|ganancia|amount|price|efectivo|tarjeta", re.IGNORECASE)
SUMA = re.compile(r"\bsum\(((?:[^()]|\([^()]*\))*)\)", re.IGNORECASE)
ALIAS = re.compile(r"\bsum\(((?:[^()]|\([^()]*\))*)\)(?:\s*,\s*0(?:\.0)?\s*\))?\s+as\s+(\w+)", re.IGNORECASE)
REDONDEA = re.compile(r"\bround\s*\(|\bquantize\b|\bformat\b|:\.2f|\bcast\s*\(|\bNumeric\b|\bDecimal\b|\bcent(?:avo|imo|s\b)", re.IGNORECASE)
MAXIMO = 4
MAX_SEGUNDOS, MAX_PAGINAS = 25, 25


def ver(pag, que: str, r: dict) -> None:
    """Apunta en r["mal_pintado"] lo que la página abierta enseña mal, una vez por texto."""
    try:
        iguales, crudos = pag.evaluate(JS_MAL_PINTADO)
    except Exception:  # cargando otra página
        return
    vistos = r.setdefault("mal_pintado", {"iguales": {}, "crudos": {}})
    for texto, cosa, clase in iguales:
        vistos["iguales"].setdefault((texto, cosa), (que, clase))
    for numero, cerca in crudos:
        vistos["crudos"].setdefault(re.sub(r"\d+", "", cerca), (que, numero, cerca))


def abrir_paginas(sesiones: list, abrir_navegador, limite: float) -> dict:
    """Una web sin JavaScript se recorre sin navegador, y ahí el botón invisible no se ve: se abren (solo se abren) las páginas a las
    que llegó cada cuenta, con su misma sesión."""
    from playwright.sync_api import sync_playwright

    r: dict = {}
    vistas: set[tuple] = set()
    with sync_playwright() as p:
        nav = abrir_navegador(p)
        if nav is None:
            return {}
        try:
            for i, s in enumerate(sesiones):
                galletas = [{"name": c.name, "value": c.value, "url": s.base} for m in s.abridor.handlers
                            for c in getattr(m, "cookiejar", ()) if c.value]
                contexto = nav.new_context(accept_downloads=False, viewport={"width": 1280, "height": 900})
                contexto.add_cookies(galletas)
                pag = contexto.new_page()
                pag.on("dialog", lambda d: d.dismiss())
                for ruta in getattr(s, "orden", [])[:MAX_PAGINAS]:
                    if time.time() >= limite:
                        return r.get("mal_pintado") or {}
                    try:
                        resp = pag.goto(s.base.rstrip("/") + ruta, wait_until="load", timeout=6000)
                        pag.wait_for_timeout(150)  # lo que el JavaScript pinta al cargar
                    except Exception:  # una descarga, o una página que no acaba de cargar
                        continue
                    destino = pag.url.split("?")[0]
                    if resp is None or resp.status >= 400 or (destino, i) in vistas:
                        continue
                    vistas.add((destino, i))
                    ver(pag, f"abrir {ruta}" + (f" como {s.usuario}" if s.usuario else ""), r)
                contexto.close()
        finally:
            nav.close()
    return r.get("mal_pintado") or {}


def _variable_sin_definir(raiz: Path, clase: str, cosa: str) -> str:
    """«--terracota», si la regla que pinta ese elemento usa var(--terracota) y nadie la define: el navegador ignora la regla entera."""
    textos = []
    for p in archivos(raiz, ".css", ".html", ".htm", ".jinja", ".jinja2", ".j2", ".js"):
        try:
            textos.append(re.sub(r"/\*.*?\*/", "", p.read_text("utf-8", errors="replace"), flags=re.DOTALL))
        except OSError:
            continue
    todo = "\n".join(textos)
    suyos = [rf"\.{re.escape(c)}(?![\w-])" for c in clase.split()] or [r"(?<![\w.#-])" + ("button" if "bot" in cosa else "a") + r"(?![\w-])"]
    for regla in re.finditer(r"([^{}]*)\{([^{}]*)\}", todo):
        if not any(re.search(s, regla.group(1)) for s in suyos):
            continue
        for v in re.findall(r"(?:^|[;\s])(?:color|background(?:-color)?)\s*:[^;]*var\(\s*(--[\w-]+)\s*\)", regla.group(2)):
            if not re.search(rf"{re.escape(v)}['\"]?\s*[:,]", todo):
                return v
    return ""


def contar(rel: str, vistos: dict | None, inf, raiz: Path | None = None) -> None:
    vistos = vistos or {}
    for (texto, cosa), (que, clase) in list((vistos.get("iguales") or {}).items())[:MAXIMO]:
        inf.errores.append(f"{rel}: {cosa} «{texto}»" + (f" ({'.'.join(['', *clase.split()])})" if clase.strip() else "") + f" no se lee: la letra es del mismo color que su fondo (al {que}). "
                          + (f"Su color sale de var({falta}) y {falta} no está definida en ninguna parte, así que el navegador no lo pone: defínela en :root o usa una que exista."
                             if raiz is not None and (falta := _variable_sin_definir(raiz, clase, cosa)) else
                             "Otra regla del CSS le cambia el color: dale una que contraste, más específica que la que lo pisa."))
    crudos = list((vistos.get("crudos") or {}).values())
    if crudos:
        lista = "; ".join(f"{numero} en «{cerca}» (al {que})" for que, numero, cerca in crudos[:MAXIMO])
        inf.errores.append(f"{rel}: la pantalla enseña cifras sin redondear: {lista}. Sumar decimales deja esa cola: redondea a 2 al mostrarlas "
                           "(en Jinja, {{ \"%.2f\"|format(total) }}) en todas las pantallas, también en las que las pinta el JavaScript.")


def importe_sin_redondear(raiz: Path, arboles: dict[Path, ast.AST], pantallas: dict[Path, str], inf) -> None:
    """{{ total_ventas|default(0) }} con total_ventas = SUM(total): un día enseñará 7.199999999999999."""
    if any(re.search(r"\b(?:Numeric|DECIMAL)\s*\(", ast.unparse(a)) for a in arboles.values()):
        return  # la base ya los da con dos decimales
    sitios: list[str] = []
    for a in arboles.values():
        for f in ast.walk(a):
            if not isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef)) or not f.decorator_list:
                continue
            paginas = {x.value.lower() for x in ast.walk(f) if isinstance(x, ast.Constant) and isinstance(x.value, str) and x.value.lower().endswith((".html", ".jinja", ".j2"))}
            if not paginas:
                continue
            sueltos, columnas = set(), set()
            for n in ast.walk(f):
                if isinstance(n, ast.Assign) and not REDONDEA.search(v := ast.unparse(n.value)) and any(DINERO.search(m) for m in SUMA.findall(v)) and "fetchall" not in v:
                    sueltos |= {t.id for t in n.targets if isinstance(t, ast.Name)}
                if isinstance(n, ast.Constant) and isinstance(n.value, str) and not REDONDEA.search(n.value):
                    columnas |= {m[1] for m in ALIAS.findall(n.value) if DINERO.search(m[0])}
            for q, t in pantallas.items():
                if not any(q.as_posix().lower().endswith("/" + x) for x in paginas):
                    continue
                for m in re.finditer(r"\{\{\s*(?:(\w+)|\w+[.\[]['\"]?(\w+)['\"]?\]?)\s*(?:\|\s*default\([^)]*\)\s*|\bor 0\s*)?\}\}", t):
                    if (m.group(1) in sueltos or m.group(2) in columnas) and (sitio := f"{relativa(q, raiz)}:{t.count(chr(10), 0, m.start()) + 1} {m.group(0)}") not in sitios:
                        sitios.append(sitio)
    if sitios:
        inf.avisos.append(f"Importes que salen de sumar decimales y se enseñan sin redondear: {'; '.join(sitios[:MAXIMO])}" + (f" y {len(sitios) - MAXIMO} más" if len(sitios) > MAXIMO else "")
                          + ". Un día saldrá 7.199999999999999 en pantalla. Ponles dos decimales: {{ \"%.2f\"|format(total) }}.")
