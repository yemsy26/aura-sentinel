"""Segundo intento de web_leer para las páginas que se escriben con JavaScript: se abren con el navegador instalado.

El navegador arranca sin sesiones guardadas y todo su tráfico pasa por un filtro propio que solo conecta con direcciones de
Internet: ni este equipo ni la red de casa, tampoco por redirección, WebSocket o un nombre que apunte adentro."""
import concurrent.futures
import ipaddress
import select
import socket
import socketserver
import threading
import urllib.parse

from .verificacion import canal_navegador

CASI_VACIA = 300  # caracteres; por debajo, y con <script>, lo normal es que el texto lo escriba JavaScript
SIN_PINTAR = "[Esta página se escribe con JavaScript y no se pudo abrir con el navegador: usa otra fuente.]"


def permitida(ip: str) -> bool:
    d = ipaddress.ip_address(ip.split("%")[0])
    d = getattr(d, "ipv4_mapped", None) or d
    return d.is_global and not d.is_multicast


def _conectar(host: str, puerto: int) -> socket.socket:
    """Conecta con la IP ya comprobada: el nombre no se vuelve a resolver y no puede cambiar entretanto."""
    ips = [i[4][0] for i in socket.getaddrinfo(host, puerto, type=socket.SOCK_STREAM)]
    if not ips or not all(map(permitida, ips)):
        raise PermissionError(host)
    for ip in ips[:-1]:
        try:
            return socket.create_connection((ip, puerto), timeout=10)
        except OSError:
            pass
    return socket.create_connection((ips[-1], puerto), timeout=10)


class _Paso(socketserver.BaseRequestHandler):
    """Proxy HTTP mínimo: CONNECT (https y WebSocket) y peticiones http, una por conexión."""

    def handle(self):
        cliente, datos = self.request, b""
        cliente.settimeout(15)
        while b"\r\n\r\n" not in datos:
            trozo = cliente.recv(65536)
            if not trozo or len(datos) > 65536:
                return
            datos += trozo
        cabeza, resto = datos.split(b"\r\n\r\n", 1)
        lineas = cabeza.split(b"\r\n")
        try:
            metodo, destino, version = lineas[0].split()
            tunel = metodo == b"CONNECT"
            u = urllib.parse.urlsplit(("//" if tunel else "") + destino.decode("ascii"))
            servidor = _conectar(u.hostname, u.port or (443 if tunel else 80))
        except (OSError, ValueError):
            cliente.sendall(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
            return
        with servidor:
            if tunel:
                cliente.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n")
            else:
                ruta = urllib.parse.urlunsplit(("", "", u.path or "/", u.query, "")).encode("ascii")
                otras = [c for c in lineas[1:] if not c.lower().startswith((b"connection:", b"proxy-connection:"))]
                resto = b"\r\n".join([b" ".join((metodo, ruta, version)), *otras, b"Connection: close", b"", resto])
            servidor.sendall(resto)
            while listos := select.select([cliente, servidor], [], [], 15)[0]:
                for s in listos:
                    trozo = s.recv(65536)
                    if not trozo:
                        return
                    (servidor if s is cliente else cliente).sendall(trozo)


class _Filtro(socketserver.ThreadingTCPServer):
    daemon_threads = True

    def handle_error(self, peticion, direccion):  # el navegador corta conexiones a medias: no es un fallo
        pass


def _abrir(url: str) -> str:
    from playwright.sync_api import sync_playwright

    with _Filtro(("127.0.0.1", 0), _Paso) as filtro:
        threading.Thread(target=filtro.serve_forever, daemon=True).start()
        try:
            with sync_playwright() as p:
                # Con aislamiento (sandbox): son páginas ajenas. WebRTC, sin salida directa que se salte el filtro.
                nav = canal_navegador(p, chromium_sandbox=True,
                                      proxy={"server": f"http://127.0.0.1:{filtro.server_address[1]}"},
                                      args=["--force-webrtc-ip-handling-policy=disable_non_proxied_udp"])
                if nav is None:
                    return ""
                try:
                    pagina = nav.new_page(service_workers="block", accept_downloads=False)
                    respuesta = pagina.goto(url, wait_until="domcontentloaded", timeout=15_000)
                    if respuesta is None or respuesta.status >= 400:
                        return ""
                    try:
                        pagina.wait_for_load_state("networkidle", timeout=6_000)
                    except Exception:  # hay páginas que nunca se quedan quietas
                        pass
                    if pagina.url.startswith("chrome-error:"):
                        return ""
                    # Con plazo, no pagina.content(): un bucle sin fin en la página lo dejaría colgado.
                    return pagina.locator("html").inner_html(timeout=5_000)
                finally:
                    nav.close()
        finally:
            filtro.shutdown()


def abrir(url: str) -> str:
    """El HTML ya pintado de una página de Internet, o '' si no se pudo (sin navegador, sin red o no permitida)."""
    try:
        with concurrent.futures.ThreadPoolExecutor(1) as hilo:  # aparte: la API síncrona falla dentro de un bucle asyncio
            return hilo.submit(_abrir, url).result()
    except Exception:
        return ""
