"""独立的选片规则及只读 TTD 数据适配。"""
import json
import re
import time
import unicodedata
from urllib.parse import quote, urlencode

import series

FIELDS=("quality","subtitle","subtype","voice","dual","groups","mode","hours","group_only",
        "same_group","blacklist","video_codec","dynamic_range","bit_depth","source_type",
        "min_mb","max_mb","revision","skip_extra","skip_raw")
ERRORS=(RuntimeError,ValueError,KeyError,TypeError,AttributeError,IndexError)


def words(value):
    return [x.strip().casefold() for x in re.split(r"[,，\n]",value or "") if x.strip()]


def group(title):
    m=series.GROUP.match(title.replace("【","[").replace("】","]"))
    return m[1] if m and not re.search(r"^\d+月|新番|^\d+$",m[1]) else ""


def group_rank(title,groups):
    text=title.casefold()
    return next((len(groups)-n for n,w in enumerate(groups) if w in text),0)


def size(title):
    m=re.search(r"(?i)(\d+(?:\.\d+)?)\s*([gm])i?b\b",title)
    return float(m[1])*(1024 if m[2].lower()=="g" else 1) if m else 0


def specs(title):
    t=unicodedata.normalize("NFKC",title).casefold()
    def has(expr):
        return bool(re.search(expr,t))
    sc=has(r"简|簡|chs|zh[-_]?(?:cn|hans)|\bsc\b|gb(?:2312)?\b")
    tc=has(r"繁|cht|zh[-_]?(?:tw|hant)|\btc\b|big5")
    bilingual=has("简日|簡日|繁日|日简|日簡|日繁|双语|雙語|chi.?jpn|chs.?jpn|cht.?jpn")
    res=re.search(r"(?<!\d)(4320|2160|1440|1080|720|480)(?:[pi]|(?!\d))",t)
    q=res[1] if res else "2160" if has(r"\b4k\b|uhd") else ""
    v=re.search(r"(?<![a-z])v([2-9])\b",t)
    bits=re.search(r"(8|10|12)[ -]?bit",t)
    fps=re.search(r"(\d{2,3})\s*fps",t)
    return dict(quality=q,subtitle="both" if sc and tc else "sc" if sc else "tc" if tc else "",
        dual="both" if bilingual and sc and tc else "sj" if bilingual and sc else "tj" if bilingual and tc else "single" if has("单语|單語") else "",
        subtype="soft" if has("内封|內封|softsub|内挂|內掛") else "external" if has("外挂|外掛") else "hard" if has("内嵌|內嵌|内压|內壓|hardsub") else "",
        voice="jp" if has("日语|日語|日配|jpn|日音") else "cn" if has("国语|國語|中配|国配|普通话|mandarin") else "original" if has("原声|原聲") else "",
        video_codec="H265" if has(r"hevc|[hx]\.?265") else "H264" if has(r"avc|[hx]\.?264") else "AV1" if has("av1") else "",
        dynamic_range="Dolby Vision" if has(r"dovi|dolby.?vision|\bdv\b|杜比视界") else "HDR" if has("hdr") else "SDR" if has("sdr") else "",
        bit_depth=bits[1]+"bit" if bits else "",frame_rate=fps[1] if fps else "",
        audio="aac" if has("aac") else "ddp_atmos" if has("atmos") else "ddp" if has("ddp") else "dts" if has("dts") else "lossless_pcm" if has("flac|pcm") else "",
        source_type="BDRip" if has("bdrip|bd-rip") else "BluRay" if has("blu.?ray") else "WEB-DL" if has("web[ .-]?dl") else "",
        revision=int(v[1]) if v else 2 if has("修正|修复|修復") else 1)


def match(k,want,x):
    return want==x or (k in ("subtitle","dual") and x=="both" and want!="single") or (
        k=="voice" and want=="original" and x=="original")


