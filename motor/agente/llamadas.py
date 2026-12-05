"""Lo que el modelo pide: sacar las llamadas a herramientas de su texto y corregir los tipos de sus argumentos."""
import ast
import json
import re
import uuid

from .esquemas import ESQUEMA_MAPA, ESQUEMA_PLAN_PARTES, ESQUEMAS, esquemas_mcp

TIPOS: dict[str, dict] = {}


def registrar(esquemas: list) -> None:
    """Las herramientas que existen: solo esas valen como llamada escrita en texto, y de ahí salen sus tipos."""
    TIPOS.update({e["function"]["name"]: {k: v.get("type") for k, v in e["function"]["parameters"]["properties"].items()}
                  for e in esquemas})


registrar([*ESQUEMAS, ESQUEMA_MAPA, ESQUEMA_PLAN_PARTES, *esquemas_mcp([])])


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
    out = []
    for bloque in re.findall(r"<tool_call>(.*?)(?:</tool_call>|$)", texto, re.DOTALL):
        if "<function=" not in bloque:
            out += _jsons(bloque.strip())
    for nombre, cuerpo in re.findall(r"<function=([\w.-]+)>(.*?)(?:</function>|$)", texto, re.DOTALL):
        args = {p: v.strip("\n") for p, v in re.findall(r"<parameter=([\w-]+)>\n?(.*?)\n?</parameter>", cuerpo, re.DOTALL)}
        out += [c for c in [_llamada(nombre, args if args or "{" not in cuerpo else cuerpo.strip())] if c]
    if not out and "[TOOL_CALLS]" in texto:
        resto = texto.split("[TOOL_CALLS]", 1)[1]
        pares = re.findall(r"([\w.-]+)\[ARGS\](\{.*?\})(?=\s*(?:[\w.-]+\[ARGS\]|$))", resto, re.DOTALL)
        out = [c for n, a in pares if (c := _llamada(n, a))] or _jsons(resto.strip())
    if not out and "<|python_tag|>" in texto:
        out = _jsons(texto.split("<|python_tag|>", 1)[1].strip())
    out = out or _de_bloques(texto, genericos)
    if not out and texto.strip()[:1] in ("{", "["):
        out = _jsons(texto.strip())
    for c in out:
        c["id"] = uuid.uuid4().hex[:24]
    return out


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
    llama = r"<\|python_tag\|>(?=\s*[\[{]).*(?:[}\]]|<\|eo[mt]_id\|>)\s*\Z"
    for patron in (funcion, mistral, llama):
        m = re.search(patron, texto, re.DOTALL)
        if m and texto[:m.start()].count("```") % 2 == 0 and not texto[:m.start()].endswith("`"):
            return True
    return False


def llamadas_rotas(texto: str) -> int:
    """Cuántos <tool_call> con pinta de llamada no dan ninguna: junto a una buena se perdían sin aviso."""
    texto = re.sub(r"<parameter=[\w-]+>.*?</parameter>", "", texto, flags=re.DOTALL)  # contenido de un archivo
    return sum(1 for b in re.findall(r"<tool_call>(.*?)(?:</tool_call>|$)", texto, re.DOTALL)
               if b.lstrip().startswith(("{", "[", "<function=")) and not llamadas_en_texto(f"<tool_call>{b}</tool_call>"))


def sin_llamadas(texto: str) -> str:
    """El texto del modelo sin las llamadas que se sacaron de él."""
    texto = re.sub(r"<tool_call>.*?(</tool_call>|$)|<function=[\w.-]+>.*?(</function>|$)", "", texto, flags=re.DOTALL)
    texto = re.sub(r"(\[TOOL_CALLS\]|<\|python_tag\|>).*", "", texto, flags=re.DOTALL)
    texto = re.sub(r"```(?:json|tool_call|tool_code)?[ \t]*\n.*?```", "", texto, flags=re.DOTALL)
    return "" if texto.strip()[:1] in ("{", "[") and llamadas_en_texto(texto) else texto.strip()
