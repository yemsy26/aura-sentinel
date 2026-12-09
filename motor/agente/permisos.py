"""Qué puede hacer el agente sin preguntar: comandos peligrosos, salidas del equipo y transacciones en blockchain.
Solo mira el texto del comando; quien decide qué hacer con la respuesta es herramientas.py."""
import os
import re
from pathlib import Path

# Una palabra de la línea de órdenes, con sus trozos entre comillas (también \" dentro de "...").
PALABRA = r"""(?:"(?:\\.|[^"\\])*"|"[^"]*\\"(?=\s|$)|'[^']*'|[^\s"'&|;<>])+"""
# Opciones que van antes de la subórden: -C ruta, -n espacio, --url=x, +nightly. El valor no empieza por - ni +, para
# que cada palabra se pueda leer de una sola manera (si no, una línea larga tarda minutos en descartarse).
OPCIONES = rf"(?:\s+(?:-[\w.-]*(?:=(?:{PALABRA})?|\s+(?![-+]){PALABRA})?|\+[\w.-]+))*"
# En git se sabe cuáles llevan valor: así «git --no-pager grep push» no se lee como un push.
OPCIONES_GIT = (rf"(?:\s+(?:(?:-C|--git-dir|--work-tree|--namespace|--config-env|--super-prefix|--attr-source)"
                rf"\s+(?!-){PALABRA}|(?!-C\s)-[\w.-]*(?:=(?:{PALABRA})?)?))*")
# Principio de una orden: el de la línea, tras un separador o dentro de «cmd /c» y «powershell -Command».
INICIO = r"(?:^|[&|;({]|(?:/c|-c|-command)\s+[\"'])\s*"


def _antes(programas: str, opciones: str = OPCIONES) -> str:
    """El programa (también con .exe, o la ruta entre comillas), sus opciones y el hueco antes de la subórden."""
    return (rf"(?:\b(?:{programas})(?:\.(?:exe|cmd)[\"']?)?|{INICIO}[\"'](?:{programas})[\"'])"
            rf"{opciones}\s+")


# Git que pierde trabajo o reescribe historia (o publica: push).
GIT_DESTRUCTIVO = (r"push|reset\b[^&|;]*?(?:\s--(?:hard|soft|mixed|keep|merge)\b|"
                   # mover la rama a otra confirmación (también con --soft) deja fuera las que había encima
                   r"\s(?:HEAD[~^@]\S*|@\{\S*|origin/\S+|(?=[0-9a-f]*\d)[0-9a-f]{7,40})(?=$|[\s&|;\"']))|clean\b[^&|;]*?\s(?:-\w*f|--force\b)|"
                   r"checkout\b[^&|;]*?\s(?:-f\b|--force\b|--(?=\s|$)|\.(?=$|[\s&|;\"']))|restore\b(?!.*--staged)|"
                   r"branch\b[^&|;]*?\s(?:-D|--delete\b)|stash\s+(drop|clear)|rebase|filter-branch|update-ref\s+-d|"
                   r"reflog\s+expire|rm\b|commit\b.*--amend|switch\b.*(\s-f\b|--discard-changes)")