def evaluate(title,r,mb=0,previous=""):
    t=title.casefold()
    if r.get("pattern") and re.search(r["pattern"],title[:140],re.I):
        return None,False,"命中单番排除正则"
    x=specs(title)
    if r.get("locked_group") and group(title).casefold()!=r["locked_group"].casefold():
        return None,False,"与锁定字幕组不符"
    groups=words(r.get("groups"))
    g=group_rank(title,groups)
    if any(w in t for w in words(r.get("blacklist"))):
        return None,False,"命中黑名单"
    if r.get("group_only") and not g:
        return None,False,"不在指定字幕组中"
    if r.get("skip_extra") and (re.search("预告片|花絮|特典|預告片",title) or series.PACK.search(title) or re.search(r"(?i)\bS\d+\s*[-~]\s*S\d+\b|\b(?:NCOP|NCED|CM|PV|TRAILER)\b",title)):
        return None,False,"合集或特典"
    if r.get("skip_raw") and (re.search(r"生肉|无字幕|無字幕|无字版|無字版",t) or (re.search(r"\braws?\b",t) and not (x["subtitle"] or re.search("中字|字幕组|字幕組|内封|内嵌",t)))):
        return None,False,"无字幕资源"
    mb=mb or size(title)
    low,high=float(r.get("min_mb") or 0),float(r.get("max_mb") or 0)
    if (low or high) and (not mb or mb<low or (high and mb>high)):
        return None,False,"体积未知或超出限制"
    strategy=r.get("_strategy",{})
    rules=strategy.get("rules") or {}
    ranks=[]
    for field in strategy.get("order",[]):
        item=rules.get(field,{})
        if not item.get("enabled") or field not in (*x,"resolution","file_size","release_version"):
            continue
        options=[str(v).lower() for v in item.get("priorities",[])]
        val=str(x.get(field,"")).lower()
        if field=="resolution":
            val=x["quality"]+"p"
        if field=="source_type":
            val={"web-dl":"web_dl","bdrip":"bluray"}.get(val,val)
            if "remux" in t:val="uhd_remux" if "uhd" in t else "remux"
            elif "webrip" in t:val="web_rip"
            elif "hdtv" in t:val="hdtv"
            elif val=="bluray" and "uhd" in t:val="uhd_bluray"
        if field=="dynamic_range":
            if val=="dolby vision":val="dovi"
            elif re.search(r"hdr10(?:\+|plus)",t):val="hdr10_plus"
            elif "hdr10" in t:val="hdr10"
        if field=="resolution" and x["quality"]=="480":val="sd"
        if field=="release_version":
            ranks.append(-x["revision"] if options[:1]==["older"] else x["revision"])
        elif field=="file_size":
            ranks.append(mb if mb and "smaller" not in options[:1] else -mb)
        else:
            ranks.append(len(options)-options.index(val) if val in options else 0)
    hits=[]
    ok=not groups or bool(g)
    for k in ("subtitle","dual","quality","subtype","voice","video_codec","dynamic_range","bit_depth","source_type"):
        want=r.get(k)
        if k=="dual" and ((want=="sj" and r.get("subtitle")=="tc") or (want=="tj" and r.get("subtitle")=="sc")):
            want="any"
        if k=="quality" and want=="ttd" and not rules.get("resolution",{}).get("enabled"):
            want="1080"
        if k=="quality" and want=="auto":
            hits.append(int(x[k] or 0))
        elif want in (None,"","any","ttd"):
            hits.append(0)
        else:
            hit=match(k,want,x[k])
            if k=="subtype" and want=="hard" and x[k]=="soft" and r.get("mode")=="smart":hit=True
            ok &= hit
            hits.append(2 if hit else 1 if x[k] and k=="subtitle" else 0)
    if not ok and r.get("mode")=="strict":
        return None,False,"未满足严格偏好"
    same=int(bool(previous and r.get("same_group") and group(title)==previous))
    # 用户选择降级顺序时，先比较字幕档位，再比较画质，最后比较同档的组与版本。
    if r.get("fallback") or r.get("ladder") or r.get("quality")=="1080":
        order=list(dict.fromkeys([r.get("quality"),*r.get("ladder","").split(","),r.get("fallback") or "720","1080","720","2160","1440","480"]))
        q=x["quality"]
        tier=len(order)-order.index(q) if q and q in order else 0
        if r.get("quality")=="auto":tier=int(q or 0)
        g=(hits[0],tier,g)
    else:g=(0,0,g)
    if r.get("sub_order"):
        backup=match("subtitle",r["sub_order"],x["subtitle"])
        g=(hits[0]*2+int(backup and hits[0]<2),*g[1:])
    score=(*g,*hits,same,x["revision"] if r.get("revision") else 0,*ranks,int(x["quality"] or 0))
    if r.get("_small"):score+=(-mb if mb else -1e9,)
    summary=" · ".join(v for v in [group(title),x["quality"]+"P" if x["quality"] else "",
        {"both":"简繁","sc":"简体","tc":"繁体"}.get(x["subtitle"]),x["video_codec"]] if v)
    return score,ok,summary or "可用候选"


