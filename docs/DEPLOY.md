# 部署与故障恢复

多站点清单、账号授权、Docker Compose、探针、自动检测与升级回退见[运维指南](OPERATIONS.md)。

## 安装与启动

本机 Windows 可直接用 `setup.cmd` 安装和 `start.cmd` 启动。Linux 使用 [README](../README.md) 中的命令。工作目录为项目根目录，Python 3.12+，实测 Windows x64、Python 3.14。启动与安装分开。仅启动一个 worker，不加热重载。默认执行以下命令。

```sh
python -m uvicorn backend.app:app --host 127.0.0.1 --port 8000 --workers 1 --no-access-log
```

需要其他 Python 版本或操作系统的离线包时，在与目标机平台、Python 版本匹配的联网环境执行以下命令，再一起复制 wheels、项目源码、前端和 requirements.txt。在离线机虚拟环境内执行后两行。无需复制开发测试依赖。

```sh
python -m pip download --only-binary=:all: -r requirements.txt -d wheels
python -m pip install --no-index --find-links wheels -r requirements.txt
python -m pip check
```

## 模式选择

| 变量 | 默认值 | 设置方式 |
|---|---|---|
| `NGX_DEMO` | 1 | 仅空演示库自动导入根目录样本。设 0 使用独立真实数据集 |
| `NGX_DB` | data/nginx_analysis.db | 可用绝对路径分离不同业务的本地数据库。不要放到网络共享盘 |
| `NGX_WATCH_FILE` | 空 | 非空时启用一个采集线程并切到真实数据集。只能由本机配置 |
| `NGX_FORMAT` | auto | csv、json、common、combined、combined_time 或 auto。带耗时扩展请显式指定 |
| `NGX_SOURCES_FILE` | 未设置 | 多来源 JSON 清单，和单文件监听互斥 |
| `NGX_USERS_FILE` | 未设置 | 通过 `python -m backend.users` 创建账号文件，指定后开启认证 |
| `NGX_DETECT_SECONDS` | 0 | 设为 60–300，定期检测全部来源最近五分钟的日志 |
| `NGX_LOG_ROOT` | 未设置 | 指定供管理员选择的专用日志目录，启用后切换到 live 数据集。Compose 默认使用容器内的 /logs |
| `NGX_REGIONS_FILE` | 未设置 | 可选的本地 CIDR 地区映射，文件表头 cidr,region |
| `NGX_DETAIL_DAYS` | 0 | 设为 1–36500 启用真实数据集过期明细及告警自动删除 |
| `NGX_SUMMARY_DAYS` | 0 | 0 表示长期保留，启用时必须同时设置正数明细期限，汇总期限需大于或等于明细期限 |
| `NGX_UTC_OFFSET_MINUTES` | 未设置 | 真实 CSV 无偏移时必须指定，如 480 或 0。演示缺省为 UTC。此项也控制日界线和页面显示。自定义起止控件输入 UTC |
| `NGX_LOGIN_PATH` | /api/login | 登录失败监测的准确路径 |
| `NGX_WATCH_INTERVAL` | 2 | 监听轮询秒数，文件缺失时退避重试 |
| `NGX_BATCH_SIZE` / `NGX_MAX_BATCH_BYTES` | 500 / 1048576 | 先到边界就提交，单行上限 65536 字节 |
| `NGX_WRITE_QUEUE_SIZE` / `NGX_BUSY_TIMEOUT_MS` | 2 / 1500 | 写队列批次数及 SQLite 忙等待 |
| `NGX_MAX_UPLOAD_BYTES` | 20971520 | 包含 multipart 边界的请求体上限 |
| `NGX_MAX_CHART_POINTS` | 720 | 超限时前端尝试更粗粒度 |
| `NGX_MAX_PERCENTILE_ROWS` / `NGX_MAX_DETECTION_ROWS` | 各 10000 | 分位数与检测分开限制。超限时改用更小时间窗 |
| `NGX_LIVE_REFRESH_SECONDS` | 60 | 仅实时视图定时刷新，0 关闭 |
| `NGX_CACHE_MAX_ENTRIES` / `NGX_CACHE_TTL_SECONDS` | 0 / 30 | 条目数为 0 时关闭。开启时仅缓存显式给出结束时间的聚合查询，提交后数据版本改变 |

低内存环境可以设置以下参数，重新启动后生效。

```powershell
$env:NGX_BATCH_SIZE="200"
$env:NGX_MAX_BATCH_BYTES="524288"
$env:NGX_WRITE_QUEUE_SIZE="1"
$env:NGX_MAX_PERCENTILE_ROWS="5000"
$env:NGX_MAX_DETECTION_ROWS="5000"
$env:NGX_LIVE_REFRESH_SECONDS="0"
.\start.cmd
```

## Nginx 采集

Linux 示例，按实际权限设置日志文件只读访问与目录遍历权限。

```sh
NGX_WATCH_FILE=/var/log/nginx/access.log NGX_FORMAT=combined sh start.sh
```

标准 combined 含 UA、common 无 UA，二者均无请求耗时。若要跟踪时延，可让管理员在 combined 的引号结束后加一个空格和 `$request_time`，并设置 `NGX_FORMAT=combined_time`。程序将秒乘以 1,000。下面是可识别的单行示例。

```text
192.0.2.5 - - [15/Jan/2024:14:30:06 +0800] "GET /api/notes HTTP/1.1" 200 2048 "-" "ExampleAgent" 0.045
```

静态 CSV 按文件内容去重，追加型文件只走监听。不要将同一日志同时上传和监听。表头顺序见 README，每条记录占一行。追尾等待换行后才提交。耗时或字节数为 `-` 时按缺失处理。Nginx 使用响应体字节，CSV 使用来源声明的发送字节，混合时分组展示。

## 排查与恢复

1. **空页面或无数据**。先打开 `/api/data/status`，检查数据集、来源时间、监听错误和导入行数。历史日志使用全部时间。文件状态正常但无新数据时检查末尾换行和日志缓冲。
2. **文件轮转**。优先重命名后让 Nginx 重新打开，保留旧文件。程序尽量排空旧句柄。断点处摘要改变、文件 ID 变化或缩短时切换代次。`possible_gap` 提醒人工核对。轮转后延迟写旧文件、copytruncate 和停机时消失的内容无法保证恢复。
3. **导入失败**。先核对磁盘、权限和时区。错误状态可通过数据管理查看。重新提交相同内容从最后完整批次恢复。坏行按位置和错误类型记录，不回显原文。持续格式不一致会暂停并退避，检查格式后再接入。
4. **备份与清理**可通过 [backend.manage](OPERATIONS.md#备份恢复与保留期) 执行。备份可在线进行，清理需停服并核对预览。
5. **隐私保护**涵盖原始日志、临时上传目录、数据库和备份。URI 查询值在解析时移除，规则版本在入库时记录。业务路径中的其他隐私信息应在源端处理。远程访问需启用账号认证与 HTTPS 同源代理。