PELIGROSOS = re.compile(
    r"\b(format\s+[a-z]:|diskpart|shutdown|bcdedit|cipher\s+/w|takeown|icacls|reg\s+(delete|add)|"
    r"rd\s+/s|rmdir\s+/s|del\s+.*/[sq]|remove-item\b.*-recurse|rm\s+-r)|"
    # borrar carpetas con las opciones en otro orden, juntas, separadas o abreviadas (-fr, /q /s, -r -fo)
    r"(?<![-\w.])rm(?:\.exe)?(?:\s+[^\s&|;]+)*?\s+(?:-[firdv]*r[firdv]*|--recursive)(?![\w-])|"
    # (las abreviadas solo al principio de una orden: «del» y «ri» son también palabras corrientes)
    rf"(?:\bremove-item|{INICIO}(?:ri|rm|rmdir|rd|del|erase))\b[^&|;]*?\s-r(?:e(?:c(?:u(?:r(?:se?)?)?)?)?)?(?![\w-])|"
    r"\b(?:rd|rmdir)\b(?:[^&|]*?\s)?(?:/q\s*)*/s(?![\w.\\-])|"
    rf"{INICIO}(?:del|erase)(?=[\s/])(?:[^&|]*?\s)?(?:/[a-z](?::\w*)?\s*)*/[sq](?![\w.\\-])|"
    + _antes("git", OPCIONES_GIT) + rf"(?:{GIT_DESTRUCTIVO})|"
    # bases de datos: borrar tablas, bases o todos los datos, y los volúmenes donde Docker los guarda
    r"\bdrop\s+(table|database|schema|collection|view)\b|\btruncate\s+(table\s+)?[\w\"`]|\bdropdb\b|"
    r"\.dropDatabase\(|\bflush(all|db)\b|\bdelete\s+from\s+[\w\"`.]+\s*(;|\"|'|$)|"
    r"\bdocker\s+volume\s+(rm|prune)\b|\bdocker[\s-]+compose\s+down\b[^&|]*\s(-v|--volumes)\b|"
    r"\bdocker\s+system\s+prune\b|"
    # matar procesos por nombre cierra los de todo el equipo (consolas, el IDE...): los propios se paran con procesos
    r"\btaskkill\b[^&|]*\s(?://?|-)IM\s|\bstop-process\b[^&|]*-name\b|\b(pkill|killall)\b|"
    r"\bwmic\s+process\b.*\b(delete|terminate)\b|"
    # cerrar lo que llegue por una tubería: no se sabe cuáles son
    r"(?<!\|)\|\s*(?:stop-process|spps|kill)(?=\s+-|\s*(?:$|[;&})\"']\s*(?:$|[;&|])|[;&})]))|"
    r"\bxargs(?:\s+-\S+)*\s+kill(?![\w-])|"
    rf"{INICIO}find(?=\s)[^&|;]*?\s-delete(?![\w-])|"
    # borrar archivos con código escrito en la propia orden
    r"\b(?:python[\d.]*w?|py)(?:\.exe)?[\"']?(?:\s+-(?!c\b)[\w.]+)*\s+-c(?![\w-])[^\n]*?"
    r"(?:\brmtree\b|\bos\.(?:remove|unlink|rmdir|removedirs)\b|\.(?:unlink|rmdir)\()|"
    r"\bnode(?:\.exe)?[\"']?\s+(?:-e|-p|--eval|--print)(?![\w-])[^\n]*?\b(?:rm|rmdir|unlink)(?:Sync)?\(",
    re.IGNORECASE)
# Cerrar un proceso por su número: solo los que lanzó el agente. Los demás pueden ser del usuario o del propio Aura
# (una misión cerró a la fuerza el que tenía el puerto 1420 sin saber de quién era).
CIERRE = re.compile(rf"\b(?:taskkill|stop-process)\b[^&|]*|{INICIO}(?:kill|spps)(?=\s)[^&|;]*", re.IGNORECASE)
# El número sin -Id: «kill 12», «kill -9 12 13», «Stop-Process -Force 12». «kill -0» solo pregunta si vive.
POSICIONAL = re.compile(r"\b(?:stop-process|spps|kill)(?:\s+-(?:Force|PassThru|Confirm(?::\$false)?|Id|f|9|15|"
                        r"(?:SIG)?(?:KILL|TERM|INT)))*\s+(\d+(?![\w.>])(?:[\s,]+\d+(?![\w.>]))*)", re.IGNORECASE)
NUMEROS_PID = re.compile(r"(?:(?://?|-)PID|-Id)\s+(\d+(?:\s*,\s*\d+)*)", re.IGNORECASE)
MATAR_NOMBRE = re.compile(r'\btaskkill\b[^&|]*?(?://?|-)IM\s+"?([^\s"&|]+)|'
                          r'\bstop-process\b[^&|]*?-Name\s+"?([^\s"&|,]+)', re.IGNORECASE)
