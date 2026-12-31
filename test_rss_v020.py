"""v0.1.20 本地定向测试。"""
import unittest,time
from unittest.mock import patch
import test_rss_v019 as prior
from test_rss_v012 import p,s
import reconcile as r


class Update(unittest.TestCase):
    setUp=prior.Chain.setUp
    seed=prior.Chain.seed

    def test_active(self):
        self.seed()
        t=next(iter(r.tasks(self.ctx).values()))
        with patch.object(time,"time",return_value=time.time()+1) as clock:
            for delay,pct in [(0,10),(1700,11),(1799,11),(1,11)]:
                clock.return_value+=delay
                self.disk.clouddownload_task_list=lambda *a,**kw:dict(state=True,tasks=[dict(info_hash=t["hash"],status=1,percentDone=pct)])
                s.poll(self.disk,self.ctx,time.monotonic()+6)
                row=r.page(self.ctx,{})["rows"][0]
                self.assertEqual(row["stalled"],delay==1)
            self.assertIn("暂不移交",row["probeNote"])
            clock.return_value+=21600
            self.assertTrue(r.page(self.ctx,{})["rows"][0]["issue"])
        self.assertFalse(self.disk.moves)

    def test_delete(self):
        self.seed()
        key=next(iter(r.tasks(self.ctx)))
        s.poll(self.disk,self.ctx,time.monotonic()+5,inspect_ids=[key])
        self.assertEqual(r.tasks(self.ctx)[key]["phase"],"待改名")
        self.assertEqual(r.page(self.ctx,{},category="retained")["count"],0)
        state={}
        r.manage(self.ctx,state,[key],"hide",False)
        self.assertEqual(r.page(self.ctx,state)["count"],0)
        self.assertEqual(r.page(self.ctx,state,category="hidden")["count"],1)
        data=dict(ids=[key],mode="keep")
        plan=r.delete_records(self.ctx,state,data)
        self.assertEqual(plan["stopped"],1)
        data.update(confirmed=True,token=plan["token"])
        with self.assertRaises(ValueError):r.delete_records(self.ctx,state,data)
        data.update(stopTracking=True)
        with self.assertRaises(ValueError):r.delete_records(self.ctx,state,dict(data,mode="release",allowRetry=True))
        self.assertEqual(r.delete_records(self.ctx,state,data)["deleted"],1)
        self.assertFalse(r.tasks(self.ctx))
        self.assertFalse(self.disk.moves)
        self.assertIn("101",self.disk.items)


    def test_lock(self):
        self.seed()
        key=next(iter(r.tasks(self.ctx)))
        state=dict(series={"show":dict(name="星海",season=1,latest=2)},history=[],checks={},sources={})
        data=dict(ids=[key],mode="keep")
        plan=r.delete_records(self.ctx,state,data)
        r.delete_records(self.ctx,state,dict(data,confirmed=True,token=plan["token"],stopTracking=True))
        with r.closing(p.sqlite3.connect(r.jobs_path(self.ctx))) as db:
            db.execute("CREATE TABLE jobs(id,title,status,link,scope,ticket)")
            with patch.object(r.follow,"missing",return_value={1}):
                r.recover_deleted(db,state["series"],{},lambda *a:True)
            self.assertEqual(db.execute("SELECT id FROM dedup").fetchone()[0],key)
        self.assertIn(("new",1),r.stopped(self.ctx,{"show":dict(alias="new")}))
        self.assertNotIn(1,p.wall(state,dict(inventory=False),self.ctx)[0]["gaps"])
        self.assertEqual(r.page(self.ctx,state,category="retained")["count"],1)
        data.update(mode="release")
        data.update(confirmed=True,token=r.delete_records(self.ctx,state,data)["token"])
        with self.assertRaises(ValueError):r.delete_records(self.ctx,state,data)
        r.delete_records(self.ctx,state,dict(data,allowRetry=True))
        self.assertFalse(r.stopped(self.ctx,{}))
        self.assertIn(1,p.wall(state,dict(inventory=False),self.ctx)[0]["gaps"])


    def test_search(self):
        host="example.org"
        sites={host:dict(host=host,path="/rss?q={keyword}",enabled=True)}
        empty=b"<rss><channel/></rss>"
        feed=("<rss><channel><item><title>Star - 01</title><link>magnet:?xt=urn:btih:"+"a"*40+"</link></item></channel></rss>").encode()
        show=dict(name="星海",season=1,original="Star")
        with patch.object(p,"request",side_effect=[empty,feed]) as req:
            report=p.site_action(dict(op="coverage",host=host),dict(sites=sites,series={"s":show}),{},self.ctx)
            self.assertEqual((report["total"],report["hits"],req.call_count),(1,1,2))
        page=b'<rss><channel><link rel="next" href="?q=Star&amp;page=2"/></channel></rss>'
        self.assertFalse(p.next_feed(page,"https://example.org/rss?q=Other"))
        with patch.object(p,"request",side_effect=[page,feed]):
            self.assertEqual(len(p.site_results(sites,dict(name="Star"),{},time.monotonic()+5)[0][1]),1)
        with patch.object(p,"request",side_effect=TimeoutError):
            self.assertIsNone(p.site_results(sites,show,{},time.monotonic()+5)[0][1])


    def test_priority(self):
        self.seed()
        task=next(iter(r.tasks(self.ctx).values()))
        with r.closing(s.database(self.ctx)) as db:s.put(db,task,"已入库")
        start=task["events"][-1][0]
        state=dict(series={"show":dict(name="星海",season=1)})
        self.assertFalse(p.waiting_stock(self.ctx,state,start+3599))
        self.assertEqual(p.waiting_stock(self.ctx,state,start+3600),["show"])
        state["handoff_stock_at"]=start+3600
        self.assertFalse(p.waiting_stock(self.ctx,state,start+4000))


    def test_stale_confirmation(self):
        self.seed()
        key=next(iter(r.tasks(self.ctx)))
        data=dict(ids=[key],mode="release")
        token=r.delete_records(self.ctx,{},data)["token"]
        s.poll(self.disk,self.ctx,time.monotonic()+6,inspect_ids=[key])
        with self.assertRaisesRegex(ValueError,"状态已变化"):
            r.delete_records(self.ctx,{},dict(data,token=token,confirmed=True,stopTracking=True,allowRetry=True))
        self.assertEqual(r.tasks(self.ctx)[key]["phase"],"待改名")

    def test_day(self):
        self.seed()
        key=next(iter(r.tasks(self.ctx)))
        info=key.split(":")[0]
        self.disk.clouddownload_task_list=lambda *a,**kw:dict(state=True,tasks=[dict(info_hash=info,status=1)])
        with patch.object(time,"time",return_value=time.time()+1) as clock,patch.object(s,"contents",wraps=s.contents) as reads:
            for i in range(289):
                s.poll(self.disk,dict(self.ctx),time.monotonic()+5)
                clock.return_value+=300
            self.assertEqual(reads.call_count,48)
            self.assertEqual(r.page(self.ctx,{},issues=True)["count"],1)
            self.assertIn("6 小时",r.overview(r.tasks(self.ctx),{})["rows"][0][2])
            self.assertFalse(self.disk.moves)
            self.disk.clouddownload_task_list=lambda *a,**kw:dict(state=True,tasks=[dict(info_hash=info,status=2)])
            s.poll(self.disk,self.ctx,time.monotonic()+5)
            self.assertEqual(self.disk.moves,1)
            self.assertEqual(len(self.disk.downloads),1)
            self.assertNotIn("progressAt",r.tasks(self.ctx)[key])

    def test_coverage_batches(self):
        host="example.org"
        state=dict(sites={host:dict(host=host,path="/rss?q={keyword}",enabled=True)},
                   series={str(i):dict(name="星海"+str(i),season=1) for i in range(19)})
        data=dict(op="coverage",host=host)
        with patch.object(p,"request",return_value=b"<rss><channel/></rss>") as req:
            for _ in range(10):
                report=p.site_action(data,state,{},self.ctx)
                data.update(offset=report["offset"],version=report["version"])
            self.assertEqual((data["offset"],req.call_count),(19,19))
            state["series"].pop("0")
            with self.assertRaisesRegex(ValueError,"订阅已变化"):p.site_action(data,state,{},self.ctx)


