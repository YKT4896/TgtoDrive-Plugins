# -*- coding: utf-8 -*-
"""自动追番 0.4.19 —— TgtoDrive 插件。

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

VERSION = "0.4.19"
PLUGIN_ID = "mikan-rss"
STATE_FILE = "zhuifan_state.json"
PROVIDERS = ("115", "guangya", "123")
PROVIDER_LABELS = {"115": "115", "guangya": "光鸭", "123": "123"}
FINISH_BUFFER_HOURS = 24
MAX_TIMELINE = 300
MAX_RETRIES = 5
MIKAN_SITE_ID = "mikan"
MIKAN_TEMPLATE = "https://mikanani.me/RSS/Search?searchstr={keyword}"
BUILTIN_SITES = (
    {"id": MIKAN_SITE_ID, "name": "蜜柑计划", "template": MIKAN_TEMPLATE},
    {"id": "dmhy", "name": "动漫花园", "template": "https://share.dmhy.org/topics/rss/rss.xml?keyword={keyword}"},
    {"id": "acgnx", "name": "ACG.RIP 镜像站", "template": "https://share.acgnx.se/rss.xml?keyword={keyword}"},
    {"id": "nyaa", "name": "Nyaa", "template": "https://nyaa.si/?page=rss&q={keyword}"},
    {"id": "acgrip", "name": "ACG.RIP", "template": "https://acg.rip/.xml?term={keyword}"},
)
BUILTIN_SITE_IDS = {x["id"] for x in BUILTIN_SITES}
# 海报只用 TTD 页面放行的域名（与老版插件一致：蜜柑 + Bangumi 封面）。
# 资源站自己的图床不在放行名单里，显示会裂图，一律换 Bangumi 封面兜底。
POSTER_HOSTS = ("mikanani.me", "mikanime.tv", "lain.bgm.tv")


def poster_allowed(url):
    host = urllib.parse.urlparse(str(url or "")).netloc.lower()
    return any(host == h or host.endswith("." + h) for h in POSTER_HOSTS)


def normalize_poster_url(url):
    """海报地址入库前统一：放行域名转 https 并校验路径，其余返回空。

    Bangumi 旧接口返回 http://lain.bgm.tv/...，TTD 页面只放行 https，
    原样存会裂图。相对路径由调用方先拼域名。
    """
    text = str(url or "").strip()
    if not text:
        return ""
    parsed = urllib.parse.urlparse(text)
    host = parsed.netloc.lower()
    if parsed.scheme not in ("http", "https"):
        return ""
    if not any(host == h or host.endswith("." + h) for h in POSTER_HOSTS):
        return ""
    path = parsed.path or ""
    if len(path) < 5 or not re.search(r"\.(?:jpe?g|png|webp)$", path, re.I):
        return ""
    return urllib.parse.urlunparse(("https", host, path, "", parsed.query, ""))


def mikan_id_from_url(url):
    """从蜜柑链接认番剧编号：/Home/Bangumi/4060、bangumiId=4060 等。"""
    text = str(url or "")
    m = re.search(r"(?:bangumiId=|/Home/Bangumi/|/api/v1/bangumi/|\"bangumiId\"\s*:\s*)(\d{1,8})", text)
    return int(m.group(1)) if m else 0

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
    if text.startswith(("http://", "https://")) and ".torrent" in text:
        return "torrent"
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
        "builtin_sites_enabled": {},
        "rss_monitors": [],
        "global_storage": {"provider": "115", "folder_id": "", "folder_path": ""},
        "poster_cache": {},
        "transfer_ledger": {},
        "inventory_cache": {},
        "global_pick": {},
        "seen_links": [],
        "jobs": [],
        "timeline": [],
        "last_check": 0,
        "last_result": "",
        "cooldown_until": 0,
        "source_cooldowns": {},
        "cooldown_source": "",
        "pending_fill": 0,
        "check_task": None,
        "check_queue": [],
        "transfer_queue": [],
        "transfer_window": {},
        "search_cache": {},
        "poster_neg_purge_0415": True,
        "pace_reset_0418": True,
        "gap_ledger_0419": True,
        "transfer_pace": {},
        "last_transfer_sub": "",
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
        if not isinstance(state.get("builtin_sites_enabled"), dict):
            state["builtin_sites_enabled"] = {}
        if "mikan" not in state["builtin_sites_enabled"]:
            state["builtin_sites_enabled"]["mikan"] = state["mikan_enabled"]
        state["rss_monitors"] = normalize_rss_monitors(state.get("rss_monitors"))
        if not isinstance(state.get("poster_cache"), dict):
            state["poster_cache"] = {}
        if not isinstance(state.get("transfer_ledger"), dict):
            state["transfer_ledger"] = {}
        if not isinstance(state.get("inventory_cache"), dict):
            state["inventory_cache"] = {}
        _ic = state["inventory_cache"]
        if isinstance(_ic.get("works"), list):
            _ic["works"] = [w for w in (_slim_work(r) for r in _ic["works"]) if w][:3000]
        _ic.pop("items", None)
        if not isinstance(state.get("source_cooldowns"), dict):
            state["source_cooldowns"] = {}
        # 旧版本订阅字段补齐默认值（缺字段曾可能让检查/页面直接报错），
        # 旧英文技术错误残留统一换大白话，不再留在卡片上。
        subs = []
        for item in state["subscriptions"]:
            if not isinstance(item, dict) or not _clean_text(item.get("title")):
                continue
            try:
                sub = new_subscription(item)
            except (TypeError, ValueError):
                continue
            if sub["last_error"]:
                sub["last_error"] = friendly_error(sub["last_error"])
            subs.append(sub)
        state["subscriptions"] = subs
        for monitor in state["rss_monitors"]:
            if monitor.get("last_error"):
                monitor["last_error"] = friendly_error(monitor["last_error"])
        # 防膨胀：海报缓存/账本/任务只留最近的
        cache = state["poster_cache"]
        if len(cache) > 500:
            for k in sorted(cache, key=lambda k: (cache[k] or {}).get("ts") or 0)[:len(cache) - 500]:
                del cache[k]
        ledger = state["transfer_ledger"]
        if len(ledger) > 5000:
            for k in sorted(ledger, key=lambda k: (ledger[k] or {}).get("ts") or 0)[:len(ledger) - 5000]:
                del ledger[k]
        if isinstance(state.get("jobs"), list):
            state["jobs"] = [j for j in state["jobs"]
                             if isinstance(j, dict) and j.get("status") == "pending"][-200:]
        else:
            state["jobs"] = []
        if not isinstance(state.get("check_task"), dict):
            state["check_task"] = None
        # 0.4.13 流水线：查找队列与转存队列分开持久化，重启续跑不丢
        if not isinstance(state.get("check_queue"), list):
            state["check_queue"] = []
        state["check_queue"] = [x for x in state["check_queue"] if isinstance(x, str)][:200]
        if not isinstance(state.get("transfer_queue"), list):
            state["transfer_queue"] = []
        state["transfer_queue"] = [x for x in state["transfer_queue"]
                                   if isinstance(x, dict) and x.get("link")][:1000]
        if not isinstance(state.get("transfer_window"), dict):
            state["transfer_window"] = {}
        if not isinstance(state.get("search_cache"), dict):
            state["search_cache"] = {}
        if not isinstance(state.get("transfer_pace"), dict):
            state["transfer_pace"] = {}
        # 0.4.18：快档实机触发 115 限流 770004（约1分钟连交近20集）。
        # 升级一次性把默认快档切回安全档；之后用户自己再选快档不干预。
        if not raw.get("pace_reset_0418"):
            gp = state.get("global_pick") if isinstance(state.get("global_pick"), dict) else {}
            if gp.get("fill_speed") == "fast":
                gp["fill_speed"] = "normal"
                state["global_pick"] = gp
            state["pace_reset_0418"] = True
        # 0.4.19：旧账没有每集时间戳，升级时统一补上，2 小时宽限从升级起算，
        # 不一升级就把转存中的集全撤成缺集。
        if not raw.get("gap_ledger_0419"):
            for sub in state["subscriptions"]:
                ledger = dict(sub.get("ep_ledger") or {})
                for ep in sub.get("owned_eps") or []:
                    ledger.setdefault(str(ep), _now())
                sub["ep_ledger"] = ledger
                if sub.get("owned_eps"):
                    sub["progress_top"] = max(int(sub.get("progress_top") or 0),
                                              max(sub["owned_eps"]))
            state["gap_ledger_0419"] = True
        # 0.4.15：0.4.14 补图 2 秒封顶超时会把「没海报」写进 6 小时
        # 负缓存、搜索缓存也存了无海报结果，海报被毒化一直不回来。
        # 升级后一次性清掉负缓存与搜索缓存（正缓存保留），重新补图。
        if not raw.get("poster_neg_purge_0415"):
            state["poster_cache"] = {k: v for k, v in state["poster_cache"].items()
                                     if isinstance(v, dict) and v.get("poster")}
            state["search_cache"] = {}
            for sub in state["subscriptions"]:
                if not normalize_poster_url(sub.get("poster")):
                    sub["poster_tried_at"] = 0
            state["poster_neg_purge_0415"] = True
        if len(state["search_cache"]) > 50:
            for k in sorted(state["search_cache"],
                            key=lambda k: (state["search_cache"][k] or {}).get("ts") or 0)[:-50]:
                del state["search_cache"][k]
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
            "mikan_id": item.get("mikan_id") or item.get("bangumi_id") or 0,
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
    # 唯一临时名：页面动作与心跳并发写时不互相踩坏文件
    tmp = path.with_name(f".{STATE_FILE}.{os.getpid()}.{os.urandom(3).hex()}.tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def add_event(state, kind, text, sub_id="", detail=""):
    entry = {"ts": _now(), "kind": kind, "text": _clean_text(text, 300), "sub_id": sub_id}
    if detail:
        entry["detail"] = _clean_text(detail, 800)
    state["timeline"].insert(0, entry)
    del state["timeline"][MAX_TIMELINE:]


# ---------------------------------------------------------------- 资源站

def normalize_sites(raw):
    sites = []
    for item in raw or []:
        if not isinstance(item, dict):
            continue
        template = _clean_text(item.get("template") or item.get("url") or "", 1000)
        if not template:
            continue
        name = _clean_text(item.get("name"), 60) or urllib.parse.urlparse(template).netloc or "资源站"
        sites.append({
            "id": str(item.get("id") or _uid("site")),
            "name": name,
            "template": template,
            "enabled": bool(item.get("enabled", True)),
            "builtin": False,
            "search_pattern": _clean_text(item.get("search_pattern"), 1000),
            "last_status": _clean_text(item.get("last_status"), 20),
            "last_error": _clean_text(item.get("last_error"), 200),
            "last_check": int(item.get("last_check") or 0),
        })
    return sites


def sites_view(state):
    """内置常用番剧资源站 + 用户自定义资源站（内置可停用、不可删）。"""
    toggles = state.get("builtin_sites_enabled") if isinstance(state.get("builtin_sites_enabled"), dict) else {}
    builtins = []
    for site in BUILTIN_SITES:
        enabled = toggles.get(site["id"], state.get("mikan_enabled", True) if site["id"] == MIKAN_SITE_ID else True)
        builtins.append({**site, "enabled": bool(enabled), "builtin": True,
                         "search_pattern": "", "last_status": "", "last_error": "", "last_check": 0})
    return builtins + normalize_sites(state.get("sites"))


def enabled_sites(state):
    """检查/搜索真正要查的站；用户重复添加的内置站域名不重复查。"""
    result, builtin_hosts = [], set()
    for site in sites_view(state):
        if not site.get("enabled", True):
            continue
        host = urllib.parse.urlparse(site.get("template") or "").netloc.lower()
        if site.get("builtin"):
            builtin_hosts.add(host)
            result.append(site)
        elif host not in builtin_hosts:
            result.append(site)
    return result


def new_site(data):
    # 只填网址就够了，显示名称自动用域名生成（旧数据带名称的保留）
    template = _clean_text((data or {}).get("template") or (data or {}).get("url"), 1000)
    if not template.lower().startswith(("http://", "https://")):
        raise ValueError("请填写资源站网址，要以 http:// 或 https:// 开头")
    name = _clean_text((data or {}).get("name"), 60) or urllib.parse.urlparse(template).netloc or "资源站"
    return {"id": _uid("site"), "name": name, "template": template,
            "enabled": bool((data or {}).get("enabled", True)), "builtin": False,
            "search_pattern": _clean_text((data or {}).get("search_pattern"), 1000)}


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
        url = _clean_text(item.get("url"), 1000)
        if not url:
            continue
        name = _clean_text(item.get("name"), 60) or urllib.parse.urlparse(url).netloc or "RSS 监控"
        storage = item.get("storage") if isinstance(item.get("storage"), dict) else {}
        monitors.append({
            "id": str(item.get("id") or _uid("rss")),
            "name": name, "url": url,
            "keywords": _clean_text(item.get("keywords"), 300),
            "exclude_keywords": _clean_text(item.get("exclude_keywords"), 300),
            "last_status": _clean_text(item.get("last_status"), 20),
            "last_count": int(item.get("last_count") or 0),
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
        raise ValueError("请填写网址，要以 http:// 或 https:// 开头")
    if not name:
        name = urllib.parse.urlparse(url).netloc or "RSS 监控"
    monitor = normalize_rss_monitors([{**(data or {}), "name": name, "url": url}])[0]
    monitor["id"] = _uid("rss")
    monitor["seen"] = []
    monitor["initialized"] = False
    return monitor


def rss_keyword_match(monitor, title):
    """规则：必须包含任一关键词（留空不限），且不含任一排除词。"""
    low = str(title or "").lower()
    for w in re.split(r"[,，]", monitor.get("exclude_keywords") or ""):
        if w.strip() and w.strip().lower() in low:
            return False
    words = [w.strip().lower() for w in re.split(r"[,，]", monitor.get("keywords") or "") if w.strip()]
    return not words or any(w in low for w in words)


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
        "poster": normalize_poster_url(data.get("poster")),
        "poster_tried_at": int(data.get("poster_tried_at") or 0),
        "mikan_id": int(data.get("mikan_id") or 0) if str(data.get("mikan_id") or "").isdigit() else 0,
        "poster_source": _clean_text(data.get("poster_source"), 20),
        "poster_fix_count": int(data.get("poster_fix_count") or 0),
        "poster_fix_at": int(data.get("poster_fix_at") or 0),
        "pick": data.get("pick") if isinstance(data.get("pick"), dict) else {},
        "source": data.get("source") if data.get("source") in ("rss", "site") else "rss",
        "feed_url": ([_clean_text(f, 1000) for f in (data.get("feeds") or []) if _clean_text(f, 1000)]
                     or [_clean_text(data.get("feed_url"), 1000)])[0],
        "feeds": list(dict.fromkeys(
            [_clean_text(f, 1000) for f in (data.get("feeds") or []) if _clean_text(f, 1000)]
            or ([_clean_text(data.get("feed_url"), 1000)] if _clean_text(data.get("feed_url"), 1000) else [])))[:20],
        "keyword": _clean_text(data.get("keyword")) or title,
        "enabled": bool(data.get("enabled", True)),
        "finished": bool(data.get("finished", False)),
        # owned_eps 语义修正（0.4.6）：这是「已提交转存」记录，不是库里实有；
        # 库里实有以 inventory_eps 为准（老版库存先行），两者差 = 转存中待整理。
        "owned_eps": sorted({int(e) for e in (data.get("owned_eps") or []) if str(e).isdigit() and int(e) > 0}),
        # 0.4.19 缺集账本：每集提交时间（等待落地宽限）、进度终点、起点下限。
        "ep_ledger": {str(k): int(v) for k, v in (data.get("ep_ledger") or {}).items()
                      if str(k).isdigit() and int(k) > 0 and str(v).isdigit()}
                     if isinstance(data.get("ep_ledger"), dict) else {},
        "progress_top": max(0, int(data.get("progress_top") or 0)),
        "gap_floor": max(0, int(data.get("gap_floor") or 0)),
        "inventory_eps": sorted({int(e) for e in (data.get("inventory_eps") or []) if str(e).isdigit() and int(e) > 0}),
        "inventory_missing": sorted({int(e) for e in (data.get("inventory_missing") or []) if str(e).isdigit() and int(e) > 0}),
        "inventory_known": bool(data.get("inventory_known", False)),
        "inventory_at": int(data.get("inventory_at") or 0),
        "inventory_title": _clean_text(data.get("inventory_title"), 200),
        "inventory_key": _clean_text(data.get("inventory_key"), 200),
        "inventory_reason": _clean_text(data.get("inventory_reason"), 200),
        "owned_specs": {str(k): v for k, v in (data.get("owned_specs") or {}).items() if isinstance(v, dict)} if isinstance(data.get("owned_specs"), dict) else {},
        "next_ep_date": _clean_text(data.get("next_ep_date"), 32),
        "year": _clean_text(data.get("year"), 8),
        "archived": bool(data.get("archived", False)),
        "ep_offset": max(-2000, min(2000, int(data.get("ep_offset") or 0))),
        "season_offset": max(-20, min(20, int(data.get("season_offset") or 0))),
        "must_include": _clean_text(data.get("must_include"), 300),
        "exclude_words": _clean_text(data.get("exclude_words"), 300),
        "air_weekday": int(data.get("air_weekday") or 0) if str(data.get("air_weekday") or "").isdigit() else 0,
        "last_episode_at": int(data.get("last_episode_at") or 0),
        "storage": {
            "provider": provider,
            "folder_id": str(storage.get("folder_id") or ""),
            "folder_path": _clean_text(storage.get("folder_path"), 500),
        },
        "created_at": int(data.get("created_at") or _now()),
        "last_check": int(data.get("last_check") or 0),
        "last_error": _clean_text(data.get("last_error"), 300),
        "last_check_summary": _clean_text(data.get("last_check_summary"), 500),
        "check_progress": _clean_text(data.get("check_progress"), 200),
        "search_state": _clean_text(data.get("search_state"), 200),
        "transfer_done": max(0, int(data.get("transfer_done") or 0)),
        "transfer_total": max(0, int(data.get("transfer_total") or 0)),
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


def ep_ranges(eps):
    """集号区间压缩：[53..72] -> E53–E72；[1,3,4,5] -> E1、E3–E5。一眼看清缺几集。"""
    eps = sorted({int(e) for e in eps or [] if int(e) > 0})
    if not eps:
        return ""
    parts, start, prev = [], eps[0], eps[0]
    for e in eps[1:]:
        if e == prev + 1:
            prev = e; continue
        parts.append(f"E{start}" if start == prev else f"E{start}–E{prev}")
        start = prev = e
    parts.append(f"E{start}" if start == prev else f"E{start}–E{prev}")
    return "、".join(parts)


LANDING_GRACE_SECONDS = 2 * 3600  # 转存后等待落地宽限（0.4.19）


def _ep_ts(sub, ep):
    try:
        return int((sub.get("ep_ledger") or {}).get(str(ep)) or 0)
    except (TypeError, ValueError):
        return 0


def _revoked_eps(sub, now=None):
    """账本里提交了却没落地的假记账（0.4.19，按中间空洞思路自写）。

    库存确认成功且非空才判；扫描不完整/库存未知绝不撤账。
    只撤低于库存最新集的：高于最新集的可能还在整理，保留。
    超过 2 小时宽限仍没落地才撤；同批（记账时间差≤120秒）其他集
    全部落地、唯独这集缺的，不等宽限立即认定。无时间戳的旧账
    按超宽限处理（升级时已一次性给旧账补时间戳，见状态迁移）。
    """
    if not sub.get("inventory_known"):
        return set()
    inventory = set(sub.get("inventory_eps") or [])
    submitted = set(sub.get("owned_eps") or [])
    if not inventory or not submitted:
        return set()
    now = now or _now()
    top_inv = max(inventory)
    out = set()
    for ep in submitted - inventory:
        if ep >= top_inv:
            continue
        ts = _ep_ts(sub, ep)
        if not ts or now - ts > LANDING_GRACE_SECONDS:
            out.add(ep)
            continue
        batch = {e for e in submitted if _ep_ts(sub, e)
                 and abs(_ep_ts(sub, e) - ts) <= 120}
        landed = batch & inventory
        if len(landed) >= 2 and batch - inventory == {ep}:
            out.add(ep)  # 同批实证：同批全落地唯独它缺
    return out


def mark_submitted(sub, eps, now=None):
    """记账：提交成功的集进账本带时间戳，推进进度终点。

    首次记账不是从第 1 集起、且库存没明确说下面缺集时，
    起点以下默认存量已有（gap_floor），不误判缺口重复转。
    """
    eps = sorted({int(e) for e in eps or [] if int(e) > 0})
    if not eps:
        return
    now = now or _now()
    owned = set(sub.get("owned_eps") or [])
    if not owned and not (sub.get("inventory_eps") or []) and eps[0] > 1:
        explicit_below = [e for e in (sub.get("inventory_missing") or [])
                          if int(e) < eps[0]]
        if not explicit_below and not int(sub.get("gap_floor") or 0):
            sub["gap_floor"] = eps[0] - 1
    ledger = dict(sub.get("ep_ledger") or {})
    for ep in eps:
        if ep not in owned:
            ledger[str(ep)] = now
    sub["ep_ledger"] = ledger
    sub["owned_eps"] = sorted(owned | set(eps))
    sub["progress_top"] = max(int(sub.get("progress_top") or 0), eps[-1])


def reconcile_ledger(sub, now=None):
    """库存核对成功后销账：假记账撤掉挂回缺口，返回撤销的集。"""
    revoked = _revoked_eps(sub, now)
    if revoked:
        sub["owned_eps"] = sorted(set(sub.get("owned_eps") or []) - revoked)
        ledger = dict(sub.get("ep_ledger") or {})
        for ep in revoked:
            ledger.pop(str(ep), None)
        sub["ep_ledger"] = ledger
    return sorted(revoked)


def progress_of(sub, state=None, now=None):
    """缺集判定（0.4.19，用户定版按追更订阅思路，代码自写）：

    上限 top = max(进度终点, 账本最大集, 库存最大集)；
    缺集只算 (起点下限, top] 区间内的中间空洞，超过 top 的尾段
    算追新、不显示缺集。首次记账起点以下默认已有。账本等待落地
    宽限内不算缺；超宽限没落地且低于库存最新集的撤销挂回缺口。
    库存明确报的 missing 只在 top 以内采信，尾段不推高上限。
    """
    submitted_all = set(sub.get("owned_eps") or [])
    inventory = set(sub.get("inventory_eps") or [])
    known = bool(sub.get("inventory_known"))
    revoked = _revoked_eps(sub, now)
    submitted = submitted_all - revoked
    inflight = set()
    if state:
        inflight = {int(j.get("ep") or 0) for j in state.get("jobs") or []
                    if j.get("sub_id") == sub.get("id") and j.get("status") == "pending"
                    and int(j.get("ep") or 0) > 0}
        inflight |= {int(j.get("ep") or 0) for j in state.get("transfer_queue") or []
                     if j.get("sub_id") == sub.get("id") and int(j.get("ep") or 0) > 0}
    transferring = (submitted | inflight) - inventory if known else set()
    owned = inventory if known else submitted
    total = int(sub.get("total_eps") or 0)
    latest_owned = max(owned) if owned else 0
    latest_submitted = max(submitted | inflight) if (submitted | inflight) else 0
    top = max(int(sub.get("progress_top") or 0),
              max(submitted_all | inflight | inventory, default=0))
    floor = 0 if 1 in (inventory | submitted_all) else int(sub.get("gap_floor") or 0)
    have = inventory | submitted | inflight
    explicit = {int(e) for e in (sub.get("inventory_missing") or [])
                if str(e).isdigit() and 0 < int(e) <= top}
    gaps = sorted({e for e in range(floor + 1, top + 1) if e not in have}
                  | {e for e in explicit if e not in have})
    library_missing = sorted(
        {e for e in range(floor + 1, top + 1) if e not in owned}
        | {e for e in explicit if e not in owned})
    return {"owned": sorted(owned), "submitted": sorted(submitted),
            "transferring": sorted(transferring), "inventory_known": known,
            "estimated": not known,
            "inventory_reason": sub.get("inventory_reason") or "",
            "latest": top, "progress_top": top, "gap_floor": floor,
            "revoked": sorted(revoked),
            "latest_owned": latest_owned,
            "latest_submitted": latest_submitted, "total": total, "gaps": gaps,
            "library_missing": library_missing,
            "gaps_waiting": gaps,
            "complete": bool(known and total and all(e in inventory for e in range(1, total + 1))),
            "submitted_complete": bool(total and all(e in submitted for e in range(1, total + 1)))}

def _inventory_note(sub, prog):
    """库存对不上时给用户一句话原因+下一步；没检查过不提库存。"""
    if prog["inventory_known"] or not sub.get("last_check"):
        return ""
    reason = str(sub.get("inventory_reason") or "")
    if "令牌" in reason:
        return "还没填 TTD 令牌，库里有几集暂时对不上。去插件设置填令牌后点「立即检查」。"
    if "库存服务器" in reason:
        return "TTD 还没配库存，库里有几集暂时对不上。去「影视发现→库存管理」配好后点「立即检查」。"
    if "没匹配" in reason or "译名" in reason:
        return "库里没对上这部（名字可能不一样），先按转存记录显示。整理入库后会自动对上，不用管。"
    return "库里有几集暂时没对上，先按转存记录显示，稍后检查会自动再对。"


def _user_error(state, sub):
    """只把需要用户处理的事放卡片；换站重试等内部事只进记录。"""
    failed = [j for j in state.get("jobs") or []
              if j.get("sub_id") == sub.get("id") and j.get("status") == "failed"]
    if failed:
        return "有集转存失败了，点「立即检查」会再试一次。"
    err = str(sub.get("last_error") or "")
    for key, msg in (("令牌", "还没填 TTD 令牌，去插件设置填好再检查。"),
                     ("目录不存在", "存放目录不见了，点「编辑」重新选一个。"),
                     ("未登录", "网盘还没登录，去 TTD 里登录后再检查。")):
        if key in err:
            return msg
    return ""


def sub_view(state, sub, params):
    prog = progress_of(sub, state)
    storage = resolve_storage(state, sub, params)
    checked = bool(sub.get("last_check"))
    if sub.get("archived"):
        status = "已归档"
    elif sub.get("finished") or prog["complete"]:
        status = "已收齐"
    elif not sub.get("enabled"):
        status = "已暂停"
    elif not checked and not prog["latest"]:
        status = "还没检查"
    elif prog["gaps"]:
        status = f"缺 {len(prog['gaps'])} 集"
    elif prog["transferring"]:
        status = "转存中"
    else:
        status = "追更中"
    weekday = int(sub.get("air_weekday") or 0)
    next_text = sub.get("next_ep_date") or ""
    if not next_text and weekday and not sub.get("finished") and not sub.get("archived"):
        next_text = "周" + "一二三四五六日"[weekday - 1] + "更新"
    cooldown_text = ""
    if int(state.get("cooldown_until") or 0) > _now():
        mins = max(1, (int(state["cooldown_until"]) - _now()) // 60)
        cooldown_text = f"先休息 {mins} 分钟防限流，到点自动继续"
    # 卡片只留一行大白话状态
    arrived = prog["latest_owned"] or prog["latest_submitted"]
    if not checked and not arrived:
        card = "还没检查，点「立即检查」开始找集"
    elif prog["complete"]:
        card = f"已收齐，共 {prog['total']} 集"
    else:
        bits = []
        if arrived:
            bits.append(f"已到第 {arrived} 集" + (f" / 共 {prog['total']} 集" if prog["total"] else ""))
        if prog["gaps"]:
            bits.append(f"中间缺第 {ep_ranges(prog['gaps'])} 集，会自动补")
        if prog["transferring"]:
            bits.append(f"转存中 {len(prog['transferring'])} 集，等整理进库")
        if arrived and not prog["gaps"] and not prog["transferring"]:
            bits.append("没有缺集")
        if not bits:
            bits.append("还没找到集，点「立即检查」再找找")
        card = " · ".join(bits)
    # 本卡检查进度（只认本卡 id，防串卡）
    step, pct, ahead = "", 0, 0
    task = state.get("check_task") or {}
    queue = state.get("check_queue") or []
    if _task_active(task):
        ids = task.get("sub_ids") or []
        pos = int(task.get("sub_pos") or 0)
        if sub["id"] in ids:
            idx = ids.index(sub["id"])
            if idx > pos:
                ahead = idx - pos
                step = f"排队中，前面还有 {ahead} 部"
            elif idx == pos:
                step = sub.get("check_progress") or "正在检查…"
                total_src = len(task.get("sources") or [])
                if total_src:
                    pct = min(90, 10 + int(70 * int(task.get("source_pos") or 0) / total_src))
                else:
                    pct = 10
                if "转存" in step:
                    pct = 90
        elif sub["id"] in queue:
            ahead = len(ids) - pos + queue.index(sub["id"])
            step = f"排队中，前面还有 {ahead} 部"
    elif sub["id"] in queue:
        ahead = queue.index(sub["id"])
        step = f"排队中，前面还有 {ahead} 部" if ahead else "排队中，马上开始"
    # 0.4.13 两行分清同时进行：查找一行、转存一行，各跑各的
    tq = [j for j in state.get("transfer_queue") or [] if j.get("sub_id") == sub["id"]]
    tq_all = len(state.get("transfer_queue") or [])
    limits = adaptive_limits(state, effective_params(state, params, sub))
    if step:
        search_line = "查找：" + step
    elif sub.get("search_state"):
        search_line = "查找：" + sub["search_state"]
    elif checked:
        search_line = "查找：已找完，等下一轮"
    else:
        search_line = "查找：还没查，点「立即检查」"
    if tq:
        done_n = int(sub.get("transfer_done") or 0)
        transfer_line = (f"转存：已转 {done_n} 集，还剩 {len(tq)} 集，"
                         f"{fill_eta_text(tq_all, limits)}")
    elif int(sub.get("transfer_total") or 0) and int(sub.get("transfer_done") or 0) >= int(sub.get("transfer_total") or 0):
        transfer_line = f"转存：{int(sub['transfer_done'])} 集都转完了，整理好就进库"
    elif prog["transferring"]:
        transfer_line = f"转存：{len(prog['transferring'])} 集整理中，整理好就进库"
    else:
        transfer_line = "转存：没有要转的"
    return {**sub, "progress": prog, "storage_resolved": storage, "status": status,
            "next_ep_text": next_text, "cooldown_text": cooldown_text,
            "card_line": card, "gap_text": ep_ranges(prog["gaps"]),
            "search_line": search_line, "transfer_line": transfer_line,
            "transfer_queued": len(tq),
            "inventory_note": _inventory_note(sub, prog),
            "user_error": _user_error(state, sub),
            "check_step": step, "check_pct": pct, "queue_ahead": ahead,
            "checking": bool(step), "next_check_at": 0}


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
            elif ctag in ("title", "description", "summary", "pubdate", "published", "updated", "guid", "infohash"):
                fields[ctag] = (child.text or "").strip()
            elif ctag == "enclosure":
                url = child.get("url") or ""
                if url:
                    fields.setdefault("torrent", url)
                    if (child.get("type") or "").startswith("image/"):
                        fields.setdefault("poster", url)
            elif ctag in ("thumbnail", "content", "image"):
                url = child.get("url") or (child.text or "").strip()
                if url:
                    fields.setdefault("poster", url)
        title = fields.get("title", "")
        if not title:
            continue
        blob = " ".join(fields.values())
        links = extract_links(blob)
        # 蜜柑/Nyaa 等 RSS 常用种子文件或 infoHash 表示资源，不一定直接给磁链。
        # 40 位十六进制/32 位 Base32 就是 BT 哈希，可还原成磁链交给 TTD 转存；
        # 只有 .torrent 地址时也保留，TTD 预览能识别就转存。
        hash_candidates = [fields.get("infohash") or ""]
        hash_candidates += re.findall(r"(?:/Home/Episode/|/Download/\d+/)([A-Za-z0-9]{32,40})(?:\.torrent)?", blob)
        for digest in hash_candidates:
            if re.fullmatch(r"[A-Fa-f0-9]{40}|[A-Za-z2-7]{32}", digest or ""):
                links.insert(0, "magnet:?xt=urn:btih:" + digest)
                break
        if fields.get("torrent") and link_kind(fields["torrent"]) == "torrent":
            links.append(fields["torrent"])
        if fields.get("link") and link_kind(fields["link"]) not in ("other", "torrent"):
            links.insert(0, fields["link"])
        elif fields.get("link") and link_kind(fields["link"]) == "torrent":
            links.append(fields["link"])
        poster = fields.get("poster") or ""
        if not poster:
            m = re.search(r"https?://(?:mikanani\.me|mikanime\.tv|lain\.bgm\.tv)/[^\s\"<>]+\.(?:jpe?g|png|webp)",
                          blob, re.I)
            poster = m.group(0) if m else ""
        ep_hash = ""
        hm = re.search(r"/Home/Episode/([A-Za-z0-9]+)", blob)
        if hm:
            ep_hash = hm.group(1)
        items.append({
            "title": title,
            "link": fields.get("link", ""),
            "links": list(dict.fromkeys(links)),
            "published": fields.get("pubdate") or fields.get("published") or fields.get("updated") or "",
            "poster": normalize_poster_url(poster),
            "mikan_id": mikan_id_from_url(blob),
            "episode_hash": ep_hash,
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
    for word in re.split(r"[,，]", str(params.get("exclude_groups") or "")):
        word = word.strip()
        if word and word.lower() in low:
            return None
    # 规则过滤：全局 + 这部番自己的「必须包含 / 不要包含」
    must = [w.strip().lower() for w in re.split(r"[,，]", str(params.get("must_include") or "")) if w.strip()]
    if sub:
        must += [w.strip().lower() for w in re.split(r"[,，]", sub.get("must_include") or "") if w.strip()]
    if must and not any(w in low for w in must):
        return None
    ban = [w.strip().lower() for w in re.split(r"[,，]", str(params.get("exclude_words") or "")) if w.strip()]
    if sub:
        ban += [w.strip().lower() for w in re.split(r"[,，]", sub.get("exclude_words") or "") if w.strip()]
    if any(w in low for w in ban):
        return None
    if not params.get("allow_collection") and any(w in text for w in ("合集", "全集", "01-12", "1-12")):
        # 合集默认不要（exclude 里通常也有「合集」，这里兜底区间合集）
        if re.search(r"\[\s*\d{1,3}\s*[-~]\s*\d{1,3}", text) or "合集" in text or "全集" in text:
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
    codec = str(params.get("codec") or "any")
    is265 = any(w in low for w in ("hevc", "h265", "x265"))
    is264 = any(w in low for w in ("h264", "x264", "avc"))
    if codec == "h265":
        score += 25 if is265 else (-10 if is264 else 0)
    elif codec == "h264":
        score += 25 if is264 else (-10 if is265 else 0)
    elif is265:
        score += 5
    return score


def logical_episode(sub, title, params=None):
    """资源标题集数 -> 这部番的集数（应用季/集偏移；合集返回区间）。

    例：资源写 S02E01、实际算第 1 季第 29 集：季偏移 -1、集偏移 +28。
    返回 (集数, (起, 止) 或 None)，不属于这季/认不出返回 (None, None)。
    """
    season, ep = parse_episode(title)
    rng = re.search(r"[\[【]\s*(\d{1,4})\s*[-~]\s*(\d{1,4})\s*[\]】]", str(title or ""))
    if rng and (params or {}).get("allow_collection"):
        start, end = int(rng.group(1)), int(rng.group(2))
        if 0 < start <= end <= 2000:
            off = int(sub.get("ep_offset") or 0)
            return end + off, (start + off, end + off)
    if ep is None:
        return None, None
    if season + int(sub.get("season_offset") or 0) != int(sub.get("season") or 1):
        return None, None
    ep = ep + int(sub.get("ep_offset") or 0)
    return (ep, None) if ep > 0 else (None, None)


def pick_candidates(sub, items, params):
    """从资源列表挑每集最佳一条。返回 {ep: item}。"""
    owned = (set(sub.get("owned_eps") or []) - _revoked_eps(sub)) | set(sub.get("inventory_eps") or [])
    best = {}
    for item in items:
        if not item.get("links") or not title_matches(sub, item["title"]):
            continue
        ep, rng = logical_episode(sub, item["title"], params)
        if ep is None or ep in owned:
            continue
        score = score_release(item["title"], params, sub)
        if score is None:
            continue
        current = best.get(ep)
        if current is None or score > current[0]:
            best[ep] = (score, {**item, "_range": rng} if rng else item)
    return {ep: item for ep, (score, item) in sorted(best.items())}


def pick_all_candidates(sub, items, params):
    """每集全部候选按全局规则打分排序（全部都要模式用）。"""
    owned = (set(sub.get("owned_eps") or []) - _revoked_eps(sub)) | set(sub.get("inventory_eps") or [])
    by_ep = {}
    for item in items:
        if not item.get("links") or not title_matches(sub, item["title"]):
            continue
        ep, rng = logical_episode(sub, item["title"], params)
        if ep is None or ep in owned:
            continue
        item = {**item, "_range": rng} if rng else item
        score = score_release(item["title"], params, sub)
        if score is None:
            continue
        by_ep.setdefault(ep, []).append((score, item))
    return {ep: [it for _, it in sorted(v, key=lambda x: -x[0])]
            for ep, v in sorted(by_ep.items())}


def effective_params(state, params, sub=None):
    """全局选择与插件设置同一份：插件设置打底，侧栏「全局选择」覆盖，每番再覆盖。"""
    eff = dict(params or {})
    eff.update({k: v for k, v in (state.get("global_pick") or {}).items() if v not in ("", None)})
    if sub:
        eff.update({k: v for k, v in (sub.get("pick") or {}).items() if v not in ("", None)})
    return eff


def quality_ladder(params):
    """分辨率阶梯：优先设定档，没有就下一档。4K→1080→720；1080→720。"""
    q = str(params.get("quality") or "1080")
    if q == "2160":
        return [2160, 1080, 720]
    if q == "1080":
        return [1080, 720]
    if q == "720":
        return [720]
    if q == "auto":
        return [2160, 1080, 720]
    return [1080, 720]


def core_satisfied(title, params, sub=None):
    """早停核心条件（放宽版）：集号由调用方保证；这里只看规格核心。

    分辨率达到优先档（如设4K命中4K）、字幕能看懂（简/繁任一，偏好档优先
    但另一档也算能看）、非合集非排除（score_release 已过滤）。
    软偏好（字幕组/编码/内封）不卡早停。明显不达标才继续找：
    720充4K/1080、生肉（无中字）不早停，记备选查完降级用。
    分辨率未知不早停（可能其实是低清），但可作备选。
    """
    if score_release(title, params, sub) is None:
        return False
    spec = spec_of(title)
    if spec["collection"] and not params.get("allow_collection"):
        return False
    if spec["quality"] < quality_ladder(params)[0]:
        return False
    if str(params.get("subtitle") or "sc") in ("sc", "tc", "both"):
        if not (spec["sc"] or spec["tc"]):
            return False  # 生肉不早停
    return True


def pick_reason(item):
    """这集为什么选它：来源 + 字幕组 + 分辨率。"""
    text = item.get("title") or ""
    group = re.match(r"\s*[\[【]([^\]】]{1,30})[\]】]", text)
    q = next((f"{x}P" for x in (2160, 1440, 1080, 720, 480) if f"{x}p" in text.lower()), "")
    parts = [item.get("source") or "RSS备用"]
    if group:
        parts.append("字幕组 " + group.group(1))
    if q:
        parts.append(q)
    return "，".join(parts)


def target_episodes(sub, state=None):
    """目标集（老版逻辑）：库存缺集 + 下一集；已提交/转存中的不重复找。"""
    prog = progress_of(sub, state)
    targets = set(prog["gaps_waiting"])
    total = prog["total"]
    nxt = prog["latest"] + 1  # 尾段算追新：只盯下一集，不整段算缺
    if not total or nxt <= total:
        targets.add(nxt)
    return sorted(targets)


def wanted_episodes(sub, candidates, params):
    """决定本轮转哪些集：目标集里找到的才转（缺集按开关）。"""
    prog = progress_of(sub)
    gaps = set(prog["gaps_waiting"])
    wanted = []
    for ep in sorted(candidates):
        if ep > prog["latest"]:  # 超过进度终点 = 追新
            wanted.append(ep)
        elif ep in gaps and params.get("fill_gaps", True):
            wanted.append(ep)
    return wanted


def check_finished(sub, params, now=None):
    """完结判定：总集数明确、已收齐、且距最后一集记录过缓冲期。"""
    if not params.get("auto_stop", True):
        return False
    prog = progress_of(sub)
    if not prog["complete"]:  # 库存核实收齐才停追；只提交齐不算（还没入库）
        return False
    last = int(sub.get("last_episode_at") or 0)
    if last and (now or _now()) - last < FINISH_BUFFER_HOURS * 3600:
        return False
    return True


def retry_delay(attempt):
    """失败重试退避（秒）：5 分、15 分、1 小时、3 小时、6 小时封顶。"""
    table = [300, 900, 3600, 10800, 21600]
    return table[min(max(attempt, 1) - 1, len(table) - 1)]


def is_already_exists(text):
    t = str(text or "")
    return "任务已存在" in t or "already exists" in t.lower() or "请勿重复输入" in t


def is_rate_limited(text):
    t = str(text or "")
    return "429" in t or "770004" in t


def friendly_error(exc):
    """英文/技术错误翻成人话给卡片看；原文另进记录详情。"""
    t = str(exc or "")
    low = t.lower()
    if "770004" in t:
        return "115网盘限流（770004，操作太频繁），已停下冷却，队列保留稍后自动继续"
    if is_already_exists(t):
        return "TTD 里已有这个任务，已记为提交成功，不重复提交"
    if "429" in t:
        return "请求太频繁被限流（429），本轮已停下冷却，稍后再查"
    if "ssl" in low or "eof occurred" in low or "certificate" in low:
        return "安全连接失败（多半是网络或代理问题），已自动换来源继续查"
    if "timed out" in low or "timeout" in low or "超时" in t:
        return "连接超时，已跳过这个来源继续查"
    if "401" in t or "403" in t:
        return "被拒绝访问，请检查令牌或这个站的登录状态"
    if "未识别" in t:
        return "TTD 没认出这个资源链接"
    if "没有受理" in t or "submitted_count" in t:
        return "TTD 没有受理转存，请看追更记录里的原因"
    if re.search(r"[\u4e00-\u9fff]", t) and not re.search(r"urlopen|traceback|exception", low):
        return _clean_text(t, 160)
    return "出了点问题，已跳过继续查（详情在追更记录里）"


def spec_of(title):
    text = str(title or ""); low = text.lower()
    q = next((x for x in (2160, 1440, 1080, 720, 480) if f"{x}p" in low or (x == 2160 and "4k" in low)), 0)
    sc = any(w in text for w in ("简", "CHS", "GB")) or "简繁" in text
    tc = any(w in text for w in ("繁", "CHT", "BIG5"))
    return {"quality": q, "sc": bool(sc), "tc": bool(tc),
            "collection": bool("合集" in text or "全集" in text),
            "title": _clean_text(text, 200), "washes": 0}


def spec_text(spec):
    if not spec:
        return "规格未知"
    parts = [f"{spec.get('quality')}P" if spec.get("quality") else "分辨率未知"]
    parts.append("简体" if spec.get("sc") else "繁体" if spec.get("tc") else "字幕未知/生肉")
    if spec.get("collection"):
        parts.append("合集")
    return " ".join(parts)


def wash_candidates(sub, items, params):
    """已有集明显能升级的才洗：720→1080、繁/生肉→简体、合集→单集。
    同规格换字幕组不洗；每集最多洗 2 次；旧规格未知不猜、不洗。"""
    if not params.get("wash_enabled", True):
        return {}
    owned = set(sub.get("inventory_eps") or []) if sub.get("inventory_known") \
        else set(sub.get("owned_eps") or [])
    specs = sub.get("owned_specs") or {}
    best = {}
    for item in items:
        if not item.get("links") or not title_matches(sub, item["title"]):
            continue
        ep, rng = logical_episode(sub, item["title"], params)
        if ep is None or ep not in owned or rng:
            continue
        old = specs.get(str(ep)) or {}
        if not old or int(old.get("washes") or 0) >= 2:
            continue
        if score_release(item["title"], params, sub) is None:
            continue
        new = spec_of(item["title"])
        reasons = []
        if old.get("quality") and new["quality"] >= 1080 > int(old["quality"]):
            reasons.append(f"{old['quality']}P→{new['quality']}P")
        if str(params.get("subtitle") or "sc") == "sc" and new["sc"] and not old.get("sc"):
            reasons.append("繁体/生肉→简体")
        if old.get("collection") and not new["collection"]:
            reasons.append("合集→单集")
        if not reasons:
            continue
        cur = best.get(ep)
        if cur is None or score_release(item["title"], params, sub) > cur[0]:
            best[ep] = (score_release(item["title"], params, sub),
                        {**item, "_wash_reason": "、".join(reasons),
                         "_old_spec": spec_text(old), "_new_spec": spec_text(new)})
    return {ep: v[1] for ep, v in sorted(best.items())}


def record_spec(sub, ep, title, wash=False):
    specs = sub.setdefault("owned_specs", {})
    old = specs.get(str(ep)) or {}
    new = spec_of(title)
    new["washes"] = int(old.get("washes") or 0) + (1 if wash else 0)
    specs[str(ep)] = new


# 补齐速度三档（0.4.18 安全线内最快，用户定版：要快但稳定不触发风控）。
# 实机证据：0.4.14 快档每批15集、间隔0.5秒，16:31 起连交，
# 约1分钟交近20集后 115 返回 770004 限流（16:32 第29集失败），
# 冷却后 16:48 再交又触发。安全线远低于此：默认档每批4集、间隔3秒
# （心跳每分钟一批，实际约4集/分钟，约为触发速率的1/5），
# 单轮总量封顶24集；快档降为可选并明示可能触发115限流。
# 搜索不考虑防风控、全速并发；只有转存提交走这套节奏。
FILL_SPEEDS = {
    # 每部每轮 / 全轮总量封顶 / 提交间隔秒 / 每批(每分钟心跳)集数 / 续补等待秒
    "slow":   {"per_sub": 8,  "total": 16, "interval": 6, "batch": 2, "refill": 600},
    "normal": {"per_sub": 12, "total": 24, "interval": 3, "batch": 4, "refill": 300},
    "fast":   {"per_sub": 20, "total": 40, "interval": 2, "batch": 6, "refill": 300},
}
FILL_SPEED_LABELS = {"slow": "慢（最稳）", "normal": "正常（默认，安全线内最快）",
                     "fast": "快（可能触发115限流770004，慎选）"}
# 每分钟提交上限（滚动窗口）：默认档8集/分钟，远低于实机触发的约20集/分钟
PACE_PER_MIN_CAP = {"slow": 4, "normal": 8, "fast": 12}


def fill_speed_of(params):
    v = str((params or {}).get("fill_speed") or "normal")
    return v if v in FILL_SPEEDS else "normal"


def rate_limits(params):
    """补齐/洗版限速三档，默认安全档。429/770004 立即停轮冷却。"""
    if params.get("_page"):
        return dict(FILL_SPEEDS["normal"])
    return dict(FILL_SPEEDS[fill_speed_of(params)])


def _pace(state):
    pace = state.setdefault("transfer_pace", {})
    if not isinstance(pace, dict):
        pace = state["transfer_pace"] = {}
    pace.setdefault("level", 0)          # 自适应降速档位 0..3
    pace.setdefault("submit_times", [])  # 最近提交时刻（滚动窗口）
    pace.setdefault("success_streak", 0)
    pace.setdefault("learned_per_min", 0)  # 触发后记住的安全上限
    pace.setdefault("limit_count", 0)
    pace.setdefault("last_limit_at", 0)
    return pace


def _pace_recent(state, window=60):
    pace = _pace(state)
    now = _now()
    pace["submit_times"] = [t for t in pace["submit_times"]
                             if isinstance(t, (int, float)) and now - t < 180][-120:]
    return [t for t in pace["submit_times"] if now - t < window]


def pace_cap(state, params):
    cap = PACE_PER_MIN_CAP[fill_speed_of(params)]
    learned = int(_pace(state).get("learned_per_min") or 0)
    return max(2, min(cap, learned)) if learned else cap


def adaptive_limits(state, params):
    """自适应逼近但不越线：接近每分钟上限自动拉长间隔、减小每批；
    触发过限流后档位升高，节奏记住并变慢，成功攒够才慢慢恢复。"""
    limits = rate_limits(params)
    pace = _pace(state)
    level = max(0, min(3, int(pace.get("level") or 0)))
    if level:
        limits["interval"] = min(12, round(limits["interval"] * (1.5 ** level), 1))
        limits["batch"] = max(1, limits["batch"] - level)
        limits["total"] = max(8, limits["total"] // (level + 1))
        limits["per_sub"] = max(4, limits["per_sub"] // (level + 1))
    cap = pace_cap(state, params)
    recent = len(_pace_recent(state))
    limits["per_min_cap"] = cap
    if recent >= max(2, int(cap * 0.7)):
        # 接近安全线：提前降速，不等触发
        limits["interval"] = min(15, limits["interval"] * 2)
        limits["batch"] = max(1, limits["batch"] - 1)
    return limits


def pace_blocked(state, params):
    """滚动1分钟提交数已达安全上限：本批先不交，下分钟再交。"""
    return len(_pace_recent(state)) >= pace_cap(state, params)


def pace_record_submit(state):
    _pace(state)["submit_times"].append(_now())
    _pace_recent(state)


def pace_record_success(state):
    pace = _pace(state)
    pace["success_streak"] = int(pace.get("success_streak") or 0) + 1
    if pace["success_streak"] >= 40 and int(pace.get("level") or 0) > 0:
        pace["level"] = int(pace["level"]) - 1  # 稳定跑够40集才恢复一档
        pace["success_streak"] = 0
        add_event(state, "transfer",
                  "转存已稳定跑了一阵，节奏恢复一档（仍在安全线内）")


def _note_rate_limit(state, exc, sub_id=""):
    """触发限流：立即冷却15分钟 + 自适应降速并记住安全节奏，下次不重蹈。"""
    pace = _pace(state)
    recent = len(_pace_recent(state))
    cap_now = PACE_PER_MIN_CAP.get("normal", 8)
    learned = max(2, int(recent * 0.6)) if recent >= 4 else max(2, cap_now // 2)
    old = int(pace.get("learned_per_min") or 0)
    pace["learned_per_min"] = min(old, learned) if old else learned
    pace["level"] = min(3, int(pace.get("level") or 0) + 1)
    pace["success_streak"] = 0
    pace["limit_count"] = int(pace.get("limit_count") or 0) + 1
    pace["last_limit_at"] = _now()
    state["cooldown_until"] = _now() + 900
    is115 = "770004" in str(exc or "")
    state["cooldown_source"] = "115网盘限流" if is115 else "TTD转存接口限流"
    who = "115网盘限流（770004，操作太频繁）" if is115 else "转存请求太频繁被限流（429）"
    add_event(state, "error",
              f"{who}，转存先停15分钟冷却，队列保留不丢；"
              f"已记住安全节奏：之后每分钟最多交{pace['learned_per_min']}集、"
              f"间隔拉长，不再按刚才的速度连交", sub_id)
    return pace


def fill_eta_minutes(remaining, limits):
    """预计补完分钟数（0.4.13 流水线）：转存队列每分钟心跳交一批，
    不再等查找；超过单轮总量上限才加续补等待。"""
    remaining = int(remaining or 0)
    if remaining <= 0:
        return 0
    batch = max(1, limits["batch"]); total = max(1, limits["total"])
    minutes = -(-remaining // batch)
    # 单轮总量封顶的续补等待：交满一轮本身已花的时间抵扣等待
    rounds = (remaining - 1) // total
    wait = max(0, round(limits["refill"] / 60) - (-(-total // batch)))
    minutes += rounds * wait
    return minutes


def fill_eta_text(remaining, limits):
    mins = fill_eta_minutes(remaining, limits)
    return f"预计约 {mins} 分钟补完" if mins else ""


def rules_summary(state, params):
    eff = effective_params(state, params)
    q = {"auto": "最高画质", "2160": "4K", "1080": "1080P", "720": "720P", "any": "分辨率不限"}.get(str(eff.get("quality") or "1080"), "1080P")
    sub_t = {"sc": "简体优先", "tc": "繁体优先", "both": "简繁都行", "any": "字幕不限"}.get(str(eff.get("subtitle") or "sc"), "简体优先")
    _lim = adaptive_limits(state, eff)
    speed = (f"{FILL_SPEED_LABELS[fill_speed_of(eff)]}"
             f"（每批{_lim['batch']}集、间隔{_lim['interval']}秒）")
    wash = "开（只洗明显更好的）" if eff.get("wash_enabled", True) else "关"
    glob = state.get("global_storage") or {}
    store = PROVIDER_LABELS.get(glob.get("provider") or "115", "115") + "·" + (glob.get("folder_path") or "TTD默认目录")
    ladder = "→".join(f"{x}P" if x < 2160 else "4K" for x in quality_ladder(eff))
    return (f"现在这样挑：分辨率优先{ladder}（有优先档就用，没有就用下一档）、"
            f"{sub_t}、存放 {store}、补齐速度 {speed}、洗版 {wash}")


def save_and_verify(state, context, section, expected):
    """保存后回读比对，确认真存上才算生效；不一致报哪项没存上。"""
    save_state(state, context)
    back = load_state(context)
    got = back.get(section) or {}
    bad = [k for k, v in expected.items() if got.get(k) != v]
    if bad:
        raise RuntimeError("保存没生效，这些项没存上：" + "、".join(bad) + "，请再点一次保存")
    return back


# ---------------------------------------------------------------- 网络与 TTD 接口

def http_get(url, proxy="", timeout=10):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (zhuifan-subscribe)"})
    opener = urllib.request.build_opener()
    if proxy:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
    with opener.open(req, timeout=timeout) as resp:
        return resp.read(3_000_000).decode("utf-8", "replace")  # 上限防超大页面拖慢/爆内存


_PROXY_CACHE = {"proxy": None, "ts": 0, "working": None}


def _proxy_from_payload(data, depth=0):
    """从 TTD 全局代理接口的各种返回形状里认代理地址（认不出返回空）。"""
    if depth > 3 or not isinstance(data, dict):
        return ""
    if data.get("enabled") is False or data.get("proxy_enabled") is False:
        return ""
    for key in ("proxy", "proxy_url", "http_proxy", "https_proxy", "url", "address"):
        val = str(data.get(key) or "").strip()
        if val.startswith(("http://", "https://", "socks")):
            return val
    host = str(data.get("host") or "").strip()
    port = str(data.get("port") or "").strip()
    if host and port.isdigit():
        scheme = str(data.get("scheme") or data.get("type") or "http").strip().lower()
        return f"{scheme}://{host}:{port}"
    for key in ("settings", "data", "proxy_settings", "config"):
        got = _proxy_from_payload(data.get(key), depth + 1)
        if got:
            return got
    return ""


def ttd_global_proxy(params):
    """读 TTD 全局代理（/api/proxy_settings），缓存 10 分钟，失败不抛错。"""
    now = _now()
    if _PROXY_CACHE["proxy"] is not None and now - _PROXY_CACHE["ts"] < 600:
        return _PROXY_CACHE["proxy"]
    proxy = ""
    try:
        if str(params.get("token") or "").strip():
            proxy = _proxy_from_payload(ttd_call(params, "/api/proxy_settings", timeout=3))
    except Exception:
        proxy = ""
    _PROXY_CACHE.update(proxy=proxy, ts=now)
    return proxy


def proxy_candidates(params):
    """代理顺序：插件手填 → TTD 全局代理 → 容器环境代理 → 直连。"""
    cands = []
    def add(v):
        v = str(v or "").strip()
        if v not in cands:
            cands.append(v)
    add(params.get("proxy"))
    add(ttd_global_proxy(params))
    for key in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
        add(os.getenv(key))
    add("")
    working = _PROXY_CACHE.get("working")
    if working in cands:  # 上次成功的排前面，少等超时
        cands.remove(working)
        cands.insert(0, working)
    return [c for c in cands if c] + [""]


def make_fetcher(params, timeout=5):
    """按代理顺序逐个试，任一成功记住，下次直达。

    总时长有上限：params 里带 _fetch_deadline（绝对时间）时到点就停；
    没带时单次请求最多约 25 秒。以前是「2 轮 × 每个代理 × 超时」，
    一个死来源能拖几十秒，是页面动作超时的元凶之一。
    """
    def fetch(url):
        deadline = float(params.get("_fetch_deadline") or 0) or (time.time() + 25)
        last = None
        cands = proxy_candidates(params)[:4]
        for proxy in cands:
            remain = deadline - time.time()
            if remain <= 0.5:
                break
            try:
                body = http_get(url, proxy=proxy, timeout=max(1, min(timeout, remain)))
                _PROXY_CACHE["working"] = proxy
                return body
            except Exception as exc:
                last = exc
                if is_rate_limited(exc):
                    raise
        # SSL 抖动再试一次上次成功的代理（有时间才试，不无限拖）
        low = str(last or "").lower()
        if last is not None and ("ssl" in low or "eof occurred" in low):
            remain = deadline - time.time()
            if remain > 2:
                try:
                    return http_get(url, proxy=_PROXY_CACHE.get("working") or "",
                                    timeout=max(1, min(timeout, remain)))
                except Exception as exc:
                    last = exc
        raise last or RuntimeError("请求超时，已跳过这个来源")
    return fetch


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
            result = json.loads(resp.read().decode("utf-8", "replace") or "{}")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:300]
        try:
            parsed = json.loads(detail)
            detail = str(parsed.get("error") or parsed.get("message") or detail)
        except ValueError:
            pass
        raise RuntimeError(f"TTD 接口返回 {exc.code}：{detail}") from None
    # TTD 返回统一包装 {success, data, error}（开发指南 data.items / 老版同款解包）。
    # 0.4.2 没解包，preview.get("items") 永远为空，12 集全被判未识别——这是根因。
    if isinstance(result, dict) and ("success" in result or "data" in result):
        if result.get("success") is False or result.get("error"):
            raise RuntimeError("TTD 拒绝了请求：" + str(result.get("error") or result.get("message") or "未知原因"))
        inner = result.get("data")
        if isinstance(inner, dict) and (inner.get("success") is False or inner.get("error")):
            raise RuntimeError("TTD 拒绝了请求：" + str(inner.get("error") or inner.get("message") or "未知原因"))
        return inner if inner is not None else result
    return result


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
    # p115client 本身没超时参数，卡住会拖爆页面动作 15 秒上限：线程兜底
    import threading
    box = {}
    def _list():
        try:
            box["rows"] = client.fs_files({"cid": str(folder_id or "0"), "limit": 200, "show_dir": 1})
        except Exception as exc:
            box["error"] = exc
    worker = threading.Thread(target=_list, daemon=True)
    worker.start()
    worker.join(8)
    if worker.is_alive():
        raise RuntimeError("115 目录读取超时，请稍后再试，或先用 TTD 默认存放目录")
    if box.get("error"):
        raise RuntimeError("115 目录读取失败：" + friendly_error(box["error"]))
    rows = box.get("rows")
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
    preview = ttd_call(params, "/api/media/resources/preview", {"items": [item]}, timeout=5)
    if isinstance(preview, list):  # 回执形状兼容：直接给列表也认
        rows = preview
    elif isinstance(preview, dict):
        rows = preview.get("items") or preview.get("results") or preview.get("data")
        if isinstance(rows, dict):
            rows = rows.get("items")
    else:
        rows = None
    if not rows:
        rejected = (preview.get("rejected") or []) if isinstance(preview, dict) else []
        why = ""
        if rejected and isinstance(rejected[0], dict):
            why = str(rejected[0].get("error") or "")
        raise RuntimeError("TTD 未识别这个资源链接" + (f"：{why}" if why else ""))
    row = rows[0] if isinstance(rows[0], dict) else {}
    share_url = row.get("share_url") or row.get("url") or link
    # preview 核验链接一致（老版逻辑）：磁链哈希对不上就不提交，防转错资源
    want_hash = re.search(r"btih:([A-Za-z0-9]+)", link)
    got_hash = re.search(r"btih:([A-Za-z0-9]+)", str(share_url))
    if want_hash and got_hash and want_hash.group(1).lower() != got_hash.group(1).lower():
        raise RuntimeError("TTD 预览返回的链接与要转存的不一致，已停下不提交")
    # 开发指南与老版都只传 source/provider/link|share_url，目录靠 TTD 默认存放；
    # folder_id/target_folder_id 是猜的字段，不再传，避免被 TTD 拒绝。
    payload = {"source": f"plugin:{PLUGIN_ID}:rss"}
    if kind.startswith("share"):
        provider = row.get("provider") or storage["provider"]
        payload.update(provider=provider, share_url=share_url)
        try:
            result = ttd_call(params, "/api/media/resources/transfer", payload, timeout=5)
        except Exception as exc:
            if is_already_exists(exc):  # 任务已存在 = 更早已提交进 TTD，记成功不重试
                return {"submitted_count": 1, "already_exists": True, "provider": payload.get("provider")}
            raise
    else:
        allowed = row.get("supported_targets")
        if allowed is not None and storage["provider"] not in allowed:
            raise RuntimeError(f"这个资源不支持转到{PROVIDER_LABELS.get(storage['provider'], storage['provider'])}")
        payload.update(provider=storage["provider"], link=share_url)
        try:
            result = ttd_call(params, "/api/media/resources/offline", payload, timeout=5)
        except Exception as exc:
            if is_already_exists(exc):
                return {"submitted_count": 1, "already_exists": True, "provider": payload.get("provider")}
            raise
    if isinstance(result, dict):
        if str(result.get("submitted_count", 1)) != "1":
            raise RuntimeError("TTD 没有受理转存任务（submitted_count="
                               + str(result.get("submitted_count")) + "）")
        if result.get("provider") and result["provider"] != payload.get("provider"):
            raise RuntimeError("转存回执的网盘对不上，请核对目标网盘")
    return result


# ---------------------------------------------------------------- 资源站全站搜索（主来源）
# 资源站只填网址即可：自动探测常见搜索入口，解析结果页 HTML。
# 只抓公开页面、串行限速；遇登录/验证码明确报错走 RSS 备用，不绕过。

_SEARCH_PATTERNS = (
    "/search?keyword={keyword}",
    "/search?q={keyword}",
    "/?s={keyword}",
    "/search.php?keyword={keyword}",
    "/index.php?m=vod-search&wd={keyword}",
    "/search/{keyword}",
)
_KNOWN_HOSTS = {
    "dmhy.org": "https://share.dmhy.org/topics/rss/rss.xml?keyword={keyword}",
    "mikanani.me": "https://mikanani.me/RSS/Search?searchstr={keyword}",
    "mikanime.tv": "https://mikanani.me/RSS/Search?searchstr={keyword}",
    "acgnx.se": "https://share.acgnx.se/rss.xml?keyword={keyword}",
    "nyaa.si": "https://nyaa.si/?page=rss&q={keyword}",
    "acg.rip": "https://acg.rip/.xml?term={keyword}",
}
_NAV_WORDS = ("首页", "登录", "注册", "排行榜", "分类", "关于", "帮助", "广告", "下一页", "上一页")


def site_search_urls(site, keyword):
    """生成候选搜索地址（按优先级）：手动模板 > 缓存模式 > 已知站 > 改查询参数 > 常见路径。"""
    template = str(site.get("template") or "")
    kw = urllib.parse.quote(str(keyword or ""))
    urls = []
    def add(u):
        if u and u not in urls:
            urls.append(u)
    if "{keyword}" in template:
        add(template.replace("{keyword}", kw))
        return urls
    if site.get("search_pattern"):
        add(site["search_pattern"].replace("{keyword}", kw))
    parsed = urllib.parse.urlparse(template)
    host = parsed.netloc.lower()
    for known, pat in _KNOWN_HOSTS.items():
        if host.endswith(known):
            add(pat.replace("{keyword}", kw))
    qs = urllib.parse.parse_qsl(parsed.query)
    for key in ("keyword", "q", "wd", "s", "search", "query", "kw", "name", "searchstr"):
        if any(k == key for k, _ in qs):
            new_qs = [(k, keyword if k == key else v) for k, v in qs]
            add(urllib.parse.urlunparse(parsed._replace(
                query=urllib.parse.urlencode(new_qs))))
            break
    origin = f"{parsed.scheme}://{parsed.netloc}"
    for pat in _SEARCH_PATTERNS:
        add(origin + pat.replace("{keyword}", kw))
    return urls


def _abs_url(base, url):
    return urllib.parse.urljoin(base, str(url or "").strip())


def parse_site_html(html_text, base_url, keyword):
    """解析搜索结果页：提取标题/详情链接/海报，过滤导航广告，按相关度排序去重。"""
    text = str(html_text or "")
    if any(w in text for w in ("验证码", "captcha", "请登录后", "登录后查看")) and "magnet:" not in text:
        raise ValueError("这个站要登录或验证码，搜不了；可改填手动模板，或用 RSS 备用")
    # 内嵌 JSON 结果（如蜜柑搜索页 mikan-data）：直接读 items
    jm = re.search(r"<script[^>]+type=[\"']application/json[\"'][^>]*>(.*?)</script>", text, re.I | re.S)
    if jm:
        try:
            data = json.loads(jm.group(1))
            rows = {}
            for item in data.get("items") or []:
                title = item.get("title") or ""
                name = extract_show_name(title, keyword)
                if _relevance(keyword, name) < 0.12:
                    continue
                season, ep = parse_episode(title)
                k = normalize_title(name) + f"#{season or 1}"
                cover = item.get("coverUrl") or item.get("cover") or item.get("poster") or ""
                if cover and cover.startswith("/"):
                    cover = "https://mikanani.me" + cover
                row = rows.setdefault(k, {"title": name, "season": season or 1, "latest_ep": 0,
                                          "feed_url": "", "feeds": [], "keyword": name,
                                          "samples": [], "score": _relevance(keyword, name),
                                          "poster": normalize_poster_url(cover), "year": "",
                                          "mikan_id": int(item.get("bangumiId") or item.get("bangumi_id")
                                                          or mikan_id_from_url(item.get("episodeUrl") or "") or 0),
                                          "detail_url": item.get("episodeUrl") or "", "_items": []})
                if not row.get("poster") and cover:
                    row["poster"] = normalize_poster_url(cover)
                if not row.get("mikan_id"):
                    row["mikan_id"] = int(item.get("bangumiId") or 0)
                row["latest_ep"] = max(row["latest_ep"], ep or 0)
                if item.get("hash"):
                    row["_items"].append({"title": title,
                                          "links": ["magnet:?xt=urn:btih:" + item["hash"]],
                                          "link": "magnet:?xt=urn:btih:" + item["hash"],
                                          "published": item.get("publishedAt") or ""})
                if len(row["samples"]) < 3:
                    row["samples"].append(title[:120])
            if rows:
                return sorted(rows.values(), key=lambda r: -r["score"])[:20]
        except (ValueError, AttributeError):
            pass
    # 图片索引：位置 -> (src, alt)
    images = []
    for m in re.finditer(r"<img[^>]+>", text, re.I):
        tag = m.group(0)
        src = re.search(r"(?:data-src|data-original|src)\s*=\s*[\"']([^\"']+)[\"']", tag, re.I)
        alt = re.search(r"alt\s*=\s*[\"']([^\"']*)[\"']", tag, re.I)
        if src and not src.group(1).startswith("data:"):
            images.append((m.start(), _abs_url(base_url, src.group(1)),
                           (alt.group(1) if alt else "").strip()))
    results, seen = [], set()
    for m in re.finditer(r"<a[^>]+href\s*=\s*[\"']([^\"'#]+)[\"'][^>]*>(.*?)</a>", text, re.I | re.S):
        href, inner = m.group(1), m.group(2)
        title = re.sub(r"<[^>]+>", " ", inner)
        title = re.sub(r"\s+", " ", title).strip()
        img_in = re.search(r"(?:data-src|data-original|src)\s*=\s*[\"']([^\"']+)[\"']", inner, re.I)
        poster = _abs_url(base_url, img_in.group(1)) if img_in else ""
        if not poster:  # 找附近的图片（同一卡片内）
            near = [(abs(pos - m.start()), src, alt) for pos, src, alt in images
                    if abs(pos - m.start()) < 800]
            if near:
                near.sort()
                poster = near[0][1]
                if len(title) < 4 and near[0][2]:
                    title = near[0][2]
        if len(title) < 4 or any(w == title for w in _NAV_WORDS):
            continue
        if re.search(r"/(login|register|user|about|help|rank|category)", href, re.I):
            continue
        name = extract_show_name(title, title)
        score = _relevance(keyword, name)
        if score < 0.12 and normalize_title(keyword) not in normalize_title(title):
            continue
        detail = _abs_url(base_url, href)
        key = normalize_title(name) + "|" + detail
        if key in seen:
            continue
        seen.add(key)
        season, ep = parse_episode(title)
        year = re.search(r"(20\d{2})", title)
        results.append({
            "title": name, "season": season or 1, "latest_ep": ep or 0,
            "feed_url": "", "feeds": [], "keyword": name, "samples": [title[:120]],
            "score": score, "poster": poster, "year": year.group(1) if year else "",
            "detail_url": detail,
            "_items": [{"title": title, "link": detail, "links": extract_links(title),
                        "detail_url": detail, "published": ""}],
        })
    results.sort(key=lambda r: (-r["score"], -r["latest_ep"]))
    # 同一部番多条合并：保留海报/最高集数
    merged = {}
    for r in results:
        k = normalize_title(r["title"]) + f"#{r['season']}"
        if k in merged:
            old = merged[k]
            old["latest_ep"] = max(old["latest_ep"], r["latest_ep"])
            old["poster"] = old["poster"] or r["poster"]
            old["samples"] = (old["samples"] + r["samples"])[:3]
            old["_items"] = (old.get("_items") or []) + (r.get("_items") or [])
        else:
            merged[k] = r
    return list(merged.values())[:20]


def search_one_site(site, keyword, params, fetcher=None, deadline=None):
    """在一个资源站里搜番名。返回 (结果列表, 命中的搜索模式或空, 错误或空)。"""
    fetcher = fetcher or make_fetcher(params, timeout=3)
    last_err = ""
    for url in site_search_urls(site, keyword)[:6]:
        if deadline and time.time() > deadline:
            break
        try:
            body = fetcher(url)
        except Exception as exc:
            last_err = _clean_text(exc, 100)
            continue
        # RSS 模板站：直接解析 feed
        if body.lstrip().startswith("<?xml") or "<rss" in body[:500] or "<feed" in body[:500]:
            items = parse_feed(body)
            rows = {}
            for item in items:
                name = extract_show_name(item["title"], keyword)
                if _relevance(keyword, name) < 0.12:
                    continue
                season, ep = parse_episode(item["title"])
                k = normalize_title(name) + f"#{season or 1}"
                row = rows.setdefault(k, {"title": name, "season": season or 1, "latest_ep": 0,
                                          "feed_url": url, "feeds": [url], "keyword": name,
                                          "samples": [], "score": _relevance(keyword, name),
                                          "poster": item.get("poster") or "",
                                          "mikan_id": item.get("mikan_id") or 0,
                                          "year": "", "detail_url": ""})
                row["poster"] = row.get("poster") or item.get("poster") or ""
                row["mikan_id"] = row.get("mikan_id") or item.get("mikan_id") or 0
                row["episode_hash"] = row.get("episode_hash") or item.get("episode_hash") or ""
                row["latest_ep"] = max(row["latest_ep"], ep or 0)
                row.setdefault("_items", []).append(item)
                if len(row["samples"]) < 3:
                    row["samples"].append(item["title"][:120])
            if rows:
                pattern = url.replace(urllib.parse.quote(str(keyword)), "{keyword}")
                return sorted(rows.values(), key=lambda r: -r["score"]), pattern, ""
            continue
        try:
            rows = parse_site_html(body, url, keyword)
        except ValueError as exc:
            return [], "", str(exc)
        if rows:
            pattern = url.replace(urllib.parse.quote(str(keyword)), "{keyword}")
            return rows, pattern, ""
    return [], "", last_err


SEARCH_CACHE_TTL = 600  # 同一词10分钟内复用结果，秒出卡


def search_sites(keyword, state, params, fetcher=None):
    """多站并发竞速搜索（0.4.14 用户定版：搜索不考虑防风控）。

    全部启用站同时查，谁先回来谁先算；蜜柑等优先站结果够好
    （相关度>=0.7）就立刻出卡不等慢站。原词太弱时核心词变体
    并发打蜜柑+动漫花园（短词/译名差异）。同一词10分钟走缓存。
    单站超时2.5秒、总封顶5秒。返回 (结果, 错误, 有无站, 记录)。
    """
    import copy
    from concurrent.futures import ThreadPoolExecutor, as_completed
    sites = enabled_sites(state)
    cache_key = normalize_title(keyword)
    cache = state.setdefault("search_cache", {})
    hit = cache.get(cache_key) or {}
    # 缓存只认带海报的结果（0.4.15）：无海报的旧缓存当没缓存，
    # 重新搜+补图，不把占位字毒化 10 分钟
    if (hit.get("results") and _now() - int(hit.get("ts") or 0) < SEARCH_CACHE_TTL
            and normalize_poster_url((hit["results"][0] or {}).get("poster"))):
        cached = [r for r in copy.deepcopy(hit["results"]) if not _is_non_anime_row(r)]
        return (cached, [], bool(sites), "刚搜过，直接用10分钟内的结果")
    deadline = time.time() + 5
    params = {**params, "_fetch_deadline": deadline}
    errors, trail, all_rows = [], [], []

    def best_score(rows):
        return max((r.get("score") or 0 for r in rows), default=0)

    def one(site, kw):
        f = fetcher or make_fetcher(params, timeout=2.5)
        try:
            rows, pattern, err = search_one_site(site, kw, params, f, deadline)
        except Exception as exc:
            rows, pattern, err = [], "", _clean_text(exc, 100)
        for row in rows:
            row["score"] = max(row.get("score") or 0, _relevance(keyword, row["title"]))
            row["source"] = f"资源站「{site['name']}」"
            row["sources"] = [row["source"]]
            row.pop("_items", None)
        return site, rows, pattern, err

    def race(jobs, stop_score=0.7):
        """并发竞速：够好就停，不等最慢的站。"""
        outcomes = []
        if not jobs:
            return outcomes
        pool = ThreadPoolExecutor(max_workers=min(10, len(jobs)))
        futures = [pool.submit(one, site, kw) for site, kw in jobs]
        try:
            for fut in as_completed(futures, timeout=max(0.1, deadline - time.time())):
                outcomes.append(fut.result())
                rows = [r for _s, rs, _p, _e in outcomes for r in rs]
                # 蜜柑回来且够好就出卡（编号/海报最准）；别的站先回来
                # 再等蜜柑一小会儿，不为慢站干等、也不丢分季海报
                mikan_done = any(s.get("id") == MIKAN_SITE_ID
                                 for s, _rs, _p, _e in outcomes)
                if best_score(rows) >= stop_score and (mikan_done or stop_score < 0.7):
                    break
        except Exception:
            pass
        pool.shutdown(wait=False)
        return outcomes

    # 分层竞速：先蜜柑/动漫花园/镜像站并发，够好出卡；
    # 不够好才并发查 Nyaa/ACG.RIP/自加站（杂质卡少、速度快）
    tier1, tier2 = sites[:3], sites[3:]
    outcomes = race([(site, keyword) for site in tier1])
    if best_score([r for _s, rs, _p, _e in outcomes for r in rs]) < 0.7 and tier2:
        outcomes += race([(site, keyword) for site in tier2])
    for site, rows, pattern, err in outcomes:
        all_rows.extend(rows)
        if rows:
            trail.append(f"{site['name']}找到 {len(dedupe_search_results(rows))} 部")
        elif err:
            errors.append(f"资源站「{site['name']}」：{friendly_error(err)}")
            trail.append(f"{site['name']}查不了")
        for saved in state.get("sites") or []:
            if saved.get("id") == site.get("id"):
                if pattern:
                    saved["search_pattern"] = pattern
                saved["last_status"] = "ok" if rows else ("error" if err else "empty")
                saved["last_error"] = friendly_error(err) if err else ""
                saved["last_check"] = _now()
    # 太弱才换词：变体并发打蜜柑+动漫花园
    if best_score(all_rows) < 0.5 and time.time() < deadline - 0.3:
        variants = search_variants(keyword)[1:4]
        jobs = [(site, v) for v in variants for site in sites[:2]]
        tried = []
        for site, rows, pattern, err in race(jobs, stop_score=0.5):
            if rows:
                all_rows.extend(rows)
                tried.append(site["name"])
        if tried:
            trail.append(f"换核心词在{'、'.join(dict.fromkeys(tried))}找到")
    results = dedupe_search_results(all_rows)[:20]
    # 不在这里写搜索缓存：此时还没补海报，存了就是无海报毒缓存。
    # 调用方补完海报后只存带海报的结果（0.4.15）。
    return results, errors, bool(sites), "；".join(trail) or "各站都没找到"


def _fetch_site_source(sub, state, params, site, fetcher, deadline):
    """查一个资源站找这部番的条目。返回 (items, errors)。"""
    keyword = sub.get("keyword") or sub["title"]
    items, errors = [], []
    if True:
        rows, pattern, err = search_one_site(site, keyword, params, fetcher, deadline)
        if err and not rows:
            errors.append(f"资源站「{site['name']}」搜索失败：{friendly_error(err)}")
            return items, errors
        raw_items = []
        for row in rows:
            raw_items.extend(row.get("_items") or [])
        # HTML 站只打开最符合全局选择的详情页，避免为同一集连打几十个页面；
        # RSS 站条目本身带磁链，不额外请求。
        detail_items = [x for x in raw_items if not x.get("links") and x.get("detail_url")]
        if detail_items:
            ranked = sorted(detail_items,
                            key=lambda x: -(score_release(x["title"], effective_params(state, params, sub), sub) or -999))
            chosen, per_ep = [], {}
            for item in ranked:
                ep, _ = logical_episode(sub, item["title"], effective_params(state, params, sub))
                if ep is None or per_ep.get(ep, 0) >= 1:
                    continue
                per_ep[ep] = 1
                chosen.append(item)
                if len(chosen) >= 24:
                    break
            def _detail(item):
                try:
                    links = extract_links(fetcher(item["detail_url"]))
                    if links:
                        item["links"] = list(dict.fromkeys(links))
                except Exception as exc:
                    errors.append(f"资源站「{site['name']}」详情页读取失败：{friendly_error(exc)}")
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(max_workers=8) as pool:
                list(pool.map(_detail, chosen))
        for item in raw_items:
            items.append({**item, "source": f"资源站「{site['name']}」"})
    return items, errors


def site_items_for_sub(sub, state, params, fetcher=None, stats=None):
    """检查时搜全部启用资源站找这部番的资源条目（含可转存链接）。"""
    fetcher = fetcher or make_fetcher(params, timeout=5)
    items, errors = [], []
    deadline = time.time() + 60
    sites = enabled_sites(state)
    if stats is not None:
        stats.setdefault("sources", []).extend(site["name"] for site in sites)
    for index, site in enumerate(sites):
        if items and _targets_covered(state, sub, params, items):
            break  # 瀑布早停：前站找齐目标集，后面的站不查
        if time.time() > deadline:
            errors.append(f"资源站「{site['name']}」本轮没来得及查，下轮继续")
            continue
        found, errs = _fetch_site_source(sub, state, params, site, fetcher,
                                         min(deadline, time.time() + 20))
        items.extend(found)
        errors.extend(errs)
    return items, errors


# ---------------------------------------------------------------- 库存核对与防重账本
# 吸收老版机制：先核 TTD 的 Emby 库存再找资源；转存留账本防重复。
# 接口异常一律回退现有逻辑，不报错、不阻塞检查。

# 真实接口（对齐老版底层逻辑，自己实现）：先列库存服务器，再分页列作品
# 按标题/别名匹配，最后按作品 key 查本季 present/missing。
# 0.4.5 以前猜的 /api/media/inventory 等路径不存在，库存从未生效，
# 已收只能按提交数估算——这是与影视库对不上的根因。
INVENTORY_TTL = 6 * 3600


def _inventory_rows(data, out=None, depth=0):
    """兼容旧形状的库存行解析（测试/回退用）。"""
    out = [] if out is None else out
    if depth > 4:
        return out
    if isinstance(data, list):
        for item in data:
            _inventory_rows(item, out, depth + 1)
    elif isinstance(data, dict):
        title = _clean_text(data.get("title") or data.get("name") or data.get("show_title"))
        eps_raw = data.get("episodes") or data.get("owned_eps") or data.get("episode_numbers")
        if title and isinstance(eps_raw, list):
            eps = []
            for e in eps_raw:
                v = e.get("ep") or e.get("episode") or e.get("episode_number") or e.get("index") if isinstance(e, dict) else e
                if str(v or "").isdigit() and int(v) > 0:
                    eps.append(int(v))
            season = data.get("season") or data.get("season_number") or 0
            out.append({"title": title, "season": int(season) if str(season).isdigit() else 0,
                        "eps": sorted(set(eps))})
        for key in ("items", "shows", "data", "inventory", "results", "list"):
            if key in data:
                _inventory_rows(data[key], out, depth + 1)
    return out


def _title_core(value):
    """去掉【】括号里的译名差异部分，留核心标题做模糊匹配。"""
    text = re.sub(r"[【\[（(][^】\]）)]*[】\]）)]", "", str(value or ""))
    return normalize_title(text)


def _bigrams(text):
    return {text[i:i + 2] for i in range(len(text) - 1)} if len(text) > 1 else {text} if text else set()


def _title_similarity(a, b):
    """译名不同也能匹配：核心标题二元组重合度（循环利息 vs 分期还款）。"""
    ca, cb = _title_core(a), _title_core(b)
    if not ca or not cb:
        return 0.0
    if ca == cb or ca in cb or cb in ca:
        return 1.0
    ba, bb = _bigrams(ca), _bigrams(cb)
    if not ba or not bb:
        return 0.0
    return len(ba & bb) / min(len(ba), len(bb))


def _work_names(row):
    names = [row.get("title"), row.get("name"), row.get("original_title")]
    aliases = row.get("aliases")
    if isinstance(aliases, list):
        names += [a if isinstance(a, str) else (a or {}).get("title") or (a or {}).get("name")
                  for a in aliases]
    return [n for n in names if n]


def _match_work(sub, works):
    """按标题/关键词/别名精确匹配，译名不同时模糊唯一匹配（不确定不乱猜）。"""
    wanted = [sub.get("title"), sub.get("keyword")] + list(sub.get("aliases") or [])
    wanted_norm = {normalize_title(w) for w in wanted if w}
    for row in works:
        if wanted_norm & {normalize_title(n) for n in _work_names(row)}:
            return row
    if sub.get("inventory_key"):
        for row in works:
            if str(row.get("key") or "") == str(sub["inventory_key"]):
                return row
    scored = []
    for row in works:
        score = max((_title_similarity(w, n) for w in wanted for n in _work_names(row)),
                    default=0.0)
        if score >= 0.55:
            scored.append((score, row))
    scored.sort(key=lambda x: -x[0])
    if scored and (len(scored) == 1 or scored[0][0] - scored[1][0] >= 0.15):
        return scored[0][1]
    return None


def _gap_eps(data, season, offset=0):
    """解析 /gaps 返回：present/missing 集号（兼容季数组/单季对象）。"""
    if isinstance(data, dict) and isinstance(data.get("seasons"), (list, dict)):
        data = data["seasons"]
    row = None
    if isinstance(data, list):
        rows = [r for r in data if isinstance(r, dict)
                and str(r.get("season", r.get("season_number", season))) == str(season)]
        row = rows[0] if len(rows) == 1 else (data[0] if len(data) == 1 and isinstance(data[0], dict) else None)
    elif isinstance(data, dict):
        row = data[str(season)] if str(season) in data and isinstance(data[str(season)], dict) else data
    if not isinstance(row, dict):
        return None, None
    def nums(field):
        values = row.get(field, row.get(field + "_episodes"))
        if not isinstance(values, list):
            return None
        out = set()
        for v in values:
            n = v.get("ep") or v.get("episode") or v.get("episode_number") if isinstance(v, dict) else v
            if str(n or "").isdigit() and int(n) - offset > 0:
                out.add(int(n) - offset)
        return sorted(out)
    return nums("present"), nums("missing")


def _slim_work(row):
    """库存作品只留匹配需要的字段落盘；全字段缓存曾让状态文件膨胀、
    每次打开页面解析都慢（加载慢元凶之一）。"""
    if not isinstance(row, dict) or not row.get("key"):
        return None
    out = {"key": str(row["key"])[:200]}
    for k in ("title", "name", "original_title"):
        if row.get(k):
            out[k] = _clean_text(row[k], 200)
    aliases = row.get("aliases")
    if isinstance(aliases, list) and aliases:
        out["aliases"] = [_clean_text(a if isinstance(a, str)
                                      else (a or {}).get("title") or (a or {}).get("name"), 200)
                          for a in aliases[:10]]
        out["aliases"] = [a for a in out["aliases"] if a]
    return out


def _inventory_timeout(params):
    deadline = float(params.get("_fetch_deadline") or 0)
    if deadline:
        return max(0.5, min(2.5, deadline - time.time()))
    return 5


def fetch_inventory(state, params, caller=None):
    """读库存作品列表（缓存 6 小时含负缓存）；失败返回 [] 并记原因。"""
    cache = state.setdefault("inventory_cache", {}) if isinstance(state, dict) else {}
    if cache.get("ts") and _now() - int(cache["ts"]) < INVENTORY_TTL and "works" in cache:
        return cache.get("works") or []
    works, reason = [], ""
    call = caller or (lambda prm, path: ttd_call(prm, path,
                                                 timeout=_inventory_timeout(prm)))
    if str(params.get("token") or "").strip() or caller:
        try:
            data = call(params, "/api/media/inventory/servers")
            if isinstance(data, dict) and isinstance(data.get("data"), (dict, list)):
                data = data["data"]
            servers = data if isinstance(data, list) else (data or {}).get("servers") or (data or {}).get("items") or []
            servers = [r for r in servers if isinstance(r, dict) and (r.get("id") or r.get("server_id"))]
            if not servers:
                reason = "TTD 还没配置库存服务器（影视发现→库存管理）"
            else:
                server = servers[0]
                if len(servers) > 1 and params.get("inventory_server"):
                    server = next((r for r in servers
                                   if str(r.get("id") or r.get("server_id")) == str(params["inventory_server"])),
                                  server)
                sid = urllib.parse.quote(str(server.get("id") or server.get("server_id")), safe="")
                root_path = f"/api/media/inventory/servers/{sid}"
                token = None
                deadline = params.get("_fetch_deadline") or (time.time() + 25)
                for page in range(1, 31):  # 最多 3000 部，防超大库分页拖死心跳
                    if time.time() > deadline:
                        reason = "库存作品太多没查完，下轮继续核对"
                        break
                    data = call(params, root_path + f"/works?page={page}&page_size=100")
                    if isinstance(data, dict) and isinstance(data.get("data"), dict):
                        data = data["data"]
                    if not isinstance(data, dict) or data.get("error") or data.get("indexing"):
                        reason = "库存正在同步或接口异常，稍后再核对"
                        works = []
                        break
                    token = data.get("inventory_token", token)
                    rows = data.get("items") or data.get("works") or []
                    works.extend(w for w in (_slim_work(r) for r in rows) if w)
                    pages = (data.get("pagination") or {}).get("pages") or data.get("pages")
                    if (pages and page >= int(pages)) or (not pages and len(rows) < 100):
                        break
                cache.update(server_id=sid, root=root_path, token=token)
        except Exception as exc:
            reason = "库存接口读取失败：" + friendly_error(exc)
            works = []
    else:
        reason = "未填 TTD 令牌"
    cache.update(ts=_now(), works=works, reason=reason); cache.pop("items", None)
    return works


def _apply_inventory_result(state, sub, present, missing):
    """库存核对成功才写回并销账；失败路径不走这里，绝不撤账。"""
    present = sorted({int(e) for e in present or [] if int(e) > 0})
    missing = sorted({int(e) for e in missing or [] if int(e) > 0})
    if present and not (sub.get("owned_eps") or []) and present[0] > 1 \
            and not int(sub.get("gap_floor") or 0) \
            and not [e for e in missing if e < present[0]]:
        sub["gap_floor"] = present[0] - 1  # 首次只看到后面集，前面默认已有
    sub.update(inventory_eps=present, inventory_missing=missing,
               inventory_known=True, inventory_at=_now(), inventory_reason="")
    if present:
        sub["progress_top"] = max(int(sub.get("progress_top") or 0), present[-1])
    revoked = reconcile_ledger(sub)
    if revoked and state is not None:
        add_event(state, "check",
                  f"《{sub['title']}》第 {ep_ranges(revoked)} 集转存后一直没进库，"
                  "已挂回缺集会自动再补", sub["id"])
    return revoked


def refresh_inventory(state, params, subs=None, caller=None, force=False):
    """库存先行：检查前先核每部番库里实有集数，写回订阅三态字段。"""
    subs = subs if subs is not None else state.get("subscriptions") or []
    stale = [s for s in subs if force or not s.get("inventory_at")
             or _now() - int(s.get("inventory_at") or 0) >= INVENTORY_TTL]
    if not stale:
        return {"checked": 0, "known": sum(1 for s in subs if s.get("inventory_known"))}
    cache = state.get("inventory_cache") or {}
    call = caller or (lambda prm, path: ttd_call(prm, path,
                                                 timeout=_inventory_timeout(prm)))
    # 已知作品 key 时直接查集号，不再分页列全部作品（快很多、防超时）
    if caller is None and params.get("_inventory") is None and cache.get("root"):
        still = []
        for sub in stale:
            if not sub.get("inventory_key"):
                still.append(sub); continue
            try:
                args = {"key": sub["inventory_key"],
                        "season": int(sub.get("season") or 1)}
                if cache.get("token") is not None:
                    args["inventory_token"] = (json.dumps(cache["token"])
                                               if isinstance(cache["token"], list)
                                               else cache["token"])
                data = call(params, cache["root"] + "/gaps?"
                            + urllib.parse.urlencode(args))
                if isinstance(data, dict) and isinstance(data.get("data"), (dict, list)):
                    data = data["data"]
                present, missing = _gap_eps(data, sub.get("season") or 1,
                                            int(sub.get("ep_offset") or 0))
                if present is None:
                    raise ValueError("库存返回里没有集号")
                _apply_inventory_result(state, sub, present, missing)
            except Exception:
                still.append(sub)  # 直查失败回退列作品匹配
        stale = still
        if not stale:
            return {"checked": len(subs),
                    "known": sum(1 for x in subs if x.get("inventory_known"))}
    works = params["_inventory"] if params.get("_inventory") is not None and caller is None \
        else fetch_inventory(state, params, caller=caller)
    cache = state.get("inventory_cache") or {}
    reason = cache.get("reason") or ""
    known = 0
    for sub in stale:
        row = _match_work(sub, works) if works else None
        if row is None:
            sub["inventory_known"] = False
            sub["inventory_at"] = _now()
            sub["inventory_reason"] = reason or "库存里没匹配到这部番（译名可能不同）"
            continue
        present = missing = None
        if isinstance(row.get("present"), list) or isinstance(row.get("episodes"), list) or isinstance(row.get("eps"), list):
            present, missing = _gap_eps(row, sub.get("season") or 1,
                                        int(sub.get("ep_offset") or 0))
            if present is None:
                present = sorted({int(e) for e in row.get("episodes") or row.get("eps") or []
                                  if str(e).isdigit() and int(e) > 0})
        else:
            try:
                args = {"key": row.get("key"), "season": int(sub.get("season") or 1)}
                token = cache.get("token")
                if token is not None:
                    args["inventory_token"] = json.dumps(token) if isinstance(token, list) else token
                data = call(params, (cache.get("root") or "") + "/gaps?"
                            + urllib.parse.urlencode(args))
                if isinstance(data, dict) and isinstance(data.get("data"), (dict, list)):
                    data = data["data"]
                present, missing = _gap_eps(data, sub.get("season") or 1,
                                            int(sub.get("ep_offset") or 0))
            except Exception as exc:
                sub["inventory_known"] = False
                sub["inventory_at"] = _now()
                sub["inventory_reason"] = "库存集号读取失败：" + friendly_error(exc)
                continue
        if present is None:
            sub["inventory_known"] = False
            sub["inventory_at"] = _now()
            sub["inventory_reason"] = "库存返回里没有集号"
            continue
        _apply_inventory_result(state, sub, present, missing)
        sub["inventory_title"] = _clean_text(row.get("title") or row.get("name"), 200)
        sub["inventory_key"] = _clean_text(row.get("key"), 200)
        sub["inventory_reason"] = ""
        known += 1
        _prog = progress_of(sub, state)
        add_event(state, "check",
                  f"《{sub['title']}》库存核对：库里已有 {len(present)} 集"
                  + (f"，转存中待整理 {len(_prog['transferring'])} 集"
                     if _prog["transferring"] else "")
                  + (f"，还差 {len(_prog['gaps'])} 集没提交" if _prog["gaps"] else ""),
                  sub["id"])
    return {"checked": len(stale), "known": known}


def inventory_eps_for(sub, inventory):
    row = _match_work(sub, inventory or [])
    if row is None:
        return []
    if isinstance(row.get("eps"), list):
        return sorted(row["eps"])
    present, _ = _gap_eps(row, sub.get("season") or 1, int(sub.get("ep_offset") or 0))
    return present or []


def apply_inventory(state, sub, params, inventory=None):
    """核对一部番库存（只写库存字段，不再冒充已提交）；返回库里集数。"""
    if inventory is not None:
        eps = inventory_eps_for(sub, inventory)
        if inventory:
            _apply_inventory_result(state, sub, eps, sub.get("inventory_missing"))
        else:
            sub["inventory_known"] = False
            sub["inventory_at"] = _now()
        return len(eps)
    refresh_inventory(state, params, subs=[sub])
    return len(sub.get("inventory_eps") or [])


def _receipt_summary(result):
    if not isinstance(result, dict):
        return {}
    keep = {}
    for key in ("submitted_count", "task_id", "id", "status", "provider",
                "folder_id", "target_folder_id", "folder_path"):
        if result.get(key) not in (None, ""):
            keep[key] = str(result[key])[:200]
    return keep


def ledger_record(state, digest, status, sub_id="", ep=0, title="", storage=None, receipt=None):
    ledger = state.setdefault("transfer_ledger", {})
    entry = ledger.get(digest) or {}
    entry.update(status=status, sub_id=sub_id, ep=int(ep or 0),
                 title=_clean_text(title, 200), ts=_now(),
                 provider=(storage or {}).get("provider") or entry.get("provider") or "",
                 folder_id=str((storage or {}).get("folder_id") or entry.get("folder_id") or ""),
                 receipt=receipt if receipt is not None else entry.get("receipt") or {})
    ledger[digest] = entry
    if len(ledger) > 5000:
        for k in sorted(ledger, key=lambda k: ledger[k].get("ts") or 0)[:len(ledger) - 5000]:
            del ledger[k]
    return entry


def ledger_blocks(state, digest):
    """账本里已提交/已确认/结果不明的链接不再重发。"""
    entry = (state.get("transfer_ledger") or {}).get(digest) or {}
    return entry.get("status") in ("submitted", "confirmed", "unknown")


def _ambiguous_error(exc):
    text = str(exc).lower()
    return any(w in text for w in ("timeout", "timed out", "超时", "connection",
                                   "连接", "502", "503", "504", "eof", "reset"))


def verify_receipt(params, receipt, caller=None):
    """结果不明时先查 TTD 任务状态：返回 confirmed/failed/None（查不到）。"""
    task_id = (receipt or {}).get("task_id") or (receipt or {}).get("id") or ""
    if not task_id:
        return None
    for path in (f"/api/media/resources/tasks/{task_id}",
                 f"/api/media/tasks/{task_id}"):
        try:
            data = caller(params, path) if caller else ttd_call(params, path, timeout=5)
        except Exception:
            continue
        status = str((data or {}).get("status") or "").lower() if isinstance(data, dict) else ""
        if status in ("done", "success", "completed", "finished", "ok"):
            return "confirmed"
        if status in ("failed", "error", "cancelled", "canceled"):
            return "failed"
        if status:
            return None
    return None


def trial_site(site, params, fetcher=None):
    """资源站保存前试搜验证：能搜/能解析才算通过，失败给大白话原因。"""
    rows, pattern, err = search_one_site(site, "芙莉莲", params, fetcher,
                                         deadline=time.time() + 8)
    if rows:
        return {"ok": True, "pattern": pattern,
                "note": f"试搜通过：能搜到内容（第一部《{rows[0]['title']}》）"}
    return {"ok": False, "pattern": "",
            "note": "试搜没搜到内容" + (f"（{friendly_error(err)}）" if err else "")
                    + "，已先保存；检查时搜不到会走 RSS 备用，也可以编辑网址再试"}


# ---------------------------------------------------------------- 检查引擎

def _rss_sources(sub, params, sites=None):
    """这部番要查的全部 RSS 备用源：[(名称, 地址)]，含蜜柑专属自动补。"""
    keyword = sub.get("keyword") or sub["title"]
    sources = []
    feeds = list(sub.get("feeds") or [])
    if sub.get("feed_url") and sub["feed_url"] not in feeds:
        feeds.append(sub["feed_url"])
    if int(sub.get("mikan_id") or 0):
        mikan_feed = f"https://mikanani.me/RSS/Bangumi?bangumiId={int(sub['mikan_id'])}"
        if mikan_feed not in feeds:
            feeds.append(mikan_feed)
            sub["feeds"] = list(dict.fromkeys(feeds))[:20]
    for i, feed in enumerate(feeds):
        label = ("蜜柑专属RSS" if "mikanani.me/RSS/Bangumi" in feed
                 else f"RSS备用{'' if len(feeds) == 1 else i + 1}")
        sources.append((label, feed))
    if not int(sub.get("mikan_id") or 0):
        for site in sites or []:
            if site.get("id") == MIKAN_SITE_ID and site.get("enabled", True):
                sources.append(("RSS备用（蜜柑）", site_url(site, keyword)))
    for line in str(params.get("feeds") or "").splitlines():
        line = line.strip()
        if line:
            sources.append(("RSS备用（附加）",
                            line.replace("{keyword}", urllib.parse.quote(keyword))))
    return sources


def fetch_items(sub, params, fetcher=None, sites=None, state=None, phase="all", stats=None):
    """拉这部番的资源：资源站是主来源，RSS 是备用。

    phase="site" 只查资源站；phase="rss" 只查 RSS（这部番挂的多个 RSS
    + 蜜柑备用 + 设置附加 RSS）；phase="all" 两者都查。串行、单源失败隔离。
    """
    fetcher = fetcher or make_fetcher(params, timeout=5)
    keyword = sub.get("keyword") or sub["title"]
    items, errors = [], []
    if phase in ("all", "site") and state is not None:
        site_items, site_errors = site_items_for_sub(sub, state, params, fetcher, stats=stats)
        items.extend(site_items)
        errors.extend(site_errors)
    if phase in ("all", "rss"):
        sources = _rss_sources(sub, params, sites)
        if stats is not None:
            stats.setdefault("sources", []).extend(label for label, _ in sources)
        seen_urls = set()
        for source_index, (label, url) in enumerate(sources):
            if params.get("_fetch_deadline") and time.time() > params["_fetch_deadline"]:
                break
            if url in seen_urls:
                continue
            seen_urls.add(url)
            try:
                found = parse_feed(fetcher(url))
            except Exception as exc:
                errors.append(f"{label}读取失败：{friendly_error(exc)}")
                continue
            for item in found:
                item["source"] = label
                items.append(item)
    # 按链接去重合并（同链接多源只留先到的，资源站优先）
    deduped, seen = [], set()
    for item in items:
        key = link_hash(item["links"][0]) if item.get("links") else normalize_title(item["title"])
        if key in seen:
            continue
        seen.add(key)
        deduped.append(item)
    return deduped, errors


def check_diagnostics(sub, items, params, candidates, sources):
    """把本轮为什么转/没转说清，供卡片和追更记录直接展示。"""
    owned = (set(sub.get("owned_eps") or []) - _revoked_eps(sub)) | set(sub.get("inventory_eps") or [])
    counts = {"raw": len(items), "matched": 0, "no_link": 0, "title_mismatch": 0,
              "episode_unknown": 0, "owned": 0, "filtered": 0}
    for item in items:
        if not title_matches(sub, item.get("title") or ""):
            counts["title_mismatch"] += 1
            continue
        counts["matched"] += 1
        if not item.get("links"):
            counts["no_link"] += 1
            continue
        ep, _ = logical_episode(sub, item["title"], params)
        if ep is None:
            # 合集在默认规则下会被排除，单独说明，不误报成认不出集数。
            if re.search(r"[\[【]\s*\d{1,4}\s*[-~]\s*\d{1,4}", item["title"]) or "合集" in item["title"]:
                counts["filtered"] += 1
            else:
                counts["episode_unknown"] += 1
            continue
        if ep in owned:
            counts["owned"] += 1
            continue
        if score_release(item["title"], params, sub) is None:
            counts["filtered"] += 1
    source_text = "、".join(dict.fromkeys(sources or [])) or "没有可用来源"
    reasons = []
    if counts["filtered"]:
        reasons.append(f"{counts['filtered']} 条被全局选择排除（合集/排除词等）")
    if counts["owned"]:
        reasons.append(f"{counts['owned']} 条已经收过")
    if counts["no_link"]:
        reasons.append(f"{counts['no_link']} 条没有可转存链接")
    if counts["episode_unknown"]:
        reasons.append(f"{counts['episode_unknown']} 条认不出集数或不是本季")
    if counts["title_mismatch"]:
        reasons.append(f"{counts['title_mismatch']} 条不是这部番")
    if not counts["raw"]:
        conclusion = "所有来源都没找到资源，可能还没开播或站里暂时没收录"
    elif candidates:
        conclusion = "找到可转存集数：" + "、".join(str(x) for x in sorted(candidates))
    elif counts["matched"] and counts["owned"] and not counts["filtered"] and not counts["no_link"]:
        conclusion = "找到的都已经收过了"
    elif counts["matched"]:
        conclusion = "找到相关资源，但没有符合当前全局选择的单集"
    else:
        conclusion = "来源有返回，但没有匹配这部番的资源"
    summary = (f"查了 {len(set(sources or []))} 个来源（{source_text}），找到 {counts['raw']} 条，"
               f"其中这部番 {counts['matched']} 条；{conclusion}")
    if reasons:
        summary += "；" + "，".join(reasons)
    return {"sources": list(dict.fromkeys(sources or [])), "counts": counts,
            "candidate_eps": sorted(candidates), "summary": summary}


def check_subscription(state, sub, params, fetcher=None, submitter=None, dry_run=False, budget=None,
                       prefetched=None, enqueue_only=False):
    """检查一部番：找新集/缺集 -> 去重 -> 限速转存 -> 洗版（优先级最低）。
    budget 为全轮共享额度 {left, interval}，防补齐一次提交太多触发风控。"""
    submitter = submitter or submit_transfer
    params = effective_params(state, params, sub)
    limits = adaptive_limits(state, params)
    if budget is None:
        budget = {"left": limits["total"], "interval": limits["interval"], "submitted": 0}
    try:
        apply_inventory(state, sub, params)  # 库存先行：先核库里实有再检索
    except Exception:
        pass
    if int(sub.get("mikan_id") or 0):  # 蜜柑专属RSS常挂订阅，瀑布早停也不丢
        feed = f"https://mikanani.me/RSS/Bangumi?bangumiId={int(sub['mikan_id'])}"
        sub["feeds"] = list(dict.fromkeys((sub.get("feeds") or []) + [feed]))[:20]
    stats = {"sources": []}
    if prefetched is not None:
        # 后台分批已逐个来源查完，这里直接选源转存，不再联网检索
        items, errors, stats["sources"] = prefetched
    else:
        items, errors = fetch_items(sub, params, fetcher, sites=sites_view(state),
                                    state=state, phase="site", stats=stats)
        if items and _targets_covered(state, sub, params, items):
            rss_items, rss_errors = [], []  # 资源站已找齐，RSS备用不用查
        else:
            rss_items, rss_errors = fetch_items(sub, params, fetcher, sites=sites_view(state),
                                                state=state, phase="rss", stats=stats)
        errors.extend(rss_errors)
        seen_keys = {link_hash(i["links"][0]) if i.get("links") else normalize_title(i["title"])
                     for i in items}
        items = items + [i for i in rss_items
                         if (link_hash(i["links"][0]) if i.get("links")
                             else normalize_title(i["title"])) not in seen_keys]
    candidates = pick_candidates(sub, items, params)
    diagnostics = check_diagnostics(sub, items, params, candidates, stats.get("sources"))
    for err in errors:
        add_event(state, "error", f"《{sub['title']}》有个站这次查不了，已自动换站。", sub["id"], detail=err)
    if params.get("pick_mode") == "all":
        all_cands = pick_all_candidates(sub, items, params)
        wanted = [ep for ep in all_cands
                  if ep > progress_of(sub)["latest"] or params.get("fill_gaps", True)]
        candidates = {ep: all_cands[ep][0] for ep in wanted}
        extra = {ep: all_cands[ep][1:] for ep in wanted}
    else:
        wanted = wanted_episodes(sub, candidates, params)
        extra = {}
    washes = wash_candidates(sub, items, params)
    queue = [(ep, candidates[ep], False) for ep in wanted]
    queue += [(ep, washes[ep], True) for ep in sorted(washes)]
    storage = resolve_storage(state, sub, params)
    seen = set(state.get("seen_links") or [])
    done, washed, failed, skipped, queued_eps = [], [], [], [], []
    remaining = 0
    submitted_here = 0
    cooled = False
    sleep_fn = params.get("_sleep") or (time.sleep if submitter is submit_transfer else (lambda _: None))
    inflight_eps = {int(j.get("ep") or 0) for j in state.get("jobs") or []
                    if j.get("sub_id") == sub["id"] and j.get("status") == "pending"}
    inflight_eps |= {int(j.get("ep") or 0) for j in state.get("transfer_queue") or []
                     if j.get("sub_id") == sub["id"]}
    for idx, (ep, item, is_wash) in enumerate(queue):
        link = item["links"][0]
        digest = link_hash(link)
        # 防重四层：链接哈希 / 集号已提交或已入库 / 账本 / 在途任务
        if digest in seen or ledger_blocks(state, digest):
            skipped.append(ep)
            continue
        if not is_wash and (ep in inflight_eps or ep in (set(sub.get("owned_eps") or []) - _revoked_eps(sub))
                            or ep in set(sub.get("inventory_eps") or [])):
            skipped.append(ep)
            continue
        if dry_run:
            (washed if is_wash else done).append(ep)
            continue
        if enqueue_only:
            # 流水线：找到就入转存队列，查找立刻继续下一部，转存独立推进
            if _enqueue_transfer(state, sub, ep, item, storage, wash=is_wash):
                queued_eps.append(ep)
            else:
                skipped.append(ep)
            for more in extra.get(ep, []):
                if _enqueue_transfer(state, sub, ep, more, storage, wash=is_wash):
                    queued_eps.append(ep)
            continue
        if submitted_here >= limits["per_sub"] or budget["left"] <= 0:
            remaining += len(queue) - idx
            break
        if budget.get("batch_left") is not None and budget["batch_left"] <= 0:
            # 心跳小批次：本批最多提交 1 集，剩下的下分钟心跳继续，
            # 不能在心跳里 sleep 等间隔把插件占住（页面会排队堵死）
            remaining += len(queue) - idx
            break
        if budget.get("batch_left") is not None:
            if budget.get("batch_submitted"):
                if budget.get("deadline") and time.time() + budget["interval"] > budget["deadline"]:
                    remaining += len(queue) - idx
                    break
                sleep_fn(budget["interval"])  # 批内串行小间隔（老版约5秒落盘）
            budget["batch_left"] -= 1
            budget["batch_submitted"] = budget.get("batch_submitted", 0) + 1
        elif budget.get("submitted"):
            sleep_fn(budget["interval"])  # 提交之间留间隔，串行防风控
        budget["left"] -= 1
        budget["submitted"] = budget.get("submitted", 0) + 1
        submitted_here += 1
        ledger_record(state, digest, "submitted", sub["id"], ep, item["title"], storage)
        pace_record_submit(state)
        try:
            result = submitter(params, item["title"], link, storage)
        except Exception as exc:
            if is_already_exists(exc):
                # 502 任务已存在：更早已提交进 TTD，记已提交成功，不排队重试刷接口
                result = {"submitted_count": 1, "already_exists": True}
                ledger_record(state, digest, "confirmed", sub["id"], ep,
                              item["title"], storage, receipt=_receipt_summary(result))
                seen.add(digest)
                mark_submitted(sub, [ep])
                record_spec(sub, ep, item["title"], wash=is_wash)
                (washed if is_wash else done).append(ep)
                add_event(state, "transfer",
                          f"《{sub['title']}》第 {ep} 集 TTD 里已有任务，已记为提交成功（转存中待整理）",
                          sub["id"])
                continue
            ledger_record(state, digest,
                          "unknown" if _ambiguous_error(exc) else "failed",
                          sub["id"], ep, item["title"], storage)
            failed.append({"ep": ep, "error": friendly_error(exc)})
            add_event(state, "error",
                      f"《{sub['title']}》第 {ep} 集转存失败：{friendly_error(exc)}（详情：{_clean_text(exc, 200)}）",
                      sub["id"])
            _queue_retry(state, sub, ep, item, storage, str(exc), wash=is_wash)
            if is_rate_limited(exc):
                _note_rate_limit(state, exc, sub["id"])
                cooled = True
                remaining += len(queue) - idx - 1
                break
            continue
        ledger_record(state, digest, "confirmed", sub["id"], ep, item["title"],
                      storage, receipt=_receipt_summary(result))
        pace_record_success(state)
        seen.add(digest)
        rng = item.get("_range")
        add_eps = list(range(rng[0], rng[1] + 1)) if rng else [ep]
        mark_submitted(sub, add_eps)
        record_spec(sub, ep, item["title"], wash=is_wash)
        sub["last_episode_at"] = _now()
        if is_wash:
            washed.append(ep)
            add_event(state, "transfer",
                      f"《{sub['title']}》第 {ep} 集洗版完成：{item.get('_old_spec')}→{item.get('_new_spec')}"
                      f"（{item.get('_wash_reason')}）；只转存新版，旧文件没删", sub["id"])
        else:
            done.append(ep)
            add_event(state, "transfer",
                      f"《{sub['title']}》第 {ep} 集已转存到{PROVIDER_LABELS.get(storage['provider'], '')}"
                      f" TTD默认目录（选它因为：{pick_reason(item)}）", sub["id"])
        for more in extra.get(ep, []):
            more_digest = link_hash(more["links"][0])
            if more_digest in seen or ledger_blocks(state, more_digest):
                continue
            if submitted_here >= limits["per_sub"] or budget["left"] <= 0:
                remaining += 1
                continue
            if budget.get("batch_left") is not None and budget["batch_left"] <= 0:
                remaining += 1
                continue
            if budget.get("batch_left") is None:
                sleep_fn(budget["interval"])
            else:
                if budget.get("batch_submitted"):
                    sleep_fn(budget["interval"])
                budget["batch_left"] -= 1
                budget["batch_submitted"] = budget.get("batch_submitted", 0) + 1
            budget["left"] -= 1; budget["submitted"] += 1; submitted_here += 1
            ledger_record(state, more_digest, "submitted", sub["id"], ep, more["title"], storage)
            pace_record_submit(state)
            try:
                result = submitter(params, more["title"], more["links"][0], storage)
            except Exception as exc:
                ledger_record(state, more_digest,
                              "unknown" if _ambiguous_error(exc) else "failed",
                              sub["id"], ep, more["title"], storage)
                failed.append({"ep": ep, "error": friendly_error(exc)})
                _queue_retry(state, sub, ep, more, storage, str(exc))
                if is_rate_limited(exc):
                    _note_rate_limit(state, exc, sub["id"])
                    cooled = True
                    break
                continue
            ledger_record(state, more_digest, "confirmed", sub["id"], ep, more["title"],
                          storage, receipt=_receipt_summary(result))
            seen.add(more_digest)
            add_event(state, "transfer",
                      f"《{sub['title']}》第 {ep} 集另一个版本也已转存（{pick_reason(more)}）", sub["id"])
        if cooled:
            break
    state["seen_links"] = sorted(seen)[-5000:]
    sub["last_check"] = _now()
    sub["check_progress"] = ""
    # 来源换站等内部事只进记录详情，不上卡片吓用户
    sub["last_error"] = "；".join(f"第{f['ep']}集转存失败：{f['error']}" for f in failed)[:300]
    if enqueue_only:
        outcome = (f"找到 {len(queued_eps)} 集，已排队转存" if queued_eps else "没找到新集")
    else:
        outcome = (f"找到并转存 {len(done)} 集" if done else "没找到新集")
    if not done and skipped and not remaining and not failed:
        outcome = "要补的集都已在转存，整理好就进库，不用重复点"
    if washed:
        outcome += f"，换了 {len(washed)} 集更好的版本"
    if remaining and not enqueue_only:
        outcome += f"，还剩 {remaining} 集，{fill_eta_text(remaining, limits)}"
    if failed:
        outcome += f"，{len(failed)} 集没转成，会自动再试"
    if cooled:
        outcome += "，先休息 15 分钟防限流"
    sub["last_check_summary"] = outcome
    sub["search_state"] = "已找齐" if queued_eps or done else "已找完，没新集"
    add_event(state, "check", f"《{sub['title']}》{outcome}。", sub["id"],
              detail=diagnostics["summary"] + ("；" + "；".join(errors) if errors else ""))
    if check_finished(sub, params) and not remaining and not queued_eps:
        sub["finished"] = True
        sub["enabled"] = False
        add_event(state, "finished", f"《{sub['title']}》已收齐，自动停追", sub["id"])
    return {"sub_id": sub["id"], "title": sub["title"], "found": sorted(candidates),
            "transferred": done, "washed": washed, "remaining": remaining,
            "queued": queued_eps,
            "failed": failed, "skipped": skipped, "errors": errors,
            "diagnostics": diagnostics, "summary": sub["last_check_summary"]}


# ---------------------------------------------------------------- 转存队列（0.4.13 流水线）
# 参考老版并发模型：老版也不是真并行——心跳每分钟只做一类网络任务
# （库存/查找/转存/维护轮转），查找时选出的集进 jobs 队列、转存另轮
# 推进，队列持久化。我们对齐这个思路并交错得更细：单批心跳内
# 「提交1集→查一个来源→提交1集」交错，查找不等转存、转存不等查找；
# TTD 同插件任务串行下这是能做到的同时进行，页面两行分别显示。

TRANSFER_QUEUE_MAX = 1000


def _enqueue_transfer(state, sub, ep, item, storage, wash=False):
    """找到一集入转存队列。防重：同链接/同部同集（非洗版）不重复入队。"""
    link = item["links"][0]
    digest = link_hash(link)
    queue = state.setdefault("transfer_queue", [])
    if len(queue) >= TRANSFER_QUEUE_MAX:
        return False
    for j in queue:
        if link_hash(j.get("link") or "") == digest:
            return False
        if not wash and j.get("sub_id") == sub["id"] and int(j.get("ep") or 0) == ep \
                and not j.get("wash"):
            return False
    queue.append({"id": _uid("tq"), "sub_id": sub["id"], "ep": int(ep),
                  "title": item["title"], "link": link, "storage": storage,
                  "wash": bool(wash), "range": item.get("_range"),
                  "old_spec": item.get("_old_spec") or "",
                  "new_spec": item.get("_new_spec") or "",
                  "wash_reason": item.get("_wash_reason") or "",
                  "pick_reason": pick_reason(item), "created_at": _now()})
    # 本轮转存计数：队列从空到有才重置，已转数不清零免得卡片跳变
    if int(sub.get("transfer_total") or 0) <= int(sub.get("transfer_done") or 0):
        sub["transfer_done"] = 0
        sub["transfer_total"] = 0
    sub["transfer_total"] = int(sub.get("transfer_total") or 0) + 1
    state["pending_fill"] = len(queue)
    return True


def _transfer_window(state, limits):
    """单轮总量封顶：窗口内提交达上限先停，等续补间隔再开新窗口。"""
    win = state.setdefault("transfer_window", {})
    now = _now()
    if not win.get("start") or now - int(win["start"]) >= limits["refill"] \
            and int(win.get("count") or 0) >= limits["total"]:
        win.update(start=now, count=0, per_sub={})
    return win


def _pick_transfer(state, limits):
    """公平轮转：优先没超每部上限、且不是上一部刚交过的番，不饿死后面的。"""
    queue = state.get("transfer_queue") or []
    if not queue:
        return None
    win = _transfer_window(state, limits)
    if int(win.get("count") or 0) >= limits["total"]:
        return None
    per_sub = win.get("per_sub") or {}
    eligible = [j for j in queue
                if int(per_sub.get(j.get("sub_id")) or 0) < limits["per_sub"]]
    if not eligible:
        return None
    last = state.get("last_transfer_sub") or ""
    # 本轮交得最少的番优先（同数时避开刚交过的），多部轮着交不饿死
    return min(eligible, key=lambda j: (
        int(per_sub.get(j.get("sub_id")) or 0),
        1 if j.get("sub_id") == last else 0,
        queue.index(j)))


def submit_one_transfer(state, params, submitter=None):
    """从转存队列交一集。返回 True=交了一集（成功或失败都算推进）。"""
    submitter = submitter or submit_transfer
    eff = effective_params(state, params)
    limits = adaptive_limits(state, eff)
    if pace_blocked(state, eff):
        return False  # 已达每分钟安全上限，本批先停，下分钟心跳再交
    job = _pick_transfer(state, limits)
    if job is None:
        return False
    state["transfer_queue"].remove(job)
    subs = {s["id"]: s for s in state["subscriptions"]}
    sub = subs.get(job.get("sub_id"))
    win = _transfer_window(state, limits)
    win["count"] = int(win.get("count") or 0) + 1
    win.setdefault("per_sub", {})[job["sub_id"]] = \
        int(win["per_sub"].get(job["sub_id"]) or 0) + 1
    state["last_transfer_sub"] = job["sub_id"]
    state["pending_fill"] = len(state["transfer_queue"])
    digest = link_hash(job["link"])
    ep = int(job.get("ep") or 0)
    title = job["title"]
    storage = job.get("storage") or {}
    seen = set(state.get("seen_links") or [])
    if digest in seen or ledger_blocks(state, digest):
        return True  # 已交过，跳过不重复提交
    ledger_record(state, digest, "submitted", job["sub_id"], ep, title, storage)
    pace_record_submit(state)
    try:
        result = submitter(params, title, job["link"], storage)
    except Exception as exc:
        if is_already_exists(exc):
            result = {"submitted_count": 1, "already_exists": True}
        else:
            ledger_record(state, digest,
                          "unknown" if _ambiguous_error(exc) else "failed",
                          job["sub_id"], ep, title, storage)
            if sub:
                _queue_retry(state, sub, ep, {"title": title, "links": [job["link"]]},
                             storage, str(exc), wash=bool(job.get("wash")))
                add_event(state, "error",
                          f"《{sub['title']}》第 {ep} 集转存失败：{friendly_error(exc)}，会自动再试",
                          sub["id"])
            if is_rate_limited(exc):
                _note_rate_limit(state, exc, job.get("sub_id") or "")
            return True
    ledger_record(state, digest, "confirmed", job["sub_id"], ep, title,
                  storage, receipt=_receipt_summary(result))
    pace_record_success(state)
    seen.add(digest)
    state["seen_links"] = sorted(seen)[-5000:]
    if sub:
        rng = job.get("range")
        add_eps = list(range(rng[0], rng[1] + 1)) if rng else [ep]
        mark_submitted(sub, add_eps)
        record_spec(sub, ep, title, wash=bool(job.get("wash")))
        sub["last_episode_at"] = _now()
        sub["transfer_done"] = int(sub.get("transfer_done") or 0) + 1
        if job.get("wash"):
            add_event(state, "transfer",
                      f"《{sub['title']}》第 {ep} 集换了更好的版本"
                      f"（{job.get('old_spec')}→{job.get('new_spec')}）；只转存新版，旧文件没删",
                      sub["id"])
        else:
            add_event(state, "transfer",
                      f"《{sub['title']}》第 {ep} 集已转存到"
                      f"{PROVIDER_LABELS.get(storage.get('provider'), '')} TTD默认目录"
                      f"（选它因为：{job.get('pick_reason') or '符合全局选择'}）",
                      sub["id"])
    return True


def transfer_queue_view(state, params):
    queue = state.get("transfer_queue") or []
    limits = adaptive_limits(state, effective_params(state, params))
    return {"queued": len(queue),
            "eta_text": fill_eta_text(len(queue), limits) if queue else "",
            "progress_text": (f"转存队列：还剩 {len(queue)} 集，"
                              f"{fill_eta_text(len(queue), limits)}") if queue else ""}


def _queue_retry(state, sub, ep, item, storage, error, wash=False):
    for job in state["jobs"]:
        if job["sub_id"] == sub["id"] and job["ep"] == ep and job["status"] == "pending":
            job["attempts"] = int(job.get("attempts") or 0) + 1
            job["next_at"] = _now() + retry_delay(job["attempts"])
            job["error"] = friendly_error(error)
            job["link"] = item["links"][0]; job["title"] = item["title"]; job["wash"] = wash
            if job["attempts"] > MAX_RETRIES:
                job["status"] = "failed"
            return job
    job = {"id": _uid("job"), "sub_id": sub["id"], "ep": ep, "title": item["title"],
           "link": item["links"][0], "storage": storage, "attempts": 1,
           "next_at": _now() + retry_delay(1), "status": "pending",
           "error": friendly_error(error), "wash": wash, "created_at": _now()}
    state["jobs"].append(job)
    return job


def run_retries(state, params, submitter=None, force=False, budget=None):
    submitter = submitter or submit_transfer
    subs = {s["id"]: s for s in state["subscriptions"]}
    done = failed = 0
    limits = adaptive_limits(state, effective_params(state, params))
    if budget is None:
        budget = {"left": limits["total"], "interval": limits["interval"], "submitted": 0}
    sleep_fn = params.get("_sleep") or (time.sleep if submitter is submit_transfer else (lambda _: None))
    for job in state["jobs"]:
        if job["status"] != "pending":
            continue
        if not force and job["next_at"] > _now():
            continue
        sub = subs.get(job.get("sub_id"))
        if not sub and not job.get("rss_id"):
            job["status"] = "failed"
            continue
        digest = link_hash(job["link"])
        entry = (state.get("transfer_ledger") or {}).get(digest) or {}
        if entry.get("status") == "confirmed":
            job["status"] = "done"
            continue
        if budget["left"] <= 0:
            break
        if budget.get("batch_left") is not None and budget["batch_left"] <= 0:
            break  # 心跳小批次：本批提交额度用完，下分钟继续
        if budget.get("batch_left") is not None:
            if budget.get("batch_submitted"):
                sleep_fn(budget["interval"])
            budget["batch_left"] -= 1
            budget["batch_submitted"] = budget.get("batch_submitted", 0) + 1
        elif budget.get("submitted"):
            sleep_fn(budget["interval"])
        budget["left"] -= 1; budget["submitted"] = budget.get("submitted", 0) + 1
        if entry.get("status") == "unknown":
            verdict = verify_receipt(params, entry.get("receipt"))
            if verdict == "confirmed":
                ledger_record(state, digest, "confirmed", job.get("sub_id") or "",
                              job.get("ep") or 0, job["title"], job["storage"],
                              receipt=entry.get("receipt"))
                job["status"] = "done"
                if sub:
                    mark_submitted(sub, [job["ep"]])
                done += 1
                continue
            if verdict != "failed":
                job["next_at"] = _now() + 6 * 3600  # 查不清先不重发，6 小时后再核
                job["error"] = "上次转存结果不明，已先查询不重复提交"
                continue
            ledger_record(state, digest, "failed", job.get("sub_id") or "",
                          job.get("ep") or 0, job["title"], job["storage"])
        ledger_record(state, digest, "submitted", job.get("sub_id") or "",
                      job.get("ep") or 0, job["title"], job["storage"])
        pace_record_submit(state)
        try:
            result = submitter(params, job["title"], job["link"], job["storage"])
        except Exception as exc:
            if is_already_exists(exc):
                result = {"submitted_count": 1, "already_exists": True}
                ledger_record(state, digest, "confirmed", job.get("sub_id") or "",
                              job.get("ep") or 0, job["title"], job["storage"],
                              receipt=_receipt_summary(result))
                job["status"] = "done"
                if sub:
                    mark_submitted(sub, [job["ep"]])
                done += 1
                continue
            ledger_record(state, digest,
                          "unknown" if _ambiguous_error(exc) else "failed",
                          job.get("sub_id") or "", job.get("ep") or 0,
                          job["title"], job["storage"])
            job["attempts"] += 1
            job["error"] = friendly_error(exc)
            job["next_at"] = _now() + retry_delay(job["attempts"])
            if job["attempts"] > MAX_RETRIES:
                job["status"] = "failed"
                if sub:
                    add_event(state, "error", f"《{sub['title']}》第 {job['ep']} 集重试多次仍失败：{job['error']}", sub["id"])
                else:
                    add_event(state, "error", f"RSS监控重试多次仍失败：{job['title'][:60]}")
            failed += 1
            if is_rate_limited(exc):
                _note_rate_limit(state, exc, job.get("sub_id") or "")
                break
            continue
        ledger_record(state, digest, "confirmed", job.get("sub_id") or "",
                      job.get("ep") or 0, job["title"], job["storage"],
                      receipt=_receipt_summary(result))
        job["status"] = "done"
        if sub:
            mark_submitted(sub, [job["ep"]])
            record_spec(sub, job["ep"], job["title"], wash=bool(job.get("wash")))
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
            job["error"] = friendly_error(error)
            if job["attempts"] > MAX_RETRIES:
                job["status"] = "failed"
            return job
    job = {"id": _uid("job"), "sub_id": "", "rss_id": monitor["id"], "ep": 0,
           "title": item["title"], "link": item["links"][0], "link_hash": digest,
           "storage": storage, "attempts": 1, "next_at": _now() + retry_delay(1),
           "status": "pending", "error": friendly_error(error), "created_at": _now()}
    state["jobs"].append(job)
    return job


def check_rss_monitor(state, monitor, params, fetcher=None, submitter=None, dry_run=False, budget=None):
    """检查一条 RSS 监控：关键词过滤、链接哈希去重、自动转存。

    首次检查默认只把现有条目记为已见、不转存（transfer_existing 开才转）。
    """
    submitter = submitter or submit_transfer
    fetcher = fetcher or make_fetcher(params, timeout=10)
    result = {"rss_id": monitor["id"], "name": monitor["name"],
              "transferred": [], "failed": [], "recorded": 0, "error": ""}
    try:
        items = parse_feed(fetcher(monitor["url"]))
    except Exception as exc:
        result["error"] = friendly_error(exc)
        monitor["last_error"] = result["error"]
        monitor["last_status"] = "error"
        monitor["last_check"] = _now()
        add_event(state, "error", f"RSS监控「{monitor['name']}」读取失败：{result['error']}（详情：{_clean_text(exc, 200)}）")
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
        if digest in global_seen or ledger_blocks(state, digest):
            seen.add(digest)
            continue
        # RSS监控也受限速额度约束：以前这里不限速连发，有风控风险
        if budget is not None:
            if budget["left"] <= 0 or (budget.get("batch_left") is not None
                                       and budget["batch_left"] <= 0):
                result["remaining"] = result.get("remaining", 0) + 1
                continue
            sleep_fn = params.get("_sleep") or (time.sleep if submitter is submit_transfer else (lambda _: None))
            if budget.get("batch_left") is not None:
                if budget.get("batch_submitted"):
                    sleep_fn(budget["interval"])
                budget["batch_left"] -= 1
                budget["batch_submitted"] = budget.get("batch_submitted", 0) + 1
            elif budget.get("submitted"):
                sleep_fn(budget["interval"])
            budget["left"] -= 1
            budget["submitted"] = budget.get("submitted", 0) + 1
        ledger_record(state, digest, "submitted", "", 0, item["title"], storage)
        pace_record_submit(state)
        try:
            receipt_result = submitter(params, item["title"], link, storage)
        except Exception as exc:
            ledger_record(state, digest,
                          "unknown" if _ambiguous_error(exc) else "failed",
                          "", 0, item["title"], storage)
            result["failed"].append({"title": item["title"], "error": friendly_error(exc)})
            _queue_retry_rss(state, monitor, item, storage, str(exc))
            if is_rate_limited(exc):
                _note_rate_limit(state, exc)
                break
            continue
        ledger_record(state, digest, "confirmed", "", 0, item["title"],
                      storage, receipt=_receipt_summary(receipt_result))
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
    monitor["last_status"] = "ok"
    monitor["last_count"] = len(items)
    if first and result["recorded"]:
        add_event(state, "rss", f"RSS监控「{monitor['name']}」首次检查，已记录现有 {result['recorded']} 条（不转存），之后的新条目会自动转存")
    return result


# ---------------------------------------------------------------- 异步检查任务
# 页面动作只有 15 秒上限，串行查 7 个来源必然超时被宿主杀（0.4.3 实机）。
# 改法：页面只登记任务立即返回，心跳（每分钟）分批推进：每批查一个来源，
# 进度落盘，页面刷新/自动轮询能看到「检查中：已查 X/Y 来源」。

TASK_STALE_SECONDS = 900  # 任务 15 分钟没推进视为卡死，可重新登记不锁死


def _task_active(task):
    return bool(task) and task.get("status") in ("queued", "running")


def enqueue_check(state, only_id="", reason="manual", force_retries=False):
    """登记检查。每张卡只查自己：已有任务在跑时，本卡进队列排队，
    不再返回别人的任务（点了芙莉莲、动的却是循环利息就是这么来的）。"""
    task = state.get("check_task")
    queue = state.setdefault("check_queue", [])
    if _task_active(task):
        if _now() - int(task.get("updated_at") or task.get("created_at") or 0) < TASK_STALE_SECONDS:
            if only_id:
                if only_id in (task.get("sub_ids") or []):
                    ahead = max(0, (task["sub_ids"].index(only_id) - int(task.get("sub_pos") or 0)))
                    return task, False, (f"这部已经在检查了，前面还有 {ahead} 部" if ahead
                                         else "这部正在检查，看卡片上的进度")
                if only_id not in queue:
                    queue.append(only_id)
                ahead = max(0, len(task.get("sub_ids") or []) - int(task.get("sub_pos") or 0)) + queue.index(only_id)
                sub = next((x for x in state["subscriptions"] if x["id"] == only_id), None)
                if sub:
                    sub["check_progress"] = f"排队中，前面还有 {ahead} 部"
                return task, False, f"已排队，前面还有 {ahead} 部，轮到会自动查这部"
            return task, False, "已经在检查了，看卡片上的进度，不用重复点"
        add_event(state, "error", "上次检查长时间没进展，已重新开始")
        for sub in state["subscriptions"]:
            sub["check_progress"] = ""
        queue.clear()
    if only_id:
        subs = [s for s in state["subscriptions"] if s["id"] == only_id]
        for job in state.get("jobs", []):
            if job.get("sub_id") == only_id and job["status"] == "pending":
                job["next_at"] = 0
    else:
        # 很多追番调度（0.4.13）：今天放送的优先，其次最久没查的；
        # 已收齐的降频到一周查一次，不占查找队列。公平轮转不饿死。
        today_wd = time.gmtime(_now() + 8 * 3600).tm_wday + 1  # 周一=1..周日=7
        def _due(s):
            if not s.get("enabled") or s.get("finished") or s.get("archived"):
                return False
            if progress_of(s, state)["complete"]:
                return _now() - int(s.get("last_check") or 0) >= 7 * 86400
            return True
        subs = [s for s in state["subscriptions"] if _due(s)]
        subs.sort(key=lambda x: (0 if int(x.get("air_weekday") or 0) == today_wd else 1,
                                 int(x.get("last_check") or 0)))
    task = {
        "id": _uid("task"), "only_id": only_id, "reason": reason,
        "status": "queued", "phase": "subs",
        "created_at": _now(), "updated_at": _now(), "finished_at": 0,
        "sub_ids": [s["id"] for s in subs], "sub_pos": 0,
        "sources": None, "source_pos": 0, "items": [], "errors": [],
        "source_labels": [], "results": [], "rss_results": [],
        "monitor_pos": 0, "budget_left": None, "submitted": 0, "sub_submitted": 0, "sub_washed": 0,
        "force_retries": bool(force_retries),
        "summary": "", "progress_text": "排队中，马上开始…",
    }
    state["check_task"] = task
    for i, sub in enumerate(subs):
        sub["check_progress"] = "排队中，马上开始…" if i == 0 else f"排队中，前面还有 {i} 部"
    if int(state.get("cooldown_until") or 0) > _now():
        mins = max(1, (int(state["cooldown_until"]) - _now()) // 60)
        return task, True, f"已排队，先休息 {mins} 分钟防限流，到点自动查"
    if only_id and subs:
        return task, True, f"正在检查《{subs[0]['title']}》，看这张卡上的进度"
    return task, True, "正在检查，看卡片上的进度"


def _task_source_plan(state, sub, params):
    """站点瀑布计划：蜜柑→蜜柑专属RSS→动漫花园→ACG.RIP镜像站→Nyaa→
    ACG.RIP→自加站→其他RSS备用。前站目标集找齐就停，无效才下一站
    （advance_check_task 每查完一个来源就判早停）。"""
    cooled = state.get("source_cooldowns") or {}
    plan = []
    sites = enabled_sites(state)
    rss = _rss_sources(sub, params, sites_view(state))
    mikan_rss = [(label, url) for label, url in rss if "蜜柑" in label]
    other_rss = [(label, url) for label, url in rss if "蜜柑" not in label]
    # 编号已知时蜜柑专属 RSS 最准最快，放最前面；找齐就早停不搜站
    if int(sub.get("mikan_id") or 0):
        for label, url in mikan_rss:
            if int(cooled.get(label) or 0) <= _now():
                plan.append({"kind": "rss", "label": label, "url": url})
        mikan_rss = []
    for site in sites:
        if int(cooled.get(site["name"]) or 0) <= _now():
            plan.append({"kind": "site", "label": site["name"], "site": site})
        if site.get("id") == MIKAN_SITE_ID:
            for label, url in mikan_rss:
                if int(cooled.get(label) or 0) <= _now():
                    plan.append({"kind": "rss", "label": label, "url": url})
    if not any(s.get("id") == MIKAN_SITE_ID for s in sites):
        for label, url in mikan_rss:
            if int(cooled.get(label) or 0) <= _now():
                plan.append({"kind": "rss", "label": label, "url": url})
    for label, url in other_rss:
        if int(cooled.get(label) or 0) <= _now():
            plan.append({"kind": "rss", "label": label, "url": url})
    return plan

def _targets_covered(state, sub, params, items):
    """按集早停判定：每个目标集都命中核心条件才整轮停。

    只命中备选（如要4K只找到1080）的集继续查其他来源，查完没有
    更好的才用备选（pick_candidates 阶梯打分保证1080优先于720）。
    """
    targets = target_episodes(sub, state)
    if not targets:
        return True
    eff = effective_params(state, params, sub)
    found = pick_candidates(sub, _dedupe_items(items), eff)
    return all(ep in found and core_satisfied(found[ep]["title"], eff, sub)
               for ep in targets)


def early_stop_note(state, sub, params, items, sources_checked, sources_total):
    """记录每集在哪命中、为何停/为何降级，大白话进追更记录。"""
    targets = target_episodes(sub, state)
    if not targets:
        return ""
    eff = effective_params(state, params, sub)
    found = pick_candidates(sub, _dedupe_items(items), eff)
    ladder = quality_ladder(eff)
    parts = []
    for ep in targets:
        item = found.get(ep)
        if not item:
            parts.append(f"第{ep}集没找到")
            continue
        spec = spec_text(spec_of(item["title"]))
        src = item.get("source") or "RSS备用"
        if core_satisfied(item["title"], eff, sub):
            parts.append(f"第{ep}集在{src}命中{spec}，够好了不再查其他站")
        elif spec_of(item["title"])["quality"] and spec_of(item["title"])["quality"] < ladder[0]:
            parts.append(f"第{ep}集查完没有{ladder[0]}P，用{src}的{spec}（降级）")
        else:
            parts.append(f"第{ep}集用{src}的{spec}（查完来源后的备选）")
    if sources_checked < sources_total:
        parts.append(f"已查{sources_checked}/{sources_total}个来源就停了，省时间防风控")
    return "；".join(parts)


def _dedupe_items(items):
    deduped, seen = [], set()
    for item in items:
        key = link_hash(item["links"][0]) if item.get("links") else normalize_title(item["title"])
        if key in seen:
            continue
        seen.add(key)
        deduped.append(item)
    return deduped


BATCH_SECONDS = 10  # 心跳单批封顶秒数：TTD 同一插件任务串行不重叠，
# 心跳占太久页面动作就排队报「插件正在运行或排队」（0.4.4 实机卡住根因：
# 单批预算 100 秒 + 页面每 5 秒轮询排队堆积，心跳触发还会被跳过）。


def advance_check_task(state, params, context=None, fetcher=None, submitter=None,
                       time_budget=BATCH_SECONDS):
    """心跳推进流水线（0.4.13）：查找与转存交错同时进行。

    单批封顶约 10 秒：交一集转存→查一个来源→再交一集，提交间隔
    期间不干等、拿来查找；查找找到集就入转存队列立刻查下一部，
    转存队列独立按限速节奏推进。没有查找任务时只推进转存队列。
    步步落盘，重启续跑。返回任务 dict；没活时返回 None。
    """
    task = state.get("check_task")
    deadline = time.time() + time_budget
    params = {**params, "_fetch_deadline": deadline}
    fetcher = fetcher or make_fetcher(params, timeout=2.5)
    limits0 = adaptive_limits(state, effective_params(state, params))
    sleep_fn = params.get("_sleep") or (time.sleep if submitter is None
                                        or submitter is submit_transfer
                                        else (lambda _: None))
    cooled = int(state.get("cooldown_until") or 0) > _now() and not params.get("_force")
    if not _task_active(task):
        if not state.get("transfer_queue") or cooled:
            return None
        # 只剩转存队列：本批按速度档交几集，间隔串行
        done_n = 0
        while done_n < limits0["batch"] and time.time() < deadline:
            if done_n:
                wait = min(limits0["interval"], max(0, deadline - time.time()))
                if wait <= 0:
                    break
                sleep_fn(wait)
            if not submit_one_transfer(state, params, submitter):
                break
            done_n += 1
            if int(state.get("cooldown_until") or 0) > _now():
                break
        state["pending_fill"] = len(state.get("transfer_queue") or [])
        if context:
            save_state(state, context)
        return {"status": "transferring",
                "progress_text": transfer_queue_view(state, params)["progress_text"]}
    task["status"] = "running"
    limits = adaptive_limits(state, effective_params(state, params))
    if task.get("budget_left") is None:
        task["budget_left"] = limits["total"]
    budget = {"left": int(task["budget_left"]), "interval": limits["interval"],
              "submitted": int(task.get("submitted") or 0),
              "batch_left": limits["batch"], "batch_submitted": 0,
              "deadline": deadline}
    subs = {s["id"]: s for s in state["subscriptions"]}

    def persist():
        task["budget_left"] = budget["left"]
        task["submitted"] = budget.get("submitted", 0)
        task["updated_at"] = _now()
        if context:
            save_state(state, context)

    next_submit_at = 0.0
    while time.time() < deadline:
        # 流水线交错：转存到点先交一集，再去查找；间隔期间查找不干等
        if (state.get("transfer_queue") and budget["batch_left"] > 0
                and not cooled and time.time() >= next_submit_at):
            if submit_one_transfer(state, params, submitter):
                budget["batch_left"] -= 1
                budget["batch_submitted"] += 1
                budget["submitted"] += 1
                next_submit_at = time.time() + limits["interval"]
                task["progress_text"] = (
                    f"查找和转存同时进行中：转存还剩 "
                    f"{len(state['transfer_queue'])} 集")
                persist()
                if int(state.get("cooldown_until") or 0) > _now():
                    cooled = True
                continue
        if task["phase"] == "subs":
            if task["sub_pos"] >= len(task["sub_ids"]):
                task["phase"] = "retries" if task.get("only_id") else "rss"
                persist()
                continue
            sub = subs.get(task["sub_ids"][task["sub_pos"]])
            if sub is None:  # 检查途中被删了，跳过不锁死
                task["sub_pos"] += 1
                task["sources"] = None
                persist()
                continue
            if task["sources"] is None:
                try:
                    refresh_inventory(state, params, subs=[sub])  # 库存先行再检索
                except Exception:
                    pass
                task["sources"] = _task_source_plan(state, sub, params)
                task["source_pos"] = 0
                task["items"] = []
                task["errors"] = []
                task["source_labels"] = [s["label"] for s in task["sources"]]
                sub["check_progress"] = f"正在查{task['sources'][0]['label']}…" if task["sources"] else "正在找集…"
                task["progress_text"] = f"正在查《{sub['title']}》…"
                persist()
                continue
            if task["source_pos"] < len(task["sources"]):
                source = task["sources"][task["source_pos"]]
                if task["items"] and _targets_covered(state, sub, params, task["items"]):
                    # 瀑布早停：前站目标集每集都核心命中，后面的站不查了
                    task["early_stop"] = early_stop_note(
                        state, sub, params, task["items"],
                        task["source_pos"], len(task["sources"]))
                    task["source_pos"] = len(task["sources"])
                    sub["check_progress"] = "找到了，正在转存…"
                    persist()
                    continue
                try:
                    if source["kind"] == "site":
                        found, errs = _fetch_site_source(
                            sub, state, params, source["site"], fetcher, deadline)
                    else:
                        found = parse_feed(fetcher(source["url"]))
                        for item in found:
                            item["source"] = source["label"]
                        errs = []
                except Exception as exc:  # 单来源失败隔离，不拖死整轮
                    found = []
                    errs = [f"{source['label']}读取失败：{friendly_error(exc)}"]
                    if is_rate_limited(exc):
                        # 来源级 429（如 Nyaa）：只停这个来源 30 分钟，其他来源继续，
                        # 不再整轮冷却；TTD/115 转存 429 才全局冷却
                        state.setdefault("source_cooldowns", {})[source["label"]] = _now() + 1800
                        errs = [f"{source['label']}请求太频繁被限流（429），这个来源先停 30 分钟，其他来源继续查"]
                        add_event(state, "error", errs[0], sub["id"])
                if any(is_rate_limited(e) for e in errs):
                    state.setdefault("source_cooldowns", {})[source["label"]] = _now() + 1800
                    errs = [f"{source['label']}请求太频繁被限流（429），这个来源先停 30 分钟，其他来源继续查"]
                task["items"] = (task["items"] + found)[:600]
                task["errors"].extend(errs)
                task["source_pos"] += 1
                nxt = (task["sources"][task["source_pos"]]["label"]
                       if task["source_pos"] < len(task["sources"]) else "")
                sub["check_progress"] = (f"正在查{nxt}…（{task['source_pos'] + 1}/{len(task['sources'])}）"
                                         if nxt else "查完了，正在挑合适的集…")
                task["progress_text"] = f"正在查《{sub['title']}》…"
                persist()
                if int(state.get("cooldown_until") or 0) > _now():
                    break
                if time.time() >= deadline:
                    break  # 本批时间到，返回让页面动作插队，下分钟继续
                continue  # 0.4.14 查找不设防风控间隔，来源连着查
            # 来源查完：选源+限速转存（dry_run 语义与旧 check_all 一致）
            try:
                dry = not params.get("active", True) and not task.get("only_id")
                result = check_subscription(
                    state, sub, params, fetcher, submitter,
                    dry_run=dry, budget=budget, enqueue_only=not dry,
                    prefetched=(_dedupe_items(task["items"]), task["errors"],
                                task["source_labels"]))
            except Exception as exc:
                sub["check_progress"] = ""
                sub["last_error"] = friendly_error(exc)
                add_event(state, "error",
                          f"《{sub['title']}》检查出错：{friendly_error(exc)}（详情：{_clean_text(exc, 200)}）",
                          sub["id"])
                result = {"title": sub["title"], "transferred": [], "washed": [],
                          "queued": [], "remaining": 0, "summary": friendly_error(exc)}
            if task.get("early_stop"):
                add_event(state, "check", f"《{sub['title']}》早停：{task['early_stop']}", sub["id"])
                task["early_stop"] = ""
            queued_here = len(result.get("queued") or [])
            task["results"].append({"title": result["title"],
                                    "transferred": len(result.get("transferred") or []),
                                    "washed": len(result.get("washed") or []),
                                    "queued": queued_here,
                                    "remaining": int(result.get("remaining") or 0),
                                    "summary": result.get("summary") or ""})
            sub["check_progress"] = ""
            task["sub_pos"] += 1
            task["sub_submitted"] = 0
            task["sub_washed"] = 0
            task["sources"] = None
            task["items"] = []
            task["errors"] = []
            persist()
            continue  # 这部查完立刻查下一部，转存在交错中独立推进
        if task["phase"] == "rss":
            monitors = [m for m in normalize_rss_monitors(state.get("rss_monitors"))
                        if m.get("enabled")]
            state["rss_monitors"] = normalize_rss_monitors(state.get("rss_monitors"))
            if task["monitor_pos"] >= len(monitors):
                task["phase"] = "retries"
                persist()
                continue
            monitor = next((m for m in state["rss_monitors"]
                            if m["id"] == monitors[task["monitor_pos"]]["id"]), None)
            task["monitor_pos"] += 1
            if monitor is not None:
                try:
                    r = check_rss_monitor(state, monitor, params, fetcher, submitter,
                                          dry_run=not params.get("active", True),
                                          budget=budget)
                    task["rss_results"].append({"name": r["name"],
                                                "transferred": len(r["transferred"])})
                except Exception as exc:
                    add_event(state, "error",
                              f"RSS监控「{monitor['name']}」检查出错：{friendly_error(exc)}")
            persist()
            continue
        # 查找都做完了：本批剩余时间先交转存队列，交不完下分钟心跳继续
        # （转存队列独立推进，不拖住查找任务收尾）
        if state.get("transfer_queue") and budget["batch_left"] > 0 and not cooled:
            wait = next_submit_at - time.time()
            if wait > 0:
                if time.time() + wait >= deadline:
                    break
                sleep_fn(wait)
            continue
        # retries 阶段：失败队列（受同一限速额度）
        try:
            run_retries(state, params, submitter,
                        force=bool(task.get("only_id") or task.get("force_retries")),
                        budget=budget)
        except Exception as exc:
            add_event(state, "error", f"重试转存出错：{friendly_error(exc)}")
        _finish_check_task(state, task, params)
        persist()
        break
    persist()
    return task


def _finish_check_task(state, task, params):
    results = task.get("results") or []
    rss_results = task.get("rss_results") or []
    moved = sum(r.get("transferred", 0) for r in results)
    queued = sum(r.get("queued", 0) for r in results)
    washed = sum(r.get("washed", 0) for r in results)
    rss_moved = sum(r["transferred"] for r in rss_results)
    state["last_check"] = _now()
    state["pending_fill"] = len(state.get("transfer_queue") or [])
    if len(results) == 1:
        summary = f"《{results[0]['title']}》查找完成"
    else:
        summary = f"查找完成：共 {len(results)} 部"
    if queued:
        summary += f"，找到 {queued} 集排队转存"
    elif moved:
        summary += f"，转存 {moved} 集"
    elif results:
        summary += "，没找到新集"
    if washed:
        summary += f"，换了 {washed} 集更好的版本"
    if rss_moved:
        summary += f"，备用网址转存 {rss_moved} 条"
    if state["pending_fill"]:
        summary += (f"；转存还剩 {state['pending_fill']} 集，"
                    f"{fill_eta_text(state['pending_fill'], adaptive_limits(state, effective_params(state, params)))}")
    summary += "。"
    state["last_result"] = summary
    task["summary"] = summary
    task["progress_text"] = summary
    task["status"] = "done"
    task["phase"] = "done"
    task["finished_at"] = _now()
    task["items"] = []
    for sub in state["subscriptions"]:
        if sub["id"] in (task.get("sub_ids") or []):
            sub["check_progress"] = ""
    add_event(state, "check", summary)
    # 排队的下一张卡自动开查（每卡只查自己）
    queue = state.get("check_queue") or []
    while queue:
        nxt = queue.pop(0)
        if any(x["id"] == nxt for x in state["subscriptions"]):
            enqueue_check(state, only_id=nxt, reason="queued")
            break


def check_task_view(state):
    task = state.get("check_task")
    if not isinstance(task, dict):
        return None
    progress = task.get("progress_text") or ""
    ahead = 0
    if _task_active(task):
        ids = task.get("sub_ids") or []
        ahead = max(0, len(ids) - int(task.get("sub_pos") or 0) - 1) + len(state.get("check_queue") or [])
        idle = _now() - int(task.get("updated_at") or task.get("created_at") or _now())
        if idle > 120:
            progress += f"（等了 {idle // 60} 分钟，后台忙完会自动继续）"
    return {"id": task.get("id") or "", "status": task.get("status"),
            "progress_text": progress, "summary": task.get("summary") or "",
            "active": _task_active(task), "queue_ahead": ahead,
            "only_id": task.get("only_id") or "",
            "transfer_queued": len(state.get("transfer_queue") or []),
            "finished_at": int(task.get("finished_at") or 0)}


def check_all(state, params, fetcher=None, submitter=None, only_id=""):
    if int(state.get("cooldown_until") or 0) > _now() and not params.get("_force"):
        mins = max(1, (int(state["cooldown_until"]) - _now()) // 60)
        state["last_result"] = f"先休息 {mins} 分钟防限流，到点再查。"
        return {"results": [], "rss_results": [], "retries": {"done": 0, "failed": 0},
                "summary": state["last_result"]}
    limits = adaptive_limits(state, effective_params(state, params))
    budget = {"left": limits["total"], "interval": limits["interval"], "submitted": 0}
    if only_id:  # 立即检查：失败队列马上可重提，不被退避锁死（仍受限速额度）
        for job in state.get("jobs", []):
            if job.get("sub_id") == only_id and job["status"] == "pending":
                job["next_at"] = 0
    results = []
    subs = sorted(state["subscriptions"], key=lambda x: int(x.get("last_check") or 0))
    for sub in subs:  # 多部轮转公平：最久没查的先查
        if only_id and sub["id"] != only_id:
            continue
        if not sub.get("enabled") and not only_id:
            continue
        if sub.get("finished") and not only_id:
            continue
        if sub.get("archived") and not only_id:
            continue
        results.append(check_subscription(state, sub, params, fetcher, submitter,
                                          dry_run=not params.get("active", True) and not only_id,
                                          budget=budget))
        if int(state.get("cooldown_until") or 0) > _now():
            break
    rss_results = []
    if not only_id and int(state.get("cooldown_until") or 0) <= _now():
        state["rss_monitors"] = normalize_rss_monitors(state.get("rss_monitors"))
        for monitor in state["rss_monitors"]:
            if not monitor.get("enabled"):
                continue
            rss_results.append(check_rss_monitor(
                state, monitor, params, fetcher, submitter,
                dry_run=not params.get("active", True), budget=budget))
    retries = {"done": 0, "failed": 0}
    if int(state.get("cooldown_until") or 0) <= _now():
        retries = run_retries(state, params, submitter, force=bool(only_id), budget=budget)
    state["last_check"] = _now()
    state["pending_fill"] = sum(r.get("remaining", 0) for r in results)
    moved = sum(len(r["transferred"]) for r in results)
    washed = sum(len(r.get("washed", [])) for r in results)
    rss_moved = sum(len(r["transferred"]) for r in rss_results)
    state["last_result"] = f"检查 {len(results)} 部，转存 {moved} 集" + (f"，洗版 {washed} 集" if washed else "") + (f"；RSS监控转存 {rss_moved} 条" if rss_results else "")
    if state["pending_fill"]:
        state["last_result"] += (f"；排队补齐中，还剩 {state['pending_fill']} 集，"
                                 f"{fill_eta_text(state['pending_fill'], limits)}")
    if results and not moved and not washed:
        state["last_result"] += "，没找到新集"
    state["last_result"] += "。"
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
_T2S.update(dict(zip(
    "蓮傳說們這個來時間點開關門問聞響歡樂憶懷應慶戲槍鐵銀銅鋼鏡錄鎖鑰閃陽陰電霧靜顯風飛飯飲館馬驗驚體髮鳥鳳鶴鹽麥黃齊龜歲歷歸殘殺氣決沒淚滿漢滅滄漁潛潤潔濤濟濱瀧灣燈營爭爺爾牆壯奧奪奮妝婦媽嬌孫寧寶寵審寫寬尋導屬層岡嶺巔帥帶幫幹幾庫廟廠廣彈彌彎彙徹恆惡惱慘慣慮憂憑憐懶懼戶拋捨掃掛採揮損搖搗搶摯擊擋擔據擠擬擴擺擾攔攜攝敵數斂斬斷於昇晉暈暢暫曉書會朧條棄棟棲楊楓業極榮構槓樁樞標樸樹橋機橫檢櫃欄權殞毀",
    "莲传说们这个来时间点开关门问闻响欢乐忆怀应庆戏枪铁银铜钢镜录锁钥闪阳阴电雾静显风飞饭饮馆马验惊体发鸟凤鹤盐麦黄齐龟岁历归残杀气决没泪满汉灭沧渔潜润洁涛济滨泷湾灯营争爷尔墙壮奥夺奋妆妇妈娇孙宁宝宠审写宽寻导属层冈岭巅帅带帮干几库庙厂广弹弥弯汇彻恒恶恼惨惯虑忧凭怜懒惧户抛舍扫挂采挥损摇捣抢挚击挡担据挤拟扩摆扰拦携摄敌数敛斩断于升晋晕畅暂晓书会胧条弃栋栖杨枫业极荣构杠桩枢标朴树桥机横检柜栏权殒毁")))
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
    for seg in sorted(cores, key=len):
        add(seg)  # 短核心词先试：译名不同时「借出/魔力」比长组合更容易命中登记名
    if len(cores) >= 2:
        add("".join(cores))                # 去虚词全拼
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
    if kw == ti:
        return 1.0
    if kw in ti or ti in kw:
        # 子串命中但标题更长（如搜大主宰命中天命大主宰）不给满分，防排错第一
        return 0.7 + 0.3 * min(len(kw), len(ti)) / max(len(kw), len(ti))
    grams = {kw[i:i + 2] for i in range(len(kw) - 1)} or {kw}
    hit = sum(1 for g in grams if g in ti)
    return hit / len(grams)


def _season_from_title(title, default=1):
    """从标题认季号：第二季/S2/2nd Season/Season 2，认不出用 default。"""
    text = str(title or "")
    m = re.search(r"第([一二三四五六七八九十\d]+)[季期]", text)
    if m:
        return _cn_number(m.group(1)) or default
    m = re.search(r"(?i)\bS(\d{1,2})(?:E\d+)?\b", text) or \
        re.search(r"(?i)\b(\d)(?:st|nd|rd|th)\s+season\b", text) or \
        re.search(r"(?i)\bseason\s*(\d{1,2})\b", text)
    if m:
        return int(m.group(1))
    return default


def _canonical_title(title):
    """去重用标准番名：提取干净名 + 繁转简 + 去季后缀。

    实测重复根因：同一部番各站标题繁简不同（芙莉莲/芙莉蓮）、带英文
    别名/杂质前缀，归一化后对不上，一部番出四张卡。
    """
    name = extract_show_name(title, str(title or ""))
    name = _convert_script(name, _T2S)
    return normalize_title(name)


def _row_quality(row):
    """合并时挑哪张卡当主卡：有海报/有蜜柑编号/标题干净短/相关度高。"""
    title = str(row.get("title") or "")
    clean = 0 if re.search(r"[\[【\]】/]|代理|新番\]|[A-Za-z]{4,}", title) else 1
    return (1 if normalize_poster_url(row.get("poster")) else 0,
            1 if int(row.get("mikan_id") or 0) else 0,
            clean, row.get("score") or 0, -len(title))


_NON_ANIME_RE = re.compile(
    r"(?i)(?:^|[\[【(（「『\s·・\-])OST(?:$|[\]】)）」』\s·・\-:：])"
    r"|原声(?:带|集|音乐)?|soundtrack|サウンドトラック"
    r"|主题歌|片头曲|片尾曲|角色歌|插入歌|音乐专辑|单曲|drama\s*cd|广播剧"
    r"|(?:^|[\[【\s])OP(?:\s|单曲|主题)|(?:^|[\[【\s])ED(?:\s|单曲|主题)")


def _is_non_anime_row(row):
    """OST/音乐等非番剧卡过滤（0.4.17）：截图第三张「[OST] 葬送の…」
    无集数无海报占位，这类不是要追的番，不出卡。只看标题与样本
    的强标记，不误伤正片（正片标题不会带 OST/原声等词）。"""
    texts = [str(row.get("title") or "")] + [str(x) for x in (row.get("samples") or [])]
    return any(_NON_ANIME_RE.search(t) for t in texts)


def dedupe_search_results(rows):
    """搜索结果去重合并：一部番一张卡（不同季分开）。

    同蜜柑编号+同季、标准名相同+同季、或标准名互为前缀（杂质标题
    包着干净名）都合并；来源/备用源合并显示，海报取最好一张，
    无海报的重复卡不单独出现。
    """
    merged = []
    for row in rows or []:
        if _is_non_anime_row(row):
            continue
        row = dict(row)
        row["season"] = _season_from_title(row.get("title"), int(row.get("season") or 1))
        row["title"] = _convert_script(extract_show_name(row.get("title"), row.get("title")), _T2S)
        row["keyword"] = row.get("keyword") or row["title"]
        if normalize_title(row["keyword"]) != _canonical_title(row["title"]):
            row["keyword"] = row["title"]
        canon = _canonical_title(row["title"])
        target = None
        for old in merged:
            if old["season"] != row["season"]:
                continue
            old_canon = _canonical_title(old["title"])
            same_id = (int(old.get("mikan_id") or 0) and
                       int(old.get("mikan_id") or 0) == int(row.get("mikan_id") or 0))
            prefix = (min(len(canon), len(old_canon)) >= 4 and
                      (canon.startswith(old_canon) or old_canon.startswith(canon)))
            if same_id or canon == old_canon or prefix:
                target = old
                break
        if target is None:
            row["sources"] = list(dict.fromkeys(row.get("sources") or
                                                ([row["source"]] if row.get("source") else [])))
            merged.append(row)
            continue
        # 主卡取质量好的那张，字段互补
        if _row_quality(row) > _row_quality(target):
            keep = {k: target.get(k) for k in
                    ("sources", "feeds", "samples", "latest_ep", "poster", "mikan_id",
                     "episode_hash", "year", "total_eps", "air_weekday", "score")}
            target.update(row)
            for k, v in keep.items():
                if k in ("sources", "feeds", "samples"):
                    target[k] = list(dict.fromkeys((v or []) + (target.get(k) or [])))
                elif k in ("latest_ep", "score"):
                    target[k] = max(v or 0, target.get(k) or 0)
                else:
                    target[k] = target.get(k) or v
        else:
            target["latest_ep"] = max(target.get("latest_ep") or 0, row.get("latest_ep") or 0)
            target["score"] = max(target.get("score") or 0, row.get("score") or 0)
            target["poster"] = target.get("poster") or row.get("poster") or ""
            target["mikan_id"] = target.get("mikan_id") or row.get("mikan_id") or 0
            target["episode_hash"] = target.get("episode_hash") or row.get("episode_hash") or ""
            target["year"] = target.get("year") or row.get("year") or ""
            target["total_eps"] = target.get("total_eps") or row.get("total_eps") or 0
            target["air_weekday"] = target.get("air_weekday") or row.get("air_weekday") or 0
            target["feeds"] = list(dict.fromkeys((target.get("feeds") or []) + (row.get("feeds") or [])))
            target["samples"] = list(dict.fromkeys(
                (target.get("samples") or []) + (row.get("samples") or [])))[:3]
            target["sources"] = list(dict.fromkeys(
                (target.get("sources") or []) + (row.get("sources") or
                                                 ([row["source"]] if row.get("source") else []))))
        target["source"] = "、".join(target.get("sources") or [])
    for row in merged:
        row["source"] = "、".join(row.get("sources") or ([row["source"]] if row.get("source") else []))
    if any(re.search(r"[\u4e00-\u9fff]", r["title"]) for r in merged):
        # 有中文卡时，纯英文残名卡（Sousou 这类提取残留）不单独出现
        merged = [r for r in merged if re.search(r"[\u4e00-\u9fff]", r["title"])]
    return sorted(merged, key=lambda r: (-(r.get("score") or 0), -(r.get("latest_ep") or 0)))


def extract_show_name(title, fallback=""):
    """从发布标题提取番名：先剥字幕组前缀，再切集数/别名后缀。

    旧实现直接在第一个【/[处截断，「[组] 用【循环利息】…」会截成空名。
    """
    text = _clean_text(title)
    text = re.sub(r"★[^★]*★", " ", text)                            # ★01月新番★
    text = re.sub(r"^\s*[\[【][^\]】]*[\]】]\s*", "", text)      # 字幕组前缀
    text = re.sub(r"(?i)^\s*(?:1080p|720p|2160p|4k)\]?\s*[-–—]?\s*", "", text)  # 残留分辨率前缀
    # 残留杂质前缀：「代理商粤语]番名」「1月新番][番名 第二季][英文名」
    for _ in range(3):
        cleaned = re.sub(r"^[^\[【]{1,12}[\]】]\s*[\[【]?", "", text)
        if cleaned == text:
            break
        text = cleaned
    text = text.strip(" ]】[【")
    text = re.split(r"\s*[/|]\s*", text)[0]                       # 英文别名
    text = re.split(r"_[A-Za-z]", text)[0]                        # 番名_Sousou...
    text = re.sub(r"[\[【][^\]】]*$", "", text)                   # [合集/[01-10] 等尾巴
    text = re.sub(r"\s+[A-Za-z][A-Za-z0-9 .'-]*$", "", text)     # 尾巴英文别名
    text = re.sub(r"(?i)\s+(?:4k|2160p|1080p|720p)\s*$", "", text)  # 尾巴分辨率
    text = re.split(r"\s[-–—]\s*\d{1,4}\b", text)[0]             # - 07 集号
    text = re.sub(r"[\[【]\s*\d{1,4}\s*[\]】].*$", "", text)      # [07] 集号
    text = re.sub(r"[\[【(（][^\]】)）]*(?:1080|720|2160|4K|WebRip|HEVC|AAC|简|繁|字幕)[^\]】)）]*[\]】)）].*$",
                  "", text, flags=re.I)
    text = re.sub(r"\s*第\s*\d{1,4}\s*[集话話回]\s*$", "", text)
    text = re.sub(r"\s*第[一二三四五六七八九十\d]+[季期]\s*$", "", text)
    text = re.sub(r"(?i)\s*(?:season\s*\d+|s\d{1,2})\s*$", "", text)
    text = text.strip(" -–—·[【]】")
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
    if not params.get("_fetch_deadline"):
        params = {**params, "_fetch_deadline": time.time() + 6}
    fetcher = fetcher or make_fetcher(params, timeout=4)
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
            key = normalize_title(name) + f"#{season or 1}"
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
                    "poster": item.get("poster") or "", "year": "",
                    "mikan_id": item.get("mikan_id") or 0,
                    "episode_hash": item.get("episode_hash") or "",
                    "source": "RSS备用（蜜柑）", "feeds": [],
                }
            row["poster"] = row.get("poster") or item.get("poster") or ""
            row["mikan_id"] = row.get("mikan_id") or item.get("mikan_id") or 0
            row["episode_hash"] = row.get("episode_hash") or item.get("episode_hash") or ""
            row["score"] = max(row["score"], score)
            feed = MIKAN_TEMPLATE.format(keyword=urllib.parse.quote(variant))
            if feed not in row["feeds"]:
                row["feeds"].append(feed)
            row["latest_ep"] = max(row["latest_ep"], ep or 0)
            if len(row["samples"]) < 3 and item["title"][:120] not in row["samples"]:
                row["samples"].append(item["title"][:120])
        if found and max(r["score"] for r in found.values()) >= 0.5:
            break
    ranked = dedupe_search_results(list(found.values()))
    results = [r for r in ranked if r["score"] >= 0.12][:20] or ranked[:3]
    best = results[0]["score"] if results else 0
    suggestions = [v for v in variants if v not in tried][:6] if best < 0.5 else []
    return {"results": results, "suggestions": suggestions, "tried": tried}


# ---------------------------------------------------------------- 海报

def search_bangumi(keyword, params, fetcher=None):
    """Bangumi 发现兜底（老版发现页路子）：资源站/RSS都搜不到时，
    用 Bangumi 接口按名找番（中文名/海报/年份），点选后靠资源站+RSS追更。
    海报只走 lain.bgm.tv，不碰其他资料站。"""
    if not params.get("_fetch_deadline"):
        params = {**params, "_fetch_deadline": time.time() + 4}
    fetcher = fetcher or make_fetcher(params, timeout=3)
    rows = {}
    for kw in search_variants(keyword)[:2]:
        url = ("https://api.bgm.tv/search/subject/" + urllib.parse.quote(kw)
               + "?type=2&responseGroup=small&max_results=10")
        try:
            data = json.loads(fetcher(url))
        except Exception:
            continue
        for item in data.get("list") or []:
            name = _clean_text(item.get("name_cn") or item.get("name"))
            if not name:
                continue
            score = _relevance(keyword, name)
            if score < 0.3:
                continue
            images = item.get("images") or {}
            poster = normalize_poster_url(images.get("large") or images.get("common")
                                          or images.get("medium") or "")
            season_m = re.search(r"第([一二三四五六七八九十\d]+)[季期]", name)
            season = _cn_number(season_m.group(1)) if season_m else 1
            k = normalize_title(name) + f"#{season or 1}"
            if k not in rows:
                rows[k] = {"title": name, "season": season or 1, "latest_ep": 0,
                           "feed_url": "", "feeds": [], "keyword": name,
                           "samples": [], "score": score, "poster": poster,
                           "year": str(item.get("air_date") or "")[:4],
                           "mikan_id": 0, "episode_hash": "",
                           "source": "Bangumi发现（资源靠资源站/RSS追）"}
        if rows and max(r["score"] for r in rows.values()) >= 0.5:
            break
    return dedupe_search_results(list(rows.values()))[:10]


def fetch_poster(title, params, fetcher=None, cache=None):
    return fetch_poster_meta(title, params, fetcher, cache)["poster"]


POSTER_NEG_TTL = 6 * 3600      # 查不到 6 小时后重试，不再锁 7 天
POSTER_POS_TTL = 7 * 86400     # 查到缓存 7 天
_WEEKDAYS = {"星期一": 1, "星期二": 2, "星期三": 3, "星期四": 4,
             "星期五": 5, "星期六": 6, "星期日": 7, "星期天": 7}


def fetch_mikan_meta(mikan_id, params, fetcher=None):
    """按蜜柑编号直达封面（老版机制）：公开接口返回 coverUrl/星期/总集数。"""
    mikan_id = int(mikan_id or 0)
    if not mikan_id:
        return {}
    fetcher = fetcher or make_fetcher(params, timeout=5)
    try:
        data = json.loads(fetcher(f"https://mikanani.me/api/v1/bangumi/{mikan_id}"))
    except Exception:
        return {}
    if not isinstance(data, dict):
        return {}
    cover = str(data.get("coverUrl") or "")
    if cover.startswith("/"):
        cover = "https://mikanani.me" + cover
    total = data.get("totalEpisode") or data.get("total_episode") or 0
    return {
        "poster": normalize_poster_url(cover),
        "year": str(data.get("startDate") or "")[:4],
        "weekday": _WEEKDAYS.get(str(data.get("dayOfWeek") or ""), 0),
        "total_eps": int(total) if str(total).isdigit() else 0,
        "title": _clean_text(data.get("title")),
        "mikan_id": mikan_id,
        "source": "mikan",
    }


def fetch_episode_meta(episode_hash, params, fetcher=None):
    """拿磁链哈希开蜜柑单集公开页，认编号和封面（老版机制）。"""
    episode_hash = re.sub(r"[^A-Za-z0-9]", "", str(episode_hash or ""))
    if not episode_hash:
        return {}
    fetcher = fetcher or make_fetcher(params, timeout=5)
    try:
        body = fetcher(f"https://mikanani.me/Home/Episode/{episode_hash}")
    except Exception:
        return {}
    meta = {"mikan_id": mikan_id_from_url(body), "poster": "", "source": "mikan"}
    m = re.search(r'"coverUrl"\s*:\s*"([^"]+)"', body)
    if m:
        cover = m.group(1).replace("\\/", "/")
        if cover.startswith("/"):
            cover = "https://mikanani.me" + cover
        meta["poster"] = normalize_poster_url(cover)
    if not meta["poster"]:
        m = re.search(r"https?://(?:mikanani\.me|mikanime\.tv)/images/[^\"\s<>]+\.(?:jpe?g|png|webp)",
                      body, re.I)
        meta["poster"] = normalize_poster_url(m.group(0)) if m else ""
    return meta if (meta["mikan_id"] or meta["poster"]) else {}


def _poster_cache_get(cache, key):
    if cache is None or key not in cache:
        return None
    entry = cache[key] or {}
    ttl = POSTER_POS_TTL if entry.get("poster") else POSTER_NEG_TTL
    if _now() - int(entry.get("ts") or 0) < ttl:
        return {"poster": normalize_poster_url(entry.get("poster")),
                "year": entry.get("year") or "",
                "weekday": int(entry.get("weekday") or 0),
                "total_eps": int(entry.get("total_eps") or 0),
                "mikan_id": int(entry.get("mikan_id") or 0),
                "source": entry.get("source") or ""}
    return None


def _poster_cache_put(cache, key, meta):
    if cache is not None:
        cache[key] = {"poster": meta.get("poster") or "", "year": meta.get("year") or "",
                      "weekday": int(meta.get("weekday") or 0),
                      "total_eps": int(meta.get("total_eps") or 0),
                      "mikan_id": int(meta.get("mikan_id") or 0),
                      "source": meta.get("source") or "", "ts": _now()}


def fetch_poster_meta(title, params, fetcher=None, cache=None, mikan_id=0, episode_hash="", season=1):
    """找海报：蜜柑编号直达优先，单集页识别其次，Bangumi 按名兜底。

    海报只走蜜柑/Bangumi，不走其他资料站；图链统一转 https 校验域名；
    查不到负缓存 6 小时。失败返回空海报不抛错。
    """
    title = _clean_text(title)
    mikan_id = int(mikan_id or 0)
    if not title and not mikan_id and not episode_hash:
        return {"poster": "", "year": "", "weekday": 0, "mikan_id": 0, "source": ""}
    season = int(season or 1)
    # 缓存按季分开：S1/S2 同名共用缓存会都拿到第一季海报（0.4.10 修）
    key = f"mikan:{mikan_id}" if mikan_id else f"{normalize_title(title)}#s{season}"
    cached = _poster_cache_get(cache, key)
    if cached is not None:
        # 负缓存不能挡住新线索：这次带了单集哈希/编号就重新认，
        # 否则一次超时毒化 6 小时（0.4.14 海报消失根因之一）
        if cached.get("poster") or not (episode_hash or mikan_id):
            return cached
    fetcher = fetcher or make_fetcher(params, timeout=3)
    meta = {}
    if mikan_id:
        meta = fetch_mikan_meta(mikan_id, params, fetcher)
    if not meta.get("poster") and episode_hash:
        ep = fetch_episode_meta(episode_hash, params, fetcher)
        if ep.get("mikan_id") and not mikan_id:
            mikan_id = ep["mikan_id"]
            meta = fetch_mikan_meta(mikan_id, params, fetcher) or ep
        elif ep.get("poster"):
            meta = ep
    fetch_failed = False
    if not meta.get("poster") and title:
        poster, year, weekday = "", "", 0
        _cn = "一二三四五六七八九十"
        season_title = f"{title} 第{_cn[season-1] if 1 <= season <= 10 else season}季" if season > 1 else title
        for kw in ([season_title] if season > 1 else []) + search_variants(title)[:4]:
            url = ("https://api.bgm.tv/search/subject/" + urllib.parse.quote(kw)
                   + "?type=2&responseGroup=small&max_results=5")
            try:
                data = json.loads(fetcher(url))
            except Exception:
                fetch_failed = True
                continue
            best, best_score, best_year, best_wd = "", 0.0, "", 0
            for item in (data.get("list") or []):
                names = [item.get("name_cn") or "", item.get("name") or ""]
                score = max(_relevance(season_title, n) for n in names if n) if any(names) else 0
                cand_season = _season_from_title(names[0] or names[1], 1) if any(names) else 1
                if cand_season == season:
                    score += 0.3  # 同季优先，S2 不拿 S1 图
                elif season > 1:
                    score -= 0.5
                images = item.get("images") or {}
                img = normalize_poster_url(images.get("large") or images.get("common")
                                           or images.get("medium") or "")
                if img and score > best_score:
                    best, best_score = img, score
                    best_year = str(item.get("air_date") or "")[:4]
                    best_wd = int(item.get("air_weekday") or 0)
            if best and best_score >= 0.3:
                poster, year, weekday = best, best_year, best_wd
                break
        meta = {"poster": poster, "year": year, "weekday": weekday,
                "mikan_id": mikan_id, "source": "bangumi" if poster else ""}
    meta.setdefault("mikan_id", mikan_id)
    meta.setdefault("source", "")
    meta["poster"] = normalize_poster_url(meta.get("poster"))
    # 没找到海报时，只有「真查完了确实没有」才写负缓存；超时/网络
    # 失败不写，否则一次抖动锁 6 小时没海报（0.4.15 修）
    deadline = float(params.get("_fetch_deadline") or 0)
    timed_out = bool(deadline and time.time() > deadline - 0.5)
    if meta["poster"] or not (fetch_failed or timed_out):
        _poster_cache_put(cache, key, meta)
        if mikan_id and key != f"mikan:{mikan_id}":
            _poster_cache_put(cache, f"mikan:{mikan_id}", meta)
    return meta



def enrich_search_posters(results, state, params, budget=6.0):
    """给搜索结果前几张补分季海报，出卡必须带图（0.4.15）。

    0.4.14 回归根因：补图总封顶 2 秒，NAS 经代理时单集页→编号→
    封面串行链跑不完就放弃出占位字，还把没海报写进负缓存/搜索
    缓存毒化后续。现在：海报正缓存先秒填；每行只走一遍
    单集页→蜜柑编号封面→Bangumi 分季兜底（不重复请求）；
    多行并发，总预算默认 6 秒（页面动作 15 秒内，搜索已占的
    时间由调用方扣掉）；补到的海报写正缓存，下次秒出。
    """
    cache = state.setdefault("poster_cache", {})
    head = list(results or [])[:20]  # 所有卡片都要有图（0.4.17），不再只补前6张
    if not head:
        return results
    deadline = time.time() + max(0.5, budget)
    pparams = {**params, "_fetch_deadline": deadline}

    def prefill(row):
        row["poster"] = normalize_poster_url(row.get("poster"))
        if row["poster"]:
            return True
        # 已订阅同番同季海报直接复用（0.4.17）：S1 已在主页有图，
        # 搜索卡却要重新走 Bangumi 兜底，NAS 代理下失败就占位字
        for sub in state.get("subscriptions") or []:
            sp = normalize_poster_url(sub.get("poster"))
            if not sp:
                continue
            same_id = (int(row.get("mikan_id") or 0)
                       and int(sub.get("mikan_id") or 0) == int(row["mikan_id"]))
            same_show = (_canonical_title(sub.get("title")) == _canonical_title(row.get("title"))
                         and int(sub.get("season") or 1) == int(row.get("season") or 1))
            if same_id or same_show:
                row["poster"] = sp
                row["year"] = row.get("year") or sub.get("year") or ""
                if int(sub.get("mikan_id") or 0) and not int(row.get("mikan_id") or 0):
                    row["mikan_id"] = int(sub["mikan_id"])
                return True
        season = int(row.get("season") or 1)
        for key in (f"mikan:{int(row['mikan_id'])}" if int(row.get("mikan_id") or 0) else "",
                    f"{normalize_title(row.get('title'))}#s{season}"):
            if not key:
                continue
            hit = _poster_cache_get(cache, key)
            if hit and hit.get("poster"):
                row["poster"] = hit["poster"]
                row["year"] = row.get("year") or hit.get("year") or ""
                if hit.get("mikan_id") and not int(row.get("mikan_id") or 0):
                    row["mikan_id"] = int(hit["mikan_id"])
                return True
        return False

    def enrich(row):
        if prefill(row):
            pass
        else:
            if not int(row.get("mikan_id") or 0) and row.get("episode_hash"):
                ep = fetch_episode_meta(str(row["episode_hash"]), pparams)
                if ep.get("mikan_id"):
                    row["mikan_id"] = int(ep["mikan_id"])
                if ep.get("poster"):
                    row["poster"] = ep["poster"]
            if int(row.get("mikan_id") or 0) and not row.get("poster"):
                meta = fetch_mikan_meta(int(row["mikan_id"]), pparams)
                if meta:
                    row["poster"] = meta.get("poster") or row.get("poster") or ""
                    row["year"] = row.get("year") or meta.get("year") or ""
                    row["total_eps"] = meta.get("total_eps") or row.get("total_eps") or 0
                    row["air_weekday"] = meta.get("weekday") or row.get("air_weekday") or 0
            if not row.get("poster"):
                # Bangumi 分季兜底：不再重复打单集页/编号接口
                meta = fetch_poster_meta(row["title"], pparams, cache=cache,
                                         season=int(row.get("season") or 1))
                row["poster"] = meta.get("poster") or row.get("poster") or ""
                row["year"] = row.get("year") or meta.get("year") or ""
        if int(row.get("mikan_id") or 0):
            feed = f"https://mikanani.me/RSS/Bangumi?bangumiId={int(row['mikan_id'])}"
            row["feeds"] = list(dict.fromkeys((row.get("feeds") or []) + [feed]))
            row["feed_url"] = row.get("feed_url") or feed
        if row.get("poster"):
            meta = {"poster": row["poster"], "year": row.get("year") or "",
                    "weekday": int(row.get("air_weekday") or 0),
                    "total_eps": int(row.get("total_eps") or 0),
                    "mikan_id": int(row.get("mikan_id") or 0), "source": "mikan"}
            _poster_cache_put(cache, f"{normalize_title(row.get('title'))}#s{int(row.get('season') or 1)}", meta)
            if int(row.get("mikan_id") or 0):
                _poster_cache_put(cache, f"mikan:{int(row['mikan_id'])}", meta)
        return row

    todo = [r for r in head if not prefill(r)]
    # prefill 已填好的也要补 feeds/正缓存一致性，走一遍 enrich 的尾巴
    done = [r for r in head if r.get("poster")]
    for row in done:
        enrich(row)
    if todo:
        from concurrent.futures import ThreadPoolExecutor, as_completed
        pool = ThreadPoolExecutor(max_workers=len(todo))
        futures = [pool.submit(enrich, row) for row in todo]
        try:
            for fut in as_completed(futures, timeout=max(0.1, deadline - time.time())):
                fut.result()
        except Exception:
            pass
        pool.shutdown(wait=False)
    # 还没图的再重试一轮（0.4.17）：清掉本轮可能写入的负缓存键，
    # 用剩余预算多路兜底，不占位了事
    missing = [r for r in head if not normalize_poster_url(r.get("poster"))]
    if missing and time.time() < deadline - 0.3:
        for row in missing:
            cache.pop(f"{normalize_title(row.get('title'))}#s{int(row.get('season') or 1)}", None)
        from concurrent.futures import ThreadPoolExecutor, as_completed
        pool = ThreadPoolExecutor(max_workers=len(missing))
        futures = [pool.submit(enrich, row) for row in missing]
        try:
            for fut in as_completed(futures, timeout=max(0.1, deadline - time.time())):
                fut.result()
        except Exception:
            pass
        pool.shutdown(wait=False)
    # 同番同季其他卡已有图就借用（0.4.17）：台配/中台粤配这类
    # 变体卡单独补不到图时不占位，借同季正卡海报
    def _borrow_key(row):
        t = re.sub(r"^(台配|中台粤配|国配|粤配)[\s\-·:：]*", "", str(row.get("title") or ""))
        return (_canonical_title(t), int(row.get("season") or 1))
    have = {}
    for row in head:
        if normalize_poster_url(row.get("poster")):
            have.setdefault(_borrow_key(row), row["poster"])
    for row in head:
        if normalize_poster_url(row.get("poster")):
            continue
        key = _borrow_key(row)
        for (canon, season), poster in have.items():
            if season == key[1] and (canon == key[0] or key[0].startswith(canon)
                                     or canon.startswith(key[0])):
                row["poster"] = poster
                break
    return results


def backfill_mikan_id(sub, params, fetcher=None):
    """给已有订阅后台补蜜柑编号：订阅源链接 → 蜜柑搜索唯一匹配；不确定不乱猜。"""
    if int(sub.get("mikan_id") or 0):
        return int(sub["mikan_id"])
    for feed in list(sub.get("feeds") or []) + [sub.get("feed_url") or ""]:
        mid = mikan_id_from_url(feed)
        if mid:
            sub["mikan_id"] = mid
            return mid
    fetcher = fetcher or make_fetcher(params, timeout=5)
    try:
        detail = search_anime_detail(sub.get("title") or sub.get("keyword"), params, fetcher)
    except Exception:
        return 0
    rows = [r for r in detail["results"] if r.get("mikan_id") or r.get("episode_hash")]
    if not rows:
        return 0
    top = rows[0]
    # 唯一高相关才认：第一名分数够高且与第二名拉开差距，或标题归一化一致
    exact = normalize_title(top["title"]) == normalize_title(sub.get("title"))
    second = rows[1]["score"] if len(rows) > 1 else 0
    if exact or (top["score"] >= 0.5 and top["score"] - second >= 0.2):
        if top.get("mikan_id"):
            sub["mikan_id"] = int(top["mikan_id"])
        if top.get("poster") and not normalize_poster_url(sub.get("poster")):
            sub["poster"] = normalize_poster_url(top["poster"])
            sub["poster_source"] = "mikan"
        return int(sub.get("mikan_id") or 0)
    return 0


def ensure_posters(state, params, fetcher=None, limit=3):
    """打开页面时自动修/补海报：http 转 https、补编号、按编号拿封面。

    每轮最多真查 limit 部；查过没找到 6 小时内不重复查；
    结果落盘由调用方 save。返回有变化的数量。
    """
    cache = state.setdefault("poster_cache", {})
    changed = 0
    checked = 0
    for sub in state.get("subscriptions") or []:
        raw = sub.get("poster") or ""
        fixed = normalize_poster_url(raw)
        if raw and fixed and fixed != raw:
            sub["poster"] = fixed  # 旧 http 图自动修正，不用重新查
            changed += 1
            continue
        if fixed:
            continue
        if raw and not fixed:
            sub["poster"] = ""  # 非放行图床，换蜜柑/Bangumi 封面
            sub["poster_tried_at"] = 0
        if checked >= limit:
            continue
        if sub.get("poster_tried_at") and _now() - int(sub["poster_tried_at"]) < POSTER_NEG_TTL:
            continue
        checked += 1
        if not int(sub.get("mikan_id") or 0):
            backfill_mikan_id(sub, params, fetcher)
            if normalize_poster_url(sub.get("poster")):
                sub["poster_tried_at"] = _now()
                changed += 1
                continue
        meta = fetch_poster_meta(sub.get("title") or sub.get("keyword"), params,
                                 fetcher, cache, mikan_id=int(sub.get("mikan_id") or 0),
                                 season=int(sub.get("season") or 1))
        # 超时没查完不记 tried_at，下轮心跳接着补，不锁 6 小时
        _dl = float(params.get("_fetch_deadline") or 0)
        if meta.get("poster") or not (_dl and time.time() > _dl - 0.5):
            sub["poster_tried_at"] = _now()
        if meta.get("mikan_id") and not sub.get("mikan_id"):
            sub["mikan_id"] = int(meta["mikan_id"])
        if meta.get("weekday") and not sub.get("air_weekday"):
            sub["air_weekday"] = meta["weekday"]
        if meta.get("total_eps") and not sub.get("total_eps"):
            sub["total_eps"] = int(meta["total_eps"])
        if meta.get("poster"):
            sub["poster"] = meta["poster"]
            sub["poster_source"] = meta.get("source") or ""
            changed += 1
    return changed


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
        "global_pick": effective_params(state, params),
        "global_pick_set": bool(state.get("global_pick")),
        "rules_summary": rules_summary(state, params),
        "global_storage_set": bool((state.get("global_storage") or {}).get("folder_id")
                                   or (state.get("global_storage") or {}).get("folder_path")),
        "timeline": state.get("timeline", [])[:200],
        "pending_jobs": [j for j in state.get("jobs", []) if j["status"] == "pending"],
        "check_task": check_task_view(state),
        "last_check": state.get("last_check", 0),
        "last_result": state.get("last_result", ""),
        "calendar": {str(d): [s["title"] for s in subs
                                if int(s.get("air_weekday") or 0) == d
                                and not s.get("archived") and not s.get("finished")]
                     for d in range(0, 8)},
        "stats": {
            "total": len(subs),
            "active": sum(1 for s in subs if s["enabled"] and not s["finished"] and not s.get("archived")),
            "gaps": sum(len(s["progress"]["gaps"]) for s in subs if not s.get("archived")),
            "transferring": sum(len(s["progress"]["transferring"]) for s in subs if not s.get("archived")),
            "finished": sum(1 for s in subs if s["finished"]),
            "archived": sum(1 for s in subs if s.get("archived")),
            "searching": sum(1 for s in subs if s.get("checking")),
            "transfer_queued": len(state.get("transfer_queue") or []),
            "transfer_eta": fill_eta_text(len(state.get("transfer_queue") or []),
                                          adaptive_limits(state, effective_params(state, params))),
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
        # 首屏纯读缓存立即返回（0.4.7 修加载慢）：以前打开页面同步补海报
        # 最多等 6 秒，还和心跳抢插件排队。补海报/刷库存全走心跳后台。
        return dashboard(state, params)
    if action == "poster_fix":
        params = {**params, "_fetch_deadline": time.time() + 8}
        sub = _find_sub(state, payload.get("id"))
        now = _now()
        if now - int(sub.get("poster_fix_at") or 0) > 86400:
            sub["poster_fix_count"] = 0
        if int(sub.get("poster_fix_count") or 0) >= 3:
            return {**dashboard(state, params), "note": "海报已重试多次，先用占位图，明天会自动再试"}
        sub["poster_fix_count"] = int(sub.get("poster_fix_count") or 0) + 1
        sub["poster_fix_at"] = now
        sub["poster"] = ""
        sub["poster_tried_at"] = 0
        cache = state.setdefault("poster_cache", {})
        cache.pop(f"mikan:{sub.get('mikan_id')}", None)
        cache.pop(normalize_title(sub["title"]), None)
        cache.pop(f"{normalize_title(sub['title'])}#s{int(sub.get('season') or 1)}", None)
        if not int(sub.get("mikan_id") or 0):
            backfill_mikan_id(sub, params)
        if not normalize_poster_url(sub.get("poster")):
            meta = fetch_poster_meta(sub["title"], params, cache=cache,
                                     mikan_id=int(sub.get("mikan_id") or 0),
                                     season=int(sub.get("season") or 1))
            sub["poster"] = meta.get("poster") or ""
            sub["poster_source"] = meta.get("source") or ""
            if meta.get("mikan_id"):
                sub["mikan_id"] = int(meta["mikan_id"])
        sub["poster_tried_at"] = now
        save_state(state, context)
        return {**dashboard(state, params),
                "note": "海报已修复" if sub["poster"] else "暂时没找到海报，6 小时后会自动重试"}
    if action == "add_sub":
        params = {**params, "_fetch_deadline": time.time() + 8}
        sub = new_subscription(payload)
        if not sub["title"]:
            raise ValueError("请填写番剧名")
        if any((normalize_title(s["title"]) == normalize_title(sub["title"])
                and s["season"] == sub["season"])
               or (sub.get("mikan_id") and int(s.get("mikan_id") or 0) == int(sub["mikan_id"]))
               for s in state["subscriptions"]):
            raise ValueError("这部番已经在订阅了")
        if int(sub.get("mikan_id") or 0):
            _mm = fetch_mikan_meta(int(sub["mikan_id"]), params)
            if _mm.get("poster"):
                sub["poster"] = _mm["poster"]; sub["poster_source"] = "mikan"
        if not sub["poster"] or not sub.get("mikan_id"):
            if not sub.get("mikan_id"):
                backfill_mikan_id(sub, params)
            if not sub["poster"]:
                meta = fetch_poster_meta(sub["title"], params,
                                         cache=state.setdefault("poster_cache", {}),
                                         mikan_id=int(sub.get("mikan_id") or 0),
                                         episode_hash=str(payload.get("episode_hash") or ""),
                                         season=int(sub.get("season") or 1))
                sub["poster"] = meta.get("poster") or ""
                sub["poster_source"] = meta.get("source") or sub.get("poster_source") or ""
                if meta.get("mikan_id"):
                    sub["mikan_id"] = int(meta["mikan_id"])
                sub["air_weekday"] = sub.get("air_weekday") or meta.get("weekday") or 0
                if meta.get("total_eps") and not sub["total_eps"]:
                    sub["total_eps"] = int(meta["total_eps"])
                sub["poster_tried_at"] = _now()
        if int(sub.get("mikan_id") or 0):
            feed = f"https://mikanani.me/RSS/Bangumi?bangumiId={int(sub['mikan_id'])}"
            sub["feeds"] = list(dict.fromkeys((sub.get("feeds") or []) + [feed]))[:20]
            sub["feed_url"] = sub.get("feed_url") or feed
        state["subscriptions"].append(sub)
        add_event(state, "add", f"已订阅《{sub['title']}》", sub["id"])
        save_state(state, context)
        return dashboard(state, params)
    if action == "edit_sub":
        sub = _find_sub(state, payload.get("id"))
        merged = {**sub, **{k: v for k, v in payload.items() if k != "id"}}
        updated = new_subscription(merged)
        if (normalize_title(updated["title"]) != normalize_title(sub["title"])
                or updated["season"] != sub["season"]):
            # 改名/改季后旧库存匹配作废，下轮检查重新核对，不拿旧番数字冒充
            updated.update(inventory_eps=[], inventory_missing=[],
                           inventory_known=False, inventory_at=0,
                           inventory_title="", inventory_key="",
                           inventory_reason="")
            if normalize_title(updated["title"]) != normalize_title(sub["title"]):
                updated.update(mikan_id=0, poster="", poster_tried_at=0)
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
    if action == "archive_sub":
        sub = _find_sub(state, payload.get("id"))
        sub["archived"] = not sub.get("archived")
        add_event(state, "edit", f"《{sub['title']}》已{'归档，不再检查' if sub['archived'] else '取消归档，恢复追更'}", sub["id"])
        save_state(state, context)
        return dashboard(state, params)
    if action == "search_anime":
        keyword = payload.get("keyword", "")
        search_started = time.time()
        params = {**params, "_fetch_deadline": time.time() + 6}
        site_results, site_errors, has_sites, trail = search_sites(keyword, state, params)
        if site_results:
            detail = {"results": site_results, "suggestions": [], "tried": [],
                      "source": "site", "note": "按顺序查站：" + trail}
        else:
            detail = search_anime_detail(keyword, params)
            detail["source"] = "rss"
            detail["note"] = ("全部资源站没查到，已用 RSS 备用搜索" if has_sites
                              else "资源站都停用了，先用 RSS 备用搜索")
            if site_errors:
                detail["note"] += "（" + "；".join(site_errors[:2]) + "）"
            if not detail["results"]:
                # 老版发现页路子：Bangumi 接口按名兜底，至少能点选订阅
                bgm = search_bangumi(keyword, {**params, "_fetch_deadline": time.time() + 4})
                if bgm:
                    detail["results"] = bgm
                    detail["source"] = "bangumi"
                    detail["note"] = "资源站和 RSS 暂时没查到，先用 Bangumi 找到这部番，点选订阅后检查时会去各站找资源"
        if not detail["results"]:
            detail["note"] = ("没搜到。下一步试试：①只输入名字里最核心的几个字；"
                              "②换个译名（登记名可能不同）；③去「资源站设置」加你常用的站；"
                              "④手动加 RSS 备用。")
            if not detail.get("suggestions"):
                detail["suggestions"] = search_variants(keyword)[1:5]
        # 海报必须带图出卡（0.4.15）：预算扣掉搜索已用时间，
        # 总量约 12 秒内（页面动作上限 15 秒），不再 2 秒放弃占位字
        budget = max(3.0, min(7.0, 12.0 - (time.time() - search_started)))
        enrich_search_posters(detail["results"], state, params, budget=budget)
        # 搜索缓存只存带海报的结果：前两张没补到图就不缓存，
        # 下次重新搜+补，不把无海报结果毒化 10 分钟
        if detail.get("source") == "site" and detail["results"]:
            import copy as _copy
            head = detail["results"][:2]
            scache = state.setdefault("search_cache", {})
            if all(normalize_poster_url(r.get("poster")) for r in head):
                scache[normalize_title(keyword)] = {
                    "ts": _now(), "results": _copy.deepcopy(detail["results"])}
            else:
                scache.pop(normalize_title(keyword), None)
        for row in detail["results"]:
            row["subscribed"] = any(
                (int(row.get("mikan_id") or 0) and int(x.get("mikan_id") or 0) == int(row["mikan_id"]))
                or (_canonical_title(x.get("title")) == _canonical_title(row.get("title"))
                    and int(x.get("season") or 1) == int(row.get("season") or 1))
                for x in state["subscriptions"])
        save_state(state, context)
        return detail
    if action == "site_test":
        site = next((x for x in sites_view(state) if x["id"] == str(payload.get("id") or "")), None)
        if not site:
            raise ValueError("没找到这个资源站")
        params = {**params, "_fetch_deadline": time.time() + 8}
        if site.get("builtin"):
            rows, pattern, err = search_one_site(site, "芙莉莲", params,
                                                 deadline=params["_fetch_deadline"])
            if rows:
                return {"note": f"{site['name']}可用，试搜「芙莉莲」找到 {len(rows)} 部，第一部《{rows[0]['title']}》"}
            return {"note": f"{site['name']}这次没搜到" + (f"（{err}）" if err else "")}
        rows, pattern, err = search_one_site(site, "芙莉莲", params,
                                             deadline=params["_fetch_deadline"])
        if pattern:
            for saved in state.get("sites") or []:
                if saved.get("id") == site["id"]:
                    saved["search_pattern"] = pattern
            save_state(state, context)
        if rows:
            return {"note": f"这个站能搜：试搜「芙莉莲」找到 {len(rows)} 部，第一部《{rows[0]['title']}》"}
        return {"note": "这个站没搜到结果" + (f"（{err}）" if err else "，可能需要手动模板或用 RSS 备用")}
    if action == "global_pick":
        if payload.get("save"):
            state["global_pick"] = {k: payload[k] for k in
                                    ("quality", "subtitle", "groups", "exclude_groups",
                                     "codec", "pick_mode", "allow_collection",
                                     "must_include", "exclude_words",
                                     "fill_speed", "wash_enabled")
                                    if k in payload}
            if state["global_pick"].get("fill_speed") not in FILL_SPEEDS:
                state["global_pick"]["fill_speed"] = "normal"
            state["global_pick"]["wash_enabled"] = bool(state["global_pick"].get("wash_enabled", True))
            state["global_pick"]["allow_collection"] = bool(state["global_pick"].get("allow_collection", False))
            add_event(state, "settings", "全局选择已保存。" + rules_summary(state, params))
            state = save_and_verify(state, context, "global_pick", dict(state["global_pick"]))
            return {**dashboard(state, params), "saved_note": "已保存并生效：" + rules_summary(state, params)}
        return {"global_pick": effective_params(state, params)}
    if action == "check_now" or action == "check_one":
        # 异步：只登记任务立即返回，心跳分批推进（页面动作 15 秒内
        # 串行查 7 个来源必然超时，0.4.3 实机已验证）
        only_id = str(payload.get("id") or "") if action == "check_one" else ""
        if only_id:
            _find_sub(state, only_id)
        task, created, note = enqueue_check(state, only_id=only_id)
        save_state(state, context)
        return {**dashboard(state, params), "note": note,
                "check_task": check_task_view(state)}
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
                  f"存放目录已保存：{PROVIDER_LABELS[state['global_storage']['provider']]}"
                  f" {state['global_storage']['folder_path'] or 'TTD默认目录'}"
                  "（转存目录由 TTD 默认存放决定，插件选的目录仅作记录）")
        state = save_and_verify(state, context, "global_storage", dict(state["global_storage"]))
        return {**dashboard(state, params),
                "saved_note": "已保存并生效：" + rules_summary(state, params)}
    if action == "storage_verify":
        sub = _find_sub(state, payload.get("id")) if payload.get("id") else None
        storage = resolve_storage(state, sub, params) if sub else state.get("global_storage") or {}
        return storage_verify(params, storage)
    if action == "retry_failed":
        # 同样异步：重试要串行提交+间隔，页面里跑必超时
        task, created, note = enqueue_check(state, reason="retry", force_retries=True)
        if created:
            task["sub_ids"] = []
            task["phase"] = "retries"
            note = "已开始重试失败的转存，后台限速慢慢提，稍后刷新看记录"
        save_state(state, context)
        return {**dashboard(state, params), "note": note,
                "check_task": check_task_view(state)}
    if action == "site_add":
        site = new_site(payload)
        if any(normalize_title(x["name"]) == normalize_title(site["name"])
               for x in sites_view(state)):
            raise ValueError("已经有同名的资源站了")
        note = ""
        if payload.get("trial"):
            trial = trial_site(site, params)
            if trial["pattern"]:
                site["search_pattern"] = trial["pattern"]
            site["last_status"] = "ok" if trial["ok"] else "empty"
            site["last_check"] = _now()
            note = trial["note"]
        state["sites"] = normalize_sites(state.get("sites")) + [site]
        add_event(state, "site", f"已添加资源站「{site['name']}」" + (f"（{note}）" if note else ""))
        save_state(state, context)
        return {**dashboard(state, params), "note": note}
    if action == "site_edit":
        site_id = str(payload.get("id") or "")
        if site_id in BUILTIN_SITE_IDS:
            raise ValueError("这是内置资源站，只能启用/停用")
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
        if site_id in BUILTIN_SITE_IDS:
            raise ValueError("这是内置资源站，不能删除，可以停用")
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
        if site_id in BUILTIN_SITE_IDS:
            site = next(x for x in sites_view(state) if x["id"] == site_id)
            toggles = state.setdefault("builtin_sites_enabled", {})
            toggles[site_id] = not bool(site.get("enabled", True))
            if site_id == MIKAN_SITE_ID:
                state["mikan_enabled"] = toggles[site_id]
            add_event(state, "site", f"{site['name']}已{'启用' if toggles[site_id] else '停用'}")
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
        notes = []
        if payload.get("trial"):
            for site in new_sites[:1]:  # 页面动作 15 秒上限，只试搜第 1 个，其余检查时验证
                trial = trial_site(site, params)
                if trial["pattern"]:
                    site["search_pattern"] = trial["pattern"]
                site["last_status"] = "ok" if trial["ok"] else "empty"
                site["last_check"] = _now()
                notes.append(f"「{site['name']}」{trial['note']}")
        state["sites"] = normalize_sites(state.get("sites")) + new_sites
        add_event(state, "site", f"批量导入资源站 {len(new_sites)} 个，跳过 {skipped} 个（重复或格式不对）")
        save_state(state, context)
        return {**dashboard(state, params), "note": "；".join(notes),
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
        updated["last_status"] = target.get("last_status", "")
        updated["last_count"] = target.get("last_count", 0)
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
    """心跳（每分钟）/手动运行：空闲毫秒级跳过，有活小批推进。

    不影响其他功能（用户反馈插件运行影响搜索）：TTD 同一插件任务串行，
    空闲心跳不联网不写盘直接返回；有活单批封顶10秒让出队列。
    海报补齐最多6小时一次、封顶2秒，不再每分钟占队列。
    """
    state = load_state(context)
    interval = int(str(params.get("interval") or "6")) * 3600
    manual = bool(params.get("manual"))
    elapsed = _now() - int(state.get("last_check") or 0)
    _refill = adaptive_limits(state, effective_params(state, params))["refill"]
    # 转存队列独立推进：不靠重新查找续补，队列在就每分钟交一批
    pending = bool(state.get("transfer_queue"))
    retry_due = any(j.get("status") == "pending"
                    and int(j.get("next_at") or 0) <= _now()
                    for j in state.get("jobs") or [])
    if not _task_active(state.get("check_task")):
        if manual:
            enqueue_check(state, reason="manual-run")
        elif elapsed >= interval and state.get("subscriptions"):
            enqueue_check(state, reason="schedule")
        elif pending:
            pass  # 只推进转存队列，不重新查找
        elif retry_due:
            enqueue_check(state, reason="retry")
        else:
            if _now() - int(state.get("poster_backfill_at") or 0) >= 6 * 3600:
                state["poster_backfill_at"] = _now()
                try:
                    ensure_posters(state, {**params, "_fetch_deadline": time.time() + 2},
                                   limit=1)
                except Exception:
                    pass
                save_state(state, context)
            return {"skipped": True, "last_result": state.get("last_result", "")}
    task = advance_check_task(state, params, context=context)
    save_state(state, context)
    summary = (task or {}).get("summary") or (task or {}).get("progress_text") or ""
    if state.get("transfer_queue"):
        summary = transfer_queue_view(state, params)["progress_text"]
    print(summary)
    return {"summary": summary, "check_task": check_task_view(state)}


def search_resources(query, params, context):
    """影视探索里也能搜到订阅的番剧资源（只读检索，不转存）。"""
    keyword = _clean_text((query or {}).get("keyword") or (query or {}).get("title") or "")
    state = load_state(context)
    items = []
    # 影视探索搜索不能被本插件拖慢：只查匹配番的 RSS、总封顶3秒
    params = {**params, "_fetch_deadline": time.time() + 3}
    matched = 0
    for sub in state["subscriptions"]:
        if keyword and not title_matches(sub, keyword) and normalize_title(keyword) not in normalize_title(sub["title"]):
            continue
        matched += 1
        if matched > 3 or time.time() > params["_fetch_deadline"]:
            break
        found, _errors = fetch_items(sub, params, sites=sites_view(state), phase="rss")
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
