import csv
import re
from hashlib import blake2b
from ipaddress import ip_address, ip_network
from urllib.parse import urlsplit

STATIC = re.compile(
    r"\.(?:css|m?js|map|woff2?|ttf|png|gif|jpe?g|webp|avif|svg|ico|xml|json|mp[34]|pdf|zip|txt)$",
    re.IGNORECASE,
)


class Regions:
    """Operator-supplied CIDR labels. Search longest prefix first."""

    def __init__(self, file):
        self.tables = {4: {}, 6: {}}
        if file:
            with file.open(encoding="utf-8-sig", newline="") as f:
                reader = csv.DictReader(f)
                if reader.fieldnames != ["cidr", "region"]:
                    raise ValueError("区域文件表头必须为 cidr,region")
                for i, row in enumerate(reader):
                    if not row["cidr"] or not row["region"]:
                        raise ValueError("网段或地区为空")
                    network = ip_network(row["cidr"].strip())
                    label = row["region"].strip()
                    if not label or len(label) > 64 or i >= 100000:
                        raise ValueError("地区映射限 10 万条，标签需 1–64 字")
                    shift = network.max_prefixlen - network.prefixlen
                    self.tables[network.version].setdefault(shift, {})[
                        int(network.network_address) >> shift
                    ] = label
        for ver in self.tables:
            self.tables[ver] = sorted(self.tables[ver].items())

    def lookup(self, ip):
        addr = ip_address(ip)
        for shift, items in self.tables[addr.version]:
            if label := items.get(int(addr) >> shift):
                return label
        return None


def domain(url):
    if not isinstance(url, str) or not url.startswith(("http://", "https://", "//")):
        return None
    try:
        host = urlsplit(url).hostname or ""
        if not re.fullmatch("[a-z0-9.-]{1,253}", host) or re.fullmatch("[0-9.]+", host):
            return None
        return host
    except ValueError:
        return None


def classify(ip, ua, ref, bot, key, regions, method, path, status):
    browser = os = device = visitor = region = None
    if regions:
        region = regions.lookup(ip)
    if ua and ua != "-":
        text = ua.lower()
        if bot:
            browser = device = "Bot"
        else:
            browser = next(
                (
                    label
                    for match, label in (
                        ("edg/", "Edge"),
                        ("opr/", "Opera"),
                        ("firefox/", "Firefox"),
                        ("fxios/", "Firefox"),
                        ("chrome/", "Chrome"),
                        ("crios/", "Chrome"),
                        ("safari/", "Safari"),
                        ("curl/", "curl"),
                    )
                    if match in text
                ),
                "其他",
            )
            device = (
                "平板"
                if "ipad" in text or ("android" in text and "mobile" not in text)
                else "手机"
                if any(t in text for t in ("mobile", "iphone", "android"))
                else "桌面"
                if any(t in text for t in ("windows", "macintosh", "x11"))
                else "其他"
            )
            if key:
                visitor = blake2b(
                    (ip + "\0" + ua).encode(), key=key, digest_size=16
                ).hexdigest()
        os = next(
            (
                label
                for match, label in (
                    ("android", "Android"),
                    ("iphone", "iOS"),
                    ("ipad", "iPadOS"),
                    ("windows", "Windows"),
                    ("mac os", "macOS"),
                    ("linux", "Linux"),
                )
                if match in text
            ),
            "其他",
        )
    page = (
        method == "GET"
        and (200 <= status < 300 or status == 304)
        and not bot
        and not path.startswith(("/api/", "/[hidden]"))
        and not STATIC.search(path)
    )
    return browser, os, device, domain(ref), region, visitor, int(page)
