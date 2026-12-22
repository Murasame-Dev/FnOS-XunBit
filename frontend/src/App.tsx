import { useEffect, useMemo, useState } from "react"
import {
  DownloadIcon,
  FolderDownIcon,
  PauseIcon,
  PlayIcon,
  PlusIcon,
  RefreshCwIcon,
  SettingsIcon,
  Trash2Icon,
} from "lucide-react"
import { toast } from "sonner"

import { api, type Settings, type Status, type StreamPayload, type Task } from "@/lib/api"
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import {
  Card,
  CardContent,
  CardDescription,
  CardFooter,
  CardHeader,
  CardTitle,
} from "@/components/ui/card"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import {
  Empty,
  EmptyContent,
  EmptyDescription,
  EmptyHeader,
  EmptyMedia,
  EmptyTitle,
} from "@/components/ui/empty"
import {
  Field,
  FieldDescription,
  FieldGroup,
  FieldLabel,
} from "@/components/ui/field"
import { Input } from "@/components/ui/input"
import { Progress } from "@/components/ui/progress"
import { Separator } from "@/components/ui/separator"
import {
  Sidebar,
  SidebarContent,
  SidebarFooter,
  SidebarGroup,
  SidebarGroupContent,
  SidebarGroupLabel,
  SidebarHeader,
  SidebarInset,
  SidebarMenu,
  SidebarMenuButton,
  SidebarMenuItem,
  SidebarProvider,
  SidebarTrigger,
} from "@/components/ui/sidebar"
import { Skeleton } from "@/components/ui/skeleton"
import { Switch } from "@/components/ui/switch"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import { Textarea } from "@/components/ui/textarea"
import { Toaster } from "@/components/ui/sonner"
import { TooltipProvider } from "@/components/ui/tooltip"

type View = "tasks" | "add" | "settings"

function formatBytes(value: number) {
  if (!value) return "0 B"
  const units = ["B", "KB", "MB", "GB", "TB"]
  let size = value
  let index = 0
  while (size >= 1024 && index < units.length - 1) {
    size /= 1024
    index += 1
  }
  return `${size.toFixed(index === 0 ? 0 : 1)} ${units[index]}`
}

function stateLabel(state: string) {
  const map: Record<string, string> = {
    downloading: "下载中",
    queuedDL: "排队中",
    stoppedDL: "已暂停",
    stoppedUP: "已完成",
    stalledUP: "已完成",
    metaDL: "解析中",
    error: "失败",
  }
  return map[state] || state
}

