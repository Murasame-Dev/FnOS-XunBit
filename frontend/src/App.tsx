import { useEffect, useMemo, useState, type ReactNode } from "react"
import {
  ActivityIcon,
  CheckCircle2Icon,
  ChevronLeftIcon,
  ChevronRightIcon,
  DownloadIcon,
  FolderIcon,
  GaugeIcon,
  HardDriveIcon,
  KeyRoundIcon,
  PauseIcon,
  PlayIcon,
  PlusIcon,
  RefreshCwIcon,
  ScrollTextIcon,
  SearchIcon,
  ServerIcon,
  SettingsIcon,
  ShieldIcon,
  Trash2Icon,
  UserIcon,
} from "lucide-react"
import { toast } from "sonner"

import { api, type DirMap, type LogItem, type Session, type Settings, type Status, type StreamPayload, type Task } from "@/lib/api"
import { ThemeToggle } from "@/components/theme-toggle"
import { useTheme } from "@/components/theme-provider"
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
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { Textarea } from "@/components/ui/textarea"
import { Toaster } from "@/components/ui/sonner"
import { TooltipProvider } from "@/components/ui/tooltip"

type View = "tasks" | "add" | "settings" | "logs"

function formatBytes(value: number) {
  if (!value) return "0 B"
  const units = ["B", "KB", "MB", "GB", "TB"]
  let size = value
  let index = 0
  while (size >= 1024 && index < units.length - 1) {
    size /= 1024
    index += 1
  }
  const digits = index === 0 ? 0 : index >= 3 ? 0 : 1
  return `${size.toFixed(digits)} ${units[index]}`
}

function formatTrafficGb(value: number) {
  return `${(Math.max(value, 0) / 1024 ** 3).toFixed(2)} GB`
}

function formatTrafficDetail(traffic?: { remaining?: number; usage?: number; limit?: number }) {
  const remaining = formatTrafficGb(traffic?.remaining || 0)
  const usage = formatTrafficGb(traffic?.usage || 0)
  const limit = formatTrafficGb(traffic?.limit || 0)
  return `剩余 ${remaining}，已用 ${usage}，总额 ${limit}`
}

