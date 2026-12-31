"""跟踪 115 文件身份和整理结果。只有明确证据才能释放去重。"""
import json
import sqlite3
import time
import follow
from contextlib import closing
from pathlib import Path
from urllib.parse import urlencode

import series
import staging
import drive_guard as guard

FAILED={"下载失败","文件缺失"}
ARCHIVE={"已入库","已移交","移交待核对","整理失败","待核对"}
TERMINAL=FAILED|{"已忽略","已换源","已归档"}


def video(t):
    names=t.get("names",{})
    ids=[k for k,n in names.items() if Path(n).suffix.lower() in staging.VIDEO]
    return ids[0] if len(ids)==1 else None


def history_rows(data,source):
    if isinstance(data,dict):
        if data.get("source",source)!=source:raise ValueError("记录来源不符")
        data=data.get("source_data",data)
        if isinstance(data,dict) and not data.get("error") and data.get("source",source)==source:
            data=data.get("records",data.get("items"))
    if not isinstance(data,list) or not all(isinstance(x,dict) for x in data):
        raise ValueError("历史记录暂不可读")
    return [x for x in data if x.get("source",source)==source]


def pick_history(get,t,fid):
    # 只接受相同来源、相同文件 ID 的整理记录。同名无法证明归属。
    if not get:
        return None
    if t.get("record") and t.get("last_result")=="success":
        return "success"
    def match(records):
        rows=[x for x in records if x.get("source")=="115网盘" and str(x.get("file_id"))==fid
              and str(x.get("id","")).isdigit()]
        if not rows:
            return None
        row=max(rows,key=lambda r:int(r["id"]))
        if int(row["id"])<int(t.get("record",0)):
            return None
        status=row.get("status_category") or row.get("status")
        if status in ("completed","success") and row.get("target_path"):
            for field,key in (("season_num","season"),("episode_num","ep")):
                expected=t.get("target_"+key,t.get(key))
                if expected and row.get(field) not in (None,"") and str(row[field])!=str(expected):
                    return "conflict"
            t.update(record=str(row["id"]),last_result="success")
            return "success"
        if status in ("unrecognized","failed","error"):
            t.update(record=str(row["id"]),last_result="failed")
            return "failed"
    data=get("/api/organize-history?"+urlencode(dict(source="115网盘",keyword=t["names"][fid],page=1,limit=50)))
    return match(history_rows(data,"115网盘"))


def inspect_file(c,t,get,now):
    fid=video(t)
    if not fid or staging.account(c)!=t["settings"]["account"]:
        raise ValueError("无法核实文件或网盘账号")
    r=staging.checked(c.fs_file_skim(fid,timeout=4))
    rows=[x for x in r["data"] if str(x.get("file_id",x.get("fid","")))==fid]
    if len(rows)!=1:
        raise ValueError("文件状态未知")
    info=rows[0]
    area=str(info.get("area_id",info.get("aid","")))
    if area in ("7","120"):
        if not t.get("was_live"):
            t["note"]="原文件不在网盘，缺少之前的有效记录，请核对"
            return
        if not t.get("missing_since"):
            t.update(missing_since=now,note="疑似删除，等待再次核对")
        elif now-t["missing_since"]>=180:
            t.update(phase="文件缺失",note="两次确认文件已删除，可补集")
        return
    if area!="1":
        raise ValueError("无法确认网盘状态")
    t.pop("missing_since",None)
    t.update(was_live=True,note="")
    try:
        result=pick_history(get,t,fid)
    except (RuntimeError,ValueError,TypeError,KeyError,OSError):
        t["note"]="115 文件仍在，TTD 整理记录暂不可读，请核对本体授权"
        return
    if result=="success":
        t.update(phase="已入库",verified=now)
    elif result=="conflict":
        t.update(phase="整理失败",note="TTD 整理季集与任务不符，请核对文件")
    elif result=="failed":
        t.update(phase="整理失败",note="TTD 未识别或整理失败，文件仍在网盘，请核对原文件")
    elif t["phase"]=="移交待核对":
        # 移动超时后只读核验目标文件 ID 与名称，绝不重发移动。
        moved={k:n for k,n,file in staging.listing(c,t["settings"]["target"]["id"]) if file}
        if t["names"].items()<=moved.items():
            t.update(phase="已移交",note="")
        else:
            t["note"]="移动结果未确认，请核对中转目录和整理记录"
    elif t["phase"]!="已入库":
        t["note"]="文件存在，尚无匹配的整理记录"


