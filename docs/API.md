# HTTP API

服务地址为 `http://127.0.0.1:8000`。本机 `/docs` 提供离线 Swagger UI，`/openapi.json` 为当前接口定义。启用账号后除探针外均需 HTTP Basic 认证，写操作、导出和审计查询仅供管理员使用。GET 不修改业务数据，导出请求会生成审计。成功示例使用合成样本中的一项统计。

```json
{"code":200,"message":"success","data":{"methods":[{"method":"GET","count":371,"percentage":88.33333333333333},{"method":"POST","count":49,"percentage":11.666666666666666}]}}
```

## 共同参数

分析接口接受查询参数，检测 POST 也通过查询串指定范围。状态、实时、解决和上传不需要范围。`start_time` 和 `end_time` 使用带时区的 ISO 8601，左闭右开。无时间参数时 `scope=day` 取最新事件所在日，`scope=all` 取全部。`granularity` 可选 minute、hour、day，默认 hour。`source_id` 从数据状态获取，选择某个来源的所有轮转代次。按来源执行的告警与全数据集检测分别去重，读取时使用相同范围和来源。

时间字段返回 UTC，耗时 ms、流量 B、速率 B/s。错误率和占比为百分数，coverage 为 0–1 比率。未采集时间桶不填零。检测默认每 IP 60 秒超过 100 次或 300 秒超过 300 次触发高频，登录路径 60 秒 401/403 至少 10 次为疑似暴力破解，慢请求严格超过 1,000 ms。规则详见 [配置](../backend/config.py)。

| 方法 | 路径 | 数据和操作 |
|---|---|---|
| GET | `/api/dashboard/overview` | 总量、独立 IP、错误率、QPS、耗时、时间序列、状态码、前十路径和最近五条未解决告警 |
| GET | `/api/dashboard/realtime` | 服务器当前时间之前五分钟的分钟统计 |
| GET | `/api/stats/traffic` | 总量、错误数、流量、QPS、时间范围和耗时有效数 |
| GET | `/api/stats/time-distribution` | distribution、peak_time、peak_count |
| GET | `/api/stats/top-urls` | 按归一化路径排行，limit 默认 20，范围 1–100 |
| GET | `/api/stats/top-ips` | 脱敏 IP、次数和方法分布，limit 默认 20，范围 1–100 |
| GET | `/api/stats/methods` | 各方法次数及占比 |
| GET | `/api/stats/sources` | IPv4 /24 或 IPv6 /48 网段分布，最多 100 组 |
| GET | `/api/pattern/peaks` | 小时最高观测和峰值候选，不足时标识 insufficient_data |
| GET | `/api/pattern/hotspots` | 十个热门时段、路径、IP |
| GET | `/api/performance/response-time` | median、p90、p95、p99、分布、覆盖率和平均耗时排行。空值原因 no_latency 或 range_too_large |
| GET | `/api/performance/status-codes` | 精确状态码及状态类别分布 |
| GET | `/api/performance/error-rate` | 4xx、5xx 和综合错误率、趋势、高错误率路径 |
| GET | `/api/performance/bandwidth` | 发送字节、按来源口径分组、覆盖率、平均及峰值速率 |
| GET | `/api/performance/summary` | 上述四项及时间范围。评分字段暂为 null |
| POST | `/api/anomaly/detect` | 写入规则结果，返回 total、inserted、existing、counts、baseline、version |
| GET | `/api/anomaly/alerts` | 按 status=open/resolved、type、severity=low/medium/high 筛选。summary 为筛选后全部计数，items 为当前页，limit 默认 20、最多 100。下页传回 next_cursor 作为 cursor |
| POST | `/api/anomaly/alerts/{id}/resolve` | 以正整数告警 ID 解决，重复调用保留首次处理时间 |
| POST | `/api/data/import` | 单个 multipart 文件字段 file，需 Content-Length。返回 source_id、imported、skipped、errors、next_offset、state 和 duration_seconds |
| GET | `/api/data/status` | 当前数据集总数、最近 20 个来源及监听进度。来源位置按字节计 |
| GET | `/api/data/sources` | 可选来源的稳定 ID、显示名和累计导入数，跨轮转代次汇总 |
| GET | `/api/logs` | 时间、来源和可选 `status_code`、`method`（大写）、`path`（区分大小写的路径子串）。每页默认 50 条，`limit` 最大 100，按时间和 ID 倒序 |
| GET | `/api/logs/export` | 同检索筛选条件，忽略分页，返回 UTF-8 BOM CSV。超过 5,000 行返回 422 |
| GET | `/api/data/audit` | 当前数据集最近 100 条操作记录 |
| GET | `/api/operations` | 存储、采集、自动检测、累计导入与保留记录数 |
| GET | `/healthz` | 免登录，返回 `{"alive":true}` |
| GET | `/readyz` | 免登录，返回 `{"ready":true}` 或 HTTP 503 与 `{"ready":false}` |
| GET | `/metrics` | Prometheus 文本指标，无 IP、文件名或 URI 标签 |
| GET | `/api/reports/daily` | 按配置时区返回每日请求量、活跃分钟、4xx、5xx 和平均耗时。起止时间按整分钟指定，最多 366 个有记录的日期 |
| GET | `/api/reports/visitors` | 按保留明细计算独立 IP、估算 PV/UV、UA 覆盖及五类请求排行 |
| POST | `/api/settings/preview` | 预览 pattern 与 sample，返回脱敏结果，不保存原始样本 |
| POST | `/api/settings/formats` | 传入 name、pattern 和 sample，保存校验通过的模板，返回 custom:ID |
| GET | `/api/settings/formats` | 列出当前数据集的模板名称和格式标识 |
| GET | `/api/settings/files` | 返回目录选择是否启用及最多 200 个可选文件名 |
| POST | `/api/settings/files` | 用 name、file 和 fmt 添加目录中的单个日志文件 |
| POST | `/api/settings/pause` | 传入来源标识 source 和布尔值 paused，暂停或恢复对应监听 |

