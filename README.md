# Aura Sentinel

[![Licencia MIT](https://img.shields.io/badge/licencia-MIT-green.svg)](LICENSE)
![Plataforma](https://img.shields.io/badge/plataforma-Windows%2010%20%7C%2011-0078D6.svg)
![Tauri 2](https://img.shields.io/badge/Tauri-2-24C8DB.svg)

IDE de escritorio para Windows con un agente de programación que **se ejecuta en tu equipo**. La interfaz es Tauri
(React + TypeScript) con editor Monaco; el agente, **Agente Local** (carpeta `motor/`), planifica, escribe, ejecuta,
verifica y corrige el código de un proyecto hasta que funciona. El modelo lo sirve en tu ordenador
[Basalt](#el-cerebro-basalt-lm-studio-o-bionic) (el cerebro por defecto en equipos con GPU NVIDIA RTX 40), LM Studio
o Bionic: tu código no se envía a ningún servicio de IA en la nube.

Creado por **Ramón Antonio Burgos Jerez** ([@yemsy26](https://github.com/yemsy26)), Licenciado en Informática.

![Una misión terminada en Aura Sentinel: plan de tres pasos, verificación sin errores y archivos cambiados](docs/mision.png)

*Una misión real en un portátil con una RTX 4060 de 8 GB y 32 GB de RAM, con Qwen3.6 35B A3B servido por Bionic:
el agente propone el plan, el usuario lo aprueba (modo Asistido), escribe el método y su prueba, ejecuta las
pruebas y la tarjeta **Resultado** resume la verificación y los archivos cambiados.*

## Qué necesitas

El rendimiento depende del modelo que uses y del equipo que lo ejecute.

| | Equipo | Qué esperar |
|---|---|---|
| **Recomendado** | GPU NVIDIA RTX 40 con 8 GB de VRAM o más y 32 GB de RAM | Basalt con Qwen4 35B A3B NVFP4: Aura lo instala la primera vez que se abre (32 GB de descarga). Es la configuración en la que se mide y se prueba el agente (RTX 4060 de 8 GB, 32 GB de RAM) |
| **Otro equipo NVIDIA** | GPU de otra serie, o menos de 8 GB de VRAM o de 32 GB de RAM | LM Studio o Bionic con Qwen3.6-35B-A3B u otro modelo con soporte de herramientas. Basalt-Ada solo está hecho para la serie RTX 40 |
| **Equipo más modesto** | 16 GB de RAM o sin GPU NVIDIA | Funciona con un modelo más pequeño con soporte de herramientas: sirve como asistente y para tareas sencillas, pero se equivoca más en proyectos largos y es más lento ([cómo](#equipos-con-menos-memoria)) |

Aura no ofrece resultados iguales con cualquier modelo: la pestaña **Cerebro** y el botón **Probar** del selector dicen
si el modelo elegido sirve en tu equipo y por qué.

## Novedades

| Versión | Qué hay de nuevo |
|---|---|
| 4.13.74 | **Prueba los programas que mueven tus archivos** (sobre archivos inventados) y pulsa los botones de los juegos; ya no pierde la orden si Basalt todavía está cargando. |
| 4.13.73 | **Avisa de las pruebas que borran tus archivos de datos** (`.json`, `.csv` y otros), no solo las bases. |
| 4.13.72 | **Avisa de las pruebas que borran tu base de datos**, también cuando la ruta viene de la app; el modo grande ya no se corta al planificar si la tarjeta de video se queda sin memoria. |
| 4.13.71 | **La misión ya no se corta por falta de memoria**: si la tarjeta de video se llena a media tarea, Aura acorta la conversación y sigue; con Qwen4 aparta esa memoria desde el arranque. |
| 4.13.70 | **Basalt 0.11.0**: **Instalar Basalt** instala la 0.11.0-ada.4 (antes 0.7.2). Con Qwen4 va igual de rápido que antes. |
| 4.13.69 | **Lee páginas con JavaScript**: `web_leer` abre con el navegador las páginas que antes llegaban vacías, y `verificar` avisa de un estado que nada pone en el programa. |
| 4.13.68 | **Base de negocio y una verificación que mira más**: los sistemas de negocio nuevos parten de una base en Flask probada, `verificar` ejecuta en una copia y detecta más fallos, y Aura puede guardar y reutilizar sus propios programas |
| 4.13.67 | **El cierre cuenta lo que cambió de verdad**: el motor mide los archivos creados, modificados o borrados, avisa de lo que no pudo borrar por falta de permiso, y `verificar` envía formularios sin servidor y avisa de fechas en UTC y teléfonos que aceptan «((((» |
| 4.13.66 | **La versión de Python no se afloja**: el motor recuerda lo que exige el proyecto y, si falta, crea un entorno con `uv` en vez de bajar el requisito |
| 4.13.65 | **Cierre honesto**: el motor mide las pruebas, avisa de versiones de Python que no coinciden, de documentos con reglas rotas y de pantallas que dicen «notificado» sin hacerlo |
| 4.13.64 | **Basalt es el cerebro por defecto** (LM Studio y Bionic quedan como alternativa), con primer arranque guiado y mejoras del verificador |
| 4.13.63 | Arreglos para **proyectos grandes** y para que el cierre de una tarea diga lo que quedó sin hacer |
| 4.13.62 | **Análisis de seguridad** como complemento opcional (nuclei, httpx, subfinder, katana, ffuf, sqlmap y nmap en modo detección) |
| 4.13.61 | Casilla **Encender Basalt al abrir Aura** |
| 4.13.60 | **Instalar Basalt** desde la pestaña Cerebro, con cada pieza, su tamaño y su origen a la vista |
| 4.13.59 | Aviso sonoro y notificación de Windows al terminar una misión o cuando el agente pregunta |
| 4.13.57 – 58 | El perfil del usuario ya no se escribe en el proyecto ni se envía al modelo con tu nombre |
| 4.13.53 – 56 | Modos **Asistido** y **Autónomo**; protección reforzada de los archivos que ya existían antes de la tarea |
| 4.13.49 – 52 | Panel de servidores MCP y skills, Ghidra opcional, todos los modelos de Basalt en el selector y arreglos de estabilidad y seguridad |
| 4.13.46 – 48 | Basalt como cerebro opcional, pestaña **Cerebro**, Docker con permiso y rechazo de `git merge` que descartan un lado sin revisarlo |
| 4.13.40 – 45 | Actualización automática desde GitHub, escribir al agente mientras trabaja y varias conversaciones por proyecto |

El detalle de cada versión, incluido lo que **no se ha probado**, está en el [registro de cambios](CHANGELOG.md).

## Instalación en un equipo nuevo

Hay dos formas: el **instalador ya compilado** (lo más sencillo) o **desde el código** con `setup.ps1` (para
desarrollar o compilar tu propia versión). Los requisitos de la [tabla](#requisitos) valen para las dos; Node.js,
Rust y las Build Tools solo hacen falta para compilar.

### Con el instalador (sin compilar)

1. Descarga `AuraSentinel_<versión>_x64-setup.exe` de la
   [última versión publicada](https://github.com/yemsy26/aura-sentinel/releases/latest).
2. Ejecútalo. El instalador no está firmado digitalmente con un certificado de Windows, así que SmartScreen puede
   mostrar «Windows protegió su PC»: pulsa **Más información → Ejecutar de todas formas**. Para comprobar que el
   archivo es el original, compara su huella con la SHA-256 de las notas de la versión:
   `(Get-FileHash .\AuraSentinel_<versión>_x64-setup.exe).Hash`.
3. Se instala en `%LOCALAPPDATA%\AuraSentinel`, sin permisos de administrador.
4. Instala Edge o Chrome si no los tienes. Python no hace falta: si no encuentra `uv` ni Python 3.12, el motor
   descarga `uv` (verificado con su SHA-256) y este trae Python 3.12. El cerebro no lo trae el instalador: es
   Basalt (paso 6) o, si lo prefieres, LM Studio o Bionic.
5. Abre Aura → **Configuración → Motor → Instalar motor**: crea el entorno de Python del motor y pasa sus pruebas.
   No cambia la configuración MCP de Bionic ni de LM Studio. Al terminar, pulsa **Comprobar de nuevo**.
6. **Cerebro.** En un equipo con RTX 40, 8 GB de VRAM y 32 GB de RAM, la primera vez Aura te lleva sola a
   **Configuración → Cerebro** y te propone instalar Basalt: pulsa **Instalar Basalt**, revisa las piezas y confirma.
   Al terminar, Aura lo enciende. Si no quieres Basalt o falla, pulsa **Usar LM Studio**: entonces descarga el modelo
   con `descargar_modelo.bat` (en `%LOCALAPPDATA%\AuraSentinel\motor`) y, con Bionic abierto, ejecuta
   `cargar_modelo.bat` en esa misma carpeta para ajustarlo a tu VRAM. Esos dos `.bat` son solo para LM Studio o
   Bionic.

### Desde el código

Sigue los pasos de [Requisitos](#requisitos), [Instalar](#instalar), [Ajustes de Bionic](#ajustes-de-bionic-recomendados)
y [Arrancar](#arrancar).

#### Requisitos

| Qué | Para qué | Dónde |
|---|---|---|
| Windows 10/11 x64 | | |
| Git | clonar el repositorio, panel Git y herramienta `git` del agente | https://git-scm.com/download/win |
| Node.js 24 LTS o superior | interfaz (Vite, React) | https://nodejs.org/ |
| Rust (toolchain `x86_64-pc-windows-msvc`) | backend de Tauri | https://rustup.rs/ |
| Build Tools de Visual Studio con «Desarrollo para el escritorio con C++» | compilar Rust en Windows | https://visualstudio.microsoft.com/visual-cpp-build-tools/ |
| WebView2 Runtime (viene con Windows 11) | ventana de la app | https://developer.microsoft.com/microsoft-edge/webview2/ |
| `uv` o Python 3.12 (opcional: si faltan, `instalar.bat` descarga `uv` y Python 3.12) | entorno del motor | https://docs.astral.sh/uv/ |
| Basalt (RTX 40; lo instala Aura) o, si no, Bionic o LM Studio | sirve el modelo (puertos Basalt 8088, Bionic 1235, LM Studio 1234) | https://lmstudio.ai/ |
| Edge o Chrome | el agente prueba ahí las páginas web | ya instalado en Windows |
| GPU NVIDIA (recomendado) y ~32 GB de RAM | velocidad del modelo (con menos, ver [Equipos con menos memoria](#equipos-con-menos-memoria)) | |
| ~30 GB libres en disco | modelo y visión 17,7 GB, compilación de Rust ~8 GB, dependencias ~0,5 GB | |

#### Instalar

```powershell
git clone https://github.com/yemsy26/aura-sentinel.git
cd aura-sentinel
powershell -ExecutionPolicy Bypass -File setup.ps1
```

`setup.ps1` se puede repetir (salta lo ya hecho) y no pide permisos de administrador:

1. Comprueba los requisitos de arriba y dice dónde conseguir lo que falte.
2. `npm install` de la interfaz.
3. Instala el motor (`motor\instalar.bat`): crea `motor\.venv`, instala sus dependencias y pasa sus pruebas.
   No toca el MCP de Bionic ni de LM Studio (opcional: `motor\instalar.bat --mcp`).
4. Elige el cerebro. Si la GPU es una RTX 40 con 8 GB de VRAM y 32 GB de RAM, usa **Basalt**: no hace falta LM Studio
   ni descargar nada ahora, porque la primera vez que abras Aura te lleva a **Configuración → Cerebro** para
   instalarlo. En cualquier otro equipo, o con `-LMStudio`, el cerebro es LM Studio o Bionic: descarga y verifica
   el modelo recomendado (`motor\descargar_modelo.bat`: Qwen3.6-35B-A3B UD-Q3_K_XL, 16,8 GB, y su visión, 0,9 GB,
   desde Hugging Face; reanuda si se corta y comprueba el SHA-256).
5. Solo con LM Studio o Bionic, y con Bionic abierto, lo ajusta a tu equipo (`motor\cargar_modelo.bat`): mide la VRAM,
   elige el contexto que cabe y cuántas capas de expertos del modelo van a la RAM/CPU, y aplica los ajustes de chat
   en Bionic.

Opciones: `-Si` (sin preguntas), `-SinModelo` (deja la descarga para después), `-SinVision`, `-LMStudio` (usa LM Studio
o Bionic aunque el equipo admita Basalt).
Qué cambia exactamente en Bionic/LM Studio y cómo deshacerlo: [`motor\LEEME.md`](motor/LEEME.md).

#### Ajustes de Bionic recomendados

Solo si usas Bionic o LM Studio como cerebro; con Basalt no hacen falta.

- Activa su servidor local (puerto 1235; LM Studio usa 1234). Aura usa el que responda.
- Desactiva la voz (Voxtral) si no la usas: ocupa 2-5 GB de VRAM que el modelo aprovecha para el contexto.
- Si acabas de descargar el modelo y Bionic no lo ve, reinícialo y ejecuta `motor\cargar_modelo.bat`.

#### Arrancar

`start.bat`: comprueba qué cerebro responde (Basalt, Bionic o LM Studio; si ninguno, avisa de que Aura enciende
Basalt al abrirse), pone al día las dependencias, libera el puerto 1420 si quedó ocupado por una
ejecución anterior, compila (la primera vez unos minutos) y abre Aura. En **Configuración → Motor** debe salir
«Motor instalado y listo».

### Actualizar

**Con el instalador** (4.13.40 o posterior): Aura busca la versión nueva, la descarga y muestra el aviso
«Aura X ya está descargada»; pulsa **Actualizar** (con una misión en curso el botón espera). La descarga va firmada
y se comprueba antes de instalar. Si cambiaron las dependencias del motor, aparece **Reinstalar motor**; el motor
SAT instalado se pone al día solo al abrir Aura. Desde una versión anterior a la 4.13.40, instala la última a mano
una vez.

**Desde el código:** `git pull` y `start.bat` (instala solo lo que cambió). Si cambiaron las dependencias del motor,
`motor\instalar.bat`.

## El cerebro: Basalt, LM Studio o Bionic

El «cerebro» es el programa que ejecuta el modelo en tu equipo. La barra de estado dice cuál responde
(«Basalt ✓», «Bionic ✓», «LM Studio ✓») o avisa con «Sin cerebro ✗». En **Configuración → Cerebro** se ven la GPU,
la memoria y el disco libre del equipo y se elige cuál usar. Si responden varios, Aura usa el primero de esta
lista: Basalt, Bionic, LM Studio.

**Basalt (por defecto en equipos NVIDIA RTX 40 con 8 GB de VRAM y 32 GB de RAM).** Si tu equipo cumple eso y no
elegiste otra cosa, Basalt es el cerebro propuesto: la primera vez que abres Aura te lleva a **Configuración →
Cerebro** con **Instalar Basalt**, y al terminar lo enciende solo. Si falla, aparece **Usar LM Studio**. Enseña cada
pieza con su tamaño y su origen y pide confirmación antes de descargar: Basalt 0.11.0-ada.4, sus dependencias de
Python, cuBLAS 13 y el modelo Qwen4 35B NVFP4 (32 GB). Las versiones y las huellas SHA-256 están fijas, se puede
cancelar, las descargas continúan donde quedaron y lo que ya estaba instalado no se toca. Si ya tenías una versión
anterior de Basalt, **Instalar Basalt** pone la nueva al lado, sin volver a descargar el modelo, y pasa a usarla (se
instala en `%USERPROFILE%\Basalt`; si la anterior está en otra carpeta, elígela con **Cambiar carpeta**). Si falta
Visual C++ Redistributable, ofrece la página de descarga de Microsoft.

**LM Studio o Bionic (el camino para cualquier otro equipo, o si prefieres otro modelo).** Instálalo, descarga un
modelo con soporte de herramientas (el recomendado es Qwen3.6-35B-A3B, con `motor\descargar_modelo.bat`) y activa su
servidor local; Aura lo detecta. También sirve si quieres probar un modelo distinto del que trae Basalt.

Si prefieres instalar Basalt a mano:

1. Instala lo que Basalt necesita: [uv](https://docs.astral.sh/uv/), Visual C++ Redistributable y cuBLAS 13
   (`cublas64_13.dll` y `cublasLt64_13.dll`, incluidas en CUDA Toolkit 13; también vale copiarlas en `bin\` de Basalt).
2. Descarga Basalt (versión probada, v0.11.0-ada.4) y descomprímelo en una carpeta fija, por ejemplo
   `%USERPROFILE%\Basalt`.
3. Dentro de la carpeta de Basalt instala su entorno de Python (uv baja Python si falta):

   ```powershell
   uv sync --frozen --python 3.12
   ```

4. Descarga el modelo (`.basalt`) desde la lista de la pestaña. Solo **Qwen4 35B A3B NVFP4** (32 GiB) está probado
   con Aura.
5. Elige **Carpeta de Basalt** y **Archivo del modelo**, pulsa **Guardar** y después **Encender Basalt**.

Con la casilla **Encender Basalt al abrir Aura** (encendida de fábrica; se puede apagar), Aura lo enciende al
abrirse si Basalt es el cerebro elegido. Aura no enciende Basalt si hay una misión en curso, si el puerto 8088 está ocupado o si LM Studio
tiene un modelo cargado, y **Apagar Basalt** solo apaga el que ella encendió. Con 8 GB de VRAM no cargues un modelo
en los dos a la vez. Probado únicamente en una RTX 4060 de 8 GB con 32 GB de RAM.

### Equipos con menos memoria

El modelo por defecto (Qwen3.6-35B-A3B) necesita ~32 GB de RAM: parte del modelo se queda en la RAM y el resto
en la GPU. Con 16 GB de RAM o sin GPU NVIDIA, usa un modelo más pequeño con soporte de herramientas (por
ejemplo Qwen3.5 9B, ~6 GB de VRAM con 64K de contexto):

1. Instala sin el modelo grande: `powershell -ExecutionPolicy Bypass -File setup.ps1 -SinModelo`.
2. Descarga el modelo pequeño desde la búsqueda de Bionic / LM Studio.
3. En Aura, elígelo en el selector de la barra superior: se carga ajustado a tu VRAM. Pulsa **Probar** al lado
   para saber si sirve en tu equipo: carga el modelo, le pide crear un archivo con una herramienta y dice si es
   apto, apto con límites (lento, poco contexto, muy comprimido, razona siempre…) o no apto, y por qué.

El agente usa cualquier modelo: con `"modelo": "auto"` en `motor\agente.json` (lo que trae), el que esté cargado o
el que elijas en Aura. Si está cargado con menos de 16K de contexto, lo recarga con el que quepa en tu VRAM. Para
fijar siempre uno, pon su clave (la que muestra el selector) en `"modelo"`.

Los modelos pequeños resuelven tareas sencillas, pero se equivocan más en proyectos largos; las medidas de
VRAM y velocidad de cada modelo están en [`motor\LEEME.md`](motor/LEEME.md).

## La interfaz

- **Barra superior**: carpeta del proyecto (con recientes), paleta `Ctrl+K` (archivos y comandos), modelo
  con su contexto, uso de VRAM y configuración.
- **Lateral**: explorador con marcas **M/A** de lo que cambió o creó el agente en la misión, búsqueda en el
  proyecto, git (rama, cambios, commits), puntos de restauración del agente y sus reglas y lecciones.
- **Editor**: pestañas Monaco; si el agente cambió el archivo, un aviso con `+N −M` líneas, **Ver cambios**
  (editor de diferencias frente a cómo estaba al empezar la misión) y **Deshacer**. **Pedir al agente sobre esto**
  (menú contextual o `Ctrl+Shift+A`) lleva `@archivo (líneas a-b)` de la selección al chat.
- **Panel inferior** (`Ctrl+J`): terminal (comandos en la carpeta del proyecto), problemas de la última
  verificación y de la revisión visual, procesos que dejó el agente (servidores) y vista previa de
  `http://localhost:PUERTO`.
- **Agente**: estado, paso y tiempo, contexto usado, plan con su avance, una tarjeta por paso (con la salida
  y la captura de `ver_pantalla`), confirmación de comandos en línea, misión pendiente, acciones rápidas
  (Verificar, Revisar código, Continuar, Nueva conversación, Anteriores) y `@archivo` en el mensaje. Al terminar,
  la tarjeta **Resultado** resume la verificación, la revisión, la última captura y los archivos cambiados.

![Editor de diferencias con las líneas que añadió el agente](docs/cambios.png)

*Ver cambios: las líneas que añadió el agente frente a cómo estaba el archivo al empezar la misión.*

![Configuración del cerebro: equipo, LM Studio o Bionic frente a Basalt, e instalación de Basalt](docs/cerebro.png)

*Configuración → Cerebro: muestra la GPU, la memoria y el disco del equipo y permite elegir el cerebro.*

## Cómo funcionan las misiones

Cada mensaje del chat lo ejecuta Agente Local (`src-tauri/src/agent.rs`). Aura lanza
`python -m agente <carpeta> --json` y muestra sus pasos, archivos y preguntas en la interfaz.

### Modos de trabajo

- **Asistido** (por defecto): el agente enseña el plan y espera tu aprobación (o tus cambios) antes de tocar nada,
  te pide permiso para lo que lo requiere y puede hacerte preguntas.
- **Autónomo**: trabaja solo, rechaza lo que necesitaría tu permiso y lo lista al final. Pasa de 200 pasos mientras
  haya avance (hasta 600).

Lo que el agente crea durante una tarea puede borrarlo sin pedirte permiso; los archivos que ya existían antes
quedan protegidos. Esa protección reduce el riesgo pero no es un aislamiento completo: conviene tener copia de lo
importante.

### Protocolo y permisos

- Cada evento llega a la interfaz tal cual (`agent-event`): `paso` → tarjeta y plan; `archivos` → el editor
  recarga las pestañas abiertas; `confirmar` → ventana para permitir o bloquear comandos destructivos y lo que
  sale del equipo (ssh, scp, docker push, kubectl, nube, transacciones en blockchain fuera de un nodo local), además
  de `git reset` hacia otra confirmación y abrir Docker Desktop, con el motivo que da el motor; `pregunta` →
  tarjeta «El agente pregunta» con sus opciones y una respuesta libre.
- Las acciones rápidas usan órdenes del protocolo en la misma sesión (`agent_order`): verificar, revisar,
  procesos, detener, restaurar, regla y nuevo.

### Qué sabe hacer

- Planifica, escribe, ejecuta y verifica (Python, web en Edge sin ventana, Java, Rust, Go, .NET, Node/TypeScript,
  Solidity con Foundry o Hardhat, Anchor, Android con Gradle, Flutter, Dockerfile y Compose, .bat), revisa el código
  y no termina con errores. El selector de modelos lista los de Bionic; elegir otro lo carga ajustado a la VRAM.
- **Matemáticas**: no las hace de memoria. `calcular` (SymPy) para cálculo exacto y, si activas el motor
  complementario Sat-hibrido-rust, `resolver_sat` para restricciones y combinatoria, con el resultado comprobado.
- **Blockchain**: contratos EVM (Ethereum, Arbitrum, Base, Optimism, Polygon, BSC, Avalanche) con Foundry o Hardhat,
  programas de Solana con Anchor, clientes y bots, y sistemas MEV (arbitraje entre DEX, liquidaciones, backrun) con
  simulación en un fork local. Desarrolla siempre en un nodo local (anvil, solana-test-validator); enviar
  transacciones o desplegar en otra red pide tu permiso y la ventana dice si es la red principal.
- **Android**: apps en Kotlin con Jetpack Compose o en Flutter. Al crear el proyecto abre Android Studio para que
  instale los componentes del SDK que falten (las licencias las aceptas tú), compila el APK con Gradle, explica los
  fallos típicos (SDK, plataforma, Java, Gradle) y lo instala en el móvil o el emulador con `adb`.
- **Escritorio**: apps con Tauri 2 (Rust y una interfaz web); `verificar` compila el backend y avisa de lo que
  compila pero no funciona (sin ventana, sin icono, comandos sin registrar).
- **Bases de datos**: PostgreSQL, MySQL, MongoDB, Redis o SQLite en Docker, migraciones y varias bases a la vez.
  Conectarse a una base de otra máquina o borrar datos pide tu permiso.
- **Aprende**: si no sabe algo, lo investiga, lo prueba con `experimentar` fuera del proyecto y guarda la receta que
  funcionó con `aprender(leccion, tema)`; la próxima vez aparece en su guía de ese tema.
- **Sistemas grandes**: para cambios en todos los módulos (p. ej. añadir un idioma), el modo grande (`/grande`) divide
  el trabajo en partes de hasta 15 archivos, hace cada una con el contexto limpio, la verifica y la guarda en un commit
  local. `mapa` le da la estructura del repositorio sin leerlo entero y `verificar` comprueba que no falten
  traducciones. Detalle en [`motor/LEEME.md`](motor/LEEME.md#sistemas-grandes-y-cambios-transversales-modo-grande).
- **Puedes escribirle mientras trabaja** para corregirlo: lo lee antes de su siguiente paso y no da la tarea por
  terminada con un mensaje sin leer.
- **Varias conversaciones por proyecto:** «Nueva conversación» guarda la actual y **Anteriores** la reabre (el agente
  recibe un resumen corto con tu primer mensaje). Se guardan en los datos de la aplicación: si mueves la carpeta del
  proyecto, la lista no aparece. Cancelar detiene el agente y todo lo que lanzó.
- Si una misión queda a medias (plan con pasos sin marcar en `.agente/plan.md`), al abrir la app aparece
  **Reanudar**; descartarla aparta ese plan.
- Al terminar una misión o cuando el agente pregunta, suena un aviso y, si la ventana no está al frente, sale una
  notificación de Windows.
- El perfil del usuario (país e idioma) se guarda fuera del proyecto. El nombre no se envía al modelo.

Aura busca el motor en este orden: `AGENTE_LOCAL_DIR`, la carpeta guardada en Configuración → Motor
(`motor.json`), `motor\` del repositorio, `motor\` dentro de la app instalada y, por compatibilidad, `%USERPROFILE%\AgenteLocal`.
Usa la primera que esté instalada; si ninguna lo está, ofrece instalar la primera que encuentre.

## Motores complementarios

Capacidades opcionales que amplían al agente. Se gestionan en **Configuración → Motor → Motores complementarios**
(o con `motor\.venv\Scripts\python.exe -m agente.complementos` `listar`, `activar ID`, `desactivar ID`). Salvo
`stratum`, Aura no los incluye: al activarlos descarga cada herramienta de su origen y comprueba su SHA-256; si
desactivas uno, reinstalar no lo vuelve a activar.

| Complemento | Qué aporta | Origen |
| --- | --- | --- |
| `sat-hibrido` (Sat-hibrido-rust), predeterminado | Resolvedor SAT y de restricciones lineales (CDCL con paridad GF(2), congruencia y ruptura de simetrías). Añade la herramienta `resolver_sat`: sudokus, horarios, coloreado, asignaciones y optimización con coste (`.opb`), con la solución comprobada contra el archivo | [yemsy26/Sat-hibrido-rust](https://github.com/yemsy26/Sat-hibrido-rust) |
| `stratum` (opcional, apagado, experimental) | Memoria del texto exacto de la sesión: guarda lo que leen las herramientas y lo devuelve con `recordar`, sin releer. Solo CPU; no descarga nada. Se nota al reabrir Aura. Aún no se ha medido cuánto ayuda | Incluido en Aura: [yemsy26/Stratum-KV](https://github.com/yemsy26/Stratum-KV) |
| `ghidra` (opcional) | Descompila y analiza binarios mediante [pyghidra-mcp](https://github.com/clearbluejar/pyghidra-mcp). Descarga unos 710 MB (Ghidra y JDK 25) | Terceros |
| `seguridad` (opcional) | Análisis de seguridad con nuclei, httpx, subfinder, katana, ffuf, sqlmap y nmap (este solo en modo detección), expuestos como servidor MCP propio. Descarga unos 103 MB | Terceros |

Sat-hibrido-rust usa [Chronos-VFS](https://github.com/yemsy26/Chronos-VFS) (anillo en memoria y compresión zstd para
las trazas de prueba del resolvedor); no se activa por separado porque no añade ninguna herramienta al agente. Se
descarga la versión fijada en el catálogo (v0.2.5: 2 MB, solo CPU, no usa VRAM) y, antes de activarla, Aura comprueba
que resuelve tres problemas conocidos. Queda en `motor\complementos\` (fuera de git); `AGENTE_SAT` permite usar otro
`motor.exe`.

> **Úsalos solo con equipos, redes y programas que sean tuyos o para los que tengas permiso expreso.** Ghidra y el
> análisis de seguridad pueden causar daño o ser ilegales si se dirigen a sistemas ajenos. En programas de
> recompensas, lee y respeta el alcance y las reglas publicados de cada uno antes de lanzar nada.

**Servidores MCP y skills:** en **Configuración → Motor** se listan, añaden, activan y quitan. Un servidor en modo
automático solo se ofrece cuando la orden lo pide.

Para añadir otro motor: una entrada en `CATALOGO` de `motor/agente/complementos.py` con su repositorio, el nombre del
archivo y el binario publicados, cómo comprobarlo y la herramienta del agente que lo usa.

## Desarrollo

### Verificación

```sh
npm test
```

Comprueba los tipos (TypeScript), ejecuta las pruebas de interfaz con Vitest (simulan el puente de Tauri) y
las pruebas Rust. Las del motor: `motor\.venv\Scripts\python.exe -m unittest discover -s motor\tests`
(desde `motor\`). No sustituyen una prueba visual en WebView2 ni una misión con un modelo real.

Si el lanzador `npm` de Windows falla buscando `npm-cli.js` en otra instalación:

```powershell
node "C:\Program Files\nodejs\node_modules\npm\bin\npm-cli.js" test
```

No copies carpetas `target` entre ubicaciones del proyecto: conservan rutas absolutas.

### Misión real sin ventana

`cargo build --manifest-path src-tauri/Cargo.toml --bin aura-diagnostics` y después
`aura-diagnostics.exe --diagnose-mission job.json`, con `workspace` (ruta absoluta), `prompt` y, si quieres,
`model` (clave de Bionic). Ejecuta el motor real y modifica esa carpeta. Guarda los eventos en
`.aura/diagnostic-events.jsonl` y el resultado en `.aura/diagnostic-result.json`; termina con código 0 solo
si la misión acaba en `FINISH`.

### Generar el instalador (.exe)

```sh
npm run tauri build
```

Deja `AuraSentinel_<versión>_x64-setup.exe` (NSIS, por usuario, sin administrador) y un `.msi` en
`src-tauri\target\release\bundle\` (o en `%CARGO_TARGET_DIR%\release\bundle\`). El instalador incluye el motor:
la primera vez, **Configuración → Motor → Instalar motor** crea su entorno de Python (si falta, descarga `uv` y
Python 3.12). El modelo se instala aparte (`descargar_modelo.bat` dentro de la carpeta `motor` de la app, o desde
LM Studio).

Usa el **`setup.exe`**: instala en `%LOCALAPPDATA%\AuraSentinel`, donde el motor puede crear su `.venv`. El `.msi`
instala en `Program Files` y ahí «Instalar motor» solo funciona ejecutándolo como administrador. Desinstalar no
borra tu perfil ni tus proyectos (tampoco el `.venv` del motor: bórralo a mano si quieres). Identificador de la app:
`com.yemsy.aurasentinel`.

### Estructura

- `setup.ps1`: instalación completa en un equipo nuevo; `start.bat`: arranque diario (con
  `scripts\preparar-inicio.ps1`).
- `motor/`: Agente Local (Python): el agente, sus pruebas, el instalador, la descarga del modelo y el ajuste a la
  VRAM. Su guía: [`motor/LEEME.md`](motor/LEEME.md); cómo está organizado por dentro:
  [`motor/ARQUITECTURA.md`](motor/ARQUITECTURA.md). Los complementos activados quedan en `motor/complementos/`.
- `bench/`: banco de misiones con jueces para medir el agente y radar mensual de modelos y motores
  ([`bench/README.md`](bench/README.md)).
- `src/`: interfaz React. `App.tsx` (estado y conexiones), `components/` (barras, lateral, editor, panel
  inferior, agente, diálogos) y `lib/` (comandos de Tauri tipados, estado del agente, Monaco y utilidades).
- `src-tauri/src/`: `lib.rs` (inicialización y comandos), `agent.rs` (proceso de Agente Local, eventos, modelos,
  misiones pendientes), `brain.rs` (pestaña Cerebro: equipo, instalación y arranque de Basalt), `workspace.rs`
  (árbol de archivos, editor e historial del chat), `ide.rs` (CPU/RAM/VRAM, git, puntos de restauración, capturas,
  búsqueda, terminal y la copia del proyecto al empezar cada misión, base de «Ver cambios»), `conversations.rs`,
  `ask_user.rs`, `user_profile.rs`, `updater.rs` y `diagnostics.rs` (misión real sin ventana, `aura-diagnostics`).

## Si algo falla

| Síntoma | Solución |
|---|---|
| «Port 1420 is already in use» | `start.bat` ya cierra el servidor viejo de Aura; si es otro programa, te dice cuál cerrar |
| «Aura ya está abierta» al compilar | cierra la ventana de Aura y vuelve a ejecutar `start.bat` |
| «falta instalarlo (su entorno de Python)» | Configuración → Motor → Instalar motor, o `setup.ps1` |
| «Sin cerebro ✗» o «No responde ningún servidor (Basalt :8088 / Bionic :1235 / LM Studio :1234)» | enciende Basalt en Configuración → Cerebro (o instálalo ahí), o abre Bionic o LM Studio y activa su servidor local |
| Basalt no sirve en mi equipo o no quiero instalarlo | en Configuración → Cerebro pulsa **Usar LM Studio**, o ejecuta `setup.ps1 -LMStudio` |
| Basalt no enciende | pulsa **Ver por qué**; revisa Python 3.12, Visual C++ Redistributable, cuBLAS 13 y las dos rutas guardadas en Configuración → Cerebro |
| Moviste la carpeta de Basalt o el modelo | elige las rutas nuevas y pulsa **Guardar**; en la carpeta de Basalt, `py -3.12 -m venv .venv` rehace las rutas del entorno |
| El modelo no aparece en la barra superior | reinicia Bionic tras la descarga y ejecuta `motor\cargar_modelo.bat` |
| «Docker está instalado pero NO en marcha» | permite que el agente abra Docker Desktop cuando lo pida, o ábrelo tú y pide que vuelva a verificar |
| El agente pide permiso para `ssh`, `scp`, `docker push`, `kubectl`… | es lo que sale de tu equipo: permítelo solo si es el servidor que le indicaste |
| El agente pide permiso para `solana transfer`, `forge script --broadcast`, `anchor deploy`… | es una transacción en blockchain: si la ventana dice RED PRINCIPAL mueve fondos reales; para probar, pide que use un nodo local (anvil, solana-test-validator) |
| «El resolvedor SAT es un motor complementario y no está activado» | Configuración → Motor → Motores complementarios → Activar |
| «Faltan licencias del SDK» al compilar para Android | acéptalas en Android Studio (SDK Manager) y pide al agente que vuelva a verificar |
| Va muy lento o se queda sin memoria | desactiva la voz de Bionic; `motor\vision.bat off` libera ~0,9 GB; `motor\cargar_modelo.bat --remedir` |

Registro del motor: `%TEMP%\aura_agente_local.log`.

Para depurar la interfaz de la versión instalada, arráncala con
`WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS=--remote-debugging-port=9333` y abre `edge://inspect`: Aura añade sus
opciones (WebView2 sin GPU, para dejar la VRAM al modelo) a las que pongas.

## Contribuir

Las propuestas y los reportes de fallos son bienvenidos. Antes de abrir un *pull request*, lee la
[guía de contribución](.github/CONTRIBUTING.md) y el [código de conducta](.github/CODE_OF_CONDUCT.md). Los fallos de
seguridad se comunican en privado, como indica la [política de seguridad](.github/SECURITY.md).

## Autor

**Ramón Antonio Burgos Jerez** (alias **yemsy26**), Licenciado en Informática. Creador y responsable de Aura Sentinel
y de su motor, Agente Local. GitHub: [@yemsy26](https://github.com/yemsy26).

## Licencia

Aura Sentinel se distribuye bajo la [licencia MIT](LICENSE). © 2026 Ramón Antonio Burgos Jerez.

Las dependencias (Tauri, React, Monaco Editor y los paquetes de Python del motor) mantienen sus propias licencias.
Los modelos de lenguaje no forman parte del repositorio: se descargan aparte y se rigen por la licencia publicada en
su página de Hugging Face.