function StateBadge({ state }: { state: string }) {
  const icon =
    state === "downloading" || state === "queuedDL" || state === "metaDL" ? (
      <ActivityIcon />
    ) : state === "error" ? (
      <ShieldIcon />
    ) : state === "stoppedDL" ? (
      <PauseIcon />
    ) : (
      <CheckCircle2Icon />
    )
  return (
    <Badge variant={state === "error" ? "destructive" : "secondary"}>
      {icon}
      {stateLabel(state)}
    </Badge>
  )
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
  const [session, setSession] = useState<Session | null>(null)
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
    void api.session().then(setSession).catch(() => {
      setSession({ setup_complete: false, authenticated: false, ui_user: "" })
    })
  }, [])

  useEffect(() => {
    if (!session?.authenticated) return
    void api.settings().then(setSettings).catch(() => undefined)
    const source = new EventSource("/api/ui/stream", { withCredentials: true })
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
  }, [session?.authenticated])

  const selected = tasks.find((task) => task.hash === selectedHash) ?? null

  const activeCount = useMemo(
    () => tasks.filter((task) => ["downloading", "queuedDL", "metaDL"].includes(task.state)).length,
    [tasks]
  )

  if (!session) {
    return (
      <div className="flex min-h-svh items-center justify-center text-sm text-muted-foreground">
        正在检查登录状态…
      </div>
    )
  }

  if (!session.setup_complete) {
    return (
      <GetStarted
        onDone={async () => {
          setSession(await api.session())
        }}
      />
    )
  }

  if (!session.authenticated) {
    return (
      <LoginView
        username={session.ui_user}
        onDone={async () => {
          setSession(await api.session())
        }}
      />
    )
  }

  return (
    <TooltipProvider>
      <SidebarProvider>
        <Sidebar>
          <SidebarHeader className="gap-1 px-3 py-4">
            <div className="flex items-center gap-2 px-1">
              <img src="/favicon.svg" alt="" className="size-7 rounded-md" />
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
                  <SidebarMenuItem>
                    <SidebarMenuButton isActive={view === "logs"} onClick={() => setView("logs")}>
                      <ScrollTextIcon />
                      <span>日志</span>
                    </SidebarMenuButton>
                  </SidebarMenuItem>
                </SidebarMenu>
              </SidebarGroupContent>
            </SidebarGroup>
          </SidebarContent>
          <SidebarFooter className="px-3 py-3">
            <div className="flex flex-col gap-2 text-xs text-muted-foreground">
              <div className="flex items-center justify-between gap-2">
                <span>{status?.connected ? status.device_name || "迅雷已连接" : "迅雷未连接"}</span>
                <Badge variant={status?.connected ? "secondary" : "outline"}>
                  {status?.connected ? "在线" : "离线"}
                </Badge>
              </div>
              <div className="flex flex-col gap-1">
                <span className="inline-flex items-center gap-1">
                  <GaugeIcon className="size-3.5" />
                  流量
                </span>
                <span className={status?.traffic_blocked ? "text-destructive" : ""}>
                  {status?.connected ? formatTrafficDetail(status.traffic) : "未知"}
                </span>
              </div>
            </div>
          </SidebarFooter>
        </Sidebar>
        <SidebarInset>
          <header className="flex items-center gap-3 border-b px-4 py-3">
            <SidebarTrigger />
            <div className="flex min-w-0 flex-1 flex-col">
              <h1 className="truncate text-base font-medium">
                {view === "tasks" ? "下载任务" : view === "add" ? "添加任务" : view === "logs" ? "运行日志" : "连接设置"}
              </h1>
              <p className="truncate text-xs text-muted-foreground">
                ANI-RSS 把这里当作 qBittorrent 使用
              </p>
            </div>
            <ThemeToggle />
            <Button
              variant="outline"
              size="sm"
              onClick={async () => {
                await api.logout()
                setSession(await api.session())
              }}
            >
              退出
            </Button>
            <Button variant="outline" size="sm" onClick={() => void refresh()}>
              <RefreshCwIcon data-icon="inline-start" />
              刷新
            </Button>
          </header>
          <main className="flex flex-1 flex-col gap-4 p-4">
            {status?.traffic_blocked ? (
              <Alert>
                <AlertTitle>剩余流量低于阈值</AlertTitle>
                <AlertDescription>
                  当前{formatTrafficDetail(status.traffic)}，已停止接收新的下载请求，并暂停进行中的任务。
                </AlertDescription>
              </Alert>
            ) : null}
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
            {view === "logs" ? <LogsView /> : null}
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

function AuthShell({
  title,
  description,
  children,
}: {
  title: string
  description: string
  children: ReactNode
}) {
  return (
    <div className="flex min-h-svh items-center justify-center bg-background p-4">
      <Card className="w-full max-w-lg">
        <CardHeader>
          <div className="mb-2 flex items-center gap-2">
            <img src="/favicon.svg" alt="" className="size-8 rounded-md" />
            <span className="font-medium">XunBit</span>
          </div>
          <CardTitle>{title}</CardTitle>
          <CardDescription>{description}</CardDescription>
        </CardHeader>
        <CardContent>{children}</CardContent>
      </Card>
    </div>
  )
}

function GetStarted({ onDone }: { onDone: () => Promise<void> }) {
  const [form, setForm] = useState({
    ui_user: "admin",
    ui_pass: "",
  })
  const [saving, setSaving] = useState(false)

  async function submit() {
    setSaving(true)
    try {
      await api.setup(form)
      toast.success("初次配置已完成")
      await onDone()
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "配置失败")
    } finally {
      setSaving(false)
    }
  }

  return (
    <AuthShell title="Get Started" description="第一次启动只需要设置登录用的账号和密码。">
      <FieldGroup>
        <Field>
          <FieldLabel htmlFor="setup_ui_user">账号</FieldLabel>
          <Input
            id="setup_ui_user"
            value={form.ui_user}
            onChange={(event) => setForm({ ...form, ui_user: event.target.value })}
          />
        </Field>
        <Field>
          <FieldLabel htmlFor="setup_ui_pass">密码</FieldLabel>
          <Input
            id="setup_ui_pass"
            type="password"
            value={form.ui_pass}
            onChange={(event) => setForm({ ...form, ui_pass: event.target.value })}
            onKeyDown={(event) => {
              if (event.key === "Enter" && form.ui_user && form.ui_pass) void submit()
            }}
          />
        </Field>
        <Button disabled={saving || !form.ui_user || !form.ui_pass} onClick={() => void submit()}>
          完成配置
        </Button>
      </FieldGroup>
    </AuthShell>
  )
}

