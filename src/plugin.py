"""RSS追更订阅 · TgtoDrive 插件。Python 3.13 标准库。
导入后粘贴个人 RSS 或单番链接，预览后核对影视探索保存目录，选网盘并开启自动转存。
在快速开始填写 OpenAPI 令牌，兼容原有容器配置。
每六小时按已保存设置运行。data_dir/mikan.sqlite3 保存队列、指纹和提交状态。
待处理资源含原链接，请保护持久卷。不会删除网盘文件，不下载种子，不回调插件运行接口。
"""
import base64
import series
import hashlib
import json
import os
import re
import sqlite3
import socket
import ssl
import time
import xml.etree.ElementTree as ET
from contextlib import closing
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit, parse_qs
from urllib.request import build_opener, ProxyHandler, HTTPRedirectHandler, Request, getproxies_environment

MIKAN = {"mikanani.me", "www.mikanani.me", "mikanime.tv"}
DRIVES = {"115", "123", "guangya"}
LINK = re.compile(r"""(?:magnet:\?|ed2k://|https?://)[^\s<>"'，。；【】]+""", re.I)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def address(url):
    try:
        u = urlsplit(url)
        if u.scheme in ("https", "http") and u.hostname and u.username is None and u.port != 0 and not re.search(r"[\s\\]", url):
            return u
    except ValueError:
        pass
    raise ValueError("地址无效，请填写完整的 HTTP(S) 地址，不要带账号密码")


def feed_url(url):
    if url.lower().startswith("magnet:"):
        raise ValueError("这是单集磁链。请粘贴蜜柑单番网址或 RSS 地址，才能持续追更。")
    u = address(url)
    if u.hostname in MIKAN:
        root = "https://" + u.hostname
        if u.path.lower().rstrip("/") == "/rss/mybangumi" and not any(
            k.lower() == "token" and any(v.strip() for v in values) for k, values in parse_qs(u.query).items()
        ):
            raise ValueError("个人 RSS 缺少令牌。请在蜜柑「我的订阅」重新复制完整的 RSS 链接。")
        mid = re.fullmatch(r"/Home/Bangumi/(\d+)/?", u.path, re.I)
        if u.path.lower().rstrip("/") == "/home/mybangumi":
            raise ValueError("这是我的订阅页面。请登录后复制页面中的 RSS 链接，或直接粘贴单部番剧的网址。")
        if mid:
            return root + "/RSS/Bangumi?bangumiId=" + mid[1]
        if not u.path.strip("/"):
            return root + "/RSS/Classic"
        if not u.path.lower().startswith("/rss"):
            raise ValueError("请复制蜜柑 RSS 地址或单番页面链接")
        return u._replace(scheme="https", fragment="").geturl()
    return u._replace(fragment="").geturl()


def personal(url):
    u = urlsplit(url)
    return u.hostname in MIKAN and u.path.lower().rstrip("/") == "/rss/mybangumi"


def request(url, proxy="", token="", body=None, timeout=None):
    proxies = {}
    if not token:
        if proxy:
            proxies = {"http": proxy, "https": proxy}
        elif urlsplit(url).hostname in MIKAN:
            proxies = {k:v for k,v in getproxies_environment().items() if k in ("http","https")}
    opener = build_opener(ProxyHandler(proxies), NoRedirect())
    headers = {"User-Agent": "RSSFollow/0.0.7", "Accept-Encoding": "identity"}
    if token:
        headers.update({"Authorization": "Bearer " + token, "Content-Type": "application/json"})
    try:
        req = Request(url, None if body is None else json.dumps(body).encode(), headers)
        with opener.open(req, timeout=timeout or (30 if token else 12)) as res:
            data = res.read(4194305)
            mime = res.headers.get_content_type()
    except HTTPError as exc:
        exc.close()
        if token and exc.code in (401, 403):
            raise RuntimeError(f"HTTP {exc.code}，本体拒绝访问，请核对 OpenAPI 令牌和权限") from None
        if not token and personal(url) and exc.code in (301,302,303,307,308,401,403):
            raise RuntimeError(f"蜜柑返回 HTTP {exc.code}。请检查网络访问限制，或在「我的订阅」重新复制个人 RSS。") from None
        raise RuntimeError(f"HTTP {exc.code}，请检查地址、权限及服务状态") from None
    except Exception as exc:
        cause = getattr(exc, "reason", exc)
        if isinstance(cause, socket.gaierror):
            detail = "域名解析失败，请检查容器 DNS 和代理地址"
        elif isinstance(cause, ssl.SSLCertVerificationError):
            detail = "证书验证失败，请检查容器时间和证书"
        elif isinstance(cause, ssl.SSLError):
            detail = "安全连接失败，请检查网络和代理"
        elif isinstance(cause, TimeoutError):
            detail = "连接超时"
        elif isinstance(cause, ConnectionRefusedError):
            detail = "连接被拒绝"
        elif isinstance(cause, ConnectionResetError):
            detail = "连接被重置"
        else:
            detail = "无法建立连接"
        if token:
            raise RuntimeError("TgtoDrive 本体接口" + detail + "，请在「连接与帮助」核对本体内部端口") from None
        route = "指定代理" if proxy else "容器代理设置" if urlsplit(url).scheme in proxies else "直连"
        raise RuntimeError(f"{route} · {detail}。请在「连接与帮助」检查订阅代理，地址须能从容器访问。") from None
    if len(data) > 4194304:
        raise RuntimeError("响应超过 4 MiB")
    if not token:
        if personal(url) and (mime == "text/html" or data.lstrip().lower().startswith(b"<html")):
            raise RuntimeError("蜜柑返回了网页，请检查访问限制并重新复制个人 RSS 完整链接")
        return data
    try:
        if mime == "application/json" or mime.endswith("+json"):
            result = json.loads(data)
            if isinstance(result, dict) and result.get("success") is True and not result.get("error"):
                inner = result.get("data")
                if isinstance(inner, dict) and (inner.get("success") is False or inner.get("error")):
                    raise RuntimeError("接口返回失败，请检查本体的任务记录")
                return result.get("data")
    except (ValueError, RecursionError):
        pass
    raise RuntimeError("接口未确认成功，请检查本体日志、网盘授权与保存目录")


