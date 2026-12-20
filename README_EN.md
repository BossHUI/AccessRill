# AccessRill

A lightweight, offline-first Nginx log analyzer with multi-site collection, visitor analytics, daily traffic reports, slow request tracing and anomaly alerts. Runs on one machine with SQLite.

[中文](README.md) · [Operations](docs/OPERATIONS.md) · [Releases](https://github.com/BossHUI/AccessRill/releases)

![Traffic analytics dashboard](docs/overview.png)

## Quick start

Use Python 3.12 or later. On Windows run `setup.cmd` once and then `start.cmd`. On Linux run the following from the repository root.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
sh start.sh
```

Open [the dashboard](http://127.0.0.1:8000/). The demo has 420 synthetic requests across three days and eight HTTP 500 responses. Stop the demo and set `NGX_DEMO=0` for real data. Set `NGX_UTC_OFFSET_MINUTES` for timestamps without offsets. Use `NGX_WATCH_FILE` for one file or `NGX_SOURCES_FILE` for up to eight. Use one worker per database.

## Containers and Windows

For fresh installs follow the [release guide](docs/RELEASE.md). On Windows the standalone ZIP includes Python. The wheel bundle requires Windows x64 CPython 3.14. For Docker use the first-run token locally or configure `NGX_USERS_FILE` explicitly. Only serve remote users behind an HTTPS reverse proxy. All accounts share the selected dataset.

## Upgrade and recovery

Run `python -m backend.manage backup backups/before.db` before upgrading. Stop the old instance and keep its account file, logs and configuration. Database schema 3 backfills minute summaries. For rollback restore the old snapshot into a fresh file with `python -m backend.manage restore backups/before.db data/recovered.db` and set `NGX_DB` accordingly before starting the old build. Retention is disabled by default. Stored IPs are sensitive. Protect databases and backups. See [security reporting](SECURITY.md).

If AccessRill helps you monitor a site, consider starring the project and sharing deployment feedback through [GitHub Issues](https://github.com/BossHUI/AccessRill/issues).
