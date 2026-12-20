# 多站点部署和日常维护

以下命令在项目根目录执行。Python 命令使用项目虚拟环境，Windows 下可把 `python` 换成 `.\.venv\Scripts\python.exe`。数据库、账号文件和原始日志应放在 Web 静态目录以外。

## 从旧版升级

1. 保留旧版程序和配置，用新版维护命令对旧库执行 `backup`，将备份放到有访问限制的独立存储。备份命令兼容版本 1–3。
2. 停止旧服务，核对 `NGX_DB`、`NGX_DEMO`、监听路径和时区。启动新版时数据库升至版本 3，按现有明细回填分钟汇总。大库首次升级需要额外时间和磁盘空间。日志、告警和已有断点继续使用。旧版未保留的访客信息与已清理的记录无法还原。一个数据库只启动一个实例。
3. 检查 `/readyz`、运行状态页、导入总数和已解决告警。回退时停止新版，把升级前的备份恢复到另一文件，旧程序的 `NGX_DB` 指向该文件。回退后需核对升级以来新产生的日志。

## 同时采集多个站点

创建 `config/sources.json`，填写清单并替换路径。支持 1–8 项，名称不重复且不超过 48 字，文件路径必须不同。相对路径以清单所在目录为准。可以使用不同格式，所有来源共用时区设置。修改配置后重启。

```json
[{"name":"web","path":"../logs/access.log","format":"auto"}]
```

```powershell
$env:NGX_SOURCES_FILE = "config/sources.json"
$env:NGX_UTC_OFFSET_MINUTES = "480"
.\start.cmd
```

此方式与 `NGX_WATCH_FILE` 互斥，自动使用 live 数据集。采集线程每轮每文件最多提交 4 批，默认每批 500 行。文件出错时单独退避，最长 60 秒。待读字节持续上升时，请检查日志增长速度、磁盘延迟与解析错误。路径是来源标识，改名不影响断点，修改路径会形成新来源。相同文件不要再上传。轮转代次拥有独立 ID，来源筛选包含此路径的所有代次。

JSON 日志格式使用 Nginx 的 `escape=json`。每行一个对象，时间必须含时区。`request_time` 为秒，可缺失，`body_bytes_sent` 为响应体字节。`http_user_agent` 可选，仅保留匹配的客户端类别。自定义字段需要先映射为下列键名。

```json
{"time_iso8601":"2024-01-15T14:30:04+08:00","remote_addr":"192.0.2.5","request_method":"GET","request_uri":"/shop","status":200,"body_bytes_sent":2048,"request_time":0.045,"http_user_agent":"ExampleAgent"}
```

## 从 Web 页面配置采集

在启动前将 `NGX_LOG_ROOT` 设为专用日志目录。Compose 已将宿主机 `./logs` 以只读方式挂载到 `/logs`。配置此项会使用 live 数据集。打开「运行状态 → 文件采集」，管理员可从目录下选择一个普通文件，命名并选择解析格式。仅列出扩展名为 `.log`、`.jsonl`、`.ndjson` 或 `.csv` 的文件，最多列出 200 个，不递归访问子目录，不跟随符号链接。请勿将敏感文件放入该目录。

环境变量、清单和页面添加的文件共用 8 个监听名额。暂停将保留断点，恢复时继续读取。请勿移走尚未读取的轮转文件。页面配置保存在数据库中，重启后仅在相同根目录生效。每个数据集分别保存模板，管理员在「运行状态 → 自定义日志格式」中先用脱敏样本预览，再命名保存。单个数据集最多 64 个模板。以下两行分别作为格式和样本输入。

```text
log_format shop '$remote_addr|$time_local|$request|$status|$body_bytes_sent|$request_time|$http_user_agent';
192.0.2.45|15/Jan/2024:09:22:10 +0800|GET /shop HTTP/1.1|200|44|0.025|Chrome/123
```

预览应显示 GET、/shop、200 和 25 ms。模板支持固定分隔符和最多 48 个不同的 `$变量`。必需 `$remote_addr`、`$status`、`$time_local` 或 `$time_iso8601`，以及 `$request` 或 `$request_method` 配合 `$uri` 或 `$request_uri`。可选字节、耗时、UA 与 Referer，其他变量跳过。分隔符出现在字段值中时可能解析失败。JSON 转义或嵌套结构建议在源端映射为内置 JSON Lines 格式。模板会保存，预览样本不会保存。

