# 飞牛官方迅雷真机记录

探测主机：`http://127.0.0.1:5666`  
fnOS：`1.2.1202`，主机名 `Lsrl-Test`  
迅雷：飞牛社区版 `v3.23.5`

## 登录

- WebSocket：`ws://host:5666/websocket?type=main`
- 先取 `util.crypto.getRSAPub`，再用 AES-256-CBC + RSA PKCS#1 v1.5 加密 `user.login`
- 登录成功后使用 Cookie `fnos-token=<token>` 访问迅雷 CGI
- 设备号 `did` 需持久化。网页端形态为时间戳 + 两段随机数（base32，小写，去掉填充），受信任设备按 `did` 识别

## 两步验证

`user.login` 在 `result=succ` 时有三种结果：

1. 最终成功：带 `token` 与 `secret`（`longToken` 可选）
2. 已绑定 2FA 且设备未信任：带 `accessToken`，`isBindTwofaSecret=true`，`isTrustedDevice=false`，没有 `token`/`secret`
3. 强制 2FA 但未绑定验证器：带 `accessToken`，`isTwofaEnforced=true`，`isBindTwofaSecret=false`

已绑定 2FA 时，必须在**同一条** WebSocket 上加密发送 `user.2fa.loginVerify`：

- 字段：`code`（6 位数字）、`accessToken`、`isTrustedDevice`、`did`、`deviceName`、`deviceType`、`stay=1`、`si`
- 成功后同样返回 `token` / `secret`，用这次请求的 AES 密钥与 IV 解密 `secret`
- 错误码：`135168` 验证码错误；`102570109` 登录凭证过期，需重新 `user.login`

之后优先用已保存 token 走 `user.authToken`；token 过期（errno `135168`）再用 `longToken` 走 `user.tokenLogin`。

真机 `Lsrl`（uid 1001）探测时两步验证尚未绑定：

- `appcgi.tfa.security.v1.me.getConfig`：`isBindTwofaSecret=false`，`isTwofaEnforced=false`
- 全局 `appcgi.tfa.security.v1.twofa.getConfig`：`enabled=0`
- 因此当前 `user.login` 直接返回 `token` + `secret`，不会进入验证码挑战

`Murasame`（uid 1000）同样未绑定 2FA，密码登录保持最终成功。

## 迅雷入口

- 有效 CGI：`/cgi/ThirdParty/xunlei/index.cgi/`
- `pan_auth` 从首页 HTML 的 `function uiauth(value){ return "..." }` 提取
- 请求同时带 query `pan_auth`、`device_space` 和 header `pan-auth`

## 设备与目录

- 设备标识来自 `GET /drive/v1/tasks?type=user#runner` 的 `params.target`
- 本机形态：`device_id#<md5>`
- 默认下载根目录：
  - AliasPath：`/应用文件/xunlei/downloads/`
  - RealPath：`/var/apps/xunlei/shares/downloads/`
- 还可能出现团队文件等映射后的下载根目录，例如 `/存储空间1/团队文件/影视文件/`
- 提交任务时应使用 AliasPath 一侧的迅雷目录；原始 RealPath 或 `/vol...` 路径需要先做目录映射
- 剩余高速下载流量来自 `GET /flow/v1/about?scene=DownloadUrl` 的 `limit`/`usage`，剩余值为 `limit - usage`
- 建目录：`POST /drive/v1/files`，body 含 `parent_id`、`name`、`space`、`kind=drive#folder`
- 删文件/目录：`DELETE /drive/v1/files/{id}?space=...`

## 任务

- 解析：`POST /drive/v1/resource/list`，`urls` 支持磁力
- 创建：`POST /drive/v1/task`，`type=user#download-url`
- 多文件选择：`params.sub_file_index`，全选 `-1`；首个文件可能省略 `file_index`，视为 `0`
- 列表：`GET /drive/v1/tasks`，需要 `space`、`page_token`、`filters` JSON
- 单任务查询：用 `filters={"id":{"in":"<task_id>"}}`，不要依赖 `/tasks/{id}`
- 暂停/继续：`PATCH /drive/v1/task`，`set_params.spec = {"phase":"PHASE_TYPE_PAUSED"|"PHASE_TYPE_RUNNING"}`
- 删除任务：`DELETE /drive/v1/tasks?space=...&task_ids=...`
- 完成后改名：`PATCH /drive/v1/files/{id}`，body `{id,name,space}`

## 完成后移动

飞牛社区版迅雷没有可用的跨目录移动接口。XunBit 在任务完成后改走 fnOS 文件管理：

- 应用目录：`appcgi.filestor.getAppDirList`，本机为 `vol1/@appshare/xunlei`
- 真实下载目录：`/vol1/@appshare/xunlei/downloads`
- 移动：`file.mv`，`files` 为源路径数组，`pathTo` 为目标目录
- 该接口可以把文件从迅雷应用目录移到用户目录，例如 `/vol1/1001/...`

## 限制

- 迅雷对任务创建次数有上限，连续探测后会返回 `task_create_count_limit`
- 官方迅雷没有独立端口，必须走 fnOS `5666`
- `.torrent` 在适配器内本地解析并转成 magnet，再交给迅雷
- 迅雷只能写入下载根目录；最终保存位置若不在该根目录内，需要先下到临时目录再移动
