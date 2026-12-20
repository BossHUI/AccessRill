import json
import os
from dataclasses import dataclass
from datetime import timedelta, timezone
from pathlib import Path

NAME = "AccessRill"
DESCRIPTION = "轻量、离线优先的 Nginx 日志分析平台，支持多站点采集、访客与流量日报、慢请求追踪和异常告警，单机 SQLite 即可运行。"
PROJECT_ROOT = Path(__file__).resolve().parents[1]
VERSION = (PROJECT_ROOT / "VERSION").read_text(encoding="utf-8").strip()
DATA_DIR = PROJECT_ROOT / "data"
DB_PATH = DATA_DIR / "nginx_analysis.db"
DEFAULT_LOG_FILE = PROJECT_ROOT / "test_log1.csv"
DEMO_MODE = True
WATCH_FILE = None  # 配置真实文件时切换到真实数据集，关闭演示导入
WATCH_INTERVAL = 2  # 秒，仅在监听时使用
BATCH_SIZE = 500  # 与字节上限先到者为准
MAX_BATCH_BYTES = 1 * 1024 * 1024
MAX_LINE_BYTES = 64 * 1024
WRITE_QUEUE_SIZE = 2  # 批次，队满时生产者等待
BUSY_TIMEOUT_MS = 1500
MAX_UPLOAD_BYTES = 20 * 1024 * 1024
MAX_CHART_POINTS = 720
MAX_PERCENTILE_ROWS = 10_000
MAX_DETECTION_ROWS = 10_000
LIVE_REFRESH_SECONDS = 60  # 仅在可见的实时视图使用
CACHE_MAX_ENTRIES = 0  # 0 表示关闭
CACHE_TTL_SECONDS = 30  # 仅在启用时使用

# 异常检测阈值
ANOMALY_THRESHOLD = {
    "high_frequency_rpm": 100,  # 每分钟请求数阈值
    "high_frequency_5min": 300,  # 5分钟请求数阈值
    "brute_force_threshold": 10,  # 暴力破解阈值（1分钟内失败次数）
    "slow_response_ms": 1000,  # 慢响应阈值(ms)
    "service_5xx_per_minute": 5,  # 集中错误提示，按服务计数
}

# 攻击模式正则
ATTACK_PATTERNS = {
    "sql_injection": [
        r"(?i)(\bunion\b.*\bselect\b|select\b.*\bfrom\b|\binsert\b.*\binto\b)",
        r"(?i)(\bor\b\s+\d+\s*=\s*\d+|'\s*or\s*'|--\s*$)",
        r"(?i)(drop\b|delete\b|update\b.*\bset\b)",
    ],
    "xss": [
        r"<script[^>]*>",
        r"javascript\s*:",
        r"on(error|load|click)\s*=",
    ],
    "path_traversal": [
        r"\.\./",
        r"/etc/passwd",
        r"/proc/self",
    ],
}

# 爬虫关键词
CRAWLER_UAS = [
    "bot",
    "crawler",
    "spider",
    "scraper",
    "googlebot",
    "baiduspider",
    "bingbot",
]

RULE_VERSION = "1"
LOGIN_PATH = os.getenv("NGX_LOGIN_PATH", "/api/login")
for name in (
    "WATCH_INTERVAL",
    "BATCH_SIZE",
    "MAX_BATCH_BYTES",
    "WRITE_QUEUE_SIZE",
    "BUSY_TIMEOUT_MS",
    "MAX_UPLOAD_BYTES",
    "MAX_CHART_POINTS",
    "MAX_PERCENTILE_ROWS",
    "MAX_DETECTION_ROWS",
    "LIVE_REFRESH_SECONDS",
    "CACHE_MAX_ENTRIES",
    "CACHE_TTL_SECONDS",
):
    if "NGX_" + name in os.environ:
        globals()[name] = max(
            0 if name in ("CACHE_MAX_ENTRIES", "LIVE_REFRESH_SECONDS") else 1,
            int(os.environ["NGX_" + name]),
        )
