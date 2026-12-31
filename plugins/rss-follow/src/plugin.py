"""番剧追更 · TgtoDrive 插件。Python 3.13。
在订阅番剧中追番或添加备用 RSS，预览后核对影视探索保存目录，选网盘并开启自动转存。
在基础设置填写 OpenAPI 令牌，兼容原有容器配置。
每六小时按已保存设置运行。data_dir/mikan.sqlite3 保存队列、指纹和提交状态。
待处理资源含原链接，请保护持久卷。不会删除网盘文件，不下载种子，不回调插件运行接口。
"""
import html
from datetime import datetime, timezone, timedelta
import base64
import series
import staging
import reconcile
import follow
import mikan
import animehub
import control
import chase
import drive_guard as guard
import hashlib
import json
import os
import re
import sqlite3
import socket
import ssl
import time
import xml.etree.ElementTree as ET
from contextlib import closing, suppress
from contextvars import ContextVar
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit, parse_qs, quote
from urllib.request import build_opener, ProxyHandler, HTTPRedirectHandler, Request, getproxies_environment

MIKAN = {"mikanani.me", "www.mikanani.me", "mikanime.tv"}
DRIVES = {"115", "123", "guangya"}
LINK = re.compile(r"""(?:magnet:\?|ed2k://|https?://)[^\s<>"'，。；【】]+""", re.I)


class Rejected(RuntimeError):
    """服务明确拒绝，未受理，可在下一轮有限重试。"""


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
    if any(u.hostname.lower().rstrip(".")==d or u.hostname.lower().rstrip(".").endswith("."+d) for d in ("tmdb.org","themoviedb.org")):raise ValueError("请使用订阅源地址")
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


_batch_deadline=ContextVar("batch_deadline",default=None)
_page_deadline=None


_drive_context=ContextVar("drive_context",default=None)
_network=ContextVar("rss_network",default=None)