def identify(link):
    low = link.lower()
    if low.startswith("magnet:?"):
        for xt in parse_qs(link[8:]).get("xt", []):
            match = re.fullmatch(r"urn:btih:([a-f0-9]{40}|[a-z2-7]{32})", xt, re.I)
            if match:
                h = match[1].lower()
                if len(h) == 32:
                    h = base64.b32decode(h.upper()).hex()
                return "磁力", h, link if len(link) <= 3000 else "magnet:?xt=urn:btih:" + h
    elif low.startswith("ed2k://"):
        m = re.fullmatch(r"ed2k://\|file\|[^|]+\|\d+\|([a-f0-9]{32})\|/", link, re.I)
        if m and len(link) <= 3000:
            return "ED2K", m[1].lower(), link
    else:
        try:
            u = address(link)
        except ValueError:
            return
        if u.hostname in MIKAN:
            m = re.fullmatch(r"/(?:Home/Episode/|Download/(?:\d+/)?)([a-f0-9]{40})(?:\.torrent)?", u.path, re.I)
            if m:
                h = m[1].lower()
                return "磁力", h, "magnet:?xt=urn:btih:" + h
        elif re.match(r"^/(?:s|share)/[^/]+", u.path, re.I) and len(link) <= 3000:
            return "分享", u.hostname + u.path.rstrip("/"), link


def entries(data, details=False):
    if b"<!DOCTYPE" in data.upper().replace(b"\0", b""):
        raise RuntimeError("订阅含 DTD 或返回了网页，请检查 RSS 地址")
    try:
        root = ET.fromstring(data)
    except (ET.ParseError, ValueError, LookupError):
        raise RuntimeError("无法解析 XML，请检查 RSS 地址或登录状态") from None
    tag = lambda e: e.tag.split("}")[-1].lower()
    if tag(root) not in ("rss", "feed", "rdf") or (tag(root) == "rss" and not any(tag(e) == "channel" for e in root)):
        raise RuntimeError("返回内容不是 RSS 或 Atom")
    for item in root.iter():
        if tag(item) not in ("item", "entry"):
            continue
        title = next(("".join(e.itertext()).strip() for e in item if tag(e) == "title"), "") or "未命名"
        parts = [v for e in item.iter() for v in (e.text, e.get("href"), e.get("url"), e.get("magnetURI"), e.tail) if v]
        content = "\n".join(parts)
        found = {}
        for match in LINK.finditer(content):
            url = match[0].replace("&amp;", "&").rstrip(").,;）")
            rec = identify(url)
            if rec:
                kind, ident, link = rec
                key = hashlib.sha256((kind + ident).encode()).hexdigest()
                if key not in found or url.lower().startswith("magnet:"):
                    found[key] = (kind, link)
        identity = next((e.text for e in item if tag(e) in ("guid","id") and e.text), None)
        identity = identity or next((e.get("href") or e.text for e in item if tag(e)=="link"), None)
        yield (title, found, uid(identity or title)) if details else (title, found)


def credentials(params):
    token = (params.get("token") or "").strip()
    if token:
        port = (params.get("api_port") or "").strip() or "12366"
        if not re.fullmatch(r"[0-9]{1,5}", port) or not 1 <= int(port) <= 65535:
            raise ValueError("请在「连接与帮助」填入 1 到 65535 的内部端口，通常留空即可")
        base = f"http://127.0.0.1:{int(port)}"
    else:
        # 旧版令牌只用于原有地址，不允许表单更改它的发送目标。
        base = os.getenv("TGTO_OPENAPI_BASE_URL", "").strip().rstrip("/")
        token = os.getenv("TGTO_OPENAPI_TOKEN", "").strip()
    if not base or not token:
        raise ValueError("请在「实用工具 → OpenAPI」创建访问令牌，粘贴到「快速开始」并保存")
    token = re.sub(r"^Bearer\s+", "", token, flags=re.I)
    if not re.fullmatch(r"[!-~]+", token) or token.lower().startswith(("http://", "https://")):
        raise ValueError("请只粘贴 OpenAPI 访问令牌，RSS 链接请填到订阅地址栏")
    if address(base).query or address(base).fragment:
        raise ValueError("主程序地址不能含查询参数或片段")
    return base, token


def api_config(params):
    base, token = credentials(params)

    def call(action, body):
        return request(base + "/api/media/resources/" + action, token=token, body=body)
    return call


