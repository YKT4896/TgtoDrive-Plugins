"""RSS 剧集解析、候选排序及追更记录。"""
import hashlib
import datetime
import time
import re
import unicodedata
from urllib.parse import urlencode

EP = re.compile(r"(?i)(?:(?<![a-z0-9])S(\d{1,2})[ ._-]*E|第\s*|(?:^|[\s._-])(?:EP?|-\s*)|\[\s*)(\d{1,4})(?:v\d+)?(?=\s*[\]集话話期]|[\s._]|$)")
SEASON = re.compile(r"(?i)(?:第([一二三四五六七八九十\d]+)季|\b(?:season\s*|S)(\d{1,2})\b)")
QUALITY = re.compile(r"(?i)(2160|1080|720|480)[pi]?|4k|uhd")
PACK = re.compile(r"(?i)合集|全集|全\s*\d+\s*[集話话]|(?<![s\d])\d{1,3}\s*[-~至]\s*(?:E|EP)?\d{1,3}(?!\d|p)|\b(?:batch|OVA|OAD|PV|SP|trailer)\b|预告|特典|第?\d+\.\d+[集话話]")
GROUP = re.compile(r"^\s*\[([^\]]{1,60})\]\s*")


def norm(text):
    return re.sub(r"[\s._·:!「」\-]+", "", unicodedata.normalize("NFKC", text).casefold())


def parse(title):
    text = unicodedata.normalize("NFKC", title).replace("【","[").replace("】","]")
    text = text.replace("–","-").replace("—","-")
    text = re.sub(r"(?i)\b(\d{1,2})(?:st|nd|rd|th)\s+season\b",r"S\1",text)
    if PACK.search(text):
        return None
    match = None
    for m in sorted(EP.finditer(text),key=lambda x:not x[1]):
        n = int(m[2])
        if not m[1] and re.search(r"(?i)season\s*$",text[:m.start()]):
            continue
        if not 1 <= n <= 999 or text[m.end():].lower().startswith(("bit","fps","bit]")):
            continue
        if m[0].startswith("[") and not re.match(r"\s*\]",text[m.end():]):
            continue
        if re.match(r"\.\d",text[m.end():]) and not re.match(r"(?i)\.(?:2160|1080|720|480)p\b",text[m.end():]):
            continue
        match = m
        break
    if not match:
        return None
    before = text[:match.start()].strip(" ._-")
    season = int(match[1] or 1)
    sm = SEASON.search(before)
    if sm:
        number = sm[1] or sm[2]
        if not number.isdigit() and number not in list("一二三四五六七八九十"):
            return None
        season = int(number) if number.isdigit() else "一二三四五六七八九十".index(number)+1
        before = before[:sm.start()] + before[sm.end():]
    groups = []
    while (g := GROUP.match(before)):
        groups.append(g[1])
        before = before[g.end():]
    if not before.strip() and len(groups) > 1:
        before = next((v for v in groups[1:] if not re.search(r"新番|字幕组|^\d+$|1080|2160|720|国漫",v)), "")
    name = re.split(r"\s+/\s+",before)[0].strip(" ._-[]★")
    name = re.sub(r"^(?:★?\d+月新番★?|新番)\s*", "",name)
    name = name.strip("[] ★").split("「")[0].strip()
    if not name or not norm(name) or not season:
        return None
    key = hashlib.sha256(f"{norm(name)}:{season}".encode()).hexdigest()[:24]
    return key, name[:100], season, n


RANGE = re.compile(r"(?i)(?<![\w.])(?:EP?)?(\d{1,3})\s*[-~至]\s*(?:EP?)?(\d{1,3})(?![\d.p])")


def collection(title):
    """合集可作为发现栏目和展示范围的依据，不生成单集任务。"""
    text=unicodedata.normalize("NFKC",title).replace("–","-").replace("—","-")
    m=RANGE.search(text)
    if not m or not 1<=int(m[1])<int(m[2])<=999:
        return None
    if not (text[:m.start()].endswith("[") or re.search(r"(?i)合集|全集|全\s*\d+\s*集|\b(?:fin|end|batch)\b",text[m.end():])):
        return None
    prefix=text[:m.start()].rstrip(" [.-_")
    if re.search(r"(?i)\bS\d+$",prefix) and re.search(r"(?i)^S",text[m.end():]):
        return None
    parsed=parse(prefix+" - "+m[2])
    if not parsed or parsed[3]!=int(m[2]):
        return None
    return (*parsed,int(m[1]))


def rank(title, rule):
    words = [w.strip().casefold() for w in re.split(r"[,，]",rule.get("groups","")) if w.strip()]
    text = title.casefold()
    priority = next((len(words)-i for i,w in enumerate(words) if w in text),0)
    q = QUALITY.search(text)
    size = int(q[1] or 2160) if q else 0
    pref = rule.get("quality","auto")
    return priority, int(pref==str(size)), size


def allowed(title,rule):
    t = title.casefold()
    if any(w.strip() and w.strip().casefold() in t for w in re.split("[,，\n]",rule.get("exclude",""))):
        return False
    groups = [s for s in rule.get("include","").casefold().splitlines() if s.strip()]
    return not groups or any(all(w.strip() in t for w in g.split("+")) for g in groups)


