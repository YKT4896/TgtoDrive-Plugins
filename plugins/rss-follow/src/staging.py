"""115 磁链任务。每个任务有独立目录；不删除文件或目录。"""
from contextlib import closing, redirect_stdout
import io
from pathlib import Path
import hashlib
import control
import drive_guard as guard
import json
import re
import sqlite3
import time
import unicodedata
import series

VIDEO={".mkv",".mp4",".avi",".mov",".ts",".m4v",".webm"}
SUB={".ass",".srt",".ssa",".vtt",".sub",".idx"}


def safe(name):
    return re.sub(r'[\x00-\x1f\\/:*?"<>|\[\]【】]+'," ",name).strip(" .")[:64]


def stem(name,season,ep,source):
    title=safe(name)
    if not title or not (0<season<=99 and 0<ep<=999):
        raise ValueError("片名或季集不明确")
    specs=[]
    # 优先取文件中的明确参数。缺项再参考发布标题。
    sources=source if isinstance(source,tuple) else (source,)
    families=[
        r"(?<!\d)(?:4320|2160|1440|1080|720|576|480)[pi]\b|\b[48]k\b",
        r"\b(?:CR|B-Global|Baha|Netflix|NF|AMZN|DSNP|ATVP|BiliBili)\b",
        r"\b(?:WEB[ .-]?DL|WEBRip|Blu[ -]?Ray|BDRip|HDTV|UHD)\b",
        r"\bRemux\b",r"\b(?:HEVC|AVC|AV1|[hx]\.?26[45])\b",
        r"\b(?:8|10|12)[ -]?bit\b",r"\b(?:DV|DoVi|Dolby[ .-]?Vision)\b",
        r"\b(?:HDR10\+|HDR10Plus|HDR10|HDR|HLG)",
        r"\b(?:TrueHD|DTS[ .-]?HD[ .-]?MA|DTS|FLAC|AAC|EAC3|AC3|DDP|Opus)\b",
        r"\bAtmos\b",r"(?<!\d)[1257]\.[01](?!\d)",r"\b(?:SC_TC|CHS_CHT|CHS|CHT|SC|TC|ENG)\b|简|繁|簡",
        r"内封|内嵌|外挂|双语",r"(?<![a-z])v[2-9]\b"]
    aliases={"webdl":"WEB-DL","bluray":"BluRay","4k":"2160p","8k":"4320p","简":"CHS","簡":"CHS","繁":"CHT",
             "dolbyvision":"DV","dovi":"DV","hdr10plus":"HDR10+","dtshdma":"DTS-HD-MA"}
    normalized_sources=[re.sub(r"(?i)\b(SC TC|CHS CHT)\b",lambda m:m[0].replace(" ","_"),text.replace("_"," ")) for text in sources]
    for expr in families:
        for normalized in normalized_sources:
            tags=re.findall(expr,normalized,re.I)
            if not tags:continue
            for tag in tags:
                key=re.sub(r"[ .-]","",tag.lower())
                value=aliases.get(key,tag)
                if key.endswith(("bit","p","i")) and key[:1].isdigit():value=key
                if value.lower() not in [v.lower() for v in specs]:specs.append(value)
            break
    for text in sources:
        group=series.GROUP.match(text)
        if group and safe(group[1]) and not re.search(r"新番|1080|2160|720|WEB-DL|HEVC",group[1],re.I):
            specs.append(safe(group[1])[:24])
            break
    return (f"{title} - S{season:02}E{ep:02} "+".".join(specs)).strip()


def contents(c,root,metadata=None):
    seen=set()
    for _ in range(6):
        if root in seen:break
        seen.add(root)
        rows=list(listing(c,root,metadata))
        if len(rows)==1 and not rows[0][2]:
            root=rows[0][0]
            continue
        if any(not file for _,_,file in rows):break
        return rows
    raise ValueError("目录包含多个分支或层级过深，请核对")


def database(context):
    db=sqlite3.connect(Path(context["data_dir"])/"handoff.sqlite3")
    db.execute("CREATE TABLE IF NOT EXISTS handoff(id TEXT PRIMARY KEY,updated REAL,phase TEXT,body TEXT)")
    db.execute("CREATE INDEX IF NOT EXISTS handoff_phase_updated ON handoff(phase,updated)")
    return db