COLA_SIN_EFECTO = re.compile(r"\s*(?:\|\|\s*echo\b[^&|]*|[12]?>\s*nul)\s*$", re.IGNORECASE)  # 2>nul, || echo ...
# Instalan o quitan paquetes: sin package.json en la carpeta, npm sube y usa el de una carpeta superior (p. ej. el de
# C:\Users\<usuario>) y cambia SUS paquetes. Una prueba lo hizo: quitó 37 paquetes de la carpeta del usuario.
NPM_INSTALA = re.compile(r"\b(?:npm|pnpm|yarn)(?:\.cmd)?\s+(?:install|i|ci|add|uninstall|un|remove|rm|update|up|"
                         r"upgrade|prune|dedupe)\b", re.IGNORECASE)
# Salen del equipo (servidores, registros de imágenes, clústeres, nubes, paquetes publicados): siempre con permiso.
EXTERNOS = re.compile(
    r"\b(ssh|scp|sftp|rsync|plink|pscp)(\.exe)?\s|" + _antes("git", OPCIONES_GIT) + r"push\b|"
    + _antes("docker|podman") + rf"(?:(?:image|manifest|compose){OPCIONES}\s+)?(?:push|login)\b|"
    + _antes("kubectl")
    + r"(apply|create|delete|replace|patch|scale|rollout|edit|set|label|annotate|exec|cp|drain|cordon)\b|"
    + _antes("helm") + r"(install|upgrade|uninstall|rollback|push)\b|"
    + _antes("terraform") + r"(apply|destroy|import)\b|" + _antes("pulumi") + r"(up|destroy)\b|"
    + _antes("npm|pnpm|yarn|cargo") + r"publish\b|" + _antes("dotnet") + rf"nuget{OPCIONES}\s+push\b|"
    + _antes("twine") + r"upload\b|"
    + _antes("gh") + rf"(release|repo|pr|gist|secret){OPCIONES}\s+(create|delete|edit|merge|upload|set)\b|"
    r"\b(az|aws|gcloud|flyctl|vercel|netlify|heroku|railway|doctl)(\.(exe|cmd)[\"']?)?\s|"
    + _antes("hardhat") + r"verify\b|" + _antes("forge") + r"verify-contract\b",
    re.IGNORECASE)
HTTP = re.compile(r"\b(curl|wget|Invoke-WebRequest|Invoke-RestMethod|iwr|irm)\b", re.IGNORECASE)
HTTP_ESCRIBE = re.compile(r"(-X\s*|--request\s+|-Method\s+)(POST|PUT|PATCH|DELETE)\b|(^|\s)(-d|--data(-raw|-binary)?|--json|"
                          r"-F|--form|-T|--upload-file)\s", re.IGNORECASE)
LOCALES = {"localhost", "127.0.0.1", "0.0.0.0", "host.docker.internal"}
# Para leer una petición opción por opción: cuáles llevan valor y cuáles envían datos.
CLIENTES_HTTP = {"curl", "wget", "invoke-webrequest", "invoke-restmethod", "iwr", "irm"}
ESCRITURA = {"POST", "PUT", "PATCH", "DELETE"}
CORTAS_CON_VALOR = {"curl": "AbcCdDeEFHKmoPQrtTuUwxXyYz", "wget": "aABDeiIloOPQRtTUwX"}
LARGAS_QUE_ESCRIBEN = {"data", "data-raw", "data-binary", "data-urlencode", "data-ascii", "json", "form",
                       "form-string", "upload-file", "post-data", "post-file", "body-data", "body-file"}
LARGAS_CON_VALOR = LARGAS_QUE_ESCRIBEN | {
    "request", "method", "url", "header", "output", "output-document", "output-dir", "dump-header", "user",
    "password", "user-agent", "referer", "cookie", "cookie-jar", "max-time", "connect-timeout", "timeout", "tries",
    "retry", "retry-delay", "write-out", "proxy", "config", "cert", "key", "cacert", "resolve", "connect-to",
    "range", "limit-rate", "oauth2-bearer", "unix-socket", "directory-prefix",
    # su valor es un archivo o un nombre con punto, que no es la dirección a la que se envía
    "stderr", "trace", "trace-ascii", "libcurl", "etag-save", "etag-compare", "netrc-file", "interface", "noproxy",
    "dns-servers", "capath", "crlfile", "pinnedpubkey", "proxy-user", "proxy-header", "preproxy", "hsts", "alt-svc",
    "max-redirs", "continue-at", "time-cond", "output-file", "append-output", "input-file", "load-cookies",
    "save-cookies", "ca-certificate", "certificate", "private-key", "bind-address", "domains", "exclude-domains",
    "accept", "reject", "http-user", "http-password"}
