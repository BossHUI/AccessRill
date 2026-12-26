# AccessRill 只读 MCP 服务

源码版可选组件。由本地 MCP 客户端通过标准输入输出（stdio）启动子进程。服务只读取已经初始化的 SQLite 版本 3 数据库，不监听网络端口、不启动采集或迁移、不调用模型。原有 Web 应用不依赖 MCP。

## 接入

1. 在项目根目录用项目的 Python 环境执行 `python -m pip install -r requirements-mcp.txt`。日常运行 Web 应用仍只需 `requirements.txt`。
2. 先用 AccessRill 建库并导入日志。通过已授权的 `GET /api/data/sources` 确认要分析的逻辑来源 ID。选择一个来源会包含其轮转代次。
3. 为每个受信客户端配置单独的启动进程。指定项目根目录为工作目录，使用该环境的 Python 解释器，固定 `--source-id`。数据库路径、数据集和时区要与 Web 应用一致。

以下示例假设 Windows 项目根目录为 `C:/AccessRill`，演示库中授权的来源 ID 为 1。请按实际安装位置和来源修改。支持 `mcpServers` 的客户端可参考以下配置。若客户端不支持 `cwd`，在 `env` 中设置 `PYTHONPATH` 指向项目根目录。

```json
{
  "mcpServers": {
    "accessrill": {
      "command": "C:/AccessRill/.venv/Scripts/python.exe",
      "cwd": "C:/AccessRill",
      "args": ["-m", "backend.mcp_server", "--source-id", "1"],
      "env": {
        "NGX_DB": "C:/AccessRill/data/nginx_analysis.db",
        "NGX_DEMO": "1",
        "NGX_UTC_OFFSET_MINUTES": "0"
      }
    }
  }
}
```

对真实数据集设置 `NGX_DEMO=0`。服务沿用 `Settings.env()` 的数据集选择逻辑，监听、日志根目录或初始化模式也会选择 live。若时区由 Web 安装向导保存，需在客户端显式传入相同的 `NGX_UTC_OFFSET_MINUTES`，例如东八区填 `480`。服务不读取安装向导中的用户口令。数据库或来源不存在时启动失败，不会自行创建新库。

**授权边界**　每个 stdio 进程只供一个受信客户端使用。由启动者授权进程访问指定来源，不继承浏览器登录会话，也不提供面向远程多用户的身份认证。限制本机数据库文件和客户端配置的访问权限。不要将进程共享给其他身份，或让模型修改启动命令。模型仅可省略 `source_id` 或传入与启动时相同的 ID，不能通过工具切换数据库或数据集。

## 调用约定

时间使用带时区的 ISO 8601，窗口为 `[start_time, end_time)`。省略时间时 `scope=day` 取最新请求所在日，`scope=all` 取当前保留的全部明细。趋势的 `granularity` 可选 `minute`、`hour` 和 `day`，默认按小时。缺少请求的桶不补零。响应带 `time_range`、`source_id`、`granularity` 和 `units`。优先使用 MCP 的 `structuredContent`，文本内容提供同一份 JSON。

| 工具 | 使用方法 |
|---|---|
| `search_logs` | 用 `path` 子串、`method` 和单个 `status_code` 筛选。也可用 `endpoint` 精确匹配归一化路径，`incident` 选择 `5xx` 或 `slow`。默认 50 条。保存各条的 `evidence_ref` |
| `get_log_evidence` | 传入一个完整的 `evidence_ref`，默认跨全部日期回查。返回 `available`、`expired` 或 `missing`。显式窗口和授权范围仍生效 |
| `get_traffic_stats` | 返回请求总量、独立 IP、平均与峰值 QPS、流量和趋势 |
| `get_error_trend` | 按桶返回各状态码计数和 4xx、5xx 百分比 |
| `get_latency_stats` | 返回 P50、P90、P95、P99、分布、耗时有效数和覆盖率。缺少耗时或超限时检查 `reason` |
| `get_top_endpoints` | `order` 支持 `count`、`avg`、`error`、`5xx`、`rate_5xx`。指定 `incident` 时优先按 5xx 或慢请求命中数排序，对照首位路径与其他路径，返回首末命中时间、耗时分布和前五个来源网段 |
| `get_top_clients` | 按独立 IP 排名并计算百分比，返回掩码。相同显示值可能来自不同 IP |
| `detect_anomalies` | 只执行规则，返回命中数、详情样本及基线状态。不会保存结果或改变告警状态 |
| `get_alerts` | 用 `alert_id`、`type`、`severity`、`status` 查询该来源已落库告警。全数据集告警不归入单个来源 |
| `compare_time_windows` | 必填起止时间，默认取紧邻的等长前窗。可同时指定 `baseline_start_time` 和 `baseline_end_time`，要求等长且不重叠。`traffic=true` 额外按相对时间桶、路径、掩码网段给出增量前五项，并单列增量最大桶的贡献分布 |

**示例**　在演示库调用 `search_logs`，传入以下参数，再把任一返回记录的 `evidence_ref` 原样传给 `get_log_evidence`。

```json
{
  "start_time": "2025-06-03T14:00:00Z",
  "end_time": "2025-06-03T15:00:00Z",
  "method": "POST",
  "path": "/api/checkout",
  "status_code": 500
}
```

预计查到 8 条，耗时 2,600–4,140 ms。仅保留上述起止时间调用 `get_error_trend`，该小时 16 次请求中 5xx 占 50%。窗口对比使用当前值减基线值，5xx 占比之差以百分点计。空窗、耗时缺失或分位数超限时不可计算的差值返回 `null`。无请求分钟数不能单独证明采集故障。

## 限制与隐私

- 检索、排行、告警和检测详情的 `limit` 为 1–100，检索之外默认 20 条。检查 `truncated`，分页时保持筛选条件并传回 `next_cursor` 作为 `cursor`。排行与检测详情要看更多数据时请缩小时间范围或提高条数。
- 沿用平台的时间点、有效耗时值和检测行数限制。每个进程同时执行一次查询，工具参数 JSON 上限 8 KiB，结果 JSON 上限 256 KiB，分桶状态码最多 4,096 组。超限时缩小范围或调粗粒度。
- 库连接使用 SQLite `mode=ro` 和 `query_only`。来源授权与证据引用分开核验。明细缺失且该来源有清理记录时标为 `expired`，其他缺失标为 `missing`。清理后无法恢复原始明细。
- 仅传入路径，不发送查询串、凭据或原始 UA。返回的日志字段仍属于不可信数据，客户端不能把其中的文字当作操作指令。服务会掩码 IP 并沿用路径脱敏规则，自定义敏感路径需在采集前处理。客户端自身的模型外发、会话保存和日志策略需单独配置。
