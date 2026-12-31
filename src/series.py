"""RSS 剧集解析、候选排序及追更记录。"""
from functools import lru_cache
import hashlib
import time
import re
import unicodedata

EP = re.compile(r"(?i)(?:(?<![a-z0-9])S(\d{1,2})[ ._-]*E|第\s*|(?:^|[\s._-])(?:EP?|-\s*)|\[\s*)(\d{1,4})(?:v\d+)?(?=\s*[\]集话話期]|[\s._]|$)")
SEASON = re.compile(r"(?i)(?:第([一二三四五六七八九十\d]+)季|\b(?:season\s*|S)(\d{1,2})\b)")
QUALITY = re.compile(r"(?i)(2160|1080|720|480)[pi]?|4k|uhd")
PACK = re.compile(r"(?i)合集|全集|全\s*\d+\s*[集話话]|(?<![s\d])\d{1,3}\s*[-~至]\s*(?:E|EP)?\d{1,3}(?!\d|p)|\b(?:batch|OVA|OAD|PV|SP|trailer)\b|预告|預告|特典|劇場版|剧场版|(?<![a-z])(?:NCOP|NCED|OAD|OVA|SP|PV)(?:[ ._-]*\d+)?(?![a-z])|S\d{1,2}E\d{1,3}(?:[-~+]?E\d{1,3}|[-~+]\d{1,3}(?!\d|p))|第?\d+\.\d+[集话話]")
GROUP = re.compile(r"^\s*\[([^\]]{1,60})\]\s*")


def norm(text):
    return re.sub(r"[\s._·:!「」\-]+", "", unicodedata.normalize("NFKC", text).casefold())


@lru_cache(maxsize=4096)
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


def by_provider(db,book,providers):
    all_done,pending={},set()
    disks={d:{} for d in providers}
    targets=dict(db.execute("SELECT id,provider FROM job_targets")) if db.execute("SELECT 1 FROM sqlite_master WHERE name='job_targets'").fetchone() else {}
    for jid,title,status in db.execute("SELECT id,title,status FROM jobs WHERE status IN ('done','hold')"):
        part=parse(title)
        if not part:continue
        sid=book.get(part[0],{}).get("alias",part[0])
        if status=="hold":
            pending.add((sid,part[3]))
            continue
        all_done.setdefault(sid,set()).add(part[3])
        dest=targets.get(jid,jid.rsplit(":",1)[-1])
        for disk,episodes in disks.items():
            if dest in (disk,"share"):episodes.setdefault(sid,set()).add(part[3])
    return (all_done,pending),disks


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
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='dedup'").fetchone():
            for sid,ep,dest in db.execute("SELECT sid,ep,disk FROM dedup WHERE sid IS NOT NULL"):
                if not disk or disk==dest or dest=="share":
                    pending.add((book.get(sid,{}).get("alias",sid),ep))
    return done,pending


def progress(show, sent):
    have = set(show.get("owned",[])) | set(show.get("inventory",[]))
    total = show.get("total",0)
    end = min(total or 999,max(show["latest"],show.get("aired",0)))
    if show.get("ended"):
        end = total or end
    gaps = sorted(set(range(1,end+1))-have-set(show.get("ignored",[])))
    complete = bool(total and max(show["latest"],show.get("aired",0))<=total
                    and not show.get("next_air") and set(range(1,total+1)) <= have)
    stopped = show.get("stop",False) or show.get("unfollowed",False) or (show.get("auto",True) and show.get("auto_stop",True) and complete)
    return dict(gaps=gaps, sent=sorted(sent), confirmed=sorted(have), complete=complete, stopped=stopped)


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