def jobs_path(context):
    return Path(context["data_dir"])/"mikan.sqlite3"


def release(context,task):
    path=jobs_path(context)
    if not path.exists():
        return
    with closing(sqlite3.connect(path)) as db,db:
        db.execute("UPDATE jobs SET status='failed',ticket=NULL WHERE id=? AND status IN ('hold','done')",(task["id"],))


def check(c,context,get,deadline,force=False,targets=None,checked=None):
    now=time.time()
    changed=False
    with closing(staging.database(context)) as db:
        if targets is not None:
            if not targets:return False
            marks=",".join("?" for _ in targets)
            rows=db.execute(f"SELECT body FROM handoff WHERE id IN ({marks}) ORDER BY updated",tuple(targets)).fetchall()
        else:
            rows=db.execute("SELECT body FROM handoff WHERE phase IN ("+",".join("?" for _ in ARCHIVE)+") ORDER BY updated",tuple(ARCHIVE)).fetchall()
        for raw, in rows:
            t=json.loads(raw)
            if targets is not None and t["id"] not in targets:continue
            if t.get("paused") and targets is None:continue
            if t["phase"] in FAILED:
                continue
            if t["phase"] not in ARCHIVE or (not force and t.get("next_check",0)>now):
                continue
            if time.monotonic()>=deadline:
                break
            old=t["phase"]
            try:
                inspect_file(c,t,get,now)
                if checked is not None:checked.append(t["id"])
            except guard.Paused:raise
            except Exception:
                t["note"]="115 文件身份暂时无法核实，请检查网盘连接和账号"
            t["lastChecked"]=time.time()
            if t.get("note") and not t.get("missing_since"):
                t["check_errors"]=min(6,t.get("check_errors",0)+1) if old==t["phase"] else 1
                delay=min(3600,180*2**(t["check_errors"]-1))
            else:
                t.pop("check_errors",None)
                delay=86400 if t["phase"]=="已入库" and not t.get("note") else 180
            t["next_check"]=now+delay
            staging.put(db,t,t["phase"])
            if t["phase"] in FAILED:
                release(context,t)
                changed=True
            changed |= old!=t["phase"]
    return changed


def tasks(context,ids=None,phase=None):
    if not (Path(context["data_dir"])/"handoff.sqlite3").exists():
        return {}
    with closing(staging.database(context)) as db:
        if ids is not None:
            if not ids:return {}
            marks=",".join("?" for _ in ids)
            rows=db.execute(f"SELECT id,body FROM handoff WHERE id IN ({marks})",tuple(ids))
        elif phase:
            rows=db.execute("SELECT id,body FROM handoff WHERE phase=?",(phase,))
        else:
            rows=db.execute("SELECT id,body FROM handoff ORDER BY updated DESC")
        return {key:json.loads(body) for key,body in rows}


def sync_jobs(context,known=None):
    if not jobs_path(context).exists():return
    ledger=known if known is not None else tasks(context)
    if not ledger:return
    with closing(sqlite3.connect(jobs_path(context))) as db,db:
        failed=[(k,) for k,t in ledger.items() if t["phase"] in FAILED]
        db.executemany("UPDATE jobs SET status='failed',ticket=NULL WHERE id=? AND status IN ('done','hold')",failed)
        # 115 提交超时后，只有实际找到该任务的正片才解除待核对。
        confirmed=[(k,) for k, in db.execute("SELECT id FROM jobs WHERE status='hold'")
                   if ledger.get(k,{}).get("was_live") and ledger[k]["phase"] not in TERMINAL]
        db.executemany("UPDATE jobs SET status='done',ticket=NULL,link='' WHERE id=? AND status='hold'",confirmed)


def position(t,shows):
    sid=t.get("sid")
    return shows.get(sid,{}).get("alias",sid),t["ep"]