def operation_delay(field):
    """仅接受 115 影视整理的秒值。忽略音乐、其他网盘、扫描频率和毫秒配置。"""
    key=str(field.get("key","")).upper()
    if not re.fullmatch(r"ENV_115_ORGANIZE_[A-Z0-9_]+",key):return None
    if re.search(r"(^|_)(MUSIC|SCAN|POLL|STRM|MS|MILLISECONDS?|MINUTES?)(_|$)",key):return None
    label=str(field.get("label") or field.get("title") or field.get("name") or "")
    label=re.sub(r"\s+","",label).replace("（","(").replace("）",")")
    if label and label not in ("操作延时","操作延时(秒)","操作延迟","操作延迟(秒)"):return None
    if not label and not re.fullmatch(r"ENV_115_ORGANIZE_(OPERATION|ACTION|OP)_DELAY(_SECONDS?)?",key):return None
    if str(field.get("unit","")).strip().lower() not in ("","秒","s","sec","second","seconds"):return None
    raw=str(field.get("value","")).strip()
    if not re.fullmatch(r"[0-9]{1,5}(?:\.[0-9]{1,9})?",raw):return None
    value=float(raw)
    return value if 0<value<=86400 else None


def organize_settings(get):
    found={}
    delays=[]
    keys={"ENV_"+k.upper()+"_ORGANIZE_WASH_STRATEGY_JSON":k for k in ("115","123","guangya")}
    def walk(o):
        if isinstance(o,list):
            for v in o:
                walk(v)
        if isinstance(o,dict):
            if "key" in o:
                gap=operation_delay(o)
                if gap:delays.append(gap)
            for name,raw in o.items():
                if isinstance(name,str) and name.startswith("ENV_115_ORGANIZE_") and not isinstance(raw,(dict,list)):
                    gap=operation_delay(dict(key=name,value=raw))
                    if gap:delays.append(gap)
            for name,k in keys.items():
                value=o.get("value") if o.get("key")==name else o.get(name)
                if not value:
                    continue
                try:
                    data=json.loads(value) if isinstance(value,str) else value
                    if isinstance(data.get("order"),list) and isinstance(data.get("rules"),dict):
                        if all(isinstance(v,str) for v in data["order"]) and all(isinstance(v,dict) and isinstance(v.get("priorities",[]),list) for v in data["rules"].values()):
                            found[k]=data
                except ERRORS:
                    pass
            for v in o.values():
                if isinstance(v,(dict,list)):
                    walk(v)
    try:
        walk(get("/api/env"))
    except ERRORS+(OSError,):
        return {},2
    return found,max([2,*delays])


def strategies(get):
    return organize_settings(get)[0]


def servers(get):
    data=get("/api/media/inventory/servers")
    if isinstance(data,dict) and isinstance(data.get("data"),(dict,list)):data=data["data"]
    rows=data if isinstance(data,list) else data.get("servers",data.get("items"))
    if not isinstance(rows,list) or any(not isinstance(r,dict) or not server_id(r) for r in rows):
        raise ValueError("TTD 库存服务器响应格式无法识别")
    return [r for r in rows if isinstance(r,dict) and re.fullmatch(r"[\w-]+",str(r.get("id") or r.get("server_id") or ""))]