PS_CON_VALOR = {"method", "uri", "body", "headers", "contenttype", "outfile", "infile", "form", "timeoutsec",
                "useragent", "credential", "proxy", "websession", "sessionvariable", "maximumredirection",
                "authentication", "token"}
# Aceptar licencias (SDK de Android) es decisión del usuario.
LICENCIAS = re.compile(r"\bsdkmanager(\.bat)?\b.*--licenses|\bflutter\s+doctor\s+--android-licenses", re.IGNORECASE)
LICENCIA = "aceptar licencias del SDK de Android (lo decide el usuario)"
# Bases de datos en otra máquina (servidor, nube): conectarse a ellas cuenta como salir del equipo.
CLIENTE_BD = re.compile(r"\b(psql|pg_dump|pg_dumpall|pg_restore|mysql|mysqldump|mariadb|mongosh|mongo|mongodump|"
                        r"mongorestore|mongoimport|redis-cli|sqlcmd|cqlsh|clickhouse-client)(\.exe)?\b", re.IGNORECASE)
HOST_BD = re.compile(r"(?:^|\s)(?:-h\s*|--host[=\s]+|-S\s+)([^\s\"',;]+)")
URL_BD = re.compile(r"\b(?:postgres(?:ql)?|mysql|mariadb|mongodb(\+srv)?|rediss?|sqlserver)://(?:[^@/\s]+@)?([^/:\s,?\"']+)",
                    re.IGNORECASE)
# Scripts del proyecto que lanza un comando: lo que llevan dentro también necesita permiso.
SCRIPT = re.compile(r'(?:^|[\s&|;(])"?((?:[\w.:-]+[\\/])*[\w.-]+\.(?:bat|cmd|ps1|sh))"?(?=$|[\s&|;)])', re.IGNORECASE)
COMENTARIO = re.compile(r"\s*(rem\b|::|#|echo\b|@echo\b|write-host\b)", re.IGNORECASE)
NPM_SCRIPT = re.compile(r"\b(?:npm|pnpm|yarn|bun)(?:\.cmd)?\s+(?:run(?:-script)?\s+)?([\w:.-]+)", re.IGNORECASE)
DESTRUCTIVO = "ejecutar un comando potencialmente destructivo"
AJENO = "cerrar un proceso que no lanzó el agente (puede ser del usuario o del propio Aura)"
POR_NOMBRE = "cerrar por su nombre TODOS esos programas del equipo, también los que tiene abiertos el usuario"
EXTERNO = "conectarse o publicar fuera de este equipo (servidor, registro de imágenes, clúster o nube)"
# Credenciales reales escritas en un archivo: deben ir en variables de entorno o en un .env fuera de git.
CREDENCIALES = re.compile(
    r"-----BEGIN (RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----|\bAKIA[0-9A-Z]{16}\b|\bgh[pousr]_[A-Za-z0-9]{36}\b|"
    r"\bxox[baprs]-[A-Za-z0-9-]{10,}|\bsk_live_[A-Za-z0-9]{16,}|\bAIza[0-9A-Za-z_-]{35}\b|"
    r"\b(password|passwd|secret|api_?key|token)\w*[\"']?\s*[:=]\s*[\"'][^\"'\s]{8,}[\"']", re.IGNORECASE)
