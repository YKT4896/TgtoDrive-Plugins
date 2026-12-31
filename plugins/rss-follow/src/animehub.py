"""公开番剧资料与搜索站点。资源地址和 TTD 凭据不进入资料缓存。"""
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit, quote, parse_qs

API = "https://api.bgm.tv"
DATA = "https://cdn.jsdelivr.net/gh/bangumi-data/bangumi-data@master/data/items/"
ERRORS = (RuntimeError, ValueError, KeyError, TypeError, AttributeError, IndexError, RecursionError)
CST = timezone(timedelta(hours=8))


def parallel(fn, jobs, workers=4):
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(copy_context().run, fn, job) for job in jobs]
        return [f.result() for f in futures]


PRESETS = {
    "daily": dict(quality="1080", subtitle="sc", mode="smart", video_codec="H265",subtype="hard",skip_raw=True),
    "fast": dict(mode="smart",_fast=True),
    "quality": dict(quality="2160", video_codec="H265", mode="smart"),
    "small": dict(quality="720", mode="smart", _small=True),
}
OPTIONS = {
    "video_codec": ("H265","H264","AV1","any"),
    "subtype": ("hard","soft","external","any"),
    "dual": ("sj","tj","any"),
    "mode": ("smart","strict","wait"),
    "hours": ("6","12","24","48","72"),
}


def preferences(values):
    if not isinstance(values,dict) or not all(isinstance(v,str) for v in values.values()) or set(values)-set(OPTIONS)-{"pattern","ladder"}:
        raise ValueError("无效的选源偏好")
    for key,options in OPTIONS.items():
        if values.get(key) and values[key] not in options:
            raise ValueError("请重新选择编码、字幕和等待策略")
    pattern=values.get("pattern","")
    if pattern:
        # 限制重复量词，避免对资源标题进行高成本回溯。
        if (not isinstance(pattern,str) or len(pattern)>96 or re.search(r"[(){}]|\\[1-9]",pattern)
                or len(re.findall(r"(?<!\\)[*+?]",pattern))>2):
            raise ValueError("排除正则不支持分组、花括号或超过两个量词")
        try:re.compile(pattern,re.I)
        except re.error:raise ValueError("排除正则格式错误") from None
    if values.get("ladder"):
        parts=values["ladder"].split(",")
        if len(parts)!=len(set(parts)) or set(parts)-{"2160","1440","1080","720","480"}:
            raise ValueError("备用画质请用英文逗号分隔，不能重复")
    return {k:v for k,v in values.items() if v}


def number(value):
    return bool(re.fullmatch("[1-9][0-9]{0,9}", str(value)))


def cover(value):
    if not isinstance(value, str):
        return ""
    # Bangumi 旧版日历返回 HTTP，统一转为 HTTPS 后再校验域名和路径。
    if value.startswith("http://lain.bgm.tv/"):
        value = "https://" + value[7:]
    return value if re.fullmatch(
        r"https://lain\.bgm\.tv/(?:r/[1-9][0-9]{1,3}/)?pic/cover/[\w/-]+\.(?:jpg|jpeg|png|webp)", value, re.I) else ""


def cache(db, key, get, ttl=3600):
    db.execute("CREATE TABLE IF NOT EXISTS public_cache (key TEXT PRIMARY KEY, stamp REAL, data TEXT)")
    row = db.execute("SELECT stamp,data FROM public_cache WHERE key=?", (key,)).fetchone()
    if row and time.time()-row[0] < ttl:
        return json.loads(row[1]), ""
    try:
        result = get()
    except ERRORS:
        if row:
            return json.loads(row[1]), "资料更新失败，显示上次缓存"
        raise RuntimeError("公开资料暂不可用，请检查代理或改用蜜柑") from None
    db.execute("INSERT OR REPLACE INTO public_cache VALUES(?,?,?)",
               (key, time.time(), json.dumps(result, ensure_ascii=False)))
    db.execute("DELETE FROM public_cache WHERE key IN (SELECT key FROM public_cache ORDER BY stamp DESC LIMIT -1 OFFSET 160)")
    return result, ""


