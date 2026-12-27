"""Lo que el modelo pide: sacar las llamadas a herramientas de su texto y corregir los tipos de sus argumentos."""
import ast
import json
import re
import uuid

from .esquemas import ESQUEMA_MAPA, ESQUEMA_PLAN_PARTES, ESQUEMA_RECORDAR, ESQUEMAS, esquemas_mcp

TIPOS: dict[str, dict] = {}


def registrar(esquemas: list) -> None:
    """Las herramientas que existen: solo esas valen como llamada escrita en texto, y de ahí salen sus tipos."""
    TIPOS.update({e["function"]["name"]: {k: v.get("type") for k, v in e["function"]["parameters"]["properties"].items()}
                  for e in esquemas})


registrar([*ESQUEMAS, ESQUEMA_MAPA, ESQUEMA_PLAN_PARTES, ESQUEMA_RECORDAR, *esquemas_mcp([])])


def argumentos(crudo: str | None) -> dict:
    """Los argumentos de una llamada, como objeto. Hay modelos y servidores que mandan [] o null (sin argumentos), el
    objeto codificado dos veces o saltos de línea sin escapar. ValueError si no hay objeto: el modelo lo lee y repite
    la llamada (antes, una lista o un número tiraban la tarea entera)."""
    obj = json.loads(crudo or "{}", strict=False)
    if isinstance(obj, str) and obj.lstrip()[:1] in ("{", ""):
        obj = json.loads(obj, strict=False) if obj.strip() else {}
    if obj is None or obj == []:
        return {}
    if not isinstance(obj, dict):
        raise ValueError('tienen que ser un objeto {"parametro": valor}')  # noqa: TRY004 (ValueError: lo capturan)
    return obj


def coaccionar(nombre: str, args: dict) -> dict:
    """Los modelos pequeños mandan '3' en vez de 3 o 'true' en vez de true."""
    for k, tipo in TIPOS.get(nombre, {}).items():
        v = args.get(k)
        if isinstance(v, str):
            if tipo == "integer" and re.fullmatch(r"-?\d+", v.strip()):
                args[k] = int(v)
            elif tipo == "boolean":
                args[k] = v.strip().lower() in ("true", "1", "si", "sí", "yes")
            elif tipo == "array":
                try:
                    args[k] = json.loads(v)
                except ValueError:
                    args[k] = [l for l in v.splitlines() if l.strip()]
            elif tipo == "object":
                try:
                    args[k] = json.loads(v) if v.strip() else {}
                except ValueError:
                    pass  # la herramienta contesta que debe ser un objeto JSON
    if "__" in nombre:  # externa («servidor__herramienta»): qué sobra lo decide su servidor, su esquema llega recortado
        return args
    return {k: v for k, v in args.items() if k in TIPOS.get(nombre, args)}


def _llamada(nombre, args) -> dict | None:
    """Llamada válida solo si la herramienta existe (en texto libre, un JSON cualquiera no debe ejecutarse)."""
    if isinstance(args, str):
        try:
            args = json.loads(args, strict=False) if args.strip() else {}
        except ValueError:
            return None
    if nombre not in TIPOS or not isinstance(args, dict):
        return None
    return {"name": nombre, "arguments": json.dumps(args, ensure_ascii=False)}


def _de_json(obj) -> list:
    """{"name", "arguments"|"parameters"|"args"|"input"}, {"function": {...}} o una lista de ellos."""
    if isinstance(obj, list):
        return [c for o in obj for c in _de_json(o)]
    if not isinstance(obj, dict):
        return []
    f = obj["function"] if isinstance(obj.get("function"), dict) else obj
    args = next((f[k] for k in ("arguments", "parameters", "args", "input") if k in f), {})
    c = _llamada(f.get("name") or obj.get("tool"), args)
    return [c] if c else []


def _jsons(texto: str) -> list:
    """Los objetos o listas JSON seguidos que empiezan el texto (separados por espacios, comas o ';')."""
    dec, out, i = json.JSONDecoder(strict=False), [], 0  # el contenido de un archivo llega con saltos sin escapar
    while (m := re.compile(r"[\s,;]*([\[{])").match(texto, i)):
        try:
            obj, i = dec.raw_decode(texto, m.start(1))
        except ValueError:
            break
        out += _de_json(obj)
    return out


