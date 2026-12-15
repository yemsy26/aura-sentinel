# Agente Local (motor de Aura Sentinel)

Agente de programación 100 % local para Basalt, Bionic o LM Studio: planifica, escribe, ejecuta, verifica (tests, web en
Edge sin ventana, juegos pygame, capturas de pantalla) y corrige hasta que funciona. Es el motor de las misiones de
Aura Sentinel (carpeta `motor/` del repositorio) y también se usa solo, en consola o como MCP. Funciona con cualquier
modelo con tool-calling: `agente.json` viene con `"modelo": "auto"` (el cargado o el elegido en Aura). En un equipo
con RTX 40 el cerebro por defecto es [Basalt](#basalt-como-servidor) con Qwen4 35B A3B NVFP4; para cualquier otro
equipo, el recomendado en LM Studio o Bionic es **Qwen3.6-35B-A3B UD-Q3_K_XL** (MoE) con visión. Ambos, probados en
una RTX 4060 de 8 GB con 32 GB de RAM. `python -m agente --probar-modelo CLAVE` (el botón **Probar** de Aura) dice si otro modelo sirve y por qué.
Con cada modelo el motor lee su ficha en Bionic/LM Studio: solo apaga el razonamiento si se puede, avisa si no está
entrenado para herramientas o está muy comprimido, recarga con 16K de contexto como mínimo y entiende las llamadas
que escriben como texto Qwen, Mistral, Llama, Gemma o en JSON suelto.

## Instalación (en este o en otro equipo)

Lo más sencillo es `setup.ps1` en la raíz del repositorio: hace todo lo de abajo. A mano, desde esta carpeta
(los pasos 2 a 5 son solo para LM Studio o Bionic; con Basalt, Aura instala su modelo en **Configuración →
Cerebro**):

1. `instalar.bat`: crea `.venv` con Python 3.12 e instala las versiones exactas de `requisitos.txt` (`mcp`, `ruff`,
   `vulture`, `playwright`...). Usa `uv` aunque no esté en el PATH; si no hay, descarga `uv` 0.13.0 de su
   repositorio (solo lo usa si cuadra su SHA-256) y `uv` trae Python 3.12 si falta. Sin conexión a GitHub, usa
   `py -3.12` o `python`. `playwright` usa el Edge o Chrome del equipo (no descarga navegadores). Después pasa las
   pruebas. El MCP solo se registra con `instalar.bat --mcp`.
2. `descargar_modelo.bat`: baja de Hugging Face (`unsloth/Qwen3.6-35B-A3B-GGUF`) el modelo (16,8 GB) y su visión
   (`mmproj-F16.gguf`, 0,9 GB) a la carpeta de modelos de LM Studio. Reanuda si se corta y comprueba el SHA-256
   publicado; si ya están y cuadran, no baja nada. `--sin-vision` omite la visión.
3. Abre Bionic (o LM Studio con su servidor local activo) para que vea el modelo.
4. `cargar_modelo.bat`: mide tu VRAM y deja el modelo cargado con el mayor contexto que cabe (ver más abajo).
5. `.venv\Scripts\python.exe -m agente.instalar --configurar-modelo auto`: ajustes de chat del modelo en Bionic.

Requisitos: Windows 10/11, Python 3.11+ o `uv`, Basalt (RTX 40; lo instala Aura) o Bionic o LM Studio, Edge o Chrome. Con GPU NVIDIA va mucho más
rápido; el MoE necesita ~10 GB de RAM libre para sus expertos.

## Qué cambia en Bionic / LM Studio (y cómo deshacerlo)

Todo lo que se toca guarda antes una copia `.bak` junto al original (y no la pisa si ya existe).

| Qué | Dónde (`%USERPROFILE%\.lmstudio\...`) | Lo hace |
|---|---|---|
| MCP `agente-local` (este motor como herramienta del chat) | `mcp.json` y `apps\bionic\.internal\ng-mcp.json` | solo `instalar.bat --mcp` |
| `bionic-core` desactivado (duplica las herramientas del agente) | `apps\bionic\.internal\ng-mcp.json` | solo `instalar.bat --mcp --desactivar-bionic-core` |
| Carga del modelo: contexto medido, caché KV q8_0, flash attention, 1 sesión, sin mlock, 8 puntos de caché y, en MoE, cuántas capas de expertos van a la RAM/CPU | `apps\bionic\.internal\user-concrete-model-default-config\<repo>\<gguf>.json` | `cargar_modelo.bat` (en cada carga) |
| Chat: muestreo recomendado, razonamiento máx. 2048 tokens y, con `--mcp`, prompt de sistema del MCP | el mismo archivo | `agente.instalar --configurar-modelo` |
| Visión apagada/encendida (aparta o devuelve el `mmproj`) | `models\...` ↔ `mmproj-desactivados\...` | `vision.bat off` / `on` |

Deshacer: restaura los `.bak` (con Bionic cerrado) y borra la entrada `agente-local` de los dos JSON del MCP. Las
medidas de VRAM se guardan aquí en `.cache_modelos.json` (de cada equipo; `cargar_modelo.bat --remedir` las rehace).

## Uso rápido

| Archivo | Para qué |
|---|---|
| `instalar.bat` | Crea `.venv` y pasa las pruebas; con `--mcp` registra además `agente-local` en Bionic y LM Studio |
| `descargar_modelo.bat` | Descarga y verifica el modelo de `agente.json` y su visión |
| `cargar_modelo.bat` | Carga el modelo con el **mayor contexto que cabe en tu VRAM libre** (sin desbordar a RAM compartida) |
| `agente.bat "C:\ruta\proyecto"` | Abre el agente en esa carpeta (consola interactiva) |
| `probar.bat` | Pruebas internas + prueba real: el modelo crea un proyecto y se verifica que sus tests pasan |
| `vision.bat off` / `on` | Quita/restaura el proyector de visión (mmproj): libera ~0,9 GB de VRAM |

Dentro del agente: escribe la tarea. Comandos: `/plan`, `/contexto`, `/nuevo`, `/salir`. Texto largo: entre `"""`.
Tarea única sin consola: `agente.bat "C:\proyecto" --tarea "crea ..."`.

## Cómo reparte el modelo entre VRAM y RAM (medido en una RTX 4060 de 8 GB)

| Qué ocupa VRAM | MiB |
|---|---|
| Bionic con la voz Voxtral cargada | **2069** (crece hasta ~5600): desactívala en Bionic si no la usas |
| Qwen3.5 9B con visión (mmproj) | 5741 fijos + 22 por cada 1K de contexto |
| Qwen3.5 9B sin visión | 4500 fijos + 21 por cada 1K de contexto |
| Qwen3.6-35B-A3B (sin expertos) con visión | 3685 fijos + 18,5 por cada 1K de contexto |
| Techo útil en Windows (WDDM) | total − ~300 |

Si se pasa del techo, Windows desborda a RAM compartida y todo va muy lento; por eso `cargar_modelo.bat` mide antes
y elige el contexto que cabe (entre 8K y 64K, `agente.json` → `carga`).

Ajustes aplicados al cargar: GPU completa, caché KV **q8_0**, flash attention, **1 sola sesión paralela**
(las sesiones extra reservan memoria que el agente no usa), **sin mlock** (no bloquea en RAM una copia entera
del modelo) y **8 puntos de restauración** de caché en vez de 32 (cada uno guarda estado en RAM).
Con el 9B el servidor pasa de ~14 GB de RAM a ~7 GB recién cargado.

### Modelos MoE (p. ej. Qwen3.6-35B-A3B)

`cargar_modelo.bat` los detecta leyendo el GGUF: pone atención y caché en la GPU, elige el contexto como con
cualquier modelo y llena la VRAM que sobra con los expertos de las últimas capas; el resto va a la CPU
(`--n-cpu-moe`). Usa lotes de 2048 (el prompt se procesa ~2× más rápido con expertos en CPU).
Medido con voz OFF:

| Modelo | Contexto | Colocación | VRAM | Prompt | Generación |
|---|---|---|---|---|---|
| Qwen3.5 9B Q3_K_XL | 64K | todo en GPU | 5893 MiB | 1982 tok/s | 39,7 tok/s |
| Qwen3.6-35B-A3B UD-Q3_K_XL | 64K | expertos de 30/40 capas en CPU | 7071 MiB | 911 tok/s | 29,0 tok/s |
| Qwen3.6-35B-A3B UD-Q3_K_XL **con visión** | 64K | expertos de 33/40 capas en CPU | 7183 MiB | 800 tok/s | 27,4 tok/s |

El MoE terminó el juego de naves de prueba (verificado y 16/16 comprobaciones funcionales); el 9B no lo logró
en 7 intentos. Es el modelo de `agente.json`: `cargar_modelo.bat` lo carga así (16,8 GB en disco; sus expertos usan ~10 GB de RAM).
El GGUF se abre con mmap: la primera vez los expertos que van a la CPU se leen del disco (las primeras respuestas
van más lentas: se midió 13 tok/s en frío y 29 tok/s después) y luego quedan en la caché de RAM de Windows. Sin mlock,
Windows puede liberar esa RAM si otro programa la necesita, en vez de bloquear una copia entera del modelo.

## Cómo evita gastar tokens y perderse (no depende del modelo)

- **Método fijo**: entender → `plan` → construir → instalar (`.venv`) → probar → `crear_bat` → `terminar`.
- **Puerta de verificación**: `terminar` se rechaza si modificó archivos y no ejecutó nada con éxito después,
  o si quedan pasos del plan sin marcar.
- **Razonamiento solo cuando sirve** (`razonamiento: auto`): piensa al planificar y tras un error; el resto de pasos
  van sin `<think>` (en una tarea de 20 pasos ahorra miles de tokens).
- **Presupuesto de contexto**: salidas recortadas (conserva el final, donde están los errores); al 60 % se acortan
  resultados viejos y contenidos ya escritos en disco; si no basta, el modelo resume y sigue con TAREA + RESUMEN + PLAN.
- **Anti-bucles**: avisa a la 3ª llamada idéntica y se detiene a la 5ª. Si responde sin actuar con pasos pendientes, se le empuja a seguir.
- **Robustez**: corrige tipos mal enviados (`"3"`, `"true"`), entiende llamadas escritas como texto (`<tool_call>`),
  valida sintaxis de `.py`/`.json` al escribir, `editar` tolera diferencias de sangría. Cada comando va en un trabajo de
  Windows (Job Object): en un timeout, con `procesos detener` o al cerrar el motor se cierran sus procesos y nada más.
- Registro de cada paso en `<proyecto>\.agente\registro.log`; plan en `.agente\plan.md`; resumen final en `.agente\resumen.md`.

## Sistemas grandes y cambios transversales (modo grande)

Para mandatos que tocan todo un repositorio grande (p. ej. «añade inglés a toda la app») sin que el modelo pierda el hilo
ni encadene compactaciones. Los mandatos normales siguen el camino de siempre.

- **Cuándo entra**: si el mandato empieza por `/grande` o dice «modo grande», o automáticamente si el repo es grande
  (≥ 25 archivos de código o ≥ 120 KB) y el mandato es transversal («en todos los módulos», «toda la app», «añade/traduce
  a inglés», «i18n»...).
- **`mapa`**: en repos grandes el agente tiene la herramienta `mapa` (módulos, archivos, líneas y clases/funciones de
  primer nivel) en vez de listar y leer a ciegas. Se genera en Python, sin el modelo, con caché en `.agente\mapa.json`
  que solo vuelve a analizar lo que cambió (50.000 líneas: ~0,3 s en frío y milisegundos después). En repos pequeños no
  se ofrece, así que la petición al modelo no cambia; una vez ofrecida no se retira (no rompe la caché de prompt).
- **Plan por partes**: en un contexto limpio y solo leyendo, el modelo divide el trabajo por módulos (15 archivos como
  máximo por parte, cada una con su criterio de terminado y su prueba) y fija unas convenciones comunes. Lee
  `ARQUITECTURA.md` y `CONVENCIONES.md` (en la raíz o en `docs\`) si existen.
- **Cada parte en un contexto LIMPIO** (la parte, la tarea, el plan, las convenciones, lo hecho antes y el mapa del
  módulo) con el bucle normal; después, verificación (los errores que ya había antes de empezar no cuentan), commit local
  «Parte k/N: ...» solo con lo que cambió en la parte y estado en `.agente\grande.json`. Si una parte falla, un
  reintento limpio; si vuelve a fallar se detiene y explica. Al final, verificación estricta y, si hace falta, una parte
  de cierre.
- **Reanudar**: tras cerrar Aura, «continúa» retoma la primera parte pendiente (solo en el mismo equipo y carpeta: un
  plan que llegue con una carpeta copiada o descargada no se usa). Sin repositorio git se crea uno local (con un commit
  del estado inicial); dentro de otro repositorio no hace commits. Nunca hace `push`.

## Herramientas

`plan`, `paso_hecho`, `listar`, `leer`, `buscar`, `escribir` (con `anadir=true` para archivos largos por partes), `editar`, `ejecutar` (con `fondo=true` para servidores;
crear un venv o `pip`/`npm`/`uv install` tiene siempre al menos 300 s para no dejar el entorno a medias),
`procesos`, `crear_bat`, `web_buscar` (DuckDuckGo, Bing de respaldo), `web_leer`, `investigar`, `guia`, `version`,
`calcular`, `resolver_sat`, `experimentar`, `abrir_android_studio`, `verificar`, `revisar`, `aprender`, `preguntar`,
`mapa` (solo en repos grandes), `terminar`.
`calcular(codigo)` hace cálculo exacto con SymPy (ecuaciones, derivadas, integrales, límites, matrices, primos, decimales
con la precisión pedida) en un proceso aparte y con tiempo límite. Solo calcula: rechaza importar módulos del sistema,
abrir archivos, `eval`/`exec` y atributos internos.
`resolver_sat(archivo)` resuelve una fórmula DIMACS CNF o un `.opb` (restricciones lineales, con `min:` para optimizar)
con el motor complementario [Sat-hibrido-rust](https://github.com/yemsy26/Sat-hibrido-rust) (CDCL, paridad GF(2),
congruencia y ruptura de simetrías) y comprueba la solución contra el archivo antes de darla por buena. Para sudokus, horarios, coloreado o
asignaciones, el agente codifica el problema con un script, lo resuelve y comprueba la solución decodificada (guía
`matematicas`). Es un motor complementario predeterminado: `instalar.bat` lo activa (descarga su versión
publicada con la SHA-256 comprobada) salvo que lo hayas desactivado
(`.venv\Scripts\python.exe -m agente.complementos desactivar sat-hibrido`); sin él, el agente usa python-sat en el
proyecto.
`experimentar(codigo, lenguaje)` prueba una API o una idea en `.agente\experimento` (python, node, powershell o bat),
sin dejar archivos en el proyecto. `aprender(leccion, tema)` guarda la receta que funcionó en `aprendido\<tema>.md` y
`guia(tema)` la añade a la guía del tema en las tareas siguientes.
`abrir_android_studio(ruta)` abre el proyecto en Android Studio para que sincronice Gradle e instale lo que falte del
SDK (las licencias las acepta el usuario).
`preguntar(pregunta, opciones)` pide un dato imprescindible o una decisión al usuario (2-5 opciones y respuesta libre)
y espera la respuesta; como mucho 3 veces por tarea. Sin usuario (MCP, `--tarea`), el agente decide y lo explica.
`ver_pantalla` captura la página (`.html` o `http://localhost:PUERTO`) o el juego pygame y señala texto cortado,
elementos fuera de pantalla o pantalla en negro; si el modelo cargado ve imágenes, la juzga él con su
`mmproj-F16.gguf` (Qwen3.6: 6-7 s por captura). Su juicio es indulgente: puede dar OK a un título tapado por
figuras 3D; una lista de comprobación con razonamiento no lo arregló de forma fiable (probado con varias muestras).
Por eso marca sin modelo el texto sobre fondo cargado (letras que se confunden con lo de detrás, líneas o una figura de
canvas/svg tapando parte de un título; con canvas o vídeo detrás mira 4 instantes y guarda la captura del peor).
Con el mmproj el MoE sigue en 64K de contexto: 7183 MiB, expertos de 33/40 capas en CPU, 800/27,4 tok/s (antes 911/29,0).
`git`: estado, diff, log, commit local (sin repositorio, lo crea) y rama; nunca `push`; lo destructivo (`reset --hard`...) pide confirmación.

## Cómo detecta que algo está mal (como los agentes avanzados)

1. **Al escribir cada archivo**: sintaxis + lint inmediato (`.py` con ruff: nombres sin definir, variables sin usar;
   `.js` con `node --check`; `.go` con `gofmt -e`; `.rs` con rustfmt; `.html` referencias rotas; `.bat` archivos que
   no existen y `npm`/`npx` sin `call` (el .bat terminaría ahí); Dockerfile; tabuladores en YAML). Avisa si el archivo lleva una credencial escrita (clave, token).
2. **`verificar`** (y automático antes de terminar):
   - **Código ajeno**: solo ejecuta pruebas, programas, navegador o compiladores si la tarea cambió código o si Aura escribió
     la mayoría del proyecto (80 % o más). Si no (una auditoría de un repositorio clonado), analiza leyendo y lo dice.
     Cambiar un archivo de un repositorio ajeno vuelve a ejecutar toda su batería.
     Mientras no se cambie, los errores que ya tenía antes de la primera escritura de la tarea salen aparte (PREEXISTENTES
     DEL CÓDIGO: hallazgos para el informe) y no impiden terminar; los que la tarea introduzca (en un README, en las
     traducciones) sí cuentan. No se detecta lo que se cambie solo con órdenes de `ejecutar`.
   - Python: ruff, **vulture** (funciones/métodos que nunca se llaman = lógica sin conectar), tests (y detecta tests
     falsos que no importan el proyecto), ejecución del programa.
   - **pygame**: juega 3 partidas sin ventana con teclas aleatorias, reloj acelerado (minutos de juego en segundos) y
     semillas fijas (reproducible): excepciones (p. ej. choques que dejan la nave en `None`), coste por frame, si la
     pantalla cambia y si el juego se cierra.
   - Clases y funciones que **nunca se usan** cuentan como ERROR (en código generado casi siempre es una pieza sin
     conectar: p. ej. una clase `Jugador` que nunca se crea deja el juego sin nave). Las decoradas (rutas Flask) no.
   - **HTML/JS**: lo abre en **Edge sin ventana**: errores de consola/JS, 404, ids inexistentes, canvas vacío,
     si anima y si reacciona al teclado/ratón; capturas en `.agente\capturas\`.
   - **Java**: `javac -Xlint` con línea de cada error y ejecución del `main` (o `mvn test` si hay Maven).
   - **Rust**: `cargo build --all-targets` (errores y avisos con archivo:línea), `cargo test` y avisos de clippy.
   - **Go**: `go vet ./...` (compila y detecta fallos típicos), `go test ./...` y aviso si falta `gofmt`.
   - **.NET**: `dotnet build` con archivo:línea de cada error y `dotnet test` en los proyectos de pruebas.
   - **Node/TypeScript**: dependencias instaladas, `tsc --noEmit`, `npm run build` si existe y `npm test`.
   - **Solidity**: `forge build` y `forge test` (foundry.toml) o `npx hardhat compile` y `test`, con archivo:línea de
     cada error y el nombre de cada test que falla. **Anchor**: `anchor build` (avisa si la versión de Anchor no casa
     con la CLI de Solana) y `anchor test` solo si `Anchor.toml` apunta a Localnet.
   - **Android**: `gradlew.bat assembleDebug` y `testDebugUnitTest`, con errores de Kotlin, Java y recursos con
     archivo:línea y explicación de los fallos típicos (SDK, licencias, plataforma no instalada, Java, Gradle,
     repositorios). Si falta el wrapper, da el comando con el Gradle que ya hay en el equipo.
   - **Flutter/Dart**: `flutter pub get`, `flutter analyze`, `flutter test` y `flutter build apk --debug`.
   - **Tauri 2** (con `tauri.conf.json`): el backend se compila como Rust y además se revisa que haya ventana
     (`app.windows`), `build.rs`, `identifier`, `icons/icon.ico`, `frontendDist`, que cada `#[tauri::command]` esté en
     `generate_handler!` y cada `invoke("x")` del frontend tenga su comando, que no se use la API de Tauri 1 y que el
     uso de CPU no se lea de un `System` recién creado. Si todo eso está bien, **abre la app de verdad** unos segundos
     (el `.exe` de `cargo build` con `dist/` servido en `devUrl`): qué se ve en su ventana, errores de su consola y
     captura. `ver_pantalla` sin ruta enseña esa ventana, no el frontend en un navegador (allí `invoke` no existe).
   - **Docker**: revisa el Dockerfile (versión fija de la imagen, `COPY` de archivos que no existen, credenciales en
     `ENV`/`ARG`, usuario sin privilegios, `.dockerignore`), valida `compose.yaml` y, con Docker en marcha, construye
     la imagen. Con Docker Desktop cerrado pide permiso para abrirlo; si no puede, lo dice.
   - **YAML**: tabuladores (no válidos en YAML) en manifiestos y workflows.
   - **Idiomas** (solo si el proyecto tiene archivos de idioma: JSON plano, anidado o por espacio de nombres, `.arb`,
     `.po`, YAML, `strings.xml` de Android, `.resx` o un `i18n.js`/`textos.py` con un objeto por idioma): claves que
     faltan en un idioma, textos vacíos, marcadores distintos (`{nombre}`, `%s`), claves que usa el código (`t("x.y")`,
     `data-i18n`, `R.string.x`...) y no existen, e idiomas copiados sin traducir (≥ 30 % de textos idénticos).
   - Si falta la herramienta de un lenguaje (cargo, go, dotnet, npm, docker), el informe dice dónde instalarla.
3. **`revisar`** (automático una vez antes de terminar): el modelo revisa en un contexto limpio cada requisito contra
   el código, con número de línea. Con tu juego de naves detectó: `hits` sin efecto, `show_menu`/`reset` nunca
   llamados, pausa inexistente y test falso.
4. **Puertas de conducta**: no puede terminar con errores de verificación, revisión con puntos CRÍTICOS (la última
   revisión se guarda y bloquea aunque se reanude otro día), archivos pedidos que faltan o pasos sin hacer; no puede
   marcar "probar" sin haber ejecutado (si escribió algo, el motor verifica en ese momento y solo lo marca sin
   errores); la 4ª reescritura completa de un archivo válido se bloquea (obliga a `editar`);
   rechaza contenido que sea un marcador o esté truncado; avisa si borra tests o si pega código en el chat.
5. **Checkpoints**: cada `verificar` sin errores guarda la versión que funciona. Si después encadena fallos se le
   sugiere `restaurar`; si la tarea se acaba con el proyecto roto, **se restaura sola** la última versión buena.
6. **Mapa del proyecto** al compactar el contexto: archivos con sus clases/funciones reales, para que no invente
   nombres de módulos tras olvidar el historial.

## Orientación actualizada e internet

- `guia(tema)`: prácticas actuales y cómo verificar (python, pygame, html-juego, web, api, java, rust, go, node,
  dotnet, docker, despliegue, android, flutter, tauri, blockchain, evm, solana, mev, bases-de-datos, matematicas, tests,
  bat),
  más lo que el agente aprendió de ese tema. Son archivos en `agente\guias\*.md`: puedes editarlos o añadir los tuyos.
- El agente conoce el entorno al empezar: versiones de Python, Node, Java, Rust, Go, .NET, si Docker está en marcha,
  Podman, OpenSSH, kubectl, Foundry, Anchor, la red por defecto de la CLI de Solana (si es mainnet, se le avisa de
  que ponga siempre `--url`), el SDK de Android (plataformas y emuladores), Android Studio, el Gradle ya descargado,
  Flutter, los clientes de bases de datos y si el resolvedor SAT está activado. Los comandos reciben `ANDROID_HOME` y
  las herramientas del SDK (`adb`, `emulator`, `sdkmanager`) aunque no estén en el PATH. Las compilaciones e instalaciones largas (`cargo`, `go`, `docker build`, `dotnet`,
  Maven/Gradle, `npm install`...) tienen al menos 5 minutos antes de cortarse.
- `version(paquete, ecosistema)`: versión real en PyPI, npm, Maven, crates.io (Rust), el proxy de Go (avisa si el
  módulo está obsoleto), NuGet (.NET), Docker Hub (etiquetas para `FROM`, sin `latest`), el Maven de Google (Android:
  plugin de Android, AndroidX, Compose) y pub.dev (Dart/Flutter); en PyPI, si hay wheel para tu Python (p. ej. `pygame` → usa `pygame-ce`
  porque `pygame` no tiene wheel para Python 3.14).
- `investigar(pregunta, web)`: busca, lee las mejores páginas y devuelve solo los párrafos útiles con su fuente, en un
  paso. Memoria primero: guarda esos párrafos en `pasajes.db` y, si una pregunta posterior está cubierta por lo ya
  leído (al menos 3 de cada 4 de sus palabras), responde con ello sin salir a internet e indica de qué página es y
  cuándo se leyó. Lo guardado caduca pronto porque las APIs cambian: a los 30 días sin usarse o a los 90 de leerse,
  aunque se use. Releer una página reemplaza lo guardado de ella. `web=true` lee internet aunque esté en memoria.
  Para vaciarla, borra `pasajes.db`.

## Corregir conductas del agente

- En la consola del agente: `/regla nunca uses emojis en los textos del juego` → se guarda en `reglas.md` y se aplica
  ya y en todas las tareas (prioridad máxima). `/reglas` las muestra. También puedes editar `reglas.md` a mano.
- El agente guarda sus propias lecciones con `aprender` en `lecciones.md` y las recetas de un tema en
  `aprendido\<tema>.md` (máx. 60 por tema). Cada tarea recibe, junto a su mensaje, solo las lecciones que tienen que
  ver con ella: las que comparten un tema con la tarea o con los archivos del proyecto (pygame, Tauri, node, .bat...)
  o dos palabras con significado; como mucho 8. Caben 40: con la lista llena se olvida la que lleva más tiempo sin
  usarse, no la más antigua. Una lección se usa cuando entra en una tarea o cuando el agente la intenta guardar otra
  vez. `lecciones.md` se puede editar a mano; el uso de cada una se anota aparte, en `lecciones_uso.json`.
- Por proyecto: crea `AGENTE.md` en la carpeta del proyecto con instrucciones específicas.
Comandos destructivos (`rmdir /s`, `del /s`, `format`, `reg delete`, matar procesos por nombre con `taskkill /IM`,
`Stop-Process -Name` o `pkill`...) piden confirmación. `taskkill` por nombre o número cierra sin preguntar solo los
procesos que lanzó el propio agente; cerrar otros pide permiso. También lo que sale del
equipo: `ssh`, `scp`, `sftp`, `rsync`, `git push`, `docker push`/`login`, `kubectl apply`/`delete`, `helm`,
`terraform apply`, publicar paquetes (`npm`/`cargo publish`), nubes (`az`, `aws`, `gcloud`...) y peticiones
HTTP que escriben (`curl -X POST`, `-d`...) a algo que no sea `localhost`. Sin tu permiso, se bloquea.
En blockchain, enviar transacciones o desplegar (`solana transfer`, `solana program deploy`, `spl-token`,
`anchor deploy`, `forge script --broadcast`, `forge create`, `cast send`, `hardhat run --network`, `sui`, `aptos`) y
`solana config set` piden permiso salvo contra un nodo local escrito en el comando (`--url localhost`,
`--rpc-url http://127.0.0.1:8545`, `--network localhost`) o en el proyecto (`cluster = "Localnet"` en `Anchor.toml`,
`defaultNetwork` de Hardhat). Sin red en el comando no se supone local, porque la CLI de Solana puede apuntar a mainnet:
la ventana de permiso dice si es la RED PRINCIPAL o una red de prueba. También se revisan los scripts de
`package.json` que lanza `npm run`.
Bases de datos: conectarse a una de otra máquina (`psql -h`, `mysql -h`, `mongosh`, `redis-cli -h`, `sqlcmd -S` o una
URL `postgres://`, `mysql://`, `mongodb+srv://`... que no sea local ni un servicio de Docker Compose) cuenta como salir
del equipo; `DROP`, `TRUNCATE`, `DELETE` sin `WHERE`, `FLUSHALL`, `docker compose down -v` y `docker volume rm` piden
confirmación. Aceptar las licencias del SDK de Android (`sdkmanager --licenses`) lo decide el usuario.
**`ejecutar` no es un sandbox**: corre con tus permisos. Úsalo en carpetas de proyecto.

## Herramientas externas: Aura como cliente MCP

Para usar un servidor MCP (stdio), crea `mcp.json` en la carpeta del motor (en la app instalada:
`%LOCALAPPDATA%\AuraSentinel\motor\mcp.json`) con el formato habitual:

```json
{"mcpServers": {"archivos": {"command": "npx", "args": ["-y", "@modelcontextprotocol/server-filesystem", "${proyecto}"]}}}
```

- El agente recibe cada herramienta del servidor como herramienta propia (`servidor__herramienta`); sin `mcp.json` no cambia nada. Los servidores arrancan con la primera tarea y se cierran con Aura. Si uno falla o sus herramientas no caben, quedan `mcp_listar` y `mcp_usar` como respaldo.
- **Cada llamada pide tu permiso**, salvo en un servidor con `"confirmar": false` (ponlo solo si confías en él).
- Admite `env`, `cwd` (por defecto la carpeta del motor), `disabled` y `${proyecto}`. Un `mcp.json` dentro del proyecto se ignora.
- Un servidor es un programa que corre con tus permisos: añade solo los que conozcas. Todavía no hay servidores por HTTP.

## Usarlo desde Bionic / LM Studio (MCP)

Es opcional: Aura no lo usa. `instalar.bat --mcp` registra `agente-local` (mismas herramientas + `proyecto(ruta)`)
para el chat de Bionic o LM Studio. Con Bionic, añade `--desactivar-bionic-core` para no duplicar herramientas
(copia en `ng-mcp.json.bak`). Pega `PROMPT_SISTEMA_MCP.txt` como prompt de sistema del modelo.
Para dejar también listos los ajustes de inferencia del modelo en Bionic:
`instalar.bat --mcp --configurar-modelo Manojb/Qwen3.5-9B-UD-Q3_K_XL.gguf/Qwen3.5-9B-UD-Q3_K_XL.gguf.json`

Si ya estaba registrado, reinstalar no lo toca: se apaga o se quita desde Bionic.

El agente de consola (`agente.bat`) es mejor que el chat + MCP para tareas largas: controla el contexto y verifica.

## Usarlo desde un IDE (modo `--json`)

`python -m agente CARPETA --json [--modelo CLAVE]` hace lo mismo que la consola, pero habla por JSON
(una línea por mensaje), para que un IDE (p. ej. Aura Sentinel) muestre los pasos en su interfaz.
Si el modelo no está cargado, lo carga con el ajuste de VRAM.

- Órdenes por la entrada: `{"tipo":"tarea","texto":"..."}` (con `"revisar_plan":true`, tras el primer `plan` llega
  una `pregunta` con el plan y la opción «Aprobar y empezar»; cualquier otra respuesta son cambios que el modelo
  aplica rehaciendo el plan, y hasta aprobarlo no se cambia ningún archivo), `{"tipo":"regla","texto":"..."}`,
  `{"tipo":"nuevo"}`, `{"tipo":"verificar"}`, `{"tipo":"plan"}`, `{"tipo":"salir"}`.
- Eventos por la salida: `listo` (modelo, contexto), `paso` (herramienta, detalle, resultado, error, plan),
  `archivos` (rutas cambiadas; vacía = refrescar todo), `nota`, `aviso`, `progreso`, `error`.
- `confirmar` (`comando` y `motivo`: destructivo, conectarse o publicar fuera del equipo, una herramienta externa (MCP) o una transacción en
  blockchain) espera
  `{"tipo":"respuesta","si":true|false}`.
- `pregunta` (`pregunta` y `opciones`) espera `{"tipo":"respuesta","texto":"..."}`.
- Cada orden termina con `fin` (`estado`: ok, incompleta o error; `respuesta`; `uso` del contexto).

El proceso conserva la conversación entre tareas, como la consola. Todo lo que no es un evento va a stderr.

## Configuración (`agente.json`)

`servidor`/`modelo` en `auto` usan el primero que responda: [Basalt](#basalt-como-servidor) (:8088), Bionic (:1235)
o LM Studio (:1234), y el LLM cargado. `muestreo` usa los valores
de Qwen para código (temperature 0.6, top_k 20) con `repeat_penalty` 1.05 contra bucles. `carga.margen_vram_mib`
es la VRAM que se deja libre para Windows y otras apps. Si cambias de modelo, `cargar_modelo.bat --modelo CLAVE`
lo mide la primera vez (2 cargas de prueba) y lo recuerda en `.cache_modelos.json` (`--remedir` para repetir).

## Basalt como servidor

Basalt es el cerebro por defecto en equipos con GPU NVIDIA RTX 40, 8 GB de VRAM o más y 32 GB de RAM. Si hay un
servidor Basalt escuchando en `127.0.0.1:8088` (otro puerto: pon su dirección en `servidor`), Aura lo usa sin
puente: su modelo sale en el selector y, en `auto`, es el primero que se prueba, antes que Bionic y LM Studio.

- La aplicación instala Basalt y su modelo (**Configuración → Cerebro**, también la primera vez que se abre) y lo
  enciende al abrirse; el motor por sí solo no lo instala ni lo enciende. Basalt carga su modelo con el primer
  pedido. Instalación paso a paso: [README](../README.md#el-cerebro-basalt-lm-studio-o-bionic).
- El contexto es el `max-context` de su configuración (el agente necesita al menos `carga.contexto_min`).
- Para ver imágenes, el modelo necesita `"vision": "dynamic"` en esa configuración.
- Con 8 GB de VRAM no tengas a la vez un modelo cargado en Bionic y otro en Basalt.
- `cargar_modelo.bat` y los perfiles por arquitectura son solo de Bionic / LM Studio.
