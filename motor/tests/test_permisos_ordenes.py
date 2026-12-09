"""Órdenes peligrosas escritas de otra forma: también necesitan permiso, y las corrientes siguen sin pedirlo.

Solo se llama a la comprobación del permiso: ninguna orden llega a ejecutarse.
"""
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agente.herramientas import Herramientas
from agente.permisos import AJENO, CRIPTO, CRIPTO_CONFIG, DESTRUCTIVO, EXTERNO, POR_NOMBRE, pids_a_cerrar, transaccion

BORRAN = [
    "rm -fr d", "rm -f -r d", "rm --recursive --force d", "rm d -rf", "rm -v -fr d", "xargs rm -fr",
    "rd /q /s d", "rmdir /q/s d", "rd/s/q d", "(rd /q /s d)", "del/s/q d", "erase /s /q d", "del /f /s d",
    'cmd /c "del /f /s d"', "Remove-Item x -r -fo", "Remove-Item -rec -fo x", "ri x -Recurse", "cd sub && ri x -rec",
    "rmdir x -r -fo", 'powershell -NoProfile -Command "rm x -r -fo"',
    "git -C . reset --hard", "git reset -q --hard", "git --no-pager -C sub reset --hard HEAD~1", "git -P reset --hard",
    "git clean -d -f", "git clean -x -d -f", "git clean --force -d", "git --git-dir=.git --work-tree . clean -fd",
    "git checkout -q -f", "git checkout HEAD -- a.py", "git checkout HEAD .", "git branch --delete --force x",
    'echo x && "git" reset --hard',
    "git reset --soft eb48889", "git reset --soft HEAD~2", "git reset --mixed", "git reset HEAD~1", "git reset 0e94fc0",
    "git -C sub reset origin/main", "git reset --keep abc1234",
]
SALEN = [
    "git -C . push", "git.exe push", '"git" push', "git --no-pager push", '"C:\\Program Files\\Git\\bin\\git.exe" push',
    'git -C "C:\\Mi carpeta" push', "git -c user.name=x push origin main",
    "kubectl -n x delete pod y", "kubectl.exe delete pod x", "kubectl --context prod --namespace=a apply -f k.yaml",
    "docker.exe push img", "docker image push img", "docker compose -f c.yml push", "docker -H tcp://h:1 push img",
    "helm -n prod upgrade app ./c", "terraform -chdir=infra apply", "npm.cmd publish", "npm -w pkg publish",
    "curl -X POST host.com/x", "curl -XPOST api.example.com", "curl -d a=1 api.example.com/x",
    "curl -F f=@a.zip files.example.com:8443/subir", "curl -T a.zip 203.0.113.7/up",
    'curl -X PUT -H "Content-Type: application/json" -d "{\\"a\\":1}" api.example.com/v1/x',
    "curl --url api.example.com -d a=1", "curl -sX POST https://api.example.com/x",
    "curl -d@datos.json https://api.example.com/x", "curl --data=a=1 https://api.example.com/x",
    "curl --data-urlencode a=1 api.example.com", "curl --request=DELETE https://api.example.com/x/1",
    "wget --post-data=a=1 https://api.example.com/x", "wget --method=PUT api.example.com/x",
    "iwr -Method Post -Uri api.example.com/x", "echo ok && curl -X POST host.com/x",
    'bash -c "curl -d a=1 api.example.com/x"', "irm api.example.com/x -Method Post -Body (Get-Content datos.json -Raw)",
    "iwr -ErrorAction Stop api.example.com/x -Method Post", "irm -Method:Post -Uri:api.example.com",
    "curl -d a=1 localhost/x api.example.com/y", "curl -s -d a=1 --trace-ascii traza.txt api.example.com/x",
]
CORRIENTES = [
    # el valor de una opción puede llevar punto sin ser la dirección
    "Invoke-RestMethod -Method Post -Uri http://localhost:5000/x -Body (Get-Content datos.json -Raw)",
    'irm http://localhost:5000/x -Method Post -Headers @{ Authorization = "abc.def.ghi" }',
    "curl -d a=1 localhost/x --trace-ascii traza.txt", "curl -d a=1 localhost/x --stderr err.log",
    "curl -d a=1 localhost/x --noproxy *.local", "wget --post-data=a=1 localhost/x --output-file registro.log",
    "wget --post-data=a=1 localhost/x -D example.com",
    'curl -s -X POST -H "Content-Type: application/json" -d "{\\"titulo\\":\\"x\\"}" http://127.0.0.1:5055/tareas',
    "curl -X POST localhost:8080/x -d a=1", "curl -X POST 127.0.0.1:5000/login -d @datos.json",
    "curl -d correo=a@b.com -o salida.json http://localhost:5000/x", 'curl -H "Host: api.local.test" -d a=1 localhost/x',
    'curl -w "%{http_code}" -d a=1 -o resp.json localhost:8000/x',
    "curl -d a=1 http://localhost:8000/x > salida.json 2>&1", "curl --connect-timeout 2.5 -d a=1 localhost/x",
    "curl -X POST [::1]:8080/x -d a=1", "curl -s api.example.com/x", "curl -o pagina.html https://example.com",
    "curl -X POST -d a=1 http://localhost:8080/x && type notas.txt", "wget -q https://example.com/a.zip",
    "rm a.txt", "rm -f informe-r.txt", "rm -Force x", "rm x -ErrorAction SilentlyContinue", "Remove-Item x -Force",
    "docker run --rm -v .:/a node ls -r", "grep -ri hola .", "rmdir /tmp/src", "rmdir build", "del a.txt",
    # «del» como palabra corriente
    'grep "precio del producto" -r src', 'grep -rn "total del" -r .', 'findstr /c:"del" /s *.py',
    # archivos, ramas o textos que se llaman como una orden peligrosa
    "git --no-pager grep push", "git --no-pager show rm", "git -C . log --grep push", 'grep "git" push.py',
    'findstr "kubectl" delete.txt', "solana --keypair deploy.json balance",
    "git reset", "git reset HEAD", "git reset -q", "git reset a.py", "git reset HEAD -- a.py", "git reset decade.txt",
    "git status", "git clean -n","git clean -n -e *.pdf", "git stash push -m wip", "git checkout main",
    "git checkout -b feature/x", "git restore --staged a.py", "git config alias.p push", "git --no-pager diff -- a.py",
    "kubectl -n x get pods", "kubectl --context a logs pod -f", "docker compose -f c.yml up -d", "helm -n a list",
    "terraform -chdir=infra plan", "npm -w pkg test", "npm run test -- --recursive",
    "solana --url localhost transfer X 1", "solana -u l airdrop 2", "solana --url devnet balance",
]