def _de_python(codigo: str) -> list:
    """```tool_code de Gemma: escribir(ruta="a.py", contenido="...") o print(default_api.escribir(...)), solo eso."""
    try:
        sentencias = ast.parse(codigo).body
    except SyntaxError:
        return []
    out = []
    for s in sentencias:
        llamada = s.value if isinstance(s, ast.Expr) else None
        if isinstance(llamada, ast.Call) and getattr(llamada.func, "id", "") == "print" and llamada.args:
            llamada = llamada.args[0]
        if not isinstance(llamada, ast.Call):
            return []
        nombre = getattr(llamada.func, "attr", None) or getattr(llamada.func, "id", "")
        try:
            args = {k.arg: ast.literal_eval(k.value) for k in llamada.keywords}
        except ValueError:
            return []
        if not (c := _llamada(nombre, args)):
            return []
        out.append(c)
    return out


def _bloques(texto: str) -> list:
    """Los bloques ``` que contienen llamadas: (lenguaje, llamadas, dónde está)."""
    out = []
    for m in re.finditer(r"```(\w*)[ \t]*\n(.*?)```", texto, re.DOTALL):
        lenguaje = m[1].lower()
        c = _de_python(m[2]) if lenguaje in ("tool_code", "python", "py") else _jsons(m[2].strip())
        if c:
            out.append((lenguaje, c, m))
    return out


def hay_bloques(texto: str) -> bool:
    return bool(_bloques(texto))


def _de_bloques(texto: str, genericos: bool) -> list:
    """Cuáles son llamadas y cuáles un ejemplo (antes se ejecutaban todos). ```tool_code y ```tool_call valen siempre.
    ```json y similares, solo si la respuesta acaba en uno; ```python, solo si no hay nada más que llamadas. Ninguno de
    los dos si `genericos` es falso (el modelo ya usa llamadas nativas)."""
    halladas = _bloques(texto)
    if not halladas:
        return []
    acaba = not texto[halladas[-1][2].end():].strip()
    fuera = texto
    for *_, m in reversed(halladas):
        fuera = fuera[:m.start()] + fuera[m.end():]
    solo = not fuera.strip()
    return [x for lenguaje, c, _ in halladas
            if lenguaje in ("tool_code", "tool_call")
            or (genericos and (solo if lenguaje in ("python", "py") else acaba))
            for x in c]


def llamadas_en_texto(texto: str, genericos: bool = True) -> list:
    """Respaldo para modelos/servidores que escriben la llamada como texto en vez de usar tool_calls: Qwen
    (<tool_call>, <function=...>), Mistral ([TOOL_CALLS]), Llama (<|python_tag|>), Gemma (```tool_code) y JSON suelto
    ({"name": ..., "arguments": ...}). Antes solo se entendía el de Qwen: con otro modelo el agente no hacía nada."""
    out, resto = [], texto
    for bloque in re.findall(r"<tool_call>(.*?)(?:</tool_call>|$)", texto, re.DOTALL):
        if halladas := _jsons(bloque.strip()):  # un <function=…> dentro de sus textos no es otra llamada
            out += halladas
            resto = resto.replace(bloque, "", 1)
    for nombre, cuerpo in re.findall(r"<function=([\w.-]+)>(.*?)(?:</function>|$)", resto, re.DOTALL):
        args = {p: v.strip("\n") for p, v in re.findall(r"<parameter=([\w-]+)>\n?(.*?)\n?</parameter>", cuerpo, re.DOTALL)}
        out += [c for c in [_llamada(nombre, args if args or "{" not in cuerpo else cuerpo.strip())] if c]
    if not out and "[TOOL_CALLS]" in texto:
        resto = texto.split("[TOOL_CALLS]", 1)[1]
        pares = re.findall(r"([\w.-]+)\[ARGS\](\{.*?\})(?=\s*(?:(?:\[TOOL_CALLS\]\s*)?[\w.-]+\[ARGS\]|$))", resto, re.DOTALL)
        out = [c for n, a in pares if (c := _llamada(n, a))] or _jsons(resto.strip())
    if not out and "<|python_tag|>" in texto:
        out = _jsons(texto.split("<|python_tag|>", 1)[1].strip())
    out = out or _de_bloques(texto, genericos)
    if not out and texto.strip()[:1] in ("{", "["):
        out = _jsons(texto.strip())
    for c in out:
        c["id"] = uuid.uuid4().hex[:24]
    return out