def card(item, day=0):
    bid = str(item["id"])
    if not number(bid) or item.get("type", 2) != 2:
        return None
    name = (item.get("name_cn") or item.get("name") or "").strip()[:120]
    if not name:
        return None
    images = item.get("images") or {}
    score = (item.get("rating") or {}).get("score")
    air = str(item.get("date") or item.get("air_date") or "")[:10]
    return dict(mid="b"+bid, bgm=bid, name=name, original=(item.get("name") or "")[:120],
                poster=next((url for size in ("common","medium","large","small","grid") if (url:=cover(images.get(size)))),""),
                weekday="星期"+"一二三四五六日"[day-1] if day in range(1,8) else "",
                date=air, aliases=[], score=str(score)[:5] if score else "")


def month(raw):
    rows = {}
    for item in json.loads(raw):
        sites = {s["site"]: str(s.get("id","")) for s in item.get("sites",[]) if isinstance(s,dict) and s.get("site")}
        bid = sites.get("bangumi")
        if not number(bid) or item.get("type") not in ("tv","web","ova","movie"):
            continue
        aliases = item.get("titleTranslate") or {}
        names = [name[:120] for lang in ("zh-Hans","zh-Hant","en") for name in aliases.get(lang,[]) if isinstance(name,str)]
        original = item["title"][:120]
        try:
            start = datetime.fromisoformat(item["begin"]).astimezone(CST)
        except ERRORS:
            continue
        entry = card(dict(id=bid, name=original, name_cn=next(iter(names),original), date=start.date()), start.isoweekday())
        if not entry:
            continue
        entry.update(aliases=names[:12], air=start.isoformat()[:19])
        if number(sites.get("mikan")):
            entry["mikan"] = sites["mikan"]
        rows[bid] = entry
    return rows


def mapped(db, item, fetch):
    when = item.get("date","")
    if re.fullmatch(r"20\d\d-\d\d-\d\d", when):
        try:
            date = datetime.fromisoformat(when)
        except ValueError:
            return item
        months = [date]
        if date.day < 4 or date.day > 27:
            months.append(date+timedelta(days=-4 if date.day < 4 else 4))
        for dt in months:
            path = dt.strftime("%Y/%m.json")
            try:
                rows,_ = cache(db, path, lambda: month(fetch(DATA+path)), 86400)
            except RuntimeError:
                continue
            match = rows.get(item["bgm"])
            if match and abs((datetime.fromisoformat(match["date"])-date).days) <= 7:
                for key in ("air","weekday","mikan","aliases"):
                    if match.get(key):
                        item[key] = match[key]
                break
    item["aliases"] = list(dict.fromkeys([item.get("original",""),*item["aliases"]]))
    return item


def listing(fetch, query, quarter):
    if query:
        result = json.loads(fetch(API+"/v0/search/subjects?limit=50",dict(keyword=query,filter=dict(type=[2],nsfw=False))))
        return [x for row in result["data"] if (x:=card(row))]
    if quarter:
        year = quarter[:4]
        first = "冬春夏秋".index(quarter[-1])*3+1
        def load(m):
            try:
                return list(month(fetch(DATA+f"{year}/{m:02}.json")).values())
            except ERRORS:
                return None
        months = parallel(load,range(first,first+3))
        if None in months:
            raise RuntimeError("季度数据不完整")
        return list({x["mid"]:x for rows in months for x in rows}.values())
    days = json.loads(fetch(API+"/calendar"))
    return [x for day in days for row in day["items"] if (x:=card(row,day["weekday"]["id"]))]


