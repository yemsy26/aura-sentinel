// Comandos y eventos del backend de Tauri (src-tauri/src), con sus tipos.
import { invoke } from '@tauri-apps/api/core';
import { listen, type UnlistenFn } from '@tauri-apps/api/event';

export type Mode = 'asistido' | 'autonomo';
export const MODES: Record<Mode, { label: string; help: string }> = {
  asistido: { label: 'Asistido', help: 'Apruebas el plan y los permisos; puede preguntarte.' },
  autonomo: { label: 'Autónomo', help: 'Trabaja solo: no pregunta, rechaza lo destructivo o lo que sale del equipo y lo lista al final.' },
};
export interface FileNode { name: string; path: string; parent_path: string | null; is_dir: boolean }
export interface ChatInfo { id: string; title: string; messages: number }
export interface ChatMessage { sender: 'user' | 'agent' | 'system'; text: string; timestamp: string }
export type MissionStatus = 'FINISH' | 'INCOMPLETE' | 'ERROR' | 'CANCELLED';
export interface MissionResult { status: MissionStatus; respuesta_conversacional: string }
export interface PendingMission { objective: string; workspace: string; step: number; role: string }
export interface Checkpoint { numero: number; paso: number; fecha: string; archivos: string[] }
export interface GitInfo { branch: string | null; root: string | null; changes: { status: string; path: string }[]; log: string[] }
export interface SystemStats {
  cpu: number; ramUsed: number; ramTotal: number;
  gpu: { used: number; total: number; util: number } | null;
}
export interface SearchHit { path: string; line: number; text: string }
export interface CommandOutput { code: number; output: string; ms: number }
export interface AgentProcess { id: number; vivo: boolean; comando: string }
export interface Hardware {
  gpu: { name: string; vramGib: number } | null;
  ramGib: number;
  diskGib: number | null;
  disk: string | null;
  basaltProblem: string | null;
}

export interface InstallPlan {
  destino: string; necesarioBytes: number; libreGib: number | null; faltaVcredist: boolean;
  piezas: { nombre: string; bytes: number; origen: string; hecho: boolean }[];
}
export interface InstallStep { paso: string; hecho: number; total: number }
export interface BrainStatus {
  usa: 'lm' | 'basalt';
  /** Falso mientras nadie ha elegido cerebro: `usa` es entonces el que Aura propone para este equipo. */
  elegido?: boolean;
  lm: string | null; basalt: 'off' | 'starting' | 'ready'; percent: number | null; mine: boolean;
  error: string | null; carpeta: string; modelo: string; basaltModel?: string | null;
  /** Encender Basalt al abrir Aura. */
  auto?: boolean;
}
export interface AgentSettings { carpeta: string; instalado: boolean; motor: boolean; dependencias?: boolean }
export interface Addon {
  id: string; nombre: string; repo: string; aporta: string; herramientas: string[];
  usa: { nombre: string; repo: string; papel: string }[]; activo: boolean; origen: string;
}
export interface McpServer { nombre: string; command: string; args: number; claves: string[]; activo: boolean; modo?: 'siempre' | 'auto' }
export interface Skill { nombre: string; descripcion: string; activo: boolean; carpeta: boolean }
export interface McpSuggestion { nombre: string; command: string; args: string[]; aporta: string; requiere: string }
export interface Extensions { mcp: McpServer[]; skills: Skill[]; catalogo: McpSuggestion[] }
export interface UserProfile {
  displayName?: string | null; city?: string | null; homeCountry?: string | null; preferredLanguage?: string | null;
  timeZone?: string | null; responseStyle?: string | null; autoRememberFacts: boolean;
}
export interface ProfileSnapshot { profile: UserProfile; windowsRegionSuggestion: string | null; projectCountry: string | null }
export interface AskEvent { id: string; question: string; options: string[]; context: string }