def reservations(known,shows):
    """未同步到当前库存的整理成功记录也要保护，直到明确丢失。"""
    active=set()
    waiting=set()
    for t in known.values():
        if t["phase"] in TERMINAL:continue
        sid,ep=position(t,shows)
        x=shows.get(sid,{})
        waiting.add((sid,ep))
        if t["phase"]!="已入库" or not follow.verified(x) or ep not in x.get("inventory",[]):
            active.add((sid,ep))
    return active,waiting


def index(context,shows,known=None):
    result={}
    for t in (known if known is not None else tasks(context)).values():
        sid,ep=position(t,shows)
        if not sid or t["phase"] in TERMINAL:
            continue
        info=result.setdefault(sid,dict(library=set(),downloaded=set(),processing=set()))
        if t["phase"]=="已入库" and not t.get("missing_since") and time.time()-t.get("verified",0)<90000:
            info["library"].add(ep)
        elif video(t):
            info["downloaded"].add(ep)
        else:
            info["processing"].add(ep)
    return result


def display_phase(t,shows):
    if t["phase"] in staging.DOWNLOAD:
        if (t.get("confirmedHash") and t["confirmedHash"]==t.get("hash")
                and 0<=time.time()-t.get("confirmedAt",0)<1800):return "已下载"
        if t.get("downloadStatus")==0:return "网盘排队中"
        if t["phase"]=="下载中" and not t.get("lastChecked"):return "已提交待查询"
    if t["phase"]=="已入库":
        sid,ep=position(t,shows)
        show=shows.get(sid,{})
        if not follow.verified(show) or ep not in show.get("inventory",[]):
            return "已整理，待核实"
    return t["phase"]


def elapsed(task):
    events=task.get("events",[])
    since=max(events[-1][0] if events else 0,task.get("progressAt") or 0)
    return max(0,int(time.time()-since)) if since else 0


def overview(known,shows):
    counts={}
    rows=[]
    active={position(t,shows) for t in known.values() if t["phase"] not in TERMINAL}
    for t in known.values():
        phase=display_phase(t,shows)
        if phase in FAILED and position(t,shows) in active:phase="已换源"
        counts[phase]=counts.get(phase,0)+1
        note=t.get("note")
        if not t.get("paused") and phase not in TERMINAL|{"已入库"} and elapsed(t)>=21600:
            note="超过 6 小时未推进，请核对"+(" · "+note if note else "")
        if phase not in ("已归档","已换源","已忽略") and note and len(rows)<10:
            rows.append([t["stem"],phase,note,t.get("sid",""),t["ep"]])
    return dict(counts=counts,rows=rows)