export default function App() {
  const [view, setView] = useState<View>("tasks")
  const [status, setStatus] = useState<Status | null>(null)
  const [tasks, setTasks] = useState<Task[]>([])
  const [settings, setSettings] = useState<Settings | null>(null)
  const [loading, setLoading] = useState(true)
  const [selectedHash, setSelectedHash] = useState<string | null>(null)

  async function refresh() {
    try {
      const [nextStatus, nextTasks, nextSettings] = await Promise.all([
        api.status(),
        api.tasks(),
        api.settings(),
      ])
      setStatus(nextStatus)
      setTasks(nextTasks)
      setSettings(nextSettings)
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "刷新失败")
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    void api.settings().then(setSettings).catch(() => undefined)
    const source = new EventSource("/api/ui/stream")
    source.onmessage = (event) => {
      try {
        const payload = JSON.parse(event.data) as StreamPayload
        if (payload.error) {
          toast.error(payload.error)
          return
        }
        setStatus(payload.status)
        setTasks(payload.tasks)
        setLoading(false)
      } catch {
        toast.error("实时状态解析失败")
      }
    }
    source.onerror = () => {
      if (source.readyState === EventSource.CLOSED) {
        void refresh()
      }
    }
    return () => source.close()
  }, [])

  const selected = tasks.find((task) => task.hash === selectedHash) ?? null

  const activeCount = useMemo(
    () => tasks.filter((task) => ["downloading", "queuedDL", "metaDL"].includes(task.state)).length,
    [tasks]
  )

  return (
    <TooltipProvider>
      <SidebarProvider>
        <Sidebar>
          <SidebarHeader className="gap-1 px-3 py-4">
            <div className="flex items-center gap-2 px-1">
              <FolderDownIcon />
              <div className="flex flex-col">
                <span className="font-medium">XunBit</span>
                <span className="text-xs text-muted-foreground">迅雷 qBit 适配</span>
              </div>
            </div>
          </SidebarHeader>
          <SidebarContent>
            <SidebarGroup>
              <SidebarGroupLabel>控制台</SidebarGroupLabel>
              <SidebarGroupContent>
                <SidebarMenu>
                  <SidebarMenuItem>
                    <SidebarMenuButton isActive={view === "tasks"} onClick={() => setView("tasks")}>
                      <DownloadIcon />
                      <span>任务</span>
                    </SidebarMenuButton>
                  </SidebarMenuItem>
                  <SidebarMenuItem>
                    <SidebarMenuButton isActive={view === "add"} onClick={() => setView("add")}>
                      <PlusIcon />
                      <span>添加</span>
                    </SidebarMenuButton>
                  </SidebarMenuItem>
                  <SidebarMenuItem>
                    <SidebarMenuButton isActive={view === "settings"} onClick={() => setView("settings")}>
                      <SettingsIcon />
                      <span>设置</span>
                    </SidebarMenuButton>
                  </SidebarMenuItem>
                </SidebarMenu>
              </SidebarGroupContent>
            </SidebarGroup>
          </SidebarContent>
          <SidebarFooter className="px-3 py-3">
            <div className="flex items-center justify-between gap-2 text-xs text-muted-foreground">
              <span>{status?.connected ? status.device_name || "迅雷已连接" : "迅雷未连接"}</span>
              <Badge variant={status?.connected ? "secondary" : "outline"}>
                {status?.connected ? "在线" : "离线"}
              </Badge>
            </div>
          </SidebarFooter>
        </Sidebar>
        <SidebarInset>
          <header className="flex items-center gap-3 border-b px-4 py-3">
            <SidebarTrigger />
            <div className="flex min-w-0 flex-1 flex-col">
              <h1 className="truncate text-base font-medium">
                {view === "tasks" ? "下载任务" : view === "add" ? "添加任务" : "连接设置"}
              </h1>
              <p className="truncate text-xs text-muted-foreground">
                ANI-RSS 把这里当作 qBittorrent 使用
              </p>
            </div>
            <Button variant="outline" size="sm" onClick={() => void refresh()}>
              <RefreshCwIcon data-icon="inline-start" />
              刷新
            </Button>
          </header>
          <main className="flex flex-1 flex-col gap-4 p-4">
            {status && !status.connected ? (
              <Alert>
                <AlertTitle>
                  {status.twofa_setup_required
                    ? "需要先绑定两步验证"
                    : status.twofa_required
                      ? "需要两步验证码"
                      : "还没有连上飞牛迅雷"}
                </AlertTitle>
                <AlertDescription>
                  {status.twofa_setup_required
                    ? "请先用这个账号登录飞牛网页，按提示绑定验证器后再回来连接。"
                    : status.error || "请先在设置里填写飞牛地址和账号。"}
                </AlertDescription>
              </Alert>
            ) : null}
            {view === "tasks" ? (
              <TasksView
                loading={loading}
                tasks={tasks}
                activeCount={activeCount}
                onSelect={(task) => setSelectedHash(task.hash)}
                onAdd={() => setView("add")}
                onRefresh={refresh}
              />
            ) : null}
            {view === "add" ? (
              <AddView
                defaultPath={settings?.default_save_path || ""}
                onDone={async () => {
                  await refresh()
                  setView("tasks")
                }}
              />
            ) : null}
            {view === "settings" && settings ? (
              <SettingsView
                settings={settings}
                status={status}
                onSaved={async () => {
                  await refresh()
                }}
              />
            ) : null}
          </main>
        </SidebarInset>
        <TaskDialog task={selected} onClose={() => setSelectedHash(null)} onRefresh={refresh} />
        <Toaster />
      </SidebarProvider>
    </TooltipProvider>
  )
}