class Permiso(unittest.TestCase):
    def setUp(self):
        carpeta = tempfile.TemporaryDirectory()
        self.addCleanup(carpeta.cleanup)
        self.motivos = []
        self.h = Herramientas(Path(carpeta.name), 4000, confirmar=lambda c, m="": self.motivos.append(m) or False)
        self.h.propios = lambda: {111: "node.exe", 4321: "node.exe"}

    def motivo(self, orden):
        self.motivos.clear()
        self.h._permitido(orden)
        return self.motivos[0] if self.motivos else None

    def test_borrar_escrito_de_otra_forma(self):
        for orden in BORRAN:
            with self.subTest(orden):
                self.assertEqual(self.motivo(orden), DESTRUCTIVO)

    def test_salir_del_equipo_escrito_de_otra_forma(self):
        for orden in SALEN:
            with self.subTest(orden):
                self.assertEqual(self.motivo(orden), EXTERNO)

    def test_lo_corriente_no_pide_permiso(self):
        for orden in [*CORRIENTES, "taskkill /PID 4321 /T /F"]:
            with self.subTest(orden):
                self.assertIsNone(self.motivo(orden))

    def test_se_miran_todos_los_procesos_que_se_cierran(self):
        self.assertEqual(pids_a_cerrar("taskkill /PID 111 /PID 222 /F"), {111, 222})
        self.assertEqual(pids_a_cerrar("Stop-Process -Id 111, 222 -Force"), {111, 222})
        self.assertEqual(pids_a_cerrar("taskkill -F -PID 5 & echo /PID 9"), {5})
        for orden in ("echo x && taskkill /PID 111 /PID 222 /F", "echo x && Stop-Process -Id 111,222"):
            with self.subTest(orden):
                self.assertEqual(self.motivo(orden), AJENO)
        self.assertEqual(self.motivo("taskkill -F -IM node.exe"), POR_NOMBRE)

    def test_cada_orden_encadenada_tiene_su_red(self):
        principal = f"{CRIPTO} — RED PRINCIPAL (mainnet)"
        for orden, esperado in (
            ("solana balance --url localhost && solana transfer X 1 -u m", principal),
            ("solana transfer X 1 -u d && solana transfer X 1 -u m", principal),
            ("solana --url mainnet-beta transfer X 1", principal),
            ("solana -u d airdrop 1", f"{CRIPTO} — red de prueba"),
            ("solana -k k.json --url m config set --url m", CRIPTO_CONFIG),
            ("solana airdrop 2 --url localhost && solana balance", None),
        ):
            with self.subTest(orden):
                self.assertEqual(transaccion(orden), esperado)
        for orden in ("solana transfer X 1 && echo --url localhost",
                      "cast block --rpc-url http://localhost:8545 && cast send 0xA f()"):
            with self.subTest(orden):
                self.assertTrue((transaccion(orden) or "").startswith(CRIPTO))

    def test_una_linea_larga_se_decide_enseguida(self):
        inicio = time.perf_counter()
        for orden in ("git " + "-a +b " * 40 + "x", "kubectl " + "-a b " * 400 + "x", "del " + "/a " * 1000,
                      "curl " + '"a b" ' * 1000):
            self.assertIsNone(self.motivo(orden))
        self.assertLess(time.perf_counter() - inicio, 5)


if __name__ == "__main__":
    unittest.main()