def put(db,t,phase):
    events=t.setdefault("events",[])
    if not events or events[-1][1]!=phase:
        events.append([int(time.time()),phase])
        t["events"]=events[-24:]
    t["phase"]=phase
    with db:
        db.execute("INSERT OR REPLACE INTO handoff VALUES(?,?,?,?)",(t["id"],time.time(),phase,json.dumps(t)))


def overview(context):
    if not (Path(context["data_dir"])/"handoff.sqlite3").exists():
        return dict(counts={},rows=[])
    with closing(database(context)) as db:
        counts=dict(db.execute("SELECT phase,count(*) FROM handoff GROUP BY phase"))
        rows=[]
        for raw, in db.execute("SELECT body FROM handoff ORDER BY phase='已移交',updated DESC LIMIT 80"):
            t=json.loads(raw)
            rows.append([t["stem"],t["phase"],t.get("note",""),t.get("sid",""),t["ep"]])
        return dict(counts=counts,rows=rows)


class StageError(RuntimeError):
    """只携带可公开的固定诊断文字。"""


def checked(ret):
    if isinstance(ret,dict) and ret.get("state") not in (True,1) and str(ret.get("errno") or ret.get("errNo")) in ("99","401"):
        raise StageError("115 登录已失效，请在 TTD 重新登录")
    if not isinstance(ret,dict) or ret.get("state") not in (True,1):
        raise RuntimeError("115 未确认操作，请检查授权或网盘任务")
    return ret


def ident(i):
    if not re.fullmatch(r"[1-9]\d{0,22}",str(i)):
        raise ValueError("目录或文件编号无效")
    return str(i)


def listing(c,cid,metadata=None):
    offset=0
    while True:
        r=checked(c.fs_files({"cid":str(cid),"offset":offset,"limit":500,"show_dir":1},timeout=5))
        if not isinstance(r.get("data"),list) or "count" not in r:
            raise RuntimeError("115 目录返回异常")
        if str(cid)!="0" and str((r.get("path") or [{}])[-1].get("cid"))!=str(cid):
            raise RuntimeError("目录位置变化，请重新选择")
        for f in r["data"]:
            file=bool(f.get("fid"))
            if file and metadata is not None:
                metadata[str(f["fid"])]=(str(f.get("s","")),str(f.get("sha","")).lower())
            yield ident(f["fid"] if file else f["cid"]),f["n"],file
        offset+=len(r["data"])
        if offset>=int(r["count"]):
            return
        if not r["data"]:
            raise RuntimeError("目录读取不完整")


MISSING_CODES={"20018","50015","90008","430004","800001"}


class MissingPath(RuntimeError):
    pass


def pathof(c,cid):
    if str(cid)=="0":
        return []
    r=c.fs_files({"cid":ident(cid),"limit":1,"show_dir":1,"cur":1},timeout=3)
    if isinstance(r,dict) and r.get("state") not in (True,1):
        code=str(r.get("errno") or r.get("errNo") or r.get("code"))
        if code in MISSING_CODES:raise MissingPath("115 目录不存在")
        if code in ("99","401"):raise StageError("115 登录已失效，请在 TTD 重新登录")
        if re.fullmatch(r"[1-9]\d{0,6}",code):
            raise StageError("115 目录查询失败（错误码 "+code+"），请检查登录和目录权限")
    checked(r)
    if not r.get("path"):
        raise MissingPath("无法确认目录路径")
    path=[(ident(x["cid"]),x["name"]) for x in r["path"] if str(x["cid"])!="0"]
    if not path or path[-1][0]!=str(cid):
        raise MissingPath("115 未返回原目录")
    return path


def location(c,cid):
    path=pathof(c,cid)
    return dict(id=str(cid),path="/"+"/".join(n for _,n in path),parent=path[-2][0] if len(path)>1 else "0")


def browse(c,cid):
    result=location(c,cid)
    result["folders"]=[[k,n] for k,n,file in listing(c,cid) if not file]
    return result


def default_target(c,v):
    cid=v.get("folder_id") or v.get("cid") or v.get("dir_id")
    if cid:
        return location(c,ident(cid))
    path=str(v.get("path") or "")
    if not path.startswith("/") or not path.strip("/"):
        raise ValueError("TTD 未返回完整目录，请手动选择移交目录")
    cid="0"
    for name in path.strip("/").split("/"):
        matches=[k for k,n,file in listing(c,cid) if not file and n==name]
        if len(matches)!=1:
            raise ValueError("无法唯一定位保存位置，请手动选择")
        cid=matches[0]
    return location(c,cid)