def server_id(row):
    return str(row.get("id") or row.get("server_id") or "")


def synced(row):
    from datetime import datetime,timezone,timedelta
    info=row.get("last_successful_sync") or row.get("last_sync") or {}
    if not isinstance(info,dict):
        info={"finished_at":info}
    for value in (row.get("last_success_at"),row.get("last_successful_sync_at"),row.get("last_sync_at"),
                  row.get("last_synced_at"),row.get("synced_at"),info.get("finished_at"),info.get("completed_at")):
        if not value:continue
        try:
            if str(value).replace(".","",1).isdigit():
                ts=float(value)
                return ts/1000 if ts>1e12 else ts
            dt=datetime.fromisoformat(str(value))
            return (dt if dt.tzinfo else dt.replace(tzinfo=timezone(timedelta(hours=8)))).timestamp()
        except (ValueError,OverflowError,OSError):
            continue
    return 0


def identity(show):
    return [str(show.get("tmdb")),show.get("target_season",show.get("season")),show.get("offset",0)]


def verified(show):
    now=time.time()
    return (show.get("stock_ok") is True and 0<=now-show.get("inventory_time",0)<21600
            and 0<=now-show.get("synced",0)<21600
            and show.get("stock_key")==identity(show))


def stock_gaps(show):
    if not verified(show) or "stock_missing" not in show:
        return set()
    result=set(show["stock_missing"])
    if 0<=time.time()-show.get("comparison_at",0)<21600:
        result.update(show.get("official_missing",[]))
    return result-set(show.get("inventory",[]))


def missing(show):
    return set() if show.get("stock_block") else stock_gaps(show)


def numbers(values,offset):
    if not isinstance(values,list) or not all(str(n).isdigit() and 1<=int(n)<=10000 for n in values):
        raise ValueError("库存集号格式不完整")
    return {int(n)-offset for n in values if 1<=int(n)-offset<=999}


class GapFormat(ValueError):
    """只包含固定字段名，不带库存响应原文。"""


def gap_row(data,season):
    # TTD 8.11.1 的 /gaps 返回季数组，旧接口也可能直接返回单季对象。
    if isinstance(data,dict) and "seasons" in data:data=data["seasons"]
    if isinstance(data,list):
        if len(data)==1 and isinstance(data[0],dict):return data[0]
        rows=[r for r in data if isinstance(r,dict) and str(r.get("season",r.get("season_number")))==str(season)]
        if len(rows)!=1:raise GapFormat("季数组未唯一匹配")
        return rows[0]
    if not isinstance(data,dict):raise GapFormat("单季数据类型异常")
    return data


def gap_numbers(row,offset,summary=False):
    result=[]
    for field in ("present","missing"):
        values=row.get(field,row.get(field+"_episodes"))
        if values is None and field=="missing" and not summary and not row.get("missing_count"):
            result.append(None)
            continue
        try:
            parsed=numbers(values,offset)
        except (ValueError,TypeError):
            raise GapFormat(field+" 集号列表异常") from None
        count=row.get(field+"_count")
        if summary or count is not None:
            if type(count)!=int or count!=len(set(map(int,values))):
                raise GapFormat(field+" 数量不符或列表截断")
        result.append(parsed)
    if summary and result[0]&result[1]:raise GapFormat("详情集号冲突")
    return result