function TasksView({
  loading,
  tasks,
  activeCount,
  onSelect,
  onAdd,
  onRefresh,
}: {
  loading: boolean
  tasks: Task[]
  activeCount: number
  onSelect: (task: Task) => void
  onAdd: () => void
  onRefresh: () => Promise<void>
}) {
  if (loading) {
    return (
      <div className="flex flex-col gap-3">
        <Skeleton className="h-20 w-full" />
        <Skeleton className="h-64 w-full" />
      </div>
    )
  }

  return (
    <div className="flex flex-col gap-4">
      <div className="grid gap-3 md:grid-cols-3">
        <Card size="sm">
          <CardHeader>
            <CardDescription>全部任务</CardDescription>
            <CardTitle>{tasks.length}</CardTitle>
          </CardHeader>
        </Card>
        <Card size="sm">
          <CardHeader>
            <CardDescription>进行中</CardDescription>
            <CardTitle>{activeCount}</CardTitle>
          </CardHeader>
        </Card>
        <Card size="sm">
          <CardHeader>
            <CardDescription>已完成</CardDescription>
            <CardTitle>{tasks.filter((task) => task.progress >= 1).length}</CardTitle>
          </CardHeader>
        </Card>
      </div>
      {tasks.length === 0 ? (
        <Empty className="border">
          <EmptyHeader>
            <EmptyMedia variant="icon">
              <DownloadIcon />
            </EmptyMedia>
            <EmptyTitle>还没有下载任务</EmptyTitle>
            <EmptyDescription>可以从这里添加磁力或种子，也可以让 ANI-RSS 直接投递。</EmptyDescription>
          </EmptyHeader>
          <EmptyContent>
            <Button onClick={onAdd}>
              <PlusIcon data-icon="inline-start" />
              添加任务
            </Button>
          </EmptyContent>
        </Empty>
      ) : (
        <Card>
          <CardHeader>
            <CardTitle>任务列表</CardTitle>
            <CardDescription>点击一行查看文件和操作。</CardDescription>
          </CardHeader>
          <CardContent>
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>名称</TableHead>
                  <TableHead>状态</TableHead>
                  <TableHead>进度</TableHead>
                  <TableHead>速度</TableHead>
                  <TableHead>保存位置</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {tasks.map((task) => (
                  <TableRow key={task.hash} className="cursor-pointer" onClick={() => onSelect(task)}>
                    <TableCell className="max-w-72 truncate font-medium">{task.name}</TableCell>
                    <TableCell>
                      <Badge variant={task.state === "error" ? "destructive" : "secondary"}>
                        {stateLabel(task.state)}
                      </Badge>
                    </TableCell>
                    <TableCell className="min-w-36">
                      <div className="flex flex-col gap-1">
                        <Progress value={Math.round(task.progress * 100)} />
                        <span className="text-xs text-muted-foreground">
                          {Math.round(task.progress * 100)}%
                        </span>
                      </div>
                    </TableCell>
                    <TableCell>{formatBytes(task.dlspeed)}/s</TableCell>
                    <TableCell className="max-w-56 truncate">{task.save_path}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </CardContent>
          <CardFooter>
            <Button variant="outline" onClick={() => void onRefresh()}>
              <RefreshCwIcon data-icon="inline-start" />
              同步迅雷状态
            </Button>
          </CardFooter>
        </Card>
      )}
    </div>
  )
}

function AddView({
  defaultPath,
  onDone,
}: {
  defaultPath: string
  onDone: () => Promise<void>
}) {
  const [urls, setUrls] = useState("")
  const [savepath, setSavepath] = useState(defaultPath)
  const [category, setCategory] = useState("ani-rss")
  const [paused, setPaused] = useState(false)
  const [file, setFile] = useState<File | null>(null)
  const [submitting, setSubmitting] = useState(false)

  useEffect(() => {
    setSavepath(defaultPath)
  }, [defaultPath])

  async function submit() {
    setSubmitting(true)
    try {
      const form = new FormData()
      form.set("urls", urls)
      form.set("savepath", savepath)
      form.set("category", category)
      form.set("paused", paused ? "true" : "false")
      if (file) form.set("torrent", file)
      await api.addTask(form)
      toast.success("任务已添加")
      await onDone()
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "添加失败")
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>添加下载</CardTitle>
        <CardDescription>支持磁力链和 .torrent 文件，并可指定保存路径。</CardDescription>
      </CardHeader>
      <CardContent>
        <FieldGroup>
          <Field>
            <FieldLabel htmlFor="urls">磁力链</FieldLabel>
            <Textarea
              id="urls"
              value={urls}
              onChange={(event) => setUrls(event.target.value)}
              placeholder="magnet:?xt=urn:btih:..."
            />
            <FieldDescription>多条链接请一行一条。</FieldDescription>
          </Field>
          <Field>
            <FieldLabel htmlFor="torrent">种子文件</FieldLabel>
            <Input
              id="torrent"
              type="file"
              accept=".torrent"
              onChange={(event) => setFile(event.target.files?.[0] || null)}
            />
          </Field>
          <Field>
            <FieldLabel htmlFor="savepath">保存位置</FieldLabel>
            <Input
              id="savepath"
              value={savepath}
              onChange={(event) => setSavepath(event.target.value)}
            />
            <FieldDescription>使用迅雷可见路径，例如 /应用文件/xunlei/downloads/番剧。</FieldDescription>
          </Field>
          <Field>
            <FieldLabel htmlFor="category">分类</FieldLabel>
            <Input
              id="category"
              value={category}
              onChange={(event) => setCategory(event.target.value)}
            />
          </Field>
          <Field orientation="horizontal">
            <Switch id="paused" checked={paused} onCheckedChange={setPaused} />
            <FieldLabel htmlFor="paused">先暂停，稍后再开始</FieldLabel>
          </Field>
        </FieldGroup>
      </CardContent>
      <CardFooter>
        <Button disabled={submitting} onClick={() => void submit()}>
          <PlusIcon data-icon="inline-start" />
          添加任务
        </Button>
      </CardFooter>
    </Card>
  )
}

function SettingsView({
  settings,
  status,
  onSaved,
}: {
  settings: Settings
  status: Status | null
  onSaved: () => Promise<void>
}) {
  const [form, setForm] = useState({
    fnos_url: settings.fnos_url,
    fnos_user: settings.fnos_user,
    fnos_pass: "",
    fnos_twofa: settings.fnos_twofa,
    fnos_totp_secret: "",
    qbit_user: settings.qbit_user,
    qbit_pass: settings.qbit_pass,
    qbit_api_key: settings.qbit_api_key,
    default_save_path: settings.default_save_path,
    path_map_from: settings.path_map_from,
    path_map_to: settings.path_map_to,
  })
  const [saving, setSaving] = useState(false)
  const [otp, setOtp] = useState("")
  const [verifying, setVerifying] = useState(false)

  async function save() {
    setSaving(true)
    try {
      await api.saveSettings(form)
      toast.success("设置已保存")
      await onSaved()
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "保存失败")
    } finally {
      setSaving(false)
    }
  }

  async function verifyOtp() {
    setVerifying(true)
    try {
      await api.verifyTwofa(otp)
      toast.success("两步验证已通过")
      setOtp("")
      await onSaved()
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "验证码不正确")
    } finally {
      setVerifying(false)
    }
  }

  return (
    <div className="grid gap-4 lg:grid-cols-[2fr_1fr]">
      <Card>
        <CardHeader>
          <CardTitle>飞牛与 qBittorrent</CardTitle>
          <CardDescription>ANI-RSS 使用下方 ApiKey 连接本服务。</CardDescription>
        </CardHeader>
        <CardContent>
          <FieldGroup>
            <Field>
              <FieldLabel htmlFor="fnos_url">飞牛地址</FieldLabel>
              <Input
                id="fnos_url"
                value={form.fnos_url}
                onChange={(event) => setForm({ ...form, fnos_url: event.target.value })}
              />
            </Field>
            <Field>
              <FieldLabel htmlFor="fnos_user">飞牛用户名</FieldLabel>
              <Input
                id="fnos_user"
                value={form.fnos_user}
                onChange={(event) => setForm({ ...form, fnos_user: event.target.value })}
              />
            </Field>
            <Field>
              <FieldLabel htmlFor="fnos_pass">飞牛密码</FieldLabel>
              <Input
                id="fnos_pass"
                type="password"
                value={form.fnos_pass}
                placeholder={settings.fnos_pass_set ? "已保存，留空则不修改" : ""}
                onChange={(event) => setForm({ ...form, fnos_pass: event.target.value })}
              />
            </Field>
            <Field orientation="horizontal">
              <Switch
                id="fnos_twofa"
                checked={form.fnos_twofa}
                onCheckedChange={(checked) => setForm({ ...form, fnos_twofa: checked })}
              />
              <FieldLabel htmlFor="fnos_twofa">此账号使用双重验证</FieldLabel>
            </Field>
            {form.fnos_twofa ? (
              <Field>
                <FieldLabel htmlFor="fnos_totp_secret">两步验证密钥</FieldLabel>
                <Input
                  id="fnos_totp_secret"
                  type="password"
                  autoComplete="off"
                  value={form.fnos_totp_secret}
                  placeholder={
                    settings.fnos_totp_secret_set ? "已保存，留空则不修改" : "填写密钥，或粘贴 otpauth:// 令牌"
                  }
                  onChange={(event) => setForm({ ...form, fnos_totp_secret: event.target.value })}
                />
                <FieldDescription>
                  绑定验证器时显示的密钥。otpauth 令牌里已经包含同一密钥，填其中一个即可。保存后由本服务自动生成验证码。
                </FieldDescription>
              </Field>
            ) : null}
            {status?.twofa_setup_required ? (
              <Alert>
                <AlertTitle>请先绑定验证器</AlertTitle>
                <AlertDescription>
                  这个账号被要求开启两步验证，但还没有绑定验证器。请先登录飞牛网页完成绑定。
                </AlertDescription>
              </Alert>
            ) : null}
            {status?.twofa_required ? (
              <Field>
                <FieldLabel htmlFor="fnos_otp">两步验证码</FieldLabel>
                <div className="flex flex-col gap-2 sm:flex-row">
                  <Input
                    id="fnos_otp"
                    inputMode="numeric"
                    autoComplete="one-time-code"
                    maxLength={6}
                    value={otp}
                    placeholder="6 位数字"
                    onChange={(event) => setOtp(event.target.value.replace(/\D/g, "").slice(0, 6))}
                    onKeyDown={(event) => {
                      if (event.key === "Enter" && otp.length === 6) void verifyOtp()
                    }}
                  />
                  <Button disabled={verifying || otp.length !== 6} onClick={() => void verifyOtp()}>
                    提交验证码
                  </Button>
                </div>
                <FieldDescription>从验证器读取当前验证码。本机将被标记为受信任设备。</FieldDescription>
              </Field>
            ) : null}
            <Field>
              <FieldLabel htmlFor="qbit_api_key">qBittorrent ApiKey</FieldLabel>
              <Input
                id="qbit_api_key"
                value={form.qbit_api_key}
                onChange={(event) => setForm({ ...form, qbit_api_key: event.target.value })}
              />
              <FieldDescription>ANI-RSS 要求以 qbt_ 开头。</FieldDescription>
            </Field>
            <Field>
              <FieldLabel htmlFor="default_save_path">默认保存位置</FieldLabel>
              <Input
                id="default_save_path"
                value={form.default_save_path}
                onChange={(event) => setForm({ ...form, default_save_path: event.target.value })}
              />
            </Field>
            <Field>
              <FieldLabel htmlFor="path_map_from">路径映射来源</FieldLabel>
              <Input
                id="path_map_from"
                value={form.path_map_from}
                placeholder="/Media"
                onChange={(event) => setForm({ ...form, path_map_from: event.target.value })}
              />
            </Field>
            <Field>
              <FieldLabel htmlFor="path_map_to">路径映射目标</FieldLabel>
              <Input
                id="path_map_to"
                value={form.path_map_to}
                placeholder="/应用文件/xunlei/downloads"
                onChange={(event) => setForm({ ...form, path_map_to: event.target.value })}
              />
            </Field>
          </FieldGroup>
        </CardContent>
        <CardFooter>
          <Button disabled={saving} onClick={() => void save()}>
            保存设置
          </Button>
        </CardFooter>
      </Card>
      <Card>
        <CardHeader>
          <CardTitle>当前连接</CardTitle>
          <CardDescription>用于确认迅雷设备和下载根目录。</CardDescription>
        </CardHeader>
        <CardContent className="flex flex-col gap-3">
          <div className="flex flex-col gap-1">
            <span className="text-muted-foreground">设备</span>
            <span>{status?.device_name || "未连接"}</span>
          </div>
          <Separator />
          <div className="flex flex-col gap-1">
            <span className="text-muted-foreground">下载根目录</span>
            {(status?.roots || []).length === 0 ? (
              <span>暂无</span>
            ) : (
              status?.roots.map((root) => (
                <span key={root.id} className="break-all">
                  {root.alias || root.name}
                </span>
              ))
            )}
          </div>
        </CardContent>
      </Card>
    </div>
  )
}

function TaskDialog({
  task,
  onClose,
  onRefresh,
}: {
  task: Task | null
  onClose: () => void
  onRefresh: () => Promise<void>
}) {
  if (!task) return null

  async function run(action: () => Promise<unknown>, message: string) {
    try {
      await action()
      toast.success(message)
      await onRefresh()
      onClose()
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "操作失败")
    }
  }

  return (
    <Dialog open={Boolean(task)} onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="flex max-h-[min(90vh,42rem)] w-[min(42rem,calc(100%-2rem))] flex-col gap-4 overflow-hidden sm:max-w-2xl">
        <DialogHeader className="min-w-0 pr-8">
          <DialogTitle className="pr-2 leading-snug break-all">{task.name}</DialogTitle>
          <DialogDescription className="break-all">
            {task.hash} · {task.save_path}
            {task.rename_pending ? " · 完成后改名" : ""}
          </DialogDescription>
        </DialogHeader>
        <div className="flex min-h-0 min-w-0 flex-1 flex-col gap-3 overflow-hidden">
          <div className="flex flex-col gap-1">
            <Progress value={Math.round(task.progress * 100)} />
            <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
              <span>{stateLabel(task.state)}</span>
              <span>{Math.round(task.progress * 100)}%</span>
              <span>{formatBytes(task.dlspeed)}/s</span>
              {task.error ? <span className="text-destructive">{task.error}</span> : null}
            </div>
          </div>
          {task.files.length === 0 ? (
            <p className="text-sm text-muted-foreground">还没有解析到文件列表。</p>
          ) : (
            <div className="min-h-0 min-w-0 overflow-auto">
              <Table className="table-fixed">
                <TableHeader>
                  <TableRow>
                    <TableHead>文件</TableHead>
                    <TableHead className="w-24">大小</TableHead>
                    <TableHead className="w-20">优先级</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {task.files.map((file) => (
                    <TableRow key={`${file.index}-${file.name}`}>
                      <TableCell className="max-w-0 truncate" title={file.name}>
                        {file.name}
                      </TableCell>
                      <TableCell>{formatBytes(file.size)}</TableCell>
                      <TableCell>{file.priority > 0 ? "下载" : "跳过"}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>
          )}
        </div>
        <DialogFooter className="shrink-0">
          <Button variant="outline" onClick={() => void run(() => api.pause(task.hash), "已暂停")}>
            <PauseIcon data-icon="inline-start" />
            暂停
          </Button>
          <Button variant="outline" onClick={() => void run(() => api.start(task.hash), "已开始")}>
            <PlayIcon data-icon="inline-start" />
            开始
          </Button>
          <Button
            variant="destructive"
            onClick={() => void run(() => api.remove(task.hash, false), "已删除任务")}
          >
            <Trash2Icon data-icon="inline-start" />
            删除
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
