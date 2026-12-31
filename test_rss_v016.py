"""直接使用源码目录和本地模拟数据，无需网盘或容器。"""
import sys,time,tempfile,unittest,json
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(sys.argv.pop(1) if len(sys.argv)>1 else "src").resolve()))
import plugin as p, control, staging, series, follow, mikan


class Verification(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.feed="https://mikanani.me/RSS/MyBangumi?token=example"
        self.ctx={"data_dir":tmp.name,"params":{"feeds":self.feed,"token":"sample"}}
        self.show=dict(tmdb="42",season=1,latest=4,name="星海")
        self.state=dict(history=[],checks={},sources={},series={"s":self.show})
        self.rows=[dict(id="a",last_sync_at=time.time())]

    def get(self,path):
        if path.endswith("/servers"):return self.rows
        if "/works?" in path:return dict(items=[dict(tmdb_id=42,key="tv:42")],inventory_token=["x"])
        self.assertIn("inventory_token=",path)
        return dict(present=[1,3],season=1)

    def stock(self,server=""):
        return follow.inventory(self.get,[self.show],time.monotonic()+5,server)

    def test_nine_releases_six_titles(self):
        titles=["星海 - 12 [简繁内封]","星海 - 12 [简体内嵌]","青山 - 12","球场 S03E06",
                "魔法 - 11","山水 第三季 - 12","远行 - 12","球场 S03E12","魔法 - 12"]
        raw="<rss><channel>"+"".join(f"<item><title>{t}</title><link>magnet:?xt=urn:btih:{i:040x}</link></item>"
                                      for i,t in enumerate(titles))+"</channel></rss>"
        items=list(p.entries(raw.encode(),True))
        stats=p.feed_stats(items)
        self.assertEqual((stats["titles"],stats["episodes"],stats["unique"]),(6,8,9))
        self.assertIn("同集其他版本",stats["notes"][1])
        stats=p.feed_stats(items+items[:1])
        self.assertEqual((stats["unique"],stats["duplicates"]),(9,1))
        self.assertIn("链接重复",stats["notes"][-1])
        self.assertEqual(p.feed_stats(items,None,items[1:])["filtered"],1)

    def test_stock_ttd_8111(self):
        self.show.update(name="FX战士久留美",latest=12)
        def get(path):
            if "/gaps?" in path:return [dict(season=1,present=[12],missing=list(range(1,12)),present_count=1,missing_count=11)]
            return self.get(path)
        follow.inventory(get,[self.show],time.monotonic()+5)
        wall=p.wall(self.state,{},self.ctx)[0]
        self.assertTrue(wall["verified"])
        self.assertEqual(wall["confirmed"],[12])
        self.assertEqual(wall["stockGaps"],list(range(1,12)))
        self.assertFalse(p.auto_fill(self.show,{}))
        self.assertTrue(p.auto_fill(self.show,dict(auto_fill=True),1))
        self.assertNotIn(12,follow.missing(self.show))

    def test_stock_detail_guard(self):
        season=dict(season=1,present_count=1,present=[12],missing_count=11,missing=list(range(1,12)))
        detail=dict(key="tv:42",inventory_token=["x"],seasons=[season])
        def get(path):
            if "/gaps?" in path:return [dict(season=1,present="private",missing=[1])]
            if "/detail?" in path:return detail
            return self.get(path)
        def check():return follow.inventory(get,[self.show],time.monotonic()+5)
        check()
        self.assertEqual(follow.missing(self.show),set(range(1,12)))
        season["missing_count"]=40
        msg=check()
        self.assertNotIn("private",msg)
        self.assertIn("missing",msg)
        self.assertFalse(follow.verified(self.show))
        self.assertEqual(p.wall(self.state,{},self.ctx)[0]["previousStock"]["count"],1)
        season["missing_count"]=11
        detail["inventory_token"]=["new"]
        self.assertIn("库存已变化",check())
        self.assertFalse(follow.missing(self.show))

    def test_stock_season_array(self):
        data=[dict(season=2,present=[3],missing=[1,2]),dict(season=1,present=[1,3],missing=[2])]
        def get(path):return data if "/gaps?" in path else self.get(path)
        follow.inventory(get,[self.show],time.monotonic()+5)
        self.assertEqual(follow.missing(self.show),{2})
        data[1]["inventory_token"]=["wrong"]
        follow.inventory(get,[self.show],time.monotonic()+5)
        self.assertFalse(follow.verified(self.show))

    def test_stock_counts_not_candidates(self):
        self.show.update(owned=[1],ignored=[2],latest=12)
        def get(path):
            if "/gaps?" in path:return dict(present_episodes=[12],missing_episodes=list(range(1,12)))
            return self.get(path)
        follow.inventory(get,[self.show],time.monotonic()+5)
        wall=p.wall(self.state,{},self.ctx)[0]
        self.assertEqual(wall["stockGaps"],list(range(1,12)))
        self.assertEqual(wall["gaps"],list(range(3,12)))
        self.assertEqual(wall["inventory"],[12])
        self.show["stock_block"]=True
        self.assertFalse(follow.missing(self.show))
        self.assertEqual(len(follow.stock_gaps(self.show)),11)

    def test_isolated_failure_and_summary(self):
        other=dict(name="青山",season=1,latest=12,tmdb="43")
        self.state["series"]["other"]=other
        def get(path):
            if "/works?" in path:
                return dict(inventory_token=["x"],works=[dict(key="a",tmdb_id=42),
                    dict(key="b",tmdb_id=43,seasons=[dict(season=1,prefix_missing_count=11,internal_missing_count=0)])])
            if "key=b" in path:raise RuntimeError("HTTP 403 token=private")
            if "/gaps?" in path:return dict(present=[1,3],missing=[2])
            return self.get(path)
        msg=follow.inventory(get,[self.show,other],time.monotonic()+5)
        self.assertIn("HTTP 403",msg)
        self.assertNotIn("private",msg)
        self.assertEqual(follow.missing(self.show),{2})
        wall=next(x for x in p.wall(self.state,{},self.ctx) if x["id"]=="other")
        self.assertEqual(wall["summaryMissing"],11)
        self.assertFalse(wall["available"])
        self.assertFalse(follow.missing(other))

    def test_last_good_stock_display_only(self):
        self.stock()
        def fail(path):raise TimeoutError("private")
        msg=follow.inventory(fail,[self.show],time.monotonic()+5)
        self.assertIn("库存服务器 · 读取超时",msg)
        wall=p.wall(self.state,{},self.ctx)[0]
        self.assertEqual(wall["previousStock"]["count"],2)
        self.assertFalse(wall["verified"])
        self.assertFalse(wall["available"])
        self.state["library"]="other"
        self.assertNotIn("previousStock",p.wall(self.state,{},self.ctx)[0])

    def test_unknown_never_zero(self):
        self.rows=[]
        self.stock()
        x=p.wall(self.state,{},self.ctx)[0]
        self.assertFalse(x["verified"])
        self.assertEqual(x["gaps"],[])

    def test_multiple(self):
        self.rows.append(dict(id="b",last_sync_at=time.time()))
        self.assertIn("选择",self.stock())
        self.stock("b")
        self.assertTrue(follow.verified(self.show))
        self.assertEqual(series.progress(self.show,set())["gaps"],[2,4])

    def test_old_snapshot(self):
        self.rows[0]["last_sync_at"]-=22000
        self.stock()
        self.assertFalse(follow.verified(self.show))
        self.assertFalse(p.wall(self.state,{},self.ctx)[0]["available"])

    def test_bound_season(self):
        self.show.update(season=2,target_season=1,offset=-12)
        self.stock()
        self.assertEqual(self.show["inventory"],[13,15])
        self.show["offset"]=0
        self.assertFalse(follow.verified(self.show))

    def test_stock_is_not_rss_estimate(self):
        self.stock()
        self.assertEqual(p.wall(self.state,{},self.ctx)[0]["gaps"],[])
        def get(path):
            if "/gaps?" in path:return dict(present=[1,3],missing=[2,3])
            return self.get(path)
        follow.inventory(get,[self.show],time.monotonic()+5)
        self.assertEqual(p.wall(self.state,{},self.ctx)[0]["gaps"],[2])
        self.assertEqual(p.wall(self.state,{"inventory":False},self.ctx)[0]["gaps"],[1,2,3,4])

    def test_stock_compare_batch(self):
        self.show.update(independent=True,total=12)
        calls=[]
        def get(path):
            if "/gaps?" in path:return dict(present=[1,2,3,4],missing=[],season=1)
            if "/detail?" in path:return dict(inventory_token=["x"],comparison=comp)
            return self.get(path)
        get.compare=lambda server,keys:calls.append((server,keys)) or {"success":True}
        def check():p.check_inventory(get,self.state,time.monotonic()+5)
        check()
        self.assertEqual(calls,[("a",["tv:42"])])
        comp=dict(state="success",checked_at=time.time(),seasons={"1":dict(official_numbers=list(range(1,13)),aired_numbers=[1,2,3,4])})
        self.state["comparison"]["due"]=1
        check()
        self.assertEqual(p.tracking_state(self.show),"已追平")
        self.assertEqual(p.stock_plan(self.show,{},set(),set()),set())
        self.assertFalse(follow.missing(self.show))
        self.assertEqual(len(calls),1)
        comp["seasons"]["1"]["aired_numbers"].append(5)
        p.check_inventory(get,self.state,time.monotonic()+5,force=True)
        self.assertEqual(follow.missing(self.show),{5})
        self.assertEqual(p.stock_plan(self.show,{},set(),set()),{5})
        comp["seasons"]["1"]["aired_numbers"].append(5)
        p.check_inventory(get,self.state,time.monotonic()+5,force=True)
        self.assertFalse(p.official_aired(self.show))
        self.assertEqual(self.show["inventory"],[1,2,3,4])

    def test_stock_manual_anchor(self):
        self.rows[0]["last_sync_at"]-=3600
        p.save_state(self.state,self.ctx)
        with patch.object(p,"media_get",return_value=self.get),patch.object(p,"dashboard",return_value={}):
            p.page_action("verify_stock",{},self.ctx)
        saved=p.load_state(self.ctx)
        self.assertAlmostEqual(saved["stock_due"],time.time()+21600,delta=2)
        self.assertEqual(saved["series"]["s"]["synced"],self.rows[0]["last_sync_at"])
        with patch.object(time,"time",return_value=self.rows[0]["last_sync_at"]+21601):
            self.assertFalse(follow.verified(saved["series"]["s"]))

    def test_stock_official_failure_keeps_local(self):
        def get(path):
            if "/works?" in path:return dict(items=[dict(tmdb_id=42,key="tv:42",status="official_missing")],inventory_token=["x"])
            if "/detail?" in path:raise RuntimeError("HTTP 503")
            if "/gaps?" in path:return dict(present=[1,3],missing=[2])
            return self.get(path)
        follow.inventory(get,[self.show],time.monotonic()+5)
        self.assertTrue(follow.verified(self.show))
        self.assertEqual(follow.missing(self.show),{2})
        self.assertFalse(p.official_aired(self.show))

    def test_control_force_and_skip(self):
        fid=p.uid(self.feed)
        p.save_state(self.state,self.ctx)
        def op(action,**kw):return p._handle("control",dict(op=action,ids=[fid],**kw),self.ctx)
        run=op("start",season="s",forceSearch=True)["run"]
        with patch.object(p,"page_action",return_value=dict(cards=[])):
            p._handle("scan",dict(id=fid,run=run),self.ctx)
        first=op("finish",run=run)["lastCheck"]
        run=op("start")["run"]
        with patch.object(p,"page_action",return_value=dict(cards=[dict(id=fid,skip="已追平")])):
            p._handle("verify_stock",dict(reuse=True,run=run),self.ctx)
        self.assertGreaterEqual(op("finish",run=run)["lastCheck"],first)

    def test_control_finish_clock(self):
        fid=p.uid(self.feed)
        p.save_state(self.state,self.ctx)
        def op(action,**kw):return p._handle("control",dict(op=action,ids=[fid],send=True,**kw),self.ctx)
        for end,queued in [("stop",0),("finish",2),("finish",0)]:
            run=op("start")["run"]
            with patch.object(p,"page_action",return_value=dict(accepted=1,queued=queued)):
                p._handle("submit_scan",dict(id=fid,run=run),self.ctx)
            self.assertFalse(p.load_state(self.ctx)["checks"].get(fid,{}).get("completed"))
            now=time.time()
            result=op(end,run=run)
        self.assertGreaterEqual(result["lastCheck"],now)
        self.assertEqual(result["nextCheck"],result["lastCheck"]+21600)

    def test_stock_official(self):
        row=dict(tmdb_id=42,key="tv:42",status="official_missing")
        comparison=dict(state="success",checked_at=time.time(),seasons=[dict(season=1,missing=[3,4])])
        gaps=dict(present=[1,3],missing=[2])
        def get(path):
            if "/works?" in path:return dict(items=[row],inventory_token=["x"])
            if "/detail?" in path:return dict(comparison=comparison)
            if "/gaps?" in path:return gaps
            return self.get(path)
        def check():
            follow.inventory(get,[self.show],time.monotonic()+5)
            return follow.missing(self.show)
        self.assertEqual(check(),{2,4})
        comparison["checked_at"]-=21601
        self.assertEqual(check(),{2})
        comparison.update(checked_at=time.time(),state="failed")
        self.assertEqual(check(),{2})
        comparison.update(state="success",seasons=[dict(season=1,missing_count=4)])
        self.assertEqual(check(),{2})
        comparison.update(seasons={"1":[1,2]})
        gaps.update(present=[],missing=[])
        self.show.update(offset=-12)
        self.assertEqual(check(),{13,14})
        gaps.update(present=[1],missing=[2])
        for flag in ("protected","manually_completed"):
            row[flag]=True
            self.assertFalse(check())
            row.pop(flag)
        gaps["inventory_token"]=["y"]
        self.assertFalse(check())
        self.assertFalse(follow.verified(self.show))

    def test_resume_inventory_pages(self):
        calls=[]
        cache={}
        def get(path):
            calls.append(path)
            if "/works?page=1" in path:return dict(items=[],pages=2,inventory_token=["x"])
            if "/gaps?" in path:return dict(present=[1,3],missing=[2])
            return self.get(path)
        def check(seconds):
            return follow.inventory(get,[self.show],time.monotonic()+seconds,cache=cache)
        check(-1)
        self.assertTrue(cache["pending"])
        check(5)
        self.assertFalse(cache["pending"])
        self.assertEqual(follow.missing(self.show),{2})
        check(5)
        self.assertEqual(sum("/works?page=2" in call for call in calls),1)
        self.assertEqual(sum("/gaps?" in call for call in calls),1)

    def test_background_rounds(self):
        second="https://example.org/feed.xml"
        params=dict(feeds=self.feed+"\n"+second,active=False)
        with patch.object(p,"full_run",return_value={"accepted":0}) as scan:
            p.run(params,self.ctx)
            self.assertEqual(p.load_state(self.ctx)["feed_queue"],[p.uid(second)])
            p.run(params,self.ctx)
            p.run(params,self.ctx)
            self.assertEqual([x.args[0]["_batch_feed"] for x in scan.call_args_list],[p.uid(self.feed),p.uid(second)])
            self.assertIsNone(p._batch_deadline.get())
            control.status(self.ctx,"stop")
            p.run(params,self.ctx)
            self.assertNotIn("feed_queue",p.load_state(self.ctx))

    def test_mikan_public(self):
        x={"mikan_hash":"a"*40,"season":1,"name":"星海"}
        page='<script type="application/json" id="mikan-data">'+json.dumps(dict(hash="a"*40,bangumiId=42,bangumiTitle="星海",subtitleGroupId=3))+'</script>'
        api=json.dumps(dict(id=42,coverUrl="/images/Bangumi/202610/test.jpg",totalEpisode=12))
        with patch.object(p,"request",side_effect=[page.encode(),api.encode()]) as req:
            p.fill_poster(x,{"proxy":"http://example.org:8080"})
            self.assertEqual(x["poster"],mikan.ROOT+"/images/Bangumi/202610/test.jpg")
            self.assertEqual(x["total"],12)
            self.assertEqual(req.call_args.args[0],mikan.ROOT+"/api/v1/bangumi/42")
        self.assertEqual(mikan.episode(page.encode(),"a"*40)["gid"],"3")
        self.assertRaises(ValueError,mikan.episode,page.encode(),"b"*40)

    def test_mikan_nine(self):
        fid=p.uid(self.feed)
        self.state["series"]={str(i):dict(name="作品"+str(i),latest=1,season=1) for i in range(1,10)}
        self.state["binding"]=dict(fid=fid,entries={k:dict(sid=k) for k in self.state["series"]})
        p.save_state(self.state,self.ctx)
        path=Path(self.ctx["data_dir"])/"binding.enc"
        path.write_bytes(b"unused")
        with patch.object(p,"request",side_effect=AssertionError("unexpected network")):
            view=p.handle_page_action("status",{},self.ctx)
            self.assertEqual(view["cards"][0]["pending"],9)
            self.assertTrue(view["legacyLogin"])
            self.assertEqual(len(p.handle_page_action("account_off",{},self.ctx)["wall"]),9)
            self.assertFalse(path.exists())
        self.assertFalse(set(p.manifest()["sidebar"]["actions"])&{"account_login","account_sync","account_prepare"})

    def test_mikan_rss_covers(self):
        raw=b'<rss><channel><item><title>Star - 01</title><thumbnail url="/images/Bangumi/202612/a.jpg"/></item></channel></rss>'
        covers={}
        list(p.entries(raw,covers=covers))
        self.assertEqual(covers["Star - 01"],mikan.ROOT+"/images/Bangumi/202612/a.jpg")
        self.assertFalse(mikan.cover("https://image.tmdb.org/images/Bangumi/a.jpg"))

    def test_inventory_ambiguity(self):
        self.show.pop("tmdb")
        rows=[dict(key="tv:"+str(i),tmdb_id=i,title="星海",year=2000+i) for i in (1,2)]
        def get(path):
            if "/works?" in path:return dict(items=rows,inventory_token=["demo"])
            return self.get(path)
        follow.inventory(get,[self.show],time.monotonic()+5)
        self.assertNotIn("tmdb",self.show)
        self.show.update(year=2002)
        follow.inventory(get,[self.show],time.monotonic()+5)
        self.assertEqual(self.show["tmdb"],"2")

    def test_missing_title_recovery(self):
        fid=p.uid(self.feed)
        info=dict(unparsed={"key":"a"*40},episodes={})
        self.state["checks"][fid]=info
        page='<script id="mikan-data">'+json.dumps(dict(hash="a"*40,bangumiId=99,bangumiTitle="银河"))+'</script>'
        with patch.object(p,"request",return_value=page.encode()) as request:
            p.recover_title(self.state,fid,{"_proxy":""})
            p.recover_title(self.state,fid,{"_proxy":""})
            self.assertEqual(request.call_count,1)
            self.assertNotIn("token",request.call_args.args[0])
        x=self.state["series"][self.state["assignments"]["key"]]
        self.assertEqual(x["name"],"银河")
        self.assertEqual(x["latest"],0)

    def test_personal_feed_to_cover_without_login(self):
        anchor="b"*40
        raw=("<rss><channel><item><title>[A] 星海 - 03 [1080p]</title><link>"+mikan.ROOT+"/Home/Episode/"+anchor+"</link></item></channel></rss>").encode()
        def route(url,*args,**kwargs):
            if url==self.feed:return raw
            self.assertNotIn("token=",url)
            if url==mikan.ROOT+"/Home/Episode/"+anchor:
                return ('<script id="mikan-data">'+json.dumps(dict(hash=anchor,bangumiId=42,bangumiTitle="星海",subtitleGroupId=5))+'</script>').encode()
            if url==mikan.ROOT+"/RSS/Bangumi?bangumiId=42&subgroupid=5":return raw
            if url==mikan.ROOT+"/api/v1/bangumi/42":
                return json.dumps(dict(id=42,title="星海",coverUrl="/images/Bangumi/a.jpg",dayOfWeek="星期三")).encode()
            self.fail(url)
        self.ctx["params"]=dict(feeds=self.feed,active=False)
        with patch.object(p,"request",side_effect=route) as req:
            p.run(self.ctx["params"],self.ctx)
            wall=self.act("status")["wall"]
            self.assertEqual(len(wall),1)
            self.assertEqual(wall[0]["poster"],mikan.ROOT+"/images/Bangumi/a.jpg")
            self.assertEqual(self.act("calendar")["weekly"][0][0],"星期三")
            self.act("posters",id=wall[0]["id"])
            self.assertEqual(req.call_count,4)

    def test_old_poster_not_loaded(self):
        self.show.update(poster="https://image.tmdb.org/t/p/w342/a.jpg",attempt=time.time())
        p.save_state(self.state,self.ctx)
        with patch.object(p,"request",side_effect=AssertionError("unexpected network")):
            view=p.handle_page_action("status",{},self.ctx)
            self.assertFalse(view["wall"][0]["poster"])
            self.assertNotIn("image.tmdb.org",str(view))

    def test_network_policy(self):
        with patch.object(p,"build_opener",side_effect=AssertionError("blocked before network")):
            for path in ("/api/media/search?q=abc","/api/media/details/tmdb/tv/1","/api/organize-history/recognize-test"):
                self.assertRaises(RuntimeError,p.request,"https://example.org"+path,token="sample")
            self.assertRaises(RuntimeError,p.request,"https://image.tmdb.org/t/p/w342/abc.jpg")
        p.network_summary(self.ctx,{"mikan":2})
        self.assertEqual(p.network_summary(self.ctx),{"mikan":2})

    def test_source_batch_atomic(self):
        self.state["sources"]={str(n):dict(url="https://example.org/"+str(n),enabled=True) for n in range(2)}
        p.save_state(self.state,self.ctx)
        with self.assertRaises(ValueError):
            p.handle_page_action("source_batch",dict(ids=["0","gone"],enabled=False),self.ctx)
        self.assertTrue(p.load_state(self.ctx)["sources"]["0"]["enabled"])
        p.handle_page_action("source_batch",dict(ids=["0","1"],enabled=False),self.ctx)
        self.assertFalse(any(v["enabled"] for v in p.load_state(self.ctx)["sources"].values()))

    def test_nested_and_sidecar(self):
        tree={"root":[("inner","剧名",False)],"inner":[("leaf","video",False)],
              "leaf":[("1","星海 S01E02 1080p AVC.mkv",True),("2","星海 S01E02 1080p AVC.chs.ass",True)]}
        t=dict(cid="root",season=1,ep=2,display="星海",target_season=3,target_ep=4)
        with patch.object(staging,"listing",side_effect=lambda c,k,metadata=None:tree[k]):
            files=staging.files(None,t)
            self.assertEqual(files["1"],"星海 - S03E04 1080p.AVC.mkv")
            self.assertEqual(files["2"],"星海 - S03E04 1080p.AVC.chs.ass")
            self.assertEqual(t["original"]["1"],tree["leaf"][0][1])

    def test_control_receipts(self):
        fid=p.uid(self.feed)
        def cmd(op,**kw):return p.handle_page_action("control",dict(op=op,ids=[fid],send=True,**kw),self.ctx)
        run=cmd("start")["run"]
        with patch.object(p,"page_action",return_value=dict(accepted=0,queued=0)) as action:
            p._handle("verify_stock",dict(reuse=True,run=run),self.ctx)
            self.assertEqual(cmd("status")["progress"]["phase"],"verify_stock")
            action.return_value=dict(accepted=3,queued=7)
            p._handle("submit_scan",dict(id=fid,run=run),self.ctx)
            state=cmd("status")
            self.assertEqual(state["at"],cmd("status")["at"])
            self.assertEqual(state["progress"],dict(phase="submit_scan",index=0,accepted=3,here=3,queued=7,done=False))
            self.assertFalse(cmd("pause")["interrupted"])
            cmd("resume")
            newer=cmd("start")
            for op in ("pause","stop","finish"):
                with self.assertRaisesRegex(ValueError,"任务已切换"):cmd(op,run=run)
            self.assertEqual(cmd("status")["run"],newer["run"])
            self.assertIn("problem",p._handle("submit_scan",dict(id=fid,run=run),self.ctx))
            self.assertEqual(action.call_count,2)
            self.assertFalse(control.status(self.ctx,"lost")["interrupted"])
            with patch.object(control.time,"time",return_value=newer["at"]+65):
                self.assertTrue(control.status(self.ctx,"lost")["interrupted"])
            self.assertNotIn("progress",cmd("stop"))

    def test_stock_empty_display(self):
        def get(path):
            if "/gaps?" in path:return dict(present=[],missing=[1,2,3,4],season=1)
            return self.get(path)
        follow.inventory(get,[self.show],time.monotonic()+5)
        x=p.wall(self.state,{},self.ctx)[0]
        self.assertEqual(x.get("summaryMissing"),4)
        self.assertFalse(x["verified"] or x["available"] or x["gaps"])
        self.show.pop("stock_summary",None)
        self.show["stock_reason"]="库存中未找到该编号"
        x=p.wall(self.state,{},self.ctx)[0]
        self.assertEqual(x["estimatedMissing"],4)
        self.assertFalse(x["available"] or x["gaps"])
        self.show["stock_reason"]="库存编号冲突"
        self.assertNotIn("estimatedMissing",p.wall(self.state,{},self.ctx)[0])

    def test_probe_quick(self):
        with patch.object(p,"request",return_value={}) as req,patch.object(p,"checked_proxy") as proxy:
            result=p.probe(self.ctx["params"],quick=True)
            self.assertEqual(result["status"],"通过")
            self.assertEqual(req.call_count,1)
            proxy.assert_not_called()

    def test_control(self):
        def cmd(op):return p.handle_page_action("control",dict(op=op,ids=[p.uid(self.feed)],send=True),self.ctx)
        cmd("start")
        with control.exclusive(self.ctx):
            cmd("pause")
            self.assertTrue(control.blocked(self.ctx))
            with self.assertRaises(RuntimeError):
                with control.exclusive(self.ctx):pass
        self.assertTrue(cmd("status")["plan"]["send"])
        self.assertEqual(p.run({},self.ctx)["accepted"],0)
        cmd("resume")
        self.assertFalse(control.blocked(self.ctx))
        cmd("stop")
        self.assertEqual(p.run({},self.ctx)["accepted"],0)
        cmd("off")
        self.assertEqual(p.run({},self.ctx)["accepted"],0)

    def test_names(self):
        raw="[Nix-Raws] The Prince of Tennis II S03E02 [CR WEB-DL 1080p AVC AAC][SC_TC]"
        name=staging.stem("新网球王子 (2012)",3,2,(raw,"RSS 720p"))
        for tag in ("S03E02","CR","WEB-DL","1080p","AVC","AAC","SC_TC","Nix-Raws"):
            self.assertIn(tag,name)
        self.assertNotIn("720p",name)
        title=staging.stem("星海",1,2,"2160p HEVC 10bit DV HDR10+ TrueHD Atmos 7.1")
        self.assertIn("2160p.HEVC.10bit.DV.HDR10+.TrueHD.Atmos.7.1",title)

    def test_preflight_conflict(self):
        task=dict(sid="s",season=1,ep=2,names={"1":"星海 S01E02.mkv"},settings={"target":{"path":"/in"}})
        check=p.preflight(dict(self.ctx["params"],preflight=True),self.state)
        with patch.object(p,"request",side_effect=AssertionError("unexpected network")):
            check(task)
            task["names"]["1"]="星海 - S01E03 1080p.mkv"
            self.assertRaises(ValueError,check,task)
            task["names"]["1"]="星海 - S01E02 1080p.mkv"
            check(task)

    def act(self,action="workspace",**payload):
        return p.handle_page_action(action,payload,self.ctx)

    def test_patch_and_undo(self):
        self.show.update(preferred="A",quality="720",subtitle="tc")
        p.save_state(self.state,self.ctx)
        self.act("batch",ids=["s"],op="preferences",fields=["quality"],quality="1080",subtitle="",groups="")
        saved=p.load_state(self.ctx)["series"]["s"]
        self.assertEqual((saved["quality"],saved["subtitle"],saved["preferred"]),("1080","tc","A"))
        self.act(op="undo")
        self.assertEqual(p.load_state(self.ctx)["series"]["s"],self.show)
        self.act("batch",ids=["s"],op="pause")
        changed=p.load_state(self.ctx)
        changed["series"]["s"]["stop"]=False
        p.save_state(changed,self.ctx)
        with self.assertRaises(ValueError):self.act(op="undo")

    def test_policy_and_preview(self):
        self.act(op="policy",mode="view")
        self.assertFalse(p.effective(self.ctx["params"],self.ctx)["active"])
        self.assertTrue(p.effective(dict(self.ctx["params"],_only="a",active=True),self.ctx)["active"])
        self.act(op="policy",mode="fill")
        self.assertTrue(p.effective(self.ctx["params"],self.ctx)["auto_fill"])
        self.ctx["params"]["active"]=False
        self.assertFalse(p.effective(self.ctx["params"],self.ctx)["active"])
        r=self.act(op="preview",title="星海",season=1,episode=2,name="Test 1080p HEVC.mkv")
        self.assertIn("S01E02",r["name"])
        self.assertIn("1080p",r["name"])
        self.assertTrue(r["name"].endswith(".mkv"))

    def test_preference_backup(self):
        self.show.update(quality="1080",preferred="A",owned=[1,2],upgrade=True)
        p.save_state(self.state,self.ctx)
        backup=self.act(op="export")
        self.assertEqual(backup["shows"]["s"],dict(quality="1080",preferred="A",upgrade=True))
        self.act("batch",ids=["s"],op="preferences",fields=["quality"],quality="720")
        self.act(op="import",data=json.dumps(backup))
        self.assertEqual(p.load_state(self.ctx)["series"]["s"],self.show)
        backup["shows"]["s"]["owned"]=[5]
        with self.assertRaises(ValueError):self.act(op="import",data=json.dumps(backup))

    def test_archive_and_view(self):
        self.show.update(next_air=["2099-01-01",3])
        self.state["checks"][p.uid(self.feed)]=dict(episodes={"s":[1]})
        p.save_state(self.state,self.ctx)
        self.assertEqual(self.act("calendar")["items"][0][-1],"s")
        self.assertTrue(p.future_episode(self.show,3))
        self.assertEqual(self.act("batch",op="archive",ids=["s"])["wall"],[])
        self.act(op="view",sort="name",compact=True,mode="archived")
        r=self.act("status")
        self.assertTrue(r["view"]["compact"])
        self.assertFalse(r["wall"][0]["stopped"])
        self.assertEqual(self.act(op="show",id="s")["show"]["id"],"s")

    def test_batch_limits(self):
        p.save_state(self.state,self.ctx)
        with self.assertRaises(ValueError):self.act("batch",ids=["s"],op="preferences",fields=["disk_override"],disk_override="115")
        self.act("batch",ids=["s"],op="preferences",fields=["fill_override","upgrade"],fill_override=True,upgrade=False)
        show=p.load_state(self.ctx)["series"]["s"]
        self.assertTrue(p.auto_fill(show,{}))
        self.assertFalse(p.auto_fill(show,{"_policy":"new"}))
        self.assertFalse(show["upgrade"])

    def test_saved_template(self):
        p.save_state(self.state,self.ctx)
        self.act(op="template",values={"quality":"1080","upgrade":"off"})
        self.assertEqual(self.act("status")["template"]["upgrade"],"off")
        with self.assertRaises(ValueError):self.act(op="template",values={"token":"sample"})

    def test_latest_and_today(self):
        info={}
        with patch.object(series.time,"time",return_value=10):
            sid,_=series.remember(self.state,info,"星海 S01E01")
        with patch.object(series.time,"time",return_value=20):
            series.remember(self.state,info,"星海 S01E02")
        self.assertEqual(self.state["series"][sid]["last_resource"],20)
        self.state.update(today={sid:[2]},update_day=time.strftime("%Y-%m-%d",time.gmtime(time.time()+28800)))
        p.save_state(self.state,self.ctx)
        self.assertEqual(self.act("status",mode="today")["todayCount"],1)

    def test_stock_sync_transition(self):
        self.rows[0]["last_sync_at"]-=21700
        now=time.time()
        p.check_inventory(self.get,self.state,time.monotonic()+2)
        self.assertFalse(follow.verified(self.show))
        self.assertAlmostEqual(self.state["stock_due"],now+360,delta=2)
        self.rows[0].update(last_sync_at=now,indexing=True)
        p.check_inventory(self.get,self.state,time.monotonic()+2)
        self.assertFalse(follow.verified(self.show))
        self.rows[0]["indexing"]=False
        p.check_inventory(self.get,self.state,time.monotonic()+2)
        self.assertTrue(follow.verified(self.show))
        self.assertEqual(self.state["stock_due"],now+21600)

    def test_stock_air_window(self):
        self.stock()
        x=self.show
        x.update(total=12,inventory=[1,2,3,4],stock_missing=[],stock_reason="",independent=True,bgm="42")
        rows=[dict(sort=i,subject_id=42,type=0,airdate="2020-01-01" if i<5 else "2099-01-01") for i in range(1,13)]
        with patch.object(p,"request",return_value=json.dumps(dict(data=rows,total=len(rows))).encode()) as req:
            for _ in range(2):p.update_schedule(x,{"_proxy":""},time.monotonic()+6)
            self.assertEqual(req.call_count,1)
        self.assertEqual(x["next_air"],["2099-01-01",5])
        self.assertEqual(p.tracking_state(x),"已追平")
        self.assertFalse(series.progress(x,set())["stopped"])
        self.assertEqual(p.stock_plan(x,dict(fill_gaps=True,upgrade=True),set(),set()),set())
        x.update(upgrade_checked=time.time())
        self.assertEqual(p.stock_plan(x,dict(fill_gaps=True,upgrade=True), {2},set()),set())
        x["upgrade_checked"]-=86401
        self.assertEqual(p.stock_plan(x,dict(fill_gaps=True,upgrade=True), {2},set()),{2})
        x.update(saved_quality={"2":2160})
        self.assertEqual(p.stock_plan(x,dict(fill_gaps=True,upgrade=True), {2},set()),set())
        x["next_air"][0]="2020-01-01"
        self.assertIsNone(p.stock_plan(x,dict(fill_gaps=True,upgrade=True),set(),set()))
        x.pop("next_air")
        x["inventory"]=list(range(1,13))
        self.assertEqual(p.tracking_state(x),"已收齐")
        x.update(stock_missing=[3],inventory=[n for n in x["inventory"] if n!=3])
        self.assertEqual(p.tracking_state(x),"待补集")
        self.assertIn(3,p.stock_plan(x,dict(fill_gaps=True,upgrade=True),set(),set()))
        x["synced"]-=21601
        self.assertIsNone(p.stock_plan(x,dict(fill_gaps=True,upgrade=True),set(),set()))

    def test_stock_calendar_uncertain(self):
        x=dict(bgm="42",latest=0,season=1)
        with patch.object(p,"request",return_value=b'{"data":[],"total":5}'):
            p.update_schedule(x,{"_proxy":""},time.monotonic()+6)
        self.assertIsNone(p.stock_plan(x,{},set(),set()))
        x["next_air"]=["2099-01-01",1]
        self.assertEqual(p.tracking_state(x),"未开播")
        self.assertEqual(p.stock_plan(x,{},set(),set()),set())
        x.update(total=3,latest=3,inventory=[1,2,3],next_air=["2099-01-01",4])
        self.assertFalse(series.progress(x,set())["stopped"])

    def test_stock_plan_exclusions(self):
        self.stock()
        self.show.update(stock_reason="",stock_missing=[2,4,5],stock_start=5,total=6)
        self.assertEqual(p.stock_plan(self.show,dict(fill_gaps=True),set(),set()),{2,6})
        self.assertEqual(p.stock_plan(self.show,{},set(),{2,6}),set())
        self.assertEqual(p.stock_plan(self.show,dict(auto_fill=True),set(),{6}),{2,4,5})
        self.assertEqual(p.stock_plan(self.show,dict(fill_gaps=False,upgrade=True),{1},set()),{1,6})
        self.show.update(stock_ok=False)
        self.assertIsNone(p.stock_plan(self.show,{},set(),set()))

    def test_auto_stock_when_idle(self):
        def get(path):
            if "/gaps?" in path:return dict(present=[1,3],missing=[2],season=1)
            return self.get(path)
        params=dict(self.ctx["params"],interval="3",inventory=True,auto_fill=False,fill_gaps=False)
        fid=p.uid(self.feed)
        self.state.update(last_interval=3,last_tick=int((time.time()+28800)//10800),checks={fid:dict(episodes={"s":[1,2,3]})})
        with patch.object(p,"media_get",return_value=get):
            for fill in (False,True):
                params["auto_fill"]=fill
                p.save_state(self.state,self.ctx)
                result=p.run_cycle(params,self.ctx)
                saved=p.load_state(self.ctx)
                self.assertEqual(result["accepted"],0)
                self.assertEqual(follow.missing(saved["series"]["s"]),{2})
                self.assertEqual(saved.get("feed_queue",[]),[fid] if fill else [])
                self.assertEqual(saved["stock_due"],self.rows[0]["last_sync_at"]+21600)

    def test_recommended_defaults(self):
        d=p.defaults()
        self.assertTrue(d["active"] and d["rss_enabled"] and d["inventory"])
        self.assertFalse(d["auto_fill"] or d["feeds"])
        self.assertFalse(d["fill_gaps"] or d["upgrade"])
        self.assertEqual((d["interval"],d["video_codec"]),("6","H265"))
        self.assertFalse(p.combined(dict(self.ctx["params"],rss_enabled=False),self.state))
        self.assertTrue(p.combined(self.ctx["params"],self.state))

    def test_default_holes_protection(self):
        def get(path):
            if "/gaps?" in path:return dict(present=[3,5,7],missing=[1,2,4,6,8])
            return self.get(path)
        follow.inventory(get,[self.show],time.monotonic()+5)
        self.assertEqual(p.internal_gaps(self.show,dict(p.defaults(),fill_gaps=True)),{4,6})
        self.show["ignored"]=[4]
        self.assertEqual(p.internal_gaps(self.show,dict(p.defaults(),fill_gaps=True)),{6})
        self.show["stock_block"]=True
        self.assertFalse(p.auto_fill(self.show,p.defaults()))
        self.show.update(stock_block=False,inventory_time=0)
        self.assertFalse(p.auto_fill(self.show,p.defaults()))

    def test_paused_rules(self):
        self.state["sources"]={k:dict(url="https://example.org/"+k,enabled=False) for k in ("a","b")}
        p.save_state(self.state,self.ctx)
        response=p.handle_page_action("rules",dict(ids=["a","b"],quality="720",advanced={"video_codec":"H265"},brief=True),self.ctx)
        self.assertEqual(response["changedRules"],["a","b"])
        saved=p.load_state(self.ctx)
        self.assertEqual(saved["rules"]["a"]["video_codec"],"H265")
        self.assertEqual(saved["rules"]["b"]["quality"],"720")
        self.assertFalse(saved["sources"]["a"]["enabled"])

    def test_fields(self):
        m=p.manifest()
        def names(nodes):
            for c in nodes:
                if c["type"]=="field":yield c["name"]
                yield from names(c.get("children",[]))
        self.assertEqual(sorted(names(m["ui"]["components"])),sorted(x["name"] for x in m["inputs"]))
        self.assertEqual(len(set(m["sidebar"]["actions"])),len(m["sidebar"]["actions"]))
        self.assertEqual(m["id"],"mikan-rss")
        self.assertTrue(len(json.dumps(p.handle_page_action("status",{},self.ctx)))<900000)

if __name__=="__main__":unittest.main()
