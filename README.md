# XunBit

把飞牛 fnOS 官方迅雷包装成 qBittorrent WebAPI，方便 ANI-RSS 直接投递下载任务。

## 能力

- 兼容 ANI-RSS 使用的 qBittorrent API：Bearer `qbt_` Key、`torrents/add`、`info`、`files`、`filePrio`、`renameFile`、`start`、`delete`、`setSavePath`
- 支持 `.torrent`、磁力链、指定保存路径
- 暂停添加后改文件优先级，再开始下载
- 自带管理台，用于连接设置、任务查看和手工添加

## 启动

```bash
uv sync
copy .env.example .env
# 编辑 .env，填入飞牛地址和账号
uv run xunbit
```

默认监听 `http://127.0.0.1:8080`。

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

## 对接 ANI-RSS

1. 下载工具选择 qBittorrent
2. 地址填写 `http://<XunBit主机>:8080`
3. ApiKey 填写 `.env` 或管理台中的 `qbt_...`
4. 保存路径需能映射到迅雷可见目录，例如 `/应用文件/xunlei/downloads/...`

如果 ANI-RSS 使用 `/Media/...`，在管理台设置路径映射：

- `PATH_MAP_FROM=/Media`
- `PATH_MAP_TO=/应用文件/xunlei/downloads`

## 注意

- 飞牛账号只放在本地 `.env`
- 迅雷有任务创建次数上限，触发后需要等待额度恢复
- 下载中改名会先记录，任务完成后再尝试改文件名
