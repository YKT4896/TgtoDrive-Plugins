# -*- coding: utf-8 -*-
"""自动追番 0.3.4 —— TgtoDrive 插件。

订阅番剧：RSS（蜜柑等）与番剧资源站双来源；卡片看进度/缺口，
有新集自动转存到用户点选的网盘存放目录。不做改名入库。
干净重写，只用 Python 标准库（115 目录浏览可选 p115client，容器自带时启用）。
"""
import hashlib
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

VERSION = "0.3.4"
PLUGIN_ID = "mikan-rss"
STATE_FILE = "zhuifan_state.json"
PROVIDERS = ("115", "guangya", "123")
PROVIDER_LABELS = {"115": "115", "guangya": "光鸭", "123": "123"}
FINISH_BUFFER_HOURS = 24
MAX_TIMELINE = 300
MAX_RETRIES = 5
MIKAN_SITE_ID = "mikan"
MIKAN_TEMPLATE = "https://mikanani.me/RSS/Search?searchstr={keyword}"

# ---------------------------------------------------------------- 基础工具

def _now():
    return int(time.time())


def _uid(prefix="sub"):
    return prefix + "-" + hashlib.sha1(f"{time.time_ns()}-{os.urandom(4).hex()}".encode()).hexdigest()[:12]


def _clean_text(value, limit=200):
    return re.sub(r"\s+", " ", str(value or "")).strip()[:limit]


def normalize_title(value):
    """标题归一化：去标点/空白/季后缀，供匹配比较。"""
    text = str(value or "").lower()
    text = re.sub(r"第[一二三四五六七八九十\d]+[季期]", "", text)
    text = re.sub(r"\bseason\s*\d+\b|\bs\d{1,2}\b", "", text)
    text = re.sub(r"[\s\-_·:：!！?？~～/\\|()（）\[\]【】「」『』\"'’‘.,，。]+", "", text)
    return text


_EP_PATTERNS = [
    re.compile(r"(?i)\bS(\d{1,2})E(\d{1,4})\b"),
    re.compile(r"第\s*(\d{1,4})\s*[集话話回]"),
    re.compile(r"(?i)\bEP?\s*(\d{1,4})\b"),
    re.compile(r"[\[【]\s*(\d{1,4})\s*[\]】]"),
    re.compile(r"[-–—]\s*(\d{1,4})(?:\s*(?:END|完|v\d))?\s*(?:[\[【(（]|$)"),
]

_CN_DIGITS = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}


def _cn_number(text):
    text = str(text or "").strip()
    if text.isdigit():
        return int(text)
    if text in _CN_DIGITS:
        return _CN_DIGITS[text]
    if text.startswith("十") and len(text) == 2:
        return 10 + _CN_DIGITS.get(text[1], 0)
    if text.endswith("十") and len(text) == 2:
        return _CN_DIGITS.get(text[0], 0) * 10
    return None


def parse_episode(title):
    """从发布标题里认季/集。认不出返回 (None, None)。"""
    text = str(title or "")
    m = _EP_PATTERNS[0].search(text)
    if m:
        return int(m.group(1)), int(m.group(2))
    season = 1
    sm = re.search(r"第([一二三四五六七八九十\d]+)[季期]", text)
    if sm:
        season = _cn_number(sm.group(1)) or 1
    for pat in _EP_PATTERNS[1:]:
        m = pat.search(text)
        if m:
            ep = int(m.group(1))
            if 0 < ep <= 2000:
                return season, ep
    return None, None


def link_kind(link):
    text = str(link or "").strip().lower()
    if text.startswith("magnet:"):
        return "magnet"
    if text.startswith("ed2k://"):
        return "ed2k"
    if "115.com/s/" in text or "115cdn.com/s/" in text:
        return "share115"
    if "123pan" in text or "123684" in text or "123865" in text:
        return "share123"
    if "guangya" in text:
        return "shareguangya"
    return "other"


def link_hash(link):
    return hashlib.sha256(str(link or "").strip().encode()).hexdigest()[:24]


# ---------------------------------------------------------------- 状态存取

def default_state():
    return {
        "version": 3,
        "subscriptions": [],
        "sites": [],
        "mikan_enabled": True,
        "rss_monitors": [],
        "global_storage": {"provider": "115", "folder_id": "", "folder_path": ""},
        "seen_links": [],
        "jobs": [],
        "timeline": [],
        "last_check": 0,
        "last_result": "",
    }


def _migrate_legacy(raw):
    """兼容旧「番剧追更」数据形状：尽量把订阅名单捞回来，其余丢弃。"""
    state = default_state()
    if not isinstance(raw, dict):
        return state
    if raw.get("version") == 3 and isinstance(raw.get("subscriptions"), list):
        state.update({k: raw[k] for k in state if k in raw})
        state["sites"] = normalize_sites(state.get("sites"))
        state["mikan_enabled"] = bool(state.get("mikan_enabled", True))
        state["rss_monitors"] = normalize_rss_monitors(state.get("rss_monitors"))
        return state
    legacy = []
    for key in ("subscriptions", "shows", "follows", "items"):
        if isinstance(raw.get(key), list):
            legacy = raw[key]
            break
    for item in legacy:
        if not isinstance(item, dict):
            continue
        title = _clean_text(item.get("title") or item.get("name") or item.get("show_title"))
        if not title:
            continue
        state["subscriptions"].append(new_subscription({
            "title": title,
            "aliases": item.get("aliases") or [],
            "season": item.get("season") or 1,
            "total_eps": item.get("total_eps") or item.get("total") or 0,
            "poster": item.get("poster") or item.get("cover") or "",
            "feed_url": item.get("feed_url") or item.get("rss") or item.get("url") or "",
            "keyword": item.get("keyword") or title,
            "enabled": item.get("enabled", True),
        }))
    return state


def load_state(context):
    path = Path(context["data_dir"]) / STATE_FILE
    raw = None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        for name in ("state.json", "rss_follow_state.json", "mikan_state.json"):
            try:
                raw = json.loads((Path(context["data_dir"]) / name).read_text(encoding="utf-8"))
                break
            except (OSError, ValueError):
                raw = None
    return _migrate_legacy(raw)


def save_state(state, context):
    path = Path(context["data_dir"]) / STATE_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def add_event(state, kind, text, sub_id=""):
    state["timeline"].insert(0, {"ts": _now(), "kind": kind, "text": _clean_text(text, 300), "sub_id": sub_id})
    del state["timeline"][MAX_TIMELINE:]


# ---------------------------------------------------------------- 资源站

def normalize_sites(raw):
    sites = []
    for item in raw or []:
        if not isinstance(item, dict):
            continue
        name = _clean_text(item.get("name"), 60)
        template = _clean_text(item.get("template") or item.get("url") or "", 1000)
        if not name or not template:
            continue
        sites.append({
            "id": str(item.get("id") or _uid("site")),
            "name": name,
            "template": template,
            "enabled": bool(item.get("enabled", True)),
            "builtin": False,
        })
    return sites


def sites_view(state):
    """内置蜜柑预设 + 用户自定义资源站。"""
    builtin = {"id": MIKAN_SITE_ID, "name": "蜜柑计划", "template": MIKAN_TEMPLATE,
               "enabled": bool(state.get("mikan_enabled", True)), "builtin": True}
    return [builtin] + normalize_sites(state.get("sites"))


