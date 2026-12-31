from pathlib import Path
from unittest.mock import patch
import unittest,sys,tempfile,json,time
sys.path.insert(0,sys.argv.pop(1))
import plugin as p,staging as s


class Disk:
    user_id=123
    def __init__(self):
        self.items={"1":["0","115闪推",False]}
        self.downloads=[]
        self.moves=0

    def fs_files(self,params,**kwargs):
        cid=str(params["cid"])
        rows=[{("fid" if f else "cid"):key,"n":n} for key,(pid,n,f) in self.items.items() if pid==cid]
        path=[]
        while cid!="0":
            path.insert(0,{"cid":cid,"name":self.items[cid][1]})
            cid=self.items[cid][0]
        return dict(data=rows,count=len(rows),path=path,state=True)

    def fs_mkdir(self,name,pid,**kw):
        cid=str(len(self.items)+1)
        self.items[cid]=[str(pid),name,False]
        return dict(cid=cid,state=True)

    def clouddownload_task_add_url(self,payload,**kw):
        self.downloads.append(payload)
        return dict(state=True)

    def clouddownload_task_list(self,page,**kw):
        return dict(state=True,tasks=[dict(info_hash=d["url"][-40:],status=2) for d in self.downloads])

    def fs_rename(self,pairs,**kw):
        for k,n in pairs:self.items[k][1]=n
        return dict(state=True)

    def fs_move(self,keys,dest,**kw):
        self.moves+=1
        for k in keys:self.items[k][0]=dest
        return dict(state=True)


