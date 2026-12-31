"""v0.1.21 仅使用临时目录、模拟时钟和本地响应。"""
import time,unittest
from unittest.mock import patch
import test_rss_v019 as old
from test_rss_v012 import p,s
import reconcile as r


class Changes(unittest.TestCase):
    setUp=old.Chain.setUp
    seed=old.Chain.seed

    def test_delete_page(self):
        self.seed(3)
        key=next(iter(r.tasks(self.ctx)))
        data=dict(op="delete",ids=[key],mode="keep")
        def call():return p.handle_page_action("task_change",data,self.ctx)
        with patch.object(p,"dashboard",side_effect=AssertionError),patch.object(p,"save_state",side_effect=AssertionError):
            data.update(token=call()["token"],confirmed=True,stopTracking=True,view=dict(limit=10))
            result=call()
            self.assertEqual(result["page"]["count"],2)
            self.assertNotIn(key,r.tasks(self.ctx))
            self.assertIn("problem",call())


    def test_migration(self):
        path=p.Path(self.ctx["data_dir"])/"subscriptions.json"
        path.write_text(p.json.dumps(dict(history=[],sources={},checks={},policy=dict(mode="fill",base=[True,True]))))
        cfg=self.ctx["params"]=dict(active=True,auto_fill=True,fill_gaps=True,upgrade=True)
        x=p.effective(cfg,self.ctx)
        self.assertTrue(x["_review"])
        self.assertFalse(p.auto_fill(dict(fill_override=True),x,1))
        self.assertFalse(p.allow_upgrade(dict(upgrade=True),x,1,{1}))
        self.assertTrue(p.effective(cfg,self.ctx,dict())["auto_fill"])
        self.assertFalse(p.defaults()["fill_gaps"] or p.defaults()["upgrade"])


    def test_interval(self):
        state={}
        first=p.cycle_window(state,["a","b"],6,1000)
        first["remaining"].clear()
        for now in [1001,10000,22599]:
            self.assertEqual(p.cycle_window(state,["a","b","c"],6,now)["remaining"],[])
        self.assertEqual(p.cycle_window(state,["a","c"],6,22600)["remaining"],["a","c"])
        self.assertEqual(p.cycle_window(state,["a"],6,999999)["start"],999999)

    def test_limits(self):
        with r.closing(p.sqlite3.connect(":memory:")) as db:
            db.execute("CREATE TABLE round_jobs(id PRIMARY KEY,start,kind,sid)")
            for n,k in enumerate("aabbc"):
                self.assertTrue(p.permit_auto(db,dict(start=1),"fill",k,{}))
                db.execute("INSERT INTO round_jobs VALUES(?,1,'fill',?)",(n,k))
                if n==1:self.assertFalse(p.permit_auto(db,dict(start=1),"fill","a",{}))
            self.assertFalse(p.permit_auto(db,dict(start=1),"fill","d",{}))
            self.assertTrue(p.permit_auto(db,dict(start=2),"fill","d",{}))


    def test_real_cycle(self):
        cfg=self.ctx["params"]=dict(feeds="https://example.org/a",active=False,interval="6",inventory=False)
        with patch.object(time,"time",return_value=1800000000) as clock,patch.object(p,"full_run",return_value=dict(accepted=0)) as run:
            for age in (0,60,600,21599,21600,21601,90000):
                clock.return_value=1800000000+age
                p.run(cfg,dict(self.ctx))
            self.assertEqual(run.call_count,3)


    def test_foreground(self):
        with patch.object(time,"time",return_value=1800000000) as clock,patch.object(p,"run_cycle",return_value={}) as run:
            p.handle_page_action("control",dict(op="status",_foreground=True),self.ctx)
            for age in (0,20,59):
                clock.return_value=1800000000+age
                p.run({},self.ctx)
            run.assert_not_called()
            self.assertTrue(p.control.blocked(dict(self.ctx,_heartbeat=True)))
            self.assertFalse(p.control.blocked(self.ctx))
            clock.return_value+=1
            p.run({},self.ctx)
            run.assert_called_once()


    def test_inventory_guard(self):
        now=time.time()
        x=dict(name="星海",season=1,followSince=now,stock_start=10,stock_ok=True,inventory_time=now,
               synced=now,inventory=[*range(1,12),13],stock_missing=[12],comparison_at=now,official_aired=list(range(1,14)))
        x["stock_key"]=p.follow.identity(x)
        p.inventory_guard(x)
        self.assertEqual(p.stock_plan(x,{},set(),set()),{12})
        x["inventory"]=[]
        p.inventory_guard(x)
        self.assertTrue(x["stockAlarm"])
        self.assertFalse(p.auto_fill(x,dict(auto_fill=True),12))
        x["inventory"]=list(range(1,13))
        p.inventory_guard(x)
        self.assertNotIn("stockAlarm",x)


    def test_task_pause(self):
        self.seed(2)
        key=next(iter(r.tasks(self.ctx)))
        r.manage(self.ctx,{},[key],"suspend",True)
        s.poll(self.disk,self.ctx,time.monotonic()+5,force=True)
        self.assertEqual(self.disk.moves,1)
        self.assertTrue(r.tasks(self.ctx)[key]["paused"])
        self.assertEqual(len(r.reservations(r.tasks(self.ctx),{})[0]),2)
        r.manage(self.ctx,{},[key],"proceed",True)
        s.poll(self.disk,self.ctx,time.monotonic()+5)
        self.assertEqual(self.disk.moves,2)
        self.assertEqual(len(self.disk.downloads),2)

    def test_incomplete_pages(self):
        self.seed()
        self.disk.clouddownload_task_list=lambda *a,**kw:dict(state=True,tasks=[],page_count=-1)
        with patch.object(s,"verify_orphan",side_effect=AssertionError) as probe:
            s.poll(self.disk,self.ctx,time.monotonic()+5)
            probe.assert_not_called()
        self.assertFalse(self.disk.moves)


    def test_extra(self):
        for title in ("星海 S01E03E04","星海 S01E03-E04","星海 S01E03+04","星海 [NCOP1] - 01","星海 劇場版 - 01","星海 SP02 - 03","星海 第12.5集"):
            self.assertFalse(p.series.parse(title),title)
        self.assertTrue(p.series.parse("SPY FAMILY S01E01 1080P"))
        self.assertFalse(p.coverage_match("星海 S02E01",dict(season=1),True))
        self.assertFalse(p.match_title("星海 (1999) - 01",dict(name="星海",year=2026)))


    def test_refill_queue(self):
        cfg=self.ctx["params"]=dict(active=False,token="fake",feeds="https://example.org/rss")
        state=dict(series={"s":dict(name="星海")},checks={},sources={},history=[])
        options=[dict(id="s",gaps=[2,4],feeds=[p.uid(cfg["feeds"])])]
        with patch.object(p,"refill_options",return_value=options):
            with self.assertRaises(ValueError):p.refill_plan(dict(op="plan_refill",items={"s":[3]},confirmed=True),state,cfg,self.ctx)
            p.refill_plan(dict(op="plan_refill",items={"s":[4,2,2]},confirmed=True),state,cfg,self.ctx)
        with patch.object(p,"full_run",return_value=dict(accepted=1)) as dispatch:
            p.run(cfg,self.ctx)
            self.assertEqual(dispatch.call_args.args[0]["_episodes"],[2])
            self.assertTrue(dispatch.call_args.args[0]["_stock_only"])
            state=p.load_state(self.ctx)
            self.assertEqual([x["ep"] for x in state["manualQueue"]],[4])
            p.refill_plan(dict(op="cancel_refill"),state,cfg,self.ctx)
            self.assertNotIn("manualQueue",p.load_state(self.ctx))


    def test_legacy_queue(self):
        path=p.Path(self.ctx["data_dir"])/"subscriptions.json"
        old_state=dict(history=[],checks={},sources={},series={},feed_queue=["old"],stage_retry=dict(feeds=["old"]))
        path.write_text(p.json.dumps(old_state))
        with r.closing(p.sqlite3.connect(r.jobs_path(self.ctx))) as db,db:
            db.execute("CREATE TABLE jobs(id PRIMARY KEY,title,status,ticket)")
            db.executemany("INSERT INTO jobs VALUES(?,?,?,NULL)",[(str(i),"星海 S01E0"+str(i),v) for i,v in enumerate(["queue","hold","done"],1)])
        p.migrate_schedule(self.ctx)
        p.migrate_schedule(self.ctx)
        self.assertEqual(p.json.loads((path.parent/"before-v021"/path.name).read_bytes()),old_state)
        self.assertEqual(r.page(self.ctx,{},category="retained")["count"],1)
        state=p.load_state(self.ctx)
        self.assertFalse(state.get("feed_queue") or state.get("stage_retry"))
        with r.closing(p.sqlite3.connect(r.jobs_path(self.ctx))) as db:
            self.assertEqual([x[0] for x in db.execute("SELECT status FROM jobs ORDER BY id")],["legacy","hold","done"])

    def test_large_page(self):
        with r.closing(p.sqlite3.connect(r.jobs_path(self.ctx))) as db,db:
            db.execute("CREATE TABLE jobs(id TEXT PRIMARY KEY,title,status,ticket)")
            db.executemany("INSERT INTO jobs VALUES(?,?,'done',NULL)",[(str(i)+":115",f"星海{i//20} S01E{i%20+1:02}") for i in range(5000)])
        start=time.perf_counter()
        page=r.page(self.ctx,{},offset=4990,limit=10)
        self.assertEqual((page["count"],len(page["rows"])),(5000,10))
        self.assertLess(len(p.json.dumps(page)),30000)
        for n in (1,100):
            before=time.perf_counter()
            data=dict(ids=[str(i)+":115" for i in range(1 if n==100 else 0,101 if n==100 else 1)],mode="keep",op="delete")
            plan=p.handle_page_action("task_change",data,self.ctx)
            result=p.handle_page_action("task_change",dict(data,token=plan["token"],stopTracking=True,confirmed=True,view=dict(limit=10)),self.ctx)
            self.assertEqual(result["deleted"],n)
            self.assertEqual(len(result["page"]["rows"]),10)
            print("delete",n,round((time.perf_counter()-before)*1000),"ms")
        self.assertEqual(result["page"]["count"],4899)


    def test_three_days(self):
        cfg=dict(feeds="\n".join(f"https://example.org/{i}" for i in range(100)),active=False,inventory=False,interval="6")
        state=p.load_state(self.ctx)
        ctx=dict(self.ctx,_heartbeat=True,params=cfg)
        calls=[]
        def scan(params,context):
            calls.append((state["autoRound"]["start"],params["_batch_feed"]))
            return dict(accepted=0)
        start=1800000000
        with patch.object(time,"time",return_value=start) as clock,patch.object(p,"load_state",return_value=state), \
             patch.object(p,"save_state"),patch.object(p,"full_run",side_effect=scan),patch.object(p.guard,"pauses",return_value=[]),patch.object(p.control,"blocked",return_value=False):
            for minute in range(4320):
                clock.return_value=start+minute*60
                if minute%33==7:state.update(stock_requested=True,next_attempt=clock.return_value,continue_queue=True)
                p.run_cycle(cfg,ctx)
        self.assertEqual(len(calls),1200)
        self.assertEqual(set(calls),{(start+i*21600,p.uid(f)) for i in range(12) for f in cfg["feeds"].splitlines()})


    def test_retry_round(self):
        cfg=dict(feeds="https://example.org/a",active=True,inventory=False,interval="6",token="fake")
        fid=p.uid(cfg["feeds"])
        state=p.load_state(self.ctx)
        state.update(autoRound=dict(start=1000,remaining=[],dispatch=[]),stage=dict(enabled=True),
                     stage_retry=dict(feeds=[fid],round=1000,at=99999))
        p.save_state(state,self.ctx)
        with patch.object(time,"time",return_value=22600),patch.object(p,"resume_pending",side_effect=AssertionError),patch.object(p,"full_run",return_value={}) as scan:
            p.run(cfg,self.ctx)
            scan.assert_called_once()
            self.assertNotIn("stage_retry",p.load_state(self.ctx))
        state=dict(autoRound=dict(start=1,remaining=["b","a"],dispatch=["a"]))
        self.assertEqual(p.cycle_window(state,["a","b"],1,3601)["remaining"],["b","a"])

    def test_pending_inventory(self):
        cfg=dict(feeds="https://example.org/a\nhttps://example.org/b",token="fake")
        feeds=list(map(p.uid,cfg["feeds"].splitlines()))
        state=p.load_state(self.ctx)
        state.update(series=dict(a=dict(name="星海")),inventory_cache=dict(pending=True),manualQueue=[dict(sid="a",ep=2,feeds=feeds)])
        p.save_state(state,self.ctx)
        with patch.object(p,"full_run",side_effect=[dict(incomplete=True),dict(scanned=0),dict(accepted=1)]) as dispatch:
            for _ in range(3):
                p.advance_refill(cfg,self.ctx,p.load_state(self.ctx))
            self.assertEqual([c.args[0]["_only"] for c in dispatch.call_args_list],[feeds[0],*feeds])
            self.assertFalse(p.load_state(self.ctx)["manualQueue"])


    def test_stop_restart(self):
        cfg=dict(feeds="https://example.org/a",interval="6",active=False,inventory=False)
        state=p.load_state(self.ctx)
        state.update(manualQueue=[dict(sid="a",ep=1,feeds=[])],autoRound=dict(start=100,remaining=["a"],dispatch=["a"]))
        p.save_state(state,self.ctx)
        with patch.object(time,"time",return_value=1800000000) as clock,patch.object(p,"full_run",return_value={}) as scan:
            p.control.status(self.ctx,"stop")
            p.run(cfg,self.ctx)
            self.assertNotIn("manualQueue",p.load_state(self.ctx))
            clock.return_value+=21599
            p.run(cfg,dict(self.ctx))
            scan.assert_not_called()
            clock.return_value+=1
            p.run(cfg,dict(self.ctx))
            scan.assert_called_once()

    def test_outage_no_replay(self):
        cfg=dict(feeds="https://example.org/a",interval="6",active=False,inventory=False)
        with patch.object(time,"time",return_value=1800000000) as clock,patch.object(p,"full_run",side_effect=[RuntimeError("offline"),{}]) as scan:
            with self.assertRaises(RuntimeError):p.run(cfg,self.ctx)
            for delta in (60,600,7200,21599,21600):
                clock.return_value=1800000000+delta
                p.run(cfg,dict(self.ctx))
            self.assertEqual(scan.call_count,2)


    def test_background_cancel(self):
        state=p.load_state(self.ctx)
        state.update(feed_queue=["a"],manualQueue=[{"sid":"b"}],stage_retry={"feeds":["a"]})
        p.save_state(state,self.ctx)
        with r.closing(p.sqlite3.connect(r.jobs_path(self.ctx))) as db,db:
            db.execute("CREATE TABLE jobs(id,status,link)")
            db.execute("CREATE TABLE automatic(id)")
            db.execute("INSERT INTO automatic VALUES('a')")
            db.executemany("INSERT INTO jobs VALUES(?,?,1)",[("a","queue"),("b","queue"),("c","hold")])
        def call(**data):return p.handle_page_action("control",data,self.ctx)
        with p.control.exclusive(self.ctx):self.assertTrue(call(op="cancel")["cancel"])
        p.run({},self.ctx)
        state=p.load_state(self.ctx)
        self.assertTrue(state["manualQueue"])
        self.assertFalse(state.get("feed_queue"))
        self.assertTrue(call(op="suspend",hours=6)["until"]>time.time())
        call(op="cancel",all=True,confirmed=True)
        self.assertNotIn("manualQueue",p.load_state(self.ctx))
        with r.closing(p.sqlite3.connect(r.jobs_path(self.ctx))) as db:
            self.assertEqual([x[0] for x in db.execute("SELECT status FROM jobs")],["absent","absent","hold"])


    def test_sources_batch(self):
        sites={k:dict(host=k,enabled=True) for k in ["a.org","b.org"]}
        urls=["https://a.org/rss","https://b.org/rss"]
        state=p.load_state(self.ctx)
        state.update(sites=sites,sources={p.uid(x):dict(url=x,enabled=True) for x in urls})
        def change(scope,ids,action="order"):
            return p.site_action(dict(op="batch",scope=scope,ids=ids,action=action),state,{},self.ctx)
        self.assertEqual(change("site",list(reversed(sites)))["items"][0]["host"],"b.org")
        change("rss",list(map(p.uid,reversed(urls))))
        self.assertEqual(p.combined({},state),urls[::-1])
        self.assertFalse(change("site",["a.org","b.org"],"disable")["items"][0]["enabled"])
        with self.assertRaises(ValueError):change("site",["a.org"])


    def test_ordered(self):
        hosts=["a.org","b.org","c.org"]
        state=dict(sites={k:dict(host=k,enabled=True) for k in hosts},sources={})
        src=dict(url="demo",mid="42",sid="s",custom_rss="https://fallback.org/rss")
        x=dict(name="星海",season=1)
        cfg=dict(p.defaults(),_seek={2,4},mode="strict",quality="1080",subtitle="any",dual="any",voice="any",subtype="any",video_codec="any")
        def fetch(sites,*args):
            h=next(iter(sites))
            num=2 if h=="a.org" else 4
            title=f"星海 - {num:02} 1080P [简中]"
            return [(h,[(title,{h:("磁力","magnet")},h)],{},{})]
        def read():return p.read_independent(src,x,cfg,state,time.monotonic()+10,lambda *a:None,{},{})
        with patch.object(p,"site_results",side_effect=fetch) as sites,patch.object(p,"request",side_effect=AssertionError):
            self.assertEqual(len(read()),2)
            self.assertEqual(sites.call_count,2)
            cfg.update(_seek={6})
            with patch.object(p,"request",return_value=b"<rss><channel/></rss>") as rss:
                read()
                rss.assert_called_once()
                self.assertEqual(rss.call_args.args[0],src["custom_rss"])
            state["strategyMode"]="compare"
            src.pop("custom_rss")
            read()
            self.assertEqual(len(sites.call_args.args[0]),3)


    def test_ten_thousand(self):
        with r.closing(p.sqlite3.connect(r.jobs_path(self.ctx))) as db,db:
            db.execute("CREATE TABLE jobs(id TEXT PRIMARY KEY,title,status,ticket)")
            db.executemany("INSERT INTO jobs VALUES(?,?,'queue',NULL)",[(str(i)+":115",f"星海{i//50} S01E{i%50+1:02}") for i in range(10000)])
        for size in [10,20,50]:
            start=time.perf_counter()
            result=p.handle_page_action("task_list",dict(limit=size,offset=99999,group=True),self.ctx)
            self.assertEqual((result["count"],result["offset"],len(result["rows"])),(10000,10000-size,size))
            print("group",size,round((time.perf_counter()-start)*1000),"ms")

    def test_many_sites(self):
        hosts=["s"+str(i)+".example.org" for i in range(30)]
        state=p.load_state(self.ctx)
        state.update(sites={h:dict(host=h,path="/rss?q={keyword}",enabled=True) for h in hosts})
        urls=["https://rss.example.org/"+str(i) for i in range(4)]
        state.update(sources={p.uid(x):dict(url=x,enabled=True) for x in urls},rssOrder=list(map(p.uid,reversed(urls))))
        self.assertEqual(p.combined({},state),urls[::-1])
        with self.assertRaises(ValueError):p.site_action(dict(op="add",url="extra.example.org"),state,{},self.ctx)
        with patch.object(p,"request",return_value=b"<rss><channel/></rss>") as probe:
            for i in range(0,30,3):
                result=p.site_action(dict(op="health",ids=hosts[i:i+3]),state,{},self.ctx)
                self.assertEqual(len(result["reports"]),3)
            self.assertEqual(probe.call_count,90)
        self.assertEqual(list(p.load_state(self.ctx)["sites"]),hosts)

    def test_total_cap(self):
        with r.closing(p.sqlite3.connect(":memory:")) as db:
            db.execute("CREATE TABLE round_jobs(id PRIMARY KEY,start,kind,sid)")
            for i in range(10):
                self.assertTrue(p.permit_auto(db,dict(start=1),"new","a",{}))
                db.execute("INSERT INTO round_jobs VALUES(?,1,'new','a')",(i,))
            for k in ("fill","upgrade","new"):self.assertFalse(p.permit_auto(db,dict(start=1),k,"a",{}))


    def test_checks_off(self):
        cfg=dict(feeds="https://example.org/rss",active=False,inventory=False)
        def switch(on):p.handle_page_action("control",dict(op="checks",enabled=on),self.ctx)
        with patch.object(p,"full_run",return_value={}) as run:
            switch(False)
            p.run(cfg,self.ctx)
            run.assert_not_called()
            self.assertTrue(p.control.status(self.ctx)["auto"])
            switch(True)
            p.run(cfg,self.ctx)
            run.assert_called_once()


if __name__=="__main__":unittest.main()