def separate(a,b):
    a,b=a.rstrip("/")+"/",b.rstrip("/")+"/"
    if a.casefold().startswith(b.casefold()) or b.casefold().startswith(a.casefold()):
        raise ValueError("暂存与移交位置不能相同或互相包含")


def create(c,pid,name):
    result=checked(c.fs_mkdir(name,pid,timeout=5))
    return ident(result.get("cid") or result.get("file_id"))


def account(c):
    return hashlib.sha256(ident(c.user_id).encode()).hexdigest()


def deleted(c,cid):
    if not hasattr(c,"fs_file_skim"):return False
    r=c.fs_file_skim(ident(cid),timeout=2)
    if isinstance(r,dict) and r.get("state") in (False,0) and str(r.get("errno") or r.get("errNo")) in MISSING_CODES:
        return True
    rows=checked(r)["data"]
    return (len(rows)==1 and str(rows[0].get("file_id"))==str(cid)
            and str(rows[0].get("area_id",rows[0].get("aid"))) in ("7","120"))


def confirm_created(c,cid,parent,name,label):
    # 新建成功后，115 的路径查询可能暂时仍返回根目录。只复查读取，不重发创建。
    try:
        return location(c,cid)
    except MissingPath:
        time.sleep(0.25)
    try:
        return location(c,cid)
    except MissingPath:
        # listing 对非根目录还会验证返回的父目录编号。
        prefix=location(c,parent)["path"] if parent!="0" else ""
        matches=[row for row in listing(c,parent) if row[1].casefold()==name.casefold()]
        if matches==[(cid,name,False)]:
            return dict(id=cid,parent=parent,path=prefix+"/"+name)
        raise StageError("115 "+label+"目录已创建，目录列表尚未确认新编号，请稍后核对") from None


def recover_location(c,loc,label,removed,lookup):
    parent=str(loc["parent"])
    prefix,sep,name=loc["path"].rpartition("/")
    if (not sep or not name.strip() or name in (".","..") or not loc["path"].startswith("/")
            or (location(c,parent)["path"] if parent!="0" else "")!=prefix):
        raise StageError("115 "+label+"父目录已变化，未补建")
    matches=[]
    for key,n,file in listing(c,parent):
        if key==str(loc["id"]) and n!=name:
            raise StageError("115 "+label+"目录已改名，请重新选择")
        if n.casefold()==name.casefold():
            matches.append((key,n,file))
    if matches:
        if len(matches)!=1 or matches[0][1:]!=(name,False):
            raise StageError("115 "+label+"位置存在同名冲突，请重新选择")
        key=matches[0][0]
        if lookup and key!=lookup:
            raise StageError("115 "+label+"目录路径与原编号不符，请重新选择")
        if key==str(loc["id"]):
            if removed:raise StageError("115 "+label+"目录删除状态冲突，稍后再试")
            return loc
        new=location(c,key)
        if new["parent"]!=parent or new["path"]!=loc["path"]:
            raise StageError("115 "+label+"目录与原父目录不符，请重新选择")
        new["replaces"]=[loc["id"],*loc.get("replaces",[])][:16]
        return new
    if not removed:
        raise StageError("115 "+label+"目录路径与原编号不符，请重新选择")
    try:
        created=create(c,parent,name)
    except guard.Paused:raise
    except Exception:
        raise StageError("115 "+label+"目录补建结果待核对，请检查同名目录及写入权限") from None
    try:
        new=confirm_created(c,created,parent,name,label)
    except (StageError,guard.Paused):raise
    except Exception:
        raise StageError("115 "+label+"目录已创建，暂时无法确认路径，请稍后核对") from None
    if new["path"]!=loc["path"] or new["parent"]!=parent:
        raise StageError("115 "+label+"目录补建后路径不符，请核对")
    new["replaces"]=[loc["id"],*loc.get("replaces",[])][:16]
    return new


