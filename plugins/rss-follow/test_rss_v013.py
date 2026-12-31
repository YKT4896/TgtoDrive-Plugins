import sys,time,unittest,json,tempfile
from pathlib import Path
from unittest.mock import patch
import test_rss_v012 as old
from test_rss_v012 import p,s,Disk
import reconcile as r


class Recovery(unittest.TestCase):
    def setUp(self):
        import itertools
        self.enterContext(patch.object(p.guard,"now",side_effect=itertools.count(1800000000,301)))
        d=tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.c=Disk()
        self.opts=s.setup(self.c,"auto","1")
        self.feed="https://example.org/rss"
        self.params=dict(feeds=self.feed,active=True,auto_fill=True,target="115",metadata=False,inventory=False,token="example")
        self.ctx=dict(params=self.params,data_dir=d.name)
        self.n=1
        self.area=1
        self.status="success"
        self.dl=2
        self.c.fs_file_skim=lambda fid,**kw:dict(state=True,data=[dict(file_id=fid,area_id=self.area)])
        self.c.clouddownload_task_list=lambda *args,**kw:dict(state=True,tasks=[dict(info_hash=d["url"][-40:],status=self.dl) for d in self.c.downloads])
        p.save_state(dict(sources={},history=[],checks={},stage=self.opts),self.ctx)
        self.original_request=p.request
        self.enterContext(patch.object(p,"request",self.route))
        self.enterContext(patch.object(p,"cloud",return_value=self.c))

    def route(self,url,*args,**kw):
        if url==self.feed:
            return ("<rss><channel>"+"".join(f"<item><title>[Sub{i}] 星海 S02E01 1080p</title><link>magnet:?xt=urn:btih:{i:040x}</link></item>" for i in range(1,self.n+1))+"</channel></rss>").encode()
        if url.endswith("preview"):
            return dict(items=[dict(share_url=kw["body"]["items"][0]["link"])])
        if "organize-history?" in url:
            return dict(source_data=dict(records=[dict(source="115网盘",file_id="100",id=17,status=self.status,target_path="/动漫/星海")]))
        if url.endswith("offline"):
            self.fail("unexpected direct download")
        return {}

    def submit(self):
        return p.full_run(self.params,self.ctx)["accepted"]

    def file(self,name="星海 S02E01.mkv"):
        self.c.items["100"]=[self.c.downloads[-1]["wp_path_id"],name,True]

    def check(self,advance=True):
        return p.handle_page_action("task_check",dict(advance=advance),self.ctx)["wall"][0]

    def task(self):
        return p.handle_page_action("task_list",{},self.ctx)["rows"][0]

    def op(self,op):
        return p.handle_page_action("task_change",dict(op=op,ids=[self.task()["id"]],confirmed=True),self.ctx)

    def test_contract_timeout_recovery(self):
        def timeout(payload,**kw):
            self.c.downloads.append(payload)
            raise TimeoutError()
        with patch.object(self.c,"clouddownload_task_add_url",timeout):
            self.assertRaises(RuntimeError,self.submit)
        with p.closing(p.sqlite3.connect(r.jobs_path(self.ctx))) as db:
            ticket=db.execute("SELECT ticket FROM jobs WHERE status='hold'").fetchone()[0]
            self.assertRaises(ValueError,p.manage,"retry_job",dict(ticket=ticket,confirmed=True),self.ctx,{},self.params)
            self.file()
            self.check()
            self.assertEqual(db.execute("SELECT status,ticket,link FROM jobs").fetchone(),("done",None,""))
            self.assertEqual(len(self.c.downloads),1)

    def test_orphan_cleanup(self):
        self.assertEqual(self.opts["stage"]["path"],"/番剧中转")
        self.assertEqual(self.submit(),1)
        original=self.task()["id"]
        def delete(ids,**kw):
            return p.handle_page_action("task_change",dict(op="delete",ids=ids,**kw),self.ctx)
        self.assertEqual(delete([original])["protected"],1)
        state=p.load_state(self.ctx)
        state["series"]={}
        p.save_state(state,self.ctx)
        with r.closing(r.staging.database(self.ctx)) as ledger,r.closing(r.sqlite3.connect(r.jobs_path(self.ctx))) as jobs,jobs:
            base=next(iter(r.tasks(self.ctx).values()))
            for i in range(70):
                key=str(i)+":115"
                jobs.execute("INSERT INTO jobs VALUES(?,?,?,?,?,?,NULL)",(key,"scope","星海 S02E01","磁力","","done"))
                r.staging.put(ledger,dict(base,id=key,note="无法确认目录"),"待移交" if i%2 else "移交待核对")
        rows=p.handle_page_action("task_list",dict(category="orphan",compact=True),self.ctx)
        self.assertEqual(rows["count"],71)
        ids=[i["id"] for i in rows["rows"]]
        plan=delete(ids)
        self.assertEqual((plan["count"],plan["protected"],plan["stopped"]),(70,1,70))
        self.assertIn("problem",delete(ids,token=plan["token"],confirmed=True))
        self.assertEqual(len(r.tasks(self.ctx)),71)
        self.assertEqual(delete(ids,token=plan["token"],confirmed=True,stopTracking=True)["deleted"],70)
        self.assertEqual(set(r.tasks(self.ctx)),{original})
        self.assertEqual(len(self.c.downloads),1)
        self.assertIn("problem",delete(ids,token=plan["token"],confirmed=True,stopTracking=True))

    def test_deleted_gap_recovery(self):
        self.delete_submitted()
        self.n=1
        state=p.load_state(self.ctx)
        x=next(iter(state["series"].values()))
        self.assertFalse(x.get("ignored"))
        now=time.time()
        x.update(stock_ok=True,stock_key=p.follow.identity(x),inventory_time=now,synced=now,
                 inventory=[2],stock_missing=[1],ignored=[1])
        state.update(stock_checked=now,inventory_cache=dict(synced=now))
        cfg=dict(self.params,inventory=True,_prechecked=True)
        for change in (dict(ignored=[1]),dict(ignored=[],synced=now-24000),
                       dict(synced=now,inventory=[1]),dict(inventory=[2],stock_block=True)):
            x.update(change)
            p.save_state(state,self.ctx)
            self.assertEqual(p.full_run(cfg,self.ctx)["accepted"],0)
        x.pop("stock_block")
        p.save_state(state,self.ctx)
        self.assertEqual(p.full_run(dict(cfg,auto_fill=False),self.ctx)["accepted"],0)
        self.assertEqual(p.full_run(cfg,self.ctx)["accepted"],1)
        self.assertEqual(p.full_run(cfg,self.ctx)["accepted"],0)
        self.assertEqual(len(self.c.downloads),2)
        self.assertNotEqual(self.c.downloads[0]["wp_path_id"],self.c.downloads[1]["wp_path_id"])

    def test_legacy_deleted_resource_only(self):
        self.delete_submitted()
        self.n=1
        with p.closing(p.sqlite3.connect(r.jobs_path(self.ctx))) as db,db:
            db.execute("UPDATE dedup SET sid=NULL,ep=NULL")
        state=p.load_state(self.ctx)
        x=next(iter(state["series"].values()))
        now=time.time()
        x.update(stock_ok=True,stock_key=p.follow.identity(x),inventory_time=now,synced=now,inventory=[2],stock_missing=[1])
        state.update(stock_checked=now,inventory_cache=dict(synced=now))
        p.save_state(state,self.ctx)
        cfg=dict(self.params,inventory=True,_prechecked=True)
        p.full_run(dict(cfg,active=False),self.ctx)
        with p.closing(p.sqlite3.connect(r.jobs_path(self.ctx))) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM dedup").fetchone()[0],1)
        self.assertEqual(p.full_run(cfg,self.ctx)["accepted"],1)

    def test_delete_queue_no_ignore(self):
        self.c.user_id=444
        with self.assertRaises(RuntimeError):self.submit()
        task=self.task()
        args=dict(op="delete",ids=[task["id"]])
        plan=p.handle_page_action("task_change",args,self.ctx)
        self.assertEqual(p.handle_page_action("task_change",dict(args,confirmed=True,token=plan["token"]),self.ctx)["deleted"],1)
        self.c.user_id=123
        self.assertTrue(p.load_state(self.ctx)["stage_retry"]["manual"])
        result=p.handle_page_action("stage_verify",{},self.ctx)
        self.assertTrue(result["verified"])
        self.assertFalse(result["resume"])
        self.assertNotIn("stage_retry",p.load_state(self.ctx))
        self.assertEqual(self.submit(),1)

    def test_deleted_guard(self):
        self.submit()
        task=next(iter(r.tasks(self.ctx).values()))
        sid=task["sid"]
        x=dict(season=2,stock_ok=True,synced=time.time(),inventory_time=time.time(),stock_missing=[1])
        x["stock_key"]=p.follow.identity(x)
        with p.closing(p.sqlite3.connect(r.jobs_path(self.ctx))) as db,db:
            db.execute("INSERT INTO dedup VALUES('gone',?,1,'115')",(sid,))
            for status in ("hold","done","queue","absent"):
                db.execute("UPDATE jobs SET status=?",(status,))
                r.recover_deleted(db,{sid:x},r.tasks(self.ctx) if status=="absent" else {},lambda *_:True)
                self.assertEqual(db.execute("SELECT count(*) FROM dedup").fetchone()[0],1)

    def test_guard_manual_and_heartbeat(self):
        with patch.object(p.guard,"now",return_value=1800000000) as clock:
            self.assertEqual(self.submit(),1)
            def network(url,*args,**kw):
                if url==self.feed:
                    return self.route(url).replace(b"E01",b"E02").replace(b"0001</link>",b"0002</link>")
                return self.route(url,*args,**kw)
            with patch.object(p,"request",network):
                # 首次心跳先维护已受理任务，下一次轮到订阅。
                self.assertEqual(p.run_cycle(self.params,self.ctx)["accepted"],0)
                out=p.run_cycle(self.params,self.ctx)
                self.assertEqual((out["waitSeconds"],out["queued"]),(5,1))
                self.assertEqual(len(self.c.downloads),1)
                with p.control.exclusive(self.ctx):pass
                clock.return_value+=4
                args=dict(id=p.uid(self.feed),confirmed=True)
                self.assertEqual(p.handle_page_action("submit_scan",args,self.ctx)["waitSeconds"],1)
                clock.return_value+=1
                self.assertEqual(p.handle_page_action("submit_scan",args,self.ctx)["accepted"],1)
                self.assertEqual(len(self.c.downloads),2)

    def test_guard_organize_settings(self):
        key="ENV_115_ORGANIZE_OPERATION_DELAY"
        def read(*fields):
            return p.follow.organize_settings(lambda path:dict(sections={"a":list(fields)}))[1]
        self.assertEqual(read(dict(key=key,value="1.5")),2)
        self.assertEqual(read(dict(key=key,value="3.25",label="操作延时（秒）")),3.25)
        self.assertEqual(read({key:"4"}),4)
        self.assertEqual(read(dict(key="ENV_115_ORGANIZE_DELAY",value="6",label="操作延时")),6)
        for bad in ("NaN",True,0,-1,"1e9","11分钟",None):
            self.assertEqual(read(dict(key=key,value=bad)),2)
        for wrong in ("ENV_123_ORGANIZE_OPERATION_DELAY","ENV_115_ORGANIZE_SCAN_INTERVAL",
                      "ENV_115_ORGANIZE_MUSIC_DELAY","ENV_115_ORGANIZE_OPERATION_DELAY_MS"):
            self.assertEqual(read(dict(key=wrong,label="操作延时",value=30)),2)
        self.assertEqual(read(dict(key=key,unit="ms",value=10),dict(key=key,label="扫描频率",value=20)),2)
        def unavailable(path):raise TimeoutError()
        self.assertEqual(p.follow.organize_settings(unavailable),({},2))

    def test_guard_slow_file_and_handoff(self):
        with patch.object(p.guard,"now",return_value=1800000000) as clock:
            def slow(*args,**kw):
                clock.return_value+=8
                return dict(state=True)
            with patch.object(self.c,"fs_rename",slow),patch.object(self.c,"fs_move",slow):
                client=p.guard.Client(self.ctx,self.c,3.5)
                client.fs_rename([])
                with self.assertRaises(p.guard.Paused) as caught:client.fs_move([],"1")
                self.assertEqual(caught.exception.wait,4)
                clock.return_value+=3.5
                client.fs_move([],"1")
                with self.assertRaises(p.guard.Paused):p.guard.check(dict(self.ctx),submit=True)
                clock.return_value+=3.5
                p.guard.check(self.ctx,submit=True,file=True)

    def test_guard_slow_error(self):
        with patch.object(p.guard,"now",return_value=1800000000) as clock:
            def fail(*args,**kw):
                clock.return_value+=10
                raise TimeoutError()
            with patch.object(self.c,"fs_mkdir",fail):
                with self.assertRaises(TimeoutError):p.guard.Client(self.ctx,self.c).fs_mkdir("test","1")
            with self.assertRaises(p.guard.Paused) as exc:p.guard.check(self.ctx,file=True)
            self.assertEqual(exc.exception.wait,2)

    def test_guard_reuse_env(self):
        calls=[]
        def route(url,*args,**kw):
            if url.endswith("/api/env"):
                calls.append(url)
                return dict(sections={"a":[dict(key="ENV_115_ORGANIZE_OPERATION_DELAY",value="8")]})
            return self.route(url,*args,**kw)
        with patch.object(p,"request",route),patch.object(p.guard,"now",return_value=1800000000) as clock:
            self.assertEqual(self.submit(),1)
            self.assertEqual(len(calls),1)
            clock.return_value+=5
            with self.assertRaises(p.guard.Paused) as exc:p.guard.check(self.ctx,file=True)
            self.assertEqual(exc.exception.wait,3)
            self.file("原文件.mkv")
            clock.return_value+=3
            self.check()
            self.assertEqual(len(calls),2)
            self.assertEqual(self.task()["phase"],"待移交")
            clock.return_value+=8
            self.check()
            self.assertEqual(self.c.moves,1)
            with self.assertRaises(p.guard.Paused) as exc:p.guard.check(self.ctx,submit=True)
            self.assertEqual(exc.exception.wait,8)

    def test_guard_long_delay_resume(self):
        with patch.object(p.guard,"now",return_value=1800000000) as clock,patch.object(time,"time",side_effect=lambda:clock.return_value):
            p.guard.check(self.ctx,file=True,reserve=True)
            p.guard.finished(self.ctx,"115",file_delay=8,handoff=True)
            fid=p.uid(self.feed)
            run=p._handle("control",dict(op="start",ids=[fid],send=True),self.ctx)["run"]
            result=p._handle("submit_scan",dict(id=fid,run=run,confirmed=True),self.ctx)
            self.assertEqual((result["waitSeconds"],result["queued"]),(8,1))
            p._handle("control",dict(op="finish",run=run),self.ctx)
            self.assertEqual(p.load_state(self.ctx)["stage_retry"]["feeds"],[fid])
            clock.return_value+=7
            self.assertEqual(p.run_cycle(self.params,self.ctx)["accepted"],0)
            clock.return_value+=1
            self.assertEqual(p.run_cycle(self.params,self.ctx)["accepted"],1)
            self.assertNotIn("stage_retry",p.load_state(self.ctx))
            self.assertEqual(len(self.c.downloads),1)

    def test_guard_file_steps(self):
        with patch.object(p.guard,"now",return_value=1800000000) as clock:
            self.assertEqual(self.submit(),1)
            self.file("原文件.mkv")
            self.check()
            self.assertEqual(self.task()["phase"],"待改名")
            clock.return_value+=2
            self.check()
            self.assertEqual(self.task()["phase"],"待移交")
            self.assertEqual(self.c.moves,0)
            clock.return_value+=2
            self.check()
            self.assertEqual(self.c.moves,1)
            self.assertEqual(self.task()["phase"],"已移交")

    def test_guard_download_list(self):
        self.dl=1
        with patch.object(p.guard,"now",return_value=1800000000) as clock:
            self.submit()
            with patch.object(self.c,"clouddownload_task_list",wraps=self.c.clouddownload_task_list) as listing:
                self.check()
                clock.return_value+=299
                with patch.object(p,"cloud",side_effect=AssertionError("不应重新取授权")):
                    out=p.handle_page_action("task_check",dict(advance=True),self.ctx)
                    self.assertIn("下载列表",out["problem"])
                clock.return_value+=1
                self.check()
                self.assertEqual(listing.call_count,2)

    def test_guard_persistent_manual(self):
        with patch.object(p.guard,"now",return_value=1800000000):
            with patch.object(self.c,"fs_files",return_value=dict(state=False,error="请完成安全验证 secret")):
                result=p.handle_page_action("submit_scan",dict(id=p.uid(self.feed),confirmed=True),self.ctx)
            self.assertTrue(result["drivePaused"])
            self.assertNotIn("secret",str(result))
            self.assertEqual(result["queued"],1)
            ctx=dict(self.ctx)
            with patch.object(p,"cloud",side_effect=AssertionError("禁止再次授权")):
                self.assertTrue(p.handle_page_action("status",{},ctx)["drivePauses"][0]["manual"])
                self.assertIn("安全验证",p.handle_page_action("stage_verify",{},ctx)["problem"])
                self.assertEqual(p.run_cycle(self.params,ctx)["accepted"],0)
            response=p.handle_page_action("control",dict(op="drive_resume",confirmed=True,provider="115"),ctx)
            self.assertEqual(response["drivePauses"],[])
            self.assertEqual(p.run_cycle(self.params,ctx)["accepted"],1)

    def test_guard_retry_after(self):
        from email.utils import formatdate
        with patch.object(p.guard,"now",return_value=1800000000) as clock:
            self.assertEqual(p.guard.retry_at("invalid",clock.return_value),1800000300)
            self.assertEqual(p.guard.retry_at(formatdate(1800000123,usegmt=True),clock.return_value),1800000123)
            error=p.Rejected("429")
            error.retry_after="7200"
            with patch.object(p,"cloud",side_effect=error):
                result=p.handle_page_action("submit_scan",dict(id=p.uid(self.feed),confirmed=True),self.ctx)
            self.assertTrue(result["drivePaused"])
            self.assertEqual(p.guard.pauses(self.ctx)[0]["until"],1800007200)
            p.guard.confirm(self.ctx,"115")
            p.guard.check(self.ctx,"123",submit=True)
            with self.assertRaises(p.guard.Paused):p.guard.check(self.ctx)
            clock.return_value+=7200
            p.guard.check(self.ctx)

    def test_guard_rate_backoff_and_http(self):
        with patch.object(p.guard,"now",return_value=1800000000) as clock:
            for seconds in (300,600,1200,1800,3600,3600):
                blocked=p.guard.pause(self.ctx,"115")
                self.assertEqual(blocked.wait,seconds)
                clock.return_value+=seconds
            from email.message import Message
            headers=Message()
            headers["Retry-After"]="7200"
            with patch.object(p,"build_opener") as opener:
                opener.return_value.open.side_effect=p.HTTPError("https://example.org",429,"private",headers,None)
                with self.assertRaises(p.Rejected) as caught:
                    self.original_request("https://example.org/api/media/resources/offline",token="sample",body={})
            self.assertEqual(caught.exception.retry_after,"7200")
            self.assertNotIn("private",str(caught.exception))

    def test_guard_sdk_http_error(self):
        from types import SimpleNamespace
        exc=RuntimeError("private")
        exc.response=SimpleNamespace(status_code=429,headers={"Retry-After":"1200"})
        with patch.object(p.guard,"now",return_value=1800000000),patch.object(self.c,"fs_files",side_effect=exc):
            response=p.handle_page_action("stage_verify",{},self.ctx)
            self.assertEqual(response["drivePauses"][0]["until"],1800001200)
            self.assertIn("429",response["problem"])
            self.assertNotIn("private",str(response))

    def test_guard_uncertain_submission(self):
        with patch.object(self.c,"clouddownload_task_add_url",return_value=dict(state=False,errno=429)):
            result=p.handle_page_action("submit_scan",dict(id=p.uid(self.feed),confirmed=True),self.ctx)
        self.assertTrue(result["drivePaused"])
        self.assertIn("待核对",result["reason"])
        with p.closing(p.sqlite3.connect(r.jobs_path(self.ctx))) as db:
            self.assertEqual(db.execute("SELECT status FROM jobs").fetchone(),("hold",))
        with patch.object(p.guard,"now",return_value=1800010000):
            self.assertEqual(self.submit(),0)
            self.assertEqual(self.c.downloads,[])

    def test_stage_resume_after_partial(self):
        self.assertEqual(self.submit(),1)
        def network(url,*args,**kw):
            if url==self.feed:
                return self.route(url).replace(b"E01",b"E02").replace(b"0001</link>",b"0002</link>")
            return self.route(url,*args,**kw)
        args=dict(id=p.uid(self.feed),confirmed=True)
        with patch.object(p,"request",network),patch.object(p,"cloud",side_effect=s.StageError("暂未取得 115 授权")):
            result=p.handle_page_action("submit_scan",args,self.ctx)
        self.assertTrue(result["stageBlocked"])
        state=p.load_state(self.ctx)
        retry=state["stage_retry"]
        self.assertAlmostEqual(retry["at"]-time.time(),300,delta=3)
        self.assertTrue(p.handle_page_action("status",{},self.ctx)["cards"][0]["resumeQueue"])
        with patch.object(p,"request",wraps=self.route) as net:
            self.assertEqual(p.run_cycle(self.params,self.ctx)["accepted"],0)
            retry["at"]=0
            p.save_state(state,self.ctx)
            self.assertEqual(p.run_cycle(self.params,self.ctx)["accepted"],1)
            self.assertFalse(any(call.args[0]==self.feed for call in net.call_args_list))
        self.assertEqual(len(self.c.downloads),2)
        self.assertNotIn("stage_retry",p.load_state(self.ctx))
        self.assertEqual(p.handle_page_action("submit_scan",dict(args,resumeQueue=True),self.ctx)["accepted"],0)

    def test_stage_source_failure_isolated(self):
        fid=p.uid(self.feed)
        run=p._handle("control",dict(op="start",ids=[fid],send=True),self.ctx)["run"]
        def fail(url,*args,**kw):
            if url==self.feed:raise RuntimeError("模拟超时")
            return self.route(url,*args,**kw)
        with patch.object(p,"request",fail):
            out=p._handle("submit_scan",dict(id=fid,run=run,confirmed=True),self.ctx)
        self.assertTrue(out["sourceFailed"])
        p._handle("control",dict(op="finish",run=run),self.ctx)
        info=p.load_state(self.ctx)["checks"][fid]
        self.assertAlmostEqual(info["retry_due"],time.time()+300,delta=2)
        self.assertNotIn("completed",info)

    def test_stage_manual_permission(self):
        args=dict(id=p.uid(self.feed),confirmed=True)
        with patch.object(p,"cloud",side_effect=s.StageError("TTD 拒绝授权，请检查可信插件权限")):
            self.assertTrue(p.handle_page_action("submit_scan",args,self.ctx)["stageBlocked"])
        state=p.load_state(self.ctx)
        self.assertTrue(state["stage_retry"]["manual"])
        state["stage_retry"]["at"]=0
        p.save_state(state,self.ctx)
        self.assertEqual(p.run_cycle(self.params,self.ctx)["accepted"],0)
        self.assertEqual(p.handle_page_action("submit_scan",dict(args,resumeQueue=True),self.ctx)["accepted"],1)
        self.assertNotIn("stage_error",p.load_state(self.ctx))

    def test_stage_diagnosis_and_resume(self):
        self.c.items["1"][1]="移动后"
        args=dict(id=p.uid(self.feed),confirmed=True)
        out=p.handle_page_action("submit_scan",args,self.ctx)
        self.assertTrue(out["stageBlocked"])
        self.assertIn("移交目录",p.handle_page_action("status",{},self.ctx)["stageError"])
        self.assertIn("移交目录已移动",out["reason"])
        self.assertEqual((out["queued"],out["accepted"]),(1,0))
        self.assertIn("移交目录",p.handle_page_action("stage_verify",{},self.ctx)["problem"])
        self.assertFalse(self.c.downloads)
        self.c.items["1"][1]="115闪推"
        self.assertTrue(p.handle_page_action("stage_verify",{},self.ctx)["resume"])
        state=p.load_state(self.ctx)
        self.assertNotIn("stage_error",state)
        state["last_tick"]=int((time.time()+28800)//21600)
        p.save_state(state,self.ctx)
        self.assertEqual(p.run_cycle(self.params,self.ctx)["accepted"],1)
        self.assertEqual(self.submit(),0)
        self.assertEqual(len(self.c.downloads),1)

    def test_stage_legacy_queue(self):
        self.c.user_id=444
        with self.assertRaisesRegex(RuntimeError,"账号已变化"):self.submit()
        state=p.load_state(self.ctx)
        state.pop("stage_retry")
        self.c.user_id=123
        self.assertFalse(p.resume_stage_queue(self.ctx,state,dict(self.params,active=False)))
        self.assertFalse(p.resume_stage_queue(self.ctx,state,dict(self.params,exclude="星海")))
        self.assertTrue(p.resume_stage_queue(self.ctx,state,self.params))
        self.assertEqual(state["stage_retry"]["feeds"],[p.uid(self.feed)])

    def remove_directory(self,key):
        loc=self.opts[key]
        old=loc["id"]
        del self.c.items[old]
        # 保证模拟网盘不复用已删除的编号。
        self.c.items["90"]=["0","其它",False]
        read=self.c.fs_files
        self.c.fs_files=lambda args,**kw:dict(state=True,path=[dict(cid="0")]) if args["cid"]==old else read(args,**kw)
        self.c.fs_file_skim=lambda fid,**kw:dict(state=True,data=[dict(file_id=fid,area_id=7 if fid==old else 1)])

    def test_stage_auto_rebuild(self):
        self.remove_directory("stage")
        self.assertEqual(self.submit(),1)
        stage=p.load_state(self.ctx)["stage"]["stage"]
        self.assertEqual(stage["path"],"/番剧中转")
        self.assertNotEqual(stage["id"],self.opts["stage"]["id"])
        self.assertEqual(self.c.items[self.c.downloads[0]["wp_path_id"]][0],stage["id"])
        self.assertEqual(self.submit(),0)
        self.assertEqual(len(self.c.downloads),1)

    def test_stage_restore_target(self):
        self.remove_directory("target")
        out=p.handle_page_action("stage_verify",{},self.ctx)
        self.assertEqual(out["repaired"],["移交"])
        self.assertEqual(out["stage"]["target"]["path"],"/115闪推")
        self.assertEqual(p.handle_page_action("stage_verify",{},self.ctx)["repaired"],[])
        self.assertFalse(self.c.downloads)

    def test_stage_delayed_path_after_creation(self):
        self.remove_directory("stage")
        read=self.c.fs_files
        delayed=[]
        def files(args,**kw):
            if args["cid"]=="3" and len(delayed)<2:
                delayed.append(True)
                return dict(state=True,path=[dict(cid="0",name="根目录")])
            return read(args,**kw)
        with patch.object(self.c,"fs_files",side_effect=files),patch.object(self.c,"fs_mkdir",wraps=self.c.fs_mkdir) as mkdir:
            out=p.handle_page_action("stage_verify",{},self.ctx)
            self.assertEqual(out["repaired"],["暂存"])
            self.assertEqual(len(delayed),2)
            self.assertEqual(p.load_state(self.ctx)["stage"]["stage"]["id"],"3")
            self.assertTrue(p.handle_page_action("stage_verify",{},self.ctx)["verified"])
            mkdir.assert_called_once()
            self.assertFalse(self.c.downloads)

    def test_stage_unconfirmed_creation_not_accepted(self):
        self.remove_directory("stage")
        read=self.c.fs_files
        def delayed(args,**kw):
            if args["cid"]=="3":return dict(state=True,path=[])
            result=read(args,**kw)
            if args["cid"]=="0" and "3" in self.c.items:
                result["data"].append(dict(cid="93",n="番剧中转"))
                result["count"]+=1
            return result
        with patch.object(self.c,"fs_files",side_effect=delayed),patch.object(self.c,"fs_mkdir",wraps=self.c.fs_mkdir) as mkdir:
            out=p.handle_page_action("stage_verify",{},self.ctx)
            self.assertIn("尚未确认",out["problem"])
            self.assertNotEqual(p.load_state(self.ctx)["stage"]["stage"]["id"],"3")
            mkdir.assert_called_once()
            self.assertFalse(self.c.downloads)

    def test_stage_queue_error_is_separate(self):
        state=p.load_state(self.ctx)
        state["stage_error"]="旧目录错误"
        p.save_state(state,self.ctx)
        with patch.object(p,"resume_stage_queue",side_effect=p.sqlite3.OperationalError("private")):
            out=p.handle_page_action("stage_verify",{},self.ctx)
        self.assertTrue(out["verified"])
        self.assertFalse(out["resume"])
        self.assertIn("排队任务",out["queueWarning"])
        self.assertNotIn("private",str(out))
        self.assertNotIn("stage_error",p.load_state(self.ctx))
        self.assertFalse(self.c.downloads)

    def test_stage_target_deleted_during_download(self):
        self.assertEqual(self.submit(),1)
        self.file()
        self.remove_directory("target")
        self.check()
        target=p.load_state(self.ctx)["stage"]["target"]
        self.assertNotEqual(target["id"],"1")
        self.assertEqual(self.c.items["100"][0],target["id"])
        self.assertEqual(len(self.c.downloads),1)

    def test_stage_unique_rebind(self):
        self.remove_directory("stage")
        self.c.items["90"][1]="番剧中转"
        with patch.object(self.c,"fs_mkdir") as mkdir:
            out=p.handle_page_action("stage_verify",{},self.ctx)
            self.assertEqual(out["stage"]["stage"]["id"],"90")
            self.assertEqual(p.load_state(self.ctx)["stage"]["stage"]["id"],"90")
            mkdir.assert_not_called()
        self.assertEqual(self.submit(),1)
        self.assertEqual(self.c.items[self.c.downloads[0]["wp_path_id"]][0],"90")

    def test_stage_rebind_wakes_queued(self):
        args=dict(id=p.uid(self.feed),confirmed=True)
        with patch.object(self.c,"fs_files",side_effect=TimeoutError()):
            blocked=p.handle_page_action("submit_scan",args,self.ctx)
        self.assertEqual((blocked["queued"],blocked["accepted"]),(1,0))
        self.remove_directory("stage")
        self.c.items["90"][1]="番剧中转"
        self.assertTrue(p.handle_page_action("stage_verify",{},self.ctx)["resume"])
        self.assertNotIn("stage_error",p.load_state(self.ctx))
        self.assertEqual(p.run_cycle(self.params,self.ctx)["accepted"],1)
        self.assertEqual(self.submit(),0)
        self.assertEqual(len(self.c.downloads),1)

    def test_stage_changed_id_lookup(self):
        self.remove_directory("stage")
        self.c.items["90"][1]="番剧中转"
        self.c.fs_file_skim=lambda fid,**kw:dict(state=True,data=[])
        self.c.fs_dir_getid=lambda path,**kw:dict(state=True,id=90)
        out=p.handle_page_action("stage_verify",{},self.ctx)
        self.assertEqual(out["stage"]["stage"]["id"],"90")
        self.assertFalse(self.c.downloads)

    def test_stage_rebuild_conflict(self):
        self.remove_directory("stage")
        self.c.items["90"][1]="番剧中转"
        self.c.items["91"]=["0","番剧中转",False]
        with patch.object(self.c,"fs_mkdir") as mkdir:
            self.assertIn("同名",p.handle_page_action("stage_verify",{},self.ctx)["problem"])
            self.c.items["90"][1]="其它"
            self.c.fs_file_skim=lambda *a,**kw:dict(state=False,errno=401)
            self.assertIn("登录",p.handle_page_action("stage_verify",{},self.ctx)["problem"])
            mkdir.assert_not_called()

    def test_stage_path_fallback(self):
        settings=p.load_state(self.ctx)["stage"]
        paths={v["path"]:v["id"] for v in (settings["stage"],settings["target"])}
        with patch.object(self.c,"fs_files",return_value=dict(state=True,path=[])),patch.object(
                self.c,"fs_dir_getid",create=True,side_effect=lambda path,**kw:dict(state=True,id=paths[path])):
            self.assertTrue(p.handle_page_action("stage_verify",{},self.ctx)["verified"])
            paths[settings["stage"]["path"]]="998"
            self.assertIn("编号不符",p.handle_page_action("stage_verify",{},self.ctx)["problem"])
        with patch.object(self.c,"fs_files",return_value=dict(state=False,errno=429,error="secret")):
            detail=p.handle_page_action("stage_verify",{},self.ctx)["problem"]
            self.assertIn("429",detail)
            self.assertNotIn("secret",detail)
        self.assertFalse(self.c.downloads)

    def test_stage_errors_safe(self):
        with patch.object(self.c,"fs_files",side_effect=TimeoutError("private-example")):
            detail=p.handle_page_action("stage_verify",{},self.ctx)["problem"]
            self.assertIn("暂存目录连接超时",detail)
            self.assertNotIn("private-example",detail)
        self.c.user_id=555
        self.assertIn("账号已变化",p.handle_page_action("stage_verify",{},self.ctx)["problem"])

    def test_delete_and_deduplicate(self):
        self.delete_submitted()

    def delete_submitted(self):
        self.submit()
        key=self.task()["id"]
        with r.closing(r.staging.database(self.ctx)) as db:
            t=r.tasks(self.ctx)[key]
            r.staging.put(db,t,"已移交")
        args=dict(op="delete",ids=[key])
        plan=p.handle_page_action("task_change",args,self.ctx)
        self.assertEqual(p.handle_page_action("task_change",dict(args,confirmed=True,token=plan["token"]),self.ctx)["deleted"],1)
        self.assertFalse(r.tasks(self.ctx))
        self.assertFalse(p.handle_page_action("task_list",{},self.ctx)["rows"])
        self.n=2
        self.assertEqual(self.submit(),0)
        self.assertEqual(len(self.c.downloads),1)

    def test_search_and_partial_retry(self):
        self.submit()
        self.dl=-1
        self.check()
        task=self.task()
        self.assertEqual(task["events"][-1][1],"下载失败")
        self.assertEqual(r.page(self.ctx,p.load_state(self.ctx),query="星海",category="failed")["count"],1)
        self.assertEqual(r.page(self.ctx,p.load_state(self.ctx),query="其他")["count"],0)
        res=p.handle_page_action("task_change",dict(op="retry",ids=["gone",task["id"]],confirmed=True,partial=True),self.ctx)
        self.assertIn("gone",res["skippedJobs"])
        self.assertEqual(p.load_state(self.ctx)["feed_queue"],[p.uid(self.feed)])
        self.assertEqual(self.submit(),1)

    def test_hide_keeps_ledger(self):
        self.submit()
        with r.staging.database(self.ctx) as db:
            task=next(iter(r.tasks(self.ctx).values()))
            task["note"]=""
            r.staging.put(db,task,"已换源")
        db.close()
        state=p.load_state(self.ctx)
        r.manage(self.ctx,state,[task["id"]],"hide",True)
        self.assertEqual(r.page(self.ctx,state)["count"],0)
        self.assertEqual(r.page(self.ctx,state,category="hidden")["count"],1)
        self.assertIn(task["id"],r.tasks(self.ctx))
        r.manage(self.ctx,state,[task["id"]],"unhide",True)
        self.assertEqual(r.page(self.ctx,state)["count"],1)

    def test_season_conflict(self):
        self.submit()
        self.file("星海.S01E01.1080p.mkv")
        self.check()
        self.assertEqual(self.task()["phase"],"改名待核对")
        self.assertEqual(self.c.moves,0)
        self.assertEqual(self.c.items["100"][1],"星海.S01E01.1080p.mkv")

    def test_download_failed_and_alternate(self):
        self.submit()
        self.dl=-1
        x=self.check()
        self.assertEqual(self.task()["phase"],"下载失败")
        self.assertEqual(x["gaps"],[1])
        self.assertFalse(x["sent"])
        self.n=2
        self.assertEqual(self.submit(),1)
        self.assertTrue(self.c.downloads[-1]["url"].endswith("2"))

    def test_retry_bound(self):
        self.submit()
        self.dl=-1
        self.check()
        self.assertEqual(self.submit(),1)
        self.check()
        self.assertEqual(self.submit(),0)
        self.assertNotIn("problem",self.op("retry"))
        self.assertEqual(self.submit(),1)
        self.assertEqual(len(set(d["wp_path_id"] for d in self.c.downloads)),3)

    def test_ignore(self):
        self.submit()
        self.dl=-1
        self.check()
        self.op("ignore")
        self.assertEqual(self.submit(),0)
        self.op("restore")
        self.assertEqual(self.submit(),1)

    def test_download_list_failure_does_not_block_ready(self):
        self.submit();self.file()
        with patch.object(self.c,"fs_move",return_value=dict(state=False)):
            self.check()
        ready=next(iter(r.tasks(self.ctx).values()))
        self.assertEqual(ready["phase"],"待移交")
        with r.closing(s.database(self.ctx)) as db:
            s.put(db,dict(ready,id="another:115",hash="f"*40),"下载中")
        with patch.object(self.c,"clouddownload_task_list",side_effect=TimeoutError()):
            self.check()
        tasks=r.tasks(self.ctx)
        self.assertEqual(tasks[ready["id"]]["phase"],"已移交")
        self.assertGreater(tasks["another:115"]["retry_after"],time.time())
        self.assertIn("下载列表",tasks["another:115"]["note"])
        self.assertEqual(self.c.moves,1)

    def test_uncertain_move_confirmed_without_resending(self):
        self.submit();self.file()
        move=self.c.fs_move
        def timeout(*args,**kw):
            move(*args,**kw)
            raise TimeoutError()
        with patch.object(self.c,"fs_move",side_effect=timeout):
            self.check()
        self.assertEqual(self.task()["phase"],"移交待核对")
        with patch.object(r,"pick_history",return_value=None):
            self.check()
        self.assertEqual(self.task()["phase"],"已移交")
        self.assertEqual(self.c.moves,1)
        self.check()
        self.assertEqual(self.task()["phase"],"已整理，待核实")
        self.assertEqual(p.handle_page_action("status",{},self.ctx)["tasks"]["counts"],{"已整理，待核实":1})

    def test_targeted_check(self):
        self.submit();self.file();self.check()
        key=self.task()["id"]
        with r.closing(s.database(self.ctx)) as db:
            s.put(db,dict(r.tasks(self.ctx)[key],id="other:115"),"已移交")
        result=p.handle_page_action("task_check",dict(ids=[key],brief=True),self.ctx)
        self.assertEqual(result["checkedIds"],[key])
        self.assertEqual(r.tasks(self.ctx)["other:115"]["phase"],"已移交")
        self.assertEqual(r.tasks(self.ctx)[key]["phase"],"已入库")

    def test_history_backoff_and_recovery(self):
        self.submit();self.file();self.check()
        self.status="failed"
        self.check();self.check()
        self.assertGreater(self.task()["nextCheck"],time.time()+350)
        self.status="success"
        self.check()
        self.assertEqual(self.task()["phase"],"已整理，待核实")
        self.assertFalse(self.task()["issue"])

    def test_missing_twice(self):
        self.submit();self.file()
        self.assertEqual(self.check()["downloaded"],[1])
        self.assertEqual(self.check()["organized"],[1])
        self.area=7
        del self.c.items["100"]
        self.assertEqual(self.check()["library"],[])
        self.assertEqual(self.submit(),0)
        with patch.object(time,"time",return_value=time.time()+200):
            x=self.check()
            self.assertEqual(self.task()["phase"],"文件缺失")
            self.assertEqual(x["gaps"],[1])
            self.assertFalse(x["confirmed"])
            self.assertEqual(self.submit(),1)

    def test_organize_failure(self):
        self.submit();self.file()
        self.status="unrecognized"
        self.check()
        self.assertFalse(self.check()["confirmed"])
        self.assertEqual(self.task()["phase"],"整理失败")
        self.assertEqual(self.submit(),0)
        self.assertNotIn("problem",self.op("missing"))
        self.assertEqual(self.task()["phase"],"文件缺失")

    def test_offline_not_deleted(self):
        self.submit();self.file();self.check()
        self.c.fs_file_skim=lambda *args,**kwargs:dict(state=False)
        self.check();self.check()
        self.assertFalse(self.check()["gaps"])
        self.assertEqual(self.submit(),0)

    def test_preview_no_move(self):
        self.submit();self.file()
        self.assertFalse(self.check(False)["confirmed"])
        self.assertEqual(self.c.moves,0)

    def test_filter_by_season(self):
        self.assertEqual(r.page(self.ctx,p.load_state(self.ctx),season="unrelated")["count"],0)

if __name__=="__main__":unittest.main()