def official(detail,season,offset,token,show=None):
    comparison=detail.get("comparison") or {}
    if comparison.get("state")!="success" or comparison.get("inventory_token",token)!=token:
        return set(),0
    ts=synced({"last_sync_at":comparison.get("checked_at")})
    if not 0<=time.time()-ts<21600:return set(),0
    seasons=comparison.get("seasons") or comparison.get("missing_by_season") or {}
    if isinstance(seasons,dict):
        row=seasons.get(str(season))
    elif isinstance(seasons,list):
        row=next((r for r in seasons if str(r.get("season",r.get("season_number")))==str(season)),None)
    else:return set(),0
    if isinstance(row,dict):
        all_numbers=row.get("official_numbers")
        aired=row.get("aired_numbers")
        if isinstance(aired,dict):aired=aired.get(str(season))
        if aired is None:
            grouped=comparison.get("aired_numbers")
            if isinstance(grouped,dict):aired=grouped.get(str(season))
        if row.get("season",row.get("season_number",season)) not in (season,str(season)):return set(),0
        if any(row.get(k) or comparison.get(k) for k in ("unknown_assets","unknown_dates","incomplete","duplicates","season_mismatch")):return set(),0
        if show is not None and isinstance(aired,list) and aired:
            if not all(type(n)==int and 0<n<=10000 for n in aired) or len(set(aired))!=len(aired):return set(),0
            if isinstance(all_numbers,list) and not set(aired)<=set(all_numbers):return set(),0
            day=comparison.get("aired_as_of")
            if day and day!=time.strftime("%Y-%m-%d",time.gmtime(time.time()+28800)):return set(),0
            confirmed=numbers(aired,offset)
            if confirmed and len(confirmed)==len(aired):
                show["official_aired"]=sorted(confirmed)
                return confirmed,ts
        values=row.get("missing",row.get("missing_episodes"))
        if not isinstance(values,list):return set(),0
        if row.get("missing_count") is not None and len(values)!=int(row["missing_count"]):return set(),0
    else:values=row
    return (numbers(values,offset),ts) if values is not None else (set(),0)


def names(show):
    titles=[show.get("name"),show.get("official"),*show.get("mikan_aliases",[])]
    return {series.norm(series.lookup_name(v)) for v in titles if isinstance(v,str) and v.strip()}


def candidates(get,query,selected,deadline):
    choices=[r for r in servers(get) if not selected or server_id(r)==selected]
    if len(choices)!=1:raise ValueError("请先在「核对库存」选择库存服务器")
    root="/api/media/inventory/servers/"+quote(server_id(choices[0]),safe="")
    hits=[]
    token=None
    for page in range(1,501):
        if time.monotonic()>=deadline:raise ValueError("库存查询超时，请稍后重试")
        args=dict(page=page,page_size=100)
        data=get(root+"/works?"+urlencode(args))
        if not token:token=data.get("inventory_token")
        if not token or data.get("inventory_token")!=token or data.get("indexing") or data.get("error"):
            raise ValueError("库存已变化或正在同步，请稍后重试")
        rows=data.get("items",data.get("works"))
        for row in rows:
            item=work(row)
            if item and row.get("status")!="conflict" and any(query in name for name in item["names"]):
                hits.append(dict(tmdb=item["tmdb"],title=item["title"],year=item["year"]))
        pages=(data.get("pagination") or {}).get("pages") or data.get("pages")
        if len(hits)>=30 or (pages and page>=int(pages)) or (not pages and len(rows)<100):break
    return hits[:30]


def work(row):
    tid=str(row.get("tmdb_id",""))
    if not tid.isdigit() or int(tid)<1 or not row.get("key") or row.get("type")=="movie":return
    title=str(row.get("title") or row.get("name") or "")[:120]
    aliases=row.get("aliases") or []
    return dict(tmdb=tid,title=title,year=str(row.get("year") or "")[:4],
                names=sorted(names(dict(name=title,official=row.get("original_title"),
                                        mikan_aliases=aliases if isinstance(aliases,list) else []))))


def season_counts(row):
    # TTD 作品摘要只作展示。没有完整集号时，绝不按数量生成补集任务。
    data=row.get("seasons")
    result={}
    if isinstance(data,list):
        data={str(v.get("season",v.get("season_number"))):v for v in data if isinstance(v,dict)}
    if isinstance(data,dict):
        for key,v in data.items():
            if not isinstance(v,dict) or not str(key).isdigit():continue
            count=v.get("missing_count")
            if count is None:
                a,b=v.get("prefix_missing_count"),v.get("internal_missing_count")
                if type(a)==type(b)==int and min(a,b)>=0:count=a+b
            if type(count)==int and 0<=count<=10000:result[str(key)]=count
    return result