def detail(bid, fetch):
    url = API+"/v0/subjects/"+bid
    data = json.loads(fetch(url))
    item = card(data)
    if not item or item["bgm"] != bid:
        raise ValueError("编号不符")
    item.update(description=(data.get("summary") or "")[:1200],start=item["date"],
                total=data.get("total_episodes") or data.get("eps") or "", related=[])
    try:
        for row in json.loads(fetch(url+"/subjects")):
            if row.get("type")==2 and number(row.get("id")):
                item["related"].append(dict(name=(row.get("name_cn") or row.get("name") or "")[:60],
                                            relation=str(row.get("relation") or "关联")[:12]))
            if len(item["related"])>=8:
                break
    except ERRORS:
        pass
    return item


PATTERNS = ("/topics/rss/rss.xml?keyword={keyword}", "/rss/magnets.xml?q={keyword}",
            "/rss/search/{keyword}", "/rss-{keyword}.xml", "/.xml?term={keyword}",
            "/?page=rss&q={keyword}&c=1_0&f=0", "/rss.xml?keyword={keyword}")
HOSTS = {"dmhy.org":0, "anibt.com":1, "bangumi.moe":2, "kisssub.org":3,
         "acgnx.se":6, "acgnx.net":6, "acg.rip":4, "nyaa.si":5}
MIKAN = "mikanani.me"


def site_input(value):
    if not isinstance(value,str):raise ValueError("请填写站点地址")
    value = value.strip()
    u = urlsplit(value if "://" in value else "https://"+value)
    host = u.hostname or ""
    if (u.scheme not in ("http","https") or u.username is not None or u.port not in (None,443,80)
            or not re.fullmatch(r"(?:[a-z0-9-]+\.)+[a-z]{2,24}", host)
            or host.endswith((".local",".internal",".localhost"))
            or any(host==d or host.endswith("."+d) for d in ("tmdb.org","themoviedb.org"))
            or re.search(r"[\s\\]",value) or len(value)>600):
        raise ValueError("请填写公开资源站官网域名，勿带账号和端口")
    if host in (MIKAN,"www."+MIKAN,"mikanime.tv"):
        return MIKAN, ["/RSS/Classic"]
    query = parse_qs(u.query,keep_blank_values=True)
    path = u.path
    for i,pattern in enumerate(PATTERNS):
        base = urlsplit(pattern)
        if (path == base.path and query.keys() >= parse_qs(base.query).keys() and base.query
                and (i!=5 or query.get("page")==["rss"])) or (not base.query and
                re.fullmatch(re.escape(base.path).replace(re.escape("{keyword}"),"[^/]+"),path)):
            return host,[pattern]
    if host=="dmhy.org":host="share.dmhy.org"
    best = next((i for d,i in HOSTS.items() if host==d or host.endswith("."+d)),None)
    return host,sorted(PATTERNS,key=lambda p:p!=(PATTERNS[best] if best is not None else ""))


def probe(host, paths, get):
    def attempt(path):
        for word in ("芙莉莲","Frieren","柯南") if host!=MIKAN else ("",):
            try:
                rows = get("https://"+host+path.replace("{keyword}",quote(word)))
                count = sum(any(k=="磁力" for k,_ in links.values()) for _,links,_ in rows)
                if count:
                    return path,count
            except ERRORS+(OSError,):
                break
        return None
    for group in (paths[:1],paths[1:]):
        if group:
            hit = next((r for r in parallel(attempt,group,6) if r),None)
            if hit:
                return hit
    raise ValueError("未找到含有效磁链的搜索源，请检查网络、重试或添加备用 RSS")


def search_url(site, show):
    path = site["path"]
    if site["host"]==MIKAN:
        if number(show.get("bangumi")):
            return "https://"+MIKAN+"/RSS/Bangumi?bangumiId="+show["bangumi"]
        path = "/RSS/Search?searchstr={keyword}"
    word = (show.get("original") if "page=rss" in path else "") or show.get("official") or show["name"]
    return "https://"+site["host"]+path.replace("{keyword}",quote(word,safe=""))