## 报告口径

- 日报按来源和分钟汇总，再按配置时区合并。活跃分钟只计算至少收到一条请求的分钟，无法据此证明日志无缺口。日报包含保留的汇总，概览、检索、访客及精确分位数使用保留的明细，两者可能存在不同的时间跨度。
- PV 估算统计返回 2xx 或 304 的 GET，过滤常见静态扩展名、`/api/`、已识别的爬虫及隐藏路径。UV 估算使用每库独立密钥生成 IP 与 UA 组合标识并在整个查询范围去重，排除已识别的爬虫和缺失 UA 的请求。共享出口和 UA 变化会带来偏差。只保存客户端分类和来源域名，不保存完整 UA 与来源 URL。
- 设置 `NGX_REGIONS_FILE` 可载入本地 UTF-8 网段标签表，表头为 `cidr,region`，最多 10 万条，优先采用匹配前缀最长的规则。例如可用文档保留网段 192.0.2.0/24 设置测试标签。真实地区数据需自行提供，修改后重启，仅对新入库的数据生效。Compose 使用容器路径，如 `/config/regions.csv`。

## 账号和访问权限

无账号文件时仅允许本机回环访问，使用本地管理员身份。**共享部署先创建账号，再设置 `NGX_USERS_FILE` 并重启。** 不要把无认证模式通过反向代理转发给其他用户。命令交互输入 12–256 个字符的口令，重复执行同名命令可以重置角色或口令。

```powershell
python -m backend.users config/users.json operator admin
python -m backend.users config/users.json analyst viewer
$env:NGX_USERS_FILE = "config/users.json"
$env:NGX_DEMO = "0"
.\start.cmd
```

| 操作 | viewer | admin |
| --- | --- | --- |
| 查看所有来源、脱敏明细、告警、运行状态、指标、API 文档 | ✓ | ✓ |
| 上传文件、管理模板与采集、执行检测、处理告警 | — | ✓ |
| 下载 CSV、查询审计记录 | — | ✓ |

浏览器通过 HTTP Basic 登录。共享访问只通过启用 HTTPS 的受控反向代理，保留原始 Host（含非默认端口）和 Authorization，限制访问网段、登录尝试频率与上传体积。避免记录 Authorization 和带检索条件的完整 URL。浏览器可能缓存身份，使用独立浏览器会话切换账号。账号文件使用独立随机盐和 PBKDF2-HMAC-SHA256，修改或删除账号后重启服务。

授权按角色生效，全部用户可查看同一数据集。不同客户需要独立的进程、数据库和账号配置。只读账号也能逐页获取可见明细。SQLite 内部保留完整 IP，请控制数据库和备份访问权限。路径中的业务标识可能仍可识别个人，应在日志源处理。

审计表跨数据集最多保留 10,000 条已认证的导入、检测、解决、导出等操作记录，页面仅列当前数据集最近 100 条。服务发送响应后写审计，写入失败将记录服务错误。登录失败、命令行维护及自动检测不属于此表的记录范围。

## Docker Compose

新安装可直接按[发行指南](RELEASE.md)使用首次安装向导。以下命令适用于预先创建外部账号的模式。使用外部账号时请明确设置 `NGX_USERS_FILE=/config/users.json`，文件缺失时拒绝启动。若使用向导，需另行保护并备份数据卷中的 `nginx_analysis.db.installation.json`。数据库备份不包含此文件。

首次构建需要联网。外部账号模式使用 [compose.yaml](../compose.yaml) 前创建 `config/users.json` 和 `logs/`。容器内使用 UID/GID 10001，需有配置目录和日志目录的读取、遍历权限。Linux 可以按以下步骤启动。Windows Docker Desktop 可用 PowerShell 创建同名目录与账号后执行相同的 Compose 命令。

```sh
mkdir -p config logs
python3 -m backend.users config/users.json operator admin
sudo chgrp 10001 config config/users.json logs
chmod 750 config logs
chmod 640 config/users.json
docker compose config --quiet
docker compose up --build -d --wait
docker compose ps
```

