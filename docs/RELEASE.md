# AccessRill 安装和预发布

从 [GitHub Releases](https://github.com/BossHUI/AccessRill/releases) 下载所需附件。用 `Get-FileHash -Algorithm SHA256` 与 `SHA256SUMS.txt` 对照，Linux 可在包含全部附件的目录运行 `sha256sum -c SHA256SUMS.txt`。`build.json` 记录 UTC 构建时间、标签、提交和镜像摘要。演练包以 `local-dry-run` 标记。

## Windows

- 独立版解压到新目录，运行 `AccessRill.exe`，打开 http://127.0.0.1:8000/ 。数据默认保存在 `%LOCALAPPDATA%\AccessRill\accessrill.db`。端口冲突时在 PowerShell 中先设置 `$env:NGX_PORT=8010`。程序尚未签名，请核对下载来源及校验值。
- Python314 版依赖 Windows x64 CPython 3.14，先运行 `setup.cmd`，再执行 `start.cmd`。运行库位于安装目录的 data 文件夹。两种启动方式均可用 `NGX_DB` 指定数据库。
- 首次启动为演示模式。接入自己的文件前设 `NGX_DEMO=0`。共享部署按[运维指南](OPERATIONS.md)配置认证和 HTTPS。

## Docker 首次安装

**免登录部署**可下载同一版本的 Linux amd64 镜像归档与 `compose.offline.yaml`。在空目录将后者命名为 `compose.yaml`，用 `docker load -i AccessRill-<版本>-linux-amd64.tar.gz` 导入，再按下方命令启动。离线配置禁止向远端拉取镜像。

发布附件的 Compose 拉取固定摘要镜像。源码仓库的 Compose 使用本地构建，首次请执行 `docker compose up --build -d`。将要读取的日志放在 `logs/` 下，默认仅绑定 127.0.0.1。请在本机或 SSH 隧道内初始化。

```sh
mkdir -p logs config
docker compose up -d
docker compose exec nginx-logs cat /data/nginx_analysis.db.setup-token
```

打开 http://127.0.0.1:8000/ ，输入本机读取的一次性凭据。凭据有效期 15 分钟，超时请执行 `docker compose restart nginx-logs` 并重新读取。创建管理员并设置日志时区，登录后选择来源、预览首条、添加监听，最后进入日志检索页核对结果。没有持续监听文件时可直接手动上传。

- 通过 `NGX_SETUP=1` 显式开启安装模式。无外部账号且使用新数据库时生成凭据。已有数据库丢失配置会拒绝启动，请恢复账号文件。`NGX_USERS_FILE` 优先于卷内身份，外部账号由管理员维护，修改配置后重启。
- 初始化生成的 `/data/nginx_analysis.db.installation.json` 保存加盐口令摘要、UTC 创建时间和时区，应单独备份。显式设置 `NGX_UTC_OFFSET_MINUTES` 优先，重启生效。Web 添加的来源立即生效，环境变量或挂载变化需要重新创建容器。
- 日志目录和配置目录保持只读。卷内数据目录允许 UID 10001 写入。升级前执行[备份和回退步骤](OPERATIONS.md)，保留原镜像摘要与卷，恢复时使用新目录。禁止把运行卷、token、数据库、账号文件随版本发送。

## 从源码构建安装包

```sh
python -m pip download --only-binary=:all: -d .tools/wheels -r requirements.txt
python scripts/package_windows.py
python scripts/standalone.py
python scripts/release.py
```

用独立 Windows x64 Python 3.14 环境安装运行依赖和 PyInstaller 6.22.3。输出在 dist，已存在的同名包会被拒绝。重新演练请选择空目录。`release.yml` 手动运行仅验证，推送与 VERSION 一致的 beta 标签才发布。先验证脚本和生成物，再检查 GHCR 对匿名用户的可见性。如果镜像尚未公开，请在包设置中确认访问权限。临时可直接用源码构建。

反馈请附操作系统、版本、安装方式、首次可用时间和脱敏复现步骤。安装失败、权限错配、数据丢失及恢复问题优先处理。