def remember_stock(x):
    if x.get("stock_ok") and x.get("stock_key")==identity(x) and "inventory" in x:
        x["last_stock"]=dict(key=identity(x),server=x.get("stock_server"),at=x.get("synced"),
                             count=len(x["inventory"]),missing=x.get("stock_missing",[]),
                             known=x.get("stock_reason")!="缺号字段待核实")


def diagnosis(stage,exc):
    # 只输出固定标签和状态码，不回显异常中的地址、令牌或响应内容。
    http=re.search(r"HTTP ([1-5][0-9]{2})",str(exc))
    if isinstance(exc,GapFormat):reason=str(exc)
    elif http:reason="HTTP "+http[1]
    elif isinstance(exc,TimeoutError) or "超时" in str(exc) or "时间不足" in str(exc):reason="读取超时"
    elif "4 MiB" in str(exc):reason="响应超过 4 MiB"
    elif isinstance(exc,(RuntimeError,OSError)):reason="接口未返回有效结果"
    else:reason="字段格式异常"
    return stage+" · "+reason


def inventory(get,shows,deadline,selected="",cache=None,force=False):
    # 只跨请求复用同一服务器、同一索引版本、同一组 TMDB 的作品定位结果。
    if cache is None:cache={}
    active=[x for x in shows if not x.get("alias")]
    targets={}
    unmatched=[]
    for x in active:
        if x.get("tmdb"):targets.setdefault(str(x["tmdb"]),[]).append(x)
        else:unmatched.append((x,names(x)))
    wanted=set().union(*(keys for _,keys in unmatched))
    requested=cache.pop("requests",{})
    cache["pending"]=False
    cache.pop("failed",None)
    stage="库存服务器"
    def clear(x):
        remember_stock(x)
        x.pop("stock_summary",None)
        x.pop("official_aired",None)
        x["stock_ok"]=False
        x.pop("inventory",None)
        x.pop("stock_reason",None)
    def invalidate(message):
        for x in shows:
            clear(x)
        cache.clear()
        return message
    def pending(message):
        cache["pending"]=True
        return message
    try:
        choices=servers(get)
        if not choices:return invalidate("请到 TTD 左侧「影视发现 → 库存管理 → 添加服务器」，完成保存并同步")
        if selected:choices=[r for r in choices if server_id(r)==selected]
        if len(choices)!=1:return invalidate("请选择要核对的 Emby 服务器")
        server=choices[0]
        sid=server_id(server)
        ts=synced(server)
        if server.get("indexing"):
            message=invalidate("Emby 库存同步中，暂缓补旧集")
            cache["sync_wait"]=True
            return message
        age=time.time()-ts
        if not 0<=age<21600:
            message=invalidate("库存已过期或同步时间未知，请在 TTD 库存管理同步")
            if 21600<=age<23400:cache["sync_wait"]=True
            return message
        if not active:return invalidate("等待匹配番剧")
        root="/api/media/inventory/servers/"+quote(sid,safe="")
        stage="库存作品第 1 页"
        first=get(root+"/works?"+urlencode(dict(page=1,page_size=100)))
        token=first.get("inventory_token")
        if not isinstance(token,list) or not token:return invalidate("库存版本未知，暂缓补旧集")
        signature=[sid,ts,token,sorted(targets),sorted(wanted)]
        if cache.get("signature")!=signature or force or not 0<=time.time()-cache.get("at",0)<21600:
            invalidate("")
            cache.update(signature=signature,at=time.time(),hits={},page=1)
        cache.update(synced=ts,server_name=str(server.get("name") or "Emby")[:60])
        hits=cache["hits"]
        changed="库存已变化，请重新核对"
        if first.get("indexing") or first.get("error") or first.get("code")=="SELECTION_CHANGED":return invalidate(changed)
        while cache["page"]:
            page=cache["page"]
            if page>500:return invalidate("库存过大，未完成核对")
            if page>1 and time.monotonic()>=deadline:return pending("库存未查完，下次从第 %s 页继续"%page)
            stage=f"库存作品第 {page} 页"
            result=first if page==1 else get(root+"/works?"+urlencode(dict(page=page,page_size=100)))
            if result.get("indexing") or result.get("error") or result.get("code")=="SELECTION_CHANGED" or result.get("inventory_token")!=token:return invalidate(changed)
            rows=result.get("items",result.get("works"))
            if not isinstance(rows,list):return invalidate(stage+" · 未找到作品列表，请检查 TTD 版本")
            for row in rows:
                item=work(row)
                if not item:continue
                tid=item["tmdb"]
                if tid not in targets and not wanted.intersection(item["names"]):continue
                if tid in hits or row.get("status")=="conflict":hits[tid]=dict(conflict=True,names=list(set((hits.get(tid) or {}).get("names",[])+item["names"])))
                else:
                    hits[tid]={k:row.get(k) for k in ("key","status","protected","is_protected","manually_completed")}
                    hits[tid].update(item,counts=season_counts(row),requested=row["key"] in requested)
                    comparison=row.get("comparison")
                    hits[tid]["compared"]=isinstance(comparison,dict) and comparison.get("state") in ("success","running")
                    hits[tid]["running"]=isinstance(comparison,dict) and comparison.get("state")=="running"
            pages=(result.get("pagination") or {}).get("pages") or result.get("pages")
            cache["page"]=0 if (pages and page>=int(pages)) or (not pages and len(rows)<100) else page+1
        for x,keys in unmatched:
            year=str(x.get("year") or "")
            rows=[v for v in hits.values() if keys.intersection(v["names"]) and
                  (not year or not v.get("year") or v.get("year")==year)]
            if len(rows)!=1 or rows[0].get("conflict"):
                x["stock_reason"]="同名作品待选择" if rows else "库存中暂无唯一匹配"
                continue
            item=rows[0]
            x.update(tmdb=item["tmdb"],tmdb_title=item["title"],year=item["year"],inventory_match=True)
            targets.setdefault(item["tmdb"],[]).append(x)
        cache["signature"]=[sid,ts,token,sorted(targets),sorted(set().union(*(keys for x,keys in unmatched if not x.get("tmdb"))))]
        matched=unknown=0
        failures=[]
        for tid,group in targets.items():
            row=hits.get(tid)
            if not row or row.get("conflict"):
                for x in group:
                    clear(x)
                    x["stock_reason"]="库存编号冲突" if row else "库存中未找到该编号"
                continue
            for x in group:
                if verified(x) and x.get("stock_server")==sid and x.get("stock_generation")==cache["at"] and "stock_missing" in x:
                    if x.get("stock_reason")=="缺号字段待核实":unknown+=1
                    matched+=1
                    continue
                if time.monotonic()>=deadline:return pending("已核对 %s 季，下次继续"%matched)
                season=x.get("target_season",x["season"])
                offset=x.get("offset",0)
                args=dict(key=row["key"],season=season)
                if isinstance(token,list):args["inventory_token"]=json.dumps(token)
                def summary():
                    count=row.get("counts",{}).get(str(season))
                    if count is not None and not offset:
                        x["stock_summary"]=dict(key=identity(x),count=count,at=ts,server=sid)
                stage=f"S{season:02} 季集缺号"
                try:
                    def compatible(obj):
                        return (not obj.get("error") and not obj.get("indexing") and obj.get("code")!="SELECTION_CHANGED"
                                and obj.get("inventory_token",token)==token and str(obj.get("key",row["key"]))==str(row["key"]))
                    data=get(root+"/gaps?"+urlencode(args))
                    if isinstance(data,dict) and not compatible(data):return invalidate(changed)
                    detail=None
                    try:
                        gaps=gap_row(data,season)
                        if not compatible(gaps):return invalidate(changed)
                        if str(gaps.get("season",gaps.get("season_number",season)))!=str(season):
                            raise GapFormat("季号不一致")
                        present,local=gap_numbers(gaps,offset)
                        if local is None and row.get("counts",{}).get(str(season)) is not None:
                            raise GapFormat("缺少 missing 列表")
                    except GapFormat as exc:
                        if time.monotonic()>=deadline:raise
                        stage+=f"（{exc}） · 详情复核"
                        detail=get(root+"/detail?"+urlencode(dict(args,page=1,page_size=1)))
                        if not compatible(detail):return invalidate(changed)
                        if detail.get("inventory_token")!=token:raise GapFormat("详情缺少库存版本")
                        gaps=gap_row(detail.get("seasons"),season)
                        if not compatible(gaps):return invalidate(changed)
                        if str(gaps.get("season",gaps.get("season_number")))!=str(season):raise GapFormat("季号不一致")
                        present,local=gap_numbers(gaps,offset,summary=True)
                    known=local is not None
                    local=local or set()
                    extra=set()
                    checked=0
                    status=row.get("status")
                    blocked=bool(row.get("manually_completed") or row.get("protected") or row.get("is_protected"))
                    if detail is not None:
                        blocked=blocked or bool(detail.get("manually_completed") or detail.get("protected") or detail.get("is_protected"))
                    x.pop("official_aired",None)
                    if not blocked and (status=="official_missing" or row.get("compared") or row.get("requested")):
                        if time.monotonic()>=deadline:return pending("仅核对部分库存，等待官方已播对照")
                        stage="已播对照详情"
                        if detail is None:
                            try:detail=get(root+"/detail?"+urlencode(dict(args,page=1,page_size=1)))
                            except ERRORS+(OSError,):detail={}
                            if not isinstance(detail,dict):detail={}
                        if not compatible(detail):return invalidate(changed)
                        if str(detail.get("key",row["key"]))!=str(row["key"]):return invalidate(changed)
                        blocked=bool(detail.get("manually_completed") or detail.get("protected") or detail.get("is_protected"))
                        try:extra,checked=official(detail,season,offset,token,x)
                        except (TypeError,ValueError,AttributeError):
                            x.pop("official_aired",None)
                        comparison=detail.get("comparison")
                        status=comparison.get("state") if isinstance(comparison,dict) else None
                        row["running"]=status=="running"
                        row["settled"]=bool(checked or status=="failed")
                    if not present and not extra:
                        clear(x)
                        summary()
                        if local and not offset:
                            x["stock_summary"]=dict(key=identity(x),count=len(local),at=ts,server=sid)
                        x["stock_reason"]="本季暂无入库集号"
                        continue
                    if not present:local=set()
                    if not known and not extra:unknown+=1
                    x.update(stock_server=sid,stock_key=identity(x),synced=ts,stock_ok=True,stock_generation=cache["at"],
                             inventory=sorted(present),inventory_time=time.time(),stock_missing=sorted(local-present),
                             official_missing=sorted(extra-present),comparison_at=checked,stock_block=blocked,
                             stock_reason="库存已保护或手动完结" if blocked else "缺号字段待核实" if not known and not extra else "")
                    matched+=1
                    x.pop("last_stock",None)
                    x.pop("stock_summary",None)
                    if not known:summary()
                except ERRORS+(OSError,) as exc:
                    clear(x)
                    summary()
                    x["stock_reason"]=diagnosis(stage,exc)
                    failures.append(x["stock_reason"])
        if failures:cache["failed"]=True
        if failures:return f"已核对 {matched} 季，{len(failures)} 季失败 · "+failures[0]+"，失败季暂停补集"
        if unknown:return f"已读取 {matched} 季，其中 {unknown} 季缺号字段待核实，暂缓补集"
        return f"Emby 已核对 {matched} 季" if matched else "未匹配到库存，请核对番剧和季号"
    except ERRORS+(OSError,) as exc:
        return invalidate(diagnosis(stage,exc)+"，请检查 TTD 库存管理与 OpenAPI 权限，已暂停自动补旧集")