def validate(c,settings,repair=None):
    try:
        current=account(c)
    except guard.Paused:raise
    except Exception:
        raise StageError("无法读取 115 账号，请检查登录状态") from None
    if settings.get("account")!=current:
        raise StageError("115 账号已变化，请重新选择两个目录")
    try:separate(settings["stage"]["path"],settings["target"]["path"])
    except ValueError:
        raise StageError("暂存和移交目录不能相同或互相包含，请重新选择") from None
    repaired=[]
    for key,label in (("stage","暂存"),("target","移交")):
        try:
            loc=settings[key]
            try:
                path=location(c,loc["id"])["path"]
            except MissingPath:
                path=loc["path"]
                if not path.startswith("/") or not path.strip("/"):
                    raise StageError("115 "+label+"目录未返回完整路径，请重新核对")
                removed=deleted(c,loc["id"]) if repair else False
                lookup=None
                if not removed and hasattr(c,"fs_dir_getid"):
                    result=c.fs_dir_getid(path,timeout=2)
                    if result.get("state") in (True,1):
                        lookup=str(result.get("id") or result.get("cid") or "").lstrip("0") or None
                        if lookup==ident(loc["id"]):continue
                    elif str(result.get("errno") or result.get("errNo")) not in MISSING_CODES:
                        checked(result)
                if not repair:
                    raise StageError("115 "+label+"目录路径与原编号不符，请重新选择")
                try:new=recover_location(c,loc,label,removed,lookup)
                except RuntimeError as exc:
                    if isinstance(exc,(StageError,guard.Paused)):raise
                    raise StageError("115 "+label+"目录路径与原编号不符，父目录未能核实") from None
                if new is not loc:
                    settings[key]=new
                    repaired.append(label)
                    repair()
        except (StageError,guard.Paused):raise
        except (TimeoutError,ConnectionError):
            raise StageError("115 "+label+"目录连接超时或中断，请稍后重试") from None
        except (ValueError,KeyError,TypeError,IndexError,AttributeError):
            raise StageError("115 "+label+"目录编号或接口格式异常，请重新选择目录") from None
        except Exception as exc:
            status=getattr(getattr(exc,"response",None),"status_code",None)
            if status in (401,403,404,405,429,500,502,503,504):
                hint="请求受限，请稍后重试" if status in (405,429) else "请核对登录、目录权限和服务状态"
                raise StageError(f"115 {label}目录 HTTP {status}，{hint}") from None
            if "timeout" in type(exc).__name__.lower():
                raise StageError("115 "+label+"目录连接超时，请稍后重试") from None
            raise StageError("115 "+label+"目录无法访问，请核对目录是否存在及登录权限") from None
        if path!=loc.get("path"):
            raise StageError("115 "+label+"目录已移动或改名，请重新选择目录")
    return repaired


def setup(c,stage,target,rename=True):
    dest=location(c,ident(target))
    if stage=="auto":
        separate("/番剧中转",dest["path"])
        if any(n=="番剧中转" for _,n,_ in listing(c,"0")):
            raise ValueError("已有同名目录，请在暂存位置选择该目录复用")
        stage=create(c,"0","番剧中转")
    src=location(c,ident(stage))
    separate(src["path"],dest["path"])
    return dict(stage=src,target=dest,account=account(c),enabled=True,rename=rename is not False)


def submit(c,context,settings,jid,link,digest,name,season,ep,title,sid="",target_season=None,offset=0,*,confirmed_gap=False):
    with closing(database(context)) as db:
        row=db.execute("SELECT body FROM handoff WHERE id=?",(jid,)).fetchone()
        old=json.loads(row[0]) if row else {}
        attempt=old.get("attempt",1)+1 if old else 1
        if old and old["phase"] not in ("已归档","下载失败","文件缺失"):
            raise RuntimeError("已有暂存记录，禁止重复提交")
        base=settings["stage"]["id"]
        folder=safe(name)
        newname=stem(name,target_season or season,ep+offset,title)
        parent=base
        # 一个任务一个目录。任务 ID 的短摘要只用于目录隔离，完整下载指纹留在账本。
        suffix=hashlib.sha256(jid.encode()).hexdigest()[:12]
        leaf=f"{folder[:48]} S{season:02}E{ep:02}-{suffix}"
        if attempt>1:
            leaf+=f"-r{attempt}"
        existing={n for _,n,_ in listing(c,parent)}
        if leaf in existing:
            if not confirmed_gap:raise ValueError("已存在同名任务目录，需核对")
            # 清理记录后重新补集时另建独立目录，绝不向旧目录写入。
            leaf=next((leaf+f"-new{i}" for i in range(1,1001) if leaf+f"-new{i}" not in existing),None)
            if not leaf:raise ValueError("同名任务目录过多，请核对")
        cid=create(c,parent,leaf)
        t=dict(id=jid,sid=sid,submittedAt=time.time(),attempt=attempt,settings=settings,cid=cid,parent=parent,hash=digest,target_season=target_season or season,target_ep=ep+offset,display=name,release=title,stem=newname,ep=ep,season=season)
        put(db,t,"提交待核对")
        checked(c.clouddownload_task_add_url({"url":link,"wp_path_id":cid},timeout=5))
        put(db,t,"下载中")