class New(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.feed="https://mikanani.me/RSS/MyBangumi?token=example"
        self.ctx=dict(data_dir=d.name,params=dict(feeds=self.feed,token="sample",metadata=False,inventory=False))
        self.disk=Disk()
        self.opts=s.setup(self.disk,"auto","1")

    def test_contract_bad_episode(self):
        self.seed()
        del self.disk.items["101"]
        for name in ("EP02","[02]","星海 [01.5]","星海 S01E01E02","星海 S01E01.5","星海_NCOP1","星海 S02_E01"):
            self.disk.items["100"][1]=name+".mkv"
            s.poll(self.disk,self.ctx,time.monotonic()+10,force=True)
            self.assertEqual(self.disk.moves,0,name)
        self.disk.items["100"][1]="星海_S01E01v2_2160p_HEVC.mkv"
        s.poll(self.disk,self.ctx,time.monotonic()+10,force=True)
        self.assertEqual(self.disk.items["100"],["1","星海 - S01E01 2160p.HEVC.v2.mkv",True])

    def test_contract_partial_rename(self):
        self.seed()
        def partial(pairs,**kw):
            self.disk.items["100"][1]=dict(pairs)["100"]
            raise TimeoutError()
        with patch.object(self.disk,"fs_rename",partial):self.poll()
        self.assertEqual(self.disk.moves,0)
        with patch.object(self.disk,"fs_rename",wraps=self.disk.fs_rename) as rename:
            s.poll(self.disk,self.ctx,time.monotonic()+10,force=True)
            self.assertEqual(rename.call_args.args[0],[("101","星海 - S01E01 1080p.chs.ass")])
        self.assertEqual(self.disk.moves,1)

    def test_contract_manual_change(self):
        self.seed()
        with patch.object(self.disk,"fs_rename",side_effect=TimeoutError()):self.poll()
        self.disk.items["100"][1]="手动修改.mkv"
        s.poll(self.disk,self.ctx,time.monotonic()+10,force=True)
        self.assertEqual(self.disk.items["100"][1],"手动修改.mkv")
        self.assertEqual(self.disk.moves,0)

    def test_contract_mapping_changed(self):
        self.seed()
        with patch.object(self.disk,"fs_move",return_value=dict(state=False)):self.poll()
        verify=p.preflight({},dict(series={"":dict(season=1,offset=2)}))
        s.poll(self.disk,self.ctx,time.monotonic()+10,verify,force=True)
        self.assertEqual(self.disk.moves,0)
        self.assertIn("映射",self.poll()[2])

    def test_contract_download_conflict(self):
        self.seed()
        row=dict(info_hash=self.disk.downloads[0]["url"][-40:],status=2)
        with patch.object(self.disk,"clouddownload_task_list",return_value=dict(state=True,tasks=[dict(row,status=-1),row])):
            self.poll()
        self.assertEqual(self.disk.moves,0)
        self.assertEqual(self.poll()[1],"已移交")

    def test_naming(self):
        title="[Sakurato] FX Senshi Kurumi-chan [12][HEVC-10bit 1080P AAC][CHS&CHT]"
        self.assertEqual(s.stem("FX战士久留美",1,12,title),"FX战士久留美 - S01E12 1080p.HEVC.10bit.AAC.CHS.CHT.Sakurato")

    def test_overlap(self):
        self.assertRaises(ValueError,s.setup,self.disk,"1","1")
        self.assertRaises(ValueError,s.setup,self.disk,"auto","1")
        self.assertEqual(s.default_target(self.disk,dict(path="/115闪推"))["id"],"1")
        self.assertEqual(s.browse(self.disk,"0")["folders"][0][1],"115闪推")

    def seed(self,ep=1):
        h=f"{ep:040x}"
        s.submit(self.disk,self.ctx,self.opts,h,"magnet:?xt=urn:btih:"+h,h,"星海",1,ep,"星海 S01E%02d 1080p"%ep)
        folder=self.disk.downloads[-1]["wp_path_id"]
        self.disk.items["100"]=[folder,"原名.mkv",True]
        self.disk.items["101"]=[folder,"原名.chs.ass",True]
        return folder

    def poll(self):
        s.poll(self.disk,self.ctx,time.monotonic()+10)
        return s.overview(self.ctx)["rows"][0]

    def test_move_and_reuse(self):
        folder=self.seed()
        self.assertEqual(self.poll()[1],"已移交")
        self.assertEqual(self.disk.items["101"],["1","星海 - S01E01 1080p.chs.ass",True])
        self.assertEqual(self.disk.items["100"],["1","星海 - S01E01 1080p.mkv",True])
        self.assertIn(folder,self.disk.items)
        self.poll()
        self.assertEqual(self.disk.moves,1)
        new=self.seed(2)
        self.assertEqual(self.disk.items[new][0],self.disk.items[folder][0])
        self.assertNotEqual(new,folder)

    def test_previous_two_level_stage(self):
        folder=self.seed()
        self.disk.items["999"]=[self.disk.items[folder][0],"星海",False]
        self.disk.items[folder][0]="999"
        with p.closing(s.database(self.ctx)) as db:
            task=__import__("json").loads(db.execute("SELECT body FROM handoff").fetchone()[0])
            task.update(parent="999")
            for k in ("display","target_season","target_ep","release"):task.pop(k,None)
            s.put(db,task,"下载中")
        self.assertEqual(self.poll()[1],"已移交")

    def test_conflict(self):
        self.seed()
        self.disk.items["200"]=["1","星海 - S01E01 1080p.mkv",True]
        self.assertTrue(self.poll()[2])
        self.assertEqual(self.disk.moves,0)
        self.assertEqual(self.disk.items["100"][1],"原名.mkv")

    def test_multi(self):
        folder=self.seed()
        self.disk.items["200"]=[folder,"原名2.mp4",True]
        self.assertTrue(self.poll()[2])
        self.assertEqual(self.disk.moves,0)

    def test_uncertain_move(self):
        self.seed()
        with patch.object(self.disk,"fs_move",side_effect=TimeoutError()):
            self.assertEqual(self.poll()[1],"移交待核对")
        self.assertEqual(self.poll()[1],"移交待核对")
        self.assertEqual(self.disk.moves,0)

    def test_account_change(self):
        self.seed()
        self.disk.user_id=321
        self.assertTrue(self.poll()[2])
        self.assertEqual(self.disk.moves,0)

    def test_heartbeat(self):
        cfg=dict(feeds="https://example.org/a",inventory=False)
        with patch.object(p,"full_run",return_value=dict(accepted=3)) as run:
            with patch.object(p.time,"time",return_value=100):
                self.assertEqual(p.run(cfg,self.ctx)["accepted"],3)
                self.assertEqual(p.run(cfg,self.ctx)["accepted"],0)
            with patch.object(p.time,"time",return_value=21700):
                self.assertEqual(p.run(cfg,self.ctx)["accepted"],3)
            self.assertEqual(run.call_count,2)

    def test_submit_and_reopen(self):
        ctx=self.ctx
        p.save_state(dict(sources={},history=[],checks={},stage=self.opts),ctx)
        doc=b'<rss><channel><item><title>[Group] Kurumi S01E12 1080P</title><link>magnet:?xt=urn:btih:1111111111111111111111111111111111111111</link></item></channel></rss>'
        params=dict(ctx["params"],target="115",active=True,backfill=True,feeds="https://example.com/news")
        def route(url,*args,**kw):
            if url==params["feeds"]:return doc
            if url.endswith("preview"):return dict(items=[dict(share_url=kw["body"]["items"][0]["link"])])
            if url.endswith("offline"):self.fail("direct submission")
            return {}
        with patch.object(p,"request",route),patch.object(p,"cloud",return_value=self.disk):
            self.assertEqual(p.full_run(params,ctx)["accepted"],1)
            self.assertEqual(p.full_run(params,ctx)["accepted"],0)
            self.assertEqual(len(self.disk.downloads),1)
            self.disk.items["123"]=[self.disk.downloads[0]["wp_path_id"],"Kurumi [12].mkv",True]
            self.assertEqual(self.poll()[1],"已移交")
            self.assertEqual(self.disk.items["123"][0],"1")
            self.assertRegex(s.browse(self.disk,"2")["folders"][0][1],r"^Kurumi S01E12-[0-9a-f]{12}$")

    def test_large_batch(self):
        doc=("<rss><channel>"+"".join(f"<item><title>Star S01E{i:02}</title><link>magnet:?xt=urn:btih:{i:040x}</link></item>" for i in range(1,109))+"</channel></rss>").encode()
        params=dict(self.ctx["params"],target="115",active=True,auto_fill=True,feeds="https://example.com/rss")
        sent=[]
        def route(url,*args,**kw):
            if url==params["feeds"]:return doc
            if url.endswith("preview"):return dict(items=[dict(share_url=kw["body"]["items"][0]["link"])])
            if url.endswith("offline"):sent.append(kw["body"]["link"])
            return {}
        with patch.object(p,"request",route),patch.object(p.guard,"now",return_value=1800000000) as clock:
            first=p.full_run(params,self.ctx)
            self.assertEqual((first["accepted"],first["queued"],first["waitSeconds"]),(1,107,5))
            # 模拟后续网盘操作各自耗时 5 秒，确认余下队列完整且不重复。
            import itertools
            clock.side_effect=itertools.count(1800000005,5)
            self.assertEqual(p.full_run(params,self.ctx)["accepted"],107)
            self.assertEqual(p.full_run(params,self.ctx)["accepted"],0)
            self.assertEqual(len(set(sent)),108)

    def test_migrate_without_login(self):
        fid=p.uid(self.feed)
        old={"sources":{},"checks":{},"history":[],"series":{"x":dict(name="星海",latest=2,season=1,bangumi="123",owned=[1])},
             "account":dict(fid=fid,error="timeout",entries={"123":{"sid":"x"}})}
        p.save_state(old,self.ctx)
        with patch.object(p,"request",side_effect=AssertionError("unexpected network")):
            for i in range(2):
                view=p.handle_page_action("status",{},self.ctx)
                self.assertEqual(view["wall"][0]["feeds"],[fid])
                self.assertEqual(view["wall"][0]["owned"],[1])
                self.assertNotIn("account",view)
                self.assertEqual(view["cards"][0]["pending"],1)
        self.assertNotIn("account",p.load_state(self.ctx))

    def test_optional_credentials(self):
        self.assertIn("account_off",p.manifest()["sidebar"]["actions"])
        self.assertEqual(p.manifest()["author"],"一颗糖")
        self.assertEqual(p.interval({}),6)
        self.assertEqual(p.interval(dict(interval="12")),12)
        self.assertEqual(p.interval(dict(interval="0")),6)

if __name__=="__main__":unittest.main()

