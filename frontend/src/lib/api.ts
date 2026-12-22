export type Status = {
  connected: boolean
  twofa_required: boolean
  twofa_setup_required: boolean
  device_name: string
  target: string
  error: string
  listen: string
  roots: { id: string; name: string; alias?: string; real?: string }[]
  traffic?: { limit: number; usage: number; remaining: number; source?: string }
  traffic_blocked?: boolean
}

export type DirMap = {
  original: string
  xunlei: string
}

export type LogItem = {
  time: string
  level: string
  source: string
  message: string
  fields?: Record<string, unknown>
}

export type Settings = {
  fnos_url: string
  fnos_user: string
  fnos_pass_set: boolean
  fnos_twofa: boolean
  fnos_totp_secret_set: boolean
  ui_user: string
  ui_pass_set: boolean
  qbit_user: string
  qbit_pass_set: boolean
  qbit_api_key_set: boolean
  qbit_api_key?: string
  default_save_path: string
  temp_path_enabled: boolean
  temp_path: string
  path_map_from: string
  path_map_to: string
  dir_maps: DirMap[]
  traffic_limit_enabled: boolean
  traffic_threshold_gb: number
  port: number
}

export type Session = {
  setup_complete: boolean
  authenticated: boolean
  ui_user: string
}

export type Task = {
  hash: string
  name: string
  state: string
  progress: number
  dlspeed: number
  size: number
  save_path: string
  category: string
  tags: string
  submitted: boolean
  rename_pending: boolean
  error: string
  files: { index: number; name: string; size: number; priority: number }[]
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, { credentials: "include", ...init })
  if (!response.ok) {
    const text = await response.text()
    throw new Error(text || `HTTP ${response.status}`)
  }
  return response.json() as Promise<T>
}

export type StreamPayload = {
  status: Status
  tasks: Task[]
  error?: string
}

export const api = {
  session: () => request<Session>("/api/ui/session"),
  setupStatus: () => request<{ setup_complete: boolean }>("/api/ui/setup"),
  setup: (payload: Record<string, string>) =>
    request<{ ui_user: string }>("/api/ui/setup", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  login: (username: string, password: string) =>
    request<Session>("/api/ui/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ username, password }),
    }),
  logout: () => request<{ status: string }>("/api/ui/logout", { method: "POST" }),
  rotateApiKey: () => request<{ qbit_api_key: string }>("/api/ui/apikey", { method: "POST" }),
  status: () => request<Status>("/api/ui/status"),
  settings: () => request<Settings>("/api/ui/settings"),
  saveSettings: (payload: Record<string, unknown>) =>
    request<Settings>("/api/ui/settings", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  sniffDirMaps: () =>
    request<{ dir_maps: DirMap[]; saved: boolean }>("/api/ui/dir-maps/sniff", {
      method: "POST",
    }),
  logs: (source = "") =>
    request<{ items: LogItem[] }>(`/api/ui/logs?limit=400${source ? `&source=${encodeURIComponent(source)}` : ""}`),
  clearLogs: () => request<{ status: string }>("/api/ui/logs/clear", { method: "POST" }),
  verifyTwofa: (code: string, trustDevice = true) =>
    request<Status>("/api/ui/2fa/verify", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ code, trust_device: trustDevice }),
    }),
  tasks: () => request<Task[]>("/api/ui/tasks"),
  addTask: (form: FormData) =>
    request<{ hashes: string[] }>("/api/ui/tasks/add", {
      method: "POST",
      body: form,
    }),
  start: (hash: string) =>
    request(`/api/ui/tasks/${hash}/start`, { method: "POST" }),
  pause: (hash: string) =>
    request(`/api/ui/tasks/${hash}/pause`, { method: "POST" }),
  remove: (hash: string, deleteFiles = false) =>
    request(`/api/ui/tasks/${hash}/delete?delete_files=${deleteFiles}`, {
      method: "POST",
    }),
}