CODIGO = r"[\w.]+\((?=(?s:.*)\)\s*(?:<\|eo[mt]_id\|>\s*)?\Z)"  # tras <|python_tag|>: código en vez de JSON


def acaba_en_llamada(texto: str) -> bool:
    """La respuesta termina en una llamada (<tool_call> cerrado, o a medias con pinta de llamada; <function=,
    [TOOL_CALLS] o <|python_tag|>): quería usar una herramienta. Con texto detrás, entre comillas o dentro de un
    bloque ``` es una mención o un ejemplo."""
    dentro = r"(?:(?!</?tool_call>).)*"
    if re.search(rf"<tool_call>(?:{dentro}</tool_call>\s*|\s*(?:[\[{{]|<function=){dentro})\Z", texto, re.DOTALL):
        return True
    funcion = (r"<function=[\w.-]+>(?=\s*(?:<parameter=|\{|</function>))"
               r"(?:(?:(?!</?function[=>]).)*</function>\s*(?:</tool_call>\s*)?|(?:(?!</function>).)*)\Z")
    mistral = r"\[TOOL_CALLS\](?=\s*(?:[\w.-]+\[ARGS\]|\[\s*\{|\{)).*[}\]]\s*\Z"
    llama = rf"<\|python_tag\|>(?=\s*(?:[\[{{]|{CODIGO})).*(?:[}}\])]|<\|eo[mt]_id\|>)\s*\Z"
    for patron in (funcion, mistral, llama):
        m = re.search(patron, texto, re.DOTALL)
        if m and texto[:m.start()].count("```") % 2 == 0 and not texto[:m.start()].endswith("`"):
            return True
    return False


def _ejemplo(texto: str, i: int) -> bool:
    """Lo que empieza en `i` está dentro de un bloque ``` o entre comillas."""
    return texto[:i].count("```") % 2 == 1 or texto[:i].endswith("`")


def _jsons_rotos(texto: str, i: int) -> int:
    """De los JSON seguidos desde `i`: los que nombran una herramienta y no dan llamada, más uno si el siguiente no se lee."""
    dec, rotas = json.JSONDecoder(strict=False), 0
    entre = r"(?:[\s,;]|<\|eo[mt]_id\|>|<\|python_tag\|>)*"
    while m := re.compile(entre + r"([\[{])").match(texto, i):
        try:
            obj, i = dec.raw_decode(texto, m.start(1))
        except ValueError:
            return rotas + 1
        rotas += sum(1 for o in (obj if isinstance(obj, list) else [obj])
                     if isinstance(o, dict) and {"name", "function", "tool"} & o.keys() and not _de_json(o))
    return rotas + bool(re.compile(entre + CODIGO).match(texto, i))  # o código detrás


def _mistral_rotas(texto: str, i: int) -> int:
    """nombre[ARGS]{…} uno tras otro; sin esa forma, JSON. Se salta cada objeto leído: su contenido no cuenta."""
    par = re.compile(r"\s*(?:\[TOOL_CALLS\]\s*)?([\w.-]+)\[ARGS\]\s*(?=\{)")
    dec, rotas, m = json.JSONDecoder(strict=False), 0, par.match(texto, i)
    if not m:
        return _jsons_rotos(texto, i)
    while m:
        try:
            obj, i = dec.raw_decode(texto, m.end())
            rotas += not _llamada(m[1], obj)
            m = par.match(texto, i)
        except ValueError:
            rotas += 1
            m = par.search(texto, m.end())
    return rotas


