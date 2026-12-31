"""持久化运行控制。控制信号与执行锁分开，停止无需等待长请求释放锁。"""
from pathlib import Path
from contextlib import contextmanager,closing
import json,sqlite3,time


def status(context,op=None,plan=None):
    with closing(sqlite3.connect(Path(context["data_dir"])/"control.sqlite3",timeout=2)) as db,db:
        db.execute("CREATE TABLE IF NOT EXISTS settings(id INTEGER PRIMARY KEY,body TEXT)")
        if op:db.execute("BEGIN IMMEDIATE")
        row=db.execute("SELECT body FROM settings WHERE id=1").fetchone()
        state=json.loads(row[0]) if row else dict(mode="idle",auto=True)
        if op:
            if op in ("pause","stop","resume","lost","finish","reclaim") and plan and plan!=state.get("run"):
                raise ValueError("任务已切换，请刷新进度")
            if op=="lost" and (state["mode"]!="running" or time.time()-state.get("at",0)<60):
                return state
            if op=="foreground":state["foregroundAt"]=time.time()
            elif op=="cancel":
                state["cancel"]=dict(id=str(time.time_ns()),all=plan or state.get("cancel",{}).get("all",False))
            elif op=="clear_cancel":
                if state.get("cancel",{}).get("id")==plan:state.pop("cancel",None)
            elif op=="checks":state["checksOff"]=not plan
            elif op=="suspend":state["until"]=plan
            elif op=="start":
                if state.get("cancel"):raise ValueError("后台正在停止，请稍后再试")
                if state["mode"]=="paused":
                    raise ValueError("请先继续或停止已暂停的任务")
                if state["mode"]=="running" and time.time()-state.get("at",0)<60:
                    raise ValueError("已有进行中的检查")
                state.update(mode="running",completed=[],plan=plan,at=time.time(),run=str(time.time_ns()),
                             progress=dict(phase="start",index=0,accepted=0,queued=0,here=0),interrupted=False)
            elif op in ("pause","lost"):
                state.update(mode="paused",interrupted=op=="lost")
            elif op in ("resume","reclaim"):
                if op=="reclaim" and not (state.get("interrupted") and state.get("auto")):return state
                state.update(mode="idle",at=0)
            elif op=="stop":
                state.update(mode="stopped",plan=None,at=time.time())
            elif op=="finish":
                if state["mode"]=="running":state.update(mode="idle",plan=None)
            elif op in ("on","off"):
                state["auto"]=op=="on"
            elif op in ("begin","receipt"):
                if state.get("run")!=plan["run"] or state["mode"] not in ("running","paused"):return state
                if state["mode"]=="paused" and op=="begin":return state
                state["at"]=time.time()
                progress=state.setdefault("progress",{})
                ids=(state.get("plan") or {}).get("ids",[])
                if op=="begin":
                    progress.update(phase=plan["phase"],done=False)
                    if plan["id"] in ids:
                        i=ids.index(plan["id"])
                        if i!=progress.get("index"):progress.update(here=0,queued=0)
                        progress["index"]=i
                else:
                    completed=state.setdefault("completed",[])
                    for fid in plan.get("omitted",[])+[plan.get("success")]:
                        if fid in ids and fid not in completed:completed.append(fid)
                    if plan.get("omitted") and state.get("plan"):
                        state["plan"]["ids"]=[k for k in ids if k not in plan["omitted"]]
                    progress["accepted"]=progress.get("accepted",0)+plan["accepted"]
                    progress["here"]=progress.get("here",0)+plan["accepted"]
                    progress.update(queued=plan["queued"],done=plan["done"])
            elif op=="touch":
                if state["mode"]=="running":state["at"]=time.time()
            else:raise ValueError("未知控制操作")
            if state["mode"] in ("idle","stopped"):
                for key in ("interrupted","progress","run","completed"):state.pop(key,None)
            db.execute("INSERT OR REPLACE INTO settings VALUES(1,?)",(json.dumps(state),))
        return state


def foreground(state):
    return "foregroundAt" in state and 0<=time.time()-state["foregroundAt"]<60


def blocked(context):
    state=status(context)
    if context.get("_autoScan") and state.get("checksOff"):return True
    if context.get("_heartbeat") and (state.get("cancel") or not state["auto"] or state.get("until",0)>time.time() or foreground(state)):return True
    if context.get("_maintenance") and state.get("interrupted") and state["mode"]=="paused":
        return False
    return state["mode"] in ("paused","stopped")


@contextmanager
def exclusive(context):
    with closing(sqlite3.connect(Path(context["data_dir"])/"worker.sqlite3",timeout=0)) as db:
        try:db.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError:
            raise RuntimeError("另一项检查正在执行，请稍后再试") from None
        yield