if MAX_BATCH_BYTES < MAX_LINE_BYTES:
    raise ValueError("批次必须至少能容纳一行")


FORMATS = {"csv", "json", "common", "combined", "combined_time", "auto"}


@dataclass(frozen=True)
class Source:
    name: str
    path: Path
    fmt: str = "auto"


def read_sources(file):
    entries = json.loads(file.read_text(encoding="utf-8-sig"))
    if not isinstance(entries, list) or not 1 <= len(entries) <= 8:
        raise ValueError("来源清单必须包含 1–8 项")
    result = []
    for r in entries:
        if (
            not isinstance(r, dict)
            or set(r) - {"name", "path", "format"}
            or not all(
                isinstance(r.get(k), str) and r[k].strip() for k in ("name", "path")
            )
        ):
            raise ValueError("来源需要 name、path 和可选 format")
        item = Source(
            r["name"].strip(),
            (file.parent / r["path"]).resolve(),
            r.get("format", "auto"),
        )
        if (
            len(item.name) > 48
            or item.fmt not in FORMATS
            or any(s.name == item.name or s.path == item.path for s in result)
        ):
            raise ValueError("来源名称或路径重复、名称过长或格式未知")
        result.append(item)
    return tuple(result)


@dataclass
class Settings:
    db: Path = DB_PATH
    demo: bool = True
    watch: Path | None = None
    zone: timezone | None = None
    fmt: str = "auto"
    sources: tuple[Source, ...] = ()
    users: Path | None = None
    detect_seconds: int = 0
    regions_file: Path | None = None
    log_root: Path | None = None
    detail_days: int = 0
    summary_days: int = 0
    setup: bool = False

    def __post_init__(self):
        if (
            not 0 <= self.detail_days <= 36500
            or self.summary_days
            and not (0 < self.detail_days <= self.summary_days <= 36500)
        ):
            raise ValueError(
                "保留期需为 0–36500 天，启用汇总清理时请设置不大于汇总期限的正数明细期限"
            )
        if self.detect_seconds and not 60 <= self.detect_seconds <= 300:
            raise ValueError("自动检测间隔必须为 0 或 60–300 秒")

    @property
    def targets(self):
        return self.sources or (
            (Source("主日志", self.watch, self.fmt),) if self.watch else ()
        )

    @property
    def dataset(self):
        return (
            "demo"
            if self.demo and not self.targets and not self.log_root and not self.setup
            else "live"
        )

    @classmethod
    def env(cls):
        path = os.getenv("NGX_WATCH_FILE", WATCH_FILE)
        offset = os.getenv("NGX_UTC_OFFSET_MINUTES")
        manifest = os.getenv("NGX_SOURCES_FILE")
        users = os.getenv("NGX_USERS_FILE")
        if (
            not users
            and os.getenv("NGX_SETUP") == "1"
            and Path("/config/users.json").is_file()
        ):
            users = "/config/users.json"
        if path and manifest:
            raise ValueError("单文件和来源清单只能设置一项")
        if os.getenv("NGX_FORMAT", "auto") not in FORMATS:
            raise ValueError("未知 NGX_FORMAT")
        return cls(
            Path(os.getenv("NGX_DB", DB_PATH)),
            os.getenv("NGX_DEMO", "1" if DEMO_MODE else "0") == "1",
            Path(path).resolve() if path else None,
            timezone(timedelta(minutes=int(offset))) if offset else None,
            os.getenv("NGX_FORMAT", "auto"),
            read_sources(Path(manifest)) if manifest else (),
            Path(users) if users else None,
            int(os.getenv("NGX_DETECT_SECONDS", "0")),
            Path(os.environ["NGX_REGIONS_FILE"])
            if os.getenv("NGX_REGIONS_FILE")
            else None,
            Path(os.environ["NGX_LOG_ROOT"]).resolve()
            if os.getenv("NGX_LOG_ROOT")
            else None,
            int(os.getenv("NGX_DETAIL_DAYS", "0")),
            int(os.getenv("NGX_SUMMARY_DAYS", "0")),
            os.getenv("NGX_SETUP") == "1",
        )