def remember(state, info, title):
    parsed = parse(title)
    if not parsed:
        return None
    key, name, season, ep = parsed
    book = state.setdefault("series",{})
    raw = book.setdefault(key,dict(name=name,season=season,latest=0))
    key = raw.get("alias",key)
    show = book[key]
    if ep>show["latest"] or "last_resource" not in show:
        show["last_resource"]=time.time()
    raw["latest"] = max(raw["latest"],ep)
    show["latest"] = max(show["latest"],ep)
    info.setdefault("episodes",{}).setdefault(key,[]).append(ep)
    return key,ep


def submitted(db,book,disk=None):
    done, pending = {}, set()
    if db is not None:
        destinations=dict(db.execute("SELECT id,provider FROM job_targets")) if disk else {}
        for jid,title,status in db.execute("SELECT id,title,status FROM jobs WHERE status IN ('done','hold')"):
            if disk and not jid.endswith(":"+disk) and not (jid.endswith(":share") and destinations.get(jid,disk)==disk):
                continue
            parsed = parse(title)
            if parsed:
                key,_,_,ep = parsed
                key = book.get(key,{}).get("alias",key)
                if status=="done":
                    done.setdefault(key,set()).add(ep)
                else:
                    pending.add((key,ep))
    return done,pending


def progress(show, sent):
    have = set(show.get("owned",[])) | set(show.get("inventory",[]))
    total = show.get("total",0)
    end = min(total or 999,max(show["latest"],show.get("aired",0)))
    if show.get("ended"):
        end = total or end
    gaps = sorted(set(range(1,end+1))-have-set(show.get("ignored",[])))
    complete = bool(total and set(range(1,total+1)) <= have)
    stopped = show.get("stop",False) or show.get("unfollowed",False) or (show.get("auto",True) and show.get("auto_stop",True) and complete)
    return dict(gaps=gaps, sent=sorted(sent), confirmed=sorted(have), complete=complete, stopped=stopped)


def poster_url(value):
    if not isinstance(value,str):
        return ""
    match = re.fullmatch(r"(?:https://image\.tmdb\.org/t/p/(?:original|w\d+))?(/[\w-]+\.(?:jpg|png|webp))",value)
    return "https://image.tmdb.org/t/p/w342"+match[1] if match else ""


def search(get, name):
    data = get("/api/media/search?"+urlencode(dict(q=name,media_type="tv",page=1)))
    items = data.get("items",[]) if isinstance(data,dict) else data
    results = []
    for item in items or []:
        if not isinstance(item,dict) or item.get("entity_type") in ("movie","person"):
            continue
        tid = item.get("tmdb_id") or (item.get("external_id") if item.get("source")=="tmdb" else None)
        if not re.fullmatch(r"\d{1,12}",str(tid)):
            continue
        results.append(dict(tmdb=str(tid),title=str(item.get("title",""))[:100],
                            year=str(item.get("year") or "")[:4],
                            poster=poster_url(item.get("poster_url")) or poster_url(item.get("poster_path"))))
    return results[:10]


def apply_match(show, item, get):
    if item.get("title"):
        show.update(tmdb_title=item["title"],year=item.get("year",""))
    show.update(tmdb=item["tmdb"],poster=item["poster"])
    season=show.get("target_season",show["season"])
    offset=show.get("offset",0)
    data = get(f"/api/media/details/tmdb/tv/{item['tmdb']}/season/{season}")
    if not isinstance(data,dict):
        return
    episodes = data.get("episodes") or []
    numbers = {int(x["episode_number"]) for x in episodes if isinstance(x,dict) and str(x.get("episode_number")).isdigit()}
    numbers.discard(0)
    today=datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8))).date().isoformat()
    aired=[int(e["episode_number"]) for e in episodes if isinstance(e,dict)
           and str(e.get("episode_number","")).isdigit() and 0<int(e["episode_number"])<=999
           and re.fullmatch(r"\d{4}-\d{2}-\d{2}",str(e.get("air_date",""))) and str(e["air_date"])<=today]
    future=sorted((e["air_date"],int(e["episode_number"])) for e in episodes if isinstance(e,dict)
                  and str(e.get("episode_number","")).isdigit() and re.fullmatch(r"\d{4}-\d{2}-\d{2}",str(e.get("air_date",""))) and e["air_date"]>today)
    show["next_air"]=next(([date,num-offset] for date,num in future if num>offset),[])
    if aired:
        show["aired"]=max(0,max(aired)-offset)
    total = data.get("episode_count") or (len(numbers) if numbers and max(numbers)==len(numbers) else 0)
    if str(total).isdigit() and 0<int(total)<=999 and not show.get("manual_total"):
        show.update(total=max(0,int(total)-offset))
    show["poster"] = poster_url(data.get("poster_path")) or poster_url(data.get("poster_url")) or item["poster"]


def parse_owned(text):
    result = set()
    for part in re.split(r"[,，\s]+",text.strip()):
        if not part:
            continue
        m = re.fullmatch(r"(\d{1,3})(?:-(\d{1,3}))?",part)
        if not m or not 1<=int(m[1])<=int(m[2] or m[1])<=999:
            raise ValueError("已拥有集数请按 1-5,8,10 填写")
        result.update(range(int(m[1]),int(m[2] or m[1])+1))
    return sorted(result)



def lookup_name(name):
    text = unicodedata.normalize("NFKC",name)
    return re.sub(r"(?:\s*[\[(]?(?:日配版|国语配音|日语配音|简日双语|繁日双语|简繁双语|简体中文|繁体中文|1080[Pp]|2160[Pp])[\])]?\s*)+$","",text).strip() or name
