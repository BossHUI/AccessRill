# AccessRill 模型适配与 Agent Harness

这是源码版的可选组件。诊断任务在本地 Python 进程中运行，直接使用[只读 MCP 服务](MCP.md)的工具注册表、参数模型和 Reader。无需启动第二个 MCP 进程。默认启动 Web 应用时不导入 Agent 组件，仅设置模型地址不会发起模型请求。

## 智能诊断工作台

在[快速开始](../README.md#快速开始)使用的虚拟环境中安装 `requirements-agent.txt`。变更环境变量后重启单进程服务。在 Windows 项目根目录中可执行以下命令。

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-agent.txt
$env:NGX_AGENT_WEB = "rules"
$env:NGX_AGENT_MEMORY_DAYS = "30"
.\start.cmd
```

Linux 可用 `.venv/bin/python -m pip install -r requirements-agent.txt` 和 `NGX_AGENT_WEB=rules NGX_AGENT_MEMORY_DAYS=30 sh start.sh`。离线环境需事先备齐与平台匹配的基础依赖和可选依赖，可用 pip 的 `--no-index --find-links` 指定本地包目录。以上示例将诊断记录保留 30 天。未设置保留期或设为 0 时长期保留。

| `NGX_AGENT_WEB` | 启动与使用 |
|---|---|
| `off`（默认） | 不注册工作台与诊断 API，无需安装可选依赖。关闭后保留已有记忆库 |
| `rules` | 仅用本地技能，安装完成后可断网使用 |
| `local` | 按[模型接入](#模型接入)设置本地地址和模型名，页面可选回环模型 |
| `cloud` | 配置云端 HTTPS 地址、模型名、密钥和两项费率，另设正整数 `NGX_AGENT_COST_MICROUSD`，例如 500000 表示每次诊断预算 0.50 美元 |

页面默认选择本地技能。管理员显式选择模型后，技能先取证，模型才可在剩余预算内继续查询与提交事实。云端每次还需在页面确认。直接调用 API 时由管理员在请求中指定 `mode`。模型只收到下文列出的受限上下文，原始问题、复核记录与历史根因均不发送。模型配置缺失或云端预算为零时页面提示并仅提供本地技能。可选依赖缺失、开关值或保留期无效时工作台关闭，原有页面仍可用。

### 从异常到回放

1. 在「性能分析」选择一个来源，点击「诊断 5xx 峰值」。峰值取当前范围内 5xx 数量最多的时间桶，并裁剪到已应用的筛选范围。也可从慢请求、流量概览、对应类型的告警进入，或在工作台提问「哪些接口集中报错？」。全站告警只有在单一来源重查同类信号后才能判断相关性。
2. 检查来源、粒度、站点时区下的实际查询窗口、紧邻前窗和预算。自定义输入用 UTC，修改后先点「应用」。诊断一次只查一个来源。点击「开始诊断」，展开轨迹核对每一步工具、范围、摘要与耗时。可暂停、恢复或取消，短任务可能在首次轮询前完成。
3. 在演示样本中，14:00–15:00 UTC 的 16 次请求有 8 次 5xx。按请求编号回查脱敏明细，按聚合引用返回同窗图表。前窗仅 8 条且存在空分钟，无法推断增幅。确认原因前请另查应用日志、调用链等独立材料。
4. 从最近 20 个任务回放报告，重新核验证据。补充处理记录仅追加版本，不改变有效根因。确认、更正和撤销均检查版本，发生冲突时先重新核验。相似事件只用于安排核查顺序。应使用同版本 Web 服务和 CLI 访问记忆库。

### 权限与运行限制

- 沿用现有登录和同源检查。未配置账号时只接受本机访问，身份为本机管理员。两类账号均可读当前数据集的所有来源、归档报告和复核记录。仅管理员可发起诊断或复核，活动任务仅发起人可查看和控制。单来源校验不能替代租户隔离。
- [工作台接口](../backend/routers/diagnostics.py)位于 `/api/diagnostics`，可在 `/docs` 中查看。POST 请求体上限 64 KiB。日志工具以只读连接查询，工作台不修改原日志或告警，不自动修复。Web 操作沿用原审计表，报告、证据引用和复核历史保存在[独立记忆库](#诊断记忆与证据回查)。请限制文件和备份权限。
- 每位操作者同时最多 1 个任务，单进程最多 4 个。网页关闭后任务继续，可在同一来源重新查看。服务正常关闭时会取消在途任务，进程中断后无法恢复未归档的执行状态。
- 任务共用下文的工具、Token、时间和费用上限。时间含暂停，诊断耗时不含归档和浏览器轮询。超时、预算耗尽或模型失败会保留已取得的结果，可回到日志检索和规则分析。只有成功完成定位的任务进入事件索引。权限丢失或存储失败时可能无法归档。报告是当时的统计快照，图表按当前数据重查。

## 先用模拟模型验证

在项目根目录使用已建库的 Python 环境。通过 `GET /api/data/sources` 取得授权来源 ID，按 [MCP 接入说明](MCP.md) 设置相同的数据库、数据集与时区。以下示例假设演示来源为 1。

```sh
python -m pip install -r requirements-agent.txt
python -m backend.agent --mode mock --source-id 1 --start 2025-06-03T14:00:00Z --end 2025-06-03T15:00:00Z
```

命令向标准输出写一份 JSON 报告。演示库使用 `test_log1.csv` 时，先执行规则检测，再查询流量，最后核验 16 次请求和 8 次 5xx。模拟模型的用量是固定测试值。省略 `--mode` 时只运行规则，结果保存在 `trace[0].summary`。程序返回 0 时仍应检查 `state`、`reason` 和 `missing`。

## 本地诊断技能

使用同一 Python 环境和已授权的来源。三个入口互斥。以下示例中的来源和告警编号需与本机数据库对应。

```sh
python -m backend.agent --source-id 1 --start 2025-06-03T14:00:00Z --end 2025-06-03T15:00:00Z --question "哪些接口集中报错，影响多大？"
python -m backend.agent --source-id 1 --start 2025-06-03T14:00:00Z --end 2025-06-03T15:00:00Z --alert-id 12
python -m backend.agent --source-id 1 --start 2025-06-03T14:00:00Z --end 2025-06-03T15:00:00Z --skill diagnose-slow-request --granularity minute
```

[本地查询计划](../backend/agent/planner.py)实现三个技能的 v1 规则，沿用任务的预算、重试、权限复核与暂停取消。技能用 `get_alerts` 读取已保存的告警，随后查询原始指标，不需要先运行检测。程序不会执行 Markdown 或日志中的指令。省略 `--mode` 和 `--focus`，整个过程没有模型请求。Python 可使用 `await SkillTask(reader, scope, question="流量是否突增").run()`，从 `backend.agent.planner` 导入 `SkillTask`，可传入 `budget` 和 `authorize`。

| 技能 | 问题或告警 | 核对重点 |
|---|---|---|
| [diagnose-5xx](../skills/diagnose-5xx/SKILL.md) | “哪些接口集中报错”、500、502 等，或 server、endpoint | 逐码计数，按失败数排路径。与同路径 2xx、其他路径及前窗对照。按分钟内同路径至少 5 次失败标注集中程度 |
| [diagnose-slow-request](../skills/diagnose-slow-request/SKILL.md) | “为什么变慢”、P95 或 slow | 默认超过 1,000 ms 为慢请求。检查耗时覆盖率、P95、QPS 和 5xx，按慢请求数定位首位路径 |
| [analyze-traffic-spike](../skills/analyze-traffic-spike/SKILL.md) | “流量是否突增”、QPS 或 frequency | 按窗口起点对齐时间桶，先对齐路径与掩码网段再按增量排序。整窗达到前窗两倍，或增量最大桶达到对应桶两倍且多出至少 10 次，才定位增长。优先报告达标桶内的贡献 |

问题仅按关键词选择一种技能，未命中或同时命中多项时请指定 `--skill`。来源、时间和粒度取显式参数，问题中的时间、路径或状态码不会改变筛选范围。粒度支持 `minute`、`hour`（默认）和 `day`。报告时间使用 UTC。只有单一来源的访问日志时，无法判断其他站点或下游服务的状态。

比较同来源紧邻的等长前窗。首版采用保守的启发式判据，两窗各至少 20 次请求且没有空分钟，才在 `observed.comparison.delta` 采用历史差值。P95 另要求两侧耗时覆盖率均达 90% 且分位数可用。空分钟可能源于自然低流量或断采。没有可比前窗时仍可报告实际发生的失败或慢请求，无法判断流量增幅。原始工具轨迹中的算术差值可供复核。

**阅读报告**　先看任务的 `state`、`reason`，再看 `outcome`。定位到现象为 `localized`，未达到判据为 `no_signal`，无法判断为 `inconclusive`。在 `observed` 中查看事实，在 `location` 中查看时间与影响范围。查询编号 Q 对应 `trace`，样本编号 R 默认对应 `references` 中的签名引用。每条 `hypotheses` 都列出支持、反例、缺失数据和下一次查询。空的反例列表表示尚未观察到反例。新任务的 `confirmed_root_cause` 始终为空。

全窗聚合与抽样分开。路径排行取前五项，首位路径最多展示最新 10 条命中，回查最新一条。首末时间来自全窗匹配，期间可能存在间隔。若指定告警与首位路径的请求样本或流量增长桶无法匹配，则返回 `alert_not_correlated`，可缩小窗口复查。结合 `missing`、`limitations` 和截断标记判断证据是否充分。

## 诊断记忆与证据回查

三项本地技能都可加 `--memory`。以已导入 `test_log1.csv` 的来源 1 为例，以下 PowerShell 命令会保存整窗报告，再从定位结果回查第一条有效请求。来源编号按实际授权替换。请使用 UTF-8 终端。

```powershell
$report = python -m backend.agent --memory --actor ops --source-id 1 --start 2025-06-01T00:00:00Z --end 2025-06-04T00:00:00Z --skill diagnose-5xx | ConvertFrom-Json
$report.symptoms
$report.verification_plan
python -m backend.agent.history --source-id 1 --actor ops report $report.task_id
python -m backend.agent.history --source-id 1 --actor ops evidence $report.task_id $report.location.evidence_ids[0]
python -m backend.agent.history --source-id 1 --actor ops search --type http_5xx --endpoint /api/checkout --start 2025-06-03T14:00:00Z --end 2025-06-03T15:00:00Z
```

- **工作记忆**　暂停和恢复沿用同进程任务控制。任务结束后释放查询上下文，保存最终状态、预算、脱敏观测和工具轨迹。仅完成定位的任务进入事件索引。权限被收回时停止并拒绝返回诊断内容。
- **事件记忆**　[记忆库](../backend/agent/memory.py)使用日志库文件名加 `.agent.db`，例如 `nginx_analysis.db.agent.db`。需有该目录的写权限。日志库仍以只读模式打开。默认长期保留，可设 `NGX_AGENT_MEMORY_DAYS` 为 1–36500 天，按保存时间到期即停止展示，下次对同一来源成功写入时级联清理。各进程应使用相同配置，单独管理记忆文件的备份和访问权限。
- **检索与经验**　按数据库身份、数据集、逻辑来源、故障类型和归一化路径匹配。类型取 `http_5xx`、`slow_request` 或 `traffic_spike`。检索窗口须容纳首末命中时间或完整流量桶，左闭右开。自动检索仅考虑先前保存、发生时间不晚于本次的事件，优先复核有确认记录的事件，最多扫描 30 条，默认返回 5 条。每次回放按当前有效版本重新计算 `similar_events` 和 `verification_plan`。计划中的 `source` 指向历史任务及版本。当前证据仍由本次技能独立取得。
- **证据链**　从 `location.evidence_ids` 找到有效编号，按任务和编号回查。返回的 R、Q 分别关联请求样本及查询轨迹。签名引用留在记忆库。流量技能额外取热点路径最新 5 条请求，峰值分析只用落在峰值桶内的样本。缺少对应样本时仅保留统计，无法确认。回放时核对权限、来源、窗口、签名、明细保留期和样本内容。已过期、缺失、签名无效或内容变化的请求会标明状态，移出有效列表。原有统计、查询与复核轨迹作为历史快照保留。静态导出的 JSON 无法自动更新，需要重新运行 `report`。

### 人工确认与纠错

只有人工核对独立材料后才能确认。访问日志样例本身不足以确定根因。下表列出 `python -m backend.agent.history --source-id 1 --actor ops` 后可用的写操作。每次均需传入任务编号及 `--version`、`--action`、`--result` 和 `--basis`，分别填写当前版本、处理动作、结果和独立依据。使用脱敏工单号和简短描述，避免将敏感信息写入命令历史。程序仅能识别部分敏感格式，无法核验外部材料的真实性。

| 操作 | 附加参数与效果 |
|---|---|
| `confirm` | 传入 `--cause`，初始版本为 0。可用 `--candidate` 指定报告中的候选名称。根因与某个候选同名时自动匹配 |
| `correct` | 传入更正后的 `--cause`，按需重新指定 `--candidate`。保留旧版审计记录 |
| `revoke` | 清空有效根因并停止采用原经验。失效的确认记录也可撤销 |

保存时检查最新版本，冲突后请重读报告。仅当最新版本已确认且引用均有效时，才将匹配的候选排到验证计划前面。任何引用失效后，已有确认标为 `invalidated`，有效根因清空。`review_history` 的 `active` 标记可区分生效记录和历史版本。人工确认不会更改日志、告警或调用外部系统。

本地命令行信任具备文件权限的操作者，`--actor` 仅用于审计。嵌入其他服务时，从 `backend.agent.memory` 导入 `Memory`，构造 `memory = Memory(reader, scope.actor, authorize=check_read, can_review=check_review)`，再调用 `await SkillTask(reader, scope, question="哪些接口报错", memory=memory).run()`。两个回调接收带当前身份和被访问任务原窗口的 `Scope`，须可在工作线程中执行。默认读取受 Reader 限定，默认拒绝人工写入。仅应由受信任的调用方设置身份、授权和保留策略。记忆与复核接口不对模型或 MCP 客户端开放。

## 模型接入

| 模式 | 行为和环境变量 |
|---|---|
| `rules` | 默认模式，无模型请求 |
| `mock` | 确定性脚本，无模型请求外发 |
| `local` | 配置 `NGX_AGENT_LOCAL_URL`、`NGX_AGENT_LOCAL_MODEL`，可选 `NGX_AGENT_LOCAL_KEY`。仅允许 HTTP 或 HTTPS 的 127.0.0.1 和 [::1] |
| `cloud` | 仅在显式选择此模式时启用。配置 `NGX_AGENT_CLOUD_URL`、`NGX_AGENT_CLOUD_MODEL`、`NGX_AGENT_CLOUD_KEY`、`NGX_AGENT_CLOUD_INPUT_RATE`、`NGX_AGENT_CLOUD_OUTPUT_RATE` 和对应的命令行或工作台费用上限。仅允许 HTTPS |

将 URL 设为完整的聊天补全地址，例如 `http://127.0.0.1:8001/v1/chat/completions`。凭据通过环境注入，不写入 URL。客户端禁用重定向和环境代理。请确认本地服务本身不会把数据转发给第三方。

服务需要接受 `model`、`messages`、`temperature=0`、`max_tokens` 和 `response_format={"type":"json_object"}`，在 `choices[0].message.content` 中返回一个 JSON 字符串。每轮请求一个动作，具体约定见 [providers.py](../backend/agent/providers.py)。示例动作如下。

```json
{"tool":"get_top_endpoints","arguments":{"order":"5xx"},"support":["E1"],"counter":[]}
```

结束时使用 `finish`，将事实的引用、指标名、值、单位与窗口原样写入 `claims`。本地根据本任务的工具结果逐项核验。没有有效引用的结论留在 `pending`，只记录引用和失败原因。通过核验的事实在 `verified` 中保留原有路径编号、请求编号或时间桶等限定条件。模型不能直接发布自由文本结论，也不能确认根因。

**外发范围**　模型收到固定提示、分析重点、时间粒度、工具名、枚举标签、任务内编号和统计事实。明细最多提供状态码与耗时等数值，时间桶使用相对偏移。URL、IP、UA、查询串、原始日志、实际起止时间、来源 ID、操作者、签名证据与真实游标不进入模型上下文。模型服务另会收到配置的模型名和认证信息。诊断输出中的 `references` 仅供本地回查，包含脱敏路径和签名引用。请按日志数据权限保管输出。

## 任务控制

仅供受信任的本机调用方使用。启动者选择来源，`actor` 是审计标识，外部服务应根据已认证身份设置并传入自己的权限检查函数。每次尝试都会核对来源和权限。模型无法切换来源、数据集或窗口。时间采用带时区的左闭右开区间，窗口对比只允许紧邻的等长前窗。

```python
import asyncio
from backend.agent.guardrails import Budget, Scope
from backend.agent.providers import MockModel
from backend.agent.runtime import Task
from backend.config import Settings
from backend.mcp_server.server import Reader

async def diagnose():
    scope = Scope(actor="local", source_id=1, start_time="2025-06-03T14:00:00Z",
                  end_time="2025-06-03T15:00:00Z", strategy="sliding")
    reader = Reader(Settings.env(), scope.source_id)
    model = MockModel([{"tool": "get_traffic_stats"}, {"tool": "finish"}])
    task = Task(reader, scope, model, budget=Budget(tools=4),
                authorize=lambda s: s.actor == "local" and s.source_id == 1)
    job = asyncio.create_task(task.run())
    await asyncio.sleep(0)
    if task.state == "running":
        task.pause()
        task.resume()
    return await job

print(asyncio.run(diagnose()))
```

示例故意让模型不提供结论，检查 `limited` 状态下已获取的工具证据。在同一事件循环中调用 `pause()` 可阻止下一次调度，当前调用允许完成。调用 `resume()` 继续，或调用 `cancel()` 中止在途调用并等待任务结束。SQLite 工作线程通过进度回调退出，清理可能比超时时点略晚。暂停也计入墙钟时间。保存的技能报告可以跨进程回放，运行中的任务仅在原进程中控制。

## 限额、上下文与轨迹

- 默认上限为 8 轮模型、10 次工具、64,000 Token、单次输出 512 Token、总计 60 秒、单次 10 秒。临时故障默认重试一次，重试重新检查权限并单独计量。首次规则检测占一次工具额度。相同窗口内使用相同规范化参数的成功查询只执行一次。列表每次最多取 5 条，下一页沿用原筛选条件和返回的游标编号。
- 云端输入与输出费率分别按每百万 Token 的美元数配置。费用按每次调用向上取整至微美元，`--cost-microusd` 默认为 0，设置为 10000 表示 0.01 美元。调用前用提示和上下文的 UTF-8 字节数加 256 估算输入，另预留输出上限。返回后按 `usage.prompt_tokens` 和 `usage.completion_tokens` 结算。未返回用量或超时则按预留量记账并标为 `estimated`。实际用量超过上限时停止后续调度。估算无法保证供应商账单上限，本地费用不计硬件开销。
- `--focus` 可选 `overview`、`errors`、`latency`、`traffic`。通过 `--strategy` 选择全部脱敏历史 `full`、最近两次结果 `sliding`、仅保留最新结果并遮蔽旧结果 `mask`、将历史同窗口同指标压缩为最大值及原始限定条件 `summary`。所有策略均保留关键数值以及显式标记的支持、反驳证据。摘要中的最大值不代表总量。
- `trace` 按尝试记录时间、耗时、重试、工具参数、结果摘要或模型动作、错误码、用量与费用。模型异常、预算不足、无结果或重复调用返回 `limited`，取消返回 `cancelled`，权限或范围校验失败返回 `failed`。既有证据可从轨迹复核。规则未命中、缺少耗时或缺乏基线均无法证明服务正常。