/** Eventos de Agente Local tal cual los emite su protocolo --json (evento `agent-event`). */
export type AgentEvent =
  | { tipo: 'listo'; version: string; modelo: string; contexto: number; servidor: string; proyecto: string; entorno: string }
  | { tipo: 'paso'; paso: number; herramienta: string; detalle: string; resultado: string; error: boolean; salida: string; plan?: string; uso?: string }
  | { tipo: 'archivos'; rutas: string[] }
  | { tipo: 'nota' | 'aviso' | 'error'; texto: string }
  | { tipo: 'progreso'; fase: 'pensando' | 'escribiendo'; caracteres: number }
  | { tipo: 'confirmar'; comando: string; motivo?: string }
  | { tipo: 'pregunta'; pregunta: string; opciones: string[] }
  | { tipo: 'fin'; orden: string; estado: 'ok' | 'error' | 'incompleta'; respuesta: string; uso: string; datos?: unknown };

export type QuickOrder =
  | { tipo: 'verificar' | 'plan' | 'procesos' | 'nuevo' }
  | { tipo: 'revisar' | 'regla'; texto: string }
  | { tipo: 'detener'; id: number }
  | { tipo: 'restaurar'; numero: number };

type FinEvent = Extract<AgentEvent, { tipo: 'fin' }>;

/** Resultado de «Probar modelo» (python -m agente --probar-modelo). */
export interface ModelProbe {
  modelo: string;
  veredicto: 'apto' | 'apto con límites' | 'no apto';
  motivos: string[];
  limites: string[];
  detalles: {
    nombre?: string; tamano_gb?: number; cuantizacion?: string; contexto?: number; contexto_max?: number | null;
    memoria?: string; tokens_s?: number | null; formato?: 'nativo' | 'texto' | 'ninguno';
    herramientas?: boolean | null; razonamiento?: string[] | null; vision?: boolean | null;
  };
  segundos?: number;
}

