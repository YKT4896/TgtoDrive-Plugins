"""本插件的网盘请求调度。调用方持有 control.exclusive，等待时直接交还执行权。"""
from contextlib import closing
from email.utils import parsedate_to_datetime
from pathlib import Path
from time import time as now
import math
import sqlite3
import time
import control


class Paused(RuntimeError):
    def __init__(self,provider,until=0,manual=False,spacing=False,code=""):
        self.provider=provider
        self.until=until
        self.manual=manual
        self.spacing=spacing
        self.wait=max(0,math.ceil(until-now()))
        reason="需在网盘完成安全验证" if manual else "操作间隔保护" if spacing else "请求受限，已暂停"
        super().__init__(provider+" "+reason+("（"+code+"）" if code=="429" else ""))


def retry_at(header,at,fallback=300):
    try:
        text=str(header).strip()
        value=at+int(text) if text.isdecimal() else parsedate_to_datetime(text).timestamp()
        if at<value<=253402300799:return value
    except (TypeError,ValueError,OverflowError,OSError):
        pass
    return at+fallback


def connection(context):
    db=sqlite3.connect(Path(context["data_dir"])/"drive-guard.sqlite3",timeout=1)
    db.execute("""CREATE TABLE IF NOT EXISTS limits(
        provider TEXT PRIMARY KEY, submit_at REAL DEFAULT 0, file_at REAL DEFAULT 0,
        poll_at REAL DEFAULT 0, until REAL DEFAULT 0, manual INTEGER DEFAULT 0, strikes INTEGER DEFAULT 0)""")
    return db


def pauses(context):
    if not (Path(context["data_dir"])/"drive-guard.sqlite3").exists():return []
    with closing(connection(context)) as db:
        return [dict(provider=p,until=t,manual=bool(m)) for p,t,m in db.execute(
            "SELECT provider,until,manual FROM limits WHERE manual OR until>? ORDER BY manual DESC,until",(now(),))]


def confirm(context,provider):
    with closing(connection(context)) as db,db:
        db.execute("UPDATE limits SET manual=0 WHERE provider=? AND manual=1",(provider,))


def pause(context,provider,header=None,manual=False,code=""):
    at=now()
    with closing(connection(context)) as db,db:
        db.execute("BEGIN IMMEDIATE")
        row=db.execute("SELECT until,strikes FROM limits WHERE provider=?",(provider,)).fetchone()
        count=min(5,row[1]+1) if row and at-row[0]<3600 else 1
        fallback=(300,600,1200,1800,3600)[count-1]
        until=0 if manual and not header else retry_at(header,at,fallback)
        db.execute("""INSERT INTO limits(provider,until,manual,strikes) VALUES(?,?,?,?)
            ON CONFLICT(provider) DO UPDATE SET until=max(until,excluded.until),
            manual=max(manual,excluded.manual),strikes=excluded.strikes""",(provider,until,int(manual),count))
        until,manual=db.execute("SELECT until,manual FROM limits WHERE provider=?",(provider,)).fetchone()
    return Paused(provider,until,bool(manual),code=code)


def poll_due(context,reserve=False):
    """下载列表按整批计时，分页不重复占用名额。"""
    with closing(connection(context)) as db,db:
        if reserve:db.execute("BEGIN IMMEDIATE")
        row=db.execute("SELECT poll_at FROM limits WHERE provider='115'").fetchone()
        at=now()
        if row and row[0]>at:return row[0]
        if reserve:
            db.execute("""INSERT INTO limits(provider,poll_at) VALUES('115',?)
                ON CONFLICT(provider) DO UPDATE SET poll_at=excluded.poll_at""",(at+300,))
        return 0


def check(context,provider="115",*,submit=False,file=False,reserve=False):
    with closing(connection(context)) as db,db:
        if reserve:db.execute("BEGIN IMMEDIATE")
        row=db.execute("SELECT submit_at,file_at,until,manual FROM limits WHERE provider=?",(provider,)).fetchone()
        sent,changed,until,manual=row or (0,0,0,0)
        at=now()
        if manual or until>at:raise Paused(provider,until,bool(manual))
        due=max(sent if submit else 0,changed if file else 0)
        if due>at:raise Paused(provider,due,spacing=True)
        if reserve:
            db.execute("INSERT OR IGNORE INTO limits(provider) VALUES(?)",(provider,))
            db.execute("UPDATE limits SET submit_at=?,file_at=? WHERE provider=?",
                       (at+5 if submit else sent,at+2 if file else changed,provider))