import test_rss_v013 as old


class Refill(unittest.TestCase):
    setUp=old.Recovery.setUp
    route=old.Recovery.route
    submit=old.Recovery.submit
    task=old.Recovery.task

    def test_keep_release(self):
        self.assertEqual(self.submit(),1)
        key=self.task()["id"]
        def remove(mode):
            data=dict(ids=[key],op="delete",mode=mode)
            plan=p.handle_page_action("task_change",data,self.ctx)
            result=p.handle_page_action("task_change",dict(data,token=plan["token"],confirmed=True,stopTracking=True,allowRetry=mode=="release"),self.ctx)
            self.assertEqual(result["deleted"],1)
        remove("keep")
        self.n=2
        state=p.load_state(self.ctx)
        x=next(iter(state["series"].values()))
        now=time.time()
        x.update(stock_ok=True,stock_key=p.follow.identity(x),inventory_time=now,synced=now,inventory=[2],stock_missing=[1])
        state.update(stock_checked=now,inventory_cache=dict(synced=now))
        p.save_state(state,self.ctx)
        cfg=dict(self.params,inventory=True,_prechecked=True)
        self.assertEqual(p.full_run(cfg,self.ctx)["accepted"],0)
        remove("release")
        self.assertEqual(p.full_run(cfg,self.ctx)["accepted"],1)
        self.assertEqual(p.full_run(cfg,self.ctx)["accepted"],0)
        self.assertEqual(len(self.c.downloads),2)


if __name__=="__main__":unittest.main()