默认绑定宿主机 `127.0.0.1:8000`，真实数据集初始为空，显式指定的账号文件缺失时启动失败。配置和日志以只读方式挂载，数据库写入 `nginx-data` 命名卷，临时文件使用 64 MiB tmpfs。请限制同时上传的文件数。启用监听时把示例清单放到 `config/sources.json`，确认 `logs/` 有对应文件并且新轮转的文件也允许容器用户读取。在 Compose 所在目录的 `.env` 中按需加入以下内容。Windows 宿主机已有同名环境变量时请改为容器内路径或先清除。

```dotenv
NGX_SOURCES_FILE=/config/sources.json
NGX_UTC_OFFSET_MINUTES=480
NGX_DETECT_SECONDS=120
```

更新配置后执行 `docker compose up -d --force-recreate`。停止使用 `docker compose down`，保留命名卷。建议先用 `docker compose exec nginx-logs python -m backend.manage backup /data/snapshot.db` 创建新快照，再用 `docker compose cp nginx-logs:/data/snapshot.db ./snapshot.db` 复制到受保护的外部存储。每次选择未使用的目标名。

## 监控和自动检测

- `/healthz` 检查 HTTP 进程，`/readyz` 检查数据库读取、写线程、磁盘剩余至少 16 MiB、已启用的采集和检测线程及采集故障。两者免登录，仅返回布尔值。就绪失败返回 503。探针没有执行试写。
- `/metrics` 使用 Prometheus 文本格式，沿用访问控制。可监控 `nginx_logs_ready`、`nginx_logs_pending_bytes`、`nginx_logs_collector_errors`、`nginx_logs_detection_problem`。运行状态页仅在标签可见时定时刷新。
- `NGX_DETECT_SECONDS` 设 0 关闭，设 60–300 开启。立即检查一次，此后每轮结束后等待指定秒数。按服务器时间检查全部来源最近五分钟，并读取前五分钟作为上下文。访问告警页时选择「全部来源」。单来源检测需手动执行。历史样本、延迟抵达的旧日志和停机期间的窗口需要手动补检。
- 自动检测会读取额外的 30 分钟汇总以建立错误率基线。连续有效分钟不足时仍使用固定阈值。明细超过上限会按自然分钟拆分，单段加前序记录仍过多时，仅检查该段的服务级 5xx 并显示未覆盖区间。重任务互斥时本轮跳过。自动检测只写本地告警，不向外发送日志或通知。

## 自动保留期限

默认关闭。仅 live 数据集支持开启。例如设置 `NGX_DETAIL_DAYS=14` 和 `NGX_SUMMARY_DAYS=90` 时，明细及告警保留 14 天，分钟汇总保留 90 天。汇总期限为 0 时长期保留。启用汇总清理必须同时启用明细清理，汇总期限不能更短。

**开启前请备份并检查日志时间。** 自动清理从启动时开始，按事件时间删除过期记录，含未解决告警及新导入的历史数据。通过同一写入队列提交短事务，每类数据每批最多 500 条，存在积压时 2 秒后继续，出错 60 秒后重试，无积压时每小时检查。运行状态页和 `nginx_logs_retention_pending`、`nginx_logs_retention_error` 可用于监控。

## 备份、恢复与保留期

可在运行时备份，使用 SQLite 备份接口并执行 quick_check 和外键检查。账号文件、日志原件和站点清单需另外备份。命令使用 `NGX_DB` 或默认路径，可在子命令之前通过 `--db` 覆盖。

```sh
python -m backend.manage backup backups/snapshot.db
python -m backend.manage --db backups/snapshot.db verify
python -m backend.manage restore backups/snapshot.db data/restored.db
```

备份和恢复均拒绝覆盖已有文件。恢复后停止旧实例，将 `NGX_DB` 指向 `data/restored.db` 并重启。检查来源断点与仍在磁盘上的日志是否衔接。

清理前先备份并停服。默认仅预览。核对输出中的数据集、UTC 截止时间、日志和告警数量后，才执行带 `--apply` 的命令。

```sh
python -m backend.manage prune --dataset live --days 30
python -m backend.manage prune --dataset live --days 30 --apply
```

按请求或告警事件时间删除早于截止点的数据，包含未解决告警。默认保留日报汇总，若需同时删除完全过期的分钟汇总，在预览和执行时都加 `--include-summary`。每批最多 500 条，中断后可继续。保留来源、累计导入计数和断点，相同文件重传仍会去重。清理释放的页可供 SQLite 后续复用，数据库文件大小可能保持不变。