def files(c,t,items=None):
    if items is None:items=contents(c,t["cid"])
    videos=[(k,n) for k,n,file in items if file and Path(n).suffix.lower() in VIDEO]
    if len(videos)!=1:
        raise ValueError("未找到唯一正片或包含多集，请核对")
    key,n=videos[0]
    raw=unicodedata.normalize("NFKC",Path(n).stem).replace("【","[").replace("】","]")
    # 只有 EP02、[02] 等集号的文件没有可解析的片名，仍要校验集号。
    if re.search(r"(?i)(?:S\d{1,2}[ ._-]*E|(?<![a-z])EP?|第|^| - |\[(?=\d{1,3}\.\d+\]))\s*\d{1,3}(?:\.\d+\b(?![pi])|E\d+)",raw):
        raise ValueError("疑似分段、特别篇或多集文件，请核对")
    for num in re.findall(r"(?i)(?:(?<![a-z0-9])EP?[ ._-]*|^\[)(\d{1,3})(?:v\d+)?(?=$|[ ._\]\-])",raw):
        if int(num)!=t["ep"]:
            raise ValueError("实际文件集数与订阅冲突")
    p=series.parse(raw)
    explicit=re.findall(r"(?i)(?:S|season[ ._-]*)(\d{1,2})(?=E|_|\b)",raw)
    if any(int(num)!=t["season"] for num in explicit):
        raise ValueError("实际文件季号与订阅冲突")
    for num in re.findall(r"(?i)(?:S\d{1,2}[ ._-]*E|第)(\d{1,4})(?!\d|季)",raw):
        if int(num)!=t["ep"]:
            raise ValueError("实际文件集数与订阅冲突")
    if re.search(r"第[一二三四五六七八九十\d]+季",raw) and (not p or p[2]!=t["season"]):
        raise ValueError("实际文件季号与订阅冲突")
    if re.fullmatch(r"\d{1,4}",raw) and int(raw)!=t["ep"]:
        raise ValueError("数字文件名集号不一致")
    if re.search(r"(?i)(?<![a-z0-9])(?:sample|trailer|preview|NCOP|NCED|OVA|OAD|SP|PV)\d*(?![a-z])|预告|特典",raw):
        raise ValueError("疑似样片或特典，未改名")
    if series.PACK.search(Path(n).stem) or series.collection(Path(n).stem) or (p and (p[3]!=t["ep"] or (p[2]!=1 and p[2]!=t["season"]))):
        raise ValueError("实际文件季集与订阅冲突")
    t.setdefault("original",{k:v for k,v,file in items if file})
    if t.get("display") and not t.get("names"):
        t["stem"]=stem(t["display"],t.get("target_season",t["season"]),t.get("target_ep",t["ep"]),(raw,t.get("release","")))
    mapping={key:t["stem"]+Path(n).suffix}
    for k,v,file in items:
        suffix=Path(v).suffix
        if file and suffix.lower() in SUB:
            base=Path(v).stem
            original=Path(n).stem
            if base!=original and not base.startswith(original+"."):
                raise ValueError("外挂字幕归属不明确")
            mapping[k]=t["stem"]+base[len(original):]+suffix
    if (t.get("settings") or {}).get("rename") is False:
        mapping={k:v for k,v,file in items if file and Path(v).suffix.lower() in VIDEO|SUB}
    if len({v.casefold() for v in mapping.values()})!=len(mapping) or any(len(v.encode())>250 for v in mapping.values()):
        raise ValueError("文件名冲突或过长")
    return mapping