def page(context,state,offset=0,issues=False,category=None,season=None,episodes=None,query="",group=False,all_ids=False,drive="",compact=False,limit=30,known=None,origin="",wait=0):
    shows=state.get("series",{})
    rows=[]
    if category=="retained":known={}
    if known is None:known=tasks(context)
    providers={}
    direct_count=None
    replaced={position(t,shows) for t in known.values() if t["phase"] not in TERMINAL}
    for t in known.values():
        sid,ep=position(t,shows)
        phase=display_phase(t,shows)
        if phase=="已归档":
            continue
        if phase in FAILED and (sid,ep) in replaced:
            phase="已换源"
        ignored=ep in shows.get(sid,{}).get("ignored",[])
        rows.append(dict(id=t["id"],title=t["stem"],original=list(t.get("original",{}).values())[:5],phase=phase,note=t.get("note",""),
                         files=list(t.get("names",{}).values())[:5],events=t.get("events",[]),checkable=t["phase"] in ARCHIVE|staging.DOWNLOAD,ignored=ignored,sid=sid,ep=ep,attempt=t.get("attempt",1),
                         paused=bool(t.get("paused")),pausable=t["phase"] not in TERMINAL|{"已入库"},progressAt=t.get("progressAt"),probeNote=t.get("probeNote"),lastChecked=t.get("lastChecked"),observedName=t.get("observedName"),fileBytes=t.get("fileBytes"),
                         evidence=t.get("verifiedBy"),nextCheck=t.get("next_check" if t["phase"] in ARCHIVE else "retry_after",0) if t["phase"] not in TERMINAL else 0,
                         issue=phase!="已换源" and bool(t.get("note") or phase in FAILED|{"整理失败","改名待核对","提交待核对","移交待核对"})))
    if jobs_path(context).exists():
        with closing(sqlite3.connect(jobs_path(context))) as db:
            # 无库存重排、隐藏或混合任务时，直转列表可在 SQL 中分页。
            fast=not (origin or wait or known or category or drive or season or query or group or issues or compact or all_ids or
                      state.get("hidden_jobs") or any(x.get("ignored") or follow.verified(x) for x in shows.values()))
            if fast and db.execute("SELECT 1 FROM sqlite_master WHERE name='jobs'").fetchone():
                direct_count=db.execute("SELECT count(*) FROM jobs WHERE status IN ('done','hold','failed','queue')").fetchone()[0]
                if offset>=direct_count:offset=max(0,((direct_count-1)//limit)*limit)
            if category=="retained":
                rows=[dict(id=key,sid=shows.get(k,{}).get("alias",k),ep=ep,title=title,phase="已停止跟踪",issue=False,ignored=False)
                      for key,(k,ep,title) in locks(db).items()]
            jobs=db.execute("SELECT id,title,status FROM jobs WHERE status IN ('done','hold','failed','queue') ORDER BY rowid DESC") if category!="retained" and db.execute("SELECT 1 FROM sqlite_master WHERE name='jobs'").fetchone() else ()
            if direct_count is not None:
                direct_bad=db.execute("SELECT count(*) FROM jobs WHERE status IN ('hold','failed')").fetchone()[0]
                jobs=db.execute("SELECT id,title,status FROM jobs WHERE status IN ('done','hold','failed','queue') ORDER BY status IN ('hold','failed') DESC,rowid DESC LIMIT ? OFFSET ?",(limit,offset)).fetchall()
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='job_targets'").fetchone():
                if direct_count is None:providers=dict(db.execute("SELECT id,provider FROM job_targets"))
                elif jobs:providers=dict(db.execute("SELECT id,provider FROM job_targets WHERE id IN ("+",".join("?" for _ in jobs)+")",[j[0] for j in jobs]))
            for jid,title,status in jobs:
                if jid in known:
                    continue
                p=series.parse(title)
                sid=shows.get(p[0],{}).get("alias",p[0]) if p else None
                ep=p[3] if p else None
                phase={"done":"已受理","hold":"提交待核对","failed":"文件缺失","queue":"待提交"}[status]
                inv=shows.get(sid,{})
                if status=="done" and follow.verified(inv) and ep in inv.get("inventory",[]):
                    phase="库存已确认"
                rows.append(dict(id=jid,title=title,phase=phase,sid=sid,ep=ep,ignored=ep in inv.get("ignored",[]),
                        issue=status in ("hold","failed"),note="TTD 直转，无法跟踪具体文件" if phase=="已受理" else ""))
    if origin:
        matches=set()
        if jobs_path(context).exists():
            with closing(sqlite3.connect(jobs_path(context))) as db:
                if db.execute("SELECT 1 FROM sqlite_master WHERE name='origins'").fetchone():
                    matches={key for key, in db.execute("SELECT id FROM origins WHERE label=?",(origin,))}
        rows=[r for r in rows if r["id"] in matches]
    if category=="retained":category=None
    for r in rows:
        r["drive"]="115" if r["id"] in known else providers.get(r["id"],r["id"].split(":")[-1])
        if r["drive"] not in ("115","123","guangya"):r["drive"]=""
    if drive:rows=[r for r in rows if r["drive"]==drive]
    if season:
        rows=[r for r in rows if r["sid"]==season and (not episodes or r["ep"] in episodes)]
    if query:
        rows=[r for r in rows if query.casefold() in " ".join([r["title"],*r.get("original",[]),str(r["ep"] or ""),r["phase"],shows.get(r["sid"],{}).get("name","")]).casefold()]
    hidden=set(state.get("hidden_jobs",[]))
    for r in rows:
        r["done"]=not r["issue"] and r["phase"] in ("已入库","库存已确认","已换源","已归档")
        r["hidden"]=r["id"] in hidden and r["phase"]!="已停止跟踪"
        r["orphan"]=r["sid"] not in shows
        r["name"]=shows.get(r["sid"],{}).get("name","")
        r["season"]=shows.get(r["sid"],{}).get("season")
        threshold=600 if r["phase"] in ("已下载","待改名","改名待核对","待移交","移交待核对") else 3600 if r["phase"]=="已整理，待核实" else 1800
        age=r["waitingSeconds"]=0 if r["done"] or r.get("paused") else elapsed(r)
        r["stalled"]=age>=threshold
        if age>=21600:r["issue"]=True
    rows=[r for r in rows if r["hidden"]==(category=="hidden") and r["waitingSeconds"]>=wait]
    rows.sort(key=lambda r:(r["name"],r["sid"] or "",r["ep"] or 0) if group else (not r["issue"],r["done"],r["ignored"]))
    phases={"queue":{"待提交"},"rename":{"已下载","待改名","改名待核对"},"handoff":{"待移交","移交待核对"},
            "sync":{"已整理，待核实"},"library":{"已入库","库存已确认"}}
    if category in phases:
        rows=[r for r in rows if r["phase"] in phases[category]]
        category=None
    if category in ("active","paused"):
        rows=[r for r in rows if (r.get("paused") if category=="paused" else not r["done"] and not r.get("paused") and r["phase"] not in FAILED)]
        category=None
    if category=="orphan":
        rows=[r for r in rows if r["orphan"]]
        category=None
    if category in ("hidden","failed","stalled","checkable","organize_failed"):
        rows=[r for r in rows if {"hidden":r["hidden"],"failed":r["phase"] in FAILED,"stalled":r["stalled"],"checkable":r.get("checkable"),"organize_failed":r["phase"]=="整理失败"}[category]]
        category=None
    bad=sum(1 for r in rows if r["issue"])
    if category:
        def section(r):
            if r["issue"]:return "issues"
            if r["phase"] in ("已入库","库存已确认","已换源","已归档"):return "done"
            if r["phase"] in ("已整理，待核实","已下载","已移交","已改名","等待整理","待改名","待移交"):return "organize"
            if r["phase"] in ("已受理","已提交待查询","待提交"):return "verify"
            return "working"
        rows=[r for r in rows if section(r)==category]
    if issues:
        rows=[r for r in rows if r["issue"]]
    if all_ids:return {r["id"] for r in rows}
    if compact:
        fields=("id","phase","orphan","done","issue","hidden","checkable","sid","ep","ignored","pausable","paused")
        def short(r):
            v={k:r[k] for k in fields if k in r}
            if r.get("events"):v["events"]=[r["events"][-1][:1]]
            return v
        return dict(rows=[short(r) for r in rows[offset:offset+500]],count=len(rows),issues=bad,offset=offset)
    if direct_count is None and offset>=len(rows) and offset:offset=max(0,((len(rows)-1)//limit)*limit)
    visible=rows if direct_count is not None else rows[offset:offset+limit]
    if visible and jobs_path(context).exists():
        with closing(sqlite3.connect(jobs_path(context))) as db:
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='origins'").fetchone():
                marks=",".join("?" for _ in visible)
                origins=dict(db.execute(f"SELECT id,label FROM origins WHERE id IN ({marks})",[x["id"] for x in visible]))
                for item in visible:item["origin"]=origins.get(item["id"])
    if direct_count is not None:return dict(rows=visible,count=direct_count,issues=direct_bad,offset=offset)
    return dict(rows=visible,count=len(rows),issues=bad,offset=offset)


def protect_legacy(context):
    """旧队列没有可靠的自动或手动来源。仅冻结未提交记录，保留原链接及状态备份。"""
    path=jobs_path(context)
    if not path.exists():return
    with closing(sqlite3.connect(path,timeout=2)) as db,db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='jobs'").fetchone():return
        legacy=db.execute("SELECT id,title FROM jobs WHERE status='queue'").fetchall()
        if not legacy:return
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS stopped_jobs(id TEXT PRIMARY KEY,sid TEXT,ep INTEGER,title TEXT)")
        db.execute("CREATE TABLE IF NOT EXISTS dedup(id TEXT PRIMARY KEY,sid TEXT,ep INTEGER,disk TEXT)")
        for key,title in legacy:
            part=series.parse(title)
            sid,ep=(part[0],part[3]) if part else (None,None)
            db.execute("INSERT OR IGNORE INTO stopped_jobs VALUES(?,?,?,?)",(key,sid,ep,"旧版未提交 · "+title))
            db.execute("INSERT OR IGNORE INTO dedup VALUES(?,?,?,?)",(key,sid,ep,key.rsplit(":",1)[-1]))
            db.execute("UPDATE jobs SET status='legacy' WHERE id=? AND status='queue'",(key,))


def locks(db):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='stopped_jobs'").fetchone():return {}
    return {key:(sid,ep,title) for key,sid,ep,title in db.execute("SELECT * FROM stopped_jobs")}


def stopped(context,shows):
    if not jobs_path(context).exists():return set()
    with closing(sqlite3.connect(jobs_path(context))) as db:
        return {(shows.get(k,{}).get("alias",k),ep) for k,ep,_ in locks(db).values() if k and ep}


def recover_deleted(db,shows,ledger,eligible):
    """旧版清理记录只在同期库存明确缺集、没有其他任务时解除。"""
    busy={position(t,shows) for t in ledger.values() if t["phase"] not in TERMINAL}
    for title, in db.execute("SELECT title FROM jobs WHERE status IN ('hold','done','queue')"):
        part=series.parse(title)
        if part:busy.add((shows.get(part[0],{}).get("alias",part[0]),part[3]))
    retained=locks(db)
    recovered=[]
    gaps={}
    for jid,sid,ep in db.execute("SELECT id,sid,ep FROM dedup WHERE sid IS NOT NULL"):
        sid=shows.get(sid,{}).get("alias",sid)
        if jid in retained or not sid or sid not in shows or (sid,ep) in busy:continue
        x=shows[sid]
        if sid not in gaps:
            gaps[sid]=follow.missing(x)-set(x.get("ignored",[]))-set(x.get("owned",[]))
        if ep in gaps[sid] and not x.get("stop") and not x.get("unfollowed") and eligible(sid,ep):
            recovered.append((jid,))
    if recovered:
        with db:db.executemany("DELETE FROM dedup WHERE id=?",recovered)
    return busy


def delete_records(context,state,payload):
    """双库事务。旧页面按原保护策略，新页面将删除选择绑定到确认令牌。"""
    import hashlib
    ids=payload.get("ids")
    if not isinstance(ids,list) or not 1<=len(ids)<=500 or any(not isinstance(i,str) or not i for i in ids):
        raise ValueError("请选择 1 至 500 条任务")
    ids=list(dict.fromkeys(ids))
    ledger=Path(context["data_dir"])/"handoff.sqlite3"
    mode=payload.get("mode","legacy")
    if mode not in ("legacy","keep","release"):raise ValueError("未知删除模式")
    if not ledger.exists() and not jobs_path(context).exists():raise ValueError("任务已变化，请刷新")
    with closing(sqlite3.connect(jobs_path(context),timeout=2)) as db,db:
        if ledger.exists():db.execute("ATTACH DATABASE ? AS stage",(str(ledger),))
        db.execute("BEGIN IMMEDIATE")
        tables={t for t, in db.execute("SELECT name FROM main.sqlite_master WHERE type='table'")}
        staged=ledger.exists() and db.execute("SELECT 1 FROM stage.sqlite_master WHERE name='handoff'").fetchone()
        plan=[]
        protected=0
        stopped=0
        marks=",".join("?" for _ in ids)
        def selected(table,fields,exists):
            if not exists:return {}
            return {key:tuple(values) for key,*values in db.execute(
                f"SELECT id,{fields} FROM {table} WHERE id IN ({marks})",ids)}
        retained=selected("stopped_jobs","sid,ep,title","stopped_jobs" in tables)
        jobs=selected("jobs","status,title,ticket","jobs" in tables)
        staged_rows=selected("stage.handoff","phase,updated,body",staged)
        for key in ids:
            job=jobs.get(key)
            row=staged_rows.get(key)
            if not job and not row and key in retained and mode=="release":
                plan.append((key,None,None))
                continue
            if not job and not row:raise ValueError("任务已变化，请刷新后重选")
            if mode!="legacy":
                if (row and row[0] not in TERMINAL) or (job and job[0] in ("done","hold")):stopped+=1
            elif row and (row[0] not in TERMINAL|ARCHIVE or row[0]=="移交待核对"):
                # 下载尚未结束时不能丢掉文件跟踪。异常移交允许显式解除。
                if row[0] not in ("待移交","移交待核对","改名待核对","待改名") or not json.loads(row[2]).get("note"):
                    protected+=1
                    continue
                stopped+=1
            plan.append((key,job,row))
        token=hashlib.sha256(json.dumps([ids,plan,protected,mode,[retained.get(k) for k in ids]]).encode()).hexdigest()
        if payload.get("confirmed") is not True:
            return dict(token=token,count=len(plan),protected=protected,stopped=stopped)
        if token!=payload.get("token"):raise ValueError("任务状态已变化，请重新预览")
        if stopped and payload.get("stopTracking") is not True:raise ValueError("请确认停止跟踪所选任务")
        if mode=="release" and payload.get("allowRetry") is not True:raise ValueError("请先核实网盘并确认允许重新下载")
        db.execute("CREATE TABLE IF NOT EXISTS stopped_jobs(id TEXT PRIMARY KEY,sid TEXT,ep INTEGER,title TEXT)")
        db.execute("CREATE TABLE IF NOT EXISTS dedup(id TEXT PRIMARY KEY,sid TEXT,ep INTEGER,disk TEXT)")
        shows=state.get("series",{})
        for key,job,row in plan:
            part=series.parse(job[1]) if job else None
            task=json.loads(row[2]) if row else {}
            sid=task.get("sid") or (part[0] if part else None)
            sid=shows.get(sid,{}).get("alias",sid)
            ep=task.get("ep") or (part[3] if part else None)
            disk=key.rsplit(":",1)[-1]
            if "job_targets" in tables:
                dest=db.execute("SELECT provider FROM job_targets WHERE id=?",(key,)).fetchone()
                if dest:disk=dest[0]
            # 新页面明确决定保留或解除。旧页面仅保留已受理且未失败的标记。
            if mode=="release":
                db.execute("DELETE FROM stopped_jobs WHERE id=?",(key,))
            if mode=="keep":
                db.execute("INSERT OR REPLACE INTO stopped_jobs VALUES(?,?,?,?)",(key,sid,ep,task.get("stem") or (job[1] if job else key)))
            if mode=="keep" or (mode=="legacy" and (not job or job[0] in ("done","hold")) and task.get("phase") not in FAILED):
                db.execute("INSERT OR REPLACE INTO dedup VALUES(?,?,?,?)",(key,sid,ep,disk))
            else:
                db.execute("DELETE FROM dedup WHERE id=?",(key,))
        deleted={r[0] for r in plan}
        if deleted:
            marks=",".join("?" for _ in deleted)
            for table in ("jobs","selection","job_targets","rejected","origins","automatic","stage.handoff"):
                if table in tables or (table=="stage.handoff" and staged):
                    db.execute(f"DELETE FROM {table} WHERE id IN ({marks})",tuple(deleted))
        state["hidden_jobs"]=[k for k in state.get("hidden_jobs",[]) if k not in deleted]
        return dict(deleted=len(plan),protected=protected)


def manage(context,state,ids,op,confirmed,partial=False,wake=None):
    if op in ("suspend","proceed"):
        if not isinstance(ids,list) or not 1<=len(ids)<=500 or not all(isinstance(k,str) for k in ids):
            raise ValueError("请重新选择任务")
        selected=tasks(context,ids)
        if set(selected)!=set(ids) or any(t["phase"] in TERMINAL|{"已入库"} for t in selected.values()):
            raise ValueError("任务已变化，请刷新")
        with closing(staging.database(context)) as db,db:
            for task in selected.values():
                task["paused"]=op=="suspend"
                db.execute("UPDATE handoff SET body=? WHERE id=?",(json.dumps(task),task["id"]))
        return
    if op in ("hide","unhide"):
        if not isinstance(ids,list) or not 1<=len(ids)<=500 or not all(isinstance(k,str) for k in ids):
            raise ValueError("请选择任务记录")
        hidden=set(state.get("hidden_jobs",[]))
        if op=="hide":
            allowed=page(context,state,all_ids=True)
            if set(ids)-allowed:raise ValueError("任务状态已变化，请刷新")
            hidden.update(ids)
        else:hidden.difference_update(ids)
        state["hidden_jobs"]=sorted(hidden)
        return
    if not isinstance(ids,list) or not ids or len(ids)>500 or op not in ("ignore","restore","retry","missing","alternate"):
        raise ValueError("请选择 1 至 500 项任务")
    if op in ("retry","missing","alternate") and confirmed is not True:
        raise ValueError("请先核对网盘已无文件及进行中的任务")
    shows=state.get("series",{})
    known=tasks(context)
    with closing(sqlite3.connect(jobs_path(context))) as jobs,closing(staging.database(context)) as db,jobs:
        todo=[]
        targets=set()
        rejected={}
        if not all(isinstance(j,str) for j in ids):raise ValueError("无效的任务编号")
        active={position(v,shows) for v in known.values() if v["phase"] not in TERMINAL}
        if op in ("retry","alternate"):
            for jid,title in jobs.execute("SELECT id,title FROM jobs WHERE status IN ('done','hold','queue')"):
                if jid in known:continue
                p=series.parse(title)
                if p:active.add((shows.get(p[0],{}).get("alias",p[0]),p[3]))
        for jid in dict.fromkeys(ids):
            try:
                row=jobs.execute("SELECT title,status FROM jobs WHERE id=?",(jid,)).fetchone()
                if not row:
                    raise ValueError("任务已变化，请刷新")
                p=series.parse(row[0])
                if not p:
                    raise ValueError("此资源没有明确的季集信息")
                sid=shows.get(p[0],{}).get("alias",p[0])
                if sid not in shows:
                    raise ValueError("番剧信息已变更")
                t=known.get(jid)
                if op in ("retry","alternate") and (sid,p[3]) in active:
                    raise ValueError("同集已有其他任务，请先核对")
                if op in ("retry","alternate") and row[1]!="failed":
                    raise ValueError("请先确认文件缺失或下载失败")
                if op=="missing" and (row[1] not in ("done","hold") or (t and t["phase"] not in ARCHIVE)):
                    raise ValueError("仍在处理的任务不能标记缺失")
                if op in ("retry","alternate","missing"):
                    if (sid,p[3]) in targets:
                        raise ValueError("同集选择了多条记录，请每集仅选一个资源")
                    targets.add((sid,p[3]))
                    if follow.verified(shows[sid]) and p[3] in shows[sid].get("inventory",[]):
                        raise ValueError("Emby 已收录此集，未执行重复补集")
                todo.append((jid,sid,p[3],t))
            except ValueError as exc:
                if not partial:raise
                rejected[jid]=str(exc)
        if op in ("ignore","restore") and todo:
            state["undo"]=[["ignored"],{sid:[{"ignored":shows[sid]["ignored"]} if "ignored" in shows[sid] else {},{}] for _,sid,_,_ in todo}]
        for jid,sid,ep,t in todo:
            show=shows[sid]
            skipped=set(show.get("ignored",[]))
            if op=="ignore":
                skipped.add(ep)
            else:
                skipped.discard(ep)
            show["ignored"]=sorted(skipped)
            if op in ("ignore","restore"):
                state["undo"][1][sid][1]={"ignored":show["ignored"]}
                continue
            if op=="missing":
                if t:
                    t.update(note="手动确认文件已删除")
                    staging.put(db,t,"文件缺失")
                jobs.execute("UPDATE jobs SET status='failed',ticket=NULL WHERE id=?",(jid,))
            if op=="retry":
                if t:
                    staging.put(db,t,"已归档")
                jobs.execute("UPDATE jobs SET status='absent',ticket=NULL WHERE id=?",(jid,))
            if op in ("alternate","retry"):
                if wake is not None:wake.add(sid)
                state.get("picks",{}).get(sid,{}).pop(str(ep),None)
                show.setdefault("retry_episodes",{})[str(ep)]="" if op=="alternate" else jid
            show.pop("inventory_time",None)
            show.pop("inventory",None)
        return rejected