def finished(context,provider,*,submit=False,file_delay=0,handoff=False):
    """保留发送前的占位，响应或异常后再从完成时刻延长，绝不缩短已有冷却。"""
    at=now()
    sent=at+5 if submit else at+file_delay if handoff else 0
    changed=at+file_delay if file_delay else 0
    with closing(connection(context)) as db,db:
        db.execute("""UPDATE limits SET submit_at=max(submit_at,?),file_at=max(file_at,?)
                      WHERE provider=?""",(sent,changed,provider))


def inspect(context,provider,response):
    if not isinstance(response,dict) or response.get("state") is True or response.get("success") is True:return
    code=str(response.get("errno") or response.get("errNo") or response.get("code") or "").lower()
    msg=" ".join(str(response.get(k,"")) for k in ("error","message","msg","error_msg"))
    manual=code in ("captcha_required","risk_control","security_verification_required") or any(
        word in msg for word in ("触发风控","账号存在风险","需要安全验证","请完成安全验证","请完成验证码"))
    if manual or code in ("429","rate_limited","too_many_requests") or any(
            word in msg for word in ("请求过于频繁","操作过于频繁","请求频率过高")):
        raise pause(context,provider,response.get("retry_after"),manual,code)


def submit_slot(context,provider,deadline):
    try:check(context,provider,submit=True)
    except Paused as exc:
        wait=exc.until-now()
        if not (exc.spacing and 0<wait<=5 and time.monotonic()+wait+8<deadline):raise
        time.sleep(wait)
        if control.blocked(context):raise
        check(context,provider,submit=True)


class Client:
    """只保留本轮客户端。网盘原始响应、请求参数与授权均不写入限流记录。"""
    def __init__(self,context,client,file_delay=2):
        self.file_delay=file_delay
        self.context=context
        self.client=client

    work_until=0
    page_until=None

    def file_slot(self):
        try:check(self.context,file=True)
        except Paused as exc:
            left=exc.until-now()
            if not (exc.spacing and 0<left<=2.1 and self.work_until>time.monotonic()+left+0.8):raise
            # 仅原生任务内衔接相邻写操作，页面调用或长冷却立即返回。
            time.sleep(left)
            if control.blocked(self.context):raise
            check(self.context,file=True)

    def __getattr__(self,name):
        if name=="user_id":check(self.context)
        method=getattr(self.client,name)
        if not callable(method):return method
        def call(*args,**kwargs):
            file=name in ("fs_mkdir","fs_move","fs_rename")
            submit=name=="clouddownload_task_add_url"
            if file and callable(self.file_delay):
                self.file_delay=self.file_delay()
            if self.work_until and not (file or submit):
                left=self.work_until-time.monotonic()
                if left<0.4:raise Paused("后台分批",now()+1,spacing=True)
                kwargs["timeout"]=min(kwargs.get("timeout",5),left)
            if self.page_until:
                left=self.page_until-time.monotonic()
                if left<0.5:raise RuntimeError("页面时间不足，等待后台核对")
                kwargs["timeout"]=min(kwargs.get("timeout",5),left)
            if file and self.work_until:self.file_slot()
            check(self.context,file=file,submit=submit,reserve=file or submit)
            try:
                result=method(*args,**kwargs)
            except Exception as exc:
                response=getattr(exc,"response",None)
                status=getattr(response,"status_code",None) or getattr(exc,"code",None)
                if str(status)=="429":
                    headers=getattr(response,"headers",None) or getattr(exc,"headers",None) or {}
                    raise pause(self.context,"115",headers.get("Retry-After"),code=str(status)) from None
                for arg in exc.args:
                    if isinstance(arg,dict):inspect(self.context,"115",arg)
                raise
            finally:
                if file or submit:
                    finished(self.context,"115",submit=submit,file_delay=self.file_delay if file else 0,
                             handoff=name=="fs_move")
            inspect(self.context,"115",result)
            return result
        return call