def verify_orphan(c,t):
    # 只在完整下载列表缺少本任务时使用。两次比对专属目录和独立的文件信息。
    meta={}
    rows=contents(c,t["cid"],meta)
    if not rows:
        t.pop("observation",None)
        t["note"]="未找到下载记录，任务目录暂无文件"
        return False
    t["note"]="目录已有文件，缺少完整性证据，暂缓移交"
    videos=[(k,n) for k,n,f in rows if f and Path(n).suffix.lower() in VIDEO]
    if len(videos)!=1 or any(Path(n).suffix.lower() not in VIDEO|SUB for k,n,f in rows):
        t.pop("observation",None)
        return False
    fid,name=videos[0]
    size,sha=meta[fid]
    t["observedName"]=name
    t["fileBytes"]=int(size) if size.isdecimal() else 0
    numbers=re.findall(r"(?i)(?:S\d{1,2}E|\[|第)(\d{1,3})(?=\]|集|[ ._\-])",name)
    if (not numbers or any(int(n)!=t["ep"] for n in numbers) or not t["fileBytes"]
            or not re.fullmatch("[0-9a-f]{40}",sha) or sha=="0"*40):
        t.pop("observation",None)
        return False
    signature=sorted([k,n,*meta[k]] for k,n,f in rows)
    old=t.get("observation",{})
    now=time.time()
    if old.get("files")!=signature or not 0<=now-old["at"]<=3600:
        t["observation"]=dict(files=signature,at=now)
        t["note"]="已发现正片，等待下一次文件核验"
        return False
    if now-old["at"]<300:return False
    data=checked(c.fs_file_skim(fid,timeout=4)).get("data",[])
    if len(data)!=1:return False
    row=data[0]
    if (str(row.get("file_id",row.get("fid")))!=fid or str(row.get("area_id",row.get("aid")))!="1"
            or str(row.get("file_size",row.get("size")))!=size
            or str(row.get("sha1",row.get("sha",""))).lower()!=sha):return False
    t["names"]=files(c,t,rows)
    t["verifiedBy"]="目录与文件信息复核"
    t["note"]=""
    return True


def advance(c,db,t,completed,verify=None,blocked=lambda:False,active=None,save=None,inspect_only=False):
    settings=t["settings"]
    # 已在下载的任务只接续同一路径自动补建的移交目录，绝不重定向原下载目录。
    target=settings["target"]
    current=(active or {}).get("target",{})
    if (save and active and active.get("enabled") and settings["account"]==active.get("account")
            and settings["stage"]["id"]==active["stage"]["id"]
            and target["path"]==current.get("path") and target["parent"]==current.get("parent")
            and (target["id"]==current.get("id") or target["id"] in current.get("replaces",[]))):
        validate(c,active,save)
        if active["stage"]["id"]!=settings["stage"]["id"]:
            raise StageError("原暂存目录已删除，请核对原下载任务")
        settings["target"]=active["target"]
    else:
        validate(c,settings)
    ids=[k for k,_ in pathof(c,t["cid"])]
    expected=[settings["stage"]["id"],t["cid"]]
    if t["parent"]!=expected[0]:expected.insert(1,t["parent"])
    if ids[-len(expected):]!=expected:
        raise ValueError("任务目录发生变化")
    if t["phase"] in ("下载中","提交待核对","下载待核对"):
        status=completed.get(t["hash"])
        if t["hash"] in completed:t.pop("observation",None)
        if status in (-1,3):
            if list(listing(c,t["cid"])):
                t.update(phase="下载待核对",note="115 提示失败但目录仍有文件，先核对")
            else:
                t.update(phase="下载失败",note="115 报告失败且任务目录为空")
            return
        if status!=2:
            if t["hash"] in completed:
                t["note"]="115 下载状态不明确，等待核对"
                return
            t["phase"]="下载待核对"
            if not verify_orphan(c,t):return
        try:
            if status==2:t["names"]=files(c,t)
        except ValueError as exc:
            t["phase"]="改名待核对"
            raise
        t["was_live"]=True
        put(db,t,"待改名")
    if inspect_only:return
    if t["phase"]=="改名待核对":
        t["names"]=files(c,t)
        t["was_live"]=True
        put(db,t,"待改名")
    dest=settings["target"]["id"]
    names=t["names"]
    existing={n.casefold():k for k,n,_ in listing(c,dest)}
    if any(v.casefold() in existing and existing[v.casefold()]!=k for k,v in names.items()):
        raise ValueError("移交目录存在同名文件，未覆盖")
    if t["phase"]=="移交待核对":
        if all(existing.get(v.casefold())==k for k,v in names.items()):
            put(db,t,"已移交")
        else:
            t["note"]="移动结果未确认，请检查 115 或 TTD 记录"
        return
    def current():
        rows=contents(c,t["cid"])
        if any(file and k not in names and Path(n).suffix.lower() in VIDEO|SUB for k,n,file in rows):
            raise ValueError("暂存目录新增视频或字幕，暂停移交")
        return {k:n for k,n,file in rows if file}
    source=current()
    if not set(names)<=source.keys():
        raise ValueError("文件已变化，请核对")
    if verify:verify(t)
    if t["phase"]=="待改名":
        if any(source[k] not in (t.get("original",{}).get(k,source[k]),v) for k,v in names.items()):
            raise ValueError("暂存文件已被改名，未覆盖人工修改")
        if blocked():return
        changes=[(k,v) for k,v in names.items() if source[k]!=v]
        if changes:
            if any(v.casefold() in {s.casefold() for s in source.values()} for _,v in changes):
                raise ValueError("暂存目录有同名文件")
            with redirect_stdout(io.StringIO()):
                checked(c.fs_rename(changes,timeout=5))
        if not names.items()<=current().items():
            raise RuntimeError("等待确认改名")
        put(db,t,"待移交")
    if not names.items()<=current().items():
        raise ValueError("移交前文件名发生变化")
    if blocked():return
    if isinstance(c,guard.Client):c.file_slot()
    put(db,t,"移交待核对")
    result=c.fs_move(list(names),dest,timeout=5)
    if isinstance(result,dict) and result.get("state") is False:
        put(db,t,"待移交")
    checked(result)
    moved={k:n for k,n,file in listing(c,dest) if file}
    if names.items()<=moved.items():
        put(db,t,"已移交")
    else:
        t["note"]="115 已受理移动，目标文件待核对，可能已被 TTD 整理"


