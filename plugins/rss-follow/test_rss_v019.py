"""定向链路测试，所有存储均在临时目录。"""
import sys,time,tempfile,unittest
from unittest.mock import patch
from test_rss_v012 import p,s,Disk
import reconcile as r


class Chain(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.ctx=dict(data_dir=d.name,params={})
        self.disk=Disk()
        self.opt=s.setup(self.disk,"auto","1")

    def test_gap(self):
        now=time.time()
        x=dict(name="星海",latest=12,season=1,stock_ok=True,synced=now,inventory_time=now,
               inventory=list(range(1,7)),stock_missing=list(range(7,13)),stock_start=6,total=12)
        x["stock_key"]=p.follow.identity(x)
        tasks={i:dict(sid="old",ep=i,phase=f) for i,f in enumerate(
            ["已入库","已移交","下载中","提交待核对","下载失败","文件缺失"],7)}
        book={"old":dict(alias="s"),"s":x}
        active,waiting=r.reservations(tasks,book)
        self.assertEqual(p.stock_plan(x,dict(auto_fill=True),set(),{n for k,n in active if k=="s"}),{11,12})
        x["inventory"].append(7)
        active,waiting=r.reservations(tasks,book)
        self.assertNotIn(("s",7),active)
        self.assertIn(("s",7),waiting)

    def test_detach(self):
        a="https://example.org/rss"
        b="https://example.org/b"
        self.ctx["params"]=cfg=dict(feeds=a+"\n"+b,active=True,token="fake")
        ids=list(map(p.uid,[a,b]))
        for limited in (True,False):
            signal=p.control.status(self.ctx,"start",dict(ids=ids,send=True,season="s" if limited else ""))
            p.control.status(self.ctx,"receipt",dict(run=signal["run"],accepted=1,queued=0,done=True,success=ids[0]))
            with patch.object(time,"time",return_value=signal["at"]+90),patch.object(p,"run_cycle",return_value={}) as cycle,patch.object(p,"task_check") as maintain:
                p._run(cfg,self.ctx)
                self.assertEqual(maintain.called,limited)
                self.assertEqual(cycle.called,not limited)
                if limited:
                    self.assertFalse(p.control.blocked(maintain.call_args.args[0]))
                    p.control.status(self.ctx,"resume")
                else:self.assertEqual(p.load_state(self.ctx)["feed_queue"],[ids[1]])

    def test_manual_pause(self):
        p.control.status(self.ctx,"pause")
        with patch.object(p,"run_cycle") as cycle,patch.object(p,"task_check") as maintain:
            p._run({},self.ctx)
            self.assertFalse(cycle.called or maintain.called)

    def seed(self,count=1):
        for i in range(1,count+1):
            d=f"{i:040x}"
            s.submit(self.disk,self.ctx,self.opt,d+":115","magnet:?xt=urn:btih:"+d,d,"星海",1,i,"1080p","show")
            folder=self.disk.downloads[-1]["wp_path_id"]
            name=f"[A][Star][{i:02}][1080p].mp4"
            self.disk.items[str(200+i)]=[folder,name,False]
            self.disk.items[str(100+i)]=[str(200+i),name,True]

    def test_orphan(self):
        self.seed()
        self.disk.clouddownload_task_list=lambda *a,**k:dict(state=True,tasks=[])
        raw=self.disk.fs_files
        def metadata(*args,**kw):
            result=raw(*args,**kw)
            for item in result["data"]:
                if "fid" in item:item.update(s=300000000,sha="a"*40)
            return result
        self.disk.fs_files=metadata
        self.disk.fs_file_skim=lambda *a,**k:dict(state=True,data=[
            dict(file_id="101",file_size=300000000,sha1="a"*40,area_id=1)])
        with patch.object(time,"time",return_value=1800000000) as now:
            for delay in (0,299,1):
                now.return_value+=delay
                s.poll(self.disk,self.ctx,time.monotonic()+6)
                self.assertEqual(self.disk.moves,int(delay==1))

    def test_missing_proof(self):
        self.seed()
        self.disk.clouddownload_task_list=lambda *a,**k:dict(state=True,tasks=[])
        for i in range(2):s.poll(self.disk,self.ctx,time.monotonic()+6)
        self.assertEqual(self.disk.moves,0)
        self.assertEqual(next(iter(r.tasks(self.ctx).values()))["phase"],"下载待核对")

    def test_receipts(self):
        self.seed(4)
        client=p.guard.Client(self.ctx,self.disk)
        with patch.object(time,"time",return_value=1800000000) as clock,patch.object(p.guard,"now",side_effect=lambda:clock.return_value),patch.object(self.disk,"clouddownload_task_list",wraps=self.disk.clouddownload_task_list) as calls:
            for i in range(8):
                s.poll(client,self.ctx,time.monotonic()+6)
                clock.return_value+=3
            self.assertEqual(calls.call_count,1)
            self.assertEqual(self.disk.moves,4)

    def test_prefetch(self):
        host="example.org"
        sites={host:dict(host=host,path="/rss?q={keyword}",enabled=True)}
        batch=[(dict(url="feed"+str(i)),dict(name="星海"+str(i%2))) for i in range(4)]
        with patch.object(p,"hub_sites",return_value=sites),patch.object(p,"request",return_value=b"<rss><channel/></rss>") as req:
            cfg={"_proxy":""}
            cfg["_prefetched"]=p.prefetch_sites(batch,{},cfg,time.monotonic()+6)
            for _,show in batch:p.site_results(sites,show,cfg,time.monotonic()+6)
            self.assertEqual(req.call_count,2)
            sites[host]["resume_at"]=time.time()+60
            self.assertFalse(p.prefetch_sites(batch,{},cfg,time.monotonic()+6))
            self.assertEqual(req.call_count,2)

    def test_spacing(self):
        with patch.object(p.guard,"now",return_value=1800000000) as clock,patch.object(time,"sleep") as sleep:
            sleep.side_effect=lambda delay:setattr(clock,"return_value",clock.return_value+delay)
            p.guard.check(self.ctx,submit=True,reserve=True)
            with self.assertRaises(p.guard.Paused):p.guard.submit_slot(self.ctx,"115",0)
            sleep.assert_not_called()
            p.guard.submit_slot(self.ctx,"115",time.monotonic()+20)
            sleep.assert_called_once_with(5)

    def test_selected(self):
        self.seed(2)
        key=next(iter(r.tasks(self.ctx)))
        self.assertEqual(len(r.page(self.ctx,{},category="checkable")["rows"]),2)
        with patch.object(p,"cloud",return_value=self.disk):
            result=p.safe_action("task_check",dict(ids=[key],brief=True),self.ctx,{},dict(token="fake"))
        self.assertEqual(result["checkedIds"],[key])
        self.assertEqual(r.tasks(self.ctx)[key]["phase"],"待改名")
        self.assertEqual(len(r.page(self.ctx,{},category="rename")["rows"]),1)
        self.assertEqual(self.disk.moves,0)
        self.assertTrue(self.disk.items["101"][1].startswith("[A]"))
        self.assertEqual(len(self.disk.downloads),2)

    def test_backlog(self):
        self.backlog(False)

    def test_upgrade_backlog(self):
        self.backlog(True)

    def backlog(self,legacy):
        self.seed(15)
        if legacy:
            with r.closing(s.database(self.ctx)) as db:
                for t in r.tasks(self.ctx).values():
                    t.pop("submittedAt")
                    s.put(db,t,"下载中")
        writes=[]
        def track(fn):
            def write(*a,**kw):
                writes.append(time.time())
                return fn(*a,**kw)
            return write
        self.disk.fs_move=track(self.disk.fs_move)
        self.disk.fs_rename=track(self.disk.fs_rename)
        self.disk.fs_file_skim=lambda fid,**kw:dict(state=True,data=[dict(file_id=fid,area_id=1)])
        p.save_state(dict(history=[],sources={},checks={},stage=self.opt),self.ctx)
        params=dict(token="fake",active=True,inventory=False,target="115")
        self.ctx["params"]=params
        base=1800000000
        with patch.object(time,"time",return_value=base) as clock,patch.object(time,"monotonic",side_effect=lambda:clock.return_value-base),patch.object(time,"sleep") as wait,patch.object(p.guard,"now",side_effect=lambda:clock.return_value),patch.object(p,"cloud",return_value=self.disk),patch.object(p,"request",return_value={}),patch.object(self.disk,"clouddownload_task_list",wraps=self.disk.clouddownload_task_list) as queries:
            wait.side_effect=lambda delay:setattr(clock,"return_value",clock.return_value+delay)
            for i in range(22):
                clock.return_value=base+60*i
                p.run(params,self.ctx)
                if legacy and i==0:self.assertFalse(writes)
                if self.disk.moves==15:break
            print("heartbeat",i+1,"moves",self.disk.moves,"seconds",clock.return_value-base,"queries",queries.call_count)
            self.assertEqual(queries.call_count,1)
            self.assertEqual(self.disk.moves,15)
            self.assertEqual(len(writes),30)
            self.assertTrue(all(b-a>=2 for a,b in zip(writes,writes[1:])))
            self.assertEqual(len(self.disk.downloads),15)
            self.assertTrue(all(t["phase"]=="已移交" for t in r.tasks(self.ctx).values()))

    def test_legacy_readonly_first(self):
        self.seed()
        t=next(iter(r.tasks(self.ctx).values()))
        t.pop("submittedAt")
        with r.closing(s.database(self.ctx)) as db:s.put(db,t,"下载中")
        self.ctx["_heartbeat"]=True
        s.poll(self.disk,self.ctx,time.monotonic()+6)
        self.assertEqual(self.disk.moves,0)
        self.assertTrue(self.disk.items["101"][1].startswith("[A]"))
        s.poll(self.disk,self.ctx,time.monotonic()+6)
        self.assertEqual(self.disk.moves,1)

    def test_conflicting_target(self):
        self.seed()
        info=self.disk.downloads[0]["url"][-40:]
        self.disk.clouddownload_task_list=lambda *a,**kw:dict(state=True,tasks=[dict(info_hash=info,status=2,wp_path_id="999")])
        s.poll(self.disk,self.ctx,time.monotonic()+6)
        self.assertEqual(self.disk.moves,0)
        self.assertIn("目录与本任务不一致",next(iter(r.tasks(self.ctx).values()))["note"])

    def test_queue_scope(self):
        url="https://example.org/feed"
        title="星海 S01E02"
        sid=p.series.parse(title)[0]
        params=dict(feeds=url,target="115",inventory=False)
        cfg=dict(p.defaults(),**params)
        state=dict(sources={},checks={},history=[],series={sid:dict(name="星海",latest=2,season=1)})
        scope=p.scope_id(url,*p.scope_filters(cfg),"115",cfg["shares"])
        with r.closing(p.sqlite3.connect(r.jobs_path(self.ctx))) as db,db:
            db.execute("CREATE TABLE jobs(id,title,status,link,scope)")
            db.execute("INSERT INTO jobs VALUES(?,?,?,?,?)",("1:115",title,"queue","demo",scope))
            db.execute("INSERT INTO jobs VALUES(?,?,?,?,?)",("2:115","星海 S01E01","queue","demo","old"))
        row=p.wall(state,params,self.ctx)[0]
        self.assertEqual(row["queuedEpisodes"],[2])
        self.assertEqual(row["gaps"],[1])

    def test_disabled_and_stopped(self):
        p.control.status(self.ctx,"start",dict(ids=[],send=True))
        p.control.status(self.ctx,"off")
        with patch.object(time,"time",return_value=time.time()+200),patch.object(p,"run_cycle") as cycle,patch.object(p,"task_check") as maintain:
            p._run({},self.ctx)
            self.assertFalse(cycle.called or maintain.called)
            self.assertEqual(p.control.status(self.ctx)["mode"],"running")
        p.control.status(self.ctx,"on")
        p.control.status(self.ctx,"pause")
        self.assertEqual(p.control.status(self.ctx,"reclaim")["mode"],"paused")

    def test_page_timeout_budget(self):
        client=p.guard.Client(self.ctx,self.disk)
        client.page_until=time.monotonic()-1
        with self.assertRaisesRegex(RuntimeError,"页面时间不足"):
            client.fs_mkdir("test","0",timeout=5)
        self.assertEqual(len(self.disk.items),2)

    def test_no_fallback_for_active_download(self):
        self.seed()
        self.disk.clouddownload_task_list=lambda *a,**kw:dict(state=True,tasks=[
            dict(info_hash=self.disk.downloads[0]["url"][-40:],status=1)])
        with patch.object(s,"verify_orphan",side_effect=AssertionError("active")) as fallback:
            s.poll(self.disk,self.ctx,time.monotonic()+6)
            fallback.assert_not_called()
        self.assertEqual(self.disk.moves,0)

if __name__=="__main__":unittest.main()
