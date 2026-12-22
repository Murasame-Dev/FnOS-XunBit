# XunBit

把飞牛 fnOS 官方迅雷包装成 qBittorrent WebAPI，让现有的 qBittorrent 客户端和管理工具可以直接对接迅雷下载。

## 能力

- 兼容常用 qBittorrent WebAPI：Bearer `qbt_` Key、`app/version`、`app/preferences`、`app/setPreferences`、`torrents/add`、`info`、`files`、`filePrio`、`renameFile`、`start`、`delete`、`addTags`、`setAutoManagement`、`setSavePath`
- 补齐分类/标签、路径、限速、trackers、`sync/maindata`、`transfer/*`，以及 RSS/Search 空实现
- 支持 `.torrent`、磁力链、指定保存路径
- 支持临时下载位置：迅雷先写入临时目录，完成后由 XunBit 通过飞牛 `file.mv` 移到最终保存位置
- 暂停添加后改文件优先级，再开始下载
- 自带管理台，用于连接设置、任务查看和手工添加
- 支持飞牛两步验证：设置里打开「此账号使用双重验证」并填入密钥
- 首次启动进入 Get Started，只设置登录用的账号密码；之后操作前需要登录
- 管理台密码、qBittorrent 密码和 ApiKey 在本地只保存哈希
- 显示迅雷高速下载流量明细；可设置阈值，低于阈值后拒绝新的下载请求并暂停进行中的任务

## 启动

```bash
uv sync
copy config.example.json config.json
# 编辑 config.json，填入飞牛地址和账号
uv run xunbit
```

默认监听 `http://127.0.0.1:8080`。配置文件路径可用环境变量 `XUNBIT_CONFIG` 覆盖。

前端开发：

```bash
cd frontend
npm install
npm run dev
```

生产构建后由 FastAPI 托管：

```bash
cd frontend
npm run build
```

## Docker

镜像由 GitHub Actions 推到 GHCR：

```bash
copy config.docker.example.json config.json
# 编辑 config.json，填入飞牛账号
docker compose up -d
```

`docker-compose.yml` 使用 `ghcr.io/murasame-dev/fnos-xunbit:latest`。

## 对接 qBittorrent 客户端

1. 客户端类型选择 qBittorrent
2. 地址填写 `http://<XunBit主机>:8080`
3. ApiKey 填写初次引导或管理台重新生成时显示的 `qbt_...`
4. 迅雷实际写入路径需在下载根目录内，例如 `/应用文件/xunlei/downloads/...`
5. 如需临时目录，打开「启用临时下载位置」，填 `/应用文件/xunlei/downloads/incomplete`

最终保存位置可以是飞牛账号能写入的路径，例如 `/vol1/1001/番剧`。下载完成后 XunBit 会把文件从临时目录移过去。当前登录的飞牛账号需要对临时目录和最终目录都有写权限。

如果客户端使用 `/Media/...` 这类外部路径，可在管理台设置路径映射：

- `path_map_from=/Media`
- `path_map_to=/vol1/1001/Media` 或 `/应用文件/xunlei/downloads`

迅雷下载目录是原始路径映射后的地址，例如：

- `/应用文件/xunlei/downloads/`
- `/存储空间1/团队文件/影视文件/`
- `/存储空间2/团队文件/影视文件2/`

在设置里配置「原始目录映射」，把原始目录转到上述迅雷地址。这项默认是空的，不会自动写入。请先点「自动嗅探」填入检测到的原始目录，确认后再保存。保存后，提交任务时才会把映射后的路径传给迅雷。

管理台「日志」页会记录路径映射、迅雷接口错误和任务失败原因，日志文件在 `data/xunbit.log`。

## 注意

- 飞牛账号和两步验证密钥只放在本地 `config.json`
- 管理台密码、qBittorrent 密码和 ApiKey 写入 `config.json` 前会做 PBKDF2 哈希
- 迅雷有任务创建次数上限，触发后需要等待额度恢复
- 下载中改名会先记录，任务完成后再尝试改文件名
- 迅雷接口本身不能跨目录移动文件；完成后的搬移走飞牛文件管理接口