DOWNLOAD={"下载中","提交待核对","下载待核对"}


def observe_download(c,t,status,pct):
    # 115 仍报告活动时只读，目录里的文件不能当作完成回执。
    now=time.time()
    if t.get("downloadStatus")!=status or (pct is not None and pct!=t.get("progress")):
        t["progressAt"]=now
        t.pop("probeNote",None)
        t.pop("probeAt",None)
    t["downloadStatus"]=status
    if pct is not None:t["progress"]=pct
    if now-t.get("progressAt",0)<1800 or now-t.get("probeAt",0)<1800:return
    t["probeAt"]=now
    if status==0:
        t["probeNote"]="115 仍在排队，等待网盘调度"
        return
    meta={}
    sizes={k:meta.get(k,("",))[0] for k,n,f in contents(c,t["cid"],meta) if f and Path(n).suffix.lower() in VIDEO}
    if sizes and t.get("probeSizes") and sizes!=t["probeSizes"]:t["progressAt"]=now
    t["probeSizes"]=sizes
    t["probeNote"]="目录已有视频，115 仍报下载中，暂不移交" if sizes else "目录未见正片，等待下载"


def poll(c,context,deadline,verify=None,force=False,active=None,save=None,inspect_ids=None,checked_ids=None):
    with closing(database(context)) as db:
        tasks=[json.loads(r[0]) for r in db.execute("SELECT body FROM handoff WHERE phase IN ('提交待核对','下载中','待改名','待移交','移交待核对','改名待核对','下载待核对') ORDER BY updated")]
        now=time.time()
        tasks=[t for t in tasks if (not t.get("paused") or inspect_ids is not None) and (force or t.get("retry_after",0)<=now)]
        inspecting=inspect_ids is not None
        if inspecting:
            tasks=[t for t in tasks if t["id"] in inspect_ids and t["phase"] in DOWNLOAD]
            active=save=None
        download=DOWNLOAD
        # 先处理已下载的文件。离线列表异常不影响已有文件的改名与移交。
        def ready(t):
            return (t["phase"] in download and t.get("confirmedHash")==t["hash"]
                    and 0<=now-t.get("confirmedAt",0)<1800)
        # 每三分钟保留一次等待最久的任务优先权，其他轮先处理已就绪文件。
        tasks.sort(key=lambda t:0 if t["phase"] not in download else 1 if ready(t) else 2)
        if not inspecting and len(tasks)>1 and int(now//60)%3==0:
            oldest=min(tasks,key=lambda t:t.get("lastChecked") or t.get("submittedAt",0))
            if now-(oldest.get("lastChecked") or oldest.get("submittedAt",now))>=300 and not (
                    oldest["phase"] in download and not ready(oldest) and isinstance(c,guard.Client) and guard.poll_due(context)):
                tasks.insert(0,tasks.pop(tasks.index(oldest)))
        completed={}
        needed={t["hash"] for t in tasks if t["phase"] in download and not ready(t)}
        loaded=unavailable=False
        locations={}
        progress={}
        for t in tasks:
            if time.monotonic()>=deadline or (not inspecting and control.blocked(context)):
                break
            if t["phase"] in download and not ready(t) and not loaded:
                wait=guard.poll_due(context,reserve=True) if isinstance(c,guard.Client) else 0
                if wait:
                    if inspecting and not checked_ids:raise guard.Paused("115 下载列表",wait,spacing=True)
                    break
                loaded=True
                page=1
                try:
                    while time.monotonic()<deadline and (inspecting or not control.blocked(context)):
                        r=checked(c.clouddownload_task_list(page,timeout=4))
                        rows=r.get("tasks")
                        if not isinstance(rows,list):raise RuntimeError("115 下载列表格式异常")
                        for row in rows:
                            if not isinstance(row,dict):continue
                            digest=str(row.get("info_hash","")).strip().lower()
                            if digest not in needed:continue
                            dest=str(row.get("wp_path_id") or "")
                            if dest:locations.setdefault(digest,set()).add(dest)
                            pct=str(row.get("percentDone","")).strip()
                            if re.fullmatch(r"[0-9]{1,3}(?:[.][0-9]{1,6})?",pct) and float(pct)<=100:
                                progress[digest]=float(pct)
                            value=str(row.get("status","")).strip()
                            status=int(value) if re.fullmatch(r"-?[0-9]{1,3}",value) else None
                            completed[digest]=status if completed.get(digest,status)==status else None
                        # 缺页或异常页数不能当作下载记录已经消失。
                        pages=int(r.get("page_count",1))
                        if pages<page and not (pages==0 and not rows and page==1):raise ValueError("下载列表分页异常")
                        if needed<=completed.keys() or page>=pages:
                            break
                        page+=1
                    else:unavailable=True
                    # 下载完成是单个任务的回执。下一轮仍须核对账号、路径和实际文件。
                    for item in tasks:
                        if (item["phase"] in download and completed.get(item["hash"])==2
                                and locations.get(item["hash"],{item["cid"]})=={item["cid"]}
                                and item["settings"]["account"]==account(c)):
                            item.update(confirmedHash=item["hash"],confirmedAt=now,lastChecked=now)
                            put(db,item,item["phase"])
                except guard.Paused:raise
                except Exception:
                    unavailable=True
                if time.monotonic()>=deadline or (not inspecting and control.blocked(context)):break
            t["note"]=""
            t["lastChecked"]=time.time()
            failed=True
            try:
                if t["phase"] in download and t["settings"]["account"]!=account(c):
                    raise StageError("115 账号已变化，保留原任务")
                if t["phase"] in download and locations.get(t["hash"],{t["cid"]})!={t["cid"]}:
                    t.pop("observation",None)
                    raise ValueError("115 下载目录与本任务不一致，暂缓移交")
                if t["phase"] in download and unavailable and t["hash"] not in completed:
                    raise RuntimeError("115 下载列表暂不可读，保留原任务等待重试")
                # 下载列表已确认排队或下载中的项目，无需逐项再读三个目录。
                if t["phase"] in download and completed.get(t["hash"]) in (0,1):
                    t.pop("observation",None)
                    t["phase"]="下载中"
                    observe_download(c,t,completed[t["hash"]],progress.get(t["hash"]))
                else:
                    for field in ("downloadStatus","progress","progressAt","probeNote","probeAt","probeSizes"):t.pop(field,None)
                    evidence={t["hash"]:2} if ready(t) else completed
                    legacy=context.get("_heartbeat") and "submittedAt" not in t and not t.get("legacyChecked") and t["phase"] in download
                    advance(c,db,t,evidence,verify,lambda:control.blocked(context),
                            None if legacy else active,None if legacy else save,inspect_only=inspecting or legacy)
                    if legacy:t["legacyChecked"]=True
                if checked_ids is not None:checked_ids.append(t["id"])
                failed=False
            except guard.Paused as exc:
                if exc.spacing:
                    t["retry_after"]=exc.until
                    put(db,t,t["phase"])
                    break
                raise
            except (ValueError,RuntimeError) as exc:
                tb=exc.__traceback__
                while tb.tb_next:
                    tb=tb.tb_next
                local=tb.tb_frame.f_code.co_filename==__file__ or (verify and tb.tb_frame.f_code is getattr(verify,"__code__",None))
                t["note"]=str(exc) if local and not str(exc).isascii() else "暂未完成，请核对授权、目录和文件"
            except Exception:
                t["note"]="115 操作待核对"
            if failed:
                t["errors"]=min(6,t.get("errors",0)+1)
                t["retry_after"]=time.time()+min(3600,300*2**(t["errors"]-1))
            else:
                t.pop("retry_after",None)
                t.pop("errors",None)
            put(db,t,t["phase"])