export const api = {
  currentDirectory: () => invoke<string>('get_current_directory'),
  tree: async (path: string) => JSON.parse(await invoke<string>('get_workspace_tree', { path })) as FileNode[],
  readFile: (path: string) => invoke<string>('read_file_content', { path }),
  saveFile: (path: string, content: string) => invoke<void>('save_file_content', { path, content }),
  chatHistory: async (workspacePath: string) =>
    JSON.parse(await invoke<string>('load_chat_history', { workspacePath })) as ChatMessage[],
  saveChat: (workspacePath: string, message: ChatMessage) => invoke<void>('save_chat_message', { workspacePath, message }),
  notice: (title: string, body: string) => invoke<void>('show_notice', { title, body }),
  saveView: (workspacePath: string, view: string) => invoke<void>('save_chat_view', { workspacePath, view }),
  loadView: (workspacePath: string) => invoke<string | null>('load_chat_view', { workspacePath }),
  clearChat: (workspacePath: string) => invoke<void>('clear_chat_history', { workspacePath }),
  chats: (workspacePath: string) => invoke<ChatInfo[]>('list_chats', { workspacePath }),
  openChat: (workspacePath: string, id: string) => invoke<ChatMessage[]>('open_chat', { workspacePath, id }),

  mission: async (userMessage: string, workspacePath: string, model: string | null, mode: Mode = 'asistido') =>
    JSON.parse(await invoke<string>('process_user_prompt', { userMessage, workspacePath, model, mode })) as MissionResult,
  order: (order: QuickOrder, workspacePath: string) => invoke<FinEvent>('agent_order', { order, workspacePath }),
  cancel: () => invoke<boolean>('cancel_agent_mission'),
  indicate: (text: string) => invoke<boolean>('send_indication', { text }),
  answer: (id: string, answer: string) => invoke<void>('submit_user_answer', { id, answer }),
  models: () => invoke<string[]>('get_models'),
  probeModel: (model: string) => invoke<ModelProbe>('probe_model', { model }),
  brain: () => invoke<BrainStatus | null>('get_brain_status'),
  saveBrain: (carpeta: string, modelo: string, usa: BrainStatus['usa'], auto?: boolean) =>
    invoke<void>('save_brain_settings', { carpeta, modelo, usa, auto }),
  hardware: () => invoke<Hardware | null>('get_hardware'),
  openBrainPage: (page: string) => invoke<void>('open_brain_page', { page }),
  installPlan: (carpeta: string) => invoke<InstallPlan | null>('basalt_install_plan', { carpeta }),
  installBasalt: (carpeta: string) =>
    invoke<{ carpeta: string; modelo: string; faltaVcredist: boolean }>('install_basalt', { carpeta }),
  cancelInstall: () => invoke<void>('cancel_basalt_install'),
  startBasalt: () => invoke<void>('start_basalt'),
  stopBasalt: () => invoke<void>('stop_basalt'),
  agentSettings: () => invoke<AgentSettings>('get_agent_settings'),
  saveAgentSettings: (carpeta: string) => invoke<AgentSettings>('save_agent_settings', { carpeta }),
  installEngine: () => invoke<string>('install_engine'),
  addons: () => invoke<Addon[]>('get_addons'),
  updateAddons: () => invoke<Addon[]>('update_addons'),
  checkUpdate: () => invoke<string | null>('check_update'),
  installUpdate: () => invoke<void>('install_update'),
  activateAddon: (id: string) => invoke<void>('activate_addon', { id }),
  deactivateAddon: (id: string) => invoke<Addon[]>('deactivate_addon', { id }),
  openAddonRepo: (id: string) => invoke<void>('open_addon_repo', { id }),
  extensions: () => invoke<Extensions>('get_extensions'),
  extensionAction: (action: string, name: string) => invoke<Extensions>('extension_action', { action, name }),
  addMcpServer: (server: { nombre: string; command: string; args: string[]; env?: Record<string, string> }) =>
    invoke<Extensions>('add_mcp_server', { server }),
  setMcpMode: (name: string, mode: 'siempre' | 'auto') => invoke<Extensions>('set_mcp_mode', { name, mode }),
  addSkill: (name: string, text: string) => invoke<Extensions>('add_skill', { name, text }),
  rules: () => invoke<{ reglas: string; lecciones: string }>('get_agent_rules'),
  pendingMission: (workspacePath: string) => invoke<PendingMission | null>('get_pending_mission', { workspacePath }),
  dismissPending: (workspacePath: string) => invoke<void>('dismiss_pending_mission', { workspacePath }),

  stats: () => invoke<SystemStats>('get_system_stats'),
  git: (workspacePath: string) => invoke<GitInfo>('get_git_info', { workspacePath }),
  checkpoints: (workspacePath: string) => invoke<Checkpoint[]>('list_checkpoints', { workspacePath }),
  image: (path: string) => invoke<string>('read_image_data_url', { path }),
  openExternal: (url: string) => invoke<void>('open_external', { url }),
  revealInFolder: (workspacePath: string, path: string) => invoke<void>('reveal_in_folder', { workspacePath, path }),
  search: (workspacePath: string, query: string) => invoke<SearchHit[]>('search_workspace', { workspacePath, query }),
  run: (workspacePath: string, command: string) => invoke<CommandOutput>('run_command', { workspacePath, command }),
  baseline: (path: string) => invoke<string | null>('get_mission_baseline', { path }),

  profile: (workspacePath: string | null) => invoke<ProfileSnapshot>('get_user_profile', { workspacePath }),
  saveProfile: (profile: UserProfile) => invoke<UserProfile>('save_user_profile', { profile }),
  clearProfile: () => invoke<void>('clear_user_profile'),
};

export function onAgentEvent(handler: (event: AgentEvent) => void): Promise<UnlistenFn> {
  return listen<AgentEvent>('agent-event', (e) => handler(e.payload));
}
export function onInstallStep(handler: (step: InstallStep) => void): Promise<UnlistenFn> {
  return listen<InstallStep>('basalt-install', (e) => handler(e.payload));
}
export function onFileUpdated(handler: (path: string) => void): Promise<UnlistenFn> {
  return listen<{ path: string }>('file-updated', (e) => handler(e.payload.path));
}
export function onAsk(handler: (ask: AskEvent) => void): Promise<UnlistenFn> {
  return listen<AskEvent>('agent-ask-user', (e) => handler(e.payload));
}
export function onAskClosed(handler: (id: string) => void): Promise<UnlistenFn> {
  return listen<{ id: string }>('agent-ask-user-closed', (e) => handler(e.payload.id));
}

export function errorText(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}