function LoginView({
  username,
  onDone,
}: {
  username: string
  onDone: () => Promise<void>
}) {
  const [form, setForm] = useState({ username: username || "", password: "" })
  const [saving, setSaving] = useState(false)

  async function submit() {
    setSaving(true)
    try {
      await api.login(form.username, form.password)
      await onDone()
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "登录失败")
    } finally {
      setSaving(false)
    }
  }

  return (
    <AuthShell title="登录 XunBit" description="进行任务和设置操作前，需要输入管理台账号密码。">
      <FieldGroup>
        <Field>
          <FieldLabel htmlFor="login_user">账号</FieldLabel>
          <Input
            id="login_user"
            value={form.username}
            onChange={(event) => setForm({ ...form, username: event.target.value })}
          />
        </Field>
        <Field>
          <FieldLabel htmlFor="login_pass">密码</FieldLabel>
          <Input
            id="login_pass"
            type="password"
            value={form.password}
            onChange={(event) => setForm({ ...form, password: event.target.value })}
            onKeyDown={(event) => {
              if (event.key === "Enter") void submit()
            }}
          />
        </Field>
        <Button disabled={saving || !form.username || !form.password} onClick={() => void submit()}>
          登录
        </Button>
      </FieldGroup>
    </AuthShell>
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
  const [query, setQuery] = useState("")
  const [page, setPage] = useState(1)
  const pageSize = 20
  const filtered = useMemo(() => {
    const keyword = query.trim().toLowerCase()
    if (!keyword) return tasks
    return tasks.filter((task) =>
      [task.name, task.hash, task.save_path, task.category, task.tags, stateLabel(task.state)]
        .join(" ")
        .toLowerCase()
        .includes(keyword)
    )
  }, [query, tasks])
  const pageCount = Math.max(1, Math.ceil(filtered.length / pageSize))
  const currentPage = Math.min(page, pageCount)
  const visible = filtered.slice((currentPage - 1) * pageSize, currentPage * pageSize)

  useEffect(() => {
    setPage(1)
  }, [query])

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
            <CardDescription className="flex items-center gap-1.5">
              <DownloadIcon className="size-3.5" />
              全部任务
            </CardDescription>
            <CardTitle>{tasks.length}</CardTitle>
          </CardHeader>
        </Card>
        <Card size="sm">
          <CardHeader>
            <CardDescription className="flex items-center gap-1.5">
              <ActivityIcon className="size-3.5" />
              进行中
            </CardDescription>
            <CardTitle>{activeCount}</CardTitle>
          </CardHeader>
        </Card>
        <Card size="sm">
          <CardHeader>
            <CardDescription className="flex items-center gap-1.5">
              <CheckCircle2Icon className="size-3.5" />
              已完成
            </CardDescription>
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
            <CardTitle className="flex items-center gap-2">
              <DownloadIcon className="size-4" />
              任务列表
            </CardTitle>
            <CardDescription>点击一行查看文件和操作。每页最多显示 20 个任务。</CardDescription>
          </CardHeader>
          <CardContent className="flex flex-col gap-3">
            <div className="relative">
              <SearchIcon className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-muted-foreground" />
              <Input
                value={query}
                onChange={(event) => setQuery(event.target.value)}
                placeholder="搜索名称、状态、保存位置或标签"
                className="pl-8"
              />
            </div>
            {visible.length === 0 ? (
              <div className="rounded-md border px-3 py-8 text-center text-sm text-muted-foreground">
                没有匹配的任务
              </div>
            ) : (
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>
                      <span className="inline-flex items-center gap-1.5">
                        <DownloadIcon className="size-3.5" />
                        名称
                      </span>
                    </TableHead>
                    <TableHead>
                      <span className="inline-flex items-center gap-1.5">
                        <ActivityIcon className="size-3.5" />
                        状态
                      </span>
                    </TableHead>
                    <TableHead>进度</TableHead>
                    <TableHead>
                      <span className="inline-flex items-center gap-1.5">
                        <GaugeIcon className="size-3.5" />
                        速度
                      </span>
                    </TableHead>
                    <TableHead>
                      <span className="inline-flex items-center gap-1.5">
                        <FolderIcon className="size-3.5" />
                        保存位置
                      </span>
                    </TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {visible.map((task) => (
                    <TableRow key={task.hash} className="cursor-pointer" onClick={() => onSelect(task)}>
                      <TableCell className="max-w-72 truncate font-medium">
                        <span className="inline-flex items-center gap-1.5">
                          <DownloadIcon className="size-3.5 text-muted-foreground" />
                          {task.name}
                        </span>
                      </TableCell>
                      <TableCell>
                        <StateBadge state={task.state} />
                      </TableCell>
                      <TableCell className="min-w-36">
                        <div className="flex flex-col gap-1">
                          <Progress value={Math.round(task.progress * 100)} />
                          <span className="text-xs text-muted-foreground">
                            {Math.round(task.progress * 100)}%
                          </span>
                        </div>
                      </TableCell>
                      <TableCell>
                        <span className="inline-flex items-center gap-1.5">
                          <GaugeIcon className="size-3.5 text-muted-foreground" />
                          {formatBytes(task.dlspeed)}/s
                        </span>
                      </TableCell>
                      <TableCell className="max-w-56 truncate">
                        <span className="inline-flex items-center gap-1.5">
                          <FolderIcon className="size-3.5 text-muted-foreground" />
                          {task.save_path}
                        </span>
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            )}
          </CardContent>
          <CardFooter className="flex flex-wrap items-center justify-between gap-2">
            <Button variant="outline" onClick={() => void onRefresh()}>
              <RefreshCwIcon data-icon="inline-start" />
              同步迅雷状态
            </Button>
            <div className="flex items-center gap-2 text-sm text-muted-foreground">
              <span>
                {filtered.length} 个任务，第 {currentPage}/{pageCount} 页
              </span>
              <Button
                variant="outline"
                size="sm"
                disabled={currentPage <= 1}
                onClick={() => setPage((value) => Math.max(1, value - 1))}
              >
                <ChevronLeftIcon data-icon="inline-start" />
                上一页
              </Button>
              <Button
                variant="outline"
                size="sm"
                disabled={currentPage >= pageCount}
                onClick={() => setPage((value) => Math.min(pageCount, value + 1))}
              >
                下一页
                <ChevronRightIcon data-icon="inline-end" />
              </Button>
            </div>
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
            <FieldDescription>最终保存位置。可以是迅雷目录，也可以是飞牛账号能写入的路径，例如 /vol1/1001/番剧。</FieldDescription>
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
  const { theme, setTheme } = useTheme()
  const [form, setForm] = useState({
    fnos_url: settings.fnos_url,
    fnos_user: settings.fnos_user,
    fnos_pass: "",
    fnos_twofa: settings.fnos_twofa,
    fnos_totp_secret: "",
    ui_user: settings.ui_user,
    ui_pass: "",
    qbit_user: settings.qbit_user,
    qbit_pass: "",
    qbit_api_key: "",
    default_save_path: settings.default_save_path,
    temp_path_enabled: settings.temp_path_enabled,
    temp_path: settings.temp_path,
    path_map_from: settings.path_map_from,
    path_map_to: settings.path_map_to,
    traffic_limit_enabled: settings.traffic_limit_enabled,
    traffic_threshold_gb: settings.traffic_threshold_gb,
  })
  const [dirMaps, setDirMaps] = useState<DirMap[]>(settings.dir_maps || [])
  const [saving, setSaving] = useState(false)
  const [sniffing, setSniffing] = useState(false)
  const [otp, setOtp] = useState("")
  const [verifying, setVerifying] = useState(false)

  async function save() {
    setSaving(true)
    try {
      const saved = await api.saveSettings({ ...form, dir_maps: dirMaps })
      toast.success("设置已保存")
      if (saved.qbit_api_key) {
        toast.success(`新的 ApiKey：${saved.qbit_api_key}`)
      }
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
          <CardTitle className="flex items-center gap-2">
            <SettingsIcon className="size-4" />
            设置
          </CardTitle>
          <CardDescription>按分区修改连接、下载、映射和接口配置。</CardDescription>
        </CardHeader>
        <CardContent>
          <Tabs defaultValue="account">
            <TabsList className="mb-4 flex h-auto w-full flex-wrap">
              <TabsTrigger value="account">
                <UserIcon />
                账号连接
              </TabsTrigger>
              <TabsTrigger value="download">
                <HardDriveIcon />
                下载与流量
              </TabsTrigger>
              <TabsTrigger value="mapping">
                <FolderIcon />
                目录映射
              </TabsTrigger>
              <TabsTrigger value="api">
                <KeyRoundIcon />
                接口密钥
              </TabsTrigger>
            </TabsList>
            <TabsContent value="account">
          <FieldGroup>
            <Field>
              <FieldLabel className="flex items-center gap-1.5">
                <SettingsIcon className="size-3.5" />
                外观
              </FieldLabel>
              <div className="flex flex-wrap gap-2">
                <Button
                  type="button"
                  size="sm"
                  variant={theme === "light" ? "default" : "outline"}
                  onClick={() => setTheme("light")}
                >
                  浅色
                </Button>
                <Button
                  type="button"
                  size="sm"
                  variant={theme === "dark" ? "default" : "outline"}
                  onClick={() => setTheme("dark")}
                >
                  深色
                </Button>
                <Button
                  type="button"
                  size="sm"
                  variant={theme === "system" ? "default" : "outline"}
                  onClick={() => setTheme("system")}
                >
                  跟随系统
                </Button>
              </div>
              <FieldDescription>立即生效，并记住这次选择。</FieldDescription>
            </Field>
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
              <FieldLabel htmlFor="ui_user">管理台账号</FieldLabel>
              <Input
                id="ui_user"
                value={form.ui_user}
                onChange={(event) => setForm({ ...form, ui_user: event.target.value })}
              />
            </Field>
            <Field>
              <FieldLabel htmlFor="ui_pass">管理台密码</FieldLabel>
              <Input
                id="ui_pass"
                type="password"
                value={form.ui_pass}
                placeholder={settings.ui_pass_set ? "已保存，留空则不修改" : ""}
                onChange={(event) => setForm({ ...form, ui_pass: event.target.value })}
              />
            </Field>
          </FieldGroup>
            </TabsContent>
            <TabsContent value="api">
          <FieldGroup>
            <Field>
              <FieldLabel htmlFor="qbit_user">qBittorrent 账号</FieldLabel>
              <Input
                id="qbit_user"
                value={form.qbit_user}
                onChange={(event) => setForm({ ...form, qbit_user: event.target.value })}
              />
            </Field>
            <Field>
              <FieldLabel htmlFor="qbit_pass">qBittorrent 密码</FieldLabel>
              <Input
                id="qbit_pass"
                type="password"
                value={form.qbit_pass}
                placeholder={settings.qbit_pass_set ? "已保存，留空则不修改" : ""}
                onChange={(event) => setForm({ ...form, qbit_pass: event.target.value })}
              />
            </Field>
            <Field>
              <FieldLabel htmlFor="qbit_api_key">qBittorrent ApiKey</FieldLabel>
              <div className="flex flex-col gap-2 sm:flex-row">
                <Input
                  id="qbit_api_key"
                  value={form.qbit_api_key}
                  placeholder={settings.qbit_api_key_set ? "已哈希保存，留空则不修改" : "qbt_..."}
                  onChange={(event) => setForm({ ...form, qbit_api_key: event.target.value })}
                />
                <Button
                  type="button"
                  variant="outline"
                  onClick={async () => {
                    try {
                      const rotated = await api.rotateApiKey()
                      setForm({ ...form, qbit_api_key: rotated.qbit_api_key })
                      toast.success("已生成新的 ApiKey，请立即复制")
                    } catch (error) {
                      toast.error(error instanceof Error ? error.message : "生成失败")
                    }
                  }}
                >
                  重新生成
                </Button>
              </div>
              <FieldDescription>ANI-RSS 要求以 qbt_ 开头。本地只保存哈希，明文只在生成时显示一次。</FieldDescription>
            </Field>
          </FieldGroup>
            </TabsContent>
            <TabsContent value="download">
          <FieldGroup>
            <Field>
              <FieldLabel htmlFor="default_save_path">默认保存位置</FieldLabel>
              <Input
                id="default_save_path"
                value={form.default_save_path}
                onChange={(event) => setForm({ ...form, default_save_path: event.target.value })}
              />
              <FieldDescription>
                最终保存位置可以是迅雷目录，也可以是当前飞牛账号能写入的路径，例如 `/vol1/1001/番剧`。如果最终位置不在迅雷下载根目录里，会先下到临时目录或迅雷默认目录，完成后再移动。
              </FieldDescription>
            </Field>
            <Field orientation="horizontal">
              <Switch
                id="temp_path_enabled"
                checked={form.temp_path_enabled}
                onCheckedChange={(checked) => setForm({ ...form, temp_path_enabled: checked })}
              />
              <FieldLabel htmlFor="temp_path_enabled">启用临时下载位置</FieldLabel>
            </Field>
            {form.temp_path_enabled ? (
              <Field>
                <FieldLabel htmlFor="temp_path">临时下载位置</FieldLabel>
                <Input
                  id="temp_path"
                  value={form.temp_path}
                  placeholder="/应用文件/xunlei/downloads/incomplete"
                  onChange={(event) => setForm({ ...form, temp_path: event.target.value })}
                />
                <FieldDescription>
                  迅雷会先写到这个临时目录。下载完成后，XunBit 会通过飞牛文件接口把文件移到最终保存位置。临时目录需要放在迅雷可见路径下，例如 `/应用文件/xunlei/downloads/incomplete`。
                </FieldDescription>
              </Field>
            ) : null}
            <Field orientation="horizontal">
              <Switch
                id="traffic_limit_enabled"
                checked={form.traffic_limit_enabled}
                onCheckedChange={(checked) => setForm({ ...form, traffic_limit_enabled: checked })}
              />
              <FieldLabel htmlFor="traffic_limit_enabled">流量低于阈值时停止下载</FieldLabel>
            </Field>
            {form.traffic_limit_enabled ? (
              <Field>
                <FieldLabel htmlFor="traffic_threshold_gb">剩余流量阈值（GB）</FieldLabel>
                <Input
                  id="traffic_threshold_gb"
                  type="number"
                  min="0"
                  step="0.1"
                  value={form.traffic_threshold_gb}
                  onChange={(event) =>
                    setForm({ ...form, traffic_threshold_gb: Number(event.target.value) || 0 })
                  }
                />
                <FieldDescription>
                  当前{status?.connected ? formatTrafficDetail(status.traffic) : "剩余流量未知"}
                  。低于该阈值后会拒绝新的下载请求，并暂停进行中的任务。
                </FieldDescription>
              </Field>
            ) : (
              <FieldDescription>
                当前{status?.connected ? formatTrafficDetail(status.traffic) : "剩余流量未知"}。
              </FieldDescription>
            )}
          </FieldGroup>
            </TabsContent>
            <TabsContent value="mapping">
          <FieldGroup>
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
            <Field>
              <div className="flex items-center justify-between gap-2">
                <FieldLabel>原始目录映射</FieldLabel>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  disabled={sniffing}
                  onClick={async () => {
                    setSniffing(true)
                    try {
                      const payload = await api.sniffDirMaps()
                      setDirMaps(payload.dir_maps)
                      toast.success("已填入嗅探到的原始目录，保存设置后才会生效")
                    } catch (error) {
                      toast.error(error instanceof Error ? error.message : "嗅探失败")
                    } finally {
                      setSniffing(false)
                    }
                  }}
                >
                  {sniffing ? "嗅探中…" : "自动嗅探"}
                </Button>
              </div>
              <FieldDescription>
                默认不会自动配置。请先点「自动嗅探」填入原始目录，确认后再保存。保存后，提交任务时才会把原始路径转换成迅雷目录。
              </FieldDescription>
              <div className="flex flex-col gap-2">
                {dirMaps.map((item, index) => (
                  <div key={`${item.original}-${index}`} className="grid gap-2 md:grid-cols-[1fr_1fr_auto]">
                    <Input
                      value={item.original}
                      placeholder="/vol1/团队文件/影视文件"
                      onChange={(event) => {
                        const next = [...dirMaps]
                        next[index] = { ...item, original: event.target.value }
                        setDirMaps(next)
                      }}
                    />
                    <Input
                      value={item.xunlei}
                      placeholder="/存储空间1/团队文件/影视文件"
                      onChange={(event) => {
                        const next = [...dirMaps]
                        next[index] = { ...item, xunlei: event.target.value }
                        setDirMaps(next)
                      }}
                    />
                    <Button
                      type="button"
                      variant="outline"
                      onClick={() => setDirMaps(dirMaps.filter((_, current) => current !== index))}
                    >
                      删除
                    </Button>
                  </div>
                ))}
                <Button
                  type="button"
                  variant="outline"
                  onClick={() => setDirMaps([...dirMaps, { original: "", xunlei: "" }])}
                >
                  添加映射
                </Button>
              </div>
            </Field>
          </FieldGroup>
            </TabsContent>
          </Tabs>
        </CardContent>
        <CardFooter>
          <Button disabled={saving} onClick={() => void save()}>
            保存设置
          </Button>
        </CardFooter>
      </Card>
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <ServerIcon className="size-4" />
            当前连接
          </CardTitle>
          <CardDescription>用于确认迅雷设备、剩余流量和下载根目录。</CardDescription>
        </CardHeader>
        <CardContent className="flex flex-col gap-3">
          <div className="flex flex-col gap-1">
            <span className="inline-flex items-center gap-1.5 text-muted-foreground">
              <ServerIcon className="size-3.5" />
              设备
            </span>
            <span>{status?.device_name || "未连接"}</span>
          </div>
          <Separator />
          <div className="flex flex-col gap-1">
            <span className="inline-flex items-center gap-1.5 text-muted-foreground">
              <GaugeIcon className="size-3.5" />
              剩余流量
            </span>
            <span>
              {status?.connected ? formatTrafficDetail(status.traffic) : "未知"}
            </span>
          </div>
          <Separator />
          <div className="flex flex-col gap-1">
            <span className="inline-flex items-center gap-1.5 text-muted-foreground">
              <FolderIcon className="size-3.5" />
              下载根目录
            </span>
            {(status?.roots || []).length === 0 ? (
              <span>暂无</span>
            ) : (
              status?.roots.map((root) => (
                <span key={root.id} className="break-all">
                  {(root.alias || root.name) + (root.real ? ` ← ${root.real}` : "")}
                </span>
              ))
            )}
          </div>
        </CardContent>
      </Card>
    </div>
  )
}

function LogsView() {
  const [items, setItems] = useState<LogItem[]>([])
  const [source, setSource] = useState("")
  const [loading, setLoading] = useState(true)

  async function refresh() {
    try {
      const payload = await api.logs(source)
      setItems(payload.items)
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "读取日志失败")
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    void refresh()
    const timer = window.setInterval(() => void refresh(), 3000)
    return () => window.clearInterval(timer)
  }, [source])

  return (
    <Card>
      <CardHeader>
        <CardTitle>运行日志</CardTitle>
        <CardDescription>记录路径映射、迅雷接口调用和任务失败原因，便于排查下载问题。</CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        <div className="flex flex-wrap gap-2">
          {[
            ["", "全部"],
            ["mapping", "路径映射"],
            ["xunlei", "迅雷"],
            ["task", "任务"],
            ["move", "移动"],
          ].map(([value, label]) => (
            <Button
              key={value || "all"}
              size="sm"
              variant={source === value ? "default" : "outline"}
              onClick={() => setSource(value)}
            >
              {label}
            </Button>
          ))}
          <Button size="sm" variant="outline" onClick={() => void refresh()}>
            刷新
          </Button>
          <Button
            size="sm"
            variant="outline"
            onClick={() => {
              window.open("/api/ui/logs/download", "_blank")
            }}
          >
            下载
          </Button>
          <Button
            size="sm"
            variant="outline"
            onClick={async () => {
              await api.clearLogs()
              await refresh()
            }}
          >
            清空
          </Button>
        </div>
        <div className="max-h-[70vh] overflow-auto rounded-md border bg-muted/30 p-3 font-mono text-xs">
          {loading ? (
            <div className="text-muted-foreground">正在读取日志…</div>
          ) : items.length === 0 ? (
            <div className="text-muted-foreground">暂无日志</div>
          ) : (
            items.map((item, index) => (
              <div key={`${item.time}-${index}`} className="border-b border-border/60 py-2 last:border-0">
                <div className="flex flex-wrap gap-2 text-muted-foreground">
                  <span>{item.time}</span>
                  <span>{item.level}</span>
                  <span>{item.source}</span>
                </div>
                <div className="mt-1 break-all">{item.message}</div>
                {item.fields && Object.keys(item.fields).length > 0 ? (
                  <pre className="mt-1 whitespace-pre-wrap break-all text-muted-foreground">
                    {JSON.stringify(item.fields, null, 2)}
                  </pre>
                ) : null}
              </div>
            ))
          )}
        </div>
      </CardContent>
    </Card>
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
