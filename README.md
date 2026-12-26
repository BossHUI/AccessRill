<p align="center">
  <img src="frontend/static/logo.svg" width="64" height="64" alt="">
</p>

<h1 align="center">AccessRill</h1>

<p align="center">
  轻量、离线优先的 Nginx 日志分析平台，支持多站点采集、访客与流量日报、慢请求追踪、异常告警和可选的 AIOps Agent，单机 SQLite 即可运行。
</p>

> 当前预发布版本为 **v0.2.0-beta.1**。本版本加入 MCP、Agent Skills、诊断记忆和智能诊断工作台，Agent 功能默认关闭。

<p align="center">
  <a href="https://github.com/BossHUI/AccessRill/releases"><img alt="Release" src="https://img.shields.io/github/v/release/BossHUI/AccessRill?include_prereleases"></a>
  <a href="LICENSE"><img alt="MIT" src="https://img.shields.io/badge/license-MIT-blue"></a>
  <a href="https://github.com/BossHUI/AccessRill/actions/workflows/tests.yml"><img alt="Build" src="https://github.com/BossHUI/AccessRill/actions/workflows/tests.yml/badge.svg"></a>
  <a href="https://github.com/BossHUI/AccessRill/stargazers"><img alt="GitHub stars" src="https://img.shields.io/github/stars/BossHUI/AccessRill?style=flat"></a>
</p>

<p align="center">
  <code>Python 3.12+</code> · <code>FastAPI</code> · <code>SQLite</code> · <code>Vue 3</code> · <code>ECharts 5</code>
</p>

<p align="center">
  <a href="#快速开始">快速开始</a> ·
  <a href="#体验示例">体验示例</a> ·
  <a href="#接入真实日志">接入真实日志</a> ·
  <a href="docs/DEPLOY.md">部署指南</a> ·
  <a href="docs/OPERATIONS.md">团队与运维</a> ·
  <a href="README_EN.md">English</a> ·
  <a href="docs/RELEASE.md">安装包与发布</a> ·
  <a href="docs/API.md">API 文档</a> ·
  <a href="https://github.com/BossHUI/AccessRill/issues">反馈与建议</a>
</p>

上传 CSV、Nginx 文本日志或 JSON Lines，按站点查看流量，从图表追查到具体请求。最多可同时监听 8 个文件。单个 FastAPI 进程配合本地 SQLite 运行，前端和 Swagger UI 均可离线使用，无需 GPU、Node.js 或独立数据库服务。

