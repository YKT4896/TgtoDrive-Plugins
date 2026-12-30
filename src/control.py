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
            if op=="start":
                if state["mode"]=="paused":
                    raise ValueError("请先继续或停止已暂停的任务")
                if state["mode"]=="running" and time.time()-state.get("at",0)<60:
                    raise ValueError("已有进行中的检查")
                state.update(mode="running",plan=plan,at=time.time())
            elif op=="pause":
                state["mode"]="paused"
            elif op=="resume":
                state.update(mode="idle",at=0)
            elif op=="stop":
                state.update(mode="stopped",plan=None,at=time.time())
            elif op=="finish":
                if state["mode"]=="running":state.update(mode="idle",plan=None)
            elif op in ("on","off"):
                state["auto"]=op=="on"
            elif op=="touch":
                if state["mode"]=="running":state["at"]=time.time()
            else:raise ValueError("未知控制操作")
            db.execute("INSERT OR REPLACE INTO settings VALUES(1,?)",(json.dumps(state),))
        return state


def blocked(context):
    state=status(context)
    return state["mode"] in ("paused","stopped") or (context.get("_heartbeat") and not state["auto"])


@contextmanager
def exclusive(context):
    with closing(sqlite3.connect(Path(context["data_dir"])/"worker.sqlite3",timeout=0)) as db:
        try:db.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError:
            raise RuntimeError("另一项检查正在执行，请稍后再试") from None
        yield