def llamadas_rotas(texto: str) -> int:
    """Cuántas llamadas con pinta de tal no dan ninguna: junto a una buena se perdían sin aviso."""
    texto = re.sub(r"<parameter=[\w-]+>.*?</parameter>", "", texto, flags=re.DOTALL)  # contenido de un archivo
    formas = {"[TOOL_CALLS]": (r"\s*(?:[\w.-]+\[ARGS\]|\[\s*\{|\{)", _mistral_rotas),
              "<|python_tag|>": (rf"\s*(?:[\[{{]|{CODIGO})", _jsons_rotos)}
    # manda la marca que va primero: las que vengan después pueden ser contenido de sus argumentos
    m = re.search(r"<tool_call>|<function=[\w.-]+>\s*[<{]|" + "|".join(
        f"{re.escape(k)}(?={forma})" for k, (forma, _) in formas.items()), texto)
    if m and m[0] in formas and not _ejemplo(texto, m.start()):
        return formas[m[0]][1](texto, m.end())
    if not m and texto.lstrip()[:1] in ("{", "["):  # JSON sueltos
        return _jsons_rotos(texto, 0) if llamadas_en_texto(texto) else 0
    rotas = sum(_jsons_rotos(b, 0) for b in re.findall(r"```tool_call[ \t]*\n(.*?)```", texto, re.DOTALL)
                if "<tool_call>" not in b)
    for b in re.findall(r"<tool_call>(.*?)(?:</tool_call>|$)", texto, re.DOTALL):
        if b.lstrip().startswith(("{", "[", "<function=")):  # la mala puede ir detrás de una buena
            rotas += _jsons_rotos(b, 0) or not llamadas_en_texto(f"<tool_call>{b}</tool_call>")
    fuera = re.sub(r"<tool_call>.*?(?:</tool_call>|$)", "", texto, flags=re.DOTALL)
    suelta = r"<function=[\w.-]+>(?=\s*(?:\{|</function>))(?:(?!<function=).)*?(?:</function>|\Z)"
    return rotas + sum(1 for m in re.finditer(suelta, fuera, re.DOTALL)
                       if not _ejemplo(fuera, m.start()) and not llamadas_en_texto(m[0], genericos=False))


MARCA = re.compile(r"<tool_call>|<function=[\w.-]+>|\[TOOL_CALLS\]|<\|python_tag\|>")
SOLO_TOOL_CALL = re.compile("<tool_call>")
CIERRES = {"<t": "</tool_call>", "<f": "</function>"}


def _mencion(texto: str, m: re.Match) -> bool:
    """La marca se nombra, no se usa: va tras una comilla ` o en medio de una frase."""
    antes = texto[texto.rfind("\n", 0, m.start()) + 1:m.start()]
    return antes.endswith("`") or bool(antes.strip()) and bool(
        re.compile(r"(?![ \t]*(?:[\[{<]|[\w.-]+\[ARGS\]|\r?\n|\Z))").match(texto, m.end()))


def quitar_marcas(texto: str, marca: re.Pattern = MARCA) -> str:
    """El texto sin las llamadas escritas en él; una mención se queda (antes cortaba todo lo que venía detrás)."""
    out, i, pos = [], 0, 0
    while m := marca.search(texto, pos):
        if _mencion(texto, m):
            pos = m.end()
            continue
        out.append(texto[i:m.start()])
        cierre = CIERRES.get(m[0][:2])
        j = texto.find(cierre, m.end()) if cierre else -1
        i = pos = len(texto) if j < 0 else j + len(cierre)
    return "".join(out) + texto[i:]


def sin_llamadas(texto: str) -> str:
    """El texto del modelo sin las llamadas que se sacaron de él."""
    texto = quitar_marcas(texto)
    texto = re.sub(r"```(?:json|tool_call|tool_code)?[ \t]*\n.*?```", "", texto, flags=re.DOTALL)
    return "" if texto.strip()[:1] in ("{", "[") and llamadas_en_texto(texto) else texto.strip()