> [!IMPORTANT]
> 从旧版升级前，请先[备份数据库](docs/OPERATIONS.md#从旧版升级)。首次启动将数据库升级到版本 3，并按现有明细回填分钟汇总。

**从 420 次请求中找出 8 次 HTTP 500** · [下载 48 秒高清演示（MP4）](https://github.com/BossHUI/AccessRill/raw/refs/heads/main/docs/demo.mp4) · [查看流量概览原图](docs/overview.png)

[![使用 test_log1.csv 从流量概览追踪错误率峰值，按路径和状态码定位 8 次 POST /api/checkout 失败请求](docs/demo.gif)](https://github.com/BossHUI/AccessRill/raw/refs/heads/main/docs/demo.mp4)

## 最新预发布

从 [Releases](https://github.com/BossHUI/AccessRill/releases) 下载 Windows 独立版、Python 离线版或 Linux amd64 镜像。独立版解压后运行 AccessRill.exe。Docker 用户可下载发布附件 compose.yaml 并运行 `docker compose up -d`。

## 功能概览

| 功能 | 可以查看或执行的操作 |
| --- | --- |
| 流量概览 | 按分钟、小时或天查看趋势，统计请求数、独立 IP、QPS、热门路径、HTTP 方法和来源网段 |
| 性能分析 | 查看 P50、P90、P95、P99、耗时覆盖率、错误率和传输流量，按平均耗时或错误率排列路径 |
| 异常告警 | 手动检测高频访问、登录失败、可疑 URI、自动化访问特征、慢响应和集中出现的 5xx，按级别筛选并标记解决 |
| 数据采集 | 同一数据集内按文件内容去重，按字节记录监听进度，支持断点续读、半行等待和文件轮转识别 |
| 日志检索 | 组合时间、站点、状态码、方法和路径条件，翻页查看脱敏明细，管理员可导出最多 5,000 条 CSV |
| 访问报告 | 查看分钟汇总生成的流量日报、独立 IP、估算 PV/UV、浏览器、操作系统、设备、来源域名和本地网段地区 |
| 采集设置 | 管理员可在运行状态页预览并保存 Nginx 格式模板，从指定目录添加文件，暂停或恢复监听 |
| 数据保留 | 按需开启过期明细、告警和分钟汇总的分批清理，默认关闭 |
| 团队协作 | 可选管理员与只读账号，查看导入、导出、检测和告警处理记录 |
| 运行维护 | 采集积压、磁盘与队列状态、Prometheus 指标、定时检测、在线备份、恢复与按保留期清理 |

## 快速开始

下载并解压项目，或克隆仓库后进入项目根目录。源码安装需要 **Python 3.12 或更高版本**。首次安装需要访问 Python 包索引，已有匹配的离线依赖包时可跳过联网下载。

### Windows

首次使用双击 [setup.cmd](setup.cmd)，安装成功后双击 [start.cmd](start.cmd)。以后只需运行 `start.cmd`。也可以在 PowerShell 中执行以下命令。

```powershell
.\setup.cmd
.\start.cmd
```

如果使用随附 `.tools/wheels` 的 Windows 离线包，请安装 **Windows x64 版 CPython 3.14**。其他平台或 Python 版本请按[离线部署说明](docs/DEPLOY.md)准备对应依赖。

### Linux

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
sh start.sh
```

启动后打开 [流量概览](http://127.0.0.1:8000/) 或 [Swagger UI](http://127.0.0.1:8000/docs)。在启动终端按 `Ctrl+C` 停止服务。

### Docker Compose

源码首次使用 `docker compose up --build -d --wait`。新卷启动后，执行 `docker compose exec nginx-logs cat /data/nginx_analysis.db.setup-token`，在 [安装向导](http://127.0.0.1:8000/) 创建管理员。已有账号文件继续按[容器部署说明](docs/OPERATIONS.md#docker-compose)启动。也可查看 [GitHub Releases](https://github.com/BossHUI/AccessRill/releases) 获取可用版本。项目按 [MIT](LICENSE) 授权。

## 体验示例

空演示库首次启动会载入 [test_log1.csv](test_log1.csv)，其中所有记录均为独立生成的虚构请求，涵盖 2025 年 6 月 1–3 日。已有数据库继续使用原有记录。

- 全部时间共 420 次请求、122 个独立 IP、17 次错误。
- 性能分析中 P95 约 185 ms，P99 约 3,218 ms。
- 在「性能分析」中悬停查看 6 月 3 日 14 时的红色峰值，该小时的 5xx 占比为 50%。
- 向下滚动到「路径排行」，按错误率排序，`/api/checkout` 以 31.03% 排在首位。
- 在「日志检索」中输入路径 `/api/checkout` 和状态码 `500`，点击「查询」。8 次失败请求集中在 14:15:00–14:15:07 UTC，耗时 2.60–4.14 秒。
- 访问报告展示估算 PV、UV 及浏览器和设备类型。

<details>
<summary>查看日志检索、访问报告与运行状态</summary>

![日志检索](docs/logs.png)
![访问报告](docs/reports.png)
![运行状态](docs/operations.png)

</details>

## 接入真实日志

> [!IMPORTANT]
> 演示模式下上传的文件会和示例数据一起统计。请先停止演示实例，再选择以下一种方式启动。真实数据和演示数据分开统计。

### 方式一 · 手动上传

在 PowerShell 中关闭演示模式。下面的示例将没有时区的时间戳按 UTC+8 解析，请根据日志来源调整。

```powershell
$env:NGX_DEMO = "0"
$env:NGX_UTC_OFFSET_MINUTES = "480"
.\start.cmd
```

打开仪表盘，点击「导入日志」。使用 UTF-8 文件，每条记录占一行。支持下表中的格式。CSV 表头顺序如下，可在最后追加 `user_agent` 列。

```csv
timestamp,client_ip,request_method,request_uri,status_code,response_time_ms,bytes_sent
2024-01-15 10:30:00,192.0.2.10,GET,/api/notes,200,45,1024
```

### 方式二 · 持续读取 Nginx 日志

设置 `NGX_WATCH_FILE` 会自动切换到真实数据集。首次从文件开头读取，重启后从已提交的位置继续。请将示例路径替换为本机可读的日志文件。

**Windows PowerShell**

```powershell
$env:NGX_WATCH_FILE = "D:\nginx\logs\access.log"
$env:NGX_FORMAT = "combined"
.\start.cmd
```

**Linux**

```sh
NGX_WATCH_FILE=/var/log/nginx/access.log NGX_FORMAT=combined sh start.sh
```

| 日志格式 | `NGX_FORMAT` | 请求耗时 |
| --- | --- | --- |
| 带表头的 CSV | `csv` | 读取 `response_time_ms`，单位为毫秒 |
| Nginx common 或 combined | `common`、`combined` | 标准格式不含耗时，页面显示缺失 |
| combined 末尾追加空格和 `$request_time` | `combined_time` | 将秒转换为毫秒 |
| Nginx JSON Lines | `json` | 可选 `request_time`，将秒转换为毫秒 |

程序自动识别 CSV、JSON Lines、common 和 combined。Combined 末尾追加耗时时需要手动选格式。请避免同时上传和监听同一份日志，以免重复计数。

### 方式三 · 同时监听多个站点

根据[运维指南中的清单](docs/OPERATIONS.md#同时采集多个站点)设置站点名称、文件路径和日志格式。用 `NGX_SOURCES_FILE` 指定清单路径，同时清除 `NGX_WATCH_FILE`。各页面可切换来源。详见[多站点部署和日常维护](docs/OPERATIONS.md)。

也可设置 `NGX_LOG_ROOT` 为专用日志目录并重启，然后在「运行状态」中添加文件。支持预览自定义 `log_format`，详细格式和[保留期限](docs/OPERATIONS.md#自动保留期限)见运维指南。

## 资源与数据边界

| 项目 | 默认行为 |
| --- | --- |
| 采集与刷新 | 配置监听后每 2 秒轮询文件。实时视图每 60 秒刷新，隐藏标签页暂停刷新 |
| 导入批次 | 每批最多 500 条或 1 MiB，先达到哪个上限就提交 |
| 文件上传 | 单次请求体上限 20 MiB，包含表单边界。大文件建议使用本机文件监听 |
| 精确分位数 | 最多 10,000 个有效耗时值。超限时提示缩小范围，基础统计仍覆盖完整区间 |
| 手动检测 | 最多 10,000 条记录，包含滑动窗口所需的前序数据。规则命中需要人工复核 |

完整配置见[部署指南](docs/DEPLOY.md)，包括低内存参数、轮转注意事项和数据库备份。健康评分与跨周规律分析暂未启用。

> [!WARNING]
> 启动脚本仅绑定 `127.0.0.1:8000`。共享前请[配置账号](docs/OPERATIONS.md#账号和访问权限)和 HTTPS 代理。全部账号均可查看当前数据集中的所有来源。页面和 API 对客户端 IP 脱敏，SQLite 仍保存原始 IP。请限制日志、数据库和备份的访问权限，并在日志源端清除路径中的敏感信息。

## 智能诊断工作台

源码版默认关闭工作台。按快速开始准备好环境后，停止旧实例，在项目根目录用 PowerShell 启用离线诊断。

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-agent.txt
$env:NGX_AGENT_WEB = "rules"
.\start.cmd
```

选择演示日志来源，在「性能分析」点击「诊断 5xx 峰值」，核对查询窗口和预算后开始诊断。可逐条查看 8 次结算请求的脱敏证据，也可以从「异常告警」或[智能诊断](http://127.0.0.1:8000/diagnostics)发起任务。访问日志只能定位异常现象，确认根因仍需要独立证据。

`rules` 模式不调用模型。工作台会在日志库旁创建独立的诊断记忆库，默认长期保留。设置 `NGX_AGENT_WEB=off` 并重启即可关闭。详见[工作台配置、权限与数据范围](docs/AGENT.md#智能诊断工作台)。

## API 与开发

源码版可按需启用 [只读 MCP 服务](docs/MCP.md)，供本地客户端检索授权来源的日志、比较时间窗口和回查故障证据。默认安装不包含 MCP 依赖。

[模型适配与 Agent Harness](docs/AGENT.md) 支持在本地回放诊断任务，限制工具次数、Token、耗时和费用，并逐项核验指标与证据。默认仅运行规则，模拟模型可离线使用。

[诊断技能](docs/AGENT.md#本地诊断技能) 可从问题或已保存的告警发起多轮只读查询，定位 5xx、慢请求与流量突增。报告列出观测结果、反例、候选原因和待查证据。

为技能命令添加 `--memory` 可启用[诊断记忆与证据回查](docs/AGENT.md#诊断记忆与证据回查)。报告保存在独立的 SQLite 文件中，支持相似事件检索、人工确认、更正与撤销。重放时会重新核对证据。

启动服务后，可通过 [Swagger UI](http://127.0.0.1:8000/docs) 调试默认的 37 个操作，启用工作台后增加 7 个诊断操作。也可下载 [OpenAPI JSON](http://127.0.0.1:8000/openapi.json)。以下查询演示数据的 5xx 集中时段。

```sh
curl "http://127.0.0.1:8000/api/performance/error-rate?start_time=2025-06-03T14:15:00Z&end_time=2025-06-03T14:16:00Z&granularity=minute"
```

## 项目结构

| 目录 | 内容 |
| --- | --- |
| [backend/](backend/) | FastAPI、SQLite、日志采集和分析 |
| [frontend/](frontend/) | 本地 Vue、ECharts 和页面模板 |
| [docs/](docs/) | 用户部署和 API 说明 |

如果 AccessRill 对你的站点有帮助，欢迎在 [GitHub](https://github.com/BossHUI/AccessRill) 点亮 Star，或通过 [Issues](https://github.com/BossHUI/AccessRill/issues) 分享部署体验。