def prepare(call, title, kind, link, target, shares):
    item = {"title": title[:500]}
    if kind == "分享":
        item["url"] = link
    else:
        item.update(link_type="offline", link=link)
    data = call("preview", {"items": [item]})
    rows = data.get("items") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        raise RuntimeError("本体预览返回格式异常")
    if not rows:
        if kind == "分享":
            return None
        raise RuntimeError("本体未识别离线链接")
    row = rows[0]
    url = row.get("share_url")
    if row.get("link_type") in ("page", "resolve"):
        return None
    if not isinstance(url, str) or not url:
        raise RuntimeError("预览缺少 share_url")
    payload = {"source": "plugin:mikan-rss:rss"}
    if kind == "分享":
        provider = row.get("provider")
        if provider not in shares:
            return None
        payload.update(provider=provider, share_url=url)
        return "transfer", payload
    allowed = row.get("supported_targets")
    if allowed is not None and target not in allowed:
        raise RuntimeError("本体不支持所选离线目标，请检查网盘配置")
    payload.update(provider=target, link=url)
    return "offline", payload


def clean(title):
    title = LINK.sub("[链接]", title)
    return re.sub(r"(?i)(?:token|passkey|password|提取码|访问码|密码)\s*[:：=]?\s*\S+", "[隐藏]", title)[:140]


def checked_proxy(params):
    proxy = params.get("proxy", "").strip()
    if proxy:
        p = address(proxy)
        if p.scheme != "http" or not p.port or p.path.strip("/") or p.query or p.fragment:
            raise ValueError("代理格式为 http://主机:端口")
    return proxy


def probe(params, url=None):
    start = time.monotonic()
    targets = []
    try:
        if url is None:
            if not connected(params):
                return {"status": "未配置", "detail": "仅查看订阅无需令牌。要自动转存，请在「实用工具 → OpenAPI」创建访问令牌，粘贴到「快速开始」。", "ms": None}
            base, token = credentials(params)
            data = request(base + "/api/media/providers", token=token, timeout=8)
            if not isinstance(data, (dict, list)):
                raise RuntimeError("接口响应格式异常，请核对 TgtoDrive 地址")
            targets = drives(data)
            detail = "本体接口可用，令牌已通过验证。未测试网盘写入。"
        else:
            url = feed_url(url.strip())
            raw = request(url, checked_proxy(params), timeout=8)
            count = resources = 0
            for _, found in entries(raw):
                count += 1
                resources += len(found)
            label = "蜜柑个人 RSS" if personal(url) else "订阅源"
            detail = f"{label}可读取，{count} 条内容，筛选前识别到 {resources} 个资源链接。"
        status = "通过"
    except (RuntimeError, ValueError) as exc:
        status = "失败"
        detail = str(exc) if isinstance(exc, RuntimeError) or not isinstance(exc, UnicodeError) else "请检查网址编码"
    return {"status": status, "detail": detail, "ms": round((time.monotonic()-start)*1000), "targets":targets}


def connection_report(params, state):
    urls = [s.strip() for s in params.get("feeds", "").splitlines() if s.strip()]
    urls.extend(s["url"] for s in state["sources"].values() if s["enabled"])
    urls = list(dict.fromkeys(urls))
    if len(urls) > 20:
        raise ValueError("最多同时测试 20 个订阅地址")
    checks = [(f"订阅 {i}", probe(params, url)) for i, url in enumerate(urls, 1)]
    if not checks:
        checks.append(("订阅", dict(status="未填写", detail="请先粘贴 RSS 链接或启用订阅。", ms=None)))
    checks.append(("TgtoDrive", probe(params)))
    rows = [[name, r["status"], "—" if r["ms"] is None else str(r["ms"])+" ms", r["detail"]] for name,r in checks]
    return {"ui": [{"type":"table", "label":"连接测试 · 未提交下载", "headers":["检查项","结果","耗时","说明"],"rows":rows}],
            "checks": dict(checks), "accepted":0}