# Blockchain: firman o envían transacciones o despliegan. Fuera de un nodo local, siempre con permiso: sin red
# explícita no se supone local, porque la CLI puede apuntar por defecto a mainnet con una cartera con fondos.
CRIPTO = "enviar una transacción o desplegar en una blockchain fuera de un nodo local (puede mover fondos reales)"
CRIPTO_CONFIG = "cambiar la red o la cartera por defecto de la CLI de Solana (afecta a todo el equipo)"
VERBOS_SOLANA = (rf"(?:transfer|airdrop|deploy|program{OPCIONES}\s+(?:deploy|write-buffer|upgrade|close|extend|set-\S+)|"
                 r"(?:create|delegate|deactivate|withdraw|split|merge|redelegate|authorize)-\S+|stake-\S+|vote-\S+|"
                 r"close-vote-account|new-nonce)")
SOLANA = re.compile(
    rf"\bsolana(?:\.exe)?\s+{VERBOS_SOLANA}\b|"  # el verbo pegado al programa
    + _antes("solana") + rf"{VERBOS_SOLANA}(?![\w./\\])|"  # con opciones en medio (no «-k deploy.json balance»)
    r"\bspl-token(?:\.exe)?\s+"
    r"(?!(?:balance|accounts|supply|account-info|display|address|help|-h|--help|-V|--version)\b)\S", re.IGNORECASE)
SOLANA_CONFIG = re.compile(_antes("solana") + rf"config{OPCIONES}\s+set\b", re.IGNORECASE)
ANCHOR = re.compile(_antes("anchor") + r"(?:deploy|upgrade|migrate|idl\s+(?:init|upgrade|erase-authority|set-authority|"
                    r"close|write-buffer|set-buffer))\b|" + _antes("anchor") + r"(test|run)\b", re.IGNORECASE)
EVM = re.compile(_antes("forge") + r"(?:script\b.*--broadcast|create)\b|" + _antes("cast") + r"(?:send|publish)\b|"
                 + _antes("cast") + r"rpc\s+eth_send", re.IGNORECASE)
HARDHAT = re.compile(_antes("hardhat") + r"(?:run|test|console|deploy|ignition\s+deploy)\b", re.IGNORECASE)
OTRAS_CADENAS = re.compile(
    r"\bsui\s+client\s+(?:call|publish|upgrade|transfer\S*|pay\S*|merge-coin|split-coin|ptb)\b|\baptos\s+(?:move\s+"
    r"(?:publish|run|run-script|deploy-object|upgrade-object)|account\s+(?:transfer|create|fund-with-faucet))\b",
    re.IGNORECASE)
URL_SOLANA = re.compile(r"(?:^|\s)(?:--url|-u)(?:\s+|=)?([^\s\"']+)")
CLUSTER_ANCHOR = re.compile(r"--provider\.cluster(?:\s+|=)([^\s\"']+)")
RPC_EVM = re.compile(r"(?:^|\s)(?:--rpc-url|-r|--fork-url)(?:\s+|=)([^\s\"']+)")
RED_HARDHAT = re.compile(r"--network(?:\s+|=)([^\s\"']+)")
SUFIJO_RED = {"principal": " — RED PRINCIPAL (mainnet)", "prueba": " — red de prueba",
              "desconocida": ""}


def _red(valor: str | None) -> str:
    """local, prueba, principal o desconocida para una URL o un nombre de red (Solana, Anchor, Foundry, Hardhat)."""
    if not valor:
        return "desconocida"
    v = valor.lower().strip("\"'")
    host = (re.match(r"\w+://([^/:]+)", v) or [None, ""])[1]
    if v in ("l", "localhost", "localnet", "hardhat") or host in LOCALES:
        return "local"
    if re.search(r"mainnet|^m$|^main$|^mainnet-beta$", v):
        return "principal"
    if re.search(r"devnet|testnet|sepolia|holesky|hoodi|amoy|goerli|fuji|^d$|^t$", v):
        return "prueba"
    return "desconocida"


def red_solana_por_defecto() -> str:
    config = Path(os.environ.get("USERPROFILE", Path.home())) / ".config" / "solana" / "cli" / "config.yml"
    try:
        m = re.search(r"^json_rpc_url:\s*['\"]?([^'\"\s]+)", config.read_text(encoding="utf-8"), re.MULTILINE)
    except OSError:
        return "desconocida"
    return _red(m.group(1)) if m else "desconocida"


