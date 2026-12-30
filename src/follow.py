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
    x=specs(title)
    groups=words(r.get("groups"))
    g=next((len(groups)-n for n,w in enumerate(groups) if w in t),0)
    if any(w in t for w in words(r.get("blacklist"))):
        return None,False,"命中黑名单"
    if r.get("group_only") and not g:
        return None,False,"不在指定字幕组中"
    if r.get("skip_extra") and (series.PACK.search(title) or re.search(r"(?i)\bS\d+\s*[-~]\s*S\d+\b|\b(?:NCOP|NCED|CM)\b",title)):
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
        if not item.get("enabled") or field not in (*x,"resolution","file_size"):
            continue
        options=[str(v).lower() for v in item.get("priorities",[])]
        val=str(x.get(field,"")).lower()
        if field=="resolution":
            val=x["quality"]+"p"
        if val=="dolby vision":
            val="dovi"
        if field=="file_size":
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
            ok &= hit
            hits.append(2 if hit else 1 if x[k] and k=="subtitle" else 0)
    if not ok and r.get("mode")=="strict":
        return None,False,"未满足严格偏好"
    same=int(bool(previous and r.get("same_group") and group(title)==previous))
    score=(g,*hits,same,x["revision"] if r.get("revision") else 0,*ranks,int(x["quality"] or 0))
    summary=" · ".join(v for v in [group(title),x["quality"]+"P" if x["quality"] else "",
        {"both":"简繁","sc":"简体","tc":"繁体"}.get(x["subtitle"]),x["video_codec"]] if v)
    return score,ok,summary or "可用候选"


def strategies(get):
    found={}
    keys={"ENV_"+k.upper()+"_ORGANIZE_WASH_STRATEGY_JSON":k for k in ("115","123","guangya")}
    def walk(o):
        if isinstance(o,list):
            for v in o:
                walk(v)
        if isinstance(o,dict):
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
    except ERRORS:
        pass
    return found


def inventory(get,shows,deadline):
    # 仅采用有唯一 TMDB 标识、季号和完整集号的已有库存。
    try:
        data=get("/api/media/inventory/servers")
        servers=data if isinstance(data,list) else data.get("servers",data.get("items",[]))
        targets={}
        for show in shows:
            if show.get("tmdb") and not show.get("alias"):
                targets.setdefault(str(show["tmdb"]),[]).append(show)
        if not targets:
            return "等待匹配片名"
        if not servers:
            return "无可用库存"
        matched=0
        for server in servers:
            sid=server.get("id") or server.get("server_id")
            if not sid or not re.fullmatch(r"[\w-]+",str(sid)):
                continue
            root="/api/media/inventory/servers/"+quote(str(sid),safe="")
            page=1
            while time.monotonic()<deadline and page<=50:
                result=get(root+"/works?"+urlencode(dict(page=page,page_size=100)))
                if result.get("indexing"):
                    return "库存正在索引"
                rows=result.get("items",[])
                for row in rows:
                    tid=str(row.get("tmdb_id",""))
                    if tid not in targets or not row.get("key") or row.get("type")=="movie" or row.get("status")=="conflict":
                        continue
                    for show in targets[tid]:
                        if time.monotonic()>=deadline:
                            return "已核对部分库存"
                        args=dict(key=row["key"],season=show["season"])
                        if isinstance(result.get("inventory_token"),list):
                            args["inventory_token"]=json.dumps(result["inventory_token"])
                        gaps=get(root+"/gaps?"+urlencode(args))
                        present=gaps.get("present")
                        if not isinstance(present,list) or str(gaps.get("season",show["season"]))!=str(show["season"]):
                            continue
                        if not all(str(n).isdigit() and 1<=int(n)<=999 for n in present):
                            continue
                        if show.get("_fresh") is not True:
                            show["inventory"]=[]
                        show["_fresh"]=True
                        show["inventory"]=sorted(set(show["inventory"])|set(map(int,present)))
                        show["inventory_time"]=time.time()
                        matched+=1
                if not rows or page>=int((result.get("pagination") or {}).get("pages") or result.get("pages") or (page+1 if len(rows)>=100 else page)):
                    break
                page+=1
        return "库存命中 "+str(matched)+" 季" if matched else "库存未匹配"
    except ERRORS:
        return "库存暂不可用"
    finally:
        for x in shows:
            x.pop("_fresh",None)