def execute(params, context, state):
    cfg = {i["name"]: i.get("default", "") for i in manifest()["inputs"]}
    cfg.update(params)
    active, backfill, limit = cfg["active"], cfg["backfill"], cfg["limit"]
    target, shares = cfg["target"], cfg["shares"]
    if type(active) != bool or type(backfill) != bool or type(limit) not in (int, float) or not 1 <= limit <= 50 or int(limit) != limit:
        raise ValueError("请检查开关及每轮上限（1–50 的整数）")
    if target not in DRIVES | {"none"} or not isinstance(shares, list) or not set(shares) <= DRIVES:
        raise ValueError("请选择有效网盘")
    feeds = combined(cfg, state)
    single = cfg.get("_only")
    if single:
        feeds = [f for f in feeds if uid(f)==single]
    if not feeds and active and not state["sources"]:
        raise ValueError("请先添加 RSS 或 Atom 订阅")
    if not feeds:
        return {"ui": [{"type": "text", "text": "当前没有启用的订阅。请在侧栏「RSS追更订阅」添加或恢复订阅。"}], "accepted": 0}
    if len(feeds) > 20:
        raise ValueError("请填写 1–20 个 RSS 或蜜柑单番地址")
    proxy = checked_proxy(cfg)
    include = [[w.strip() for w in line.split("+") if w.strip()] for line in cfg["include"].casefold().splitlines()]
    include = [group for group in include if group]
    exclude = [w.strip() for w in re.split("[,，\n]", cfg["exclude"].casefold()) if w.strip()]
    if active and not include and any(urlsplit(f).hostname in MIKAN and urlsplit(f).path.lower().rstrip("/") == "/rss/classic" for f in feeds):
        raise ValueError("全站订阅请先填写片名筛选，以免转存全部更新")
    if active and target == "none" and not shares:
        raise ValueError("请先选择离线目标或分享网盘")
    call = api_config(cfg) if active else None
    retry = cfg["retry"].strip()
    if retry and not re.fullmatch("[0-9a-f]{12}", retry):
        raise ValueError("请填写完整的 12 位待核对编号")
    deadline = time.monotonic() + 235
    rows, errors, scopes = [], [], []
    choices, records, scope_rules, key_titles = {}, [], {}, {}
    shows = state.setdefault("series", {})
    wanted = set(state.get("repair", []))
    def log(title, reason):
        if len(records)<150:
            records.append([clean(title), reason])
        elif reason.startswith(("已受理","待核对","预览校验失败")):
            records.pop(0)
            records.append([clean(title),reason])
    scanned = matched = accepted = baseline = 0
    path = Path(context["data_dir"]) / "mikan.sqlite3"
    with closing(sqlite3.connect(path if active or path.exists() else ":memory:")) as db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS sources(id TEXT PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS jobs(
                id TEXT PRIMARY KEY, scope TEXT, title TEXT, kind TEXT, link TEXT, status TEXT, ticket TEXT);
        """)
        done, blocked = series.submitted(db,state.get("series",{}))
        for n, feed in enumerate(feeds, 1):
            rule = state.get("rules",{}).get(uid(feed),{})
            scope = hashlib.sha256(json.dumps([feed, include, exclude, target, sorted(shares)]).encode()).hexdigest()
            scope_rules[scope] = rule
            if not personal(feed):
                scopes.append(scope)
            first = not db.execute("SELECT 1 FROM sources WHERE id=?", (scope,)).fetchone()
            if time.monotonic() >= deadline:
                errors.append("检查超时，请减少订阅源")
                break
            try:
                raw = request(feed, proxy, timeout=8) if single else request(feed, proxy)
                items = list(entries(raw, True))
                info = state["checks"].setdefault(uid(feed), {})
                seen = set(info.get("seen", []))
                new = [clean(t) for t, _, k in items if "seen" in info and k not in seen]
                info.update(name="蜜柑 · 我的订阅" if personal(feed) else channel(raw), count=len(items), checked=stamp(), error="", matched=0,
                            latest=clean(items[0][0]) if items else "", recent=[clean(t) for t,_,_ in items[:10]],
                            seen=[k for _,_,k in items], new=len(new), magnets=[], episodes={})
                if new:
                    state["history"].insert(0, dict(time=stamp(), text=f"{info['name']} · 更新 {len(new)} 条", sent=[[t] for t in new[:10]], errors=[]))
            except RuntimeError as exc:
                state["checks"].setdefault(uid(feed), {}).update(error=str(exc), checked=stamp())
                errors.append(f"订阅 {n} · {exc}")
                continue
            scanned += len(items)
            with db:
                if active and personal(feed):
                    scopes.append(scope)
                    # 个人源变动时，只提交当前仍在该订阅中的资源。保留记录，重新出现可恢复。
                    db.execute("UPDATE jobs SET status='absent' WHERE scope=? AND status='queue'", (scope,))
                for title, links, _ in items:
                    text = title.casefold()
                    if any(w in text for w in exclude) or (include and not any(all(w in text for w in group) for group in include)) or not series.allowed(title,rule):
                        log(title,"关键词过滤")
                        continue
                    episode = series.remember(state,info,clean(title)) if links else None
                    repair = False
                    if episode:
                        sid, ep = episode
                        show = shows[sid]
                        progress = series.progress(show,done.get(sid,set()))
                        if progress["stopped"] or ep in show.get("owned",[]):
                            log(title,"已停追或已拥有")
                            continue
                        repair = sid in wanted and ep in progress["gaps"]
                    if not links and len(rows) < 100:
                        rows.append([str(n), clean(title), "资讯", "仅阅读"])
                    for key, (kind, link) in links.items():
                        if cfg["show_magnets"] and kind == "磁力" and len(info["magnets"]) < 500:
                            info["magnets"].append([clean(title), identify(link)[1]])
                        matched += 1
                        info["matched"] += 1
                        if not info["latest"]:
                            info["latest"] = clean(title)
                        dest = ",".join(sorted(shares)) if kind == "分享" else target
                        enabled = dest not in ("", "none") and not (kind == "ED2K" and dest == "123")
                        jid = key + ":" + ("share" if kind == "分享" else dest)
                        old = db.execute("SELECT status,scope FROM jobs WHERE id=?", (jid,)).fetchone()
                        if old and (old[0] == "absent" or (old[0] == "skip" and old[1] != scope)):
                            old = None
                        status = old[0] if old else ("old" if first and not (backfill or repair) else "queue")
                        if status == "old" and (backfill or repair):
                            status = "queue"
                        label = {"old": "首次跳过", "queue": "待提交", "done": "已提交", "skip": "未匹配网盘", "hold": "待核对"}[status]
                        if not enabled:
                            label = "未选目标或不支持"
                        if enabled and status == "queue" and episode and cfg["smart"]:
                            if ep in done.get(sid,set()) or episode in blocked:
                                log(title,"同集已提交或待核对")
                                continue
                            score = series.rank(title,rule)
                            choices[jid] = (episode,score)
                            key_titles[jid] = clean(title)
                        if label != "待提交":
                            log(title,label)
                        if len(rows) < 100:
                            rows.append([str(n), clean(title), kind, label])
                        if not active or not enabled or status not in ("old", "queue") or (old and status == "old"):
                            continue
                        if status == "old":
                            baseline += 1
                        db.execute("""INSERT INTO jobs VALUES(?,?,?,?,?,?,NULL)
                                   ON CONFLICT(id) DO UPDATE SET scope=excluded.scope,link=excluded.link,status=excluded.status""",
                                   (jid, scope, clean(title), kind, link if status == "queue" else "", status))
                if active:
                    db.execute("INSERT OR IGNORE INTO sources VALUES(?)", (scope,))
        marks = ",".join("?" for _ in scopes) or "NULL"
        pending = f"FROM jobs WHERE scope IN ({marks}) AND status='queue'"
        submitted = []
        if not single and connected(cfg) and cfg["metadata"] and not errors:
            enrich(state,cfg,deadline)
        if choices:
            best = {}
            for key,(episode,score) in choices.items():
                if episode not in best or score>best[episode][0]:
                    best[episode]=(score,key)
            for key,(episode,score) in choices.items():
                if best[episode][1]!=key:
                    if not active:
                        log(key_titles[key],"同集另有优先版本")
                    for row in rows:
                        if row[1]==key_titles[key] and row[3]=="待提交":
                            row[3]="同集另有优先版本"
        if active:
            if retry:
                with db:
                    db.execute(f"UPDATE jobs SET status='queue',ticket=NULL WHERE status='hold' AND ticket=? AND scope IN ({marks})", [retry, *scopes])
            done, blocked = series.submitted(db,state.get("series",{}))
            candidates = db.execute("SELECT id,title,kind,link,scope " + pending + " ORDER BY rowid", scopes).fetchall()
            jobs = select_jobs(candidates,scope_rules,shows,done,blocked,cfg["smart"],log,db)
            if not errors:
                state["repair"] = [sid for sid in wanted if not any(sid in state["checks"].get(uid(f),{}).get("episodes",{}) for f in feeds)]
            for jid, title, kind, link in jobs:
                if accepted >= limit or time.monotonic() >= deadline:
                    break
                try:
                    task = prepare(call, title, kind, link, target, shares)
                except RuntimeError as exc:
                    log(title, "预览校验失败")
                    errors.append(f"预览校验失败 · {exc}")
                    break
                if not task:
                    log(title,"本体未识别或未选该网盘")
                    with db:
                        db.execute("UPDATE jobs SET status='skip',link='' WHERE id=?", (jid,))
                    continue
                if time.monotonic() >= deadline:
                    break
                ticket = os.urandom(6).hex()
                with db:
                    db.execute("UPDATE jobs SET status='hold',ticket=? WHERE id=?", (ticket, jid))
                try:
                    call(*task)
                except RuntimeError as exc:
                    log(title, "待核对 · "+ticket)
                    errors.append(f"提交未确认 · {exc}。先核对网盘，确未收到再填重试编号 {ticket}")
                    break
                with db:
                    db.execute("UPDATE jobs SET status='done',link='',ticket=NULL WHERE id=?", (jid,))
                accepted += 1
                submitted.append([title, kind, task[1]["provider"]])
                log(title, "已受理 · "+task[1]["provider"])
        waiting = db.execute("SELECT count(*) " + pending, scopes).fetchone()[0]
        holds = db.execute(f"SELECT title,ticket FROM jobs WHERE status='hold' AND scope IN ({marks}) LIMIT 50", scopes).fetchall()
    summary = f"扫描 {scanned} 条 · 匹配 {matched} 个链接 · 已受理 {accepted} · 队列 {waiting} · 待核对 {len(holds)}" if active else f"只读预览 · 扫描 {scanned} 条 · 匹配 {matched} 个链接 · 未提交"
    if single or errors or submitted or baseline or not state["history"] or state["history"][0]["text"] != summary:
        state["history"].insert(0, dict(time=stamp(), text=summary, sent=submitted, errors=errors[:4], details=records, holds=holds))
    if errors:
        print(summary, flush=True)
        raise RuntimeError(" / ".join(errors[-4:]))
    ui = [{"type": "heading", "text": summary}]
    if not active:
        hint = "预览不会下载。确认列表后，选择网盘并开启自动转存，再保存设置。"
        if not connected(cfg):
            hint = "预览不会下载。要自动转存，请把「实用工具 → OpenAPI」创建的访问令牌粘贴到「快速开始」。"
        ui.append({"type":"text","text":hint})
    elif baseline:
        ui.append({"type":"text","text":f"已记下 {baseline} 个历史资源，之后只追新。需要旧集可到「筛选与补存」开启补存。"})
    if holds:
        ui.append({"type": "table", "label": "先查网盘记录，避免重复提交", "headers": ["标题", "重试编号"], "rows": [list(r) for r in holds]})
    if submitted:
        ui.append({"type": "table", "label": "本轮已受理", "headers": ["标题", "类型", "目标"], "rows": submitted})
    if rows:
        ui.append({"type": "table", "label": "提交前快照 · 最多 100 条", "headers": ["源", "标题", "类型", "处理方式"], "rows": rows})
    else:
        ui.append({"type": "text", "text": "未匹配到资源，请检查订阅内容和关键词。"})
    return {"ui": ui, "scanned": scanned, "matched": matched, "accepted": accepted, "queued": waiting, "baseline": baseline}



def manifest():
    return json.loads(Path(__file__).with_name("plugin.json").read_text(encoding="utf8"))


def stamp():
    return time.strftime("%m-%d %H:%M", time.gmtime(time.time() + 28800))


def uid(value):
    return hashlib.sha256(value.encode()).hexdigest()[:24]


def connected(params):
    return bool((params.get("token") or "").strip()) or all(
        os.getenv(k, "").strip() for k in ("TGTO_OPENAPI_BASE_URL", "TGTO_OPENAPI_TOKEN"))


def channel(raw):
    root = ET.fromstring(raw)
    name = root.findtext("{*}channel/{*}title") or root.findtext("{*}title") or "我的订阅"
    return clean(name.removeprefix("Mikan Project - ").strip())[:70]


def load_state(context):
    path = Path(context["data_dir"]) / "subscriptions.json"
    if not path.exists():
        return {"sources": {}, "checks": {}, "history": []}
    try:
        return json.loads(path.read_text(encoding="utf8"))
    except (ValueError, OSError):
        raise RuntimeError("订阅记录无法读取，请检查插件数据目录和备份") from None


def save_state(state, context):
    state["history"] = state["history"][:40]
    path = Path(context["data_dir"]) / "subscriptions.json"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False), encoding="utf8")
    tmp.replace(path)


def manual(params):
    return list(dict.fromkeys(feed_url(s.strip()) for s in params.get("feeds", "").splitlines() if s.strip()))


def combined(params, state):
    urls = manual(params)
    urls.extend(s["url"] for s in state["sources"].values() if s["enabled"])
    return list(dict.fromkeys(urls))


def search_resources(query, params, context):
    """只读查询最近一次订阅检查，不联网，不回传订阅地址或 tracker。"""
    if not params.get("show_magnets") or query.get("source_id", "rss") != "rss":
        return {"items": []}
    terms = [s.strip().casefold() for s in [query.get("title"), *(query.get("aliases") or [])]
             if isinstance(s, str) and s.strip()]
    state = load_state(context)
    matches = {}
    for feed in combined(params, state):
        for title, digest in state["checks"].get(uid(feed), {}).get("magnets", []):
            if any(term in title.casefold() for term in terms):
                matches[digest] = {"title": title, "link_type": "offline",
                                   "link": "magnet:?xt=urn:btih:" + digest}
                if len(matches) >= 100:
                    return {"items": list(matches.values())}
    return {"items": list(matches.values())}


def run(params, context):
    state = load_state(context)
    params = effective(params,context)
    if params.get("diagnose") is True:
        return connection_report(params, state)
    before = state["history"][0] if state["history"] else None
    try:
        return execute(params, context, state)
    except (ValueError, RuntimeError) as exc:
        if not state["history"] or state["history"][0] is before:
            state["history"].insert(0, dict(time=stamp(), text="检查未完成", sent=[], errors=[str(exc)[:350]]))
        raise
    finally:
        if state["checks"] or state["history"]:
            save_state(state, context)


def dashboard(params, state, context, page=0):
    sources = dict(state["sources"])
    for url in manual(params):
        sources[uid(url)] = dict(url=url, enabled=True, manual=True)
    cards = []
    for key, source in sources.items():
        c = state["checks"].get(key, {})
        cards.append(dict(id=key, name="蜜柑 · 我的订阅" if personal(source["url"]) else c.get("name") or source.get("name") or "等待检查",
                          enabled=source["enabled"], manual=source.get("manual", False),
                          rule=state.get("rules",{}).get(key,{}), checked=c.get("checked",""), count=c.get("count",0), matched=c.get("matched",0),
                          recent=c.get("recent",[]), error=c.get("error",""), new=c.get("new",0)))
    history = []
    for entry in state["history"][:20]:
        history.append(dict(time=entry["time"], text=entry["text"], sent=entry["sent"][:5], errors=entry["errors"], count=len(entry.get("details",[]))))
    items=wall(state,params,context)
    page=min(max(0,page),max(0,(len(items)-1)//24))
    return dict(cards=cards, wizard=params.get("_wizard",False), page=page,wallCount=len(items),wall=items[page*24:page*24+24], active=params.get("active",False), connected=connected(params), diagnose=params.get("diagnose",False),
                target=params.get("target","none"), shares=params.get("shares",[]),
                backfill=params.get("backfill",False), history=history)


def handle_page_action(action, payload, context):
    state = load_state(context)
    params = effective(context["params"], context)
    if action=="wall_page":
        return dashboard(params,state,context,int(payload.get("page",0)))
    if action in ("alias","providers","connect","disconnect","scan","rules","season","lookup","match","log","repair","retry_job"):
        return manage(action,payload,context,state,params)
    if action == "probe":
        if payload.get("api") is True:
            return probe(params)
        if "url" in payload:
            return probe(params, payload["url"])
        for url in combined(params, state):
            if uid(url) == payload.get("id"):
                return probe(params, url)
        raise ValueError("订阅已变更，请刷新状态后再试")
    if action == "status":
        return dashboard(params,state,context)
    if action in ("toggle", "remove"):
        key = payload.get("id")
        if key not in state["sources"] or state["sources"][key]["url"] in manual(params):
            raise ValueError("请在设置中修改此订阅")
        if action == "remove":
            del state["sources"][key]
            state["checks"].pop(key, None)
            save_state(state, context)
            return dashboard(params, state, context)
        if type(payload.get("enabled")) != bool:
            raise ValueError("请重新选择订阅状态")
        state["sources"][key]["enabled"] = payload["enabled"]
    elif action in ("preview", "add"):
        url = feed_url(payload.get("url","").strip())
        if len(url) > 4096:
            raise ValueError("地址过长，请检查是否只粘贴了一条订阅")
        key = uid(url)
        if key in state["sources"] or url in manual(params):
            raise ValueError("已经添加过这个订阅，请查看订阅列表")
        if len(set(manual(params)) | {s["url"] for s in state["sources"].values()}) >= 20:
            raise ValueError("最多支持 20 个订阅")
        if action == "preview":
            raw = request(url, params.get("proxy","").strip())
            items = list(entries(raw))
            return dict(name="蜜柑 · 我的订阅" if personal(url) else channel(raw), personal=personal(url), count=len(items), links=sum(len(v) for _,v in items),
                        examples=[clean(t) for t,_ in items[:5]], key=key,
                        globalFeed=urlsplit(url).hostname in MIKAN and urlsplit(url).path.lower().rstrip("/") == "/rss/classic")
        if payload.get("key") != key:
            raise ValueError("地址已改变，请重新预览")
        state["sources"][key] = dict(url=url, enabled=True, name=clean(payload.get("name","我的订阅"))[:70])
    else:
        raise ValueError("未知操作")
    save_state(state,context)
    return dashboard(params,state,context)



def select_jobs(candidates,rules,shows,done,blocked,smart,log,db):
    best, skip = {}, []
    for jid,title,kind,link,scope in candidates:
        rule = rules.get(scope,{})
        parsed = series.parse(title)
        if not series.allowed(title,rule):
            skip.append(jid)
            log(title,"独立规则过滤")
            continue
        key = jid
        if parsed:
            sid,_,_,ep = parsed
            show = shows.get(sid,{"latest":ep})
            sid = show.get("alias",sid)
            show = shows.get(sid,show)
            stopped = series.progress(show,done.get(sid,set()))["stopped"]
            if stopped or ep in show.get("owned",[]) or (smart and (ep in done.get(sid,set()) or (sid,ep) in blocked)):
                skip.append(jid)
                log(title,"已停追、已有或同集待核对")
                continue
            if smart:
                key = (sid,ep)
        rank = series.rank(title,rule)
        row = (jid,title,kind,link)
        if key in best:
            if rank>best[key][0]:
                old=best[key][1]
                best[key]=(rank,row)
            else:
                old=row
            skip.append(old[0])
            log(old[1],"同集另有优先版本")
        else:
            best[key]=(rank,row)
    with db:
        db.executemany("UPDATE jobs SET status='absent',link='' WHERE id=? AND status='queue'",[(k,) for k in skip])
    return [row for score,row in best.values()]


def effective(params,context):
    p = dict(params)
    path = Path(context["data_dir"])/"connection.json"
    if path.exists():
        config = json.loads(path.read_text(encoding="utf8"))
        if config.get("enabled"):
            p.update(token=config["token"],api_port=config["port"],target=config["target"],_wizard=True)
    return p


def media_get(params,timeout=4):
    base,token=credentials(params)
    def get(path):
        return request(base+path,token=token,timeout=timeout)
    return get


def drives(data):
    transfer=data.get("transfer") if isinstance(data,dict) else None
    targets=transfer.get("targets") if isinstance(transfer,dict) else None
    if not isinstance(targets,dict):
        return []
    out=[]
    for k in ("115","123","guangya"):
        v=targets.get(k) if isinstance(targets.get(k),dict) else {}
        out.append(dict(id=k,ready=v.get("configured") in (True,1),path=clean(str(v.get("path") or v.get("folder_name") or ""))))
    return out


def enrich(state,params,deadline):
    remaining=2
    for show in state.get("series",{}).values():
        if remaining==0 or time.monotonic()>deadline-12:
            break
        if show.get("alias") or show.get("tmdb") or time.time()-show.get("attempt",0)<86400:
            continue
        remaining-=1
        show["attempt"]=time.time()
        try:
            get=media_get(params,3)
            hits=[x for x in series.search(get,show["name"]) if series.norm(x["title"])==series.norm(show["name"])]
            if len(hits)==1:
                series.apply_match(show,hits[0],get)
        except (ValueError,RuntimeError,TypeError,AttributeError):
            continue


def wall(state,params,context):
    path=Path(context["data_dir"])/"mikan.sqlite3"
    done={}
    if path.exists():
        with closing(sqlite3.connect(path)) as db:
            done,_=series.submitted(db,state.get("series",{}))
    visible={}
    for f in combined(params,state):
        for k,eps in state["checks"].get(uid(f),{}).get("episodes",{}).items():
            dest=state.get("series",{}).get(k,{}).get("alias",k)
            visible.setdefault(dest,set()).update(eps)
    out=[]
    aliases={}
    for k,v in state.get("series",{}).items():
        if v.get("alias"):
            aliases.setdefault(v["alias"],[]).append(dict(id=k,name=v["name"],season=v["season"]))
    for k,show in state.get("series",{}).items():
        if show.get("alias"):
            continue
        progress=series.progress(show,done.get(k,set()))
        available=sorted(set(progress["gaps"]) & visible.get(k,set()))
        out.append(dict(id=k,aliases=aliases.get(k,[])[:40],**show,**progress,available=available,repair=k in state.get("repair",[])))
    return out


def manage(action,payload,context,state,params):
    key=payload.get("id","")
    book=state.setdefault("series",{})
    if action in ("providers","connect","disconnect"):
        path=Path(context["data_dir"])/"connection.json"
        config={"enabled":False}
        if action!="disconnect":
            cand=dict(params)
            if payload.get("token","").strip():
                cand.update(token=payload["token"].strip(),api_port=payload.get("port","").strip())
            available=drives(media_get(cand,7)("/api/media/providers"))
            if not available:
                raise ValueError("接口未返回网盘配置，请检查本体版本和影视探索设置")
            if action=="providers":
                return dict(drives=available)
            target=payload.get("target")
            if not any(v["id"]==target and v["ready"] for v in available):
                raise ValueError("请在本体配置网盘和目录后重新读取")
            if not cand.get("token"):
                raise ValueError("请先在向导填写 OpenAPI 令牌")
            config=dict(enabled=True,token=credentials(cand)[1],target=target,port=cand.get("api_port",""))
        tmp=path.with_suffix(".tmp")
        with tmp.open("w",encoding="utf8") as f:
            os.chmod(tmp,0o600)
            json.dump(config,f)
        tmp.replace(path)
        return dashboard(effective(context["params"],context),state,context)
    if action=="log":
        i=int(payload.get("index",0))
        if not 0<=i<len(state["history"]):
            raise ValueError("请刷新记录")
        row=state["history"][i]
        return dict(details=row.get("details",[]),holds=row.get("holds",[]),sent=row.get("sent",[]))
    if action=="retry_job":
        ticket=payload.get("ticket","")
        if not re.fullmatch("[0-9a-f]{12}",ticket) or payload.get("confirmed") is not True:
            raise ValueError("请先确认网盘未收到任务")
        with closing(sqlite3.connect(Path(context["data_dir"])/"mikan.sqlite3")) as db,db:
            if db.execute("UPDATE jobs SET status='queue',ticket=NULL WHERE ticket=? AND status='hold'",(ticket,)).rowcount!=1:
                raise ValueError("该编号已处理或已失效")
        return {"queued":True}
    if action in ("rules","scan"):
        if key not in {uid(f) for f in combined(params,state)}:
            raise ValueError("请先启用该订阅")
        if action=="rules":
            rule={k:str(payload.get(k,"")).strip()[:500] for k in ("include","exclude","groups","quality")}
            if rule["quality"] not in ("auto","2160","1080","720"):
                raise ValueError("请选择分辨率")
            state.setdefault("rules",{})[key]=rule
        else:
            try:
                execute(dict(params,active=False,_only=key),context,state)
            finally:
                save_state(state,context)
    else:
        if key not in book:
            raise ValueError("请刷新追更列表")
        show=book[key]
        if action=="alias":
            dest=payload.get("dest")
            if dest=="":
                show.pop("alias",None)
            else:
                if dest==key or dest not in book or book[dest].get("alias") or any(x.get("alias")==key for x in book.values()):
                    raise ValueError("请选择另一张主卡片，归并前先解除已有的从属关系")
                show["alias"]=dest
                book[dest]["latest"]=max(show["latest"],book[dest]["latest"])
        elif action=="season":
            total=str(payload.get("total") or 0)
            if not re.fullmatch(r"[0-9]{1,3}",total):
                raise ValueError("总集数请填 1 至 999，未知请留空")
            owned=series.parse_owned(str(payload.get("owned","")))
            if int(total) and max(owned,default=0)>int(total):
                raise ValueError("已拥有集数超过总集数")
            show.update(total=int(total),manual_total=bool(int(total)),owned=owned,
                        stop=payload.get("stop") is True,auto=payload.get("auto") is True,
                        ended=payload.get("ended") is True)
        elif action=="repair":
            if not params.get("active") or params.get("diagnose"):
                raise ValueError("请先开启自动转存并关闭仅测试连接")
            item=next(v for v in wall(state,params,context) if v["id"]==key)
            if item["stopped"] or not item["available"]:
                raise ValueError("已停追或当前订阅没有可补集数")
            if key not in state.setdefault("repair",[]):
                state["repair"].append(key)
        elif action=="lookup":
            hits=series.search(media_get(params),str(payload.get("name") or show["name"])[:100])
            state["matches"]={key:hits}
            save_state(state,context)
            return {"items":hits}
        elif action=="match":
            item=next((x for x in state.get("matches",{}).get(key,[]) if x["tmdb"]==payload.get("tmdb")),None)
            if not item:
                raise ValueError("请重新搜索片名")
            series.apply_match(show,item,media_get(params,7))
    save_state(state,context)
    return dashboard(params,state,context)