def _en_archivo(raiz: Path | None, nombres: tuple[str, ...], patron: str) -> str | None:
    for nombre in nombres:
        try:
            m = re.search(patron, (raiz / nombre).read_text(encoding="utf-8", errors="replace"), re.MULTILINE)
        except (OSError, TypeError):
            continue
        if m:
            return m.group(1)
    return None


def pids_a_cerrar(linea: str) -> set[int]:
    """Números de proceso que cierra la línea: los /PID de taskkill y los de Stop-Process, spps y kill."""
    return {int(n) for orden in CIERRE.findall(linea) for grupo in NUMEROS_PID.findall(orden) + POSICIONAL.findall(orden)
            for n in re.findall(r"\d+", grupo)}


# Órdenes de una línea encadenada: no se parte lo que va entre comillas dobles ni las redirecciones (2>&1).
ORDEN = re.compile(r'(?:"(?:\\.|[^"\\])*"|[<>]&|&>|[^&|;\n"]|")+')


def transaccion(comando: str, raiz: Path | None = None) -> str | None:
    """Motivo si el comando firma o envía una transacción, despliega o cambia la red de una blockchain fuera de un nodo
    local; None si no. Las lecturas (saldo, estado) no cuentan. Cada orden encadenada se juzga sola: el --url de una no
    vale para las demás."""
    motivos = [m for orden in ORDEN.findall(comando) if (m := _transaccion(orden, raiz))]
    return next((m for m in motivos if m.endswith(SUFIJO_RED["principal"])), motivos[0] if motivos else None)


def _transaccion(comando: str, raiz: Path | None) -> str | None:
    if SOLANA_CONFIG.search(comando):
        return CRIPTO_CONFIG
    if SOLANA.search(comando):
        m = URL_SOLANA.search(comando)
        red = _red(m.group(1)) if m else red_solana_por_defecto()
    elif (m := ANCHOR.search(comando)):
        c = CLUSTER_ANCHOR.search(comando)
        valor = c.group(1) if c else _en_archivo(raiz, ("Anchor.toml",), r"^\s*cluster\s*=\s*['\"]([^'\"]+)")
        red = "local" if valor is None and m.group(1) else _red(valor)  # test/run sin Anchor.toml: no despliega
    elif EVM.search(comando):
        m = RPC_EVM.search(comando)
        red = _red(m.group(1) if m else os.environ.get("ETH_RPC_URL"))
    elif HARDHAT.search(comando):
        m = RED_HARDHAT.search(comando)
        valor = m.group(1) if m else os.environ.get("HARDHAT_NETWORK") or _en_archivo(
            raiz, ("hardhat.config.ts", "hardhat.config.js", "hardhat.config.cjs", "hardhat.config.mjs"),
            r"defaultNetwork\s*:\s*['\"]([^'\"]+)")
        red = _red(valor or "hardhat")
    elif OTRAS_CADENAS.search(comando):
        red = "desconocida"
    else:
        return None
    return None if red == "local" else CRIPTO + SUFIJO_RED[red]


def _host_remoto(host: str) -> bool:
    """Un nombre sin punto (servicio de Docker Compose, contenedor) o localhost es local; lo demás, otra máquina."""
    host = host.lower().strip("[]")
    if host.startswith(("/", "\\")):  # socket o tubería local (mysql -S /tmp/mysql.sock)
        return False
    return host not in LOCALES and not host.startswith("127.") and ("." in host or ":" in host)


def bd_remota(comando: str) -> bool:
    if any(m.group(1) or _host_remoto(m.group(2)) for m in URL_BD.finditer(comando)):  # mongodb+srv: siempre nube
        return True
    return bool(CLIENTE_BD.search(comando)) and any(_host_remoto(h) for h in HOST_BD.findall(comando))


