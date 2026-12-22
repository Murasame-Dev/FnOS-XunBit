export type Status = {
  connected: boolean
  twofa_required: boolean
  twofa_setup_required: boolean
  device_name: string
  target: string
  error: string
  qbit_api_key: string
  listen: string
  roots: { id: string; name: string; alias?: string; real?: string }[]
}

export type Settings = {
  fnos_url: string
  fnos_user: string
  fnos_pass_set: boolean
  fnos_twofa: boolean
  fnos_totp_secret_set: boolean
  qbit_user: string
  qbit_pass: string
  qbit_api_key: string
  default_save_path: string
  path_map_from: string
  path_map_to: string
  port: number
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
  const response = await fetch(path, init)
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
  status: () => request<Status>("/api/ui/status"),
  settings: () => request<Settings>("/api/ui/settings"),
  saveSettings: (payload: Record<string, string | boolean>) =>
    request<Settings>("/api/ui/settings", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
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