def new_site(data):
    name = _clean_text((data or {}).get("name"), 60)
    template = _clean_text((data or {}).get("template"), 1000)
    if not name:
        raise ValueError("请填写资源站名称")
    if not template.lower().startswith(("http://", "https://")):
        raise ValueError("RSS 地址模板要以 http:// 或 https:// 开头")
    return {"id": _uid("site"), "name": name, "template": template,
            "enabled": bool((data or {}).get("enabled", True)), "builtin": False}


def parse_site_lines(text, existing_templates=()):
    """批量导入解析：一行一个资源站，「名称|地址模板」或只写地址。

    只写地址时用域名当名称；空行跳过；与已有/本次重复的地址去重。
    返回 (新站点列表, 跳过数量)。
    """
    seen = {str(t).strip() for t in existing_templates}
    sites, skipped = [], 0
    for raw in str(text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        if "|" in line:
            name, _, template = line.partition("|")
            name, template = name.strip(), template.strip()
        else:
            name, template = "", line
        if not template.lower().startswith(("http://", "https://")):
            skipped += 1
            continue
        if template in seen:
            skipped += 1
            continue
        seen.add(template)
        if not name:
            name = urllib.parse.urlparse(template).netloc or "资源站"
        sites.append({"id": _uid("site"), "name": _clean_text(name, 60),
                      "template": _clean_text(template, 1000),
                      "enabled": True, "builtin": False})
    return sites, skipped


def site_url(site, keyword):
    """模板里的 {keyword} 换成番名（URL 编码）；没有占位符就是固定 RSS 源。"""
    return site["template"].replace("{keyword}", urllib.parse.quote(str(keyword or "")))


# ---------------------------------------------------------------- RSS 监控

def normalize_rss_monitors(raw):
    monitors = []
    for item in raw or []:
        if not isinstance(item, dict):
            continue
        name = _clean_text(item.get("name"), 60)
        url = _clean_text(item.get("url"), 1000)
        if not name or not url:
            continue
        storage = item.get("storage") if isinstance(item.get("storage"), dict) else {}
        monitors.append({
            "id": str(item.get("id") or _uid("rss")),
            "name": name, "url": url,
            "keywords": _clean_text(item.get("keywords"), 300),
            "enabled": bool(item.get("enabled", True)),
            "transfer_existing": bool(item.get("transfer_existing", False)),
            "initialized": bool(item.get("initialized", False)),
            "seen": [str(h) for h in (item.get("seen") or [])][-2000:],
            "storage": {
                "provider": storage.get("provider") if storage.get("provider") in PROVIDERS else "",
                "folder_id": str(storage.get("folder_id") or ""),
                "folder_path": _clean_text(storage.get("folder_path"), 500),
            },
            "created_at": int(item.get("created_at") or _now()),
            "last_check": int(item.get("last_check") or 0),
            "last_error": _clean_text(item.get("last_error"), 300),
        })
    return monitors


def new_rss_monitor(data):
    name = _clean_text((data or {}).get("name"), 60)
    url = _clean_text((data or {}).get("url"), 1000)
    if not url.lower().startswith(("http://", "https://")):
        raise ValueError("RSS 地址要以 http:// 或 https:// 开头")
    if not name:
        name = urllib.parse.urlparse(url).netloc or "RSS 监控"
    monitor = normalize_rss_monitors([{**(data or {}), "name": name, "url": url}])[0]
    monitor["id"] = _uid("rss")
    monitor["seen"] = []
    monitor["initialized"] = False
    return monitor


def rss_keyword_match(monitor, title):
    words = [w.strip().lower() for w in re.split(r"[,，]", monitor.get("keywords") or "") if w.strip()]
    if not words:
        return True
    low = str(title or "").lower()
    return any(w in low for w in words)


# ---------------------------------------------------------------- 订阅模型

def new_subscription(data):
    title = _clean_text(data.get("title"))
    storage = data.get("storage") if isinstance(data.get("storage"), dict) else {}
    provider = storage.get("provider") if storage.get("provider") in PROVIDERS else ""
    return {
        "id": data.get("id") or _uid(),
        "title": title,
        "aliases": [_clean_text(a) for a in (data.get("aliases") or []) if _clean_text(a)][:8],
        "season": max(1, int(data.get("season") or 1)),
        "total_eps": max(0, int(data.get("total_eps") or 0)),
        "poster": _clean_text(data.get("poster"), 500),
        "source": data.get("source") if data.get("source") in ("rss", "site") else "rss",
        "feed_url": _clean_text(data.get("feed_url"), 1000),
        "keyword": _clean_text(data.get("keyword")) or title,
        "enabled": bool(data.get("enabled", True)),
        "finished": bool(data.get("finished", False)),
        "owned_eps": sorted({int(e) for e in (data.get("owned_eps") or []) if str(e).isdigit() and int(e) > 0}),
        "next_ep_date": _clean_text(data.get("next_ep_date"), 32),
        "storage": {
            "provider": provider,
            "folder_id": str(storage.get("folder_id") or ""),
            "folder_path": _clean_text(storage.get("folder_path"), 500),
        },
        "created_at": int(data.get("created_at") or _now()),
        "last_check": int(data.get("last_check") or 0),
        "last_error": _clean_text(data.get("last_error"), 300),
    }


def resolve_storage(state, sub, params):
    """每部番单独存放优先，其次全局默认，再次设置里的第一个网盘。"""
    own = sub.get("storage") or {}
    glob = state.get("global_storage") or {}
    providers = [p for p in (params.get("providers") or ["115"]) if p in PROVIDERS] or ["115"]
    if own.get("folder_id") or own.get("provider"):
        return {
            "provider": own.get("provider") if own.get("provider") in PROVIDERS else providers[0],
            "folder_id": str(own.get("folder_id") or ""),
            "folder_path": own.get("folder_path") or "",
            "scope": "sub",
        }
    return {
        "provider": glob.get("provider") if glob.get("provider") in PROVIDERS else providers[0],
        "folder_id": str(glob.get("folder_id") or ""),
        "folder_path": glob.get("folder_path") or "",
        "scope": "global",
    }


def progress_of(sub):
    owned = set(sub.get("owned_eps") or [])
    total = int(sub.get("total_eps") or 0)
    latest = max(owned) if owned else 0
    horizon = total or latest
    gaps = [e for e in range(1, horizon + 1) if e not in owned]
    return {"owned": sorted(owned), "latest": latest, "total": total, "gaps": gaps,
            "complete": bool(total and not gaps)}


def sub_view(state, sub, params):
    prog = progress_of(sub)
    storage = resolve_storage(state, sub, params)
    if sub.get("finished"):
        status = "已完结"
    elif not sub.get("enabled"):
        status = "已暂停"
    elif prog["complete"]:
        status = "已收齐"
    elif prog["gaps"]:
        status = f"缺 {len(prog['gaps'])} 集"
    elif prog["latest"]:
        status = "追更中"
    else:
        status = "待首集"
    return {**sub, "progress": prog, "storage_resolved": storage, "status": status}

# ---------------------------------------------------------------- 资源解析与选源

_MAGNET_RE = re.compile(r"magnet:\?xt=urn:btih:[A-Za-z0-9]+[^\s\"'<>]*", re.I)
_ED2K_RE = re.compile(r"ed2k://\|file\|[^\s\"'<>]+", re.I)
_SHARE_RE = re.compile(r"https?://(?:115\.com|115cdn\.com)/s/[A-Za-z0-9]+[^\s\"'<>]*", re.I)


def extract_links(text):
    links = []
    for pat in (_MAGNET_RE, _ED2K_RE, _SHARE_RE):
        links.extend(pat.findall(str(text or "")))
    return list(dict.fromkeys(links))


def parse_feed(xml_text):
    """解析 RSS/Atom，返回 [{title, link, links, published}]。"""
    items = []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return items
    for node in root.iter():
        tag = node.tag.rsplit("}", 1)[-1].lower()
        if tag not in ("item", "entry"):
            continue
        fields = {}
        for child in node:
            ctag = child.tag.rsplit("}", 1)[-1].lower()
            if ctag == "link":
                href = child.get("href") or (child.text or "")
                fields.setdefault("link", href.strip())
                if child.get("type") == "application/x-bittorrent" and href:
                    fields.setdefault("torrent", href.strip())
            elif ctag in ("title", "description", "summary", "pubdate", "published", "updated", "guid"):
                fields[ctag] = (child.text or "").strip()
            elif ctag == "enclosure":
                url = child.get("url") or ""
                if url:
                    fields.setdefault("torrent", url)
        title = fields.get("title", "")
        if not title:
            continue
        blob = " ".join(fields.values())
        links = extract_links(blob)
        if fields.get("link") and link_kind(fields["link"]) != "other":
            links.insert(0, fields["link"])
        items.append({
            "title": title,
            "link": fields.get("link", ""),
            "links": list(dict.fromkeys(links)),
            "published": fields.get("pubdate") or fields.get("published") or fields.get("updated") or "",
        })
    return items


def title_matches(sub, release_title):
    names = [sub.get("title", ""), sub.get("keyword", "")] + list(sub.get("aliases") or [])
    hay = normalize_title(release_title)
    for name in names:
        needle = normalize_title(name)
        if needle and needle in hay:
            return True
    return False


def score_release(title, params, sub=None):
    """选源打分：分辨率/字幕/字幕组偏好。越高越好，命中排除词返回 None。"""
    text = str(title or "")
    low = text.lower()
    for word in re.split(r"[,，]", str(params.get("exclude") or "")):
        word = word.strip()
        if word and word.lower() in low:
            return None
    score = 0
    quality = str(params.get("quality") or "1080")
    found_q = 0
    for q in (2160, 1440, 1080, 720, 480):
        if f"{q}p" in low or (q == 2160 and "4k" in low):
            found_q = q
            break
    if quality == "auto":
        score += found_q // 10
    elif quality.isdigit():
        want = int(quality)
        score += 100 - abs(found_q - want) // 10 if found_q else 0
    subtitle = str(params.get("subtitle") or "sc")
    has_sc = any(w in text for w in ("简", "CHS", "GB", "简日", "简繁"))
    has_tc = any(w in text for w in ("繁", "CHT", "BIG5", "繁日"))
    if subtitle == "sc":
        score += 40 if has_sc else (-20 if has_tc else 0)
    elif subtitle == "tc":
        score += 40 if has_tc else (-20 if has_sc else 0)
    elif subtitle == "both":
        score += 30 if (has_sc or has_tc) else 0
    groups = [g.strip() for g in re.split(r"[,，]", str(params.get("groups") or "")) if g.strip()]
    for idx, group in enumerate(groups):
        if group.lower() in low:
            score += 50 - idx * 5
            break
    if "hevc" in low or "h265" in low or "x265" in low:
        score += 5
    return score


def pick_candidates(sub, items, params):
    """从资源列表挑每集最佳一条。返回 {ep: item}。"""
    owned = set(sub.get("owned_eps") or [])
    best = {}
    for item in items:
        if not item.get("links"):
            continue
        if not title_matches(sub, item["title"]):
            continue
        season, ep = parse_episode(item["title"])
        if ep is None or season != int(sub.get("season") or 1):
            continue
        if ep in owned:
            continue
        score = score_release(item["title"], params, sub)
        if score is None:
            continue
        current = best.get(ep)
        if current is None or score > current[0]:
            best[ep] = (score, item)
    return {ep: item for ep, (score, item) in sorted(best.items())}


def wanted_episodes(sub, candidates, params):
    """决定本轮转哪些集：新集必转；缺集按开关补。"""
    prog = progress_of(sub)
    gaps = set(prog["gaps"])
    latest = prog["latest"]
    wanted = []
    for ep in sorted(candidates):
        if ep > latest:
            wanted.append(ep)
        elif ep in gaps and params.get("fill_gaps", True):
            wanted.append(ep)
    return wanted


def check_finished(sub, params, now=None):
    """完结判定：总集数明确、已收齐、且距最后一集记录过缓冲期。"""
    if not params.get("auto_stop", True):
        return False
    prog = progress_of(sub)
    if not prog["complete"]:
        return False
    last = int(sub.get("last_episode_at") or 0)
    if last and (now or _now()) - last < FINISH_BUFFER_HOURS * 3600:
        return False
    return True


def retry_delay(attempt):
    """失败重试退避（秒）：5 分、15 分、1 小时、3 小时、6 小时封顶。"""
    table = [300, 900, 3600, 10800, 21600]
    return table[min(max(attempt, 1) - 1, len(table) - 1)]


# ---------------------------------------------------------------- 网络与 TTD 接口

def http_get(url, proxy="", timeout=10):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (zhuifan-subscribe)"})
    opener = urllib.request.build_opener()
    if proxy:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
    with opener.open(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", "replace")


def ttd_base_token(params):
    port = str(params.get("api_port") or "").strip()
    base = f"http://127.0.0.1:{int(port)}" if port.isdigit() else (
        os.getenv("TGTO_OPENAPI_BASE_URL", "").strip().rstrip("/") or "http://127.0.0.1:12366")
    token = str(params.get("token") or "").strip()
    if not token:
        raise ValueError("请先在插件设置里填 TTD 的 OpenAPI 令牌（实用工具 → OpenAPI）")
    return base, token


def ttd_call(params, path, body=None, timeout=10):
    base, token = ttd_base_token(params)
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(base + path, data=data,
                                 method="POST" if body is not None else "GET",
                                 headers={"Authorization": "Bearer " + token,
                                          "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8", "replace") or "{}")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:200]
        raise RuntimeError(f"TTD 接口返回 {exc.code}：{detail}") from None


def storage_providers(params):
    """问 TTD 哪些网盘可用、各自默认存放目录。"""
    data = ttd_call(params, "/api/media/providers")
    targets = {}
    if isinstance(data, dict):
        targets = ((data.get("transfer") or {}).get("targets") or {})
    rows = []
    for pid in PROVIDERS:
        info = targets.get(pid) if isinstance(targets, dict) else None
        rows.append({
            "id": pid, "label": PROVIDER_LABELS[pid],
            "ready": bool(info),
            "default_folder": _clean_text((info or {}).get("folder_path") or (info or {}).get("path") or "", 500)
            if isinstance(info, dict) else "",
        })
    return rows


def _p115_client(params):
    """借 TTD 的 115 登录态浏览目录（容器自带 p115client 时）。"""
    try:
        from p115client import P115Client
    except ImportError:
        raise RuntimeError("TTD 容器缺少 115 组件，暂时不能点选目录；可先用 TTD 默认存放目录") from None
    result = ttd_call(params, "/api/115/openapi-cookie", body={}, timeout=10)
    cookie = result.get("cookie") if isinstance(result, dict) else ""
    if not cookie:
        raise RuntimeError("TTD 还没有可用的 115 登录态，请先在 TTD 里登录 115")
    return P115Client(cookie)


def storage_browse(params, provider, folder_id="0"):
    """列存放目录供点选。115 走目录浏览；光鸭/123 暂用 TTD 默认目录。"""
    if provider != "115":
        rows = {r["id"]: r for r in storage_providers(params)}
        info = rows.get(provider) or {}
        return {"provider": provider, "folders": [], "path": info.get("default_folder", ""),
                "note": f"{PROVIDER_LABELS.get(provider, provider)}暂不支持在插件里点选目录，将使用 TTD 里保存的默认存放目录"}
    client = _p115_client(params)
    rows = client.fs_files({"cid": str(folder_id or "0"), "limit": 200, "show_dir": 1})
    data = rows.get("data") if isinstance(rows, dict) else []
    folders = []
    for row in data or []:
        if not isinstance(row, dict):
            continue
        is_dir = str(row.get("fc", "0")) == "0" and not row.get("fid")
        cid = str(row.get("cid") or row.get("fid") or "")
        name = _clean_text(row.get("n") or row.get("name") or "", 200)
        if is_dir and cid and name:
            folders.append({"id": cid, "name": name})
    return {"provider": provider, "folder_id": str(folder_id or "0"), "folders": folders, "note": ""}


def storage_verify(params, storage):
    """核对存放目录还在不在；115 目录不存在时明确报错，不乱转。"""
    if not storage.get("folder_id"):
        return {"ok": True, "note": "未单独选目录，使用 TTD 默认存放目录"}
    if storage.get("provider") != "115":
        return {"ok": True, "note": "该网盘使用 TTD 默认存放目录"}
    try:
        client = _p115_client(params)
        info = client.fs_files({"cid": str(storage["folder_id"]), "limit": 1, "show_dir": 1})
        if isinstance(info, dict) and info.get("state") is False:
            return {"ok": False, "note": "存放目录不存在或已被删除，请重新点选"}
        return {"ok": True, "note": "存放目录可用"}
    except Exception as exc:  # 核对失败不阻断，交给转存回执判断
        return {"ok": True, "note": f"目录核对未完成（{exc}），转存时以回执为准"}


def submit_transfer(params, title, link, storage):
    """经 TTD 预览后提交转存/离线，带上用户点选的存放目录。"""
    kind = link_kind(link)
    item = {"title": title[:500]}
    if kind.startswith("share"):
        item["url"] = link
    else:
        item.update(link_type="offline", link=link)
    preview = ttd_call(params, "/api/media/resources/preview", {"items": [item]})
    rows = preview.get("items") if isinstance(preview, dict) else None
    if not rows:
        raise RuntimeError("TTD 未识别这个资源链接")
    row = rows[0]
    share_url = row.get("share_url") or link
    payload = {"source": f"plugin:{PLUGIN_ID}:rss"}
    if storage.get("folder_id"):
        payload["folder_id"] = str(storage["folder_id"])
        payload["target_folder_id"] = str(storage["folder_id"])
    if kind.startswith("share"):
        provider = row.get("provider") or storage["provider"]
        payload.update(provider=provider, share_url=share_url)
        result = ttd_call(params, "/api/media/resources/transfer", payload)
    else:
        allowed = row.get("supported_targets")
        if allowed is not None and storage["provider"] not in allowed:
            raise RuntimeError(f"这个资源不支持转到{PROVIDER_LABELS.get(storage['provider'], storage['provider'])}")
        payload.update(provider=storage["provider"], link=share_url)
        result = ttd_call(params, "/api/media/resources/offline", payload)
    if isinstance(result, dict) and str(result.get("submitted_count", 1)) == "0":
        raise RuntimeError("TTD 没有受理转存任务")
    return result


# ---------------------------------------------------------------- 检查引擎

def fetch_items(sub, params, fetcher=None, sites=None):
    """拉这部番的资源列表：自己的 RSS + 已启用资源站 + 设置里的附加 RSS。

    串行逐个查（单请求超时由 http_get 的 10 秒上限保证）；某个站失败
    只记错误、不影响其他源。结果按链接/标题去重合并。
    """
    fetcher = fetcher or (lambda url: http_get(url, proxy=str(params.get("proxy") or "")))
    keyword = sub.get("keyword") or sub["title"]
    sources = []  # (来源名, url)
    if sub.get("feed_url"):
        sources.append(("这部番的 RSS", sub["feed_url"]))
    for site in sites or []:
        if site.get("enabled", True):
            sources.append((f"资源站「{site['name']}」", site_url(site, keyword)))
    for line in str(params.get("feeds") or "").splitlines():
        line = line.strip()
        if line:
            sources.append(("附加 RSS", line.replace("{keyword}", urllib.parse.quote(keyword))))
    items, errors, seen_urls, seen_items = [], [], set(), set()
    for label, url in sources:
        if url in seen_urls:
            continue
        seen_urls.add(url)
        try:
            found = parse_feed(fetcher(url))
        except Exception as exc:
            errors.append(f"{label}读取失败：{_clean_text(exc, 120)}")
            continue
        for item in found:
            key = link_hash(item["links"][0]) if item.get("links") else normalize_title(item["title"])
            if key in seen_items:
                continue
            seen_items.add(key)
            items.append(item)
    return items, errors


def check_subscription(state, sub, params, fetcher=None, submitter=None, dry_run=False):
    """检查一部番：找新集/缺集 -> 去重 -> 转存（或只报告）。返回本轮摘要。"""
    submitter = submitter or submit_transfer
    items, errors = fetch_items(sub, params, fetcher, sites=sites_view(state))
    for err in errors:
        add_event(state, "error", f"《{sub['title']}》{err}", sub["id"])
    candidates = pick_candidates(sub, items, params)
    wanted = wanted_episodes(sub, candidates, params)
    storage = resolve_storage(state, sub, params)
    seen = set(state.get("seen_links") or [])
    done, failed, skipped = [], [], []
    for ep in wanted:
        item = candidates[ep]
        link = item["links"][0]
        digest = link_hash(link)
        if digest in seen:
            skipped.append(ep)
            continue
        if dry_run:
            done.append(ep)
            continue
        try:
            submitter(params, item["title"], link, storage)
        except Exception as exc:
            failed.append({"ep": ep, "error": _clean_text(exc, 200)})
            _queue_retry(state, sub, ep, item, storage, str(exc))
            continue
        seen.add(digest)
        if ep not in sub["owned_eps"]:
            sub["owned_eps"] = sorted(sub["owned_eps"] + [ep])
        sub["last_episode_at"] = _now()
        done.append(ep)
        add_event(state, "transfer",
                  f"《{sub['title']}》第 {ep} 集已转存到{PROVIDER_LABELS.get(storage['provider'], '')}"
                  f"{storage.get('folder_path') or '默认目录'}", sub["id"])
    state["seen_links"] = sorted(seen)[-5000:]
    sub["last_check"] = _now()
    sub["last_error"] = "；".join(errors)[:300]
    if check_finished(sub, params):
        sub["finished"] = True
        sub["enabled"] = False
        add_event(state, "finished", f"《{sub['title']}》已收齐，自动停追", sub["id"])
    return {"sub_id": sub["id"], "title": sub["title"], "found": sorted(candidates),
            "transferred": done, "failed": failed, "skipped": skipped, "errors": errors}


def _queue_retry(state, sub, ep, item, storage, error):
    for job in state["jobs"]:
        if job["sub_id"] == sub["id"] and job["ep"] == ep and job["status"] == "pending":
            job["attempts"] += 1
            job["next_at"] = _now() + retry_delay(job["attempts"])
            job["error"] = _clean_text(error, 200)
            if job["attempts"] > MAX_RETRIES:
                job["status"] = "failed"
            return job
    job = {"id": _uid("job"), "sub_id": sub["id"], "ep": ep, "title": item["title"],
           "link": item["links"][0], "storage": storage, "attempts": 1,
           "next_at": _now() + retry_delay(1), "status": "pending",
           "error": _clean_text(error, 200), "created_at": _now()}
    state["jobs"].append(job)
    return job


def run_retries(state, params, submitter=None, force=False):
    submitter = submitter or submit_transfer
    subs = {s["id"]: s for s in state["subscriptions"]}
    done = failed = 0
    for job in state["jobs"]:
        if job["status"] != "pending":
            continue
        if not force and job["next_at"] > _now():
            continue
        sub = subs.get(job.get("sub_id"))
        if not sub and not job.get("rss_id"):
            job["status"] = "failed"
            continue
        try:
            submitter(params, job["title"], job["link"], job["storage"])
        except Exception as exc:
            job["attempts"] += 1
            job["error"] = _clean_text(exc, 200)
            job["next_at"] = _now() + retry_delay(job["attempts"])
            if job["attempts"] > MAX_RETRIES:
                job["status"] = "failed"
                if sub:
                    add_event(state, "error", f"《{sub['title']}》第 {job['ep']} 集重试多次仍失败：{job['error']}", sub["id"])
                else:
                    add_event(state, "error", f"RSS监控重试多次仍失败：{job['title'][:60]}")
            failed += 1
            continue
        job["status"] = "done"
        if sub:
            if job["ep"] not in sub["owned_eps"]:
                sub["owned_eps"] = sorted(sub["owned_eps"] + [job["ep"]])
            add_event(state, "transfer", f"《{sub['title']}》第 {job['ep']} 集重试转存成功", sub["id"])
        else:
            monitor = next((m for m in state.get("rss_monitors") or []
                            if m["id"] == job.get("rss_id")), None)
            if monitor and job.get("link_hash"):
                monitor["seen"] = sorted(set(monitor.get("seen") or []) | {job["link_hash"]})[-2000:]
            add_event(state, "transfer", f"RSS监控「{monitor['name'] if monitor else ''}」重试转存成功：{job['title'][:60]}")
        done += 1
    state["jobs"] = [j for j in state["jobs"] if j["status"] == "pending"][-200:]
    return {"done": done, "failed": failed}


def _queue_retry_rss(state, monitor, item, storage, error):
    digest = link_hash(item["links"][0])
    for job in state["jobs"]:
        if job.get("rss_id") == monitor["id"] and job.get("link_hash") == digest and job["status"] == "pending":
            job["attempts"] += 1
            job["next_at"] = _now() + retry_delay(job["attempts"])
            job["error"] = _clean_text(error, 200)
            if job["attempts"] > MAX_RETRIES:
                job["status"] = "failed"
            return job
    job = {"id": _uid("job"), "sub_id": "", "rss_id": monitor["id"], "ep": 0,
           "title": item["title"], "link": item["links"][0], "link_hash": digest,
           "storage": storage, "attempts": 1, "next_at": _now() + retry_delay(1),
           "status": "pending", "error": _clean_text(error, 200), "created_at": _now()}
    state["jobs"].append(job)
    return job


def check_rss_monitor(state, monitor, params, fetcher=None, submitter=None, dry_run=False):
    """检查一条 RSS 监控：关键词过滤、链接哈希去重、自动转存。

    首次检查默认只把现有条目记为已见、不转存（transfer_existing 开才转）。
    """
    submitter = submitter or submit_transfer
    fetcher = fetcher or (lambda url: http_get(url, proxy=str(params.get("proxy") or "")))
    result = {"rss_id": monitor["id"], "name": monitor["name"],
              "transferred": [], "failed": [], "recorded": 0, "error": ""}
    try:
        items = parse_feed(fetcher(monitor["url"]))
    except Exception as exc:
        result["error"] = _clean_text(exc, 200)
        monitor["last_error"] = result["error"]
        monitor["last_check"] = _now()
        add_event(state, "error", f"RSS监控「{monitor['name']}」读取失败：{result['error']}")
        return result
    storage = resolve_storage(state, monitor, params)
    seen = set(monitor.get("seen") or [])
    global_seen = set(state.get("seen_links") or [])
    first = not monitor.get("initialized")
    for item in items:
        if not item.get("links") or not rss_keyword_match(monitor, item["title"]):
            continue
        link = item["links"][0]
        digest = link_hash(link)
        if digest in seen:
            continue
        if first and not monitor.get("transfer_existing"):
            seen.add(digest)
            result["recorded"] += 1
            continue
        if dry_run:
            result["transferred"].append(item["title"])
            continue
        if digest in global_seen:
            seen.add(digest)
            continue
        try:
            submitter(params, item["title"], link, storage)
        except Exception as exc:
            result["failed"].append({"title": item["title"], "error": _clean_text(exc, 200)})
            _queue_retry_rss(state, monitor, item, storage, str(exc))
            continue
        seen.add(digest)
        global_seen.add(digest)
        result["transferred"].append(item["title"])
        add_event(state, "transfer",
                  f"RSS监控「{monitor['name']}」：《{item['title'][:80]}》已转存到"
                  f"{PROVIDER_LABELS.get(storage['provider'], '')}{storage.get('folder_path') or '默认目录'}")
    monitor["seen"] = sorted(seen)[-2000:]
    state["seen_links"] = sorted(global_seen)[-5000:]
    monitor["initialized"] = True
    monitor["last_check"] = _now()
    monitor["last_error"] = ""
    if first and result["recorded"]:
        add_event(state, "rss", f"RSS监控「{monitor['name']}」首次检查，已记录现有 {result['recorded']} 条（不转存），之后的新条目会自动转存")
    return result


def check_all(state, params, fetcher=None, submitter=None, only_id=""):
    results = []
    for sub in state["subscriptions"]:
        if only_id and sub["id"] != only_id:
            continue
        if not sub.get("enabled") and not only_id:
            continue
        if sub.get("finished") and not only_id:
            continue
        results.append(check_subscription(state, sub, params, fetcher, submitter,
                                          dry_run=not params.get("active", True) and not only_id))
    rss_results = []
    if not only_id:
        state["rss_monitors"] = normalize_rss_monitors(state.get("rss_monitors"))
        for monitor in state["rss_monitors"]:
            if not monitor.get("enabled"):
                continue
            rss_results.append(check_rss_monitor(
                state, monitor, params, fetcher, submitter,
                dry_run=not params.get("active", True)))
    retries = run_retries(state, params, submitter)
    state["last_check"] = _now()
    moved = sum(len(r["transferred"]) for r in results)
    rss_moved = sum(len(r["transferred"]) for r in rss_results)
    state["last_result"] = f"检查 {len(results)} 部，转存 {moved} 集" + (f"；RSS监控转存 {rss_moved} 条" if rss_results else "")
    add_event(state, "check", state["last_result"])
    return {"results": results, "rss_results": rss_results, "retries": retries, "summary": state["last_result"]}


# 繁简常用字互转（轻量表，只覆盖番剧名高频字；转换只用于多生成一路搜索词）
_T2S = dict(zip(
    "強制循環貸還徵收魔導師戰鬥異世界轉生戀愛學園櫻龍劍聖騎士團國王後宮雙絕對無敵"
    "進擊巨靈夢幻島嶼邊境村莊夥伴覺醒復仇進化龐大長年親愛麗絲結緣約會大作戰"
    "實況顯示畫質繁體簡體字幕組譯製發佈網絡雲盤鏈接檔案名稱標題簡介詳情頁籤",
    "强制循环贷还征收魔导师战斗异世界转生恋爱学园樱龙剑圣骑士团国王后宫双绝对无敌"
    "进击巨灵梦幻岛屿边境村庄伙伴觉醒复仇进化庞大长年亲爱丽丝结缘约会大作战"
    "实况显示画质繁体简体字幕组译制发布网络云盘链接档案名称标题简介详情页签"))
_S2T = {}
for _k, _v in _T2S.items():  # 同形字优先映射回自身，避免 制→製 这类误转
    _S2T.setdefault(_v, _k)


def _convert_script(text, table):
    return "".join(table.get(ch, ch) for ch in text)


def _strip_brackets(text):
    """去掉【…】[…]（…）里的内容与标点，留标题主体。"""
    text = re.sub(r"【[^】]*】|\[[^\]]*\]|（[^）]*）|\([^)]*\)|「[^」]*」|『[^』]*』", " ", text)
    text = re.sub(r"[^\w\u4e00-\u9fff]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


_PARTICLES = "的了之是在和与及把被用要会将从到对为以也都就还又再"
_TRIM_SUFFIX = ("要用", "需要", "将会", "将会", "出去", "出来", "起来", "下去", "回来", "过去")
_TRIM_PREFIX = ("关于", "那个", "这个", "我的", "你的")


def _core_segment(seg):
    seg = seg.strip()
    for p in _TRIM_PREFIX:
        if seg.startswith(p) and len(seg) > len(p) + 1:
            seg = seg[len(p):]
    changed = True
    while changed and len(seg) > 2:
        changed = False
        for suf in _TRIM_SUFFIX:
            if seg.endswith(suf) and len(seg) > len(suf):
                # 「借出去」保留方向词根「借出」，其余后缀整段去掉
                seg = seg[:-1] if suf in ("出去", "出来", "起来", "下去", "回来", "过去") else seg[:-len(suf)]
                changed = True
                break
    return seg.strip("的了之 ")


def search_variants(keyword):
    """生成模糊搜索备选词：原词 → 去括号标点 → 核心词组合 → 词段 → 繁简 → 缩短。

    译名差异案例：「借出去的魔力」→ 借出魔力 / 魔力 / 借出，
    能命中蜜柑登记名「用【循环利息】强制收回借出的魔力」。
    """
    keyword = _clean_text(keyword)
    if not keyword:
        return []
    variants = []

    def add(v):
        v = _clean_text(v)
        if v and len(v) >= 2 and v not in variants:
            variants.append(v)

    add(keyword)
    cleaned = _strip_brackets(keyword)
    add(cleaned.replace(" ", ""))
    segments = [s for s in re.split(rf"[{_PARTICLES}\s]+", cleaned) if len(s) >= 2]
    cores = [_core_segment(s) for s in segments]
    cores = [c for c in cores if len(c) >= 2]
    if len(cores) >= 2:
        add(cores[0] + cores[-1])          # 首尾核心词组合，如 借出+魔力
        add("".join(cores))                # 去虚词全拼
    for seg in sorted(cores, key=len, reverse=True):
        add(seg)                           # 最长词段优先，如 魔力/强制征收
    for seg in cores:
        add(seg)
    for base in list(variants[:3]):
        add(_convert_script(base, _T2S))
        add(_convert_script(base, _S2T))
    plain = cleaned.replace(" ", "")
    if len(plain) > 6:
        add(plain[:4])
        add(plain[-4:])
    return variants


def _relevance(keyword, title):
    """关键词与候选标题的相关度：归一化后二元组重合率 + 子串加成。"""
    kw, ti = normalize_title(keyword), normalize_title(title)
    if not kw or not ti:
        return 0.0
    if kw in ti or ti in kw:
        return 1.0
    grams = {kw[i:i + 2] for i in range(len(kw) - 1)} or {kw}
    hit = sum(1 for g in grams if g in ti)
    return hit / len(grams)


def extract_show_name(title, fallback=""):
    """从发布标题提取番名：先剥字幕组前缀，再切集数/别名后缀。

    旧实现直接在第一个【/[处截断，「[组] 用【循环利息】…」会截成空名。
    """
    text = _clean_text(title)
    text = re.sub(r"^\s*[\[【][^\]】]*[\]】]\s*", "", text)      # 字幕组前缀
    text = re.split(r"\s+/\s+", text)[0]                          # 英文别名
    text = re.split(r"\s[-–—]\s*\d{1,4}\b", text)[0]             # - 07 集号
    text = re.sub(r"[\[【]\s*\d{1,4}\s*[\]】].*$", "", text)      # [07] 集号
    text = re.sub(r"[\[【(（][^\]】)）]*(?:1080|720|2160|4K|WebRip|HEVC|AAC|简|繁|字幕)[^\]】)）]*[\]】)）].*$",
                  "", text, flags=re.I)
    text = text.strip(" -–—·")
    return text or fallback


def search_anime(keyword, params, fetcher=None, max_requests=4):
    """搜番剧（蜜柑公开搜索 RSS），原词无果自动多路模糊重试。

    返回候选列表（按相关度排序）；串行请求、单请求超时 5 秒、最多 4 路，
    总时长压在页面动作 15 秒上限内。某一命中相关度够高就提前停。
    """
    return search_anime_detail(keyword, params, fetcher, max_requests)["results"]


def search_anime_detail(keyword, params, fetcher=None, max_requests=4):
    keyword = _clean_text(keyword)
    if not keyword:
        return {"results": [], "suggestions": [], "tried": []}
    fetcher = fetcher or (lambda url: http_get(url, proxy=str(params.get("proxy") or ""), timeout=5))
    variants = search_variants(keyword)
    found, tried = {}, []
    for variant in variants[:max_requests]:
        tried.append(variant)
        url = MIKAN_TEMPLATE.format(keyword=urllib.parse.quote(variant))
        try:
            items = parse_feed(fetcher(url))
        except Exception:
            continue
        for item in items:
            season, ep = parse_episode(item["title"])
            name = extract_show_name(item["title"], variant)
            key = normalize_title(name)
            if not key:
                continue
            # 只按原词算相关度（宽词如「魔力」命中不虚高），变体命中给小加成
            score = _relevance(keyword, name) + (0.05 if normalize_title(variant) in normalize_title(name) else 0)
            row = found.get(key)
            if row is None:
                row = found[key] = {
                    "title": name, "season": season or 1, "latest_ep": 0,
                    # 订阅源用登记名搜，保证后续检查只收这部番；
                    # 关键词同理，避免「魔力」这类宽词误收别的番。
                    "feed_url": MIKAN_TEMPLATE.format(keyword=urllib.parse.quote(name)),
                    "keyword": name, "samples": [], "score": score,
                }
            row["score"] = max(row["score"], score)
            row["latest_ep"] = max(row["latest_ep"], ep or 0)
            if len(row["samples"]) < 3 and item["title"][:120] not in row["samples"]:
                row["samples"].append(item["title"][:120])
        if found and max(r["score"] for r in found.values()) >= 0.5:
            break
    results = sorted(found.values(),
                     key=lambda r: (-r["score"], -r["latest_ep"], r["title"]))[:20]
    best = results[0]["score"] if results else 0
    suggestions = [v for v in variants if v not in tried][:6] if best < 0.5 else []
    return {"results": results, "suggestions": suggestions, "tried": tried}


# ---------------------------------------------------------------- 入口与页面动作

def dashboard(state, params):
    subs = [sub_view(state, s, params) for s in state["subscriptions"]]
    return {
        "version": VERSION,
        "subscriptions": subs,
        "global_storage": state.get("global_storage") or {},
        "sites": sites_view(state),
        "rss_monitors": [{k: v for k, v in m.items() if k != "seen"}
                         for m in normalize_rss_monitors(state.get("rss_monitors"))],
        "providers": [{"id": p, "label": PROVIDER_LABELS[p]} for p in PROVIDERS],
        "timeline": state.get("timeline", [])[:50],
        "pending_jobs": [j for j in state.get("jobs", []) if j["status"] == "pending"],
        "last_check": state.get("last_check", 0),
        "last_result": state.get("last_result", ""),
        "stats": {
            "total": len(subs),
            "active": sum(1 for s in subs if s["enabled"] and not s["finished"]),
            "gaps": sum(len(s["progress"]["gaps"]) for s in subs),
            "finished": sum(1 for s in subs if s["finished"]),
        },
    }


def _find_sub(state, sub_id):
    for sub in state["subscriptions"]:
        if sub["id"] == sub_id:
            return sub
    raise ValueError("没找到这部番，可能已被删除")


def handle_page_action(action, payload, context):
    params = context.get("params") or {}
    payload = payload or {}
    state = load_state(context)
    if action == "dashboard":
        return dashboard(state, params)
    if action == "add_sub":
        sub = new_subscription(payload)
        if not sub["title"]:
            raise ValueError("请填写番剧名")
        if any(normalize_title(s["title"]) == normalize_title(sub["title"])
               and s["season"] == sub["season"] for s in state["subscriptions"]):
            raise ValueError("这部番已经在订阅了")
        state["subscriptions"].append(sub)
        add_event(state, "add", f"已订阅《{sub['title']}》", sub["id"])
        save_state(state, context)
        return dashboard(state, params)
    if action == "edit_sub":
        sub = _find_sub(state, payload.get("id"))
        merged = {**sub, **{k: v for k, v in payload.items() if k != "id"}}
        updated = new_subscription(merged)
        updated["id"] = sub["id"]
        updated["created_at"] = sub["created_at"]
        state["subscriptions"][state["subscriptions"].index(sub)] = updated
        add_event(state, "edit", f"已更新《{updated['title']}》的设置/存放目录", sub["id"])
        save_state(state, context)
        return dashboard(state, params)
    if action == "delete_sub":
        sub = _find_sub(state, payload.get("id"))
        state["subscriptions"].remove(sub)
        state["jobs"] = [j for j in state["jobs"] if j["sub_id"] != sub["id"]]
        add_event(state, "delete", f"已取消订阅《{sub['title']}》（网盘文件不动）")
        save_state(state, context)
        return dashboard(state, params)
    if action == "toggle_sub":
        sub = _find_sub(state, payload.get("id"))
        sub["enabled"] = not sub.get("enabled")
        if sub["enabled"]:
            sub["finished"] = False
        save_state(state, context)
        return dashboard(state, params)
    if action == "search_anime":
        return search_anime_detail(payload.get("keyword", ""), params)
    if action == "check_now":
        result = check_all(state, params)
        save_state(state, context)
        return {**dashboard(state, params), "check": result}
    if action == "check_one":
        result = check_all(state, params, only_id=str(payload.get("id") or ""))
        save_state(state, context)
        return {**dashboard(state, params), "check": result}
    if action == "timeline":
        return {"timeline": state.get("timeline", [])[:100]}
    if action == "storage_providers":
        return {"providers": storage_providers(params),
                "global_storage": state.get("global_storage") or {}}
    if action == "storage_browse":
        return storage_browse(params, str(payload.get("provider") or "115"),
                              str(payload.get("folder_id") or "0"))
    if action == "storage_set_global":
        provider = payload.get("provider")
        state["global_storage"] = {
            "provider": provider if provider in PROVIDERS else "115",
            "folder_id": str(payload.get("folder_id") or ""),
            "folder_path": _clean_text(payload.get("folder_path"), 500),
        }
        add_event(state, "storage",
                  f"全局存放目录改为{PROVIDER_LABELS[state['global_storage']['provider']]}"
                  f" {state['global_storage']['folder_path'] or '默认目录'}")
        save_state(state, context)
        return dashboard(state, params)
    if action == "storage_verify":
        sub = _find_sub(state, payload.get("id")) if payload.get("id") else None
        storage = resolve_storage(state, sub, params) if sub else state.get("global_storage") or {}
        return storage_verify(params, storage)
    if action == "retry_failed":
        result = run_retries(state, params, force=True)
        save_state(state, context)
        return {**dashboard(state, params), "retries": result}
    if action == "site_add":
        site = new_site(payload)
        if any(normalize_title(x["name"]) == normalize_title(site["name"])
               for x in sites_view(state)):
            raise ValueError("已经有同名的资源站了")
        state["sites"] = normalize_sites(state.get("sites")) + [site]
        add_event(state, "site", f"已添加资源站「{site['name']}」")
        save_state(state, context)
        return dashboard(state, params)
    if action == "site_edit":
        site_id = str(payload.get("id") or "")
        if site_id == MIKAN_SITE_ID:
            raise ValueError("蜜柑计划是内置资源站，只能启用/停用")
        sites = normalize_sites(state.get("sites"))
        target = next((x for x in sites if x["id"] == site_id), None)
        if not target:
            raise ValueError("没找到这个资源站，可能已被删除")
        updated = new_site(payload)
        updated["id"] = site_id
        updated["enabled"] = target["enabled"]
        sites[sites.index(target)] = updated
        state["sites"] = sites
        add_event(state, "site", f"已更新资源站「{updated['name']}」")
        save_state(state, context)
        return dashboard(state, params)
    if action == "site_delete":
        site_id = str(payload.get("id") or "")
        if site_id == MIKAN_SITE_ID:
            raise ValueError("蜜柑计划是内置资源站，不能删除，可以停用")
        sites = normalize_sites(state.get("sites"))
        target = next((x for x in sites if x["id"] == site_id), None)
        if not target:
            raise ValueError("没找到这个资源站，可能已被删除")
        state["sites"] = [x for x in sites if x["id"] != site_id]
        add_event(state, "site", f"已删除资源站「{target['name']}」")
        save_state(state, context)
        return dashboard(state, params)
    if action == "site_toggle":
        site_id = str(payload.get("id") or "")
        if site_id == MIKAN_SITE_ID:
            state["mikan_enabled"] = not bool(state.get("mikan_enabled", True))
            add_event(state, "site", f"蜜柑计划已{'启用' if state['mikan_enabled'] else '停用'}")
        else:
            sites = normalize_sites(state.get("sites"))
            target = next((x for x in sites if x["id"] == site_id), None)
            if not target:
                raise ValueError("没找到这个资源站，可能已被删除")
            target["enabled"] = not target["enabled"]
            state["sites"] = sites
            add_event(state, "site", f"资源站「{target['name']}」已{'启用' if target['enabled'] else '停用'}")
        save_state(state, context)
        return dashboard(state, params)
    if action == "site_import":
        existing = [x["template"] for x in sites_view(state)]
        new_sites, skipped = parse_site_lines(payload.get("text", ""), existing)
        if not new_sites and not skipped:
            raise ValueError("请粘贴资源站，一行一个")
        state["sites"] = normalize_sites(state.get("sites")) + new_sites
        add_event(state, "site", f"批量导入资源站 {len(new_sites)} 个，跳过 {skipped} 个（重复或格式不对）")
        save_state(state, context)
        return {**dashboard(state, params),
                "import_result": {"added": len(new_sites), "skipped": skipped}}
    if action == "rss_add":
        monitor = new_rss_monitor(payload)
        if any(m["url"] == monitor["url"] for m in normalize_rss_monitors(state.get("rss_monitors"))):
            raise ValueError("已经有相同地址的 RSS 监控了")
        state["rss_monitors"] = normalize_rss_monitors(state.get("rss_monitors")) + [monitor]
        add_event(state, "rss", f"已添加 RSS监控「{monitor['name']}」")
        save_state(state, context)
        return dashboard(state, params)
    if action == "rss_edit":
        monitors = normalize_rss_monitors(state.get("rss_monitors"))
        target = next((m for m in monitors if m["id"] == str(payload.get("id") or "")), None)
        if not target:
            raise ValueError("没找到这条 RSS 监控，可能已被删除")
        updated = new_rss_monitor(payload)
        updated["id"] = target["id"]
        updated["seen"] = target["seen"]
        updated["initialized"] = target["initialized"]
        updated["enabled"] = target["enabled"]
        updated["created_at"] = target["created_at"]
        monitors[monitors.index(target)] = updated
        state["rss_monitors"] = monitors
        add_event(state, "rss", f"已更新 RSS监控「{updated['name']}」")
        save_state(state, context)
        return dashboard(state, params)
    if action == "rss_delete":
        monitors = normalize_rss_monitors(state.get("rss_monitors"))
        target = next((m for m in monitors if m["id"] == str(payload.get("id") or "")), None)
        if not target:
            raise ValueError("没找到这条 RSS 监控，可能已被删除")
        state["rss_monitors"] = [m for m in monitors if m["id"] != target["id"]]
        state["jobs"] = [j for j in state["jobs"] if j.get("rss_id") != target["id"]]
        add_event(state, "rss", f"已删除 RSS监控「{target['name']}」（网盘文件不动）")
        save_state(state, context)
        return dashboard(state, params)
    if action == "rss_toggle":
        monitors = normalize_rss_monitors(state.get("rss_monitors"))
        target = next((m for m in monitors if m["id"] == str(payload.get("id") or "")), None)
        if not target:
            raise ValueError("没找到这条 RSS 监控，可能已被删除")
        target["enabled"] = not target["enabled"]
        state["rss_monitors"] = monitors
        save_state(state, context)
        return dashboard(state, params)
    if action == "rss_import":
        existing = [m["url"] for m in normalize_rss_monitors(state.get("rss_monitors"))]
        parsed, skipped = parse_site_lines(payload.get("text", ""), existing)
        if not parsed and not skipped:
            raise ValueError("请粘贴 RSS 地址，一行一个")
        monitors = normalize_rss_monitors(state.get("rss_monitors"))
        for site in parsed:
            monitors.append(new_rss_monitor({"name": site["name"], "url": site["template"]}))
        state["rss_monitors"] = monitors
        add_event(state, "rss", f"批量导入 RSS监控 {len(parsed)} 条，跳过 {skipped} 条（重复或格式不对）")
        save_state(state, context)
        return {**dashboard(state, params),
                "import_result": {"added": len(parsed), "skipped": skipped}}
    if action == "settings_view":
        safe = {k: v for k, v in params.items() if k != "token"}
        safe["token_set"] = bool(str(params.get("token") or "").strip())
        return {"settings": safe, "global_storage": state.get("global_storage") or {}}
    raise ValueError(f"未知动作：{action}")


def run(params, context):
    """心跳/手动运行：到间隔才真检查，避免每 5 分钟打资源站。"""
    state = load_state(context)
    interval = int(str(params.get("interval") or "6")) * 3600
    manual = bool(params.get("manual"))
    if not manual and _now() - int(state.get("last_check") or 0) < interval:
        return {"skipped": True, "last_result": state.get("last_result", "")}
    result = check_all(state, params)
    save_state(state, context)
    print(result["summary"])
    return result


def search_resources(query, params, context):
    """影视探索里也能搜到订阅的番剧资源（只读检索，不转存）。"""
    keyword = _clean_text((query or {}).get("keyword") or (query or {}).get("title") or "")
    state = load_state(context)
    items = []
    for sub in state["subscriptions"]:
        if keyword and not title_matches(sub, keyword) and normalize_title(keyword) not in normalize_title(sub["title"]):
            continue
        found, _errors = fetch_items(sub, params, sites=sites_view(state))
        for item in found[:20]:
            for link in item["links"][:1]:
                kind = link_kind(link)
                if kind in ("magnet", "ed2k"):
                    target = resolve_storage(state, sub, params)["provider"]
                    if kind == "ed2k" and target == "123":
                        continue
                    items.append({"title": item["title"][:500], "link_type": "offline",
                                  "link": link, "provider": "offline",
                                  "target_provider": target,
                                  "resource_type": kind})
                elif kind.startswith("share"):
                    items.append({"title": item["title"][:500], "url": link, "share_url": link})
    return {"items": items[:100]}