def network_summary(context,counts=None):
    path=Path(context["data_dir"])/"requests.sqlite3"
    day=int((time.time()+28800)//86400)
    if not counts and not path.exists():return {}
    try:
        with closing(sqlite3.connect(path,timeout=0.2)) as db,db:
            if counts:
                db.execute("CREATE TABLE IF NOT EXISTS daily(day INTEGER,kind TEXT,n INTEGER,PRIMARY KEY(day,kind))")
                db.execute("DELETE FROM daily WHERE day<>?",(day,))
                db.executemany("INSERT INTO daily VALUES(?,?,?) ON CONFLICT(day,kind) DO UPDATE SET n=n+excluded.n",
                               [(day,k,v) for k,v in counts.items()])
            return dict(db.execute("SELECT kind,n FROM daily WHERE day=?",(day,)))
    except sqlite3.Error:return {}


def measured(fn,context,*args):
    counts={}
    key=_network.set(counts)
    current=_drive_context.set(context)
    try:return fn(*args,context)
    finally:
        _drive_context.reset(current)
        _network.reset(key)
        if counts:network_summary(context,counts)


def request(url, proxy="", token="", body=None, timeout=None):
    dest=urlsplit(url)
    host=(dest.hostname or "").lower().rstrip(".")
    if any(host==d or host.endswith("."+d) for d in ("tmdb.org","themoviedb.org")) or (
            token and dest.path.startswith(("/api/media/search","/api/media/details/","/api/organize-history/recognize-test"))):
        raise RuntimeError("已禁止外部影视资料查询")
    kind="inventory" if token and "/inventory/" in dest.path else "ttd" if token else "mikan" if host in MIKAN else "rss"
    counts=_network.get()
    if _page_deadline is not None:
        left=_page_deadline-time.monotonic()
        if left<0.4:
            raise RuntimeError("页面检查时间不足，请到插件设置运行完整检查")
        timeout=min(timeout or 6,left)
    budget=_batch_deadline.get()
    if budget is not None and (not token or body is None or url.endswith(("/resources/preview","/resources/search"))):
        left=budget-time.monotonic()
        if left<0.4:raise RuntimeError("本批读取时间不足，等待下次检查")
        timeout=min(timeout or 6,left)
    proxies = {}
    if not token:
        if proxy:
            proxies = {"http": proxy, "https": proxy}
        elif urlsplit(url).hostname in MIKAN:
            env=getproxies_environment()
            proxies={k:env.get(k) or env["all"] for k in ("http","https") if env.get(k) or env.get("all")}
    opener = build_opener(ProxyHandler(proxies), NoRedirect())
    headers = {"User-Agent": "RSSFollow/0.1.21", "Accept-Encoding": "identity"}
    if url.startswith(mikan.ROOT+"/Home/Episode/") and not token:headers["Cookie"]="mikan-ui=yuzu"
    if host=="api.bgm.tv":
        headers.update({"User-Agent":"YKT4896/TgtoDrive-Plugins/0.1.21 (https://github.com/YKT4896/TgtoDrive-Plugins)","Content-Type":"application/json"})
    if token:
        headers.update({"Authorization": "Bearer " + token, "Content-Type": "application/json"})
    try:
        req = Request(url, None if body is None else json.dumps(body).encode(), headers)
        if counts is not None:counts[kind]=counts.get(kind,0)+1
        with opener.open(req, timeout=timeout or (30 if token else 12)) as res:
            # 搜索页后半段是大型资源表，只读包含番剧卡片的开头。
            data = res.read(524288 if not token and host in MIKAN and dest.path=="/Home/Search" else 4194305)
            mime = res.headers.get_content_type()
    except HTTPError as exc:
        exc.close()
        if token and body is not None and exc.code==429:
            error=Rejected("HTTP 429，服务限流")
            error.retry_after=exc.headers.get("Retry-After") if exc.headers else None
            raise error from None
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
            raise RuntimeError("TgtoDrive 本体接口" + detail + "，请在「高级设置」核对本体内部端口") from None
        route = "指定代理" if proxy else "容器代理设置" if urlsplit(url).scheme in proxies else "直连"
        raise RuntimeError(f"{route} · {detail}。请重试或点「测试连接」查看 RSS 和 TTD 的网络状态。") from None
    if len(data) > 4194304:
        raise RuntimeError("响应超过 4 MiB")
    if not token:
        if personal(url) and (mime == "text/html" or data.lstrip().lower().startswith(b"<html")):
            raise RuntimeError("蜜柑返回了网页，请检查访问限制并重新复制个人 RSS 完整链接")
        return data
    try:
        if mime == "application/json" or mime.endswith("+json"):
            result = json.loads(data)
            if token and _drive_context.get() and dest.path.endswith(("/api/115/openapi-cookie","/api/media/resources/offline","/api/media/resources/transfer")):
                provider=(body or {}).get("provider","115")
                guard.inspect(_drive_context.get(),provider,result)
                if isinstance(result,dict):guard.inspect(_drive_context.get(),provider,result.get("data"))
            # TTD 8.11.1 的配置和历史接口并非统一的 data 包装。
            if isinstance(result,dict) and not result.get("error") and body is None:
                if dest.path.endswith("/api/env") and result.get("success",True) is True and isinstance(result.get("sections"),dict):
                    return result["sections"]
                if result.get("success") is True:
                    if dest.path.endswith("/api/proxy_settings") and "web_proxy" in result:
                        return {"web_proxy":result["web_proxy"]}
                    if dest.path.endswith(("/api/transfer-history","/api/organize-history")) and "source_data" in result:
                        return result
            if isinstance(result, dict) and result.get("success") is True and not result.get("error"):
                inner = result.get("data")
                if kind=="inventory" and inner is None and any(k in result for k in ("servers","items","works","present","comparison")):
                    inner=result
                if isinstance(inner, dict) and (inner.get("success") is False or inner.get("error")):
                    raise RuntimeError("接口返回失败，请检查本体的任务记录")
                return result if url.endswith("/api/115/openapi-cookie") and "cookie" in result else inner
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


def entries(data, details=False, dates=None, sizes=None, covers=None):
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
        if covers is not None:
            art=mikan.rss_cover(item)
            if art:covers[title]=art
        if sizes is not None:
            size=next((e.get("length") for e in item.iter() if tag(e)=="enclosure" and e.get("length","").isdigit()),"")
            if size and len(size)<=16:
                sizes[title]=int(size)/1048576
        if dates is not None:
            dates[title]=next((clean(e.text)[:55] for e in item.iter() if tag(e) in ("pubdate","published","updated") and e.text),"")
        parts = [v for e in item.iter() for v in (e.text, e.get("href"), e.get("url"), e.get("magnetURI"), e.tail) if v]
        parts.extend("magnet:?xt=urn:btih:"+e.text.strip() for e in item.iter()
                     if tag(e)=="infohash" and e.text and re.fullmatch("[a-fA-F0-9]{40}",e.text.strip()))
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
            raise ValueError("请在「高级设置」填入 1 到 65535 的内部端口，通常留空即可")
        base = f"http://127.0.0.1:{int(port)}"
    else:
        # 旧版令牌只用于原有地址，不允许表单更改它的发送目标。
        base = os.getenv("TGTO_OPENAPI_BASE_URL", "").strip().rstrip("/")
        token = os.getenv("TGTO_OPENAPI_TOKEN", "").strip()
    if not base or not token:
        raise ValueError("请在「实用工具 → OpenAPI」创建访问令牌，粘贴到「基础设置」并保存")
    token = re.sub(r"^Bearer\s+", "", token, flags=re.I)
    if not re.fullmatch(r"[!-~]+", token) or token.lower().startswith(("http://", "https://")):
        raise ValueError("请只粘贴 OpenAPI 访问令牌，RSS 链接请填到订阅地址栏")
    if address(base).query or address(base).fragment:
        raise ValueError("主程序地址不能含查询参数或片段")
    return base, token


def api_config(params):
    base, token = credentials(params)

    def call(action, body):
        data=request(base + "/api/media/resources/" + action, token=token, body=body)
        if action in ("offline","transfer"):
            if (not isinstance(data,dict) or data.get("provider",body["provider"])!=body["provider"]
                    or str(data.get("submitted_count",1))!="1"):
                raise RuntimeError("转存回执与单项任务不符，请核对目标网盘")
        return data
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
    if len(rows)!=1 or not isinstance(rows[0],dict):
        raise RuntimeError("预览未返回唯一资源")
    row = rows[0]
    url = row.get("share_url")
    if row.get("link_type") in ("page", "resolve") or row.get("resolve_id") or row.get("points") or row.get("unlock_points") not in (None,0,"0"):
        return None
    if not isinstance(url, str) or not url:
        raise RuntimeError("预览缺少 share_url")
    src,preview=identify(link),identify(url)
    if not src or not preview or src[:2]!=preview[:2]:
        raise RuntimeError("预览链接与原资源不一致")
    payload = {"source": "plugin:mikan-rss:rss"}
    if kind == "分享":
        provider = row.get("provider")
        if not isinstance(provider,str) or provider not in shares:
            return None
        payload.update(provider=provider, share_url=url)
        return "transfer", payload
    allowed = row.get("supported_targets")
    if allowed is not None and (not isinstance(allowed,list) or target not in allowed):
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
        params["_route"]="手动代理"
        return proxy
    if "_proxy" in params:
        params.setdefault("_route","手动代理" if params["_proxy"] else "容器网络")
        return params["_proxy"]
    params["_proxy"]=""
    params["_route"]="容器网络"
    if connected(params):
        try:
            config=media_get(params,2)("/api/proxy_settings")
            value=config.get("proxy") or config.get("web_proxy")
            if isinstance(value,dict):
                value=value.get("url") or value.get("http") or value.get("https")
            if value:
                value=str(value).strip()
                u=address(value)
                if u.scheme=="http" and u.port and not (u.path.strip("/") or u.query or u.fragment):
                    params["_proxy"]=value
                    params["_route"]="TTD 全局代理"
                else:
                    params["_route"]="代理格式不支持，使用容器网络"
        except follow.ERRORS:
            params["_route"]="未读取到 TTD 代理，使用容器网络"
    if not params["_proxy"]:
        env=getproxies_environment()
        params["_route"]="容器环境代理（按域名排除）" if env.get("https") or env.get("all") else "容器直连（没有可用的 TTD 代理）"
    return params["_proxy"]


def feed_stats(items,shows=None,relevant=None):
    """只计算当前 RSS 快照，不把历史栏目或合集展开为单集。"""
    shows=shows or {}
    allowed=None if relevant is None else {item[0] for item in relevant}
    hashes=set()
    episodes=set()
    titles=set()
    ids=set()
    links=filtered=unknown=empty=packs=0
    notes=[]
    for item in items:
        title,found=item[:2]
        links+=len(found)
        duplicate=bool(found) and hashes.issuperset(found)
        hashes.update(found)
        part=series.parse(clean(title)) or series.collection(clean(title))
        if not found:
            empty+=1
            note="无支持的资源链接"
        elif allowed is not None and title not in allowed:
            filtered+=1
            note="被关键词规则过滤"
        elif not part:
            unknown+=1
            note="标题未识别季集"
        else:
            sid,name,season,ep=part[:4]
            sid=shows.get(sid,{}).get("alias",sid)
            ids.add(sid)
            show=shows.get(sid,{})
            season=show.get("season",season)
            key=("id",show["bangumi"]) if show.get("bangumi") else ("name",series.norm(show.get("name",name)))
            titles.add(key)
            if len(part)>4:
                packs+=1
                note="合集"
            else:
                pos=(key,season,ep)
                note=f"S{season:02}E{ep:02}"+(" · 同集其他版本" if pos in episodes and not duplicate else "")
                episodes.add(pos)
        if len(notes)<10:notes.append(note+(" · 链接重复" if duplicate else ""))
    return dict(unique=len(hashes),duplicates=links-len(hashes),titles=len(titles),episodes=len(episodes),
                packs=packs,filtered=filtered,unknown=unknown,empty=empty,notes=notes,ids=sorted(ids))


def probe(params, url=None, shows=None, quick=False):
    start = time.monotonic()
    targets = []
    try:
        if url is None:
            if not connected(params):
                return {"status": "未配置", "detail": "仅查看订阅无需令牌。要自动转存，请在「实用工具 → OpenAPI」创建访问令牌，粘贴到「基础设置」。", "ms": None}
            base, token = credentials(params)
            data = request(base + "/api/media/providers", token=token, timeout=3 if quick else 8)
            if not isinstance(data, (dict, list)):
                raise RuntimeError("接口响应格式异常，请核对 TgtoDrive 地址")
            targets = drives(data)
            detail = "本体接口可用，令牌已通过验证。未测试网盘写入。"
            if not quick:
                checked_proxy(params)
                detail+="RSS · "+params["_route"]
        else:
            url = feed_url(url.strip())
            raw = request(url, checked_proxy(params), timeout=8)
            items=list(entries(raw))
            stats=feed_stats(items,shows)
            label = "蜜柑个人 RSS" if personal(url) else "订阅源"
            detail = (f"{label}可读取，{len(items)} 条内容，筛选前 {stats['unique']} 个不同资源链接"
                      f"（重复 {stats['duplicates']} 个），识别出 {stats['episodes']} 个不同单集、{stats['titles']} 部作品。"
                      f"合集 {stats['packs']} 条，未识别季集 {stats['unknown']} 条，无支持链接 {stats['empty']} 条。")
        status = "通过"
    except (RuntimeError, ValueError) as exc:
        status = "失败"
        detail = str(exc) if isinstance(exc, RuntimeError) or not isinstance(exc, UnicodeError) else "请检查网址编码"
    return {"status": status, "detail": detail, "ms": round((time.monotonic()-start)*1000), "targets":targets,"route":params.get("_route","")}


def source_probe(params,state,url):
    source=state["sources"].get(uid(url),{})
    if not source.get("mid"):return probe(params,url,state.get("series"))
    start=time.monotonic()
    try:
        rows=read_independent(source,state["series"][source["sid"]],params,state,start+8,lambda *_:None,{},{})
        status="通过"
        detail=f"匹配 {len(rows)} 条 · 失败站点 {len(source['failed_sites'])} 个"
    except follow.ERRORS:
        status,detail="失败","未能读取资源，请重新检测资源站"
    return dict(status=status,detail=detail,ms=round((time.monotonic()-start)*1000))


def connection_report(params, state):
    checks=[("TgtoDrive",probe(params))]
    rows = [[name, r["status"], "—" if r["ms"] is None else str(r["ms"])+" ms", r["detail"]] for name,r in checks]
    return {"ui": [{"type":"table", "label":"连接测试 · 未提交下载", "headers":["检查项","结果","耗时","说明"],"rows":rows}],
            "checks": dict(checks), "accepted":0}


def merge_mikan_titles(shows):
    """仅合并已确认同一蜜柑条目的同季译名。保留有用户自定义进度的卡片。"""
    groups={}
    explicit={}
    for x in shows.values():
        if x.get("bangumi") and (x.get("explicit_season") or x["season"]>1) and not x.get("alias"):
            explicit.setdefault(x["bangumi"],set()).add(x["season"])
    for sid,x in shows.items():
        if x.get("bangumi") and not x.get("alias") and not x.get("separate"):
            seasons=explicit.get(x["bangumi"],set())
            season=next(iter(seasons)) if len(seasons)==1 and x.get("implicit_season") and not x.get("explicit_season") else x["season"]
            groups.setdefault((x["bangumi"],season),[]).append(sid)
    parents={x.get("alias") for x in shows.values()}
    for (_,season),keys in groups.items():
        if len(keys)<2 or len({shows[k]["tmdb"] for k in keys if shows[k].get("tmdb")})>1:
            continue
        def custom(k):
            return k in parents or any(shows[k].get(v) for v in ("stop","manual_total","owned","preferred","quality","subtitle","ended","manual_match")) or shows[k].get("auto") is False
        main=max(keys,key=lambda k:(bool(shows[k].get("official")),shows[k]["season"]==season,custom(k),bool(shows[k].get("tmdb")),bool(shows[k].get("poster"))))
        dest=shows[main]
        for k in keys:
            if k==main or custom(k):
                continue
            x=shows[k]
            x["alias"]=main
            dest["latest"]=max(dest["latest"],x["latest"])
            dest["groups"]=list(dict.fromkeys(dest.get("groups",[])+x.get("groups",[])))[:12]


def catalog(context):
    db=sqlite3.connect(Path(context["data_dir"])/"resources.sqlite3")
    db.row_factory=sqlite3.Row
    db.executescript("""
        CREATE TABLE IF NOT EXISTS discovery(mid TEXT PRIMARY KEY, card TEXT, calendar REAL, seen REAL);
        CREATE TABLE IF NOT EXISTS resources(
          feed TEXT, sid TEXT, lane TEXT, digest TEXT, title TEXT, ep INTEGER, kind TEXT,
          hash TEXT, mb REAL, published TEXT, seen REAL, current INTEGER,
          PRIMARY KEY(feed,sid,lane,digest));
        CREATE TABLE IF NOT EXISTS tracks(
          feed TEXT, sid TEXT, lane TEXT, mid TEXT, gid TEXT, baseline INTEGER,
          PRIMARY KEY(feed,sid,lane));
        CREATE TABLE IF NOT EXISTS lanes(
          feed TEXT, sid TEXT, lane TEXT, anchor TEXT, active INTEGER, checked REAL DEFAULT 0,
          due REAL DEFAULT 0, failed INTEGER DEFAULT 0, label TEXT DEFAULT '',
          PRIMARY KEY(feed,sid,lane));
    """)
    return db


def store_resource(db,fid,sid,lane,title,ep,links,dates,sizes):
    for key,(kind,link) in links.items():
        digest=identify(link)[1] if kind=="磁力" else ""
        db.execute("INSERT OR REPLACE INTO resources VALUES(?,?,?,?,?,?,?,?,?,?,?,1)",
                   (fid,sid,lane,key,clean(title),ep,kind,digest,sizes.get(title,0),dates.get(title,""),time.time()))


def snapshot(db,feed,items,shows,dates,sizes,single_id):
    fid=uid(feed)
    db.execute("UPDATE resources SET current=0 WHERE feed=? AND lane=''",(fid,))
    # v0.1.3 已核实的栏目升级后仍需用原详情页确认字幕组编号。
    db.execute("""UPDATE lanes SET active=CASE WHEN lane LIKE 'account-%' THEN active WHEN active AND length(lane)=24 AND label!=''
                AND NOT EXISTS(SELECT 1 FROM tracks t WHERE t.feed=lanes.feed AND t.sid=lanes.sid
                AND t.lane=lanes.lane) THEN 1 ELSE 0 END WHERE feed=?""",(fid,))
    anchors={}
    for t,links,_ in items:
        p=series.parse(clean(t)) or series.collection(clean(t))
        if not p or not links:
            continue
        sid,name,season,ep=p[:4]
        show=shows.setdefault(sid,dict(name=name,season=season,latest=ep))
        show["latest"]=max(show["latest"],ep)
        if len(p)==4:
            store_resource(db,fid,sid,"",t,ep,links,dates,sizes)
        if single_id:
            show["bangumi"]=single_id
        if personal(feed):
            lane=uid(follow.group(t))
            for kind,link in links.values():
                if kind=="磁力":
                    anchors.setdefault((sid,lane),identify(link)[1])
                    break
    for (sid,lane),anchor in anchors.items():
        db.execute("""INSERT INTO lanes(feed,sid,lane,anchor,active) VALUES(?,?,?,?,1)
                    ON CONFLICT(feed,sid,lane) DO UPDATE SET active=1,anchor=excluded.anchor,
                    due=CASE WHEN anchor=excluded.anchor THEN due ELSE 0 END,
                    checked=CASE WHEN anchor=excluded.anchor THEN checked ELSE 0 END""",(fid,sid,lane,anchor))


def internal_gaps(show,cfg):
    if not cfg.get("inventory",True) or not cfg.get("fill_gaps",False) or not follow.verified(show):return set()
    have=show.get("inventory",[])
    if len(have)<2:return set()
    lo,hi=min(have),max(have)
    return {ep for ep in follow.missing(show) if lo<ep<hi and not future_episode(show,ep)}-set(show.get("ignored",[]))-set(show.get("owned",[]))


def auto_fill(show,cfg,ep=None):
    if show.get("stockAlarm"):return False
    if cfg.get("_policy") in ("view","new") or (cfg.get("_policy")=="fill" and not cfg.get("inventory",True)):return False
    if show.get("fill_override",cfg.get("auto_fill",False)):return True
    if show.get("fill_override") is False:return False
    holes=internal_gaps(show,cfg)
    return bool(holes) if ep is None else ep in holes


def schedule_due(show):
    if not animehub.number(show.get("bgm")) or show.get("ended") or long_hold(show):return False
    return time.time()>=show.get("calendar_retry",0)


def update_schedule(show,cfg,deadline):
    """只接受同一条目的连续正片日期。缺资料或更新失败时保留常规探测。"""
    if not cfg.get("metadata",True) or not schedule_due(show) or time.monotonic()+3>=deadline:return
    now=time.time()
    bid=str(show["bgm"])
    show["calendar_retry"]=now+3600
    try:
        data=json.loads(request(animehub.API+"/v0/episodes?subject_id="+bid+"&type=0&limit=100",checked_proxy(cfg),timeout=2))
        rows=data["data"]
        if not rows or len(rows)!=data.get("total"):return
        days={}
        for row in rows:
            if str(row["subject_id"])!=bid or row["type"]!=0:return
            n=int(row["sort"])
            if n!=row["sort"] or n in days or not 1<=n<=999:return
            days[n]=datetime.strptime(row["airdate"],"%Y-%m-%d").date().isoformat()
        if sorted(days)!=list(range(1,len(days)+1)):return
        dates=[days[n] for n in sorted(days)]
        if dates!=sorted(dates):return
    except (RuntimeError,ValueError,TypeError,KeyError,OverflowError,AttributeError):
        return
    today=time.strftime("%Y-%m-%d",time.gmtime(now+28800))
    aired=sum(d<=today for d in dates)
    show.update(aired=aired,calendar_retry=now+STOCK_INTERVAL,last_air=dates[-1])
    if not show.get("manual_total") and show.get("total") and len(days)>show["total"]:
        show["total"]=len(days)
    if aired<len(days):
        show["next_air"]=[days[aired+1],aired+1]
        show["calendar_retry"]=min(show["calendar_retry"],datetime.fromisoformat(days[aired+1]+"T00:00:00+08:00").timestamp())
    else:
        show.pop("next_air",None)


def official_aired(show):
    if not follow.verified(show) or not 0<=time.time()-show.get("comparison_at",0)<STOCK_INTERVAL:return set()
    aired=set(show.get("official_aired",[]))
    nxt=show.get("next_air")
    if nxt and nxt[0]<=time.strftime("%Y-%m-%d",time.gmtime(time.time()+28800)) and nxt[1] not in aired:return set()
    return aired


def tracking_state(show):
    nxt=show.get("next_air")
    future=nxt and future_episode(show,nxt[1])
    if future and nxt[1]==1 and not show.get("latest") and not show.get("inventory") and not follow.stock_gaps(show):return "未开播"
    if not follow.verified(show) or show.get("stock_reason")=="缺号字段待核实":return "待核实"
    if follow.stock_gaps(show):return "待补集"
    have=set(show.get("inventory",[]))|set(show.get("owned",[]))
    total=show.get("total",0)
    official=official_aired(show)
    if official and official<=have and max(show.get("latest",0),show.get("aired",0))<=max(official):
        if not future and total and set(range(1,total+1))<=have:return "已收齐"
        return "已追平"
    if future:
        end=nxt[1]-1
        if max(show.get("latest",0),show.get("aired",0))>end:return "追更中"
        if end and set(range(1,end+1))<=have:return "已追平"
    elif total and not nxt and max(show.get("latest",0),show.get("aired",0))<=total and set(range(1,total+1))<=have:
        return "已收齐"
    return "追更中"


def upgrade_due(show,cfg,ep):
    if not show.get("independent") or not follow.verified(show) or cfg.get("_force_search"):return True
    return (int(show.get("saved_quality",{}).get(str(ep),0))<2160 and
            time.time()-show.get("upgrade_checked",0)>=86400)


def allow_upgrade(show,cfg,ep,sent):
    return (not show.get("stockAlarm") and not cfg.get("_noUpgrade") and show.get("upgrade",cfg.get("upgrade",False)) and ep in sent and upgrade_due(show,cfg,ep)
            and ep not in show.get("owned",[]) and not any(show.get(k) for k in ("stop","unfollowed","stock_block"))
            and not future_episode(show,ep))


def future_episode(show,ep):
    if ep in official_aired(show):return False
    nxt=show.get("next_air")
    return bool(nxt and ep>=nxt[1] and nxt[0]>time.strftime("%Y-%m-%d",time.gmtime(time.time()+28800)))


def resume_tracks(db,fid,shows,cfg,repairs,refresh=False):
    # 个人源是滑动窗口。只有核实过栏目或用户直接导入的单番才可独立追新。
    for sid,lane,mid in db.execute("SELECT sid,lane,mid FROM tracks WHERE feed=?",(fid,)):
        if sid not in shows or lane.startswith("account-"):
            continue
        dest=shows[sid].get("alias",sid)
        db.execute("""UPDATE lanes SET active=1,due=CASE WHEN ? THEN 0 ELSE due END
                      WHERE feed=? AND sid=? AND lane=?""",(refresh,fid,sid,lane))
        if not lane.startswith(("import-","account-")) and (auto_fill(shows.get(dest,{}),cfg) or dest in repairs):
            db.execute("""INSERT INTO lanes(feed,sid,lane,anchor,active,label)
                VALUES(?,?,?,?,1,'备用 · 其他字幕组') ON CONFLICT(feed,sid,lane)
                DO UPDATE SET active=1,due=CASE WHEN ? THEN 0 ELSE due END""",
                (fid,dest,"backup-"+mid,mid,refresh))


def due_lanes(db,fid,shows):
    rows=db.execute("SELECT * FROM lanes WHERE feed=? AND active AND due<=? ORDER BY due,checked",(fid,time.time()))
    for row in rows:
        show=shows.get(row["sid"],{})
        dest=shows.get(show.get("alias"),show)
        if dest and not series.progress(dest,set())["stopped"]:
            yield row


def fetch_lane(db,row,shows,cfg):
    fid,sid,lane,anchor=(row[k] for k in ("feed","sid","lane","anchor"))
    if lane.startswith(("import-","backup-","account-")):
        return fetch_series_lane(db,row,shows,cfg)
    show=shows[sid]
    try:
        proxy=checked_proxy(cfg)
        known=db.execute("SELECT mid,gid FROM tracks WHERE feed=? AND sid=? AND lane=?",(fid,sid,lane)).fetchone()
        raw=b""
        if known:
            mid,gid=known
            name=row["label"]
        else:
            raw=request("https://mikanani.me/Home/Episode/"+anchor,proxy,timeout=3)
            data=mikan.episode(raw,anchor)
            mid,gid=data["mid"],data["gid"]
            if not mid or not gid:raise ValueError()
            name=clean(data["label"]) or "栏目 "+gid
        if show.get("bangumi",mid)!=mid:
            raise ValueError()
        url="https://mikanani.me/RSS/Bangumi?bangumiId="+mid+"&subgroupid="+gid
        dates,sizes={},{}
        found=[]
        verified=bool(known)
        alternate=""
        for title,links in entries(request(url,proxy,timeout=4),dates=dates,sizes=sizes):
            parsed=series.parse(clean(title)) or series.collection(clean(title))
            if not parsed or parsed[2]!=show["season"]:
                continue
            magnets={k:v for k,v in links.items() if v[0]=="磁力"}
            suffix=re.search(r"\s+/\s+(.+?)(?=\s+(?:\[|-\s*\d|S\d+E\d+))",title,re.I)
            alt=series.norm(suffix[1]) if suffix else ""
            if parsed[0]==sid and any(identify(v[1])[1]==anchor for v in magnets.values()):
                verified=True
                alternate=alt
            if len(parsed)==4 and magnets:
                found.append((title,parsed,magnets,alt))
        if not verified:
            raise ValueError()
        # 同一栏目内，季号与第二片名均一致才接受不同译名。保留已有人工归类。
        accepted=[]
        for title,parsed,magnets,alt in found:
            other,name2,season,ep=parsed
            if other!=sid:
                parent=show.get("alias",sid)
                if shows.get(other,{}).get("alias")!=parent and (not alternate or alt!=alternate or len(alt)<5 or show.get("separate")):
                    continue
                if other in shows and shows[other].get("alias")!=parent:
                    continue
                shows.setdefault(other,dict(name=name2,season=season,latest=ep,alias=parent,bangumi=mid))
            accepted.append((title,ep,magnets))
        dest=shows.get(show.get("alias"),show)
        dest["latest"]=max([dest["latest"]]+[ep for _,ep,_ in accepted])

        with db:
            db.execute("UPDATE resources SET current=0 WHERE feed=? AND sid=? AND lane=?",(fid,sid,lane))
            db.execute("INSERT OR IGNORE INTO tracks VALUES(?,?,?,?,?,?)",(fid,sid,lane,mid,gid,dest["latest"]))
            for title,ep,links in accepted:
                store_resource(db,fid,sid,lane,title,ep,links,dates,sizes)
            db.execute("UPDATE lanes SET checked=?,due=?,failed=0,label=? WHERE feed=? AND sid=? AND lane=?",
                       (time.time(),time.time()+interval(cfg)*3500,name,fid,sid,lane))
        show["bangumi"]=mid
        if not known:mikan.apply(show,data)
        return True
    except follow.ERRORS:
        delay=min(21600,900*2**min(row["failed"],5))
        with db:
            db.execute("UPDATE lanes SET failed=failed+1,due=? WHERE feed=? AND sid=? AND lane=?",
                       (time.time()+delay,fid,sid,lane))
        return False


def resource_rows(db,fid):
    return db.execute("""SELECT r.*,l.label,t.baseline,
      (r.current AND (r.lane='' OR (l.active AND l.failed=0 AND l.checked>?))) AS usable
      FROM resources r LEFT JOIN lanes l USING(feed,sid,lane) LEFT JOIN tracks t USING(feed,sid,lane) WHERE r.feed=? ORDER BY r.rowid""",(time.time()-86400,fid))


def cached_extras(db,fid,shows,items,cfg,wanted,picks,sizes):
    seen={k for _,links,_ in items for k in links}
    for row in resource_rows(db,fid):
        key=row["digest"]
        if not row["lane"] or not row["usable"] or key in seen:
            continue
        show=shows.get(row["sid"])
        if not show:
            continue
        sid=show.get("alias",row["sid"])
        parsed=series.parse(row["title"])
        if not parsed or shows.get(parsed[0],{}).get("alias",parsed[0])!=sid:
            continue
        ep=row["ep"]
        fresh=row["baseline"] is not None and ep>row["baseline"]
        if ep>min(shows[sid]["latest"],shows[sid].get("total") or 999) or not (fresh or auto_fill(shows[sid],cfg) or sid in wanted or picks.get(sid,{}).get(str(ep))==key):
            continue
        seen.add(key)
        sizes[row["title"]]=row["mb"]
        yield row["title"],{key:("磁力","magnet:?xt=urn:btih:"+row["hash"])},("live-" if fresh else "extra-")+key


def search_magnet(row,sources,season,ep):
    if not isinstance(row,dict) or row.get("source") not in sources or row.get("link_type") not in ("magnet","offline"):
        return
    if row.get("resolve_id") or row.get("resolve") or row.get("points") or row.get("unlock_points") not in (None,0,"0"):
        return
    info=row.get("episode")
    if info is None:info={}
    if not isinstance(info,dict) or row.get("is_complete") or info.get("is_complete"):
        return
    for value,expected in ((row.get("season"),season),(info.get("season_num"),season),
                           (row.get("episode_start"),ep),(row.get("episode_end"),ep),
                           (info.get("episode_num"),ep),(info.get("end_episode_num"),ep)):
        if value is not None and str(value)!=str(expected):return
    if not isinstance(row.get("title"),str) or not isinstance(row.get("share_url"),str):return
    parsed=series.parse(row["title"])
    if not parsed or parsed[3]!=ep:return
    rec=identify(row["share_url"])
    if rec and rec[0]=="磁力":return rec


def historical(cfg,items,shows,done,wanted,sizes,deadline,log):
    visible={}
    for title,links,_ in items:
        p=series.parse(clean(title))
        if p and links:
            visible.setdefault(shows.get(p[0],{}).get("alias",p[0]),set()).add(p[3])
    extras=[]
    sources=None
    if cfg.get("_direct") in shows:visible.setdefault(cfg["_direct"],set())
    for sid in sorted(visible,key=lambda k:shows.get(k,{}).get("checked_history",0)):
        show=shows.get(sid)
        if not show or show.get("alias") or (cfg.get("_season") and sid!=cfg["_season"]) or not (auto_fill(show,cfg) or sid in wanted):
            continue
        progress=series.progress(show,done.get(sid,set()))
        gaps=(follow.missing(show) if cfg.get("inventory",True) else set(progress["gaps"]))-visible[sid]
        gaps-=set(show.get("owned",[]))|set(show.get("ignored",[]))|{ep for k,ep in cfg.get("_inflight",set()) if k==sid}
        if sid not in wanted:gaps={ep for ep in gaps-done.get(sid,set()) if auto_fill(show,cfg,ep) and allowed_episode(show,ep) and not future_episode(show,ep)}
        if not gaps or progress["stopped"] or time.monotonic()>=deadline:
            continue
        show["checked_history"]=time.time()
        def add(title,links):
            parsed=series.parse(clean(title))
            if parsed and shows.get(parsed[0],{}).get("alias",parsed[0])==sid and parsed[3] in gaps and links:
                extras.append((title,links,"extra-"+uid(title+str(list(links)))))
                return parsed[3]
        try:
            if show.get("mikan_hash") and not (cfg.get("_direct") or cfg.get("_personal") or cfg.get("_single")):
                if not show.get("bangumi"):
                    raw=request("https://mikanani.me/Home/Episode/"+show["mikan_hash"],checked_proxy(cfg),timeout=3)
                    mikan.apply(show,mikan.episode(raw,show["mikan_hash"]))
                if show.get("bangumi"):
                    raw=request("https://mikanani.me/RSS/Bangumi?bangumiId="+show["bangumi"],checked_proxy(cfg),timeout=4)
                    found={add(t,links) for t,links in entries(raw,sizes=sizes)}
                    gaps-=found
        except follow.ERRORS:
            log(show["name"],"暂时无法读取蜜柑历史")
        if not gaps or not cfg["search_fill"] or not show.get("tmdb"):
            continue
        try:
            if sources is None:
                info=media_get(cfg,3)("/api/media/resources/plugins")
                sources=[x["key"] for x in info["sources"] if x.get("available") is True and x.get("search",True)
                         and x.get("key","").startswith("plugin:") and not x["key"].startswith("plugin:mikan-rss:")]
            if not sources:
                continue
            base,token=credentials(cfg)
            for ep in sorted(gaps):
                if time.monotonic()>=deadline:
                    break
                data=request(base+"/api/media/resources/search",token=token,timeout=6,body=dict(
                    sources=sources,title=show["name"],media_type="tv",season=show["season"],episode=ep,tmdb_id=int(show["tmdb"])))
                for row in data.get("items",[]):
                    rec=search_magnet(row,sources,show["season"],ep)
                    if rec:
                        add(row["title"],{hashlib.sha256((rec[0]+rec[1]).encode()).hexdigest():(rec[0],rec[2])})
        except follow.ERRORS:
            log(show["name"],"扩展检索无可用结果")
    return extras


def defaults():
    # 内部固定策略不占用 TTD 表单字段。
    cfg=dict(target="auto",backfill=False,retry="",smart=True,metadata=True,same_group=True,
             dynamic_range="ttd",bit_depth="ttd",source_type="ttd",revision=True,skip_extra=True)
    cfg.update({i["name"]:i.get("default","") for i in manifest()["inputs"]})
    return cfg


STOCK_INTERVAL=6*3600


def compare_inventory(get,state,cache,now,deadline):
    # 批量对照只提交已匹配的作品。后续心跳通过绑定同一库存版本的详情读取结果。
    if not callable(getattr(get,"compare",None)) or not cache.get("signature") or cache.get("pending"):return
    server,_,token=cache["signature"][:3]
    stamp=uid(json.dumps([server,token],sort_keys=True))
    plan=state.get("comparison",{})
    if plan.get("version")!=stamp:plan=dict(version=stamp,requests={})
    state["comparison"]=plan
    requests=plan["requests"]
    keys=set()
    for x in state.get("series",{}).values():
        if not x.get("independent") or any(x.get(k) for k in ("alias","archived","unfollowed","stop","stock_block")):continue
        row=cache["hits"].get(str(x.get("tmdb")))
        if not row or row.get("conflict") or not isinstance(row.get("key"),str) or not row["key"] or x.get("stock_generation")!=cache["at"]:continue
        if not follow.verified(x) or 0<=now-x.get("comparison_at",0)<STOCK_INTERVAL:continue
        key=row["key"]
        if row.get("running") or (key in requests and now-requests[key]<STOCK_INTERVAL):continue
        keys.add(key)
    if not keys:
        if any(r.get("running") for r in cache["hits"].values()) and plan.get("polls",0)<3:
            plan.setdefault("due",now+300)
            plan["note"]="官方已播对照处理中"
        return
    if time.monotonic()+1>deadline:
        plan["due"]=now+300
        return
    try:
        result=get.compare(server,sorted(keys))
        if not isinstance(result,dict) or result.get("error") or result.get("success") is False:
            raise ValueError("对照请求未确认")
    except (RuntimeError,ValueError,OSError):
        plan.update(note="官方对照暂不可用，保留常规追新",due=now+1800)
        for key in keys:requests[key]=now-STOCK_INTERVAL+1800
        return
    requests.update({k:now for k in keys})
    for row in cache["hits"].values():
        if row.get("key") in keys:row["requested"]=True
    plan.update(note="已请求官方已播对照",due=now+300,polls=0)


def inventory_guard(x):
    if not follow.verified(x):return
    key=[follow.identity(x),x.get("stock_server")]
    count=len(x.get("inventory",[]))
    old=x.get("stockFloor",{})
    previous=old.get("count",0) if old.get("key")==key else 0
    if (previous>=3 and count==0) or (previous>=10 and count*10<=previous*3):
        x["stockAlarm"]=True
    else:
        x.pop("stockAlarm",None)
        x["stockFloor"]=dict(key=key,count=count)


def check_inventory(get,state,deadline,force=False,priority=()):
    cache=state.setdefault("inventory_cache",{})
    book=state.get("series",{})
    ordered=sorted(book,key=lambda k:k not in priority)
    plan=state.get("comparison",{})
    now=time.time()
    poll=bool(plan.get("due") and plan["due"]<=now)
    if not cache.get("pending"):
        cache["requests"]=plan.get("requests",{})
        if poll and not plan.get("refreshing"):
            plan["refreshing"]=True
            for x in book.values():
                row=cache.get("hits",{}).get(str(x.get("tmdb")),{})
                if row.get("requested") or row.get("running"):x.pop("stock_generation",None)
    for x in book.values():inventory_guard(x)
    result=follow.inventory(get,[book[k] for k in ordered],deadline,state.get("library",""),cache,force)
    now=time.time()
    if poll and not cache.get("pending"):
        plan.pop("refreshing",None)
        plan.pop("due",None)
        plan.pop("note",None)
        plan["polls"]=plan.get("polls",0)+1
        if plan["polls"]<3 and any(r.get("running") or (r.get("requested") and not r.get("settled")) for r in cache.get("hits",{}).values()):
            plan.update(due=now+300,note="官方已播对照处理中")
    compare_inventory(get,state,cache,now,deadline)
    if cache.get("pending") or cache.get("sync_wait"):
        state["stock_due"]=now+360
    elif cache.get("synced"):
        # 以本体最近一次成功同步为锚点，批次续查不推迟下一轮。
        state["stock_due"]=max(cache["synced"],state.get("manual_stock_at",0))+STOCK_INTERVAL
    else:
        state["stock_due"]=now+STOCK_INTERVAL
    for x in book.values():
        inventory_guard(x)
        if x.get("stock_new") and follow.verified(x) and not cache.get("pending"):
            x["stock_start"]=x.get("startAt",stock_start(x)+1)-1
            x.pop("stock_new")
    state["stock_checked"]=now
    state.pop("stock_requested",None)
    return result


def stock_plan(show,cfg,sent,waiting):
    """None 表示缺乏可靠播出边界，仍需探测新集。空集合表示无需访问资源站。"""
    status=tracking_state(show)
    if status=="未开播":return set()
    if not follow.verified(show) or show.get("stock_reason")=="缺号字段待核实":return None
    if show.get("next_air") and not future_episode(show,show["next_air"][1]) and not official_aired(show):return None
    have=set(show.get("inventory",[]))
    excluded=set(show.get("ignored",[]))|set(show.get("owned",[]))|waiting
    gaps=follow.missing(show)-have-excluded-sent
    targets={ep for ep in gaps if auto_fill(show,cfg,ep)}
    targets.update(ep for ep in sent & have if allow_upgrade(show,cfg,ep,sent))
    official=official_aired(show)
    if official and max(show.get("latest",0),show.get("aired",0))<=max(official):
        cutoff=show.get("stock_start",max(have,default=0)) if show.get("followSince") else max([show.get("stock_start",0),*have])
        if cfg.get("_policy")!="view" and not show.get("stock_block"):
            targets.update(n for n in official-have-excluded-sent if n>cutoff)
        return {n for n in targets-excluded if allowed_episode(show,n)}
    if status in ("已追平","已收齐"):return {ep for ep in targets-excluded if allowed_episode(show,ep)}
    end=show.get("total") or show.get("last_ep")
    if end and max(show.get("latest",0),show.get("aired",0))>end and not show.get("last_ep"):return None
    nxt=show.get("next_air")
    if nxt and future_episode(show,nxt[1]):
        end=min(end or 999,nxt[1]-1)
    elif not end and show.get("ended"):
        end=max([show.get("aired",0),show.get("latest",0),*have,*gaps])
    if not end and not (nxt and future_episode(show,nxt[1])):return None
    # 已知总集数不能当成已播集数。未确认的后续集仍需检索。
    cutoff=show.get("stock_start",0)
    targets.update(set(range(cutoff+1,end+1))-have-excluded-sent)
    return {ep for ep in targets-excluded if allowed_episode(show,ep) and not future_episode(show,ep)}


def stock_start(show):
    return max([show.get("aired",0),show.get("latest",0),*show.get("inventory",[]),*follow.stock_gaps(show)])


def search_entries(cfg,url,fetch,dates,sizes,covers=None):
    """只缓存手动检索成功的原始响应，筛选、库存、去重和提交始终重新执行。"""
    path=cfg.get("_search_db")
    if not path:
        raw=fetch()
        return raw,list(entries(raw,True,dates,sizes,covers))
    key=uid(cfg["_only"]+"|"+url)
    now=time.time()
    with suppress(sqlite3.Error),closing(sqlite3.connect(path,timeout=1)) as db,db:
        db.execute("CREATE TABLE IF NOT EXISTS responses(id TEXT PRIMARY KEY,at REAL,raw BLOB)")
        if cfg["active"]:
            hit=db.execute("SELECT raw FROM responses WHERE id=? AND at BETWEEN ? AND ?",(key,now-900,now)).fetchone()
            if hit:
                with suppress(RuntimeError,ValueError):
                    return hit[0],list(entries(hit[0],True,dates,sizes,covers))
        db.execute("DELETE FROM responses WHERE id=? OR at<?",(key,now-900))
    raw=fetch()
    rows=list(entries(raw,True,dates,sizes,covers))
    with suppress(sqlite3.Error),closing(sqlite3.connect(path,timeout=1)) as db,db:
        db.execute("INSERT OR REPLACE INTO responses VALUES(?,?,?)",(key,now,raw))
        # 控制高频检索占用的空间，先淘汰最早的响应。
        db.execute("""DELETE FROM responses WHERE id IN (SELECT id FROM
            (SELECT id,sum(length(raw)) OVER (ORDER BY at DESC,rowid DESC) AS bytes FROM responses)
            WHERE bytes>33554432)""")
    return raw,rows


def execute(params, context, state):
    cfg = defaults()
    cfg.update(params)
    active,backfill=cfg["active"],cfg["backfill"]
    target, shares = cfg["target"], cfg["shares"]
    if type(active) != bool or type(backfill) != bool:
        raise ValueError("请检查转存开关")
    if target not in DRIVES | {"none"} or not isinstance(shares, list) or not set(shares) <= DRIVES:
        raise ValueError("请选择有效网盘")
    feeds = combined(cfg, state)
    single = cfg.get("_only")
    preview_rows={}
    if single and cfg.get("_prechecked") and not (active and cfg.get("_force_search")):
        cfg["_search_db"]=Path(context["data_dir"])/"manual-search.sqlite3"
    if single:
        state["checks"].get(single,{}).pop("preview",None)
    focused = cfg.get("_season")
    if single:
        feeds = [f for f in feeds if uid(f)==single]
    if cfg.get("_batch_feed"):
        batch=cfg.get("_batch_ids",[cfg["_batch_feed"]])
        feeds=sorted((f for f in feeds if uid(f) in batch),key=lambda f:batch.index(uid(f)))
    if not feeds and active and not state["sources"] and not context.get("_heartbeat"):
        raise ValueError("请先到「订阅番剧」追番或添加备用 RSS")
    if not feeds:
        return {"ui": [{"type": "text", "text": "当前没有启用的订阅。请在侧栏「订阅番剧」添加或到「我的订阅」恢复。"}], "accepted": 0}
    if len(feeds) > 100:
        raise ValueError("独立追番和备用订阅合计不能超过 100 个")
    proxy = checked_proxy(cfg)
    for name in ("min_mb","max_mb"):
        if cfg[name] and not re.fullmatch(r"\d{1,8}(?:\.\d{1,3})?",str(cfg[name])):
            raise ValueError("体积请填非负数字或留空")
    if cfg["max_mb"] and float(cfg["min_mb"] or 0)>float(cfg["max_mb"]):
        raise ValueError("最小体积不能大于最大体积")
    include,exclude=scope_filters(cfg)
    if active and not include and any(urlsplit(f).hostname in MIKAN and urlsplit(f).path.lower().rstrip("/") == "/rss/classic" for f in feeds):
        raise ValueError("全站订阅请先填写片名筛选，以免转存全部更新")
    selected = cfg.get("_targets") or ([target] if target != "none" else [])
    if active and not selected and not shares:
        raise ValueError("请先选择离线目标或分享网盘")
    if active and any(set(state.get("rules",{}).get(uid(f),{}).get("targets",[]))-set(selected) for f in feeds):
        raise ValueError("订阅的网盘已取消，请在「我的订阅 → 筛选与偏好」重新选择")
    if active and cfg.get("_targets"):
        ready = {v["id"] for v in drives(media_get(cfg)("/api/media/providers")) if v["ready"]}
        if not set(selected) <= ready:
            raise ValueError("已选网盘目录不可用，请到侧栏「保存位置」核对，未提交任务")
    call = api_config(cfg) if active else None
    retry = cfg["retry"].strip()
    if retry and not re.fullmatch("[0-9a-f]{12}", retry):
        raise ValueError("请填写完整的 12 位待核对编号")
    deadline = _page_deadline-1 if _page_deadline is not None else time.monotonic()+min(235,params.get("_budget",235))
    if _batch_deadline.get() is not None:deadline=min(deadline,_batch_deadline.get())
    rows, errors, scopes = [], [], []
    choices, records, scope_rules, key_titles = {}, [], {}, {}
    scope_feeds={}
    def queued_stage_feeds(db):
        rows=db.execute("SELECT DISTINCT scope FROM jobs WHERE status='queue' AND kind='磁力' AND id LIKE '%:115'")
        return [scope_feeds[sc] for sc, in rows if sc in scope_feeds]
    shows = state.setdefault("series", {})
    known_before=set(shows)
    chosen=set(cfg.get("_episodes",[]))
    def belongs(title):
        part=series.parse(title)
        return part and shows.get(part[0],{}).get("alias",part[0])==focused and (not chosen or part[3] in chosen)
    wanted = set(state.get("repair", [])) if not context.get("_heartbeat") else set()
    if focused and chosen:
        wanted.add(focused)
    repairs=wanted|{k for k,x in shows.items() if x.get("retry_episodes")}
    ledger=reconcile.tasks(context)
    failed_tasks={jid:t for jid,t in ledger.items() if t["phase"] in reconcile.FAILED}
    cfg["_inflight"],cfg["_waiting"]=reconcile.reservations(ledger,shows)
    cfg["_retained"]=reconcile.stopped(context,shows)
    cfg["_waiting"].update(cfg["_retained"])
    cfg["_inflight"].update(cfg["_retained"])
    cfg["_failed"]=failed_tasks
    failed_eps={reconcile.position(t,shows) for t in failed_tasks.values()}
    strategies,file_delay=follow.organize_settings(media_get(cfg,3)) if active else ({},2)
    if active:
        state["strategy"]=list(strategies)
    for x in shows.values():
        x["auto_stop"]=cfg["auto_stop"]
        if not cfg["inventory"] or not follow.verified(x):
            follow.remember_stock(x)
            x["stock_ok"]=False
            x.pop("inventory",None)
        elif chase.apply_finish(x,time.time())["state"] in ("collected_waiting","resumed"):
            # 已集齐但末集播出未满 24 小时、或总集数变大恢复追更时，暂不自动停追。
            x["auto_stop"]=False
    recent=((cfg.get("_prechecked") or cfg.get("_batch_feed")) and not cfg.get("_force_search")
            and 0<=time.time()-state.get("stock_checked",0)<60
            and not state.get("inventory_cache",{}).get("sync_wait")
            and state.get("comparison",{}).get("due",float("inf"))>time.time()
            and all(follow.verified(shows[sid]) for f in feeds
                    if (sid:=state["sources"].get(uid(f),{}).get("sid")) in shows)
            and not state.get("stock_requested") and not state.get("inventory_cache",{}).get("pending")
            and 0<=time.time()-state.get("inventory_cache",{}).get("synced",0)<STOCK_INTERVAL)
    if cfg["inventory"] and connected(cfg) and shows and not recent:
        priority={state["sources"].get(uid(f),{}).get("sid") for f in feeds}
        state["stock"]=check_inventory(media_get(cfg,3),state,min(deadline-3,time.monotonic()+5),priority=priority)
        if state["inventory_cache"].get("pending"):
            state["history"].insert(0,dict(time=stamp(),text=state["stock"],sent=[],errors=[]))
            if active:
                state["chase_log"]=chase.append_log(state.get("chase_log",[]),
                    [chase.make_record(time.time(),name="本轮检查",result="attention",note=state["stock"])])
            return dict(accepted=0,fills=0,queued=0,baseline=0,incomplete=True,reason=state["stock"],ui=[dict(type="text",text=state["stock"])])
    elif not cfg["inventory"]:
        state["stock"]="已关闭"
    if cfg.get("_stock_only"):
        eligible=shows.get(focused,{})
        missing=follow.missing(eligible)-set(eligible.get("ignored",[]))-set(eligible.get("owned",[]))
        chosen={ep for ep in chosen & missing if not future_episode(eligible,ep) and (focused,ep) not in cfg["_waiting"]}
        if not cfg["inventory"] or not chosen:
            msg="所选集数已入库、正在处理或库存缺号未核实"
            return dict(accepted=0,fills=0,queued=0,baseline=0,reason=msg,ui=[dict(type="text",text=msg)])
    state["route"]=cfg["_route"]
    state["versions"]={} if not single and not cfg.get("_batch_feed") else state.get("versions",{})
    picks=state.setdefault("picks",{})
    extra_deadline=min(deadline-4,time.monotonic()+(80 if not single else 22))
    reasons={}
    def log(title, reason):
        group=reason.split(" · ")[0][:40]
        if group not in reasons and len(reasons)>=30:group="其他"
        reasons[group]=reasons.get(group,0)+1
        if len(records)<150:
            records.append([clean(title), reason])
        elif reason.startswith(("已受理","待核对","预览校验失败","115 校验失败")):
            records.pop(0)
            records.append([clean(title),reason])
    stage_error=""
    deferred=None
    chase_seen,chase_errors={},{}
    checked_upgrades=set()
    skipped=[]
    scanned = matched = accepted = baseline = fills = 0
    path = Path(context["data_dir"]) / "mikan.sqlite3"
    with closing(sqlite3.connect(path if active or path.exists() else ":memory:")) as db, closing(catalog(context)) as lib:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS origins(id TEXT PRIMARY KEY,label TEXT);
            CREATE TABLE IF NOT EXISTS automatic(id TEXT PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS round_jobs(id TEXT PRIMARY KEY,start REAL,kind TEXT,sid TEXT);
            CREATE TABLE IF NOT EXISTS season_sources(scope TEXT, sid TEXT, PRIMARY KEY(scope,sid));
            CREATE TABLE IF NOT EXISTS dedup(id TEXT PRIMARY KEY,sid TEXT,ep INTEGER,disk TEXT);
            CREATE TABLE IF NOT EXISTS rejected(id TEXT PRIMARY KEY, attempts INTEGER);
            CREATE TABLE IF NOT EXISTS selection(id TEXT PRIMARY KEY, first_seen REAL, mb REAL, category TEXT);
            CREATE TABLE IF NOT EXISTS job_targets(id TEXT PRIMARY KEY, provider TEXT);
            CREATE TABLE IF NOT EXISTS sources(id TEXT PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS jobs(
                id TEXT PRIMARY KEY, scope TEXT, title TEXT, kind TEXT, link TEXT, status TEXT, ticket TEXT);
            CREATE INDEX IF NOT EXISTS jobs_status_scope ON jobs(status,scope);
        """)
        recover=active and not cfg.get("_resume_stage") and cfg["inventory"] and db.execute("SELECT 1 FROM dedup LIMIT 1").fetchone()
        refs=linked_feeds(state,cfg,lib) if recover else {}
        scanning={uid(f) for f in feeds}
        def eligible_gap(k,n):
            if not refs.get(k,set()) & scanning:return False
            x=shows[k]
            return (not focused or (focused==k and (not chosen or n in chosen))) and not future_episode(x,n) and (
                k in wanted or backfill or auto_fill(x,cfg,n) or str(n) in x.get("retry_episodes",{}) or picks.get(k,{}).get(str(n)))
        busy=reconcile.recover_deleted(db,shows,ledger,eligible_gap) if recover else set()
        removed={k for k, in db.execute("SELECT id FROM dedup")}
        legacy={k for k, in db.execute("SELECT id FROM dedup WHERE sid IS NULL")} if recover else set()
        legacy.difference_update(reconcile.locks(db))
        history_blocks={(shows.get(k,{}).get("alias",k),n,d) for k,n,d in db.execute("SELECT sid,ep,disk FROM dedup WHERE sid IS NOT NULL")}
        done, blocked = series.submitted(db,shows)
        by_disk = {disk:series.submitted(db,shows,disk) for disk in set(selected+shares)}
        if cfg.get("_batch_ids") and len(feeds)>1 and not cfg.get("_resume_stage") and not control.blocked(context):
            batch=[]
            for url in feeds:
                src=state["sources"].get(uid(url),{})
                sid=src.get("sid")
                x=shows.get(sid)
                if not x or not src.get("mid") or src.get("map_date") or x.get("stop") or x.get("unfollowed"):continue
                waiting={ep for k,ep in blocked|cfg["_inflight"] if k==sid}
                if cfg["inventory"] and stock_plan(x,cfg,done.get(sid,set()),waiting)==set():continue
                batch.append((src,x))
            if len(batch)>1 and state.get("strategyMode")=="compare":cfg["_prefetched"]=prefetch_sites(batch,state,cfg,min(deadline-3,time.monotonic()+6))
        for n, feed in enumerate(feeds, 1):
            if control.blocked(context):break
            custom = state.get("rules",{}).get(uid(feed),{})
            rule = {k:cfg[k] for k in follow.FIELDS}
            rule.update({k:v for k,v in custom.items() if v!=""})
            rule["_strategies"]=strategies
            rule["_small"]=cfg.get("_small",False)
            rule["_fast"]=cfg.get("_fast",False)
            disks = rule.get("targets") or selected or ["none"]
            if not set(disks) <= set(selected or ["none"]):
                if active:
                    raise ValueError("订阅的网盘已取消，请在筛选与偏好重新选择")
                disks=selected or ["none"]
            routes = {}
            for disk in disks:
                scope = scope_id(feed,include,exclude,disk,shares)
                scope_rules[scope] = dict(rule,_shares=shares)
                scope_feeds[scope]=uid(feed)
                routes[disk] = scope, not db.execute("SELECT 1 FROM sources WHERE id=?", (scope,)).fetchone()
                if not personal(feed) and not state["sources"].get(uid(feed),{}).get("mid"):
                    scopes.append(scope)
            if time.monotonic() >= deadline:
                if not single: state["continue_queue"]=True
                errors.append("检查超时，请减少订阅源")
                break
            if cfg.get("_batch_ids") and n>1 and time.monotonic()+3>=deadline:break
            if cfg.get("_batch_ids"):context["_processed"].append(uid(feed))
            if cfg.get("_dispatch_only"):
                scopes=list(routes[disk][0] for disk in disks)
                continue
            if cfg.get("_resume_stage"):
                if "115" in routes and stage_active(state):
                    scopes=[routes["115"][0]]
                else:scopes=[]
                continue
            try:
                independent=state["sources"].get(uid(feed),{})
                dates,sizes,covers={},{},{}
                plan=None
                if not independent.get("mid"):
                    raw,items=search_entries(cfg,feed,lambda:request(feed,proxy,timeout=8) if single else request(feed,proxy),dates,sizes,covers)
                else:
                    key_sid=independent["sid"]
                    x=shows[key_sid]
                    chase_seen[key_sid]=dict(name=x.get("official") or x["name"],source="资源站",season=x.get("season"))
                    if cfg["inventory"] and not official_aired(x) and (follow.verified(x) or not x.get("latest")) and not x.get("stop"):
                        update_schedule(x,cfg,deadline)
                    queued_here=any(db.execute("SELECT 1 FROM jobs WHERE scope=? AND status='queue' LIMIT 1",(sc,)).fetchone() for sc,_ in routes.values())
                    if (cfg["inventory"] and not backfill and not focused and not retry and not cfg.get("_force_search") and not queued_here
                            and key_sid not in repairs and not picks.get(key_sid) and len(disks)==1):
                        waiting_eps={ep for k,ep in blocked|cfg["_inflight"] if k==key_sid}
                        plan=stock_plan(x,cfg,done.get(key_sid,set()),waiting_eps)
                        if plan==set() and (not single or cfg.get("_prechecked")):
                            status=tracking_state(x)
                            skipped.append(status if status in ("已收齐","已追平","未开播") else "无需检索")
                            log(x["name"],"库存已核对，当前无需检索")
                            if "known_sites" not in independent:
                                independent.setdefault("deferred_start",stock_start(x))
                            independent.pop("failed_sites",None)
                            state["checks"].setdefault(uid(feed),{}).update(checked=stamp(),error="")
                            continue
                    if independent.get("map_date") and independent.get("map_after",0)<=time.time():
                        x=shows[independent["sid"]]
                        card=dict(bgm=independent["bgm"],date=independent["map_date"],aliases=x.get("mikan_aliases",[]))
                        with closing(catalog(context)) as mappings,mappings:
                            animehub.mapped(mappings,card,public_fetch(cfg))
                        if card.get("mikan"):
                            x["bangumi"]=card["mikan"]
                            x["mikan_aliases"]=list(dict.fromkeys(x.get("mikan_aliases",[])+card["aliases"]))
                            independent.pop("map_date")
                        else:independent["map_after"]=time.time()+86400
                    cfg["_seek"]=set(chosen) if chosen else plan
                    cfg["_sourceRule"]=rule
                    cfg["_stopSearch"]=lambda:control.blocked(context)
                    cfg["_skipKeys"]={k.split(":")[0] for k in removed}|{k.split(":")[0] for k in failed_tasks}
                    cfg["_browseAll"]=bool(backfill or picks.get(key_sid) or cfg.get("_force_search") or checked_upgrades or
                                           (plan and plan & done.get(key_sid,set())))
                    items=read_independent(independent,shows[independent["sid"]],cfg,state,
                                           min(deadline,time.monotonic()+7),log,dates,sizes)
                    if single and independent.get("failed_sites"):context["_partial_sites"]=True
                    if active and follow.verified(x) and not independent.get("failed_sites") and not cfg.get("_force_search"):
                        if any(allow_upgrade(x,cfg,ep,done.get(key_sid,set())) for ep in x.get("inventory",[])):
                            checked_upgrades.add(key_sid)
                    items=list(bind_series(items,independent,shows))
                    if x.pop("stock_new",False):
                        x["stock_start"]=max([stock_start(x),*[part[3] for title,_,_ in items if (part:=series.parse(clean(title)))]])
                    if not active and "initial" not in independent:
                        independent["initial"]=[k for _,_,k in items]
                excluded=set(state.get("excluded",{}).get(uid(feed),[]))
                if excluded:
                    def keep_item(item):
                        part=series.parse(clean(item[0])) or series.collection(clean(item[0]))
                        return not part or part[0] not in excluded
                    items=[item for item in items if keep_item(item)]
                extras=[]
                mid=parse_qs(urlsplit(feed).query).get("bangumiId",[""])[0]
                single_id=mid if urlsplit(feed).hostname in MIKAN and urlsplit(feed).path.lower()=="/rss/bangumi" and re.fullmatch(r"\d{1,10}",mid) else ""
                relevant=[x for x in items if series.allowed(x[0],rule) and series.allowed(x[0],cfg)]
                fid=uid(feed)
                with lib:
                    snapshot(lib,feed,relevant,shows,dates,sizes,single_id)
                    for title,poster in covers.items():
                        parsed=series.parse(clean(title)) or series.collection(clean(title))
                        if parsed and parsed[0] in shows:
                            shows[parsed[0]]["poster"]=poster
                    if personal(feed):
                        resume_tracks(lib,fid,shows,cfg,repairs,bool(single and not active))
                if not single:
                    for row in list(due_lanes(lib,fid,shows)):
                        if control.blocked(context) or time.monotonic()>=extra_deadline:
                            if personal(feed):
                                state["continue_queue"]=True
                            break
                        if not fetch_lane(lib,row,shows,cfg):
                            log(shows[row["sid"]]["name"],"栏目历史暂不可用，保留上次记录")
                merge_mikan_titles(shows)
                if personal(feed):
                    with lib:
                        resume_tracks(lib,fid,shows,cfg,repairs)
                    if not single and next(due_lanes(lib,fid,shows),None):
                        state["continue_queue"]=True
                    grouped={}
                    for title,links,_ in relevant:
                        part=series.parse(clean(title)) or series.collection(clean(title))
                        group=follow.group(title)
                        if part and group and links:
                            dest=shows[part[0]].get("alias",part[0])
                            grouped.setdefault(dest,set()).add(group)
                    for dest,groups in grouped.items():
                        shows[dest]["rss_groups"]=sorted(groups)
                    for sid,lane in lib.execute("SELECT sid,lane FROM tracks WHERE feed=?",(fid,)):
                        if sid in shows and not lane.startswith("import-"):
                            dest=shows[sid].get("alias",sid)
                            if dest not in grouped and not shows[dest].get("rss_groups"):
                                groups=[g for g in shows[sid].get("groups",[]) if uid(g)==lane]
                                if groups:
                                    shows[dest]["rss_groups"]=groups
                if active:
                    extras=list(cached_extras(lib,fid,shows,relevant,cfg,repairs,picks,sizes))
                    if (any(auto_fill(x,cfg) for x in shows.values()) or repairs) and time.monotonic()<extra_deadline:
                        extras.extend(historical(dict(cfg,_personal=personal(feed),_single=bool(single_id),_direct=independent.get("sid")),relevant+extras,shows,done,repairs,sizes,extra_deadline,log))
                history_keys={ident for _,_,ident in extras if not ident.startswith("live-")}

                info = state["checks"].setdefault(uid(feed), {})
                seen = set(info.get("seen", []))
                new = [clean(t) for t, _, k in items if "seen" in info and k not in seen]
                info.pop("preview",None)
                info.update(name=independent["name"] if independent.get("mid") else "蜜柑 · 我的订阅" if personal(feed) else channel(raw), count=len(items), checked=stamp(), error="", matched=0,
                            stats=feed_stats(items,shows,relevant), latest=clean(items[0][0]) if items else "", recent=[clean(t) for t,_,_ in items[:10]],
                            seen=[k for _,_,k in items], new=len(new), magnets=[], episodes={}, unknown={}, packs={})
                info["unparsed"]={}
                if personal(feed):
                    for t,links,_ in relevant:
                        if series.parse(clean(t)) or series.collection(clean(t)):continue
                        for digest,(kind,link) in links.items():
                            if kind=="磁力":info["unparsed"][digest]=identify(link)[1]
                    info["retry_title"]={k:v for k,v in info.get("retry_title",{}).items() if k in info["unparsed"]}
                    if not single and time.monotonic()<extra_deadline:
                        recover_title(state,fid,cfg)
                    if not single and next(pending_mikan_titles(state,fid),None):state["continue_queue"]=True
                for sid in info.get("episodes",{}):
                    if sid in shows:
                        chase_seen.setdefault(sid,dict(name=shows[sid].get("official") or shows[sid]["name"],source="RSS",season=shows[sid].get("season")))
                if new:
                    today=time.strftime("%Y-%m-%d",time.gmtime(time.time()+28800))
                    if state.get("update_day")!=today:
                        state.update(update_day=today,today={})
                    for title in new:
                        parsed=series.parse(title)
                        if parsed and not series.collection(title):
                            k,_,_,num=parsed
                            k=shows.get(k,{}).get("alias",k)
                            episodes=state["today"].setdefault(k,[])
                            if num not in episodes:episodes.append(num)
                    state["history"].insert(0, dict(time=stamp(), text=f"{info['name']} · 更新 {len(new)} 条", sent=[[t] for t in new[:10]], errors=[]))
            except RuntimeError as exc:
                state["checks"].setdefault(uid(feed), {}).update(error=str(exc), checked=stamp())
                bad_sid=independent.get("sid") if isinstance(independent,dict) else None
                chase_errors[bad_sid or ""]=str(exc)[:200]
                if bad_sid and bad_sid in shows:
                    chase_seen.setdefault(bad_sid,dict(name=shows[bad_sid].get("official") or shows[bad_sid]["name"],source="资源站",season=shows[bad_sid].get("season")))
                if single:context["_source_error"]=str(exc)
                errors.append(f"订阅 {n} · {exc}")
                continue
            scanned += len(items)
            with db:
                if active and (personal(feed) or independent.get("mid")):
                    scopes.extend(sc for sc,_ in routes.values())
                    # 个人源变动时，只提交当前仍在该订阅中的资源。保留记录，重新出现可恢复。
                    for sc,_ in routes.values():
                        if not focused:
                            db.execute("UPDATE jobs SET status='absent' WHERE scope=? AND status='queue'",(sc,))
                        else:
                            queued=db.execute("SELECT id,title FROM jobs WHERE scope=? AND status='queue'",(sc,)).fetchall()
                            db.executemany("UPDATE jobs SET status='absent' WHERE id=?",[(jid,) for jid,t in queued if belongs(t)])
                initial_ids=set(independent.get("initial",[]))
                site_baseline=set(independent.get("site_baseline",[]))
                recorded=set()
                first_seen={}
                for title, links, ident in items+extras:
                    text = title.casefold()
                    if any(w in text for w in exclude) or (include and not any(all(w in text for w in group) for group in include)) or not series.allowed(title,rule):
                        log(title,"关键词过滤")
                        continue
                    episode = series.remember(state,info,clean(title)) if links else None
                    pack=series.collection(clean(title)) if links and not episode else None
                    if pack:
                        raw_sid,_,_,last,start=pack
                        if raw_sid not in shows:
                            continue
                        sid=shows[raw_sid].get("alias",raw_sid)
                        show=shows[sid]
                        show["latest"]=max(show["latest"],last)
                        info["episodes"].setdefault(sid,[])
                        ranges=info["packs"].setdefault(sid,[])
                        if [start,last] not in ranges:
                            ranges.append([start,last])
                        for kind,link in links.values():
                            if kind=="磁力":
                                if urlsplit(feed).hostname in MIKAN:
                                    show.setdefault("mikan_hash",identify(link)[1])
                                break
                        log(title,"合集仅用于识别番剧，补番按单集处理")
                        continue
                    if links and not episode:
                        for digest,(kind,_) in links.items():
                            if kind=="磁力":
                                info["unknown"][digest]=dict(title=clean(title),date=dates.get(title,""))
                    repair = False
                    if episode:
                        sid, ep = episode
                        show = shows[sid]
                        if active and not focused and not independent.get("mid") and not ident.startswith("live-") and "stock_start" not in show and all(first for _,first in routes.values()):
                            first_seen[sid]=max(ep,first_seen.get(sid,0))
                        show["auto_stop"]=cfg["auto_stop"]
                        if single_id:
                            show["bangumi"]=single_id
                        if urlsplit(feed).hostname in MIKAN:
                            if re.search(r"(?i)S\d{1,2}(?:E\d+|\b)|第[一二三四五六七八九十\d]+季|season\s*\d+|\d+(?:th|st|nd|rd) season",title):
                                show["explicit_season"]=True
                            else:
                                show["implicit_season"]=True
                        group=series.GROUP.match(title.replace("【","[").replace("】","]"))
                        if group and group[1] not in show.setdefault("groups",[]) and len(show["groups"])<12:
                            show["groups"].append(group[1])
                        if urlsplit(feed).hostname in MIKAN:
                            for kind,link in links.values():
                                if kind=="磁力" and not show.get("mikan_hash"):
                                    show["mikan_hash"]=identify(link)[1]
                                    if not show.get("poster"):
                                        show.pop("attempt",None)
                        for digest,(kt,_) in links.items():
                            variants=state["versions"].setdefault(sid,{})
                            if len(variants)<600:
                                variants[digest]=dict(title=clean(title),ep=ep,kind=kt,mb=round(sizes.get(title,0),1))
                        progress = series.progress(show,done.get(sid,set()))
                        upgrading=allow_upgrade(show,cfg,ep,done.get(sid,set()))
                        if ep in show.get("ignored",[]) or ((progress["stopped"] or ep in progress["confirmed"]) and not upgrading):
                            log(title,skip_reason(show,ep))
                            continue
                        forced=str(ep) in show.get("retry_episodes",{})
                        repair = sid in wanted or auto_fill(show,cfg,ep) or forced
                        if show.get("startAt") and ep<show["startAt"] and not (sid in wanted or forced or picks.get(sid,{}).get(str(ep))):
                            log(title,"早于指定追番起点")
                            continue
                        if independent.get("mid") and active and not (forced or sid in wanted or backfill or upgrading or picks.get(sid,{}).get(str(ep))):
                            if (plan is not None and ep not in plan) or (not repair and ep<=show.get("stock_start",0)):
                                log(title,"不在本次库存补缺或追新范围")
                                continue
                        if episode in failed_eps and not repair:
                            log(title,"等待补集或手动重试")
                            continue
                    if not links and len(rows) < 100:
                        rows.append([str(n), clean(title), "资讯", "仅阅读"])
                    if focused and (not episode or sid!=focused or (chosen and ep not in chosen)):
                        continue
                    for key, (kind, link) in links.items():
                        if cfg["show_magnets"] and kind == "磁力" and len(info["magnets"]) < 500:
                            info["magnets"].append([clean(title), identify(link)[1]])
                        matched += 1
                        info["matched"] += 1
                        if not info["latest"]:
                            info["latest"] = clean(title)
                        for disk in (disks[:1] if kind=="分享" else disks):
                            if episode and kind!="分享" and show.get("disk_override") and show["disk_override"]!=disk:
                                continue
                            scope, first = routes[disk]
                            if first and independent.get("mid") and "initial" in independent and ident not in initial_ids:
                                first=False
                            if ident.startswith("live-"):
                                first=False
                            if first and episode:
                                first=not db.execute("SELECT 1 FROM season_sources WHERE scope=? AND sid=?",(scope,sid)).fetchone()
                            if key in site_baseline:first=True
                            if episode and ep>independent.get("deferred_start",999) and not future_episode(show,ep):
                                first=False
                            if episode and show.get("startAt") and ep>=show["startAt"] and not future_episode(show,ep):first=False
                            dest = ",".join(sorted(shares)) if kind == "分享" else disk
                            enabled = dest not in ("", "none") and not (kind == "ED2K" and dest == "123")
                            jid = key + ":" + ("share" if kind == "分享" else dest)
                            # 旧版删除未提交任务时没保存季集，只能按相同资源重新匹配。
                            if jid in legacy and episode and episode not in busy and ep in follow.missing(show) and eligible_gap(sid,ep) and ep not in show.get("owned",[]):
                                db.execute("DELETE FROM dedup WHERE id=?",(jid,))
                                legacy.remove(jid)
                                removed.discard(jid)
                            if episode in cfg["_retained"]:
                                log(title,"已停止跟踪，保留本集防重")
                                continue
                            if jid in removed:
                                log(title,"历史去重 · 已删除记录，等待库存确认缺集")
                                continue
                            old = db.execute("SELECT status,scope FROM jobs WHERE id=?", (jid,)).fetchone()
                            previous=old[0] if old else ""
                            if old and key in site_baseline:recorded.add(key)
                            if old and (old[0] == "absent" or (old[0] == "skip" and old[1] != scope)):
                                old = None
                            if episode and forced and show["retry_episodes"][str(ep)] not in ("",jid):
                                continue
                            if previous=="failed" or (jid in failed_tasks and previous=="absent"):
                                t=failed_tasks.get(jid)
                                if not (episode and repair and t and t.get("attempt",1)<2 and not forced
                                        and disk=="115" and stage_active(state)
                                        and t["settings"]["account"]==state["stage"].get("account")):
                                    continue
                                old=None
                            picked=episode and picks.get(sid,{}).get(str(ep))==key
                            historical_item=ident in history_keys or first or previous=="old" or (previous=="absent" and db.execute("SELECT 1 FROM selection WHERE id=? AND category IN ('fill','manual')",(jid,)).fetchone() is not None)
                            if ident in history_keys and not (repair or picked):
                                continue
                            status = old[0] if old else ("old" if first and not (backfill or repair or picked) else "queue")
                            if status == "old" and (backfill or repair or picked):
                                status = "queue"
                            label = {"old": "首次跳过", "queue": "待提交", "done": "已提交", "skip": "未匹配网盘", "hold": "提交结果待核对"}[status]
                            if status=="done" and episode in cfg["_inflight"]:label="正在转存或整理"
                            if not enabled:
                                label = "未选目标或不支持"
                            if enabled and status == "queue" and episode and cfg["smart"]:
                                disk_done, disk_blocked = by_disk.get(disk,(done,blocked)) if kind!="分享" else ({},set())
                                if (ep in disk_done.get(sid,set()) and not show.get("upgrade",cfg["upgrade"]) and not picked) or episode in disk_blocked:
                                    if (sid,ep,disk) in history_blocks or (sid,ep,"share") in history_blocks:
                                        log(title,"历史去重 · 同集已清理，等待库存确认缺集")
                                    elif episode in cfg["_inflight"]:log(title,"正在转存或整理")
                                    elif episode in disk_blocked:log(title,"提交结果待核对")
                                    else:log(title,"同集已受理")
                                    continue
                                options=preference(rule,show)
                                options["_strategy"]=strategies.get(disk,{})
                                score,_,reason=follow.evaluate(title,options,sizes.get(title,0))
                                if score is None:
                                    log(title,reason)
                                    score=(-1,)
                                    label=reason
                                choices[jid] = ((sid,ep,disk),(label=="待提交",-cfg.get("_sourcePriority",{}).get(key,999),score))
                                key_titles[jid] = clean(title)
                            if label != "待提交":
                                log(title,label)
                            if len(rows) < 100:
                                rows.append([str(n), clean(title), kind, label + (" · "+disk if len(disks)>1 and kind!="分享" else "")])
                            if not enabled or status not in ("old","queue") or (old and status=="old"):
                                continue
                            if not active and (not single or status!="queue"):
                                continue
                            if status == "old":
                                baseline += 1
                            category=("manual" if episode and sid in wanted else "fill") if historical_item and repair and (not backfill or ident in history_keys) and not picked else "new"
                            if episode and forced:
                                category="manual"
                            if picked and historical_item:
                                category="pick"
                            if focused and chosen:category="manual"
                            if not active:
                                preview_rows[jid]=((jid,clean(title),kind,link,scope),(time.time(),sizes.get(title,0),category))
                                continue
                            if status=="queue":
                                if context.get("_heartbeat") and not cfg.get("_manualBatch") and category not in ("manual","pick"):
                                    if previous!="queue" and db.execute("SELECT count(*) FROM jobs JOIN automatic USING(id) WHERE status='queue'").fetchone()[0]>=state.get("limits",{}).get("pending",10):
                                        log(title,"自动队列已满，下一轮重新核对")
                                        continue
                                    db.execute("INSERT OR IGNORE INTO automatic VALUES(?)",(jid,))
                                else:db.execute("DELETE FROM automatic WHERE id=?",(jid,))
                            db.execute("""INSERT INTO selection VALUES(?,?,?,?) ON CONFLICT(id) DO UPDATE SET
                                mb=excluded.mb,category=CASE WHEN excluded.category IN ('pick','manual') THEN excluded.category ELSE selection.category END""",
                                (jid,time.time(),sizes.get(title,0),category))
                            if (previous in ("old","failed") or (episode and forced) or ident in history_keys or (previous=="absent" and historical_item and repair)) and status=="queue":
                                db.execute("UPDATE selection SET category=? WHERE id=?",(category,jid))
                            db.execute("""INSERT INTO jobs VALUES(?,?,?,?,?,?,NULL)
                                       ON CONFLICT(id) DO UPDATE SET scope=excluded.scope,link=excluded.link,status=excluded.status""",
                                       (jid, scope, clean(title), kind, link if status == "queue" else "", status))
                            if key in site_baseline:recorded.add(key)
                for season_id,highest in first_seen.items():
                    shows[season_id]["stock_start"]=highest
                if active and focused and not chosen and focused in info["episodes"]:
                    db.executemany("INSERT OR IGNORE INTO season_sources VALUES(?,?)",[(sc,focused) for sc,_ in routes.values()])
                if active and not focused:
                    independent.pop("initial",None)
                    independent.pop("deferred_start",None)
                    # 首次预览的资源可能因站点掉线或短暂空结果缺席，入账后才移除保护。
                    if site_baseline:
                        independent["site_baseline"]=sorted(site_baseline-recorded)
                    db.executemany("INSERT OR IGNORE INTO sources VALUES(?)", [(sc,) for sc,_ in routes.values()])
        marks = ",".join("?" for _ in scopes) or "NULL"
        pending = f"FROM jobs WHERE scope IN ({marks}) AND status='queue'"
        submitted = []
        if not single and not cfg.get("_resume_stage") and cfg["metadata"] and (hub_sites(state).get(animehub.MIKAN,{}).get("enabled")
                or any(personal(f) for f in feeds)):
            enrich(state,cfg,min(deadline-2,time.monotonic()+1) if cfg.get("_batch_feed") else min(deadline-15,time.monotonic()+32))
        merge_mikan_titles(shows)
        for sid in list(state["versions"]):
            dest=shows.get(sid,{}).get("alias")
            if dest:
                bucket=state["versions"].setdefault(dest,{})
                bucket.update(list(state["versions"].pop(sid).items())[:max(0,600-len(bucket))])
                for num,value in picks.pop(sid,{}).items():
                    picks.setdefault(dest,{}).setdefault(num,value)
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
        if (cfg["inventory"] and connected(cfg) and any(k not in known_before and not x.get("alias") for k,x in shows.items())
                and time.monotonic()<deadline-3):
            state["stock"]=check_inventory(media_get(cfg,3),state,min(deadline-3,time.monotonic()+5))
        if single and not active and not errors and single in state["checks"]:
            preview=select_jobs([row for row,_ in preview_rows.values()],scope_rules,shows,done,blocked,cfg["smart"],
                                lambda *_:None,db,cfg,picks,wanted,{k:v for k,(_,v) in preview_rows.items()}) if preview_rows else []
            episodes={}
            for _,title,*_ in preview:
                if part:=series.parse(title):
                    episodes[(shows.get(part[0],{}).get("alias",part[0]),part[3])]=title
            state["checks"][single]["preview"]=dict(at=time.time(),count=len(episodes),keys=[uid(f"{k}:{n}") for k,n in list(episodes)[:100]],titles=[t[:140] for t in list(episodes.values())[:6]])
        if active:
            if retry and not focused:
                with db:
                    held=db.execute("SELECT id FROM jobs WHERE status='hold' AND ticket=?",(retry,)).fetchone()
                    if held and held[0] in ledger:
                        raise ValueError("已有中转记录，请在任务中心核对下载状态")
                    db.execute(f"UPDATE jobs SET status='queue',ticket=NULL WHERE status='hold' AND ticket=? AND scope IN ({marks})", [retry, *scopes])
            done, blocked = series.submitted(db,state.get("series",{}))
            candidates = db.execute("SELECT id,title,kind,link,scope " + pending + " ORDER BY rowid", scopes).fetchall()
            if context.get("_heartbeat") and not cfg.get("_manualBatch"):
                candidates=[row for row in candidates if not db.execute(
                    "SELECT 1 FROM selection WHERE id=? AND category IN ('manual','pick')",(row[0],)).fetchone()]
            if cfg.get("_resume_stage"):
                candidates=[r for r in candidates if r[0].endswith(":115") and r[2]=="磁力"]
            if focused:
                candidates=[row for row in candidates if belongs(row[1])]
            by_disk = {disk:series.submitted(db,shows,disk) for disk in set(selected+shares)}
            jobs = select_jobs(candidates,scope_rules,shows,done,blocked,cfg["smart"],log,db,cfg,picks,wanted)
            auto=state.get("autoRound") if context.get("_heartbeat") and not cfg.get("_manualBatch") else None
            limits=state.get("limits",{})
            active_count=sum(t["phase"] in staging.DOWNLOAD for t in ledger.values())
            attempted=set()
            fills=0
            client=None
            stage_validated=set()
            # 侧栏只合并快速直转，保留逐项验证及写入回执。慢请求及时交还控制权。
            quick=single and cfg.get("_quick_batch") and not stage_active(state)
            batch_until=min(time.monotonic()+1.5,deadline-5)
            for jid, title, kind, link, category, upgraded, why in jobs:
                if auto:
                    part=series.parse(title)
                    owner=shows.get(part[0],{}).get("alias",part[0]) if part else ""
                    series_info=shows.get(owner,{})
                    if series_info.get("stockAlarm") or (part and series_info.get("startAt",1)>part[3]):
                        log(title,"库存异常或早于追番起始集，已暂缓")
                        continue
                    history=category!="new" or (part and part[3]<=series_info.get("stock_start",0))
                    origin="upgrade" if upgraded else "fill" if history else "new"
                    if origin=="fill" and (not part or not auto_fill(series_info,cfg,part[3]) or
                            (cfg["inventory"] and (not follow.verified(series_info) or part[3] not in follow.missing(series_info)))):
                        log(title,"旧集等待手动补番")
                        continue
                    if not permit_auto(db,auto,origin,owner,limits):
                        log(title,"本轮额度已满，等待下次检查")
                        continue
                if quick and accepted and time.monotonic()>=batch_until:break
                if cfg.get("_batch_feed") and (accepted>=(1 if auto else 3) or time.monotonic()>deadline-(1 if auto else 3)):
                    state["continue_queue"]=True
                    break
                if control.blocked(context):break
                if time.monotonic() >= deadline-(2 if single else 0):
                    if not single: state["continue_queue"]=True
                    break
                target_id=jid.rsplit(":",1)[1]
                # 能从排队记录确定网盘时，冷却期间连预览也省去。
                known_provider=target_id if target_id in DRIVES else shares[0] if len(shares)==1 else None
                if known_provider:
                    try:
                        # 提交冷却不在执行锁中等待。
                        guard.submit_slot(context,known_provider,0)
                    except guard.Paused as exc:
                        deferred=exc
                        break
                try:
                    task = prepare(call, title, kind, link, target_id, shares)
                except RuntimeError as exc:
                    log(title, "预览校验失败")
                    errors.append(f"预览校验失败 · {exc}")
                    break
                if not task:
                    log(title,"本体未识别或未选该网盘")
                    with db:
                        db.execute("UPDATE jobs SET status='skip',link='' WHERE id=?", (jid,))
                    continue
                if control.blocked(context):break
                if time.monotonic() >= deadline-(2 if single else 0):
                    if not single: state["continue_queue"]=True
                    break
                provider=task[1]["provider"]
                smart=cfg["smart"] or category in ("fill","manual","pick")
                parsed=series.parse(title) if cfg["_retained"] or smart else None
                if parsed and not smart and (shows.get(parsed[0],{}).get("alias",parsed[0]),parsed[3]) not in cfg["_retained"]:
                    parsed=None
                if parsed:
                    sid,_,_,ep=parsed
                    sid=shows.get(sid,{}).get("alias",sid)
                    sent,holds=by_disk.get(provider,({},set()))
                    if (sid,ep) in cfg["_retained"] or (provider=="115" and (sid,ep) in cfg["_inflight"]) or (provider,sid,ep) in attempted or (ep in sent.get(sid,set()) and not upgraded) or (sid,ep) in holds:
                        with db:
                            db.execute("UPDATE jobs SET status='absent',link='' WHERE id=?", (jid,))
                        log(title,"提交结果待核对" if (sid,ep) in holds else "同一网盘本集已受理")
                        continue
                    attempted.add((provider,sid,ep))
                task_settings=stage_settings(state,shows.get(sid) if parsed else None)
                use_stage=(provider=="115" and kind=="磁力" and bool(task_settings))
                if auto and use_stage and active_count>=limits.get("active",5):
                    log(title,"115 在途下载已满，等待下次检查")
                    continue
                if jid in failed_tasks and not use_stage:
                    log(title,"原任务使用暂存，请核对改名设置")
                    continue
                if use_stage:
                    try:guard.check(context,provider,submit=True,file=True)
                    except guard.Paused as exc:
                        deferred=exc
                        break
                    if not parsed or sid not in shows:
                        log(title,"无法确认季集，未提交自动改名任务")
                        continue
                    if client is None:
                        try:
                            retry_stage=state.get("stage_retry",{})
                            if not single and not cfg.get("_resume_stage") and retry_stage and (retry_stage.get("manual") or retry_stage["at"]>time.time()):
                                affected=queued_stage_feeds(db)
                                retry_stage["feeds"]=list(dict.fromkeys(retry_stage["feeds"]+affected))
                                stage_error=state.get("stage_error") or "115 校验失败 · 等待重试"
                                errors.append(stage_error)
                                break
                            client=drive_client(cfg,context,file_delay)
                            task_settings=ensure_stage(client,state,task_settings,stage_validated,lambda:save_state(state,context))
                            save_state(state,context)
                            state.pop("stage_error",None)
                            guard.check(context,provider,submit=True,file=True)
                        except guard.Paused as exc:
                            deferred=exc
                            break
                        except Exception as exc:
                            stage_error="115 校验失败 · "+(str(exc) if isinstance(exc,staging.StageError) else "网盘连接异常，请核对两个目录")
                            state["stage_error"]=stage_error
                            errors.insert(0,stage_error)
                            log(title,stage_error)
                            affected=queued_stage_feeds(db)
                            previous=state.get("stage_retry",{})
                            count=previous.get("count",0)+1
                            manual=any(k in stage_error for k in ("拒绝授权","可信插件权限","重新登录","账号已变化","缺少 115 组件"))
                            limits=previous.get("limits",{})
                            if focused:
                                for key in affected:
                                    limits[key]=dict(_season=focused,_episodes=sorted(chosen),_stock_only=bool(cfg.get("_stock_only")))
                            state["stage_retry"]=dict(round=state.get("autoRound",{}).get("start") if context.get("_heartbeat") else None,at=time.time()+delay(count),count=count,manual=manual,limits=limits,
                                feeds=list(dict.fromkeys(previous.get("feeds",[])+affected)))
                            break
                if control.blocked(context):break
                if use_stage and client is not None:
                    try:
                        task_settings=ensure_stage(client,state,task_settings,stage_validated,lambda:save_state(state,context))
                    except guard.Paused as exc:
                        deferred=exc
                        break
                    except Exception as exc:
                        stage_error="115 校验失败 · "+(str(exc) if isinstance(exc,staging.StageError) else "网盘连接异常，请核对存放路径")
                        state["stage_error"]=stage_error
                        errors.insert(0,stage_error)
                        log(title,stage_error)
                        break
                if use_stage and state.get("stage_retry") and not cfg.get("_resume_stage"):
                    waiting_feeds=[f for f in state["stage_retry"]["feeds"] if f not in scanning]
                    if waiting_feeds:state["stage_retry"]["feeds"]=waiting_feeds
                    else:state.pop("stage_retry")
                if not use_stage:
                    try:guard.check(context,provider,submit=True,reserve=True)
                    except guard.Paused as exc:
                        deferred=exc
                        break
                ticket = os.urandom(6).hex()
                with db:
                    label=("画质升级" if upgraded else "失败重试" if cfg.get("_resume_stage") else
                           ("自动补番" if origin=="fill" else "自动追新") if auto else
                           "手动补番" if focused or category=="manual" else "手动转存")
                    db.execute("INSERT OR REPLACE INTO origins VALUES(?,?)",(jid,label))
                    if auto:
                        db.execute("DELETE FROM round_jobs WHERE start<>?",(auto["start"],))
                        db.execute("INSERT OR REPLACE INTO round_jobs VALUES(?,?,?,?)",(jid,auto["start"],origin,owner))
                    if kind=="分享":
                        db.execute("INSERT OR REPLACE INTO job_targets VALUES(?,?)",(jid,provider))
                    db.execute("UPDATE jobs SET status='hold',ticket=? WHERE id=?", (ticket, jid))
                try:
                    if use_stage:
                        x=shows[sid]
                        try:
                            staging.submit(client,context,task_settings,jid,link,identify(link)[1],
                                media_name(x),x["season"],ep,title,sid,x.get("target_season"),x.get("offset",0),
                                confirmed_gap=cfg["inventory"] and ep in follow.missing(x))
                        except guard.Paused:raise
                        except Exception:
                            raise RuntimeError("115 暂存提交未确认，请检查任务及目录") from None
                    else:
                        try:call(*task)
                        finally:guard.finished(context,provider,submit=True)
                except guard.Paused as exc:
                    deferred=exc
                    # 暂存账本写入在离线请求之前。建目录前被拦截时可以安全保留排队状态。
                    if use_stage and jid not in reconcile.tasks(context,{jid}):
                        with db:db.execute("UPDATE jobs SET status='queue',ticket=NULL WHERE id=?",(jid,))
                        break
                    # 请求发出后的网盘异常可能已产生副作用，保留 hold，禁止自动重放。
                    log(title,"提交结果待核对 · "+ticket)
                    errors.append("提交结果待核对 · "+ticket)
                    break
                except Rejected as exc:
                    deferred=guard.pause(context,provider,getattr(exc,"retry_after",None),code="429")
                    with db:
                        db.execute("INSERT INTO rejected VALUES(?,1) ON CONFLICT(id) DO UPDATE SET attempts=attempts+1",(jid,))
                        attempts=db.execute("SELECT attempts FROM rejected WHERE id=?",(jid,)).fetchone()[0]
                        if attempts<=2:
                            db.execute("UPDATE jobs SET status='queue',ticket=NULL WHERE id=?",(jid,))
                    msg="限流，下轮重试" if attempts<=2 else "多次限流，待核对 · "+ticket
                    log(title,msg)
                    errors.append(msg)
                    break
                except RuntimeError as exc:
                    log(title, "待核对 · "+ticket)
                    errors.append(f"提交未确认 · {exc}。先核对网盘，确认未收到后到运行记录重新入队 · 编号 {ticket}")
                    break
                with db:
                    db.execute("UPDATE jobs SET status='done',link='',ticket=NULL WHERE id=?", (jid,))
                if parsed and sid in shows:
                    shows[sid].get("retry_episodes",{}).pop(str(ep),None)
                    shows[sid].setdefault("sent_at",{})[str(ep)]=time.time()
                    if shows[sid].get("independent"):
                        shows[sid].setdefault("saved_quality",{})[str(ep)]=int(follow.specs(title)["quality"] or 0)
                accepted += 1
                if category=="fill":
                    fills+=1
                if parsed:
                    group=follow.group(title)
                    if group and sid in shows:
                        shows[sid].setdefault("last_groups",{})[provider]=group
                submitted.append([title, kind, task[1]["provider"]])
                log(title, "已受理 · "+provider+" · "+("优选升级" if upgraded else "补集" if category=="fill" else "追更")+" · "+why)
                if cfg.get("_manualBatch"):break
                if single and (quick or control.status(context)["mode"]=="running"):
                    if not quick or accepted>=3:break
        if cfg.get("_resume_stage"):
            pending+=" AND kind='磁力' AND id LIKE '%:115'"
        waiting = db.execute("SELECT count(*) " + pending, scopes).fetchone()[0]
        if focused or (active and not errors and wanted):
            pending_titles=[t for t, in db.execute("SELECT title "+pending,scopes)]
            if focused:
                waiting=sum(1 for t in pending_titles if belongs(t))
            if active and not errors and wanted and not chosen:
                outstanding={shows.get(p[0],{}).get("alias",p[0]) for t in pending_titles if (p:=series.parse(t))}
                state["repair"]=[sid for sid in wanted if sid in outstanding or (focused and focused!=sid) or
                                 not any(sid in state["checks"].get(uid(f),{}).get("episodes",{}) for f in feeds)]
        affected=queued_stage_feeds(db) if deferred and deferred.provider=="115" and stage_active(state) else []
        holds = db.execute(f"SELECT title,ticket FROM jobs WHERE status='hold' AND scope IN ({marks}) LIMIT 50", scopes).fetchall()
    if deferred:
        if waiting and not single:state["continue_queue"]=True
        if waiting and affected and (not deferred.spacing or deferred.wait>5):
            previous=state.get("stage_retry",{})
            limits=previous.get("limits",{})
            if focused and single:
                limits[single]=dict(_season=focused,_episodes=sorted(chosen),_stock_only=bool(cfg.get("_stock_only")))
            state["stage_retry"]=dict(round=state.get("autoRound",{}).get("start") if context.get("_heartbeat") else None,at=deferred.until,limits=limits,
                                      feeds=list(dict.fromkeys(previous.get("feeds",[])+affected)))
    if checked_upgrades and not deferred and not errors and not waiting and not control.blocked(context):
        for sid in checked_upgrades:shows[sid]["upgrade_checked"]=time.time()
    summary = f"扫描 {scanned} 条 · 匹配 {matched} 个链接 · 已受理 {accepted} · 队列 {waiting} · 待核对 {len(holds)}" if active else f"只读预览 · 扫描 {scanned} 条 · 匹配 {matched} 个链接 · 未提交"
    if deferred:summary+=" · "+str(deferred)
    if skipped:summary+=" · 跳过 "+str(len(skipped))+" 部（"+"、".join(dict.fromkeys(skipped))+"）"
    if active:
        for feed in feeds:
            for sid in state["checks"].get(uid(feed),{}).get("episodes",{}):
                if sid in shows:
                    chase_seen.setdefault(sid,dict(name=shows[sid].get("official") or shows[sid]["name"],source="RSS",season=shows[sid].get("season")))
        sent_by={}
        for title,kind,provider in submitted:
            part=series.parse(title)
            if part:
                dest=shows.get(part[0],{}).get("alias",part[0])
                sent_by.setdefault(dest,dict(episodes=set(),sources=set()))
                sent_by[dest]["episodes"].add(part[3])
                sent_by[dest]["sources"].add({"115":"115网盘","123":"123云盘","guangya":"光鸭云盘"}.get(provider,provider or kind))
        chase_records=[]
        for sid,meta in chase_seen.items():
            got=sent_by.get(sid)
            if got:
                chase_records.append(chase.make_record(time.time(),sid,meta["name"],"transferred",
                    sorted(got["episodes"]),"、".join(sorted(got["sources"])),
                    "已转存第 "+chase.compact_ranges(sorted(got["episodes"]))+" 集",meta.get("season")))
            elif sid in chase_errors:
                chase_records.append(chase.make_record(time.time(),sid,meta["name"],"attention",
                    (),meta["source"],chase_errors[sid],meta.get("season")))
            else:
                chase_records.append(chase.make_record(time.time(),sid,meta["name"],"none",
                    (),meta["source"],"无新集",meta.get("season")))
        for sid,msg in chase_errors.items():
            if not sid:
                chase_records.append(chase.make_record(time.time(),name="本轮检查",result="attention",note=msg))
        if holds and not any(r["result"]=="attention" for r in chase_records):
            chase_records.append(chase.make_record(time.time(),name="本轮检查",result="attention",
                note=f"{len(holds)} 项提交结果待核对，请先查看任务中心"))
        if chase_records:
            state["chase_log"]=chase.append_log(state.get("chase_log",[]),chase_records)
    if single or errors or submitted or baseline or not state["history"] or state["history"][0]["text"] != summary:
        state["history"].insert(0, dict(time=stamp(), text=summary, sent=submitted[:100], errors=errors[:4], details=records, holds=holds, reasons=reasons))
    partial=cfg.get("_batch_ids") and any(not state["checks"].get(k,{}).get("error") for k in context["_processed"])
    batch_error=errors[0] if single and cfg.get("_quick_batch") and accepted and errors and not deferred else ""
    if errors and not deferred and not partial and not (stage_error and (single or cfg.get("_resume_stage"))) and not batch_error:
        print(summary, flush=True)
        raise RuntimeError(" / ".join(errors[-4:]))
    ui = [{"type": "heading", "text": summary}]
    if errors:ui.append({"type":"text","text":" / ".join(errors[-4:])})
    if not active:
        hint = "预览不会下载。确认列表后，选择网盘并开启自动转存，再保存设置。"
        if not connected(cfg):
            hint = "预览不会下载。要自动转存，请把「实用工具 → OpenAPI」创建的访问令牌粘贴到「基础设置」。"
        ui.append({"type":"text","text":hint})
    elif baseline:
        ui.append({"type":"text","text":f"已记下 {baseline} 个历史资源，后续按追更和补集设置处理。如需补齐首尾集，请检查「补全所有已播集」。"})
    if holds:
        ui.append({"type": "table", "label": "先查网盘记录，避免重复提交", "headers": ["标题", "重试编号"], "rows": [list(r) for r in holds]})
    if submitted:
        ui.append({"type": "table", "label": "本轮已受理", "headers": ["标题", "类型", "目标"], "rows": submitted[:100]})
    if rows:
        ui.append({"type": "table", "label": "提交前快照 · 最多 100 条", "headers": ["源", "标题", "类型", "处理方式"], "rows": rows})
    elif not skipped:
        ui.append({"type": "text", "text": "未匹配到资源，请检查订阅内容和关键词。"})
    reason=""
    if active and not accepted and not (skipped and not scanned):
        if holds:
            reason="有待核对的任务，请先查看运行记录"
        elif baseline:
            reason="已记录首批资源，整季补齐需开启补全所有已播集"
        elif waiting:
            reason="任务排队中，将按优选等待时间或后续调度继续"
        else:
            reasons=list(dict.fromkeys(r for _,r in records if r not in ("待提交","首次跳过")))
            reason="、".join(reasons[:2]) or ("没有新资源，旧集可手动选择" if scanned else "订阅暂时没有资源")
    if not deferred and waiting and accepted and single and len(set(selected+shares))==1:
        # 返回剩余秒数，让页面在两批之间等待，无需再扫描一次才获知间隔。
        try:guard.check(context,(selected+shares)[0],submit=True)
        except guard.Paused as exc:deferred=exc
    if deferred:
        reason=str(deferred)+(" · 提交结果待核对" if holds else "")
    return {"ui": ui, "incomplete":bool(errors or deferred),
            "waitSeconds":deferred.wait if deferred and deferred.spacing else 0,
            "drivePaused":bool(deferred and not deferred.spacing), "skipped":skipped, "reason":stage_error or batch_error or reason, "batchError":bool(batch_error),
            "episodes":[part[3] for title,_,_ in submitted[-3:] if (part:=series.parse(title))], "stageBlocked":bool(stage_error), "scanned": scanned, "matched": matched, "accepted": accepted, "queued": waiting, "baseline": baseline, "fills": fills}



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
        return {"sources": {}, "checks": {}, "history": [], "chase_log": [], "chase_cooldown": {}}
    try:
        state=json.loads(path.read_text(encoding="utf8"))
        if "automationVersion" not in state:
            state["legacyAutomation"]=True
            state["legacyMigration"]=True
        for show in state.get("series",{}).values():
            if show.get("poster") and not (mikan.cover(show["poster"]) or animehub.cover(show["poster"])):
                show.pop("poster",None)
                show.pop("attempt",None)
        state.pop("matches",None)
        state.setdefault("chase_log",[])
        state.setdefault("chase_cooldown",{})
        for old in (state.pop("binding",{}),state.pop("account",{})):
            if not old.get("fid"):continue
            # 按原订阅编号迁移已同步的卡片。绝不读取登录凭据。
            fid=old["fid"]
            with closing(catalog(context)) as db,db:
                db.execute("UPDATE lanes SET active=0 WHERE feed=? AND lane LIKE 'account-%'",(fid,))
                for mid,card in old.get("entries",{}).items():
                    sid=card.get("sid")
                    show=state.get("series",{}).get(sid)
                    if not show or not re.fullmatch("[0-9]{1,10}",mid):
                        continue
                    if show.get("unfollowed"):continue
                    show.setdefault("bangumi",mid)
                    lane="import-"+mid
                    db.execute("INSERT OR IGNORE INTO lanes(feed,sid,lane,anchor,active,label) VALUES(?,?,?,?,1,'单番追更')",(fid,sid,lane,mid))
                    db.execute("INSERT OR IGNORE INTO tracks VALUES(?,?,?,?,?,?)",(fid,sid,lane,mid,"",show.get("latest") or None))
        return state
    except (ValueError, OSError):
        raise RuntimeError("订阅记录无法读取，请检查插件数据目录和备份") from None


def migrate_schedule(context):
    root=Path(context["data_dir"])
    source=root/"subscriptions.json"
    if not source.exists():return
    with source.open("rb") as stream:
        if stream.read(25).startswith(b'{"automationVersion": 21,'):return
    state=load_state(context)
    if state.get("automationVersion")==21 and not state.get("legacyMigration"):return
    # 仅在持有执行锁时迁移。先完整备份，失败则不进入派发。
    backup=root/"before-v021"
    backup.mkdir(exist_ok=True)
    for path in (source,reconcile.jobs_path(context),root/"handoff.sqlite3"):
        dest=backup/path.name
        if dest.exists() or not path.exists():continue
        tmp=dest.with_suffix(".tmp")
        if path==source:tmp.write_bytes(path.read_bytes())
        else:
            deadline=time.monotonic()+10
            def progress(status,remaining,total):
                if status!=sqlite3.SQLITE_DONE and time.monotonic()>deadline:
                    raise RuntimeError("备份超时，未启动自动任务，请稍后重试")
            with closing(sqlite3.connect(path,timeout=2)) as db,closing(sqlite3.connect(tmp)) as copy:
                db.backup(copy,pages=256,progress=progress)
        tmp.replace(dest)
    reconcile.protect_legacy(context)
    for key in ("continue_queue","stage_retry","feed_queue","next_attempt"):state.pop(key,None)
    for x in state.get("series",{}).values():
        if x.get("latest") and not x.get("alias"):
            x["stock_start"]=max(x["latest"],x.get("stock_start",0))
    state.pop("legacyMigration",None)
    state["autoRound"]=dict(start=time.time(),remaining=[],dispatch=[])
    save_state(state,context)


def save_state(state, context):
    if not state.get("legacyMigration"):state["automationVersion"]=21
    state["history"] = state["history"][:40]
    if isinstance(state.get("chase_log"),list):
        state["chase_log"]=chase.trim(state["chase_log"])
    if isinstance(state.get("chase_cooldown"),dict):
        state["chase_cooldown"]={k:v for k,v in state["chase_cooldown"].items()
            if isinstance(v,dict) and time.time()-(v.get("at") or 0)<=7*86400}
    for x in state.get("series",{}).values():
        if x.get("independent") and follow.verified(x):
            old=x.get("missing_since",{})
            x["missing_since"]={str(ep):old.get(str(ep),time.time()) for ep in follow.missing(x)}
    path = Path(context["data_dir"]) / "subscriptions.json"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state if state.get("legacyMigration") else {"automationVersion":21,**state}, ensure_ascii=False), encoding="utf8")
    tmp.replace(path)


def manual(params):
    return list(dict.fromkeys(feed_url(s.strip()) for s in params.get("feeds", "").splitlines() if s.strip()))


def ready_source(state,source,params):
    if not source.get("mid"):return params.get("rss_enabled",True)
    only=state.get("rules",{}).get(uid(source["url"]),{}).get("sites",[])
    return bool((params.get("rss_enabled",True) and source.get("custom_rss")) or str(params.get("extra_sites") or "").strip()
        or any(v["enabled"] and (not only or host in only) for host,v in hub_sites(state).items()))


def combined(params, state):
    urls = manual(params) if params.get("rss_enabled",True) else []
    urls.extend(s["url"] for s in state["sources"].values() if s["enabled"] and ready_source(state,s,params))
    order={k:i for i,k in enumerate(state.get("rssOrder",[]))}
    return sorted(dict.fromkeys(urls),key=lambda url:-1 if state["sources"].get(uid(url),{}).get("mid") else order.get(uid(url),1000))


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



def public_mikan(path,params):
    proxy=checked_proxy(params)
    def budget(seconds):
        if "_site_deadline" not in params:return seconds
        left=params["_site_deadline"]-time.monotonic()
        if left<0.4:raise RuntimeError("本站检查超时")
        return min(seconds,left)
    try:
        return request(mikan.ROOT+path,proxy,timeout=budget(2.5 if "_site_deadline" in params else 4))
    except RuntimeError as exc:
        if "429" in str(exc):raise
        return request("https://mikanime.tv"+path,proxy,timeout=budget(5))


def public_fetch(params):
    proxy=checked_proxy(params)
    def fetch(url,body=None):
        return request(url,proxy,body=body,timeout=3)
    return fetch


def bgm_list(query,quarter,state,params,context):
    fetch=public_fetch(params)
    key=("list2:" if query or quarter else "calendar3:")+uid(query+"|"+quarter)
    def get():
        rows=animehub.listing(fetch,query,quarter)[:300]
        if quarter and not query and rows and hub_sites(state).get(animehub.MIKAN,{}).get("enabled"):
            try:
                path="/api/v1/bangumi?"+follow.urlencode(dict(year=quarter[:4],season=quarter[4]))
                posters=mikan.calendar_cards(public_mikan(path,dict(params,_site_deadline=time.monotonic()+4)))
                for row in rows:
                    row["poster"]=posters.get(row.get("mikan"),{}).get("poster","")
            except follow.ERRORS:pass
        if not rows and not query:raise RuntimeError("暂无日历")
        return rows
    with closing(catalog(context)) as db,db:
        cards,warning=animehub.cache(db,key,get)
        db.executemany("INSERT OR REPLACE INTO discovery VALUES(?,?,0,?)",
                       [(x["mid"],json.dumps(x),time.time()) for x in cards])
        db.execute("DELETE FROM discovery WHERE calendar=0 AND seen<?",(time.time()-604800,))
    for item in cards:
        for src in state["sources"].values():
            if src.get("bgm")==item["bgm"] or (item.get("mikan") and item["mikan"]==src.get("mid")):
                item["status"]="已追番" if src["enabled"] else "订阅已暂停"
                break
    return dict(items=cards,warning=warning)


def bgm_info(mid,params,context):
    fetch=public_fetch(params)
    with closing(catalog(context)) as db,db:
        row=db.execute("SELECT card FROM discovery WHERE mid=?",(mid,)).fetchone()
        previous=json.loads(row[0]) if row else {}
        try:
            info,warning=animehub.cache(db,"detail2:"+mid,lambda:animehub.detail(mid[1:],fetch),86400)
        except RuntimeError:
            if not previous:raise
            info=previous
            warning="Bangumi 暂不可用，显示已知资料"
            if previous.get("mikan"):
                try:
                    data=json.loads(public_mikan("/api/v1/bangumi/"+previous["mikan"],dict(params,_site_deadline=time.monotonic()+5)))
                    if str(data.get("id"))==previous["mikan"]:
                        info.update(description=str(data.get("description") or "")[:1200],start=previous.get("date",""),
                                    total=str(data.get("totalEpisode") or "")[:5])
                        warning="Bangumi 暂不可用，简介来自蜜柑"
                except follow.ERRORS:pass
        for k in ("weekday","date","poster","aliases","air","mikan"):
            if not info.get(k) and previous.get(k):info[k]=previous[k]
        db.execute("INSERT OR REPLACE INTO discovery VALUES(?,?,0,?)",(mid,json.dumps(info),time.time()))
        return dict(info,warning=warning)


def hub_sites(state):
    # v0.1.10 保存预设时可能顺带写入未检测的默认蜜柑。
    return {k:v for k,v in state.get("sites",{}).items() if k!=animehub.MIKAN or v.get("checked") or v.get("explicit") or not v.get("enabled")}


def rss_sources(state,params):
    urls={uid(url):url for url in manual(params)}
    for k,x in state["sources"].items():
        if not x.get("mid"):urls.setdefault(k,x["url"])
    return {k:urls[k] for k in dict.fromkeys(state.get("rssOrder",[])+list(urls)) if k in urls}


def site_action(payload,state,params,context):
    sites=hub_sites(state)
    op=payload.get("op","list")
    host=payload.get("host","")
    if op in ("toggle","remove","test","first") and host not in sites:
        raise ValueError("站点已变更")
    rss=rss_sources(state,params)
    if op=="batch":
        scope=payload.get("scope")
        mapping=sites if scope=="site" else rss
        ids=payload.get("ids")
        if scope not in ("site","rss") or not isinstance(ids,list) or not ids or any(not isinstance(k,str) or k not in mapping for k in ids) or len(set(ids))!=len(ids):
            raise ValueError("请选择有效来源")
        action=payload.get("action")
        if action=="order":
            if set(ids)!=set(mapping):raise ValueError("列表已变化，请刷新")
            if scope=="site":sites={k:sites[k] for k in ids}
            else:state["rssOrder"]=ids
        elif action in ("enable","disable","remove"):
            if scope=="rss" and any(rss[k] in manual(params) for k in ids):raise ValueError("本体配置的 RSS 请在插件设置修改")
            if action=="remove" and payload.get("confirmed") is not True:raise ValueError("请确认移除")
            if action=="remove" and scope=="rss":
                with closing(catalog(context)) as db,db:
                    for k in ids:drop_feed(state,db,k)
            else:
                for k in ids:
                    if action=="remove":del sites[k]
                    else:
                        x=(sites if scope=="site" else state["sources"])[k]
                        x["enabled"]=action=="enable"
                        if scope=="site":x["explicit"]=True
        else:raise ValueError("未知操作")
    elif op in ("add","test"):
        host,paths=animehub.site_input(payload.get("url","") if op=="add" else host)
        if op=="add" and payload.get("unique") and host in sites:return dict(duplicate=True)
        if host not in sites and len(sites)>=30:
            raise ValueError("最多保存 30 个搜索站点")
        if op=="test":
            paths=[sites[host]["path"]]
        proxy=checked_proxy(params)
        deadline=time.monotonic()+9
        samples={}
        def get(url):
            if url in samples:return samples[url]
            left=deadline-time.monotonic()
            if left<0.4:raise RuntimeError("检测超时")
            if host==animehub.MIKAN:
                raw=public_mikan("/RSS/Classic",dict(params,_site_deadline=deadline))
            else:raw=request(url,proxy,timeout=min(left,2.5))
            samples[url]=list(entries(raw,True))
            return samples[url]
        start=time.monotonic()
        path,count=animehub.probe(host,paths,get)
        # 复用识别时的响应，按磁链去重。蜜柑另外验证片名检索。
        digests=set()
        hits=errors=0
        for word in ("芙莉莲","Frieren","柯南"):
            try:
                if host==animehub.MIKAN:
                    left=deadline-time.monotonic()
                    if left<0.5:raise RuntimeError("检测超时")
                    raw=public_mikan("/RSS/Search?searchstr="+quote(word),dict(params,_site_deadline=deadline))
                    rows=entries(raw,True)
                else:rows=get("https://"+host+path.replace("{keyword}",quote(word)))
                found={k for _,links,_ in rows for k,v in links.items() if v[0]=="磁力"}
                hits+=bool(found)
                digests.update(found)
            except follow.ERRORS+(OSError,):errors+=1
        sites[host]=dict(host=host,path=path,hits=hits,errors=errors,sampleCount=len(digests),enabled=sites.get(host,{}).get("enabled",True),
                         checked=stamp(),count=count,ms=round((time.monotonic()-start)*1000))
    elif op=="health":
        ids=payload.get("ids")
        if not isinstance(ids,list) or not 1<=len(ids)<=3 or any(not isinstance(k,str) or k not in sites for k in ids) or len(set(ids))!=len(ids):
            raise ValueError("每批请选择 1 至 3 个站点")
        proxy=checked_proxy(params)
        def check(domain):
            site=sites[domain]
            start=time.monotonic()
            hits=set()
            status="无有效样本"
            try:
                for word in ("芙莉莲","Frieren","柯南"):
                    left=start+6-time.monotonic()
                    if left<0.5:raise TimeoutError()
                    if domain==animehub.MIKAN:
                        raw=public_mikan("/RSS/Search?searchstr="+quote(word),dict(params,_site_deadline=start+6))
                    else:
                        raw=request("https://"+domain+site["path"].replace("{keyword}",quote(word)),proxy,timeout=min(left,2))
                    for _,links,_ in entries(raw,True):
                        hits.update(k for k,v in links.items() if v[0]=="磁力")
                    if hits:
                        status="可用"
                        break
            except follow.ERRORS+(OSError,ET.ParseError) as exc:
                status="需要验证" if re.search(r"401|403|登录|验证",str(exc)) else "连接或解析失败"
            return dict(host=domain,status=status,ms=round((time.monotonic()-start)*1000),samples=len(hits))
        reports=animehub.parallel(check,ids,3)
        for report in reports:
            site=sites[report["host"]]
            site.update(health=report["status"],ms=report["ms"],checked=stamp())
            if site["health"]=="可用":
                site.pop("failures",None)
                site.pop("resume_at",None)
        save_state(state,context)
        return dict(reports=reports)
    elif op=="first":sites={host:sites[host],**sites}
    elif op=="toggle":
        sites[host]["enabled"]=not sites[host]["enabled"]
        sites[host]["explicit"]=True
        sites[host].pop("resume_at",None)
        sites[host].pop("failures",None)
    elif op=="remove":del sites[host]
    elif op=="search":
        query=str(payload.get("query","")).strip()
        if not 1<=len(query)<=60 or re.search(r"https?://|token=|[\x00-\x1f]",query,re.I):
            raise ValueError("请输入片名")
        show=dict(name=query,season=1)
        results=site_results(sites,show,params,time.monotonic()+8,host)
        seen=set()
        items=[]
        failed=[]
        for domain,rows,_,_ in results:
            if rows is None:
                failed.append(domain)
                continue
            for title,links,_ in rows:
                for digest,(kind,_) in links.items():
                    if kind=="磁力" and digest not in seen:
                        seen.add(digest)
                        if len(items)<100:items.append(dict(title=clean(title),host=domain))
        return dict(items=items,count=len(seen),failed=failed)
    elif op=="strategy":
        if payload.get("value") not in ("ordered","compare"):raise ValueError("请选择检索方式")
        state["strategyMode"]=payload["value"]
    elif op=="preset":
        if payload.get("value") not in ("","daily","quality","small","fast"):raise ValueError("请选择预设")
        state["preset"]=payload["value"]
    elif op!="list":raise ValueError("未知操作")
    if op!="list":
        state["sites"]=sites
        save_state(state,context)
    rss=rss_sources(state,params)
    result=dict(items=list(sites.values()),preset=state.get("preset",""),strategy=state.get("strategyMode","ordered"),
                rss=[dict(id=k,name=(urlsplit(url).hostname or "RSS")+" · "+k[:5],locked=url in manual(params),
                          enabled=url in manual(params) or state["sources"][k]["enabled"]) for k,url in rss.items()])
    if payload.get("refresh") and op in ("batch","add","toggle","remove","first","preset"):
        result["view"]=dashboard(effective(context["params"],context,state),state,context,int(payload.get("page",0)),str(payload.get("wallQuery",""))[:100],payload.get("mode","all"))
    return result


def coverage_match(title,show,direct):
    if not direct:return match_title(title,show)
    part=series.parse(clean(title))
    return bool(part and part[2]==show.get("season",1))


def match_title(title,show):
    parsed=series.parse(clean(title))
    if not parsed or parsed[2]!=show.get("season",1):return False
    years=re.findall(r"[（(](19[0-9]{2}|20[0-9]{2})[）)]",title)
    if years and show.get("year") and str(show["year"]) not in years:return False
    names=[show["name"],show.get("official"),show.get("original"),*show.get("mikan_aliases",[])]
    for name in names:
        if not name:continue
        part=series.parse(name+" - 01")
        if part and part[2]==parsed[2] and series.norm(part[1])==series.norm(parsed[1]):return True
    return False


def next_feed(raw,url):
    # 只接受同一搜索路径、同一查询条件的相邻数字页，拒绝跨站和额外参数。
    from urllib.parse import urljoin
    base=urlsplit(url)
    for node in ET.fromstring(raw).iter():
        if node.tag.split("}")[-1]!="link" or node.get("rel")!="next" or not node.get("href"):continue
        dest=urlsplit(urljoin(url,node.get("href")))
        if (dest.scheme,dest.netloc,dest.path)!=(base.scheme,base.netloc,base.path):continue
        a,b=[parse_qs(u.query,keep_blank_values=True) for u in (base,dest)]
        for key in ("page","p"):
            old=a.get(key,["1"])
            if len(old)==1 and re.fullmatch("[0-9]{1,5}",old[0]) and b==dict(a,**{key:[str(int(old[0])+1)]}):
                return dest.geturl()


def site_key(site,show):
    return (animehub.search_url(site,show),show.get("name"),show.get("original"),show.get("official"),tuple(show.get("mikan_aliases",[])),show.get("season"))


def prefetch_sites(batch,state,cfg,deadline):
    # 只并行公开检索。写库、筛选、首轮基线与网盘操作仍按订阅顺序执行。
    from threading import BoundedSemaphore
    jobs={}
    slots={}
    sites=hub_sites(state)
    for source,show in batch:
        only=state.get("rules",{}).get(uid(source["url"]),{}).get("sites",[])
        for host,site in sites.items():
            if not site["enabled"] or site.get("resume_at",0)>time.time() or (only and host not in only):continue
            slots.setdefault(host,BoundedSemaphore(2))
            jobs.setdefault(site_key(site,show),(site,show))
    def load(key):
        site,show=jobs[key]
        with slots[site["host"]]:
            if time.monotonic()+0.5>=deadline:return key,None
            row=site_results({site["host"]:site},show,dict(cfg),deadline)[0]
            return key,row
    return {key:row for key,row in animehub.parallel(load,list(jobs),workers=4) if row is not None}


def site_results(sites,show,cfg,deadline,only=""):
    proxy=checked_proxy(cfg)
    def search(site):
        cached=cfg.get("_prefetched",{}).get(site_key(site,show))
        if cached is not None:return cached
        host=site["host"]
        dates,sizes={},{}
        try:
            left=deadline-time.monotonic()
            if left<0.4:raise RuntimeError("站点超时")
            url=animehub.search_url(site,show)
            def fetch():
                if host==animehub.MIKAN:
                    return public_mikan(url.removeprefix(mikan.ROOT),dict(cfg,_site_deadline=deadline))
                return request(url,proxy,timeout=min(left,3))
            raw,rows=search_entries(cfg,url,fetch,dates,sizes)
            direct=host==animehub.MIKAN and animehub.number(show.get("bangumi"))
            if not direct and host!=animehub.MIKAN:
                for _ in range(2):
                    left=deadline-time.monotonic()
                    if left<0.6:break
                    try:
                        url=next_feed(raw,url)
                        if not url:break
                        raw,more=search_entries(cfg,url,lambda:request(url,proxy,timeout=min(left,3)),dates,sizes)
                        rows.extend(more)
                    except follow.ERRORS+(OSError,ET.ParseError):break
            dual="page=rss" in site["path"] and show.get("original") and show["original"]!=show["name"]
            if not direct and (dual or not any(match_title(t,show) and any(v[0]=="磁力" for v in links.values()) for t,links,_ in rows)):
                # 无同季命中时最多再试两个已有译名或原名。
                tried={animehub.search_url(site,show)}
                for word in [show.get("name"),show.get("original"),*show.get("mikan_aliases",[])]:
                    if not word:continue
                    alt=animehub.search_url(site,dict(name=word))
                    if alt in tried:continue
                    left=deadline-time.monotonic()
                    if len(tried)>=3 or left<0.6:break
                    tried.add(alt)
                    try:
                        url=alt
                        _,more=search_entries(cfg,url,fetch,dates,sizes)
                        rows.extend(more)
                        if any(match_title(t,show) and any(v[0]=="磁力" for v in links.values()) for t,links,_ in more):break
                    except follow.ERRORS+(OSError,):pass
            return host,rows,dates,sizes
        except follow.ERRORS+(OSError,):
            return host,None,{},{}
    jobs=[s for s in sites.values() if s["enabled"] and (not only or s["host"]==only)]
    return [search(jobs[0])] if len(jobs)==1 else animehub.parallel(search,jobs)


def read_independent(source,show,cfg,state,deadline,log,dates,sizes):
    sites=hub_sites(state)
    only=state.get("rules",{}).get(uid(source["url"]),{}).get("sites",[])
    if only:sites={k:v for k,v in sites.items() if k in only}
    # 连续失败的站点只在后台暂缓，手动检查始终可以立即试用。
    now=time.time()
    cooling={h for h,s in sites.items() if cfg.get("_batch_feed") and s.get("enabled") and s.get("resume_at",0)>now}
    available={h:s for h,s in sites.items() if h not in cooling and s.get("enabled")}
    ordered=state.get("strategyMode","ordered")=="ordered" and not cfg.get("_browseAll")
    targets=set(cfg.get("_seek") or ())
    remaining=set(targets)
    rule=cfg.get("_sourceRule",cfg)
    options=preference(rule,show)
    include,exclude=scope_filters(dict(defaults(),**cfg))
    def collect(result):
        host,rows,_,mb=result
        if not ordered or not rows:return
        direct=host==animehub.MIKAN and animehub.number(show.get("bangumi"))
        for title,links,_ in rows:
            part=series.parse(clean(title))
            if not part or not coverage_match(title,show,direct):continue
            text=title.casefold()
            if any(word in text for word in exclude) or (include and not any(all(word in text for word in words) for words in include)):continue
            if not series.allowed(title,rule) or not series.allowed(title,cfg):continue
            rank,exact,_=follow.evaluate(title,options,mb.get(title,0))
            if rank is None or (not exact and options.get("mode")=="wait"):continue
            keys=[k for k,v in links.items() if v[0]=="磁力" and k not in cfg.get("_skipKeys",set())]
            if not keys:continue
            for key in keys:cfg.setdefault("_sourcePriority",{}).setdefault(key,len(results))
            if not series.collection(title):remaining.discard(part[3])
    stop=cfg.get("_stopSearch",lambda:False)
    if ordered:
        results=[]
        for h,site in available.items():
            if (targets and not remaining) or stop():break
            if time.monotonic()+0.4>=deadline:break
            result=site_results({h:site},show,cfg,deadline)[0]
            results.append(result)
            collect(result)
    else:results=site_results(available,show,cfg,deadline)
    for host,rows,_,_ in results:
        site=sites[host]
        if rows is not None:
            site["lastOK"]=now
            site.pop("failures",None)
            site.pop("resume_at",None)
        elif cfg.get("_batch_feed"):
            site["lastError"]=now
            site["failures"]=min(7,site.get("failures",0)+1)
            if site["failures"]>=3:
                site["resume_at"]=now+min(21600,900*2**(site["failures"]-3))
    # 用户另填的搜索模板也属于站点，先于 RSS 执行。
    if cfg.get("extra_sites") and not stop() and (not ordered or not targets or remaining):
        for i,template in enumerate([x for x in cfg["extra_sites"].splitlines() if x.strip()][:2]):
            if stop() or (ordered and targets and not remaining):break
            extra,ds,sz=[],{},{}
            extra_candidates(dict(cfg,extra_sites=template),show,extra,ds,sz,log,min(deadline,time.monotonic()+3))
            if extra:
                results.append(("附加站点 "+str(i+1),extra,ds,sz))
                collect(results[-1])
    fallbacks=[]
    if cfg.get("rss_enabled",True):
        if source.get("custom_rss"):fallbacks.append(source["custom_rss"])
        if targets and ordered:
            # 带有单独目标或筛选规则的订阅沿用自己的处理流程，不能绕过其限制。
            fallbacks.extend(url for url in rss_sources(state,cfg).values() if not personal(url) and
                             not state.get("rules",{}).get(uid(url)) and not state.get("excluded",{}).get(uid(url)) and
                             (url in manual(cfg) or state["sources"][uid(url)]["enabled"]))
    for url in dict.fromkeys(fallbacks):
        if (ordered and targets and not remaining) or stop():break
        if time.monotonic()+0.4>=deadline:break
        ds,sz={},{}
        label="单番 RSS" if url==source.get("custom_rss") else "RSS "+uid(url)[:6]
        try:
            _,rows=search_entries(cfg,url,lambda:request(url,checked_proxy(cfg),timeout=min(3,max(.2,deadline-time.monotonic()))),ds,sz)
            results.append((label,rows,ds,sz))
            collect(results[-1])
        except follow.ERRORS+(OSError,):results.append((label,None,{},{}))
    items=[]
    seen=set()
    failures=[]
    # 已追番后新添加的站点和首次恢复的站点不把旧集当新发布。
    known=set(source.get("known_sites",[animehub.MIKAN] if "polled" in source or "initial" in source else []))
    baseline=set(source.get("site_baseline",[]))
    for host,rows,ds,sz in results:
        if rows is None:
            failures.append(host)
            log(show["name"],host+" 暂不可用")
            continue
        site_id=uid(source["custom_rss"]) if host=="单番 RSS" else host
        initial=site_id not in known and not host.startswith("附加站点 ")
        known.add(site_id)
        direct=host==animehub.MIKAN and animehub.number(show.get("bangumi"))
        for title,links,identity in rows:
            if not direct and not match_title(title,show):continue
            fresh={k:v for k,v in links.items() if k not in seen and (direct or v[0]=="磁力")}
            if not fresh:continue
            seen.update(fresh)
            if initial:baseline.update(fresh)
            items.append((title,fresh,identity))
            dates[title]=ds.get(title,"")
            sizes[title]=sz.get(title,0)
    source["known_sites"]=sorted(known & (set(sites)|{uid(source.get("custom_rss",""))}|{"RSS "+k[:6] for k in rss_sources(state,cfg)}))
    source["site_baseline"]=sorted(baseline)
    source["failed_sites"]=failures+sorted(cooling)
    if not source["failed_sites"]:
        source.pop("retry_at",None)
        source.pop("retry_count",None)
    if not items and len(failures)==len(results):
        if cooling and not results:raise RuntimeError("资源站连续失败，已安排稍后重试，也可手动检测")
        if not results:raise RuntimeError("本订阅没有启用可用来源，请核对资源站和订阅筛选")
        raise RuntimeError(f"本次 {len(failures)} 个来源均未响应或读取失败，将自动重试")
    return items


def direct_url(mid):
    if mid.startswith("b"):return "https://bgm.tv/subject/"+mid[1:]
    return mikan.ROOT+"/RSS/Bangumi?bangumiId="+mid


def browse(payload,state,params,context):
    query=str(payload.get("query","")).strip()
    if len(query)>60 or re.search(r"https?://|token=|[\x00-\x1f]",query,re.I):
        raise ValueError("请只输入番剧名称")
    now=time.time()
    warning=""
    quarter=str(payload.get("quarter",""))
    if quarter and not re.fullmatch(r"20[0-9]{2}[冬春夏秋]",quarter):raise ValueError("请选择季度")
    if payload.get("provider")=="bgm":
        try:return bgm_list(query,quarter,state,params,context)
        except RuntimeError:warning="Bangumi 暂不可用，已切换蜜柑"
    with closing(catalog(context)) as db,db:
        previous={mid:json.loads(card) for mid,card in db.execute("SELECT mid,card FROM discovery WHERE calendar>0")}
        stamp=db.execute("SELECT MAX(calendar) FROM discovery").fetchone()[0] or 0
        if quarter and not query:
            path="/api/v1/bangumi?"+follow.urlencode(dict(year=quarter[:4],season=quarter[4]))
            cards={k:v for k,v in mikan.calendar_cards(public_mikan(path,params)).items() if quarter in v["seasons"]}
            if not cards:warning="蜜柑没有返回该季度的番剧"
        elif query:
            word=series.norm(query)
            if not word:raise ValueError("请输入片名关键词")
            cards={k:v for k,v in previous.items() if any(word in series.norm(n) for n in [v["name"]]+v["aliases"])}
            try:
                results=mikan.search_cards(public_mikan("/Home/Search?"+follow.urlencode(dict(searchstr=query)),params))
                for mid,card in results.items():cards.setdefault(mid,previous.get(mid,card))
            except (RuntimeError,ValueError):
                if not cards:raise
                warning="站内搜索暂不可用，仅显示本地日历匹配项"
        elif previous and now-stamp<3600:
            cards=previous
        else:
            try:
                cards=mikan.calendar_cards(public_mikan("/api/v1/bangumi",params))
            except (RuntimeError,ValueError):
                if not previous:raise
                cards=previous
                warning="日历更新失败，显示上次成功获取的内容"
            else:
                db.execute("UPDATE discovery SET calendar=0")
                db.executemany("INSERT OR REPLACE INTO discovery VALUES(?,?,?,?)",
                               [(k,json.dumps(v),now,now) for k,v in cards.items()])
        if query or quarter:
            db.executemany("""INSERT INTO discovery VALUES(?,?,0,?)
                              ON CONFLICT(mid) DO UPDATE SET seen=excluded.seen""",
                           [(k,json.dumps(v),now) for k,v in cards.items()])
        db.execute("DELETE FROM discovery WHERE calendar=0 AND seen<?",(now-86400,))
    tracked={s.get("mid"):s for s in state["sources"].values()}
    for source in state["sources"].values():
        mapped=state.get("series",{}).get(source.get("sid"),{}).get("bangumi")
        if mapped:tracked[mapped]=source
    for url in manual(params):
        if urlsplit(url).hostname in MIKAN:
            tracked[parse_qs(urlsplit(url).query).get("bangumiId",[""])[0]]=dict(enabled=True)
    for mid,card in cards.items():
        if mid in tracked:card["status"]="已追番" if tracked[mid]["enabled"] else "订阅已暂停"
    return dict(items=list(cards.values())[:300],warning=warning)


def follow_show(payload,state,params,context):
    mid=str(payload.get("mid",""))
    if not re.fullmatch("b?[1-9][0-9]{0,9}",mid):raise ValueError("请选择番剧")
    with closing(catalog(context)) as db,db:
        row=db.execute("SELECT card FROM discovery WHERE mid=?",(mid,)).fetchone()
        if not row:raise ValueError("请重新搜索后再追番")
        card=json.loads(row[0])
        if card.get("bgm"):
            for key,source in state["sources"].items():
                if source.get("bgm")==card["bgm"]:return dict(id=key,existing=True)
            if not card.get("mikan"):
                def offline(_):raise RuntimeError("等待后台映射")
                animehub.mapped(db,card,offline if payload.get("quick") else public_fetch(params))
            mid=card.get("mikan",mid)
    url=direct_url(mid)
    fid=uid(url)
    for key,src in state["sources"].items():
        if src.get("mid") and src["mid"]!=mid and state.get("series",{}).get(src.get("sid"),{}).get("bangumi")==mid:
            return dict(id=key,existing=True)
    if fid in state["sources"] or url in manual(params):
        if fid in state["sources"] and card.get("bgm") and state["sources"][fid].get("sid"):
            entry=state["sources"][fid]
            entry["bgm"]=card["bgm"]
            book=state["series"][entry["sid"]]
            book.update(bgm=card["bgm"],original=card.get("original",""),
                        mikan_aliases=list(dict.fromkeys(book.get("mikan_aliases",[])+card["aliases"])))
            save_state(state,context)
        return dict(id=fid,existing=True)
    if sum(bool(x.get("mid")) for x in state["sources"].values())>=80:
        raise ValueError("当前最多支持 80 部独立追番，请先移除不再使用的订阅")
    book=state.setdefault("series",{})
    sid=next((k for k,x in book.items() if x.get("bangumi")==mid and not x.get("alias")),uid("mikan:"+mid))
    name=card["name"]
    part=series.parse(name+" - 01")
    show=book.setdefault(sid,dict(name=name,latest=0,season=part[2] if part else 1))
    show.update(bangumi=mid,official=name,archived=False,stop=False,unfollowed=False)
    if card.get("bgm"):
        show.update(bgm=card["bgm"],original=card.get("original",""))
        if animehub.number(card.get("total")) and int(card["total"])<=999 and not show.get("total"):
            show["total"]=int(card["total"])
        if not mid.isdigit():show.pop("bangumi",None)
    if card["poster"]:show["poster"]=card["poster"]
    if card["weekday"]:show["weekday"]=card["weekday"]
    if card.get("air"):show["air"]=card["air"]
    if card["aliases"] or card.get("original"):show["mikan_aliases"]=list(dict.fromkeys([*card["aliases"],card.get("original","")]))
    show["independent"]=True
    start=payload.get("startAt")
    if start is not None and (type(start)!=int or not 1<=start<=999):raise ValueError("起始集应为 1 至 999")
    show.setdefault("followSince",time.time())
    if start is not None:
        show.update(startAt=start,stock_start=start-1)
        show.pop("stock_new",None)
    elif "stock_start" not in show:show["stock_new"]=True
    if payload.get("manualFill") is True:show["suggestFill"]=True
    state["stock_requested"]=True
    state["sources"][fid]=dict(url=url,enabled=True,name=name,mid=mid,sid=sid,bgm=card.get("bgm",""))
    if card.get("bgm") and not mid.isdigit() and card.get("date"):
        state["sources"][fid]["map_date"]=card["date"]
    state["feed_queue"]=list(dict.fromkeys(state.get("feed_queue",[])+[fid]))
    save_state(state,context)
    return dict(id=fid,existing=False)


def extra_candidates(cfg,show,items,dates,sizes,log,deadline):
    templates=list(dict.fromkeys(s.strip() for s in cfg.get("extra_sites","").splitlines() if s.strip()))
    if not templates:return
    title=show.get("official") or show["name"]
    names={series.norm(s) for s in [title,show["name"],*show.get("mikan_aliases",[])]}
    for name in list(names):
        part=series.parse(name+" - 01")
        if part and part[2]==show["season"]:names.add(series.norm(part[1]))
    seen={key for _,links,_ in items for key in links}
    for index,template in enumerate(templates[:2],1):
        left=deadline-time.monotonic()
        if left<0.5:
            log(title,"附加站点检查时间不足")
            break
        try:
            parsed=address(template)
            if parsed.scheme!="https" or template.count("{keyword}")!=1 or "{keyword}" not in parsed.query:
                raise ValueError("无效模板")
            url=feed_url(template.replace("{keyword}",quote(title,safe="")))
            if personal(url):raise ValueError("不使用个人源")
            extra_dates,extra_sizes={},{}
            _,extra=search_entries(cfg,url,lambda:request(url,checked_proxy(cfg),timeout=min(3,left)),extra_dates,extra_sizes)
            for t,links,identity in extra:
                part=series.parse(clean(t))
                if not part or part[2]!=show["season"] or series.norm(part[1]) not in names:continue
                fresh={k:v for k,v in links.items() if k not in seen and v[0]=="磁力"}
                if not fresh:continue
                seen.update(fresh)
                items.append((t,fresh,identity))
                dates.setdefault(t,extra_dates.get(t,""))
                sizes.setdefault(t,extra_sizes.get(t,0))
        except follow.ERRORS+(OSError,):
            log(title,f"附加站点 {index} 无法读取，请核对搜索模板或网络")


def bind_series(items,source,book):
    # 独立订阅以选中的站内编号为准。异季、同名冲突、无法判断集数均不自动转存。
    sid,mid=source["sid"],source["mid"]
    main=book[sid]
    main["ambiguous"]=[]
    for item in items:
        title=clean(item[0])
        part=series.parse(title) or series.collection(title)
        if not part:continue
        key,name,season,ep=part[:4]
        # 只处理显式双编号，避免把分辨率、年份、版本号当成另一集。
        pair=re.search(r"(?i)(?:S\d{1,2}E|EP?|第|\[)(\d{1,3})(?:集|话|話|\])?\s*[(（\[]\s*(?:EP?|第|总第)?(\d{1,3})(?:集|话|話)?\s*[)）\]]",title)
        if pair and len(part)==4 and ep==int(pair[1]) and ep!=int(pair[2]) and 0<int(pair[2])<1000 and int(pair[2]) not in (480,720):
            ref=uid(title+str(sorted(item[1])))
            nums=[ep,int(pair[2])]
            chosen=main.get("numbers",{}).get(ref)
            if chosen not in nums:
                if len(main["ambiguous"])<40:
                    main["ambiguous"].append(dict(key=ref,title=title,episodes=nums))
                continue
            if chosen!=ep:
                title=title[:pair.start(1)]+str(chosen).zfill(2)+title[pair.end(1):]
                item=(title,*item[1:])
                check=series.parse(title)
                if not check or check[3]!=chosen or check[0]!=key:continue
                ep=chosen
        if season!=main["season"] and (season!=1 or re.search(r"(?i)S01E|第一季|第1季|season\s*1\b",title)):continue
        old=book.get(key)
        if old and (old.get("bangumi",mid)!=mid or old.get("alias",sid)!=sid or old.get("separate")):continue
        if key!=sid:
            if old and not old.get("alias") and any(old.get(f) for f in ("stop","owned","preferred","manual_match","manual_total")):continue
            other=book.setdefault(key,dict(name=name,season=season,latest=ep))
            other.update(alias=sid)
            if mid.isdigit():other["bangumi"]=mid
        yield item


def import_show(payload,state,params,context):
    fid,mid=payload.get("id"),str(payload.get("mid",""))
    if not re.fullmatch("[1-9][0-9]{0,9}",mid):
        raise ValueError("请使用蜜柑单番链接")
    if fid not in {uid(f) for f in combined(params,state) if personal(f)}:
        raise ValueError("请先添加并启用个人 RSS")
    shows=state.setdefault("series",{})
    with closing(catalog(context)) as db:
        old=db.execute("SELECT sid FROM tracks WHERE feed=? AND mid=?",(fid,mid)).fetchone()
        if old and old[0] in shows:
            return dict(existing=True,name=shows[old[0]]["name"])
        raw=request("https://mikanani.me/RSS/Bangumi?bangumiId="+mid,checked_proxy(params),timeout=7)
        items=list(entries(raw))
        name=channel(raw)
        if name in ("","我的订阅","Mikan Project") or not ET.fromstring(raw).findtext("{*}channel/{*}title","").startswith("Mikan Project - "):
            raise ValueError("未识别到蜜柑单番，请核对链接")
        p=series.parse(name+" - 01")
        sid=next((k for k,v in shows.items() if v.get("bangumi")==mid and not v.get("alias")),None)
        if not sid:
            sid=p[0] if p else uid("mikan:"+mid)
            sid=shows.get(sid,{}).get("alias",sid)
            if shows.get(sid,{}).get("bangumi",mid)!=mid:
                sid=uid("mikan:"+mid)
        x=shows.setdefault(sid,dict(name=name,latest=0,season=p[2] if p else 1))
        x.update(official=name,bangumi=mid)
        lane="import-"+mid
        row=dict(feed=fid,sid=sid,lane=lane,anchor=mid)
        if not fetch_series_lane(db,row,shows,params,raw):
            raise RuntimeError("单番资源解析失败，可重新导入")
        merge_mikan_titles(shows)
        save_state(state,context)
        return dict(existing=False,name=name,count=len(items))


def fetch_series_lane(db,row,shows,cfg,raw=None):
    fid,sid,lane,mid=(row[k] for k in ("feed","sid","lane","anchor"))
    x=shows[sid]
    try:
        dates,sizes={},{}
        url="https://mikanani.me/RSS/Bangumi?bangumiId="+mid
        if raw is None:
            raw=request(url,checked_proxy(cfg),timeout=6)
        found=[]
        for title,links in entries(raw,dates=dates,sizes=sizes):
            p=series.parse(clean(title))
            links={k:v for k,v in links.items() if v[0]=="磁力"}
            if not p or not links:
                continue
            other,name,season,ep=p
            if season!=x["season"] and (season!=1 or re.search(r"(?i)S01E|第一季|第1季",title)):
                continue
            item=shows.setdefault(other,dict(name=name,season=season,latest=ep))
            if item.get("bangumi",mid)!=mid or item.get("separate") or item.get("alias",sid)!=sid:
                continue
            item.update(bangumi=mid)
            group=follow.group(title)
            groups=x.setdefault("groups",[])
            if group and group not in groups and len(groups)<12:
                groups.append(group)
            if other!=sid and not any(item.get(k) for k in ("owned","manual_match","stop","preferred","manual_total")):
                item["alias"]=sid
            x["latest"]=max(x["latest"],ep)
            found.append((title,ep,links))
        with db:
            db.execute("UPDATE resources SET current=0 WHERE feed=? AND sid=? AND lane=?",(fid,sid,lane))
            if lane.startswith(("import-","account-")):
                db.execute("INSERT OR IGNORE INTO lanes(feed,sid,lane,anchor,active,label) VALUES(?,?,?,?,1,'单番追更')",
                           (fid,sid,lane,mid))
                db.execute("INSERT OR IGNORE INTO tracks VALUES(?,?,?,?,?,?)",(fid,sid,lane,mid,"",x["latest"]))
                db.execute("UPDATE tracks SET baseline=? WHERE feed=? AND sid=? AND lane=? AND baseline IS NULL",(x["latest"],fid,sid,lane))
            for title,ep,links in found:
                store_resource(db,fid,sid,lane,title,ep,links,dates,sizes)
            db.execute("UPDATE lanes SET checked=?,due=?,failed=0 WHERE feed=? AND sid=? AND lane=?",
                (time.time(),time.time()+interval(cfg)*3500,fid,sid,lane))
        return True
    except follow.ERRORS:
        with db:
            db.execute("UPDATE lanes SET failed=failed+1,checked=?,due=? WHERE feed=? AND sid=? AND lane=?",
                (time.time(),time.time()+900,fid,sid,lane))
        return False


def drive_client(params,context,file_delay=None):
    guard.check(context)
    # 仅在本轮首次写文件时读取整理配置。浏览目录和轮询下载不增加请求。
    def read_delay():
        return follow.organize_settings(media_get(params,2))[1]
    try:
        client=guard.Client(context,cloud(params),file_delay if file_delay is not None else read_delay)
        if not context.get("_heartbeat"):client.page_until=_batch_deadline.get()
        return client
    except Rejected as exc:
        raise guard.pause(context,"115",getattr(exc,"retry_after",None),code="429") from None


def cloud(params):
    try:
        from p115client import P115Client
    except ImportError:
        raise staging.StageError("容器缺少 115 组件，请检查 p115client") from None
    try:
        base,token=credentials(params)
        result=request(base+"/api/115/openapi-cookie",token=token,body={},timeout=4)
    except (Rejected,guard.Paused):raise
    except (ValueError,RuntimeError) as exc:
        if str(exc).startswith(("HTTP 401","HTTP 403")):
            raise staging.StageError("TTD 拒绝授权，请检查 OpenAPI 令牌和可信插件权限") from None
        for key,note in (("503","TTD 暂时无法提供 115 授权（503）"),("429","115 授权请求受限（429）"),
                         ("超时","获取 115 授权超时"),("时间不足","本批处理时间不足，等待恢复授权")):
            if key in str(exc):raise staging.StageError(note) from None
        raise staging.StageError("暂未取得 115 授权，请检查本体连接和 115 登录") from None
    if not isinstance(result,dict) or not isinstance(result.get("cookie"),str) or not result["cookie"].strip():
        raise staging.StageError("TTD 未返回 115 登录凭据，请重新登录并核对可信插件权限")
    try:
        return P115Client(result["cookie"])
    except Exception:
        raise staging.StageError("115 登录凭据无法加载，请在 TTD 重新登录 115") from None


def resume_stage_queue(context,state,params):
    # 旧版校验失败只留下排队任务，按原订阅和筛选范围找回，不能唤醒无关订阅。
    if not params.get("active",True) or not reconcile.jobs_path(context).exists():return False
    with closing(sqlite3.connect(reconcile.jobs_path(context))) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='jobs'").fetchone():return False
        scopes={r[0] for r in db.execute("SELECT DISTINCT scope FROM jobs WHERE status='queue' AND kind='磁力' AND id LIKE '%:115'")}
    if not scopes:
        # 目录已核验且队列已清空，旧账号错误不应继续阻止新任务。
        state.pop("stage_retry",None)
        return False
    cfg=dict(defaults(),**params)
    include,exclude=scope_filters(cfg)
    feeds=[uid(feed) for feed in combined(params,state) if scope_id(feed,include,exclude,"115",cfg["shares"]) in scopes]
    if not feeds:return False
    state["stage_retry"]=dict(round=state.get("autoRound",{}).get("start") if context.get("_heartbeat") else None,at=0,feeds=feeds,limits=state.get("stage_retry",{}).get("limits",{}))
    return True


def scope_filters(cfg):
    include = [[w.strip() for w in line.split("+") if w.strip()] for line in cfg["include"].casefold().splitlines()]
    include = [group for group in include if group]
    exclude = [w.strip() for w in re.split("[,，\n]", cfg["exclude"].casefold()) if w.strip()]
    return include,exclude


def scope_id(feed,include,exclude,disk,shares):
    return hashlib.sha256(json.dumps([feed,include,exclude,disk,sorted(shares)]).encode()).hexdigest()


def resolve_save_path(state,show=None):
    """115 存放路径优先级：本番覆盖 > 全局默认 > 旧版暂存移交目录 > 跟随 TTD。

    存放目录由用户手动选择，新设时默认不改名直送（rename=False）；
    用户把目录选成与整理增强监控目录相同即可联动改名入库，本插件不默认绑定。
    旧版暂存移交保持原有改名行为。返回 None 表示走 TTD 影视探索目录直转。
    """
    for scope,raw in (("show",(show or {}).get("save_path")),("global",state.get("save_path"))):
        if isinstance(raw,dict) and raw.get("id") and raw.get("path"):
            return dict(id=str(raw["id"]),path=raw["path"],parent=str(raw.get("parent") or "0"),
                        rename=raw.get("rename") is True,scope=scope)
    stage=state.get("stage",{})
    if stage.get("enabled") and isinstance(stage.get("target"),dict) and stage["target"].get("id"):
        target=stage["target"]
        return dict(id=str(target["id"]),path=target["path"],parent=str(target.get("parent") or "0"),
                    rename=stage.get("rename",True) is not False,scope="stage")
    return None


def stage_active(state):
    """115 中转直送是否启用：旧暂存开启、或设了全局/本番存放路径。"""
    if state.get("stage",{}).get("enabled") or state.get("save_path"):
        return True
    return any(isinstance(x,dict) and x.get("save_path") for x in state.get("series",{}).values())


def stage_settings(state,show=None):
    """组装单次 115 直送的暂存设置；无存放路径且旧暂存未开时返回 None。"""
    resolved=resolve_save_path(state,show)
    if not resolved:
        return None
    base=state.get("stage",{})
    return dict(stage=base.get("stage") or dict(id="auto",path="/番剧中转",parent="0"),
                target=dict(id=resolved["id"],path=resolved["path"],parent=resolved["parent"]),
                account=base.get("account"),enabled=True,rename=resolved["rename"])


def ensure_stage(client,state,settings,validated,save=None):
    """核对直送的暂存/目标目录；暂存目录未建时自动创建并持久化其编号。"""
    key=(settings["stage"]["id"],settings["target"]["id"])
    if key in validated:
        return settings
    if settings["stage"]["id"]=="auto":
        created=staging.setup(client,"auto",settings["target"]["id"])
        base=state.setdefault("stage",{})
        base.update(stage=created["stage"],account=created["account"])
        base.setdefault("enabled",False)
        settings=dict(settings,stage=created["stage"],account=created["account"])
    else:
        if not settings.get("account"):
            settings=dict(settings,account=staging.account(client))
            state.setdefault("stage",{})["account"]=settings["account"]
        def repair():
            # 目录被删后自动重建时，把新编号同步回持久设置，避免下轮重复重建。
            base=state.setdefault("stage",{})
            base["stage"]=settings["stage"]
            if base.get("target",{}).get("path")==settings["target"]["path"]:
                base["target"]=settings["target"]
            if save:
                save()
        staging.validate(client,settings,repair)
    validated.add((settings["stage"]["id"],settings["target"]["id"]))
    return settings


def cloud_action(action,payload,context,state,params):
    if action=="stage_off":
        state.pop("stage_error",None)
        state.pop("stage_retry",None)
        state.setdefault("stage",{})["enabled"]=False
        save_state(state,context)
        return dashboard(params,state,context)
    c=drive_client(params,context)
    try:
        if action=="folders":
            return staging.browse(c,str(payload.get("id") or "0"))
        if action=="save_path":
            scope=payload.get("scope") or "global"
            show=None
            if scope=="show":
                show=state.get("series",{}).get(payload.get("sid"))
                if not show or show.get("alias"):
                    raise ValueError("番剧已变化，请刷新后重试")
            elif scope!="global":
                raise ValueError("请选择存放路径范围")
            if payload.get("op")=="clear":
                (show if show is not None else state).pop("save_path",None)
            elif payload.get("op")=="set":
                # 只认网盘实际返回的目录，不信任前端传来的路径文字；手填 CID 同样走此核对。
                dest=staging.location(c,str(payload.get("id") or ""))
                stage_dir=state.get("stage",{}).get("stage",{})
                if stage_dir.get("path"):
                    staging.separate(stage_dir["path"],dest["path"])
                value=dict(dest,rename=payload.get("rename") is True,account=staging.account(c))
                if show is not None:
                    show["save_path"]=value
                else:
                    state["save_path"]=value
            else:
                raise ValueError("请选择存放路径操作")
            save_state(state,context)
            return dashboard(params,state,context)
        if action=="stage_verify":
            settings=state.get("stage",{})
            if not settings.get("stage"):
                raise ValueError("请先启用暂存")
            repaired=staging.validate(c,settings,lambda:save_state(state,context))
            # 目录检查和本地队列调度分别报告，后者失败不能推翻网盘核对结果。
            resume=False
            warning=""
            had_retry="stage_retry" in state
            try:
                resume=resume_stage_queue(context,state,params)
            except (sqlite3.Error,OSError,ValueError,RuntimeError,KeyError,TypeError):
                warning="排队任务未能重新调度，请稍后点「检查并转存」。"
            if state.pop("stage_error",None) or resume or (had_retry and "stage_retry" not in state):
                try:save_state(state,context)
                except OSError:
                    resume=False
                    warning="未能保存最新检查状态，请检查插件数据目录。"
            return dict(verified=True,resume=resume,queueWarning=warning,repaired=repaired,
                        stage={k:settings[k] for k in ("stage","target","enabled")})
        if action=="stage_default":
            v=media_get(params)("/api/media/providers")["transfer"]["targets"]["115"]
            return staging.default_target(c,v)
        if action=="stage_poll":
            staging.poll(c,context,time.monotonic()+7,preflight(params,state),force=True,
                         active=state.get("stage"),save=lambda:save_state(state,context))
            reconcile.sync_jobs(context)
            state.pop("poll_error",None)
            save_state(state,context)
        elif action=="stage_on":
            if payload.get("confirmed") is not True:
                raise ValueError("请先确认暂存目录未被监控")
            target=str(payload.get("target"))
            stage=str(payload.get("stage"))
            existing=state.get("stage",{})
            if stage=="auto" and existing.get("stage",{}).get("path") in ("/RSS追更暂存","/番剧中转") and staging.account(c)==existing.get("account"):
                stage=existing["stage"]["id"]
            state["stage"]=staging.setup(c,stage,target,rename=payload.get("rename",True) is not False)
            state.pop("stage_error",None)
            resume_stage_queue(context,state,params)
            save_state(state,context)
    except (staging.StageError,guard.Paused):raise
    except Exception as exc:
        if isinstance(exc,(RuntimeError,ValueError)) and str(exc).startswith(("已有同名","暂存与","请先确认","目录已","TTD 未","无法唯一","无法确认")):
            raise
        raise RuntimeError("无法核对 115 目录或任务，请检查网盘、目录及授权") from None
    return dashboard(params,state,context)


def interval(params):
    value=str(params.get("interval","6"))
    return int(value) if value in {"1","3","6","12","24"} else 6


def run(params,context):
    return measured(_run,context,params)


def hand_back(signal,state,params,context):
    # 只有常规自动转存允许交回原生调度，绝不把选集、指定范围或预览扩大为整季。
    plan=signal.get("plan") or {}
    if not signal.get("auto") or not plan.get("send") or any(
            plan.get(k) for k in ("season","episodes","stockOnly","forceSearch")):return False
    cfg=effective(params,context,state)
    if not cfg.get("active") or not connected(cfg):return False
    valid={uid(url) for url in combined(cfg,state)}
    done=set(signal.get("completed",[]))
    rest=[key for key in plan["ids"] if key in valid and key not in done]
    state["feed_queue"]=list(dict.fromkeys(state.get("feed_queue",[])+rest))
    if rest:
        state["last_work"]="recovered"
        window=state.get("autoRound")
        if window:
            window["remaining"]=list(dict.fromkeys(window["remaining"]+rest))
    save_state(state,context)
    return True


def cancel_background(context,request):
    state=load_state(context)
    if request["all"]:
        for name in ("manualQueue","repair","picks"):state.pop(name,None)
    for name in ("continue_queue","feed_queue","next_attempt"):state.pop(name,None)
    if request["all"] or not state.get("stage_retry",{}).get("limits"):
        state.pop("stage_retry",None)
        state.pop("stage_error",None)
    state["autoRound"]=dict(start=time.time(),remaining=[],dispatch=[])
    path=reconcile.jobs_path(context)
    if path.exists():
        with closing(sqlite3.connect(path,timeout=2)) as db,db:
            tables={x[0] for x in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "jobs" in tables:
                where="status='queue'"
                if not request["all"]:
                    where+=" AND id IN (SELECT id FROM automatic)" if "automatic" in tables else " AND 0"
                db.execute("UPDATE jobs SET status='absent',link='' WHERE "+where)
    save_state(state,context)
    return control.status(context,"clear_cancel",request["id"])


def _run(params,context):
    with control.exclusive(context):
        migrate_schedule(context)
        context=dict(context,_heartbeat=True)
        signal=control.status(context)
        if signal.get("cancel"):
            cancel_background(context,signal["cancel"])
            return dict(accepted=0,ui=[dict(type="text",text="后台计划已取消")])
        if signal["mode"]=="stopped":
            control.status(context,"resume")
            state=load_state(context)
            state.pop("manualQueue",None)
            state.pop("continue_queue",None)
            state.pop("feed_queue",None)
            state.pop("next_attempt",None)
            state.pop("stage_retry",None)
            state["autoRound"]=dict(start=time.time(),remaining=[],dispatch=[])
            state.update(last_interval=interval(params),last_tick=int((time.time()+28800)//(interval(params)*3600)))
            save_state(state,context)
            return dict(accepted=0,ui=[dict(type="text",text="本轮已停止")])
        if control.foreground(signal):
            return dict(accepted=0,ui=[dict(type="text",text="前台操作中，暂缓后台任务")])
        if signal["mode"]=="running" and signal.get("auto"):
            signal=control.status(context,"lost",signal.get("run"))
        if signal.get("interrupted") and signal.get("auto"):
            state=load_state(context)
            if hand_back(signal,state,params,context):
                signal=control.status(context,"reclaim",signal["run"])
            else:
                # 保留限定范围的计划供手动继续，仅维护已经提交的任务。
                cfg=effective(params,context,state)
                if connected(cfg) and not any(x["provider"]=="115" for x in guard.pauses(context)):
                    try:
                        task_check(dict(context,_maintenance=True),state,cfg)
                        save_state(state,context)
                    except guard.Paused:pass
                return dict(accepted=0,ui=[dict(type="text",text="原计划等待手动继续，已提交任务独立核对")])
        if signal["mode"]!="idle" or control.blocked(context):
            return dict(accepted=0,ui=[dict(type="text",text="已暂停或侧栏检查中")])
        return run_cycle(params,dict(context,_checksOff=signal.get("checksOff",False)))


def cadence(show,hours,now):
    """沿用 AniNest 的周播窗口。只有播出星期时不猜测放送时刻。"""
    base=hours*3600
    if show.get("ended") and series.progress(show,set())["complete"]:return max(base,43200)
    try:
        start=datetime.fromisoformat(show.get("air","")).replace(tzinfo=timezone(timedelta(hours=8))).timestamp()
    except (ValueError,TypeError,OverflowError,OSError):return base
    if start-now>86400:return max(base,21600)
    if start>now or not show.get("weekday") or show.get("ended"):return base
    since=(now-start)%604800
    if since<21600:return max(600,base//2)
    return base if since<129600 else max(base,10800)


def delay(count):
    return (300,600,1200,1800,3600)[min(4,max(0,count-1))]


def retry_source(source,now,hours):
    count=min(6,source.get("retry_count",0)+1)
    source.update(retry_count=count,retry_at=now+delay(count))


def resume_pending(params,context,fid):
    # 只处理当前筛选范围中明确未提交的 115 磁链，hold 和 done 永不重放。
    saved=load_state(context).get("stage_retry",{}).get("limits",{}).get(fid,{})
    params=dict(params,**saved)
    try:
        result=full_run(dict(params,_resume_stage=True,_budget=5 if context.get("_heartbeat") else 12,_batch_feed=fid,_batch_ids=[fid],
                             retry="",backfill=False),dict(context,_processed=[]))
    except (RuntimeError,ValueError):
        state=load_state(context)
        retry=state.get("stage_retry")
        if retry:
            retry["count"]=retry.get("count",0)+1
            retry["at"]=time.time()+delay(retry["count"])
            save_state(state,context)
        raise
    state=load_state(context)
    state["last_work"]="resume"
    state.pop("continue_queue",None)
    retry=state.get("stage_retry")
    if result.get("drivePaused") or result.get("waitSeconds"):
        save_state(state,context)
        return result
    if retry and not result.get("stageBlocked") and result.get("incomplete") and not state.get("inventory_cache",{}).get("pending"):
        retry["count"]=retry.get("count",0)+1
        retry["at"]=time.time()+delay(retry["count"])
    elif retry and not result.get("stageBlocked"):
        retry.pop("manual",None)
        retry.pop("count",None)
        if result.get("queued") or state.get("inventory_cache",{}).get("pending"):
            retry["feeds"]=[k for k in retry["feeds"] if k!=fid]+[fid]
            retry["at"]=time.time()+300
        else:
            retry.get("limits",{}).pop(fid,None)
            retry["feeds"]=[k for k in retry["feeds"] if k!=fid]
            if not retry["feeds"]:
                state.pop("stage_retry",None)
                state.pop("stage_error",None)
            if not saved and not params.get("_only"):
                complete_checks(state,[fid],time.time())
                state["feed_queue"]=[k for k in state.get("feed_queue",[]) if k!=fid]
    result["resumeIncomplete"]=bool(saved or result.get("queued"))
    save_state(state,context)
    return result


def complete_checks(state,ids,now):
    for fid in ids:
        info=state["checks"].setdefault(fid,{})
        source=state["sources"].get(fid,{})
        if info.get("error") or source.get("failed_sites"):continue
        info.update(completed=now)
        info.pop("retry_due",None)
        info.pop("failures",None)
        source.pop("retry_at",None)
        source.pop("retry_count",None)
        if source.get("mid"):source["polled"]=now


def retry_check(state,key):
    info=state["checks"].setdefault(key,{})
    info["failures"]=min(5,info.get("failures",0)+1)
    info["retry_due"]=time.time()+delay(info["failures"])


def check_due(completed,show,hours):
    when=completed+hours*3600
    if show.get("next_air"):
        with suppress(ValueError,TypeError):
            air=datetime.fromisoformat(show["next_air"][0]+"T00:00:00+08:00").timestamp()
            if completed<air:when=min(when,air)
    return when


def waiting_stock(context,state,now):
    # 每小时最多优先复核一批已整理的季，不触发 TTD 全库重扫。
    if now-state.get("handoff_stock_at",0)<3600:return []
    shows=state.get("series",{})
    matches=[]
    for task in reconcile.tasks(context,phase="已入库").values():
        if not task.get("events"):continue
        sid,ep=reconcile.position(task,shows)
        x=shows.get(sid)
        if not x or x.get("stop") or x.get("unfollowed"):continue
        if now-task["events"][-1][0]<3600 or (follow.verified(x) and ep in x.get("inventory",[])):continue
        matches.append(sid)
    return sorted(set(matches),key=lambda sid:(shows[sid].get("inventory_time",0),sid))[:5]


def cycle_window(state,feeds,hours,now):
    """心跳只接续本轮订阅，不把库存唤醒、站点重试当成新一轮。"""
    window=state.get("autoRound")
    if window and now<window["start"]:
        window.update(start=now,remaining=[],dispatch=[])
    if not window or now>=window["start"]+hours*3600:
        # 一小时间隔可能不足以遍历百个源。上轮未扫描的优先，重新做库存检查。
        carry=[f for f in (window or {}).get("remaining",[]) if f in feeds and f not in window.get("dispatch",[])]
        window=state["autoRound"]=dict(start=now,remaining=list(dict.fromkeys(carry+feeds)),dispatch=[])
    window["remaining"]=[k for k in window["remaining"] if k in feeds]
    return window


def permit_auto(db,window,kind,sid,limits):
    if db.execute("SELECT count(*) FROM round_jobs WHERE start=?",(window["start"],)).fetchone()[0]>=limits.get("total",10):return False
    if kind=="new":return True
    total,season=db.execute("SELECT count(*),count(CASE WHEN sid=? THEN 1 END) FROM round_jobs WHERE start=? AND kind=?",
                            (sid,window["start"],kind)).fetchone()
    if kind=="upgrade":return total<limits.get("upgrade",1)
    return total<limits.get("fill",5) and season<limits.get("season",2)


def refill_options(state,params,context):
    rows=[]
    for x in wall(state,params,context):
        if x["stopped"] or x.get("stockAlarm") or not x["verified"] or not x["feeds"]:continue
        missing=set(x["stockGaps"])
        if not missing:continue
        waiting=set(x["processing"]+x["downloaded"]+x["pending_check"]+x["organized"]+x["queuedEpisodes"]+x["sent"])-set(x.get("chaseOverdue",[]))
        gaps=sorted(set(x["gaps"])&missing-waiting)
        rows.append(dict(id=x["id"],name=x["name"],season=x["season"],feeds=x["feeds"],
                         missing=len(missing),waiting=len(waiting&missing),gaps=gaps,available=sorted(set(x["available"])&set(gaps)),
                         suggested=x.get("suggestFill",False)))
    return sorted(rows,key=lambda x:not x["suggested"])


def refill_plan(payload,state,params,context):
    op=payload["op"]
    if op=="cancel_refill":
        state.pop("manualQueue",None)
        save_state(state,context)
        return dict(cancelled=True)
    rows=refill_options(state,params,context)
    existing=state.get("manualQueue",[])
    if op=="refills":return dict(items=rows,pending=len(existing),note=state.get("refillNote",""))
    if existing:raise ValueError("已有手动计划，请先停止或等待完成")
    if not params.get("inventory",True) or not connected(params):raise ValueError("请先连接本体并启用库存核对")
    choices=payload.get("items")
    if not isinstance(choices,dict) or payload.get("confirmed") is not True:raise ValueError("请确认补番范围")
    lookup={x["id"]:x for x in rows}
    plan=[]
    for sid,nums in choices.items():
        x=lookup.get(sid)
        if not x or not isinstance(nums,list) or not nums or any(type(n)!=int or n not in x["gaps"] for n in nums):
            raise ValueError("库存或任务已变化，请刷新后重新选择")
        for n in sorted(set(nums)):
            plan.append(dict(sid=sid,ep=n,feeds=x["feeds"]))
    if not 1<=len(plan)<=500:raise ValueError("一次请选择 1 至 500 集")
    state.update(manualQueue=plan,refillNote="等待后台按选集处理")
    save_state(state,context)
    return dict(pending=len(plan))


def advance_refill(params,context,state):
    # 只取本次用户明确选择的一集。失去关联、失去库存或无法确认时保留提示。
    job=state["manualQueue"][0]
    sid,ep=job["sid"],job["ep"]
    show=state.get("series",{}).get(sid,{})
    cfg=effective(params,context,state)
    feeds=[uid(url) for url in combined(cfg,state) if uid(url) in job["feeds"]]
    result=dict(accepted=0)
    message="订阅、库存或连接已变化，请核对后重新选择"
    if feeds and show and not any(show.get(k) for k in ("stop","unfollowed","stockAlarm","alias")) and connected(cfg) and cfg.get("inventory",True):
        try:
            result=full_run(dict(params,active=True,_only=feeds[0],_season=sid,_episodes=[ep],_stock_only=True,
                                 _manualBatch=True,_budget=5,backfill=False,retry=""),context)
            message="已受理" if result.get("accepted") else result.get("reason") or "无匹配资源"
        except (RuntimeError,ValueError,OSError):
            message="本次未确认，请核对任务中心和运行记录"
    latest=load_state(context)
    queue=latest.get("manualQueue",[])
    if queue and queue[0]==job:
        pending=result.get("incomplete") and latest.get("inventory_cache",{}).get("pending")
        if not result.get("accepted") and (result.get("waitSeconds") or pending):
            job["due"]=time.time()+(result.get("waitSeconds") or 60)
            queue[0]=job
        elif feeds[1:] and not result.get("accepted") and not result.get("incomplete") and not result.get("stageBlocked") and "scanned" in result and not result.get("drivePaused"):
            queue[0]["feeds"]=feeds[1:]
        else:queue.pop(0)
        latest["last_work"]="manual"
        latest["refillNote"]=f'{show.get("name","已移除")} 第 {ep} 集 · {message}'
        save_state(latest,context)
    return dict(accepted=result.get("accepted",0),ui=[dict(type="text",text=message)])


def run_cycle(params,context):
    if params.get("_only") or params.get("diagnose"):
        return full_run(params,context)
    # 本体不区分定时心跳和手动运行。侧栏的立即检查始终绕过此门控。
    state=load_state(context)
    p=effective(params,context,state)
    def idle(text):
        return dict(accepted=0,ui=[dict(type="text",text=text)])
    hours=interval(p)
    now=time.time()
    tick=int((now+28800)//(hours*3600))
    fresh=state.get("last_interval",6)!=hours or state.get("last_tick")!=tick
    feeds=[uid(f) for f in combined(p,state)]
    # 轮转维护和订阅，每次唤醒仅执行一类网络任务。
    queue=[fid for fid in state.get("feed_queue",[]) if fid in feeds]
    native=context.get("_heartbeat")
    window=state.get("autoRound",{})
    pending_stage=state.get("stage_retry")
    paused={x["provider"] for x in guard.pauses(context)}
    paused115="115" in paused
    chosen=state.get("manualQueue")
    if native and chosen and not paused and chosen[0].get("due",0)<=now and (
            state.get("last_work")!="manual"):
        return advance_refill(params,context,state)
    targets=set(p.get("_targets") or [state.get("auto_disk") if p.get("_auto") else p.get("target")])
    targets=(targets|set(p.get("shares",[])))&DRIVES
    all_paused=p.get("active",True) and bool(targets) and targets<=paused
    blocked_feeds=set()
    if native and context.get("_checksOff",False):
        # 关闭自动检查时保留已受理的跟踪和单独确认的补番计划。
        feeds=[]
        queue=[]
    if native and not feeds:pending_stage=None
    if native and feeds:
        before=window.get("start")
        window=cycle_window(state,feeds,hours,now)
        if before!=window["start"]:
            state["feed_queue"]=window["remaining"][:]
            save_state(state,context)
        if pending_stage and pending_stage.get("round")!=window["start"] and not (
                pending_stage.get("manual") or pending_stage.get("limits") or pending_stage.get("round") is None):
            # 上轮自动派发失效，保留数据库队列，新轮按现有策略重新筛选。
            state.pop("stage_retry",None)
            pending_stage=None
            save_state(state,context)
        if pending_stage and (pending_stage.get("limits") or pending_stage.get("round") is None or state.get("legacyAutomation")):
            pending_stage=dict(pending_stage,manual=True)
    if pending_stage and p.get("active",True) and stage_active(state):
        blocked_feeds={k for k in pending_stage["feeds"] if k in feeds and not any(
            state.get("series",{}).get(state["sources"].get(k,{}).get("sid"),{}).get(f) for f in ("stop","unfollowed"))}
        if blocked_feeds and not paused115 and connected(p) and not pending_stage.get("manual") and pending_stage["at"]<=now and state.get("last_work")!="resume":
            fid=next(k for k in pending_stage["feeds"] if k in blocked_feeds)
            return resume_pending(params,context,fid)
        if native and pending_stage.get("manual"):blocked_feeds=set()
        queue=[k for k in queue if k not in blocked_feeds]
    retry=state.get("next_attempt",0)
    due=[]
    for fid in feeds:
        if fid in blocked_feeds:continue
        src=state["sources"].get(fid,{})
        tracked=state.get("series",{}).get(src.get("sid"),{})
        if src.get("mid") and (tracked.get("stop") or tracked.get("unfollowed")):
            if fid in queue:queue.remove(fid)
            continue
        checked=state["checks"].get(fid,{})
        if checked.get("retry_due"):
            if now>=checked["retry_due"]:due.append(fid)
            continue
        if checked.get("completed") and not src.get("retry_at"):
            when=check_due(checked["completed"],tracked,hours)
            if now>=when:due.append(fid)
            continue
        if not src.get("mid"):
            if fresh or (retry and retry<=now):due.append(fid)
            continue
        show=state["series"][src["sid"]]
        when=src.get("retry_at",src["polled"]+cadence(show,hours,now) if "polled" in src else 0)
        if show.get("next_air") and not src.get("retry_at"):
            with suppress(ValueError,TypeError):
                air=datetime.fromisoformat(show["next_air"][0]+"T00:00:00+08:00").timestamp()
                if src.get("polled",0)<air:when=min(when,air)
        if now>=when:due.append(fid)
    today="星期"+"一二三四五六日"[time.gmtime(now+28800).tm_wday]
    due.sort(key=lambda fid:state.get("series",{}).get(state["sources"].get(fid,{}).get("sid"),{}).get("weekday")!=today)
    queue=list(dict.fromkeys(queue+due))
    if native:
        queue=[k for k in window.get("remaining",[]) if k in feeds and k not in blocked_feeds and
               not any(state.get("series",{}).get(state["sources"].get(k,{}).get("sid"),{}).get(f) for f in ("stop","unfollowed"))]
    if native and feeds and p.get("active",True) and p.get("inventory",True) and not all_paused:
        # 缺集提前补查：未到期但已核实库存存在中间缺集的订阅不等间隔，提前纳入本轮。
        # 同一番剧同一缺口 30 分钟冷却，缺口变化可再触发；暂停/已收齐/库存未核实不触发。
        early=[]
        cooldown=state.setdefault("chase_cooldown",{})
        for fid in feeds:
            if len(early)>=3:
                break
            if fid in blocked_feeds:
                continue
            src=state["sources"].get(fid,{})
            sid=src.get("sid")
            show=state.get("series",{}).get(sid)
            if not src.get("mid") or not show or any(show.get(f) for f in ("stop","unfollowed","archived")):
                continue
            if not follow.verified(show) or not auto_fill(show,p):
                continue
            waiting=chase.landing(show.get("sent_at",{}),show.get("inventory",[]),now)["waiting"]
            verdict=chase.gap_eligibility(dict(show,verified=True,
                missing=sorted(internal_gaps(show,p) or follow.missing(show)),
                waiting_landing=waiting,finished=tracking_state(show)=="已收齐"),
                now,cooldown.get(sid))
            if verdict["eligible"]:
                early.append(fid)
                chase.mark_cooldown(cooldown,sid,verdict["gaps"],now)
        if early:
            queue=list(dict.fromkeys(early+queue))
            window["remaining"]=list(dict.fromkeys(early+window.get("remaining",[])))
    scan=not all_paused and (queue or (not native and ((fresh and not feeds) or state.get("continue_queue"))))
    maintenance=state.get("last_work")!="handoff" or not scan
    inventory=p.get("inventory",True) and connected(p) and state.get("series")
    priority=[]
    if inventory and now-state.get("handoff_probe_at",0)>=300 and not state.get("inventory_cache",{}).get("pending") and (Path(context["data_dir"])/"handoff.sqlite3").exists():
        priority=waiting_stock(context,state,now)
        if not priority:state["handoff_probe_at"]=now
    stock_due=priority or state.get("stock_requested") or now>=state.get("stock_due",0) or now>=state.get("comparison",{}).get("due",float("inf"))
    # 持续有订阅与移交时也给库存留出轮次，库存失败不能连续挤占其他工作。
    stock_turn=(state.get("last_work")!="inventory" or now-state.get("stock_checked",0)>=300) and (not scan or not feeds or
        (state.get("last_work")=="scan" and now-state.get("stock_checked",0)>=300))
    if inventory and stock_due and stock_turn:
        before={k:follow.missing(x) for k,x in state["series"].items()}
        for sid in priority:state["series"][sid].pop("stock_generation",None)
        if priority:state["handoff_stock_at"]=now
        state["stock"]=check_inventory(media_get(p,3),state,time.monotonic()+5,priority=priority)
        state["last_work"]="inventory"
        with closing(catalog(context)) as db:
            refs=linked_feeds(state,p,db)
        wake=set()
        for k,x in state["series"].items():
            if not x.get("stop") and any(auto_fill(x,p,n) or (n in official_aired(x) and n>x.get("stock_start",0)) for n in follow.missing(x)-before.get(k,set())):
                wake.update(refs.get(k,()))
        if wake and not native:state["feed_queue"]=list(dict.fromkeys(state.get("feed_queue",[])+[f for f in feeds if f in wake]))
        save_state(state,context)
        return idle(state["stock"])
    if maintenance and not paused115 and now>=state.get("poll_due",0) and (Path(context["data_dir"])/"handoff.sqlite3").exists():
        try:
            worked=task_check(context,state,p)
            if state.pop("poll_error",None):worked=True
            state.pop("poll_due",None)
            state.pop("poll_failures",None)
        except guard.Paused:
            worked=True
            state.pop("poll_error",None)
        except Exception as exc:
            worked=True
            state["poll_failures"]=min(5,state.get("poll_failures",0)+1)
            state["poll_due"]=time.time()+delay(state["poll_failures"])
            state["poll_error"]=str(exc) if isinstance(exc,staging.StageError) else "115 任务核对暂未完成"
        if worked:
            state["last_work"]="handoff"
            save_state(state,context)
            return idle(state.get("poll_error") or ("网盘请求已暂停，请在侧栏查看原因" if guard.pauses(context) else "已分批核对下载与移交"))
    if native and not scan and chosen and not paused and chosen[0].get("due",0)<=now:return advance_refill(params,context,state)
    if not scan and blocked_feeds and not paused115 and connected(p) and not pending_stage.get("manual") and pending_stage["at"]<=now:
        return resume_pending(params,context,next(k for k in pending_stage["feeds"] if k in blocked_feeds))
    if not scan and all_paused:return idle("网盘操作已暂停，未提交任务保留，请在侧栏查看原因")
    if not scan:return idle(f"暂无到期任务，基础间隔 {hours} 小时")
    if len(feeds)>100:raise ValueError("独立追番和备用订阅合计不能超过 100 个")
    if not queue and feeds:
        state.update(last_interval=hours,last_tick=tick)
        state.pop("continue_queue",None)
        save_state(state,context)
        return idle("本轮没有到期的订阅")
    current=queue.pop(0) if queue else ""
    state.update(last_interval=hours,last_tick=tick,last_work="scan",feed_queue=queue)
    if not retry or retry<=now or fresh:state.pop("next_attempt",None)
    state.pop("continue_queue",None)
    save_state(state,context)
    try:
        if control.blocked(context):return idle("已暂停")
        batch=[current]
        if not native and state["sources"].get(current,{}).get("mid"):
            for key in queue[:3]:
                if not state["sources"].get(key,{}).get("mid"):break
                batch.append(key)
        context=dict(context,_processed=[],_autoScan=bool(native))
        budget=5 if context.get("_heartbeat") else 12
        token=_batch_deadline.set(time.monotonic()+budget)
        try:
            result=full_run(dict(params,_budget=budget,_batch_feed=current,_batch_ids=batch,_dispatch_only=native and current in window.get("dispatch",[])),context)
        finally:
            _batch_deadline.reset(token)
        latest=load_state(context)
        for key in context["_processed"]:
            if key in queue:queue.remove(key)
            source=latest["sources"].get(key,{})
            if source.get("mid"):
                source["polled"]=now
                source.pop("retry_at",None)
                if latest["checks"].get(key,{}).get("error") or source.get("failed_sites"):
                    retry_source(source,now,hours)
                else:source.pop("retry_count",None)
            if latest["checks"].get(key,{}).get("error") or source.get("failed_sites"):
                retry_check(latest,key)
            elif not (result.get("drivePaused") or result.get("stageBlocked") or latest.get("continue_queue") or latest.get("inventory_cache",{}).get("pending")):
                complete_checks(latest,[key],time.time())
        if native:
            cycle=latest["autoRound"]
            if latest.pop("continue_queue",False) and not result.get("stageBlocked"):
                if current not in cycle["dispatch"]:cycle["dispatch"].append(current)
                queue.append(current)
            elif latest.get("inventory_cache",{}).get("pending"):
                queue.append(current)
            cycle["remaining"]=queue
        latest["feed_queue"]=queue
        save_state(latest,context)
        if not native and current and (latest.pop("continue_queue",False) or (p.get("inventory",True) and latest.get("inventory_cache",{}).get("pending"))):
            for key in context["_processed"] or [current]:
                if key not in queue:queue.append(key)
            latest["feed_queue"]=queue
            save_state(latest,context)
        return result
    except (RuntimeError,ValueError):
        failed=load_state(context)
        for key in context.get("_processed") or [current]:
            if key in queue:queue.remove(key)
            if failed["sources"].get(key,{}).get("mid"):
                retry_source(failed["sources"][key],time.time(),hours)
            retry_check(failed,key)
        if native:failed["autoRound"]["remaining"]=queue
        failed["feed_queue"]=queue
        save_state(failed,context)
        raise


def full_run(params, context):
    state = load_state(context)
    params = effective(params,context,state)
    if params.get("diagnose") is True:
        return connection_report(params, state)
    before = state["history"][0] if state["history"] else None
    try:
        if params.get("active") and not connected(params):
            if params.get("_only"):
                raise ValueError("请先在设置中填写 OpenAPI 令牌")
            params["active"]=False
        if params.get("_auto") and params.get("active") and combined(params,state):
            ready=[v["id"] for v in drives(media_get(params)("/api/media/providers")) if v["ready"]]
            if len(ready)!=1:
                raise ValueError("请在侧栏「保存位置」选择网盘，并核对影视探索目录")
            # 固定首次自动选择，后续网盘变化不能悄悄切换目标。
            pinned=state.setdefault("auto_disk",ready[0])
            if ready!=[pinned]:
                raise ValueError("可用网盘已改变，请到侧栏「保存位置」重新选择")
            params["target"]=pinned
        return execute(params, context, state)
    except (ValueError, RuntimeError) as exc:
        if not state["history"] or state["history"][0] is before:
            state["history"].insert(0, dict(time=stamp(), text="检查未完成", sent=[], errors=[str(exc)[:350]]))
            if params.get("active"):
                state["chase_log"]=chase.append_log(state.get("chase_log",[]),
                    [chase.make_record(time.time(),name="本轮检查",result="attention",note=str(exc)[:200])])
        raise
    finally:
        if state["checks"] or state["history"]:
            save_state(state, context)


def schedule(state,params):
    times,due=[],[]
    retry=state.get("stage_retry",{})
    for url in combined(params,state):
        fid=uid(url)
        source=state["sources"].get(fid,{})
        show=state.get("series",{}).get(source.get("sid"),{})
        if show.get("stop") or show.get("unfollowed"):continue
        info=state["checks"].get(fid,{})
        last=info.get("completed")
        if last:times.append(last)
        if fid in retry.get("feeds",[]):continue
        if info.get("retry_due"):due.append(info["retry_due"])
        elif source.get("retry_at"):due.append(source["retry_at"])
        elif last:due.append(check_due(last,show,interval(params)))
    if state.get("autoRound") and combined(params,state):due=[state["autoRound"]["start"]+interval(params)*3600]
    return dict(lastCheck=max(times,default=None),nextCheck=min(due,default=None),
                stageRetryManual=bool(retry.get("manual")),stageRetryAt=retry.get("at") if params.get("active",True) and connected(params) and not retry.get("manual") else None,
                stageFeeds=len(retry.get("feeds",[])),comparisonNote=state.get("comparison",{}).get("note",""))


def mark_skips(cards,items,state,params,context):
    """仅对库存刚核实、无待办的单番订阅省去侧栏请求。共享 RSS 仍需读取。"""
    if not params.get("inventory",True) or params.get("backfill") or params.get("retry"):return
    if state.get("stock_requested") or state.get("inventory_cache",{}).get("pending"):return
    queued=set()
    path=reconcile.jobs_path(context)
    if path.exists():
        with closing(sqlite3.connect(path,timeout=1)) as db:
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='jobs'").fetchone():
                queued={scope for scope, in db.execute("SELECT DISTINCT scope FROM jobs WHERE status IN ('queue','hold')")}
    by_id={x["id"]:x for x in items}
    for card in cards:
        key=card["id"]
        src=state["sources"].get(key,{})
        x=by_id.get(src.get("sid"))
        if not src.get("mid") or not x or x["tracking"] not in ("已追平","已收齐","未开播"):continue
        if (card["error"] or card.get("pending") or card["failedSites"] or x.get("repair") or x.get("retry_episodes")
                or x.get("issues") or x.get("processing") or x.get("pending_check") or x.get("downloaded")
                or state.get("picks",{}).get(x["id"]) or key in state.get("stage_retry",{}).get("feeds",[])):continue
        if params.get("metadata",True) and schedule_due(x) and not official_aired(x):continue
        if queued:
            cfg=dict(defaults(),**params)
            targets=card["rule"].get("targets") or cfg.get("_targets") or [state.get("auto_disk") if cfg.get("_auto") else cfg.get("target")]
            if any(t not in DRIVES for t in targets):continue
            if any(scope_id(src["url"],*scope_filters(cfg),t,cfg["shares"]) in queued for t in targets):continue
        sent=set(x["sent"])
        if any(allow_upgrade(x,params,ep,sent) for ep in x.get("inventory",[])):continue
        until=min(time.time()+55,(x.get("synced") or time.time())+STOCK_INTERVAL)
        if official_aired(x):until=min(until,x["comparison_at"]+STOCK_INTERVAL)
        if x.get("next_air") and future_episode(x,x["next_air"][1]):
            with suppress(ValueError,TypeError):
                until=min(until,datetime.fromisoformat(x["next_air"][0]+"T00:00:00+08:00").timestamp())
        card.update(skip=x["tracking"],skipUntil=until)
        card["preview"]=None


def dashboard(params, state, context, page=0, query="", mode=None, chase_filter="all"):
    if mode is None:mode=state.get("view",{}).get("mode","all")
    sources = dict(state["sources"])
    for url in manual(params):
        sources[uid(url)] = dict(url=url, enabled=True, manual=True)
    cards = []
    for key, source in sources.items():
        c = state["checks"].get(key, {})
        cards.append(dict(id=key,resumeQueue=key in state.get("stage_retry",{}).get("feeds",[]), retryAt=c.get("retry_due") or (source.get("retry_at") if source.get("retry_count") else None), failedSites=source.get("failed_sites",[]), direct=bool(source.get("mid")), personal=personal(source["url"]), name="蜜柑 · 我的订阅" if personal(source["url"]) else c.get("name") or source.get("name") or "等待检查",
                          rssOff=not source.get("mid") and not params.get("rss_enabled",True),waitingSite=not ready_source(state,source,params),enabled=source["enabled"], manual=source.get("manual", False),
                          rule=state.get("rules",{}).get(key,{}), checked=c.get("checked",""), preview=c.get("preview") if 0<=time.time()-c.get("preview",{}).get("at",0)<900 else None, count=c.get("count",0), matched=c.get("matched",0),
                          stats={k:v for k,v in c.get("stats",{}).items() if k!="ids"}, recent=c.get("recent",[])[:3 if len(sources)>30 else 10], error=c.get("error",""), new=c.get("new",0)))
    history = []
    for entry in state["history"][:20]:
        history.append(dict(time=entry["time"], text=entry["text"], sent=entry["sent"][:5], errors=entry["errors"], reasons=sorted(entry.get("reasons",{}).items(),key=lambda v:-v[1])[:3], count=len(entry.get("details",[]))))
    with closing(catalog(context)) as db:
        for card in cards:
            if card["enabled"] and not card["error"]:
                card["pending"]=sum(1 for _ in due_lanes(db,card["id"],state.get("series",{})))
                if card["personal"]:card["pending"]+=sum(1 for _ in pending_mikan_titles(state,card["id"]))
                card["failedHistory"]=db.execute("SELECT count(*) FROM lanes WHERE feed=? AND active AND failed>0",(card["id"],)).fetchone()[0]
    ledger=reconcile.tasks(context)
    items=wall(state,params,context,ledger)
    mark_skips(cards,items,state,params,context)
    totalShows=len(items)
    wall_items=items
    alerts=[]
    seen=set(state.get("seen_alerts",[]))
    for x in items:
        x.pop("numbers",None)
        if x.get("ambiguous"):x["ambiguous"]=x["ambiguous"][:8]
        times=x.pop("missing_since",{})
        if x.get("stopped") or not x["feeds"] or not x["verified"] or x.get("rangeHold"):continue
        for ep in x["gaps"]:
            key=uid(x["id"]+":"+str(ep))
            if key not in seen and time.time()-times.get(str(ep),time.time())>=86400:
                alerts.append(dict(key=key,name=x["name"],ep=ep))
    recent_ids=set()
    linked_by_feed={}
    for x in items:
        for fid in x["feeds"]:linked_by_feed.setdefault(fid,[]).append(x)
    for card in cards:
        linked=linked_by_feed.get(card["id"],[])
        card["shows"]=len(linked)
        stats=state["checks"].get(card["id"],{}).get("stats")
        if stats:
            book=state.get("series",{})
            current={book.get(k,{}).get("alias",k) for k in stats["ids"]}
            if card["enabled"]:recent_ids.update(current)
            older=[x for x in linked if x["id"] not in current]
            card["stats"].update(history=len(older),previous=[x["name"] for x in older[:3]])
    retained=None
    if recent_ids and all(c["stats"] and not c["error"] for c in cards if c["enabled"]):
        retained=sum(x["id"] not in recent_ids and not x.get("archived") for x in items)
    today=state.get("today",{}) if state.get("update_day")==time.strftime("%Y-%m-%d",time.gmtime(time.time()+28800)) else {}
    for x in items:x["updates"]=today.get(x["id"],[])
    todayCount=sum(len(x["updates"]) for x in items)
    known_counts=[x.get("summaryMissing",len(x.get("stockGaps",[]))) for x in items
                  if "summaryMissing" in x or (x["verified"] and x.get("stock_reason")!="缺号字段待核实")]
    stockReport=dict(known=len(known_counts),verified=sum(bool(x["verified"]) for x in items),complete=sum(bool(x["verified"] and x["complete"]) for x in items),
                     gaps=sum(known_counts),unknown=sum(not x["verified"] for x in items))
    tracking=[x for x in items if not x["stopped"] and not x.get("archived")]
    counts=dict(stockAlarms=sum(bool(x.get("stockAlarm")) for x in items),needed=sum(len(x["gaps"]) for x in tracking),uncertain=sum(x["stockRequired"] and not x["verified"] for x in tracking),all=sum(not x.get("archived") for x in items),live=sum(not x["stopped"] and not x.get("ended") for x in items),
                gaps=sum(bool(x["available"]) and not x["stopped"] for x in items),
                paused=sum(bool(x["stopped"] or x.get("ended")) for x in items),
                issues=sum(bool(x.get("issues") or x.get("pending_check") or x.get("stale") or x.get("rangeHold") or x.get("ambiguous")) for x in items))
    counts.update(today=sum(bool(x["updates"]) for x in items),ended=sum(bool(x.get("ended")) for x in items),missing=sum(not x.get("poster") for x in items),
                  archived=sum(bool(x.get("archived")) for x in items))
    view=state.get("view",{})
    order=view.get("sort","default")
    if mode=="archived":
        items=[x for x in items if x.get("archived")]
    elif mode=="all" and not query:
        items=[x for x in items if not x.get("archived")]
    elif mode=="today":
        items=[x for x in items if x["updates"]]
    elif mode=="ended":
        items=[x for x in items if x.get("ended")]
    elif mode=="missing":
        items=[x for x in items if not x.get("poster")]
    if order=="name":items.sort(key=lambda x:x["name"].casefold())
    if order=="gaps":items.sort(key=lambda x:-len(x["gaps"]))
    if order=="air":items.sort(key=lambda x:(x.get("next_air") or ["9999"])[0])
    if order=="issues":items.sort(key=lambda x:not (x["issues"] or x["pending_check"] or x["stale"] or x["rangeHold"] or x.get("ambiguous")))
    if order=="added":items.reverse()
    if order=="recent":items.sort(key=lambda x:-x.get("last_resource",0))
    if mode=="issues":
        items=[x for x in items if x.get("issues") or x.get("pending_check") or x.get("stale") or x.get("rangeHold") or x.get("ambiguous")]
    if query:
        items=[x for x in items if query.casefold() in (" ".join([x["name"],x.get("preferred",""),*x.get("groups",[]),*x.get("mikan_aliases",[])])).casefold()]
    if mode=="live":
        items=[x for x in items if not x["stopped"] and not x.get("ended")]
    if mode=="paused":
        items=[x for x in items if x["stopped"] or x.get("ended")]
    if mode=="gaps":
        items=[x for x in items if x["available"] and not x["stopped"]]
    page=min(max(0,page),max(0,(len(items)-1)//24))
    stage=state.get("stage",{})
    legacy=any((Path(context["data_dir"])/name).exists() for name in ("binding.enc","binding-login.enc","account.enc"))
    result=dict(manualPending=len(state.get("manualQueue",[])),refillNote=state.get("refillNote",""),drivePauses=guard.pauses(context),siteCount=sum(bool(v["enabled"]) for v in hub_sites(state).values()),siteTotal=len(hub_sites(state)),
                siteHosts=list(hub_sites(state)),trackingCount=counts["live"],orphanCount=sum(x.get("orphan",False) for x in wall_items),alerts=alerts[:100],lastWork=state.get("last_work",""),remaining=len(state.get("feed_queue",[])),stockSynced=state.get("inventory_cache",{}).get("synced"),stockServer=state.get("inventory_cache",{}).get("server_name"),stockDue=state.get("stock_due"),**schedule(state,params),stockPending=bool(state.get("inventory_cache",{}).get("pending")),template=state.get('template'),todayCount=todayCount,inventoryEnabled=params.get("inventory",True),stockReport=stockReport,view=view,undo=bool(state.get("undo")),limits=state.get("limits",{}),reviewPolicy=bool(params.get("_review")),policy=params.get("_policy","host"),legacyLogin=legacy,network=network_summary(context),control=control.status(context),interval=interval(params),counts=counts,stageError=state.get("stage_error",""),stage={k:stage[k] for k in ("enabled","stage","target","rename") if k in stage},
                tasks=reconcile.overview(ledger,state.get("series",{})),pollError=state.get("poll_error",""),cards=cards,fillGaps=params.get("fill_gaps",False) and params.get("inventory",True) and params.get("_policy") not in ("new","view"),autoFill=params.get("auto_fill",False),stock=state.get("stock",""),route=state.get("route",""),strategy=state.get("strategy",[]),
                retained=retained,totalShows=totalShows,query=query,mode=mode,unknownCount=len(unknown_items(state,params)), wizard=params.get("_wizard",False), page=page,wallCount=len(items),wallIds=[x["id"] for x in items] if len(items)<=500 else [],wall=items[page*24:page*24+24], active=params.get("active",True), connected=connected(params),
                targets=params.get("_targets") or ([params["target"]] if params.get("target") in DRIVES else []),
                autoDisk=params.get("_auto",False), pinned=state.get("auto_disk",""), metadata=params.get("metadata",True),
                target=params.get("target","none"), shares=params.get("shares",[]),
                history=history,savePath=resolve_save_path(state),
                chase=chase.timeline(state.get("chase_log",[]),chase_filter),
                chaseCounts=chase.counts(state.get("chase_log",[])),chaseFilter=chase_filter)
    # 优先保留卡片和库存核对信息。长标题和旧记录可从单独的详情操作读取。
    if len(json.dumps(result).encode())>930000:
        result["chase"]=result["chase"][:2]
        for card in cards:
            card["recent"]=[]
            if card.get("preview"):
                card["preview"]=dict(card["preview"],titles=card["preview"]["titles"][:1],keys=card["preview"]["keys"][:12])
        for item in result["wall"]:
            item["aliases"]=item["aliases"][:5]
            item["attached"]=item["attached"][:3]
            if item.get("ambiguous"):item["ambiguous"]=item["ambiguous"][:2]
    return result


def media_name(show):
    name=show.get("tmdb_title") or show.get("official") or show["name"]
    year=str(show.get("year",""))
    if show.get("tmdb_title") and re.fullmatch(r"(19|20)\d{2}",year) and year not in name:
        name+=f" ({year})"
    return name


def preflight(params,state):
    def verify(task):
        item=state.get("series",{}).get(task.get("sid"),{})
        videos=[n for n in task["names"].values() if Path(n).suffix.lower() in staging.VIDEO]
        if not item and not params.get("preflight"):return
        if not item or len(videos)!=1:raise ValueError("片名或文件不明确，保留暂存文件")
        season=task.get("target_season",task["season"])
        ep=task.get("target_ep",task["ep"])
        if season!=item.get("target_season",item["season"]) or ep!=task["ep"]+item.get("offset",0):
            raise ValueError("季集映射已变化，保留暂存文件")
        if not params.get("preflight"):return
        stem=Path(videos[0]).stem
        expected=staging.safe(media_name(item))
        if not expected or not re.fullmatch(re.escape(expected)+r"(?: - | )S%02dE%02d(?: .*)?"%(season,ep),stem) or len(re.findall(r"(?i)S\d+E\d+",stem))!=1:
            raise ValueError("本地片名或季集冲突，保留暂存文件")
    return verify


def task_check(context,state,params,force=False,advance=True):
    ledger=reconcile.tasks(context)
    now=time.time()
    pending=[t for t in ledger.values() if not t.get("paused") and t["phase"] not in reconcile.TERMINAL|reconcile.ARCHIVE and (force or t.get("retry_after",0)<=now)]
    due=any(not t.get("paused") and t["phase"] in reconcile.ARCHIVE and (force or t.get("next_check",0)<=now) for t in ledger.values())
    reconcile.sync_jobs(context,ledger)
    if advance and pending and not due and all(t["phase"] in staging.DOWNLOAD and not (t.get("confirmedHash")==t.get("hash") and 0<=now-t.get("confirmedAt",0)<1800) for t in pending):
        next_poll=guard.poll_due(context)
        if next_poll:
            if force:raise guard.Paused("115 下载列表",next_poll,spacing=True)
            return False
    if not due and not (pending and advance):
        return False
    native=context.get("_heartbeat") and not force
    deadline=time.monotonic()+(5 if native else 7 if force else 6)
    c=drive_client(params,context)
    if native:c.work_until=deadline
    # 两类任务同时积压时轮换优先级，避免慢下载一直占满核对时间。
    first=due and advance and pending and not force and state.get("check_first",False)
    if due and pending and advance and not force:state["check_first"]=not first
    if first:
        reconcile.check(c,context,media_get(params,3),time.monotonic()+3)
    if advance and pending and time.monotonic()<deadline:
        staging.poll(c,context,deadline,preflight(params,state),force=force,
                     active=state.get("stage"),save=lambda:save_state(state,context))
        reconcile.sync_jobs(context)
    if due and not first and time.monotonic()<deadline:
        reconcile.check(c,context,media_get(params,3),deadline,force)
    return True


def safe_action(action,payload,context,state,params):
    try:
        if action=="account_off":
            for name in ("binding.enc","binding-login.enc","account.enc"):
                (Path(context["data_dir"])/name).unlink(missing_ok=True)
            return dashboard(params,state,context)
        if action=="task_list":
            return reconcile.page(context,state,max(0,int(payload.get("offset",0))),payload.get("issues") is True,payload.get("category"),payload.get("sid"),payload.get("episodes"),str(payload.get("query",""))[:100],payload.get("group") is True,drive=payload.get("drive",""),compact=payload.get("compact") is True,limit=payload["limit"] if payload.get("limit") in (10,20,50) else 30,origin=str(payload.get("origin","")),wait=int(payload.get("wait") or 0))
        if action=="task_change" and payload.get("op")=="delete":
            hidden=state.get("hidden_jobs",[])
            result=reconcile.delete_records(context,state,payload)
            if "deleted" not in result:return result
            if hidden!=state.get("hidden_jobs",[]):save_state(state,context)
            if payload.get("intermediate"):return result
            # 事务已提交。刷新失败也必须返回删除回执，不能重发写请求。
            try:
                ledger=reconcile.tasks(context)
                result["tasks"]=reconcile.overview(ledger,state.get("series",{}))
                view=payload.get("view")
                if isinstance(view,dict):
                    result["page"]=reconcile.page(context,state,max(0,int(view.get("offset",0))),
                        view.get("issues") is True,view.get("category"),view.get("sid"),view.get("episodes"),
                        str(view.get("query",""))[:100],view.get("group") is True,drive=view.get("drive",""),limit=view["limit"] if view.get("limit") in (20,50) else 10,known=ledger,origin=str(view.get("origin","")),wait=int(view.get("wait") or 0))
            except (ValueError,TypeError,KeyError,sqlite3.Error,OSError):
                result["refreshRequired"]=True
            return result
        if action=="task_change":
            wake=set()
            skipped=reconcile.manage(context,state,payload.get("ids"),payload.get("op"),payload.get("confirmed"),payload.get("partial") is True,wake)
            if wake:
                with closing(catalog(context)) as db:
                    refs=linked_feeds(state,params,db)
                wanted={f for sid in wake if not state["series"][sid].get("stop") for f in refs.get(sid,())}
                due=[uid(url) for url in combined(params,state) if uid(url) in wanted]
                state["feed_queue"]=list(dict.fromkeys(due+state.get("feed_queue",[])))
            save_state(state,context)
            return dict({} if payload.get("brief") else dashboard(params,state,context),skippedJobs=skipped or {})
        elif action=="task_check" and "ids" in payload:
            ids=payload["ids"]
            if not isinstance(ids,list) or not 1<=len(ids)<=500 or not all(isinstance(k,str) for k in ids):
                raise ValueError("请选择 1 至 500 项")
            known=reconcile.tasks(context,ids)
            targets={k for k in ids if known.get(k,{}).get("phase") in reconcile.ARCHIVE}
            downloads={k for k in ids if known.get(k,{}).get("phase") in staging.DOWNLOAD}
            checked=[]
            deadline=time.monotonic()+8
            if targets or downloads:client=drive_client(params,context)
            if targets:
                reconcile.check(client,context,media_get(params,3),deadline,True,targets,checked)
            if downloads:
                staging.poll(client,context,deadline,force=True,inspect_ids=downloads,checked_ids=checked)
                targets.update(downloads)
            return dict({} if payload.get("brief") else dashboard(params,state,context),checked=len(checked),checkedIds=checked,skippedIds=sorted(set(ids)-targets))
        elif action=="task_check":
            task_check(context,state,params,True,payload.get("advance") is True)
            state.pop("poll_error",None)
            save_state(state,context)
        else:
            return cloud_action(action,payload,context,state,params)
        return dashboard(params,state,context)
    except guard.Paused as exc:
        return dict(problem=str(exc)+(f"，请在 {exc.wait} 秒后重试" if exc.wait else "，请处理后恢复"),
                    drivePauses=guard.pauses(context))
    except ImportError:
        return dict(problem="容器缺少依赖，请检查 p115client")
    except OSError:
        return dict(problem="连接或数据目录读写失败，请核对网络和持久卷")
    except (ValueError,RuntimeError) as exc:
        tb=exc.__traceback__
        while tb.tb_next:
            tb=tb.tb_next
        if tb.tb_frame.f_code.co_filename in (__file__,staging.__file__,reconcile.__file__) and not str(exc).isascii():
            return dict(problem=str(exc)[:150])
        return dict(problem="操作未完成，请核对账号、网络及目录")
    except Exception:
        return dict(problem="返回格式异常，已保留已有记录")


def handle_page_action(action, payload, context):
    budget=_batch_deadline.set(time.monotonic()+12)
    try:
        if payload.get("_foreground") is True:
            control.status(context,"foreground")
        return measured(_handle,context,action,payload)
    finally:_batch_deadline.reset(budget)


def _handle(action,payload,context):
    if action=="control":
        op=payload.get("op")
        if op=="checks":
            if type(payload.get("enabled")) is not bool:raise ValueError("请选择检查状态")
            return control.status(context,"checks",payload["enabled"])
        if op=="suspend":
            hours=payload.get("hours")
            if hours not in (0,1,6,24,-1):raise ValueError("请选择暂停时间")
            return control.status(context,op,time.time()+hours*3600 if hours>=0 else 253402300799)
        if op=="cancel":
            if type(payload.get("all",False)) is not bool:raise ValueError("请确认取消范围")
            if payload.get("all") and payload.get("confirmed") is not True:raise ValueError("请确认取消全部计划")
            signal=control.status(context,op,bool(payload.get("all")))
            try:
                with control.exclusive(context):
                    migrate_schedule(context)
                    return cancel_background(context,signal["cancel"])
            except RuntimeError:
                return signal
        if op=="drive_resume":
            if payload.get("provider") not in DRIVES or payload.get("confirmed") is not True:
                raise ValueError("请先在网盘完成安全验证")
            with control.exclusive(context):
                guard.confirm(context,payload["provider"])
                return dict(drivePauses=guard.pauses(context))
        if op not in ("start","finish","pause","resume","stop","on","off","status"):
            raise ValueError("无效操作")
        plan=None
        if op=="start":
            if not isinstance(payload.get("ids"),list) or not isinstance(payload.get("episodes",[]),list):
                raise ValueError("请选择订阅")
            plan=dict(ids=[k for k in payload.get("ids",[])[:100] if isinstance(k,str) and re.fullmatch("[a-f0-9]{24}",k)],
                      forceSearch=payload.get("forceSearch") is True,season=str(payload.get("season") or "")[:64],send=payload.get("send") is True,stockOnly=payload.get("stockOnly") is True,
                      episodes=[n for n in payload.get("episodes",[])[:999] if type(n)==int and 0<n<=999])
        if op in ("finish","resume","stop","pause"):plan=payload.get("run")
        if op=="finish" and plan:
            with control.exclusive(context):
                before=control.status(context)
                if payload.get("detached") is True and before.get("run")==plan and before["mode"]=="running":
                    hand_back(before,load_state(context),context["params"],context)
                final=control.status(context,op,plan)
                job=before.get("plan") or {}
                completed=set(before.get("completed",[]))
                reused=payload.get("reused",[])
                if before["mode"]=="running" and (completed or reused) and (not job.get("season") or job.get("forceSearch")):
                    state=load_state(context)
                    if isinstance(reused,list) and reused and not job.get("forceSearch") and 0<=time.time()-state.get("stock_checked",0)<60:
                        allowed=set(job.get("ids",[]))
                        view=dashboard(effective(context["params"],context,state),state,context)
                        completed.update(c["id"] for c in view["cards"] if c.get("skip") and c["id"] in allowed
                                         and c["id"] in reused and c.get("skipUntil",0)>time.time())
                    complete_checks(state,completed,time.time())
                    state["feed_queue"]=[f for f in state.get("feed_queue",[]) if f not in completed]
                    if job.get("send") and state.get("autoRound"):
                        cycle=state["autoRound"]
                        cycle["remaining"]=[f for f in cycle["remaining"] if f not in completed]
                    save_state(state,context)
                    final.update(schedule(state,effective(context["params"],context,state)))
                return final
        return control.status(context,None if op=="status" else op,plan)
    if action=="sites" and payload.get("op")=="list":return page_action(action,payload,context)
    if action in ("status","browse","show_info","calendar","libraries","task_list","probe","preview","log","wall_page","chase_log") or (action=="workspace" and payload.get("op") in ("show","preview","export")):
        return page_action(action,payload,context)
    with control.exclusive(context):
        migrate_schedule(context)
        if action in ("scan","discover","submit_scan","stage_poll") or (action=="task_check" and payload.get("advance")):
            if control.blocked(context):return dict(problem="任务已暂停或停止")
            if action=="stage_poll" or action=="task_check":control.status(context,"touch")
        if action not in ("scan","discover","submit_scan","verify_stock"):
            return page_action(action,payload,context)
        signal=control.status(context)
        if payload.get("run") and (signal.get("run")!=payload["run"] or signal["mode"]!="running"):
            return dict(problem="任务已经暂停、结束或被替换，请刷新进度")
        if not payload.get("run") or signal["mode"]!="running" or (action=="verify_stock" and not payload.get("reuse")):
            return page_action(action,payload,context)
        run=signal.get("run")
        current=control.status(context,"begin",dict(run=run,phase=action,id=payload.get("id")))
        if current.get("run")!=run or current["mode"]!="running":
            return dict(problem="任务已经暂停或切换")
        context.pop("_source_error",None)
        context.pop("_partial_sites",None)
        try:
            result=page_action(action,payload,context)
        except (RuntimeError,ValueError):
            if action in ("submit_scan","scan") and payload.get("id") in (signal.get("plan") or {}).get("ids",[]):
                state=load_state(context)
                if context.get("_source_error") and state["checks"].get(payload["id"],{}).get("error"):
                    retry_check(state,payload["id"])
                    save_state(state,context)
                    if action=="submit_scan":
                        return dict(accepted=0,queued=0,sourceFailed=True,reason=context.pop("_source_error"))
            raise
        accepted=result.get("accepted",0)
        queued=result.get("queued",0)
        done=action!="verify_stock" and not (accepted and queued) and not any(
            result.get(k) for k in ("problem","stageBlocked","batchError","drivePaused","waitSeconds"))
        omitted=[]
        if action=="verify_stock" and not result.get("stockPending") and not any((signal.get("plan") or {}).get(k) for k in ("forceSearch","season")):
            omitted=[c["id"] for c in result.get("cards",[]) if c.get("skip") and c.get("skipUntil",float("inf"))>time.time()]
        postponed=result.get("drivePaused") or result.get("waitSeconds",0)>5
        if action=="submit_scan" and (result.get("stageBlocked") or postponed) and not signal["plan"].get("season"):
            state=load_state(context)
            ids=signal["plan"]["ids"]
            if payload["id"] in ids and effective(context["params"],context,state).get("active",True) and not control.blocked(context):
                offset=0 if postponed and queued and not payload.get("resumeQueue") else 1
                rest=ids[ids.index(payload["id"])+offset:]
                state["feed_queue"]=list(dict.fromkeys(state.get("feed_queue",[])+rest))
                save_state(state,context)
        success=payload.get("id") if done and action in ("submit_scan","scan") and not (result.get("incomplete") or result.get("resumeIncomplete")) else None
        if success and context.get("_partial_sites"):
            state=load_state(context)
            if state["sources"].get(success,{}).get("failed_sites"):
                retry_check(state,success)
                save_state(state,context)
                success=None
        control.status(context,"receipt",dict(run=run,accepted=accepted,queued=queued,done=done,omitted=omitted,success=success))
        return result


def linked_feeds(state,params,db):
    """暂停的来源仍拥有其记录。旧表单已清空的地址不参与保护。"""
    book=state.get("series",{})
    configured=set(state["sources"])|{uid(url) for url in manual(params)}
    refs={}
    def add(sid,fid):
        if sid in book and fid in configured:
            refs.setdefault(book[sid].get("alias",sid),set()).add(fid)
    for fid in configured:
        add(state["sources"].get(fid,{}).get("sid"),fid)
        info=state["checks"].get(fid,{})
        for field in ("episodes","packs"):
            for sid in info.get(field,{}):add(sid,fid)
        for sid in info.get("stats",{}).get("ids",[]):add(sid,fid)
        for digest in info.get("unknown",{}):add(state.get("assignments",{}).get(digest),fid)
    for sid,fid in db.execute("SELECT sid,feed FROM resources UNION SELECT sid,feed FROM lanes UNION SELECT sid,feed FROM tracks"):
        add(sid,fid)
    return refs


def drop_feed(state,db,fid):
    for table in ("resources","lanes","tracks"):
        db.execute("DELETE FROM "+table+" WHERE feed=?",(fid,))
    for field in ("sources","checks","rules","excluded"):
        state.get(field,{}).pop(fid,None)
    state["feed_queue"]=[k for k in state.get("feed_queue",[]) if k!=fid]
    state["rssOrder"]=[k for k in state.get("rssOrder",[]) if k!=fid]


def delete_shows(payload,state,params,context):
    book=state.get("series",{})
    mode=payload.get("kind","selected")
    fid=payload.get("feed","")
    with closing(catalog(context)) as db,db:
        refs=linked_feeds(state,params,db)
        roots={k for k,v in book.items() if not v.get("alias")}
        if mode=="orphans":
            chosen=roots-set(refs)
        elif mode=="source":
            if fid not in state["sources"] or state["sources"][fid]["url"] in manual(params):
                raise ValueError("来源已变更，请刷新")
            chosen={k for k in roots if fid in refs.get(k,())}
        elif mode=="selected":
            ids=payload.get("ids")
            if not isinstance(ids,list) or not ids or any(not isinstance(k,str) or k not in roots for k in ids):
                raise ValueError("请选择仍存在的番剧")
            chosen=set(ids)
        else:raise ValueError("请选择清理范围")
        protected={k for k in chosen if len(refs.get(k,()))>1}
        targets=chosen-protected
        def labels(keys):
            return [f"{book[k]['name']} · 第 {book[k]['season']} 季" for k in sorted(keys)]
        members={k for k,x in book.items() if x.get("alias",k) in targets}
        plan=[mode,fid,sorted(members),[(k,sorted(refs.get(k,())),book[k]["name"],book[k]["season"]) for k in sorted(chosen)]]
        token=uid(json.dumps(plan))
        if not payload.get("confirmed"):
            return dict(token=token,remove=labels(targets),keep=labels(protected))
        if payload["confirmed"] is not True or payload.get("token")!=token:
            raise ValueError("番剧或来源已变化，请重新预览")
        removed={fid} if mode=="source" else set()
        removed.update(f for f,s in state["sources"].items() if s.get("sid") in members)
        for f in removed:drop_feed(state,db,f)
        # 只保留 RSS 的匹配指纹，防止下次同步重新导入已删除的番剧。
        for k in targets:
            for f in refs.get(k,set())-removed:
                old=set(state.get("excluded",{}).get(f,[]))
                old.update(s for s in members if book[s].get("alias",s)==k)
                state.setdefault("excluded",{})[f]=sorted(old)
        for k in members:
            x=book.pop(k)
            for field in ("versions","today","picks","stock_matches"):
                state.get(field,{}).pop(k,None)
            for table in ("resources","lanes","tracks"):
                db.execute("DELETE FROM "+table+" WHERE sid=?",(k,))
            for mid in (x.get("bangumi"),"b"+x["bgm"] if x.get("bgm") else None):
                if mid:
                    db.execute("DELETE FROM discovery WHERE mid=?",(mid,))
                    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='public_cache'").fetchone():
                        db.execute("DELETE FROM public_cache WHERE key IN (?,?)",(mid,"detail2:"+mid))
        if members:
            state.pop("undo",None)
            state.pop("inventory_cache",None)
            state["repair"]=[k for k in state.get("repair",[]) if k not in members]
            state["assignments"]={d:k for d,k in state.get("assignments",{}).items() if k not in members}
            configured=set(state["sources"])|{uid(url) for url in manual(params)}
            for f,info in list(state["checks"].items()):
                related=set(info.get("episodes",{}))|set(info.get("packs",{}))|set(info.get("stats",{}).get("ids",[]))
                if f not in configured and related & members and not (related-members):
                    if not db.execute("SELECT 1 FROM resources WHERE feed=?",(f,)).fetchone():
                        drop_feed(state,db,f)
                        continue
                for field in ("episodes","packs"):
                    for k in members:info.get(field,{}).pop(k,None)
                stats=info.get("stats",{})
                if "ids" in stats:stats["ids"]=[k for k in stats["ids"] if k not in members]
                def retained(t):
                    part=series.parse(t) or series.collection(t)
                    return not part or part[0] not in members
                info["magnets"]=[r for r in info.get("magnets",[]) if retained(r[0])]
                info["recent"]=[t for t in info.get("recent",[]) if retained(t)]
                if not retained(info.get("latest","")):info["latest"]=""
            path=Path(context["data_dir"])/"mikan.sqlite3"
            if path.exists():
                with closing(sqlite3.connect(path)) as jobs,jobs:
                    pending=[]
                    for jid,title in jobs.execute("SELECT id,title FROM jobs WHERE status='queue'"):
                        part=series.parse(title)
                        if part and part[0] in members:pending.append((jid,))
                    jobs.executemany("UPDATE jobs SET status='absent',link='' WHERE id=?",pending)
        view_mode=payload.get("mode","all")
        if view_mode=="archived" and not any(x.get("archived") and not x.get("alias") for x in book.values()):
            view_mode="all"
            state.setdefault("view",{})["mode"]="all"
        save_state(state,context)
    return dict(dashboard(params,state,context,mode=view_mode),deleted=len(targets))


def page_action(action,payload,context):
    state = load_state(context)
    params = effective(context["params"], context,state)
    if action=="delete_shows":return delete_shows(payload,state,params,context)
    if action=="sites":return site_action(payload,state,params,context)
    if action=="show_info":
        if re.fullmatch("b[1-9][0-9]{0,9}",str(payload.get("mid",""))):
            return bgm_info(payload["mid"],params,context)
        mid=str(payload.get("mid",""))
        if not re.fullmatch("[1-9][0-9]{0,9}",mid):raise ValueError("番剧编号无效")
        raw=public_mikan("/api/v1/bangumi/"+mid,params)
        data=json.loads(raw)
        if not isinstance(data,dict) or str(data.get("id"))!=mid:raise ValueError("未找到对应番剧")
        return dict(description=str(data.get("description") or "")[:1200],original=str(data.get("titleOriginal") or "")[:140],
                    start=str(data.get("startDate") or "")[:10],total=str(data.get("totalEpisode") or "")[:5])
    if action=="episode_number":
        x=state.get("series",{}).get(payload.get("id"),{})
        ref=payload.get("key")
        ep=payload.get("ep")
        if type(ep)!=int or not any(a["key"]==ref and ep in a["episodes"] for a in x.get("ambiguous",[])):
            raise ValueError("集号候选已变化，请重新检查")
        x.setdefault("numbers",{})[ref]=ep
        x["ambiguous"]=[a for a in x["ambiguous"] if a["key"]!=ref]
        save_state(state,context)
        return dashboard(params,state,context)
    if action=="browse":return browse(payload,state,params,context)
    if action=="follow_show":
        result=follow_show(payload,state,params,context)
        if payload.get("quick"):result["view"]=dashboard(params,state,context,mode=payload.get("mode","all"))
        return result
    if action=="account_off" or action in ("folders","save_path","stage_default","stage_verify","stage_on","stage_off","stage_poll","task_list","task_check","task_change"):
        return safe_action(action,payload,context,state,params)
    if action=="chase_log":
        name=payload.get("filter") or "all"
        return dict(chase=chase.timeline(state.get("chase_log",[]),name),
                    chaseCounts=chase.counts(state.get("chase_log",[])),filter=name)
    if action=="libraries":
        try:rows=follow.servers(media_get(params))
        except follow.ERRORS+(OSError,):return dict(problem="TTD 库存接口不可用或响应格式无法识别，请检查 OpenAPI 权限及库存服务")
        return dict(selected=state.get("library",""),servers=[dict(id=follow.server_id(r),name=str(r.get("name") or "Emby "+follow.server_id(r))[:60]) for r in rows])
    if action=="verify_stock":
        get=media_get(params,3)
        shows=list(state.get("series",{}).values())
        if "server" in payload:
            sid=str(payload["server"])
            if sid and not re.fullmatch(r"[\w-]+",sid):
                raise ValueError("库存服务器编号无效")
            if sid!=state.get("library",""):
                state.pop("inventory_cache",None)
                state.pop("manual_stock_at",None)
                state.pop("comparison",None)
                state["library"]=sid
                for x in shows:
                    for key in ("inventory","inventory_time","stock_ok","last_stock","stock_reason","stock_summary"):x.pop(key,None)
        token=_batch_deadline.set(time.monotonic()+10)
        try:
            state["stock"]=check_inventory(get,state,time.monotonic()+7,force=not (payload.get("reuse") is True or state.get("inventory_cache",{}).get("pending")),
                                           priority={payload.get("season")})
        finally:
            _batch_deadline.reset(token)
        cache=state.get("inventory_cache",{})
        if cache.get("synced") and any(follow.verified(x) for x in shows) and not (cache.get("pending") or cache.get("failed") or cache.get("sync_wait")):
            state["manual_stock_at"]=time.time()
            state["stock_due"]=state["manual_stock_at"]+STOCK_INTERVAL
        save_state(state,context)
        return dashboard(params,state,context)
    if action=="calendar":
        enabled={uid(f) for f in combined(params,state)}
        with closing(catalog(context)) as db:
            active={sid for sid,refs in linked_feeds(state,params,db).items() if refs & enabled}
        items=sorted([x["next_air"][0],x.get("official") or x["name"],x["next_air"][1],k]
                     for k,x in state.get("series",{}).items() if k in active and x.get("next_air") and not x.get("alias") and not x.get("stop"))
        weekly=sorted(([x["weekday"],x.get("official") or x["name"],k] for k,x in state.get("series",{}).items()
                      if k in active and x.get("weekday") and not any(x.get(f) for f in ("alias","stop","ended","unfollowed","archived"))
                      and not x.get("next_air") and not (x.get("total") and x["latest"]>=x["total"])),key=lambda row:"一二三四五六日天".find(row[0][-1]))
        return dict(items=items[:200],weekly=weekly[:200])
    if action=="import_show":
        return import_show(payload,state,params,context)
    if action=="proxy_test":
        raw=public_mikan("/RSS/Classic",params)
        next(entries(raw),None)
        return {"text":"蜜柑公开 RSS 可访问 · "+params["_route"]}
    if action=="submit_scan":
        global _page_deadline
        fid=payload.get("id")
        if payload.get("confirmed") is not True:
            raise ValueError("请点击「立即检查并转存」确认本次操作")
        if fid not in {uid(f) for f in combined(params,state)}:
            raise ValueError("订阅已暂停或移除")
        focused=payload.get("season")
        if focused and focused not in state.get("series",{}):
            raise ValueError("番剧已变化，请刷新")
        selected=payload.get("episodes",[])
        if not isinstance(selected,list) or (selected and not focused) or any(type(i)!=int or not 1<=i<=999 for i in selected):
            raise ValueError("请重新选择剧集")
        cfg=dict(context["params"],active=True,diagnose=False,_only=fid,_force_search=payload.get("forceSearch") is True,_quick_batch=payload.get("quickBatch") is True,_season=focused,_episodes=selected,_stock_only=payload.get("stockOnly") is True,_prechecked=payload.get("prechecked") is True)
        _page_deadline=time.monotonic()+11
        try:
            if payload.get("resumeQueue") is True:
                if focused or fid not in state.get("stage_retry",{}).get("feeds",[]) or not stage_active(state):
                    return dict(accepted=0,queued=0,incomplete=True,reason="队列已变化，请刷新后核对")
                result=resume_pending(cfg,context,fid)
            else:
                result=run_cycle(cfg,context)
            return {k:result[k] for k in ("accepted","fills","queued","baseline","reason","skipped","incomplete","resumeIncomplete","stageBlocked","drivePaused","waitSeconds","batchError","episodes","scanned") if k in result}
        finally:
            _page_deadline=None
    if action=="discover":
        fid=payload.get("id")
        if fid not in {uid(f) for f in combined(params,state) if personal(f)} or state["checks"].get(fid,{}).get("error"):
            raise ValueError("请先成功检查该订阅")
        with closing(catalog(context)) as db:
            row=next(due_lanes(db,fid,state.get("series",{})),None)
            if row:
                fetch_lane(db,row,state["series"],params)
                merge_mikan_titles(state["series"])
                with db:
                    resume_tracks(db,fid,state["series"],params,set(state.get("repair",[])))
                save_state(state,context)
            elif next(pending_mikan_titles(state,fid),None):
                recover_title(state,fid,params)
                save_state(state,context)
            if payload.get("brief"):
                return dict(pending=sum(1 for _ in due_lanes(db,fid,state.get("series",{})))+sum(1 for _ in pending_mikan_titles(state,fid)))
        return dashboard(params,state,context)
    if action=="history_check":
        ticket=payload.get("ticket","")
        if not re.fullmatch("[a-f0-9]{12}",ticket):
            raise ValueError("编号无效")
        with closing(sqlite3.connect(Path(context["data_dir"])/"mikan.sqlite3")) as db:
            row=db.execute("SELECT title,id FROM jobs WHERE ticket=? AND status='hold'",(ticket,)).fetchone()
            if not row:raise ValueError("任务已处理")
            disk=row[1].rsplit(":",1)[-1]
            if disk=="share" and db.execute("SELECT 1 FROM sqlite_master WHERE name='job_targets'").fetchone():
                target=db.execute("SELECT provider FROM job_targets WHERE id=?",(row[1],)).fetchone()
                if target:disk=target[0]
        source={"115":"115网盘","123":"123云盘","guangya":"光鸭云盘"}.get(disk)
        if not source:raise ValueError("未记录目标网盘，请到本体核对")
        query=follow.urlencode(dict(keyword=row[0],source=source,page=1,limit=20))
        result=media_get(params,6)("/api/transfer-history?"+query)
        rows=reconcile.history_rows(result,source)
        statuses=[clean(str(x.get("transfer_status") or x.get("status") or "未知"))[:30] for x in rows
                  if row[0] and (row[0]==x.get("title") or row[0] in str(x.get("transfer_result") or ""))]
        return {"text":"TTD 相关记录（仅供核对） · "+"、".join(statuses[:5]) if statuses else "无可确认的同名记录，请核对实际网盘。"}
    if action=="workspace":
        return workspace(payload,state,context,params)
    if action=="batch":
        ids=payload.get("ids",[])
        op=payload.get("op")
        if not isinstance(ids,list) or not ids or len(ids)>500 or op not in ("pause","resume","preferences","archive","unarchive"):
            raise ValueError("请选择要操作的番剧")
        fields=payload.get("fields",["groups","quality","subtitle"])
        if op=="preferences" and (not isinstance(fields,list) or not fields or any(k not in ("groups","quality","subtitle","upgrade","disk_override","fill_override") for k in fields)):
            raise ValueError("请选择要修改的偏好")
        keys={"preferences":[("preferred" if k=="groups" else k) for k in fields],"pause":["stop","unfollowed"],"resume":["stop","unfollowed"]}.get(op,["archived"])
        changes={}
        for sid in ids:
            show=state.get("series",{}).get(sid)
            if not show or show.get("alias"):
                raise ValueError("番剧已变化，请刷新")
            before={k:show[k] for k in keys if k in show}
            if op=="preferences":
                for k in fields:
                    v=payload.get(k,"")
                    if k in ("disk_override","fill_override","upgrade") and v=="":
                        show.pop(k,None)
                        continue
                    if k=="disk_override" and (v not in DRIVES or v not in (params.get("_targets") or [params.get("target")])):
                        raise ValueError("请先在保存位置中选择网盘")
                    if k=="fill_override" and type(v)!=bool:raise ValueError("无效的补集偏好")
                    if (k=="quality" and v not in ("","auto","2160","1440","1080","720")) or (k=="subtitle" and v not in ("","sc","tc","both","any")) or (k=="groups" and (not isinstance(v,str) or len(v)>300)) or (k=="upgrade" and type(v)!=bool):
                        raise ValueError("请重新选择偏好")
                    show["preferred" if k=="groups" else k]=v
            elif op in ("archive","unarchive"):
                show["archived"]=op=="archive"
            else:
                show["stop"]=op=="pause"
                show.pop("unfollowed",None)
            changes[sid]=[before,{k:show[k] for k in keys if k in show}]
        state["undo"]=[keys,changes]
        save_state(state,context)
        return dashboard(params,state,context,int(payload.get("page",0)),str(payload.get("query",""))[:100],payload.get("mode"))
    if action=="episodes":
        sid=payload.get("id")
        x=state.get("series",{}).get(sid)
        nums=payload.get("episodes")
        if not x or x.get("alias") or not isinstance(nums,list) or not nums or any(type(i)!=int or not 1<=i<=999 for i in nums):
            raise ValueError("请重新选择剧集")
        op=payload.get("op")
        if op not in ("owned","unown","ignore","restore"):
            raise ValueError("未知剧集操作")
        keys=["owned","ignored"]
        before={k:x[k] for k in keys if k in x}
        owned=set(x.get("owned",[]))
        ignored=set(x.get("ignored",[]))
        if op=="owned":
            if x.get("total") and max(nums)>x["total"]:
                raise ValueError("超过本季总集数，请先在追更偏好里核对总集数")
            owned.update(nums)
            ignored.difference_update(nums)
        elif op=="unown":
            owned.difference_update(nums)
        elif op=="ignore":
            ignored.update(nums)
        else:
            ignored.difference_update(nums)
        x.update(owned=sorted(owned),ignored=sorted(ignored))
        state["undo"]=[keys,{sid:[before,{k:x[k] for k in keys}]}]
        save_state(state,context)
        return dashboard(params,state,context)
    if action in ("versions","pick"):
        sid=payload.get("id")
        rows=resource_index(state,params,context,sid).get(sid,{})
        if not rows and any(sid in state["checks"].get(uid(f),{}).get("episodes",{}) for f in combined(params,state)):
            rows=state.get("versions",{}).get(sid,{})
        picks=state.setdefault("picks",{}).setdefault(sid,{})
        if action=="versions":
            ranked=[]
            show=state["series"][sid]
            prefs=preference(dict(defaults(),**params),show)
            for key,item in rows.items():
                title=item["title"]
                specs=follow.specs(title)
                group=follow.group(title) or item.get("group","")
                if str(payload.get("group","")).casefold() not in group.casefold():
                    continue
                if payload.get("ep") and str(item["ep"])!=str(payload["ep"]):
                    continue
                if any(payload.get(k) and payload[k]!=specs[k] for k in ("quality","subtitle")):
                    continue
                options=preference(dict(prefs,**{k:v for k,v in state.get("rules",{}).get(item.get("source"),{}).items() if v!=""}),show)
                score,exact,why=follow.evaluate(title,options,item.get("mb",0))
                item.update(explain=reason_text(exact,why),subtype=specs["subtype"])
                item.update(group=group,quality=specs["quality"],subtitle=specs["subtitle"])
                ranked.append((key,item,(not item.get("reason"),group in show.get("rss_groups",[]) and not options.get("groups"),score or (-1,))))
            ranked.sort(key=lambda a:a[2],reverse=True)
            ordered=[]
            first=set()
            for key,item,_ in sorted(ranked,key=lambda a:a[1]["ep"]):
                locked=picks.get(str(item["ep"]))
                item["recommended"]=(locked==key if locked else item["ep"] not in first) and not item.get("reason")
                first.add(item["ep"])
                ordered.append((key,item))
            offset=max(0,int(payload.get("offset",0)))
            groups={}
            for _,v in ordered:
                groupkey=(v["group"],v["quality"],v["subtitle"],v["subtype"])
                groups.setdefault(groupkey,set()).add(v["ep"])
            summary=[dict(group=g,quality=q,subtitle=s,subtype=t,episodes=sorted(eps))
                     for (g,q,s,t),eps in sorted(groups.items(),key=lambda item:-len(item[1]))[:40]]
            return dict(total=len(ordered),groups=summary,items=[dict(v,key=k,selected=picks.get(str(v["ep"]))==k) for k,v in ordered[offset:offset+150]])
        key=payload.get("key")
        if key not in rows:
            raise ValueError("资源已变化，请重新检查")
        ep=str(rows[key]["ep"])
        if picks.get(ep)==key:
            del picks[ep]
        elif rows[key].get("reason"):
            raise ValueError(rows[key]["reason"])
        else:
            picks[ep]=key
        save_state(state,context)
        return dashboard(params,state,context)
    if action=="posters":
        show=state.get("series",{}).get(payload.get("id"))
        broken=payload.get("broken") is True
        if show and not broken and not show.get("poster") and show.get("bangumi"):
            reuse=next((x["poster"] for x in state.get("series",{}).values() if x.get("bangumi")==show["bangumi"] and x.get("poster")),None)
            if reuse:
                show["poster"]=reuse
                save_state(state,context)
        if show and params.get("metadata",True) and (broken or not show.get("poster")) and (payload.get("manual") or time.time()-show.get("attempt",0)>=21600) and not show.get("alias"):
            if broken:show.pop("poster",None)
            fill_poster(show,params)
            save_state(state,context)
        return dashboard(params,state,context,int(payload.get("page",0)),str(payload.get("query",""))[:100],payload.get("mode","all"))
    if action=="unknown":
        items=unknown_items(state,params)
        key=payload.get("id")
        book=state.get("series",{})
        if key:
            dest=payload.get("dest")
            if key not in items or (dest!="ignore" and (dest not in book or book[dest].get("alias"))):
                raise ValueError("请刷新后重新选择")
            state.setdefault("assignments",{})[key]=dest
            save_state(state,context)
            return dashboard(params,state,context)
        start=max(0,int(payload.get("offset",0)))
        return dict(items=list(items.values())[start:start+25],count=len(items),
                    shows=[[k,x["name"],x["season"]] for k,x in book.items() if not x.get("alias")])
    if action=="wall_page":
        return dashboard(params,state,context,int(payload.get("page",0)),str(payload.get("query",""))[:100],payload.get("mode","all"))
    if action in ("alias","providers","connect","disconnect","scan","rules","season","lookup","match","log","repair","retry_job"):
        return manage(action,payload,context,state,params)
    if action == "probe":
        if payload.get("api") is True:
            return probe(params,quick=payload.get("quick") is True)
        if "url" in payload:
            return probe(params, payload["url"])
        for url in combined(params, state):
            if uid(url) == payload.get("id"):
                return source_probe(params,state,url)
        raise ValueError("订阅已变更，请刷新状态后再试")
    if action == "status":
        return dashboard(params,state,context,int(payload.get("page",0)),str(payload.get("query",""))[:100],payload.get("mode",state.get("view",{}).get("mode","all")))
    if action=="source_batch":
        ids=payload.get("ids")
        if not isinstance(ids,list) or not 1<=len(ids)<=100 or type(payload.get("enabled"))!=bool:
            raise ValueError("请选择要修改的订阅")
        for key in ids:
            if not isinstance(key,str) or key not in state["sources"] or state["sources"][key]["url"] in manual(params):
                raise ValueError("订阅来源已变更，请刷新")
        for key in ids:state["sources"][key]["enabled"]=payload["enabled"]
        save_state(state,context)
        return dashboard(params,state,context)
    if action in ("toggle", "remove"):
        key = payload.get("id")
        if key not in state["sources"] or state["sources"][key]["url"] in manual(params):
            raise ValueError("请在设置中修改此订阅")
        if action == "remove":
            with closing(catalog(context)) as db,db:
                drop_feed(state,db,key)
            save_state(state, context)
            return dashboard(params, state, context)
        if type(payload.get("enabled")) != bool:
            raise ValueError("请重新选择订阅状态")
        state["sources"][key]["enabled"] = payload["enabled"]
    elif action in ("preview", "add"):
        url = feed_url(payload.get("url","").strip())
        if personal(url):raise ValueError("请在「订阅番剧」直接追番，备用入口只需单条普通 RSS")
        if len(url) > 4096:
            raise ValueError("地址过长，请检查是否只粘贴了一条订阅")
        key = uid(url)
        if key in state["sources"] or url in manual(params):
            raise ValueError("已经添加过这个订阅，请查看订阅列表")
        if len(set(manual(params)) | {s["url"] for s in state["sources"].values() if not s.get("mid")}) >= 20:
            raise ValueError("最多支持 20 个订阅")
        if action == "preview":
            raw = request(url, checked_proxy(params),timeout=8)
            items = list(entries(raw))
            return dict(name="蜜柑 · 我的订阅" if personal(url) else channel(raw), personal=personal(url), count=len(items), links=len({key for _,v in items for key in v}),
                        examples=[clean(t) for t,_ in items[:5]], key=key,
                        globalFeed=urlsplit(url).hostname in MIKAN and urlsplit(url).path.lower().rstrip("/") == "/rss/classic")
        if payload.get("key") != key:
            raise ValueError("地址已改变，请重新预览")
        quality=payload.get("quality","")
        if quality not in ("","auto","2160","1440","1080","720"):
            raise ValueError("请选择画质")
        if payload.get("groups") or quality:
            state.setdefault("rules",{})[key]=dict(quality=quality,groups=str(payload.get("groups",""))[:500])
        state["sources"][key] = dict(url=url, enabled=True, name=clean(payload.get("name","我的订阅"))[:70])
        state["feed_queue"]=list(dict.fromkeys(state.get("feed_queue",[])+[key]))
    else:
        raise ValueError("未知操作")
    save_state(state,context)
    return dashboard(params,state,context)



def reason_text(exact,why):
    return ("符合偏好 · " if exact else "备选规格 · ")+why


def long_hold(show):
    return bool(show.get("independent") and max(show.get("total") or 0,show.get("latest",0))>25 and not show.get("range_ok"))


def allowed_episode(show,ep):
    return show.get("first_ep",1)<=ep<=(show.get("last_ep") or 999)


def skip_reason(show,ep):
    if ep in show.get("ignored",[]):return "已手动忽略"
    if ep in show.get("inventory",[]):return "TTD 库存已有"
    if ep in show.get("owned",[]):return "已手动标记拥有"
    return "已停追"


def preference(rule,show):
    return dict({**rule,**show.get("advanced",{})},sub_order=show.get("sub_order",""),locked_group=show.get("locked_group",""),fallback=show.get("fallback",""),subtitle=show.get("subtitle") or rule.get("subtitle",""),groups=show.get("preferred") or rule.get("groups",""),
                quality=show.get("quality") or rule.get("quality","auto"))


def select_jobs(candidates,rules,shows,done,blocked,smart,log,db,cfg,picks,wanted,preview=None):
    best,skip,by_disk,history={},{},{},{}
    metadata={i:(t,mb,c) for i,t,mb,c in db.execute("SELECT * FROM selection")}
    if preview is not None:
        for jid,data in preview.items():metadata.setdefault(jid,data)
    for jid,title in db.execute("SELECT id,title FROM jobs WHERE status='done'"):
        parsed=series.parse(title)
        if parsed:
            sid,_,_,ep=parsed
            sid=shows.get(sid,{}).get("alias",sid)
            history.setdefault((sid,ep,jid.split(":")[-1]),[]).append((title,metadata.get(jid,(0,0,""))[1]))
    for jid,title,kind,link,scope in candidates:
        rule=rules.get(scope,{})
        disk=jid.split(":")[-1]
        if disk=="share" and len(rule.get("_shares",[]))==1:
            disk=rule["_shares"][0]
        if disk not in by_disk:
            by_disk[disk]=series.submitted(db,shows,disk) if disk in DRIVES else ({},set())
        sent,holds=by_disk[disk]
        parsed=series.parse(title)
        key=jid
        show={}
        picked=upgrade=False
        resolution=0
        since,mb,category=metadata.get(jid,(0,0,"new"))
        if series.collection(title):
            skip[jid]="合集仅供识别"
            continue
        if not series.allowed(title,rule):
            skip[jid]="独立规则过滤"
            continue
        if parsed:
            sid,_,_,ep=parsed
            sid=shows.get(sid,{}).get("alias",sid)
            show=shows.get(sid,{"latest":ep})
            progress=series.progress(show,sent.get(sid,set()))
            if kind!="分享" and show.get("disk_override") and show["disk_override"]!=disk:
                skip[jid]="未选本番保存网盘"
                continue
            if category in ("fill","manual") and future_episode(show,ep):
                skip[jid]="尚未播出"
                continue
            if not 1<=ep+show.get("offset",0)<=999:
                skip[jid]="偏移后集号超出范围"
                continue
            if disk=="115" and (sid,ep) in cfg.get("_inflight",set()):
                skip[jid]="本集仍在核对下载或整理进度"
                continue
            retry_id=show.get("retry_episodes",{}).get(str(ep))
            if retry_id and retry_id!=jid:
                skip[jid]="等待指定资源重试"
                continue
            if long_hold(show) or not allowed_episode(show,ep):
                log(title,"长番请先确认范围" if long_hold(show) else "不在追番范围")
                if preview is None:db.execute("UPDATE jobs SET status='old',link='' WHERE id=?",(jid,))
                continue
            upgrading=allow_upgrade(show,cfg,ep,sent.get(sid,set()))
            if ep in show.get("ignored",[]) or (sid,ep) in holds or ((progress["stopped"] or ep in progress["confirmed"]) and not upgrading):
                skip[jid]="提交结果待核对" if (sid,ep) in holds else skip_reason(show,ep)
                continue
            choice=picks.get(sid,{}).get(str(ep))
            picked=choice==jid.split(":")[0]
            if choice and not picked:
                skip[jid]="本集已手选其他版本"
                continue
            if category=="pick" and not picked:
                skip[jid]="已取消手选"
                continue
            if category=="new" and ep<=show.get("stock_start",0) and not (picked or upgrading or cfg["backfill"] or sid in wanted or retry_id):
                if not auto_fill(show,cfg,ep) or (cfg.get("inventory",True) and ep not in follow.missing(show)):
                    skip[jid]="历史集不在本次补集范围"
                    continue
            if (category=="fill" or (category=="manual" and sid not in wanted and not retry_id)) and cfg.get("inventory",True) and not picked and (
                ep not in follow.missing(show) or (sid,ep) in cfg.get("_waiting",set())):
                log(title,"TTD 尚未确认缺集或仍在处理，暂缓补集")
                if preview is None:db.execute("UPDATE jobs SET status='old',link='' WHERE id=?",(jid,))
                continue
            if category=="fill" and not (auto_fill(show,cfg,ep) or cfg["backfill"] or sid in wanted or picked):
                if preview is None:db.execute("UPDATE jobs SET status='old',link='' WHERE id=?",(jid,))
                continue
            if smart or show.get("independent") or category in ("fill","manual","pick"):
                key=(sid,ep,disk)
                upgrade=ep in sent.get(sid,set())
        options=preference(rule,show)
        options["_strategy"]=rule["_strategies"].get(disk,{})
        previous=show.get("last_groups",{}).get(disk,"")
        rank,exact,why=follow.evaluate(title,options,mb,previous)
        if rank is None:
            skip[jid]=why
            continue
        if upgrade and not picked:
            old=history.get(key,[])
            if not upgrading or not old or kind=="分享":
                skip[jid]="同集已受理"
                continue
            groups=follow.words(options.get("groups"))
            if groups and follow.group_rank(title,groups)<max(follow.group_rank(t,groups) for t,_ in old):
                skip[jid]="同集已受理更优先的字幕组"
                continue
            # 升级比较不使用上一集字幕组，避免因连续性偏好反复升级。
            baseline=dict(options,mode="smart",same_group=False,group_only=False,locked_group="",blacklist="",pattern="",min_mb="",max_mb="",skip_raw=False,skip_extra=False)
            # 优先升级分辨率，拒绝回退，保留同分辨率时的偏好与版本比较。
            def version_score(t,m):
                spec=follow.specs(t)
                return (int(spec["quality"] or 0),follow.evaluate(t,baseline,m)[0])
            prior=max(version_score(t,m) for t,m in old)
            candidate=version_score(title,mb)
            resolution=candidate[0]
            if candidate<=prior or (not prior[0] and candidate[0]) or (candidate[0]>prior[0] and
                    any(follow.match("subtitle",options.get("subtitle"),follow.specs(t)["subtitle"]) for t,_ in old)
                    and not follow.match("subtitle",options.get("subtitle"),follow.specs(title)["subtitle"])):
                skip[jid]="没有更优版本"
                continue
        if not picked and options.get("mode")=="wait" and not exact and time.time()-since<int(options["hours"])*3600:
            log(title,"等待优选 · "+options["hours"]+" 小时")
            continue
        row=(jid,title,kind,link,category,upgrade,"手选" if picked else why)
        score=(jid not in cfg.get("_failed",{}),picked,-cfg.get("_sourcePriority",{}).get(jid.split(":")[0],999),resolution,-since if options.get("_fast") else 0,follow.group(title) in show.get("rss_groups",[]) and not options.get("groups"),rank)
        if key not in best or score>best[key][0]:
            if key in best:
                skip[best[key][1][0]]="同集另有优先版本"
            best[key]=(score,row)
        else:
            skip[jid]="同集另有优先版本"
    with db:
        for jid,title,*_ in candidates:
            if jid in skip:
                log(title,skip[jid])
                if preview is None:db.execute("UPDATE jobs SET status='absent',link='' WHERE id=? AND status='queue'",(jid,))
    return sorted((r for _,r in best.values()),key=lambda r:(r[4] in ("fill","manual"),r[5]))


def restore_list(raw,state,params,context):
    try:data=json.loads(raw)
    except (ValueError,TypeError,RecursionError):raise ValueError("追番名单格式错误") from None
    if not isinstance(data,dict) or data.get("format")!="ttd-follow-1" or not isinstance(data.get("shows"),list) or len(data["shows"])>80:
        raise ValueError("请选择本插件导出的追番名单，最多 80 部")
    book=state.setdefault("series",{})
    added=0
    for row in data["shows"]:
        if not isinstance(row,dict) or set(row)!={"mid","name","season"}:raise ValueError("名单字段错误")
        mid,name,season=row["mid"],row["name"],row["season"]
        if not isinstance(mid,str) or not re.fullmatch("b?[1-9][0-9]{0,9}",mid) or type(season)!=int or not 1<=season<=99 or not isinstance(name,str) or not 1<=len(name.strip())<=120:
            raise ValueError("名单中的编号、片名或季号无效")
        url=direct_url(mid)
        fid=uid(url)
        if fid in state["sources"] or url in manual(params):continue
        sid=next((k for k,x in book.items() if x.get("bangumi")==mid and not x.get("alias")),uid("mikan:"+mid))
        book.setdefault(sid,dict(name=clean(name),season=season,latest=0,bangumi=mid,independent=True))
        state["sources"][fid]=dict(url=url,enabled=False,name=clean(name),mid=mid,sid=sid)
        if mid.startswith("b"):
            book[sid].pop("bangumi",None)
            book[sid]["bgm"]=state["sources"][fid]["bgm"]=mid[1:]
        added+=1
    if sum(bool(s.get("mid")) for s in state["sources"].values())>80:raise ValueError("恢复后超过 80 部")
    save_state(state,context)
    return dict(dashboard(params,state,context),restored=added)


def workspace(payload,state,context,params):
    op=payload.get("op")
    if op in ("refills","plan_refill","cancel_refill"):return refill_plan(payload,state,params,context)
    if op=="list_export":
        return dict(format="ttd-follow-1",shows=[dict(mid=x["mid"],name=clean(x["name"])[:120],season=state["series"][x["sid"]]["season"])
                    for x in state["sources"].values() if x.get("mid")])
    if op=="list_restore":return restore_list(payload.get("data"),state,params,context)
    if op=="ack_alerts":
        keys=payload.get("keys")
        if not isinstance(keys,list) or len(keys)>100 or any(not isinstance(k,str) or not re.fullmatch("[a-f0-9]{24}",k) for k in keys):
            raise ValueError("提醒记录无效")
        state["seen_alerts"]=list(dict.fromkeys(state.get("seen_alerts",[])+keys))[-1000:]
        save_state(state,context)
        return dict(ok=True)
    if op=="template":
        values=payload.get("values")
        if (not isinstance(values,dict) or not values or set(values)-{"quality","subtitle","groups","upgrade"}
                or values.get("quality","") not in ("","auto","2160","1440","1080","720")
                or values.get("subtitle","") not in ("","sc","tc","both","any")
                or values.get("upgrade","") not in ("","on","off")
                or not isinstance(values.get("groups",""),str) or len(values.get("groups",""))>300):
            raise ValueError("请选择有效的模板字段")
        state["template"]=values
        save_state(state,context)
        return dict(template=values)
    if op=="show":
        show=next((x for x in wall(state,params,context) if x["id"]==payload.get("id")),None)
        return dict(show=show) if show else dict(problem="番剧已发生变化，请刷新")
    if op in ("export","import"):
        keys=["quality","subtitle","preferred","upgrade","advanced","locked_group","fallback","sub_order"]
        current={k:{f:v[f] for f in keys if f in v} for k,v in state.get("series",{}).items() if not v.get("alias")}
        if op=="export":
            result=dict(format="rss-prefs-1",shows=current)
            if len(json.dumps(result).encode())>200000:raise ValueError("偏好超出可恢复大小，请减少条目")
            return result
        try:
            data=json.loads(payload.get("data",""))
        except (ValueError,TypeError,RecursionError):
            raise ValueError("备份文本格式不正确") from None
        if not isinstance(data,dict) or data.get("format")!="rss-prefs-1" or not isinstance(data.get("shows"),dict):
            raise ValueError("请选择本插件导出的偏好")
        changes={}
        for sid,v in data["shows"].items():
            if sid not in current:continue
            if (not isinstance(v,dict) or set(v)-set(keys) or v.get("quality","") not in ("","auto","2160","1440","1080","720")
                or v.get("subtitle","") not in ("","sc","tc","both","any") or type(v.get("upgrade",False))!=bool
                or not isinstance(v.get("preferred",""),str) or len(v.get("preferred",""))>300):
                raise ValueError("备份中包含无效字段")
            if "advanced" in v:v["advanced"]=animehub.preferences(v["advanced"])
            if (not isinstance(v.get("locked_group",""),str) or len(v.get("locked_group",""))>60
                or v.get("fallback","") not in ("","720","2160") or v.get("sub_order","") not in ("","sc","tc","both")):
                raise ValueError("请核对备用字幕和画质")
            changes[sid]=[current[sid],v]
        if not changes:raise ValueError("未找到匹配的番剧")
        for sid,(_,values) in changes.items():
            x=state["series"][sid]
            for k in keys:x.pop(k,None)
            x.update(values)
        state["undo"]=[keys,changes]
    elif op=="view":
        order=payload.get("sort","default")
        mode=payload.get("mode","all")
        if order not in ("default","recent","name","air","gaps","issues","added") or mode not in ("all","live","gaps","issues","paused","archived","ended","missing","today"):
            raise ValueError("无效的显示方式")
        state["view"]=dict(sort=order,mode=mode,compact=payload.get("compact") is True)
    elif op=="accept_stock":
        x=state.get("series",{}).get(payload.get("id"),{})
        if not x.get("stockAlarm") or not follow.verified(x) or payload.get("confirmed") is not True:
            raise ValueError("请先重新核对库存")
        x.pop("stockFloor",None)
        inventory_guard(x)
    elif op=="policy":
        mode=payload.get("mode")
        if mode not in ("host","new","view","fill"):raise ValueError("请选择追更方式")
        if mode=="fill" and not params.get("inventory",True):raise ValueError("请先在本体设置中启用库存核对")
        raw=context["params"]
        if "limits" in payload:
            limits=payload["limits"]
            if not isinstance(limits,dict) or set(limits)-{"total","pending"}!={"active","season","fill","upgrade"} or any(
                    type(n)!=int or not 1<=n<=50 for n in limits.values()):raise ValueError("每项限额请填 1 至 50")
            state["limits"]=limits
        state.pop("legacyAutomation",None)
        state["policy"]=dict(base=[raw.get("active",True),raw.get("auto_fill",False)],mode=mode) if mode!="host" else {}
    elif op=="undo" and state.get("undo"):
        keys,changes=state.pop("undo")
        for sid,(before,after) in changes.items():
            show=state.get("series",{}).get(sid)
            if not show or {k:show[k] for k in keys if k in show}!=after:
                raise ValueError("偏好已发生变化，无法安全撤销")
            for k in keys:show.pop(k,None)
            show.update(before)
    elif op=="preview":
        source=Path(str(payload.get("name",""))[:240]).name
        title=str(payload.get("title",""))[:100].strip()
        season,ep=payload.get("season"),payload.get("episode")
        if not title or not source or type(season)!=int or type(ep)!=int:raise ValueError("请填写片名、季集和文件名")
        return dict(name=staging.stem(title,season,ep,Path(source).stem)+Path(source).suffix)
    else:raise ValueError("未知操作")
    save_state(state,context)
    return dashboard(effective(context["params"],context),state,context,int(payload.get("page",0)),str(payload.get("query",""))[:100],state.get("view",{}).get("mode","all"))


def effective(params,context,state=None):
    p = dict(params)
    p.setdefault("active",True)
    if state is None:state=load_state(context)
    p.update(animehub.PRESETS.get(state.get("preset"),{}))
    choice=state.get("policy",{})
    if choice and choice["base"]==[context.get("params",params).get("active",True),context.get("params",params).get("auto_fill",False)]:
        mode=choice["mode"]
        p.update(_policy=mode,auto_fill=mode=="fill" and p.get("inventory",True),backfill=False)
        if not p.get("_only"):p["active"]=mode!="view"
    if state.get("legacyAutomation"):
        p.update(_policy="new" if p.get("active") else "view",_review=True)
    if p.get("_policy") in ("new","view","fill"):
        p.update(upgrade=False,_noUpgrade=True,fill_gaps=False,backfill=False)
        if p["_policy"]!="fill":p["auto_fill"]=False
    path = Path(context["data_dir"])/"connection.json"
    if path.exists():
        config = json.loads(path.read_text(encoding="utf8"))
        if config.get("enabled"):
            p["_targets"]=config.get("targets",[config["target"]])
            p.update(target=config["target"],_wizard=True)
        if not p.get("token") and config.get("token"):
            p.update(token=config["token"],api_port=config.get("port",""),_legacy_token=True)
    if p.get("target","auto")=="auto":
        p["target"]="none"
        p["_auto"]=not bool(p.get("shares"))
    return p


def media_get(params,timeout=4):
    base,token=credentials(params)
    def get(path):
        return request(base+path,token=token,timeout=timeout)
    def compare(server,keys):
        from urllib.parse import quote
        return request(base+"/api/media/inventory/servers/"+quote(str(server),safe="")+"/tools",
                       token=token,body=dict(kind="compare",work_keys=keys),timeout=2)
    get.compare=compare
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


def fill_poster(show,params):
    show["attempt"]=time.time()
    show["poster_note"]="蜜柑暂无封面，使用片名占位"
    try:
        anchor=show.get("mikan_hash","")
        if not show.get("bangumi") and re.fullmatch("[a-f0-9]{40}",anchor):
            raw=request(mikan.ROOT+"/Home/Episode/"+anchor,checked_proxy(params),timeout=3)
            mikan.apply(show,mikan.episode(raw,anchor))
        mid=show.get("bangumi","")
        if not show.get("poster") and re.fullmatch("[1-9][0-9]{0,9}",mid):
            raw=request(mikan.ROOT+"/api/v1/bangumi/"+mid,checked_proxy(params),timeout=3)
            mikan.details(show,raw)
    except follow.ERRORS:
        show["poster_note"]="蜜柑资料暂不可用，稍后再试"
    if show.get("poster"):show.pop("poster_note",None)


def enrich(state,params,deadline):
    known={x["bangumi"]:x["poster"] for x in state.get("series",{}).values() if x.get("bangumi") and x.get("poster")}
    for show in sorted(state.get("series",{}).values(),key=lambda x:x.get("attempt",0)):
        if time.monotonic()>=deadline:break
        if show.get("alias") or show.get("poster") or not (show.get("bangumi") or show.get("mikan_hash")):continue
        if show.get("bangumi") in known:
            show["poster"]=known[show["bangumi"]]
        elif time.time()-show.get("attempt",0)>=21600:
            fill_poster(show,params)
            if show.get("bangumi") and show.get("poster"):known[show["bangumi"]]=show["poster"]


def pending_mikan_titles(state,fid):
    check=state.get("checks",{}).get(fid,{})
    for key,anchor in check.get("unparsed",{}).items():
        if key not in state.get("assignments",{}) and time.time()>=check.get("retry_title",{}).get(key,0):
            yield key,anchor


def recover_title(state,fid,params):
    # 只关联作品。不能根据未解析的标题推断集号或生成补集任务。
    pair=next(pending_mikan_titles(state,fid),None)
    if not pair:return
    key,anchor=pair
    info=state["checks"][fid]
    info.setdefault("retry_title",{})[key]=time.time()+21600
    try:
        raw=request(mikan.ROOT+"/Home/Episode/"+anchor,checked_proxy(params),timeout=3)
        data=mikan.episode(raw,anchor)
        if not data["title"] or not data["mid"]:return
        book=state.setdefault("series",{})
        existing=[k for k,v in book.items() if v.get("bangumi")==data["mid"] and not v.get("alias")]
        if len(existing)>1:return
        part=series.parse(data["title"]+" - 01")
        sid=existing[0] if existing else uid("mikan:"+data["mid"])
        if sid in state.get("excluded",{}).get(fid,[]):return
        x=book.setdefault(sid,dict(name=data["title"],season=part[2] if part else 1,latest=0))
        mikan.apply(x,data)
        state.setdefault("assignments",{})[key]=sid
        info["episodes"].setdefault(sid,[])
    except follow.ERRORS:
        return


def unknown_items(state,params):
    out={}
    for feed in combined(params,state):
        check=state["checks"].get(uid(feed),{})
        for digest,row in check.get("unknown",{}).items():
            if digest not in state.get("assignments",{}):
                out[digest]=dict(id=digest,source=check["name"],**row)
    return out


def resource_index(state,params,context,only=None):
    book=state.get("series",{})
    cfg=defaults()
    cfg.update(params)
    result={}
    with closing(catalog(context)) as db:
        for feed in combined(params,state):
            fid=uid(feed)
            info=state["checks"].get(fid,{})
            custom=state.get("rules",{}).get(fid,{})
            rule=dict(cfg,**{k:v for k,v in custom.items() if v!=""})
            for r in resource_rows(db,fid):
                sid=book.get(r["sid"],{}).get("alias",r["sid"])
                if sid not in book or (only and sid!=only):
                    continue
                title,key,ep=r["title"],r["digest"],r["ep"]
                show=book[sid]
                if r["lane"]:
                    part=series.parse(title)
                    if not part or book.get(part[0],{}).get("alias",part[0])!=sid:
                        continue
                rows=result.setdefault(sid,{})
                choice=state.get("picks",{}).get(sid,{}).get(str(ep))
                live=bool(r["usable"] and not info.get("error") and ep<=min(show["latest"],show.get("total") or 999))
                reason=""
                if not live:
                    reason="历史记录，待重新确认"
                elif long_hold(show):reason="长番请先在追更偏好确认范围"
                elif not allowed_episode(show,ep):reason="不在追番范围"
                elif not series.allowed(title,cfg) or not series.allowed(title,custom):
                    reason="关键词过滤"
                else:
                    rank,exact,why=follow.evaluate(title,preference(rule,show),r["mb"])
                    if rank is None:
                        reason=why
                row=dict(source=fid,title=title,ep=ep,kind=r["kind"],mb=round(r["mb"],1),date=r["published"][:16],
                         group=r["label"] or follow.group(title),reason=reason,eligible=not reason and (not choice or choice==key))
                old=rows.get(key)
                if not old or (not reason,bool(r["label"]))>(not old["reason"],bool(old["group"])):
                    rows[key]=row
    return result


def wall(state,params,context,known=None):
    path=Path(context["data_dir"])/"mikan.sqlite3"
    queued={}
    done,held,disks={},set(),{}
    if path.exists():
        with closing(sqlite3.connect(path)) as db:
            book=state.get("series",{})
            (done,held),disks=series.by_provider(db,book,DRIVES)
            cfg=dict(defaults(),**params)
            selected=cfg.get("_targets") or [state.get("auto_disk") if cfg.get("_auto") else cfg["target"]]
            filters=scope_filters(cfg)
            scopes={scope_id(url,*filters,disk,cfg["shares"]) for url in combined(cfg,state)
                    for disk in (state.get("rules",{}).get(uid(url),{}).get("targets") or selected)}
            for title,scope in db.execute("SELECT title,scope FROM jobs WHERE status='queue' AND link!=''"):
                if scope not in scopes:continue
                parsed=series.parse(title)
                if parsed:
                    key=book.get(parsed[0],{}).get("alias",parsed[0])
                    queued.setdefault(key,set()).add(parsed[3])
    index=resource_index(state,params,context)
    if known is None:known=reconcile.tasks(context)
    retained=reconcile.stopped(context,state.get("series",{}))
    verified=reconcile.index(context,state.get("series",{}),known)
    issues={}
    _,ongoing=reconcile.reservations(known,state.get("series",{}))
    for t in known.values():
        sid,ep=reconcile.position(t,state.get("series",{}))
        if t["phase"] in reconcile.FAILED and (sid,ep) in ongoing:
            continue
        if sid and ep and ("失败" in t["phase"] or "待核对" in t["phase"] or t["phase"]=="文件缺失"):
            issues.setdefault(sid,{})[ep]=t["phase"]
    notes={}
    with closing(catalog(context)) as db:
        refs=linked_feeds(state,params,db)
        active={uid(f) for f in combined(params,state)}
        show_feeds={k:values & active for k,values in refs.items()}
        for f in combined(params,state):
            direct=state["sources"].get(uid(f),{}).get("sid")
            if direct:show_feeds.setdefault(direct,set()).add(uid(f))
            for row in db.execute("SELECT * FROM lanes WHERE feed=? AND active",(uid(f),)):
                sid=state.get("series",{}).get(row["sid"],{}).get("alias",row["sid"])
                show_feeds.setdefault(sid,set()).add(uid(f))
                label=row["label"] or "蜜柑栏目"
                when=time.strftime("%m-%d %H:%M",time.gmtime(row["checked"]+28800)) if row["checked"] else ""
                msg="暂未核实，稍后重试" if row["failed"] else "等待检查" if row["due"]<=time.time() else "已检查"
                notes.setdefault(sid,[]).append(f"{label} · {msg} {when}")
    visible={}
    active_feeds=combined(params,state)
    feed_order={uid(f):i for i,f in enumerate(active_feeds)}
    ranges={}
    for f in active_feeds:
        for k,packs in state["checks"].get(uid(f),{}).get("packs",{}).items():
            dest=state.get("series",{}).get(k,{}).get("alias",k)
            ranges.setdefault(dest,set()).update((a,b) for a,b in packs)
        for k,eps in state["checks"].get(uid(f),{}).get("episodes",{}).items():
            dest=state.get("series",{}).get(k,{}).get("alias",k)
            visible.setdefault(dest,set()).update(eps)
            show_feeds.setdefault(dest,set()).add(uid(f))
    out=[]
    aliases={}
    for k,v in state.get("series",{}).items():
        if v.get("alias"):
            aliases.setdefault(v["alias"],[]).append(dict(id=k,name=v["name"],season=v["season"]))
    attached={}
    for feed in combined(params,state):
        for digest,row in state["checks"].get(uid(feed),{}).get("unknown",{}).items():
            dest=state.get("assignments",{}).get(digest)
            if dest and dest!="ignore":
                attached.setdefault(state["series"].get(dest,{}).get("alias",dest),{})[digest]=row["title"]
    for k,show in state.get("series",{}).items():
        if show.get("alias"):
            continue
        show=dict(show,auto_stop=params.get("auto_stop",True))
        show["poster"]=mikan.cover(show.get("poster")) or animehub.cover(show.get("poster"))
        show["hasRss"]=any(s.get("sid")==k and s.get("custom_rss") for s in state["sources"].values())
        show["rangeHold"]=long_hold(show)
        show["orphan"]=not refs.get(k)
        if not show_feeds.get(k):
            show["source_off"]=True
        show["canCover"]=bool(show.get("bangumi") or show.get("mikan_hash"))
        if show.get("official"):
            show["name"]=show["official"]
        show["verified"]=params.get("inventory",True) and follow.verified(show)
        show["stockRequired"]=params.get("inventory",True)
        summary=show.pop("stock_summary",None)
        if (summary and show["stockRequired"] and summary["key"]==follow.identity(show)
                and 0<=time.time()-summary["at"]<21600 and (not state.get("library") or summary["server"]==state["library"])):
            show["summaryMissing"]=summary["count"]
        last=show.pop("last_stock",None)
        if show["stockRequired"] and not show["verified"]:
            if show.get("stock_ok") and show.get("stock_key")==follow.identity(show):
                last=dict(key=show["stock_key"],server=show.get("stock_server"),at=show.get("synced"),
                          count=len(show.get("inventory",[])),missing=show.get("stock_missing",[]),
                          known=show.get("stock_reason")!="缺号字段待核实")
            if last and last["key"]==follow.identity(show) and (not state.get("library") or last["server"]==state["library"]):
                show["previousStock"]={k:last[k] for k in ("at","count","missing","known")}
        if not show["verified"]:
            show.pop("inventory",None)
        trace=verified.get(k,{})
        library=set(show.get("inventory",[])) if show["verified"] else set()
        organized=trace.get("library",set())-library
        progress_saved=organized|set(show.get("inventory",[]))
        show["inventory"]=sorted(library)
        if show["verified"] and follow.missing(show)-set(show.get("owned",[])):show["auto_stop"]=False
        finish=chase.apply_finish(show,time.time()) if show["verified"] else dict(state="tracking")
        if finish["state"] in ("collected_waiting","resumed"):show["auto_stop"]=False
        progress=series.progress(show,done.get(k,set()))
        progress["finishState"]=finish["state"]
        if show.get("source_off"):progress["stopped"]=True
        progress["tracking"]=tracking_state(show) if show["stockRequired"] else ""
        progress["issues"]={str(ep):phase for ep,phase in issues.get(k,{}).items() if ep not in progress["confirmed"]}
        progress["library"]=sorted(library)
        progress["organized"]=sorted(organized)
        progress["downloaded"]=sorted(trace.get("downloaded",set())-library)
        progress["processing"]=sorted(trace.get("processing",set())-library)
        progress["unconfirmed"]=sorted(set(progress["sent"])-set(progress["confirmed"])-set(progress["downloaded"])-set(progress["processing"]))
        progress["pending_check"]=[ep for sid,ep in held if sid==k]
        waiting=set(progress["processing"])|set(progress["downloaded"])|progress_saved|set(progress["sent"])|set(progress["pending_check"])
        progress["queuedEpisodes"]=sorted(queued.get(k,set())-waiting-set(progress["confirmed"]))
        waiting.update(progress["queuedEpisodes"])
        progress["gaps"]=sorted(set(progress["gaps"])-waiting)
        progress["by_disk"]={disk:sorted(idx[k]) for disk,idx in disks.items() if idx.get(k)}
        selected=params.get("_targets") or [params.get("target")]
        if params.get("_auto"):
            selected=[state.get("auto_disk")]
        destinations={disk for fid in show_feeds.get(k,()) for disk in (state.get("rules",{}).get(fid,{}).get("targets") or selected) if disk in DRIVES}
        if show.get("disk_override"):
            destinations &= {show["disk_override"]}
        progress["disk_gaps"]={disk:sorted(set(series.progress(dict(show,inventory=[]),set())["gaps"])-set(disks.get(disk,{}).get(k,()))) for disk in destinations}
        if len(destinations)>1:
            progress["gaps"]=sorted(set().union(*(set(g)-set(disks.get(disk,{}).get(k,())) for disk,g in progress["disk_gaps"].items()))-set(progress["pending_check"])-set(show.get("inventory",[])))
        if show["stockRequired"]:
            progress["stockGaps"]=sorted(follow.stock_gaps(show))
            progress["officialCount"]=len(official_aired(show))
            if progress["stockGaps"] or show.get("stock_reason")=="缺号字段待核实":progress["complete"]=False
            progress["gaps"]=sorted(follow.missing(show)-waiting-set(show.get("ignored",[]))-set(progress["confirmed"]))
            for disk in progress["disk_gaps"]:
                progress["disk_gaps"][disk]=list(progress["gaps"])
        progress["retainedEpisodes"]=sorted(n for sid,n in retained if sid==k)
        for disk,gaps in progress["disk_gaps"].items():
            progress["disk_gaps"][disk]=[n for n in gaps if n not in progress["retainedEpisodes"]]
        busy=set(progress["retainedEpisodes"]+progress["processing"]+progress["downloaded"]+progress["pending_check"]+progress["organized"]+progress["queuedEpisodes"])
        progress["gaps"]=[n for n in progress["gaps"] if n not in busy and not future_episode(show,n) and allowed_episode(show,n)]
        # 等待落地：已转存未入库存且在 2 小时宽限内标等待、不算缺口；超宽限挂回缺口。
        landed=chase.landing(show.get("sent_at",{}),library|set(show.get("owned",[])),time.time())
        progress["waitingLanding"]=sorted(ep for ep in landed["waiting"] if ep not in busy and ep not in progress["confirmed"])
        progress["chaseOverdue"]=[]
        if show["stockRequired"] and show["verified"]:
            overdue=[n for n in landed["overdue"] if n in follow.missing(show) and n not in busy
                     and n not in progress["confirmed"] and not future_episode(show,n) and allowed_episode(show,n)]
            progress["chaseOverdue"]=overdue
            progress["gaps"]=sorted(set(progress["gaps"])|set(overdue))
        rows=index.get(k,{})
        found={v["ep"] for v in rows.values()} if rows else visible.get(k,set())
        eligible={v["ep"] for v in rows.values() if v["eligible"]} if rows else found
        available=sorted(set(progress["gaps"]) & eligible) if not progress["stopped"] else []
        if show.get("offset",0)<0:
            progress["gaps"]=[n for n in progress["gaps"] if n+show["offset"]>0]
            available=[n for n in available if n+show["offset"]>0]
        if show["stockRequired"] and not show["verified"]:
            # 没有匹配的库存不能作为自动转存依据，仅展示按最新集号估算的缺口。
            if (show.get("stock_reason") in ("本季暂无入库集号","库存中暂无唯一匹配","库存中未找到该编号")
                    and not show.get("previousStock") and "summaryMissing" not in show
                    and not show.get("offset") and not long_hold(show) and not show.get("ambiguous")):
                end=min(show.get("total") or 999,max(show.get("latest",0),show.get("aired",0)))
                if end:
                    progress["estimatedMissing"]=sum(n not in progress["confirmed"] and not future_episode(show,n)
                                                     for n in range(1,end+1))
            progress["gaps"]=[]
            available=[]
        packs=sorted(ranges.get(k,()))
        progress.update(packs=[f"{a}–{b}" for a,b in packs[:8]],found=len(found),resources=len(rows),suitable=len(eligible),lanes=notes.get(k,[])[:12],
                        stale=bool(rows and not show_feeds.get(k)) or any(state["checks"].get(fid,{}).get("error") for fid in show_feeds.get(k,())))
        feeds=sorted(show_feeds.get(k,()),key=feed_order.__getitem__)
        next_checks=[]
        for fid in feeds:
            info=state["checks"].get(fid,{})
            source=state["sources"].get(fid,{})
            if info.get("retry_due"):next_checks.append(info["retry_due"])
            elif source.get("retry_at"):next_checks.append(source["retry_at"])
            elif info.get("completed"):next_checks.append(check_due(info["completed"],show,interval(params)))
        progress["chase"]=chase.card_badges({**show,**progress},next_check=min(next_checks,default=None))
        progress["savePath"]=resolve_save_path(state,show)
        out.append(dict(id=k,feeds=feeds,attached=list(attached.get(k,{}).values())[:20],aliases=aliases.get(k,[])[:40],**show,**progress,available=available,repair=k in state.get("repair",[])))
    return out


def manage(action,payload,context,state,params):
    key=payload.get("id","")
    book=state.setdefault("series",{})
    if action in ("providers","connect","disconnect"):
        path=Path(context["data_dir"])/"connection.json"
        config={"enabled":False}
        if action=="disconnect":
            if params.get("_legacy_token"):
                config.update(token=params["token"],port=params.get("api_port",""))
            state.pop("auto_disk",None)
            save_state(state,context)
        if action!="disconnect":
            cand=dict(params)
            if payload.get("token","").strip():
                cand.update(token=payload["token"].strip(),api_port=payload.get("port","").strip())
            available=drives(media_get(cand,7)("/api/media/providers"))
            if not available:
                raise ValueError("接口未返回网盘配置，请检查本体版本和影视探索设置")
            if action=="providers":
                return dict(drives=available)
            targets=payload.get("targets",[payload.get("target")])
            if not isinstance(targets,list) or not targets or not set(targets)<={v["id"] for v in available if v["ready"]}:
                raise ValueError("请在本体配置网盘和目录后重新读取")
            config=dict(enabled=True,targets=list(dict.fromkeys(targets)),target=targets[0])
            if cand.get("_legacy_token") or payload.get("token","").strip():
                config.update(token=credentials(cand)[1],port=cand.get("api_port",""))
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
            held=db.execute("SELECT id FROM jobs WHERE ticket=? AND status='hold'",(ticket,)).fetchone()
            if held and reconcile.tasks(context,[held[0]]):
                raise ValueError("已有中转记录，请在任务中心核对下载状态")
            if db.execute("UPDATE jobs SET status='queue',ticket=NULL WHERE ticket=? AND status='hold'",(ticket,)).rowcount!=1:
                raise ValueError("该编号已处理或已失效")
        return {"queued":True}
    if action in ("rules","scan"):
        if action=="scan" and key not in {uid(f) for f in combined(params,state)}:
            raise ValueError("请先启用该订阅")
        if action=="rules":
            ids=payload.get("ids",[key])
            valid=set(state["sources"])|{uid(f) for f in manual(params)}
            if not isinstance(ids,list) or not 1<=len(ids)<=100 or not all(isinstance(k,str) and k in valid for k in ids):
                raise ValueError("订阅已变更，请刷新")
            rule={k:str(payload.get(k,"")).strip()[:500] for k in ("include","exclude","groups","quality","subtitle")}
            if rule["quality"] not in ("","auto","2160","1440","1080","720") or rule["subtitle"] not in ("","sc","tc","both","any"):
                raise ValueError("请选择分辨率")
            targets=payload.get("targets",[])
            if not isinstance(targets,list) or not set(targets)<=set(params.get("_targets",[params.get("target")])):
                raise ValueError("请先在保存位置选择对应网盘")
            rule["targets"]=list(dict.fromkeys(targets))
            rule.update(animehub.preferences(payload.get("advanced",{})))
            if "sites" in payload:
                sites=payload["sites"]
                if not isinstance(sites,list) or any(not isinstance(h,str) or h not in hub_sites(state) for h in sites):
                    raise ValueError("资源站已变更，请刷新")
                rule["sites"]=list(dict.fromkeys(sites))
            for name in ("min_mb","max_mb"):
                value=str(payload.get(name,"")).strip()
                if value and not value.isdecimal():raise ValueError("体积请填正整数或留空")
                if value and not 0<int(value)<=10000000:raise ValueError("体积超出范围")
                rule[name]=value
            if rule["max_mb"] and int(rule["min_mb"] or 0)>int(rule["max_mb"]):raise ValueError("最大体积低于最小体积")
            if payload.get("preview"):
                cfg=defaults()
                cfg.update(params)
                options=dict(cfg,**{k:v for k,v in rule.items() if v!=""})
                rows=[]
                for k in ids:
                    for title in state["checks"].get(k,{}).get("recent",[])[:10]:
                        score,_,why=follow.evaluate(title,options)
                        if not series.allowed(title,cfg) or not series.allowed(title,rule):why="关键词不匹配"
                        elif score is not None:why="符合 · "+why
                        rows.append([title,why])
                        if len(rows)>=20:break
                    if len(rows)>=20:break
                return dict(rows=rows)
            for k in ids:
                state["checks"].get(k,{}).pop("preview",None)
                saved=state.setdefault("rules",{})
                previous=saved.get(k,{})
                saved[k]=dict(rule)
                if "sites" not in payload and previous.get("sites"):saved[k]["sites"]=previous["sites"]
            save_state(state,context)
            return dict(changedRules=ids,rule=rule) if payload.get("brief") else dashboard(params,state,context)
        else:
            try:
                result=execute(dict(params,active=False,_only=key,_force_search=payload.get("forceSearch") is True,_prechecked=payload.get("prechecked") is True),context,state)
                if payload.get("brief") is True:
                    with closing(catalog(context)) as db:
                        pending=sum(1 for _ in due_lanes(db,key,book))+sum(1 for _ in pending_mikan_titles(state,key))
                        failed=db.execute("SELECT count(*) FROM lanes WHERE feed=? AND active AND failed>0",(key,)).fetchone()[0]
                    return dict(cards=[dict(id=key,pending=pending,failedHistory=failed)],skipped=result.get("skipped",[]))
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
                show["separate"]=True
            else:
                if dest==key or dest not in book or book[dest].get("alias") or any(x.get("alias")==key for x in book.values()):
                    raise ValueError("请选择另一张主卡片，归并前先解除已有的从属关系")
                show["alias"]=dest
                book[dest]["latest"]=max(show["latest"],book[dest]["latest"])
        elif action=="season":
            if "advanced" in payload:
                show["advanced"]=animehub.preferences(payload["advanced"])
            if "rss" in payload or payload.get("clear_rss"):
                source=next((s for s in state["sources"].values() if s.get("sid")==key and s.get("mid")),None)
                if source and payload.get("clear_rss"):source.pop("custom_rss",None)
                elif source and payload.get("rss"):
                    url=feed_url(payload["rss"].strip())
                    if len(url)>1500 or personal(url) or urlsplit(url).scheme!="https":
                        raise ValueError("单番来源仅支持普通 HTTPS RSS")
                    source["custom_rss"]=url
            target=str(payload.get("target_season") or show["season"])
            offset=str(payload.get("offset") or 0)
            if not re.fullmatch(r"[1-9][0-9]?",target) or not re.fullmatch(r"-?[0-9]{1,3}",offset):
                raise ValueError("目标季请填 1 至 99，集数偏移请填整数")
            if (int(target),int(offset))!=(show.get("target_season",show["season"]),show.get("offset",0)):
                for field in ("stock_ok","inventory","inventory_time","aired","next_air","attempt"):
                    show.pop(field,None)
                show.update(target_season=int(target),offset=int(offset))
            total=str(payload.get("total") or 0)
            if not re.fullmatch(r"[0-9]{1,3}",total):
                raise ValueError("总集数请填 1 至 999，未知请留空")
            owned=series.parse_owned(str(payload.get("owned","")))
            if int(total) and max(owned,default=0)>int(total):
                raise ValueError("已拥有集数超过总集数")
            quality=payload.get("quality",show.get("quality",""))
            if quality not in ("","auto","1080","1440","2160","720"):
                raise ValueError("请重新选择画质")
            if "first_ep" in payload:
                first,last=str(payload["first_ep"] or 1),str(payload.get("last_ep") or 0)
                if not re.fullmatch("[1-9][0-9]{0,2}",first) or not re.fullmatch("[0-9]{1,3}",last) or (int(last) and int(first)>int(last)):
                    raise ValueError("追番范围应为 1 至 999，结束集不能小于起始集")
                fallback=payload.get("fallback","")
                locked=payload.get("locked_group","")
                sub_order=payload.get("sub_order","")
                if sub_order not in ("","sc","tc","both"):raise ValueError("请核对备用字幕")
                show["sub_order"]=sub_order
                if fallback not in ("","720","2160") or not isinstance(locked,str) or len(locked)>60:raise ValueError("请核对选源偏好")
                show.update(first_ep=int(first),last_ep=int(last),range_ok=payload.get("range_ok") is True,
                            locked_group=locked,fallback=fallback)
            show.update(subtitle=payload.get("subtitle",show.get("subtitle","")),preferred=str(payload.get("preferred",show.get("preferred","")))[:300],quality=quality)
            show.update(total=int(total),manual_total=bool(int(total)) and (int(total)!=show.get("total") or bool(show.get("manual_total"))),owned=owned,
                        stop=payload.get("stop") is True,auto=payload.get("auto") is True,
                        ended=payload.get("ended") is True)
        elif action=="repair":
            item=next(v for v in wall(state,params,context) if v["id"]==key)
            if item["stopped"] or not item["available"]:
                raise ValueError("已停追或当前订阅没有可补集数")
            if key not in state.setdefault("repair",[]):
                state["repair"].append(key)
        elif action=="lookup":
            query=series.norm(series.lookup_name(str(payload.get("name") or show["name"])[:100]))
            if not query:raise ValueError("请输入片名")
            timer=_batch_deadline.set(time.monotonic()+9)
            try:
                hits=follow.candidates(media_get(params,3),query,state.get("library",""),time.monotonic()+7)
            finally:_batch_deadline.reset(timer)
            state["stock_matches"]={key:hits}
            save_state(state,context)
            return {"items":hits}
        elif action=="match":
            item=next((x for x in state.get("stock_matches",{}).get(key,[]) if x["tmdb"]==payload.get("tmdb")),None)
            if not item:raise ValueError("请重新搜索库存")
            state.pop("stock_matches",None)
            state.pop("inventory_cache",None)
            for field in ("stock_ok","inventory","inventory_time","aired","next_air","stock_reason"):
                show.pop(field,None)
            if not show.get("manual_total"):show.pop("total",None)
            show.update(tmdb=item["tmdb"],tmdb_title=item["title"],year=item["year"])
            show["manual_match"]=True
    save_state(state,context)
    return dashboard(params,state,context)