def _destino_fuera(destino: str) -> bool:
    """¿La dirección, con o sin http://, es de otra máquina? Un nombre sin punto no cuenta (contenedor, variable)."""
    m = re.match(r"(?:[a-z][\w+.-]*://)?(?:[^/?#@\s]*@)?(\[[0-9a-f:.]+\]|[^/?#:\s]+)", destino.strip("\"'"),
                 re.IGNORECASE)
    if not m:
        return False
    host = m.group(1).lower().strip("[]").rstrip(".")
    if host in LOCALES or host == "::1" or host.startswith("127.") or host.endswith(".localhost"):
        return False
    return bool(re.fullmatch(r"(?:[\w-]+\.)+[\w-]+|[0-9a-f]*:[0-9a-f:.]+", host))


def _peticion_fuera(programa: str, args: list[str]) -> bool:
    """¿Esta llamada a curl, wget o Invoke-* escribe en otra máquina? Lee las opciones para no confundir sus valores
    (un archivo, una cabecera) con la dirección."""
    escribe, destinos, uris, i = False, [], [], 0
    while i < len(args):
        palabra, i = args[i], i + 1
        if not palabra.startswith("-"):
            destinos.append(palabra)
        elif programa not in CORTAS_CON_VALOR:  # PowerShell: -Nombre valor o -Nombre:valor
            nombre, _, valor = palabra[1:].partition(":")
            nombre = nombre.lower()
            if not valor and nombre in PS_CON_VALOR and i < len(args):
                valor, i = args[i], i + 1
            if nombre == "method":
                escribe = escribe or valor.strip("\"'").upper() in ESCRITURA
            elif nombre == "uri":
                uris.append(valor)
        elif palabra.startswith("--"):
            nombre, igual, valor = palabra[2:].partition("=")
            if not igual and nombre in LARGAS_CON_VALOR and i < len(args):
                valor, i = args[i], i + 1
            if nombre in LARGAS_QUE_ESCRIBEN or nombre in ("request", "method") and valor.strip("\"'").upper() in ESCRITURA:
                escribe = True
            elif nombre == "url":
                destinos.append(valor)
        else:  # opciones cortas juntas o pegadas a su valor: -sXPOST, -d@datos.json
            for j, letra in enumerate(palabra[1:], 1):
                if letra in CORTAS_CON_VALOR[programa]:
                    valor = palabra[j + 1:]
                    if not valor and i < len(args):
                        valor, i = args[i], i + 1
                    if programa == "curl" and (letra in "dFT" or letra == "X" and valor.strip("\"'").upper() in ESCRITURA):
                        escribe = True
                    break
    if programa not in CORTAS_CON_VALOR:  # PowerShell envía a una sola: -Uri o, sin él, la primera que parezca dirección
        destinos = uris or [d for d in destinos if "." in d or ":" in d][:1]
    return escribe and any(_destino_fuera(d) for d in destinos)


def _envia_fuera(orden: str) -> bool:
    palabras, redirige = [], False
    for redireccion, palabra in re.findall(rf"(\d?(?:>>?|<)&?)|({PALABRA})", orden):
        if not redireccion and not redirige:
            palabras.append(palabra)
        redirige = bool(redireccion)  # el archivo de «> salida.txt» no es una dirección
    for i, palabra in enumerate(palabras):
        programa = re.split(r"[\\/]", palabra.strip("\"'"))[-1].lower().removesuffix(".exe")
        if programa in CLIENTES_HTTP:
            return _peticion_fuera(programa, palabras[i + 1:])
        if (i and palabras[i - 1].lower() in ("-c", "-command", "/c") and " " in palabra  # bash -c "curl ..."
                and any(_envia_fuera(o) for o in ORDEN.findall(palabra.strip("\"'")))):
            return True
    return False


def externo(comando: str) -> bool:
    """¿El comando actúa fuera del equipo? Las peticiones HTTP que escriben solo cuentan si no van a localhost."""
    if EXTERNOS.search(comando) or bd_remota(comando):
        return True
    if (HTTP.search(comando) and HTTP_ESCRIBE.search(comando)
            and any(h.lower() not in LOCALES for h in re.findall(r"https?://([^/\s:'\"]+)", comando))):
        return True
    return any(_envia_fuera(orden) for orden in ORDEN.findall(comando))