所有 `/api/settings/*` 操作限管理员。POST 使用 JSON 请求体，上限 64 KiB。`file` 必须来自可选文件列表，`source` 取自 `/api/operations` 的 `watch.files[].source`。该字符串用于启停，分析查询则使用 `/api/data/sources` 提供的数字 ID。模板上传请使用 `POST /api/data/import?fmt=custom:1` 并替换为实际模板 ID。

`/api/operations` 的 `monitor.last.status=partial` 表示本轮某些时间段的明细超限，`skipped` 列出对应 UTC 区间，服务级 5xx 仍参与检测。`cleanup.last` 显示上次清理结果、积压和最早待清理时间。

上传时 `fmt=auto` 自动识别 CSV、Common、Combined 和 JSON Lines。Combined 带秒数后缀时传 `fmt=combined_time`。日志翻页时沿用原查询条件，传入 `cursor=上一页的 next_cursor`。可把首屏的 `time_range.start/end` 固定为 `start_time/end_time`，避免跨日改变时间范围。游标不冻结数据库快照，迟到日志可能影响分页。

## 调用示例

管理员可使用 `POST /api/settings/files/preview`，参数同添加文件。只读取目录中选定文件的首条记录并返回去查询串后的路径、时间、方法和状态码。该操作不会提交采集进度。

```sh
curl "http://127.0.0.1:8000/api/stats/traffic?scope=all"
curl "http://127.0.0.1:8000/api/logs?scope=all&status_code=500&limit=3"
curl --fail -o errors.csv "http://127.0.0.1:8000/api/logs/export?scope=all&status_code=500"
curl "http://127.0.0.1:8000/api/performance/error-rate?start_time=2024-01-15T14:30:00Z&end_time=2024-01-15T14:31:00Z&granularity=minute"
curl -F "file=@test_log1.csv" http://127.0.0.1:8000/api/data/import
curl -X POST "http://127.0.0.1:8000/api/anomaly/detect?scope=all"
curl "http://127.0.0.1:8000/api/anomaly/alerts?scope=all&status=open&limit=10"
```

业务接口错误正文使用相同的 code、message、data 结构。data 通常为 null，中断的上传可附带已提交进度。HTTP 401 表示需要认证，403 表示无权操作或来源不匹配，404 表示不存在，405 表示方法不支持，411 表示缺少长度，413 表示上传过大，422 表示参数或范围无效，429 表示正忙，503 表示存储错误。请检查错误原因后重试，写操作避免自动循环重发。
