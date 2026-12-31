import ast
import inspect
import json
import os
import tempfile
import threading
import unittest
from http.server import HTTPServer, BaseHTTPRequestHandler
from pathlib import Path
from unittest.mock import patch
import sys
sys.path.insert(0,sys.argv.pop(1))
import plugin as m


class Mock(BaseHTTPRequestHandler):
    def log_message(self,*args): pass
    def reply(self, data, status=200):
        self.send_response(status)
        self.send_header("Content-Type","application/json")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path in ("/api/proxy_settings","/api/env","/api/media/inventory/servers"):
            self.reply(b'{"success":true,"data":{}}')
            return
        if self.path.startswith("/api/media/search?"):
            assert self.headers.get("Authorization")=="Bearer fake"
            self.reply(b'{"success":true,"data":{"items":[]}}')
            return
        if self.path == "/api/media/providers":
            if self.headers.get("Authorization") != "Bearer fake":
                self.reply(b"{}",401)
            else:
                self.reply(b'{"success":true,"data":{"secret":"must-hide","transfer":{"targets":{"123":{"configured":true,"path":"/Video"}}}}}')
            return
        assert not self.headers.get("Authorization")
        self.reply(self.server.feed, 502 if self.path == "/fail" else 200)

    def do_POST(self):
        assert self.headers["Authorization"] == "Bearer fake"
        p=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        route=self.path.split("/")[-1]
        if route=="preview":
            i=p["items"][0]
            data={"items":[{"share_url":i.get("link", i.get("url")), "provider":"115","supported_targets":["115","123","guangya"]}]}
        else:
            assert route in ("offline","transfer")
            self.server.calls.append((route,p))
            if self.server.fail:
                self.reply(b'{"code":"session_persistence_failed"}',503)
                return
            data={}
        self.reply(json.dumps(dict(success=True,data=data)).encode())


class Test(unittest.TestCase):
    def setUp(self):
        # 原有批处理用例模拟请求已间隔足够时间。保护专项用例另设可控时钟。
        import itertools
        self.enterContext(patch.object(m.guard,"now",side_effect=itertools.count(1800000000,6)))
        srv=self.srv=HTTPServer(("127.0.0.1",0),Mock)
        srv.calls=[]
        srv.fail=False
        threading.Thread(target=srv.serve_forever,args=(.01,),daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        self.d=tempfile.TemporaryDirectory()
        self.addCleanup(self.d.cleanup)
        self.base="http://127.0.0.1:"+str(srv.server_port)
        env=patch.dict(os.environ,TGTO_OPENAPI_BASE_URL=self.base,TGTO_OPENAPI_TOKEN="fake")
        env.start()
        self.addCleanup(env.stop)
        self.feed(1,2)

    def feed(self,*ids):
        items="".join(f'<item><title>Anime {i} 1080p</title><enclosure url="https://mikanani.me/Download/20261230/{i:040x}.torrent"/></item>' for i in ids)
        self.srv.feed=f"<rss><channel>{items}</channel></rss>".encode()

    def go(self,**kw):
        p=dict(feeds=self.base,active=True,target="115")
        p.update(kw)
        r=m.full_run(p,{"data_dir":self.d.name})
        self.assertLess(len(json.dumps(r,allow_nan=False)),900000)
        return r

    def test_contract_responses(self):
        rule=dict(order=["resolution"],rules={"resolution":dict(enabled=True,priorities=["2160p"])})
        rec=dict(source="115网盘",file_id="10",id=2,status_category="completed",target_path="/video",episode_num=1)
        responses={
            "/api/env":dict(sections={"a":[dict(key="ENV_115_ORGANIZE_WASH_STRATEGY_JSON",value=json.dumps(rule))]}),
            "/api/proxy_settings":dict(success=True,web_proxy="example",bot_token="must-hide"),
            "/api/organize-history":dict(success=True,source_data=dict(records=[rec])),
            "/api/transfer-history":dict(success=True,source_data=dict(records=[
                dict(transfer_result="星海 已处理",transfer_status="成功",target_url="must-hide")]))}
        def respond(handler):
            self.path=handler.path
            handler.reply(json.dumps(responses[handler.path.split("?")[0]]).encode())
        self.enterContext(patch.object(Mock,"do_GET",respond))
        get=m.media_get({})
        self.assertEqual(m.follow.strategies(get),{"115":rule})
        self.assertEqual(get("/api/proxy_settings"),dict(web_proxy="example"))
        task=dict(names={"10":"x.mkv"},ep=1)
        self.assertEqual(m.reconcile.pick_history(get,dict(task,ep=2),"10"),"conflict")
        self.assertEqual(m.reconcile.pick_history(get,task,"10"),"success")
        rec["file_id"]="11"
        self.assertIsNone(m.reconcile.pick_history(get,dict(names=task["names"]),"10"))
        responses["/api/organize-history"]["source_data"]["error"]="temporary"
        self.assertRaises(ValueError,m.reconcile.pick_history,get,dict(names=task["names"]),"10")
        ctx=dict(data_dir=self.d.name,params={})
        with m.closing(m.sqlite3.connect(Path(self.d.name)/"mikan.sqlite3")) as db,db:
            db.execute("CREATE TABLE jobs(id,title,status,ticket)")
            db.execute("INSERT INTO jobs VALUES('example:share','星海','hold','0123456789ab')")
            db.execute("CREATE TABLE job_targets(id,provider)")
            db.execute("INSERT INTO job_targets VALUES('example:share','123')")
        result=m.page_action("history_check",dict(ticket="0123456789ab"),ctx)
        self.assertIn("成功",result["text"])
        self.assertNotIn("must-hide",str(result))
        self.assertIn("source=123",self.path)

    def test_contract_receipts(self):
        call=m.api_config({})
        for reply in (None,dict(submitted_count=0),dict(provider="123"),dict(submitted_count=2)):
            with patch.object(m,"request",return_value=reply):
                self.assertRaises(RuntimeError,call,"transfer",dict(provider="115"))
        link="magnet:?xt=urn:btih:"+"e"*40
        for rows in ([dict(share_url=link+"0")],[{},{}],[None]):
            self.assertRaises(RuntimeError,m.prepare,lambda *_:dict(items=rows),"星海","磁力",link,"115",[])

    def test_contract_search_magnet(self):
        row=dict(source="plugin:test:rss",title="星海 S01E01",link_type="magnet",share_url="magnet:?xt=urn:btih:"+"e"*40,
                 episode=dict(season_num=1,episode_num=1,end_episode_num=None),episode_end=None)
        def find(**kw):return m.search_magnet(dict(row,**kw),[row["source"]],1,1)
        self.assertTrue(find())
        for bad in (dict(unlock_points=1),dict(resolve_id="x"),dict(episode=dict(episode_num=2)),
                    dict(episode=dict(end_episode_num=3)),dict(episode=dict(is_complete=True)),dict(episode=dict(season_num=2))):
            self.assertIsNone(find(**bad))

    def test_contract_wash(self):
        for field,options,a,b in (("release_version",["newer","older"],"V3","V2"),
                                   ("source_type",["web_dl","bluray"],"WEB-DL","BluRay"),
                                   ("dynamic_range",["hdr10_plus","hdr10"],"HDR10+","HDR10")):
            rule=dict(_strategy=dict(order=[field],rules={field:dict(enabled=True,priorities=options)}))
            self.assertGreater(m.follow.evaluate(a,rule)[0],m.follow.evaluate(b,rule)[0])

    def test_manifest(self):
        t=ast.parse(Path(m.__file__).read_text(encoding="utf8"))
        manifest=m.manifest()
        self.assertEqual(manifest["version"],"0.1.21")
        self.assertEqual(manifest["heartbeat"]["cron"],"* * * * *")
        for source in manifest.get("media_sources", []):
            if source.get("search", True):
                self.assertEqual(str(inspect.signature(m.search_resources)), "(query, params, context)")
                self.assertFalse(inspect.iscoroutinefunction(m.search_resources))
            else:
                self.assertTrue(source.get("message_patterns") or source.get("auth"),
                                "关闭检索的站点需声明消息或授权能力")
        self.assertEqual(manifest["entry"],"plugin.py")
        self.assertEqual(len([n for n in t.body if isinstance(n,ast.FunctionDef) and n.name=="run"]),1)
        self.assertLess(len(json.dumps(manifest)),65536)
        self.assertEqual(str(inspect.signature(m.run)),"(params, context)")
        self.assertFalse(inspect.iscoroutinefunction(m.run))
        fields=manifest["inputs"]
        self.assertEqual(len({f["name"] for f in fields}),len(fields))
        for f in fields:
            if f["type"]=="select":
                self.assertIn(f["default"],[x["value"] for x in f["options"]])
            if f["type"]=="switch":
                self.assertIs(type(f["default"]),bool)
        self.assertEqual(m.feed_url("https://mikanani.me/Home/Bangumi/3953"),"https://mikanani.me/RSS/Bangumi?bangumiId=3953")

    def test_local_search(self):
        self.go(active=False, show_magnets=True)
        params = dict(feeds=self.base, show_magnets=True)
        ctx = dict(data_dir=self.d.name)
        q = dict(title="Anime", source_id="rss")
        with patch.object(m, "request", side_effect=AssertionError("unexpected request")):
            self.assertEqual(m.search_resources(q, {}, ctx)["items"], [])
            result = m.search_resources(q, params, ctx)["items"]
            self.assertEqual(len(result), 2)
            self.assertEqual(result[0]["link"], "magnet:?xt=urn:btih:" + f"{1:040x}")
            self.assertEqual(m.search_resources(dict(title="unknown"), params, ctx)["items"], [])
        self.assertEqual(self.srv.calls, [])

    def test_personal(self):
        url="https://mikanani.me/RSS/MyBangumi?token=private-example"
        original=m.request
        def route(address,*args,**kwargs):
            if address==url:
                return self.srv.feed
            if address.startswith("https://mikanani.me/"):raise RuntimeError("offline")
            return original(address,*args,**kwargs)
        with patch.object(m,"request",route):
            self.feed()
            self.assertEqual(self.go(feeds=url)["accepted"],0)
            self.feed(1,2,3)
            self.assertEqual(self.go(feeds=url,limit=1)["queued"],0)
            self.srv.feed=b"<html/>"
            with self.assertRaises(RuntimeError): self.go(feeds=url)
            self.assertEqual(len(self.srv.calls),3)
            self.feed(1,3)
            self.assertEqual(self.go(feeds=url)["accepted"],0)
            self.assertEqual(self.go(feeds=url)["accepted"],0)
            self.feed(1,3,4)
            self.assertEqual(self.go(feeds=url)["accepted"],1)
            self.assertEqual([c[1]["link"][-1] for c in self.srv.calls],list("1234"))
            ctx=dict(data_dir=self.d.name,params=dict(feeds=url))
            panel=m.handle_page_action("status",{},ctx)
            self.assertNotIn("private-example",json.dumps(panel))
            self.assertEqual(panel["cards"][0]["name"],"蜜柑 · 我的订阅")

    def test_proxy_route(self):
        url="https://mikanani.me/RSS/MyBangumi?token=private-example"
        with patch.object(m, "getproxies_environment",return_value={"https":"http://proxy:8888"}), patch.object(m,"build_opener") as op:
            op.return_value.open.side_effect=TimeoutError(url)
            with self.assertRaisesRegex(RuntimeError,"容器代理设置") as err: m.request(url)
            self.assertNotIn("private-example",str(err.exception))
            with self.assertRaisesRegex(RuntimeError,"本体接口"): m.request(self.base,token="fake")
            self.assertEqual(op.call_args.args[0].proxies,{})
        with self.assertRaises(ValueError): m.feed_url("https://mikanani.me/Home/MyBangumi")
        with self.assertRaises(ValueError): m.feed_url("https://mikanani.me/RSS/MyBangumi?token=")

    def test_connection_checks(self):
        self.assertEqual(m.manifest()["name"],"番剧追更")
        self.assertEqual(m.manifest()["sidebar"]["label"],"番剧追更")
        url=self.base+"/news?token=must-hide"
        with patch.object(m,"source_probe",side_effect=AssertionError("诊断不扫描订阅")):
            r=self.go(diagnose=True,backfill=True,feeds=url+"\n"+self.base+"/fail")
        self.assertEqual(list(r["checks"]),["TgtoDrive"])
        self.assertEqual(r["checks"]["TgtoDrive"]["status"],"通过")
        self.assertNotIn("must-hide",json.dumps(r))
        self.assertFalse(list(Path(self.d.name).iterdir()))
        ctx=dict(data_dir=self.d.name,params=dict(feeds=url))
        result=m.handle_page_action("probe",dict(id=m.uid(url)),ctx)
        self.assertIn("2 条内容",result["detail"])
        self.feed()
        self.assertIn("0 条内容",m.handle_page_action("probe",dict(url=url),ctx)["detail"])
        self.srv.feed=b"<html/>"
        self.assertEqual(m.probe({},url)["status"],"失败")
        self.assertEqual(self.srv.calls,[])

    def test_api_diagnostics(self):
        with patch.dict(os.environ,TGTO_OPENAPI_TOKEN="wrong"):
            self.assertIn("401",self.go(diagnose=True)["checks"]["TgtoDrive"]["detail"])
        with patch.dict(os.environ,TGTO_OPENAPI_TOKEN=""):
            self.assertEqual(self.go(diagnose=True)["checks"]["TgtoDrive"]["status"],"未配置")
        self.go()
        self.feed(1,2,3)
        p=Path(self.d.name)
        before={f.name:f.read_bytes() for f in p.iterdir()}
        self.go(diagnose=True,backfill=True)
        self.assertEqual(before,{f.name:f.read_bytes() for f in p.iterdir()})
        self.assertEqual(self.srv.calls,[])
        self.assertEqual(self.go()["accepted"],1)

    def test_new_user_openapi(self):
        manifest=m.manifest()
        self.assertEqual(manifest["inputs"][0]["type"], "password")
        self.assertEqual(manifest["ui"]["components"][0]["children"][0]["children"][1]["name"],"token")
        with patch.dict(os.environ,TGTO_OPENAPI_TOKEN="",TGTO_OPENAPI_BASE_URL=""):
            params=dict(token="  Bearer fake  ",api_port=str(self.srv.server_port))
            self.assertEqual(m.credentials({"token":"fake"}),("http://127.0.0.1:12366","fake"))
            self.assertEqual(self.go(**params,diagnose=True)["checks"]["TgtoDrive"]["status"],"通过")
            result=self.go(**params,backfill=True)
            self.assertEqual(result["accepted"],2)
            ctx=dict(params=params,data_dir=self.d.name)
            panel=m.handle_page_action("status",{},ctx)
            self.assertTrue(panel["connected"])
            self.assertEqual(m.handle_page_action("probe",dict(api=True),ctx)["status"],"通过")
            self.assertNotIn("fake",json.dumps([result,panel]))
            for f in Path(self.d.name).iterdir():
                self.assertNotIn(b"Bearer fake",f.read_bytes())

    def test_settings_token_isolation(self):
        self.assertEqual(m.credentials({"token":"","api_port":"9000"}),(self.base,"fake"))
        self.assertEqual(m.credentials({"token":"new"}),("http://127.0.0.1:12366","new"))
        for config in (dict(token="https://example.org/rss?token=secret"),dict(token="secret",api_port="65536"),
                       dict(token="secret\r\nX-Header: invalid"),dict(token="secret",api_port="external.example")):
            with patch.object(m,"request",side_effect=AssertionError("unexpected network")):
                r=m.probe(config)
                self.assertEqual(r["status"],"失败")
                self.assertNotIn("secret",json.dumps(r))
        self.assertEqual(m.probe({"token":"wrong","api_port":str(self.srv.server_port)})["status"],"失败")
        self.assertEqual(self.srv.calls,[])

    def test_baseline(self):
        self.assertEqual(self.go(active=False)["matched"],2)
        self.assertFalse((Path(self.d.name)/"mikan.sqlite3").exists())
        self.assertEqual(self.go()["baseline"],2)
        self.feed(1,2,3)
        self.assertEqual(self.go()["accepted"],1)
        self.assertEqual(self.go()["accepted"],0)
        self.assertEqual(self.go(backfill=True)["accepted"],2)
        self.assertEqual(self.go(backfill=True)["accepted"],0)

    def test_queue(self):
        self.assertEqual(self.go(backfill=True,limit=1,feeds=self.base+"\n"+self.base+"/2")["queued"],0)
        self.feed()
        self.assertEqual(self.go(backfill=True,limit=1,feeds=self.base+"\n"+self.base+"/2")["accepted"],0)

    def test_filter(self):
        self.assertEqual(self.go(include="anime+1080P\nfoo",exclude="2",backfill=True)["accepted"],1)

    def test_error(self):
        self.assertEqual(self.go(feeds="",active=False)["accepted"],0)
        for kw in [dict(feeds=""),dict(feeds="file:///test"),dict(feeds="https://mikanani.me/")]:
            with self.assertRaises(ValueError): self.go(**kw)
        with self.assertRaisesRegex(RuntimeError,"502"):self.go(feeds=self.base+"/fail")
        self.srv.feed=b"<!DOCTYPE rss><rss/>"
        with self.assertRaises(RuntimeError):self.go()
        self.srv.feed=b"<html/>"
        with self.assertRaises(RuntimeError):self.go()

    def test_unknown(self):
        self.feed(5)
        self.srv.fail=True
        with self.assertRaisesRegex(RuntimeError,"503") as err:self.go(backfill=True)
        ticket=str(err.exception)[-12:]
        self.srv.fail=False
        self.assertEqual(self.go()["accepted"],0)
        self.assertEqual(self.go(retry=ticket)["accepted"],1)
        self.assertEqual(self.go(retry=ticket)["accepted"],0)

    def test_atom(self):
        h="3d69093e9ed8c39cc254312866a3f71b8fa05a80"
        link="magnet:?xt=urn:btih:"+h+"&tr=http%3a%2f%2ft.nyaatracker.com%2fannounce&tr=http%3a%2f%2ftracker.kamigami.org%3a2710%2fannounce&tr=http%3a%2f%2fshare.camoe.cn%3a8080%2fannounce&tr=http%3a%2f%2fopentracker.acgnx.se%2fannounce&tr=http%3a%2f%2fanidex.moe%3a6969%2fannounce&tr=http%3a%2f%2ft.acg.rip%3a6699%2fannounce&tr=https%3a%2f%2ftr.bangumi.moe%3a9696%2fannounce&tr=udp%3a%2f%2ftr.bangumi.moe%3a6969%2fannounce&tr=http%3a%2f%2fopen.acgtracker.com%3a1096%2fannounce&tr=udp%3a%2f%2ftracker.opentrackr.org%3a1337%2fannounce"
        self.srv.feed=f'''<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Anime</title><link href="https://mikanani.me/Home/Episode/{h}"/><content><![CDATA[{link}]]></content></entry></feed>'''.encode()
        self.assertEqual(self.go(target="123",backfill=True)["accepted"],1)
        self.assertEqual(self.srv.calls[0],("offline",dict(provider="123",source="plugin:mikan-rss:rss",link=link)))

    def test_mix(self):
        self.srv.feed=b"<rss><channel><item><description>https://115.com/s/example ed2k://|file|test|10|0123456789abcdef0123456789abcdef|/</description></item></channel></rss>"
        self.assertEqual(self.go(shares=["115"],backfill=True,target="guangya")["accepted"],2)
        self.assertEqual(self.srv.calls[0][0],"transfer")
        self.assertEqual(self.srv.calls[1][1]["provider"],"guangya")
        self.assertEqual(self.go(shares=["115"],backfill=True,target="123")["accepted"],0)

    def test_panel(self):
        ctx=dict(data_dir=self.d.name,params={})
        def act(a,**kw):return m.handle_page_action(a,kw,ctx)
        url=self.base+"/feed?secret=hidden"
        self.srv.feed=b'<feed xmlns="http://www.w3.org/2005/Atom"><title>News</title><entry><title>Story</title><id>one</id></entry></feed>'
        x=act("preview",url=url)
        self.assertEqual(x["name"],"News")
        self.assertFalse(act("status")["cards"])
        k=x["key"]
        act("add",url=url,key=k,name=x["name"])
        self.assertEqual(m.full_run({},ctx)["scanned"],1)
        self.srv.feed=self.srv.feed.replace(b"one",b"two")
        m.full_run({},ctx)
        r=act("status")
        self.assertNotIn("secret",json.dumps(r))
        self.assertEqual(r["cards"][0]["new"],1)
        act("toggle",id=k,enabled=False)
        self.assertEqual(m.full_run({},ctx)["accepted"],0)
        act("toggle",id=k,enabled=True)
        self.assertEqual(m.full_run({},ctx)["scanned"],1)
        self.assertFalse(act("remove",id=k)["cards"])
        self.assertEqual(self.srv.calls,[])

    def episodic(self,*titles):
        data="".join(f'<item><title>{t}</title><link>https://mikanani.me/Home/Episode/{i:040x}</link></item>' for i,t in enumerate(titles,1))
        self.srv.feed=f"<rss><channel>{data}</channel></rss>".encode()
        self.ctx=dict(params=dict(feeds=self.base,target="115",active=True),data_dir=self.d.name)
        self.key=m.uid(self.base)

    def act(self,action,**payload):
        return m.handle_page_action(action,payload,self.ctx)

    def independent(self,*titles):
        self.episodic(*titles)
        self.ctx["params"].update(feeds="",inventory=False,metadata=False)
        with patch.object(m,"public_mikan",return_value=b'<rss><channel><item><link>https://mikanani.me/Home/Episode/'+b'1'*40+b'</link></item></channel></rss>'):
            self.act("sites",op="add",url="mikanani.me")
        raw=json.dumps(dict(items=[dict(id=42,title="星海",dayOfWeek="星期三",seasons=[dict(year=2025,season="春")])])).encode()
        with patch.object(m,"public_mikan",return_value=raw) as request:
            self.assertEqual(self.act("browse",quarter="2025春")["items"][0]["mid"],"42")
            self.assertIn("year=2025",request.call_args.args[0])
            self.assertEqual(self.act("browse",quarter="2025秋")["items"],[])
        self.key=self.act("follow_show",mid="42")["id"]
        self.sid=m.uid("mikan:42")
        return patch.object(m,"public_mikan",side_effect=lambda *args:self.srv.feed)

    def test_bgm_calendar_poster(self):
        self.episodic()
        self.ctx["params"].update(feeds="",inventory=False)
        url="http://lain.bgm.tv/pic/cover/c/1c/b4/390200_Z9jPp.jpg"
        item=dict(id=390200,name="测试",images=dict(common=url))
        data=json.dumps([dict(weekday=dict(id=1),items=[item])])
        with m.closing(m.catalog(self.ctx)) as db,db:
            m.animehub.cache(db,"list2:"+m.uid("|"),lambda:[dict(mid="b390200",bgm="390200",poster="")])
        with patch.object(m,"request",return_value=data) as get:
            for _ in range(2):
                row=self.act("browse",provider="bgm")["items"][0]
                self.assertEqual(row["poster"],url.replace("http:","https:"))
                self.assertEqual(row["weekday"],"星期一")
            self.assertEqual(sum(call.args[0]==m.animehub.API+"/calendar" for call in get.call_args_list),1)
        for bad in (url.replace(".tv/",".tv.evil.example/"),url.replace("cover","other"),None):
            self.assertFalse(m.animehub.cover(bad))

    def test_bgm_resize(self):
        url="https://lain.bgm.tv/r/400/pic/cover/l/aa/bb/1234_name.jpg"
        for size in ("400","800","200"):
            image=url.replace("400",size)
            self.assertEqual(m.animehub.card(dict(id=1234,name="测试",images={"common":image}))["poster"],image)
        bad=url.replace("lain.bgm.tv","example.org")
        self.assertFalse(m.animehub.cover(bad))
        self.assertEqual(m.animehub.card(dict(id=1234,name="测试",images=dict(common=bad,medium=url)))["poster"],url)

    def test_hub_mapping(self):
        self.episodic()
        self.ctx["params"].update(feeds="",inventory=False,_proxy="")
        card=dict(id=98,type=2,name_cn="星海",name="Star",date="2025-04-06",
                  rating=dict(score=8.5),images=dict(common="https://lain.bgm.tv/pic/cover/c/ab/cd/98.jpg"))
        month=[dict(type="tv",title="Star",titleTranslate={"zh-Hans":["星海"]},begin="2025-04-05T19:00:00Z",
                    sites=[dict(site="bangumi",id="98"),dict(site="mikan",id="42")])]
        def get(url,*args,**kw):
            self.assertFalse(kw.get("token"))
            self.assertNotIn("tmdb",url)
            if "calendar" in url:return json.dumps([dict(weekday=dict(id=7),items=[card])])
            if "search" in url:return json.dumps(dict(data=[card]))
            if url.endswith(".json"):return json.dumps(month)
            if url.endswith("/subjects"):return json.dumps([dict(card,relation="续集")])
            return json.dumps(dict(card,total_episodes=12))
        with patch.object(m,"request",side_effect=get):
            self.assertEqual(self.act("browse",provider="bgm")["items"][0]["weekday"],"星期日")
            self.assertEqual(self.act("browse",provider="bgm",query="星海")["items"][0]["mid"],"b98")
            self.assertEqual(self.act("show_info",mid="b98")["related"][0]["relation"],"续集")
            result=self.act("follow_show",mid="b98")
            self.assertEqual(result["id"],m.uid(m.direct_url("42")))
            self.assertTrue(self.act("follow_show",mid="b98")["existing"])
            show=self.act("status")["wall"][0]
            self.assertEqual(show["bgm"],"98")
            self.assertEqual(show["bangumi"],"42")
            self.assertTrue(show["poster"].startswith("https://lain.bgm.tv/"))
        with patch.object(m,"request",side_effect=RuntimeError("offline")):
            self.assertEqual(self.act("show_info",mid="b98")["score"],"8.5")
            self.assertEqual(self.act("browse",provider="bgm")["items"][0]["status"],"已追番")

    def test_hub_without_mikan(self):
        self.episodic("[A] 星海 - 01 1080P","[B] 星海 S02E03","[C] 其他 - 03")
        self.ctx["params"].update(feeds="",inventory=False,_proxy="")
        def get(url,*args,**kw):
            if "api.bgm.tv" in url:return json.dumps(dict(data=[dict(id=9,name="星海")]))
            self.assertIn("example.org",url)
            return self.srv.feed
        with patch.object(m,"request",side_effect=get):
            self.assertEqual(self.act("sites",op="list")["items"],[])
            self.act("sites",op="add",url="https://example.org/rss.xml?keyword=abc")
            self.act("browse",query="星海",provider="bgm")
            key=self.act("follow_show",mid="b9")["id"]
            self.assertEqual(self.act("scan",id=key)["wall"][0]["resources"],1)
            self.assertEqual(self.act("probe",id=key)["status"],"通过")
            self.assertEqual(self.act("workspace",op="list_export")["shows"][0]["mid"],"b9")
            self.assertFalse(self.srv.calls)

    def test_hub_fallback(self):
        self.independent("[A] 星海 - 01 1080P")
        self.ctx["params"]["_proxy"]=""
        with patch.object(m,"request",return_value=self.srv.feed),patch.object(m,"public_mikan",side_effect=RuntimeError("down")):
            self.act("sites",op="add",url="example.org/topics/rss/rss.xml?keyword=abc")
            s=self.act("scan",id=self.key)
            self.assertEqual(s["cards"][0]["failedSites"],["mikanani.me"])
            self.assertEqual(s["wall"][0]["resources"],1)
            self.assertEqual(self.act("sites",op="search",query="星海")["failed"],["mikanani.me"])
            self.act("sites",op="toggle",host="example.org")
            self.assertEqual(self.act("probe",id=self.key)["status"],"失败")

    def test_hub_patterns(self):
        for path in m.animehub.PATTERNS:
            host,paths=m.animehub.site_input("https://example.org"+path.replace("{keyword}","test"))
            self.assertEqual(paths,[path])
        for url in ["https://user:secret@a.org","127.0.0.1","localhost","api.tmdb.org","https://example.org:1234"]:
            with self.assertRaises(ValueError):m.animehub.site_input(url)
        self.assertEqual(m.animehub.site_input("mikanani.me/Home/Bangumi/42")[0],"mikanani.me")
        raw=b'<rss xmlns:nyaa="urn:nyaa"><channel><item><nyaa:infoHash>'+b'f'*40+b'</nyaa:infoHash></item></channel></rss>'
        self.assertEqual(len(next(m.entries(raw))[1]),1)

    def test_hub_rules(self):
        self.independent()
        self.act("sites",op="preset",value="quality")
        self.assertEqual(m.effective({},self.ctx)["quality"],"2160")
        prefs=dict(pattern="特典|RAW",ladder="720,2160",video_codec="H265",mode="wait",hours="6")
        self.act("season",id=self.sid,quality="1080",advanced=prefs,rss="https://example.org/rss?key=secret")
        row=self.act("status")["wall"][0]
        self.assertNotIn("secret",json.dumps(row))
        self.assertTrue(row["hasRss"])
        rule=m.preference(m.defaults(),row)
        self.assertIsNone(m.follow.evaluate("星海 RAW",rule)[0])
        self.assertGreater(m.follow.evaluate("星海 720P",rule)[0],m.follow.evaluate("星海 4K",rule)[0])
        for bad in [dict(pattern="(a+)+"),dict(pattern="["),dict(ladder="720,720"),dict(hours="0")]:
            with self.assertRaises(ValueError):self.act("season",id=self.sid,advanced=bad)
        self.assertEqual(self.act("status")["wall"][0]["advanced"],prefs)

    def test_hub_new_site_baseline_and_new_release(self):
        with self.independent("[A] 星海 - 01 1080P"):
            self.assertEqual(self.go(feeds="",inventory=False)["accepted"],0)
        self.episodic("[A] 星海 - 01 1080P","[B] 星海 - 02 1080P")
        real=m.request
        def route(url,*args,**kwargs):
            if url.startswith("https://example.org/"):return self.srv.feed
            return real(url,*args,**kwargs)
        with patch.object(m,"request",side_effect=route),patch.object(m,"public_mikan",side_effect=RuntimeError("offline")):
            self.act("sites",op="add",url="example.org/rss.xml?keyword=foo")
            self.assertEqual(self.go(feeds="",inventory=False)["accepted"],0)
            self.episodic("[A] 星海 - 01 1080P","[B] 星海 - 02 1080P","[B] 星海 - 03 1080P")
            self.assertEqual(self.go(feeds="",inventory=False)["accepted"],1)
            self.assertTrue(self.srv.calls[0][1]["link"].endswith("3"))
            self.assertEqual(self.go(feeds="",inventory=False)["accepted"],0)

    def test_hub_dedupe_and_probe(self):
        self.independent("[A] 星海 - 01 1080P")
        self.ctx["params"].update(_proxy="")
        hits=[]
        def request(url,*args,**kwargs):
            hits.append(url)
            return self.srv.feed if "Frieren" in url or "keyword=" in url and not "%E8%8A%99" in url else b"<rss><channel/></rss>"
        with patch.object(m,"request",side_effect=request),patch.object(m,"public_mikan",return_value=self.srv.feed):
            self.act("sites",op="add",url="example.org/rss.xml?keyword=foo")
            self.assertEqual(len(hits),3)
            self.assertEqual(self.act("sites",op="search",query="星海")["count"],1)
            self.assertEqual(self.act("scan",id=self.key)["cards"][0]["count"],1)
            self.assertEqual(self.act("sites",op="test",host="example.org")["items"][1]["count"],1)
            self.assertEqual(len(self.act("sites",op="remove",host="example.org")["items"]),1)

    def test_hub_preview_survives_partial_outage(self):
        self.independent("[A] 星海 - 01 1080P")
        real=m.request
        online=True
        def route(url,*args,**kw):
            if url.startswith("https://example.org/"):
                if not online:raise RuntimeError("offline")
                return self.srv.feed
            return real(url,*args,**kw)
        with patch.object(m,"request",side_effect=route),patch.object(m,"public_mikan",return_value=b"<rss><channel/></rss>"):
            self.act("sites",op="add",url="example.org/rss.xml?keyword=x")
            self.assertEqual(self.act("scan",id=self.key)["cards"][0]["count"],1)
            online=False
            self.assertEqual(self.go(feeds="",inventory=False)["accepted"],0)
            online=True
            self.assertEqual(self.go(feeds="",inventory=False)["accepted"],0)
            self.assertFalse(self.srv.calls)
            self.episodic("[A] 星海 - 01 1080P","[A] 星海 - 02 1080P")
            self.assertEqual(self.go(feeds="",inventory=False)["accepted"],1)
            self.assertTrue(self.srv.calls[0][1]["link"].endswith("2"))

    def delete_confirm(self,**args):
        plan=self.act("delete_shows",**args)
        return self.act("delete_shows",**args,confirmed=True,token=plan["token"])

    def test_delete_orphan_after_clearing_manual(self):
        self.episodic("[A] 星海 - 01 1080P")
        self.ctx["params"].update(inventory=False,metadata=False)
        row=self.act("scan",id=self.key)["wall"][0]
        self.ctx["params"]["feeds"]=""
        s=self.act("status")
        self.assertEqual((s["siteCount"],s["orphanCount"],s["counts"]["live"]),(0,1,0))
        self.assertTrue(s["wall"][0]["stopped"])
        self.assertFalse(self.act("calendar")["weekly"])
        self.assertFalse(self.delete_confirm(kind="orphans")["wall"])
        self.assertFalse(m.load_state(self.ctx)["series"])
        with m.closing(m.catalog(self.ctx)) as db:
            self.assertFalse(db.execute("SELECT 1 FROM resources WHERE sid=?",(row["id"],)).fetchone())

    def test_delete_archived_cross_page(self):
        self.episodic()
        book={str(i):dict(name="番"+str(i),season=1,latest=3,archived=True) for i in range(53)}
        book["other"]=dict(name="保留",season=1,latest=1)
        m.save_state(dict(series=book,sources={},checks={},history=[],picks={"2":{"1":"hash"}},today={"2":[1]}),self.ctx)
        view=self.act("status",mode="archived")
        self.assertEqual(len(view["wall"]),24)
        self.assertEqual(len(view["wallIds"]),53)
        result=self.delete_confirm(ids=view["wallIds"],mode="archived")
        self.assertEqual((result["deleted"],result["mode"]),(53,"all"))
        self.assertEqual([x["id"] for x in result["wall"]],["other"])
        s=m.load_state(self.ctx)
        self.assertEqual(list(s["series"]),["other"])
        self.assertEqual((s["today"],s["picks"]),({},{}))

    def test_delete_direct_and_alias_preserves_history(self):
        with self.independent("[A] 星海 - 01 1080P"):
            self.assertEqual(self.go(feeds="",inventory=False,backfill=True)["accepted"],1)
            self.assertGreater(len(m.load_state(self.ctx)["series"]),1)
            plan=self.act("delete_shows",ids=[self.sid])
            self.assertEqual(len(plan["remove"]),1)
            with self.assertRaises(ValueError):self.act("delete_shows",ids=[self.sid],confirmed=True,token="wrong")
            r=self.delete_confirm(ids=[self.sid])
            self.assertFalse(r["cards"])
            self.assertFalse(m.load_state(self.ctx)["series"])
            self.assertTrue(self.act("task_list")["rows"])
            with m.closing(m.catalog(self.ctx)) as db:
                self.assertEqual(db.execute("SELECT count(*) FROM resources").fetchone()[0],0)
                self.assertFalse(db.execute("SELECT 1 FROM discovery WHERE mid='42'").fetchone())
            self.assertEqual(len(self.srv.calls),1)

    def test_delete_rss_does_not_recreate(self):
        self.episodic("[A] 星海 - 01 1080P","[B] 银河 - 02")
        self.ctx["params"].update(inventory=False,metadata=False)
        wall=self.act("scan",id=self.key)["wall"]
        sid=next(x["id"] for x in wall if x["name"]=="星海")
        self.delete_confirm(ids=[sid])
        self.episodic("[A] 星海 - 02 1080P","[B] 银河 - 03")
        self.assertEqual([x["name"] for x in self.act("scan",id=self.key)["wall"]],["银河"])
        self.assertNotIn(sid,m.load_state(self.ctx)["series"])

    def test_delete_shared_paused_protection(self):
        self.episodic("[A] 星海 - 01 1080P","[B] 银河 - 02")
        self.ctx["params"].update(inventory=False,metadata=False)
        wall=self.act("scan",id=self.key)["wall"]
        sid=next(x["id"] for x in wall if x["name"]=="星海")
        other=self.base+"/second"
        s=m.load_state(self.ctx)
        s["sources"]={self.key:dict(url=self.base,enabled=True),m.uid(other):dict(url=other,enabled=False)}
        s["checks"][m.uid(other)]=dict(episodes={sid:[1]})
        self.ctx["params"]["feeds"]=""
        m.save_state(s,self.ctx)
        plan=self.act("delete_shows",kind="source",feed=self.key)
        self.assertEqual(len(plan["keep"]),1)
        r=self.delete_confirm(kind="source",feed=self.key)
        self.assertEqual(r["deleted"],1)
        self.assertEqual(r["wall"][0]["id"],sid)
        self.assertEqual(r["orphanCount"],0)
        self.assertTrue(r["wall"][0]["stopped"])

    def test_sites_explicit_only(self):
        self.independent()
        s=m.load_state(self.ctx)
        self.assertEqual(self.act("status")["siteCount"],1)
        s["sites"]["mikanani.me"].pop("checked")
        m.save_state(s,self.ctx)
        with patch.object(m,"request",side_effect=AssertionError("unexpected request")):
            self.assertEqual(self.act("sites",op="list")["items"],[])
            view=self.act("status")
            self.assertTrue(view["cards"][0]["waitingSite"])
            self.assertEqual(view["counts"]["live"],0)
            self.assertEqual(view["orphanCount"],0)
            self.assertFalse(m.combined(self.ctx["params"],s))
        self.assertNotIn('"action": "save"',json.dumps(m.manifest()))

    def test_hub_batch(self):
        self.independent()
        cards=dict(items=[dict(id=i,title="番剧"+str(i)) for i in range(43,48)])
        with patch.object(m,"public_mikan",return_value=json.dumps(cards).encode()):
            self.act("browse")
            for row in cards["items"]:self.act("follow_show",mid=row["id"])
        with patch.object(m,"public_mikan",return_value=self.srv.feed) as calls:
            for i in range(1,7):
                m.run(self.ctx["params"],self.ctx)
                self.assertEqual(calls.call_count,i)
                self.assertEqual(len(m.load_state(self.ctx)["feed_queue"]),6-i)
            m.run(self.ctx["params"],self.ctx)
            self.assertEqual(calls.call_count,6)

    def test_independent_lifecycle(self):
        with self.independent("[A] 星海 - 01 1080P","[B] Star Sky - 02 720P"):
            self.assertTrue(self.act("follow_show",mid=42)["existing"])
            with self.assertRaises(ValueError):self.act("follow_show",mid="42&evil")
            row=self.act("scan",id=self.key)["wall"]
            self.assertEqual([(x["latest"],x["resources"]) for x in row],[(2,2)])
            self.assertEqual(len(self.act("versions",id=self.sid)["groups"]),2)
            self.assertFalse(self.srv.calls)
            self.srv.feed=b"<rss><channel/></rss>"
            self.assertEqual(self.act("scan",id=self.key)["wall"][0]["feeds"],[self.key])
            self.assertEqual(self.act("status")["totalShows"],1)

    def test_independent_backup(self):
        self.independent()
        raw=json.dumps(self.act("workspace",op="list_export"))
        self.assertNotIn("https:",raw)
        self.act("remove",id=self.key)
        result=self.act("workspace",op="list_restore",data=raw)
        self.assertEqual(result["restored"],1)
        self.assertFalse(result["cards"][0]["enabled"])
        self.assertEqual(self.act("workspace",op="list_restore",data=raw)["restored"],0)
        with self.assertRaises(ValueError):self.act("workspace",op="list_restore",data=raw.replace('"42"','"0"'))

    def test_independent_long_range(self):
        with self.independent("[A] 星海 - 26 1080P","[B] 星海 - 27 720P"):
            self.assertTrue(self.act("scan",id=self.key)["wall"][0]["rangeHold"])
            self.assertEqual(self.go(feeds="",inventory=False,auto_fill=True)["accepted"],0)
            self.act("season",id=self.sid,first_ep="27",last_ep="27",range_ok=True,locked_group="B",fallback="720")
            self.assertEqual(self.go(feeds="",inventory=False,auto_fill=True)["accepted"],1)
            self.assertEqual(self.go(feeds="",inventory=False,auto_fill=True)["accepted"],0)

    def test_independent_number(self):
        with self.independent("[A] 星海 S01E02 (14) 1080P"):
            row=self.act("scan",id=self.key)["wall"][0]
            self.assertEqual(row["resources"],0)
            key=row["ambiguous"][0]["key"]
            with self.assertRaises(ValueError):self.act("episode_number",id=self.sid,key=key,ep=99)
            self.act("episode_number",id=self.sid,key=key,ep=14)
            self.assertEqual(self.act("scan",id=self.key)["wall"][0]["latest"],14)

    def test_inventory_before_search(self):
        with self.independent(*["星海 - %02d 1080P"%i for i in range(1,9)]) as site:
            self.ctx["params"].update(inventory=True,target="115")
            state=m.load_state(self.ctx)
            state["series"][self.sid]["total"]=8
            m.save_state(state,self.ctx)
            now=m.time.time()
            seen=[]
            token=[1]
            def get(path):
                if path.endswith("/servers"):return [{"id":5,"name":"示例库","last_sync_at":now}]
                if "/works?" in path:return dict(items=[dict(key="tv:42",tmdb_id=42,title="星海")],inventory_token=token)
                if "/gaps?" in path:
                    seen.append("库存")
                    return dict(present=[1,3,5],missing=[2,4,6,7,8]) if token==[1] else dict(present=list(range(1,9)),missing=[])
                return {}
            def fetch(*args):
                seen.append("资源站")
                return self.srv.feed
            site.side_effect=fetch
            with patch.object(m,"media_get",return_value=get):
                self.assertEqual(self.go(feeds="",inventory=True,fill_gaps=True)["accepted"],2)
                self.assertEqual(seen[:2],["库存","资源站"])
                self.assertEqual({v["link"][-1] for _,v in self.srv.calls},{"2","4"})
                seen.clear()
                self.assertEqual(self.go(feeds="",inventory=True,fill_gaps=True)["accepted"],0)
                self.assertEqual(seen,[])
                self.assertEqual(self.go(feeds="",inventory=True,auto_fill=True)["accepted"],3)
                token=[2]
                seen.clear()
                self.go(feeds="",inventory=True,upgrade=False)
                self.assertEqual(seen,["库存"])
                view=self.act("status")
                self.assertEqual(view["stockDue"],now+21600)
                self.assertEqual(view["stockServer"],"示例库")
                self.assertEqual(self.act("submit_scan",id=self.key,confirmed=True,season=self.sid,episodes=[2],stockOnly=True)["accepted"],0)
                self.assertEqual(seen,["库存"])

    def test_round_dispatch(self):
        self.episodic(*["星海 - %02d 1080P"%i for i in range(1,5)])
        cfg=dict(self.ctx["params"],inventory=False,metadata=False,interval="6")
        now=m.time.time()
        with patch.object(m.time,"time",return_value=now) as clock:
            self.assertEqual(m.run(cfg,self.ctx)["accepted"],0)
            cfg["auto_fill"]=True
            clock.return_value+=60
            self.assertEqual(m.run(cfg,self.ctx)["accepted"],0)
            clock.return_value=now+21600
            for i in range(6):
                m.run(cfg,self.ctx)
                clock.return_value+=60
            self.assertEqual(len(self.srv.calls),2)
            tasks=self.act("task_list")["rows"]
            self.assertEqual(sum(row.get("origin")=="自动补番" for row in tasks),2)
            self.assertEqual(self.act("task_list",origin="自动补番")["count"],2)
            self.assertEqual(self.act("task_list",origin="手动补番")["count"],0)
            self.assertEqual(self.act("task_list",wait="600")["count"],0)
            cfg["auto_fill"]=False
            clock.return_value=now+43200
            self.episodic(*["星海 - %02d 1080P"%i for i in (1,2,3,4,2,5)])
            m.run(cfg,self.ctx)
            self.assertEqual(len(self.srv.calls),3)
            self.assertTrue(self.srv.calls[-1][1]["link"].endswith("6"))

    def test_manual_center_dispatch(self):
        with self.independent(*["星海 - %02d 1080P"%i for i in range(1,6)]):
            cfg=self.ctx["params"]
            cfg.update(inventory=True,target="115",active=False,metadata=False)
            def get(path):
                if path.endswith("/servers"):return [{"id":5,"name":"示例库","last_sync_at":m.time.time()}]
                if "/works?" in path:return dict(items=[dict(key="tv:42",tmdb_id=42,title="星海")],inventory_token=[1])
                if "/gaps?" in path:return dict(present=[1,3,5],missing=[2,4])
                return {}
            with patch.object(m,"media_get",return_value=get):
                self.act("scan",id=self.key)
                result=self.act("workspace",op="refills")
                self.assertEqual(result["items"][0]["gaps"],[2,4])
                self.act("workspace",op="plan_refill",items={self.sid:[4]},confirmed=True)
                self.assertEqual(m.run(cfg,self.ctx)["accepted"],1)
                self.assertEqual(len(self.srv.calls),1)
                self.assertTrue(self.srv.calls[0][1]["link"].endswith("4"))
                self.assertEqual(self.act("task_list")["rows"][0]["origin"],"手动补番")
                self.assertFalse(m.load_state(self.ctx)["manualQueue"])

    def test_inventory_caught_up(self):
        with self.independent("星海 - 01 1080P","星海 - 02 1080P","星海 - 03 1080P") as site:
            self.ctx["params"].update(inventory=True,upgrade=False)
            state=m.load_state(self.ctx)
            x=state["series"][self.sid]
            x.update(total=12,next_air=["2099-01-01",3],latest=2)
            m.save_state(state,self.ctx)
            now=m.time.time()
            def get(path):
                if path.endswith("/servers"):return [dict(id=5,name="示例库",last_sync_at=now)]
                if "/works?" in path:return dict(items=[dict(key="tv:42",tmdb_id=42,title="星海")],inventory_token=[1])
                if "/gaps?" in path:return dict(present=[1,2],missing=[])
                return {}
            with patch.object(m,"media_get",return_value=get):
                stock=self.act("verify_stock",reuse=True)
                self.assertEqual(stock["wall"][0]["tracking"],"已追平")
                self.assertEqual(stock["cards"][0]["skip"],"已追平")
                self.assertEqual(self.act("scan",id=self.key,brief=True,prechecked=True)["skipped"],["已追平"])
                self.assertEqual(self.act("submit_scan",id=self.key,confirmed=True,prechecked=True)["accepted"],0)
                site.assert_not_called()
                self.act("scan",id=self.key,prechecked=True,forceSearch=True)
                self.assertEqual(site.call_count,1)
                self.assertFalse(self.srv.calls)
                state=m.load_state(self.ctx)
                state["series"][self.sid]["next_air"]=["2020-01-01",3]
                m.save_state(state,self.ctx)
                self.assertNotIn("skip",self.act("status")["cards"][0])
                self.act("scan",id=self.key,prechecked=True)
                self.assertEqual(site.call_count,2)

    def test_independent_scheduler(self):
        with self.independent("[A] 星海 - 01 1080P") as calls:
            m.run(self.ctx["params"],self.ctx)
            m.run(self.ctx["params"],self.ctx)
            self.assertEqual(calls.call_count,1)
        now=1735689600
        self.assertEqual(m.cadence(dict(air="2025-01-01T08:00:00",weekday="星期三"),1,now),1800)
        self.assertEqual(m.cadence(dict(air="2025-02-01T08:00:00"),1,now),21600)
        self.assertEqual(m.cadence(dict(ended=True,latest=1,total=1,owned=[1]),1,now),43200)

    def test_independent_alerts(self):
        with self.independent("[A] 星海 - 01 1080P"):
            self.act("scan",id=self.key)
        self.ctx["params"]["inventory"]=True
        state=m.load_state(self.ctx)
        x=state["series"][self.sid]
        now=m.time.time()
        x.update(stock_ok=True,inventory_time=now,synced=now,stock_key=m.follow.identity(x),
                 stock_missing=[1],inventory=[],missing_since={"1":now})
        m.save_state(state,self.ctx)
        self.assertEqual(self.act("status")["alerts"],[])
        x["missing_since"]["1"]=now-86401
        m.save_state(state,self.ctx)
        alerts=self.act("status")["alerts"]
        self.assertEqual([a["ep"] for a in alerts],[1])
        self.act("workspace",op="ack_alerts",keys=[alerts[0]["key"]])
        self.assertEqual(self.act("status")["alerts"],[])

    def test_independent_extra_sites(self):
        self.episodic("[A] 星海 - 01 1080P","[B] 星海 - 02 1080P","[C] 星海 S02E03","[D] 其他 - 04")
        items=list(m.entries(self.srv.feed,True))[:1]
        params=dict(extra_sites="https://example.org/rss.xml?keyword={keyword}",_proxy="")
        with patch.object(m,"request",return_value=self.srv.feed) as remote:
            m.extra_candidates(params,dict(name="星海",season=1),items,{},{},self.fail,m.time.monotonic()+3)
        self.assertEqual(len(items),2)
        self.assertNotIn("星海",remote.call_args.args[0])

    def test_manual_search_filter_and_brief(self):
        with self.independent("[A] 星海 - 01 1080P","[B] 星海 - 02 720P") as site:
            self.ctx["params"].update(backfill=True)
            result=self.act("scan",id=self.key,prechecked=True,brief=True)
            self.assertEqual(result["cards"][0]["pending"],0)
            self.assertNotIn("wall",result)
            self.assertEqual(self.act("status")["cards"][0]["preview"]["count"],2)
            self.act("rules",id=self.key,exclude="720P")
            self.assertIsNone(self.act("status")["cards"][0]["preview"])
            result=self.act("submit_scan",id=self.key,confirmed=True,prechecked=True)
            self.assertEqual(result["accepted"],1)
            self.assertEqual(site.call_count,1)

    def test_manual_search_cache_unavailable(self):
        cfg=dict(active=True,_only="sample",_search_db=Path(self.d.name))
        raw,rows=m.search_entries(cfg,"rss",lambda:self.srv.feed,{},{})
        self.assertEqual(raw,self.srv.feed)
        self.assertEqual(len(rows),2)

    def test_manual_search_failure(self):
        cfg=dict(active=True,_only="sample",_search_db=Path(self.d.name)/"manual-search.sqlite3")
        def fetch():return self.srv.feed
        def read(url="rss",load=fetch):return m.search_entries(cfg,url,load,{},{})[0]
        self.assertEqual(read(),self.srv.feed)
        cfg["active"]=False
        with self.assertRaises(RuntimeError):read(load=lambda:b"invalid")
        cfg["active"]=True
        self.feed(3)
        self.assertEqual(read(),self.srv.feed)
        self.feed(4)
        self.assertEqual(read("new-site"),self.srv.feed)
        self.assertNotEqual(read(),self.srv.feed)

    def test_manual_search_reuse(self):
        with self.independent("[A] 星海 - 01 1080P","[B] 星海 - 01 720P") as site:
            self.ctx["params"].update(backfill=True)
            scan=lambda:self.act("scan",id=self.key,prechecked=True)
            submit=lambda:self.act("submit_scan",id=self.key,confirmed=True,prechecked=True)
            self.assertEqual(scan()["cards"][0]["preview"]["count"],1)
            self.assertEqual(site.call_count,1)
            self.assertFalse(self.srv.calls)
            self.assertEqual(submit()["accepted"],1)
            self.assertEqual(submit()["accepted"],0)
            self.assertEqual(site.call_count,1)
            scan()
            self.assertEqual(site.call_count,2)
            with m.closing(m.sqlite3.connect(Path(self.d.name)/"manual-search.sqlite3")) as db,db:
                db.execute("UPDATE responses SET at=at-901")
            submit()
            self.assertEqual(site.call_count,3)

    def test_independent_only_new_after_preview(self):
        with self.independent("[A] 星海 - 01 1080P"):
            self.act("scan",id=self.key)
            self.episodic("[A] 星海 - 01 1080P","[B] 星海 - 02 720P")
            self.assertEqual(self.go(feeds="",inventory=False)["accepted"],1)
            self.assertEqual(self.go(feeds="",inventory=False)["accepted"],0)

    def test_site_cooldown_and_manual_recovery(self):
        self.independent("星海 - 01 1080P")
        state=m.load_state(self.ctx)
        source=state["sources"][self.key]
        cfg=dict(self.ctx["params"],_batch_feed=self.key)
        def read(options):
            return m.read_independent(source,state["series"][self.sid],options,state,m.time.monotonic()+5,lambda *_:None,{},{})
        with patch.object(m,"public_mikan",side_effect=RuntimeError("offline")) as site:
            for _ in range(4):
                with self.assertRaises(RuntimeError):read(cfg)
            self.assertEqual(site.call_count,3)
        for delay in (300,600,1200,1800,3600,3600,3600):
            m.retry_source(source,100,6)
            self.assertEqual(source["retry_at"],100+delay)
        with patch.object(m,"public_mikan",return_value=self.srv.feed):
            self.assertTrue(read(self.ctx["params"]))
        self.assertNotIn("retry_at",source)
        self.assertNotIn("resume_at",state["sites"][m.animehub.MIKAN])

    def test_independent_error_recovery(self):
        self.independent()
        with patch.object(m,"public_mikan",side_effect=RuntimeError("offline")):
            with self.assertRaises(RuntimeError):m.run(self.ctx["params"],self.ctx)
            saved=m.load_state(self.ctx)
            self.assertIn("retry_at",saved["sources"][self.key])
            self.assertEqual(self.act("status")["wall"][0]["name"],"星海")
            self.assertFalse(self.srv.calls)
            m.run(self.ctx["params"],self.ctx)
        with patch.object(m,"public_mikan",return_value=self.srv.feed):
            self.assertFalse(self.act("scan",id=self.key)["cards"][0]["error"])

    def test_independent_detail_and_cache(self):
        self.independent()
        with patch.object(m,"public_mikan",return_value=b'{"id":42,"description":"test","totalEpisode":12}'):
            self.assertEqual(self.act("show_info",mid="42")["total"],"12")
            with self.assertRaises(ValueError):self.act("show_info",mid="43")
        with patch.object(m,"public_mikan",return_value=b'{"items":[{"id":42,"title":"ABC"}]}') as net:
            self.act("browse")
            self.assertEqual(self.act("browse")["items"][0]["status"],"已追番")
            self.assertEqual(net.call_count,1)

    def test_independent_order(self):
        rule=dict(quality="1080",subtitle="sc",fallback="720",locked_group="AA")
        def score(group,q,lang="简"):
            return m.follow.evaluate(f"[{group}] 星海 - 01 {q}P {lang}",rule)[0]
        self.assertIsNone(score("AAA",1080))
        self.assertGreater(score("AA",1080),score("AA",720))
        self.assertGreater(score("AA",720),score("AA",2160))
        self.assertGreater(score("AA",720),score("AA",1080,"繁"))

    def test_independent_search(self):
        self.episodic()
        html=b'<a href="/Home/Bangumi/7"><span data-src="https://example.org/art.jpg"></span><div class="an-text" title="A &amp; B"></div></a>'
        with patch.object(m,"public_mikan",return_value=html):
            x=self.act("browse",query="A")["items"][0]
            self.assertEqual((x["name"],x["poster"]),("A & B",""))
            with self.assertRaises(ValueError):self.act("browse",query="https://invalid.example")

    def test_priority(self):
        self.episodic("[A] 星海 S01E01 2160P","[B] 星海 S01E01 720P","[B] 星海 S01E01 1080P",
                      "[A] 星海 S02E01 1080P","[A] 星海 S01E02 1080P 排除")
        self.act("rules",id=self.key,groups="B,A",quality="1080",exclude="排除")
        r=self.act("scan",id=self.key)
        self.assertEqual(len(r["wall"]),2)
        self.assertEqual(self.srv.calls,[])
        self.assertEqual(self.go(backfill=True)["accepted"],2)
        self.assertEqual([c[1]["link"][-1] for c in self.srv.calls],list("34"))
        self.assertEqual(self.go(backfill=True)["accepted"],0)
        self.assertIn("同集",str(self.act("log",index=1))+str(self.act("log",index=0)))
        self.assertEqual(self.act("status")["wall"][0]["sent"],[1])

    def test_alias_and_pages(self):
        self.episodic("[A] 星海 - 02 [1080P]", "[B] Stars - 02 [720P]")
        r=self.act("scan",id=self.key)
        a,b=r["wall"]
        merged=self.act("alias",id=b["id"],dest=a["id"])
        self.assertEqual(merged["wallCount"],1)
        self.assertEqual(self.go(backfill=True)["accepted"],1)
        self.assertEqual(self.act("status")["wall"][0]["sent"],[2])
        self.assertEqual(self.act("alias",id=b["id"],dest="")["wallCount"],2)
        self.episodic(*[f"Show{i} S02E03" for i in range(30)])
        r=self.act("scan",id=self.key)
        self.assertEqual(len(r["wall"]),24)
        self.assertEqual(len(self.act("wall_page",page=1)["wall"]),8)

    def test_gap_repair(self):
        self.episodic("[A] 星海 - 01 [1080P]","[A] 星海 - 02 [1080P]","[A] 星海 - 03 [1080P]")
        self.ctx["params"]["inventory"]=False
        self.go()
        key=self.act("status")["wall"][0]["id"]
        x=self.act("season",id=key,owned="1,3",total="4",ended=True,auto=True)["wall"][0]
        self.assertEqual(x["gaps"],[2,4])
        self.assertEqual(x["available"],[2])
        self.act("repair",id=key)
        self.assertEqual(self.go()["accepted"],1)
        self.assertTrue(self.srv.calls[0][1]["link"].endswith("2"))
        x=self.act("season",id=key,owned="1-4",total=4,auto=True)["wall"][0]
        self.assertTrue(x["stopped"] and x["complete"])
        self.assertEqual(self.go(backfill=True)["accepted"],0)
        with self.assertRaises(ValueError):self.act("season",id=key,owned="10-2")

    def test_inventory_only(self):
        self.episodic("[组] 星海 第二季 - 03 [1080P]")
        def get(path):
            if path=="/api/proxy_settings":return {}
            if path.endswith("/servers"):return [dict(id="a",last_sync_at=__import__("time").time())]
            if "/works?" in path:return dict(items=[dict(key="tv:42",title="星海",tmdb_id=42)],inventory_token=["a"])
            if "/gaps?" in path:return dict(present=[1],missing=[],season=2)
            self.fail(path)
        with patch.object(m,"media_get",return_value=get):
            self.go(active=False)
            item=self.act("status")["wall"][0]
            self.assertEqual(item["season"],2)
            self.assertFalse(item["poster"])
            self.assertEqual(self.act("lookup",id=item["id"],name="星海")["items"][0]["tmdb"],"42")
            self.assertTrue(self.act("match",id=item["id"],tmdb="42")["wall"][0]["manual_match"])

    def test_provider_wizard(self):
        self.episodic()
        kw=dict(token="fake",port=str(self.srv.server_port),target="123")
        self.assertIn("/Video",str(self.act("providers",**kw)))
        r=self.act("connect",**kw)
        self.assertTrue(r["wizard"])
        self.assertNotIn("fake",str(r))
        self.assertEqual(r["target"],"123")
        before=(Path(self.d.name)/"connection.json").read_bytes()
        with self.assertRaises(RuntimeError): self.act("connect",**dict(kw,token="bad"))
        with self.assertRaises(ValueError): self.act("connect",**dict(kw,target="115"))
        self.assertEqual((Path(self.d.name)/"connection.json").read_bytes(),before)
        self.assertFalse(self.act("disconnect")["wizard"])

    def test_multi_drive_upgrade(self):
        self.episodic("[A] 星海 - 01","[B] 星海 - 01")
        path=Path(self.d.name)/"connection.json"
        path.write_text(json.dumps(dict(enabled=True,target="115",token="fake",port=str(self.srv.server_port))))
        data={"transfer":{"targets":{k:{"configured":True,"path":"/Video"} for k in ["115","123"]}}}
        with patch.object(m,"media_get",return_value=lambda path:data):
            self.assertEqual(self.act("status")["targets"],["115"])
            self.assertEqual(self.go(backfill=True)["accepted"],1)
            self.act("connect",targets=["115","123"])
            self.assertEqual(self.go(backfill=True)["accepted"],1)
            self.assertEqual(self.go(backfill=True)["accepted"],0)
            self.assertEqual([p["provider"] for _,p in self.srv.calls],["115","123"])
            self.episodic("[A] 星海 - 01","[B] 星海 - 01","[A] 星海 - 02","[B] 星海 - 02")
            self.assertEqual(self.go(limit=1)["queued"],0)
            self.assertEqual(self.go()["accepted"],0)
            self.assertEqual([p["provider"] for _,p in self.srv.calls],["115","123"]*2)
            self.act("rules",id=self.key,quality="auto",targets=["123"])
            self.episodic("星海 - 01","星海 - 01","星海 - 02","星海 - 02","星海 - 03")
            self.assertEqual(self.go()["accepted"],1)
            self.assertEqual(self.srv.calls[-1][1]["provider"],"123")
            data["transfer"]["targets"]["123"]["configured"]=False
            with self.assertRaises(ValueError):self.go()
            self.assertEqual(len(self.srv.calls),5)

    def test_share_magnet_overlap(self):
        self.srv.feed=b"<rss><channel><item><title>Show S01E02</title><description>https://115.com/s/example magnet:?xt=urn:btih:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa</description></item></channel></rss>"
        self.assertEqual(self.go(shares=["115"],backfill=True)["accepted"],1)
        self.assertEqual(self.go(shares=["115"],backfill=True,target="123")["accepted"],1)
        self.assertEqual([p["provider"] for _,p in self.srv.calls],["115","123"])
        self.assertEqual(self.go(shares=["115"],backfill=True,target="123")["accepted"],0)

    def test_auto_single(self):
        self.assertEqual(self.go(target="auto",backfill=True)["accepted"],2)
        self.assertTrue(all(p["provider"]=="123" for _,p in self.srv.calls))
        with patch.object(m,"drives",return_value=[dict(id="115",ready=True)]):
            with self.assertRaises(ValueError):self.go(target="auto")

    def test_mikan_poster(self):
        x={"mikan_hash":"a"*40,"name":"示例","season":1}
        with patch.object(m,"connected",return_value=False),patch.object(m,"request",return_value=b'<div class="bangumi-poster div-hover" style="background-image: url(/images/Bangumi/202604/ba7e6e5e.jpg?width=400)">'):
            m.fill_poster(x,{})
            self.assertEqual(x["poster"],"https://mikanani.me/images/Bangumi/202604/ba7e6e5e.jpg")

    def test_missing_posters(self):
        self.episodic(*[f"星海{i}(日配版) - 01" for i in range(6)])
        def get(path):
            if path in ("/api/proxy_settings","/api/media/inventory/servers"):return {}
            self.fail(path)
        with patch.object(m,"media_get",return_value=get):
            self.go(active=False)
            shows=self.act("status")["wall"]
            self.assertEqual(len(shows),6)
            self.assertFalse(any(x["poster"] for x in shows))
            self.assertFalse(self.srv.calls)

    def test_unknown_wall(self):
        self.episodic("[A] 星海 - 01","电影 合集","花絮")
        s=self.act("scan",id=self.key)
        self.assertEqual(s["unknownCount"],2)
        self.assertEqual(s["wallCount"],1)
        q=self.act("unknown")["items"]
        k=s["wall"][0]["id"]
        self.act("unknown",id=q[0]["id"],dest=k)
        self.act("unknown",id=q[1]["id"],dest="ignore")
        s=self.act("scan",id=self.key)
        self.assertEqual(s["unknownCount"],0)
        self.assertEqual(s["wall"][0]["attached"],["电影 合集"])
        self.assertEqual(self.act("wall_page",query="A")["wallCount"],1)
        self.assertEqual(self.act("wall_page",query="无")["wallCount"],0)

    def test_season_group(self):
        self.episodic("[A] 星海 - 01 2160p","[B] 星海 - 01 1080p")
        k=self.act("scan",id=self.key)["wall"][0]["id"]
        self.act("season",id=k,preferred="B",quality="1080")
        self.assertEqual(self.go(backfill=True)["accepted"],1)
        self.assertTrue(self.srv.calls[0][1]["link"].endswith("2"))

    def test_auto_fill_cap_and_cancel(self):
        self.episodic("星海 - 01","星海 - 02","星海 - 03","星海 - 04","星海 合集")
        self.assertEqual(self.go()["accepted"],0)
        self.assertEqual(self.go(auto_fill=True,inventory=False,fill_limit="2")["accepted"],4)
        self.assertEqual(self.go()["accepted"],0)
        self.assertEqual(self.go(auto_fill=True,inventory=False)["accepted"],0)
        self.assertEqual(self.go(auto_fill=True,inventory=False)["accepted"],0)
        self.assertEqual(len(self.srv.calls),4)

    def test_filter_auto(self):
        self.episodic("[A] 星海 - 01 [繁日][2160P]","[B] 星海 - 01 [简日][1080P]","预告 - 03","[B] 花海 - 02 [生肉]")
        self.assertEqual(self.go(auto_fill=True,inventory=False)["accepted"],1)
        self.assertTrue(self.srv.calls[0][1]["link"].endswith('2'))

    def test_preference_modes(self):
        self.episodic("[A] 星海 - 01 [繁日][2160P]")
        self.assertEqual(self.go(backfill=True,mode="strict")["accepted"],0)
        self.assertEqual(self.go(backfill=True,mode="wait")["accepted"],0)
        later=m.time.time()+26*3600
        with patch.object(m.time,"time",return_value=later):
            self.assertEqual(self.go(backfill=True,mode="wait")["accepted"],1)

    def test_group_upgrade(self):
        self.episodic("[B] 星海 S01E01 1080P","[A] 星海 S01E01 2160P")
        self.act("rules",id=self.key,groups="B,A",quality="1080")
        self.assertEqual(self.go(backfill=True)["accepted"],1)
        self.assertEqual(self.go(backfill=True)["accepted"],0)
        self.episodic("[B] 星海 S01E01 1080P","[A] 星海 S01E01 2160P","[B] 星海 S01E01 2160P")
        self.assertEqual(self.go(upgrade=True)["accepted"],1)
        self.assertEqual([c[1]["link"][-1] for c in self.srv.calls],["1","3"])

    def test_default_4k_upgrade(self):
        self.episodic("星海 - 01 [1080P] [简中]")
        self.assertEqual(self.go(backfill=True)["accepted"],1)
        self.episodic("星海 - 01 [1080P] [简中]","星海 - 01 [4K] [简中]")
        self.assertEqual(self.go()["accepted"],0)
        self.assertEqual(self.go(upgrade=True)["accepted"],1)
        self.assertTrue(self.srv.calls[-1][1]["link"].endswith("2"))
        self.episodic("星海 - 01 [1080P] [简中]","星海 - 01 [4K] [简中]","星海 - 01 [1080P] [简中] HEVC")
        self.assertEqual(self.go()["accepted"],0)

    def test_internal_vs_full(self):
        self.episodic(*["星海 - %02d 1080P"%i for i in range(1,9)])
        def get(path):
            if path.endswith("/servers"):return {"servers":[{"id":5,"last_sync_at":__import__("time").time()}]}
            if "/works?" in path:return {"items":[{"key":"tv:42","tmdb_id":42,"title":"星海"}],"inventory_token":["demo"]}
            if "/gaps?" in path:return dict(present=[1,3,5],missing=[2,4,6,7,8])
            return {}
        with patch.object(m,"media_get",return_value=get):
            self.act("scan",id=self.key)
            self.assertEqual(self.go(fill_gaps=False)["accepted"],0)
            self.assertEqual(self.go(fill_gaps=True)["accepted"],2)
            self.assertEqual({v["link"][-1] for _,v in self.srv.calls},{"2","4"})
            self.assertEqual(self.go()["accepted"],0)
            self.assertEqual(self.go(auto_fill=True)["accepted"],3)
            self.assertEqual(self.go(auto_fill=True)["accepted"],0)

    def test_upgrade_only_better(self):
        self.episodic("星海 - 01 [720P]")
        self.assertEqual(self.go(backfill=True)["accepted"],1)
        self.episodic("星海 - 01 [720P]","星海 - 01 [1080P]")
        self.assertEqual(self.go(upgrade=False)["accepted"],0)
        self.assertEqual(self.go(upgrade=True)["accepted"],1)
        self.episodic("星海 - 01 [720P]","星海 - 01 [1080P]","星海 - 01 [480P]")
        self.assertEqual(self.go(upgrade=True)["accepted"],0)

    def test_provider_strategy(self):
        self.episodic("星海 - 01 [1080P]","星海 - 01 [2160P]")
        data={"order":["resolution"],"rules":{"resolution":{"enabled":True,"priorities":["2160p","1080p"]}}}
        env=[dict(key="ENV_115_ORGANIZE_WASH_STRATEGY_JSON",value=json.dumps(data))]
        with patch.object(m,"media_get",return_value=lambda path:env if path=="/api/env" else {}):
            self.assertEqual(self.go(auto_fill=True,inventory=False,quality="ttd")["accepted"],1)
            self.assertTrue(self.srv.calls[0][1]["link"].endswith('2'))

    def test_page_quick_batch(self):
        with self.independent(*[f"[A] 星海 - {n:02} 1080P" for n in range(1,6)]) as site:
            self.ctx["params"].update(backfill=True)
            def submit():
                return self.act("submit_scan",id=self.key,confirmed=True,prechecked=True,quickBatch=True)
            self.act("control",op="start",ids=[self.key],send=True)
            first=submit()
            self.assertEqual((first["accepted"],first["queued"]),(3,2))
            self.assertEqual(len(first["episodes"]),3)
            self.act("control",op="pause")
            self.assertIn("problem",submit())
            self.act("control",op="resume")
            self.act("control",op="start",ids=[self.key],send=True)
            last=submit()
            self.assertEqual((last["accepted"],last["queued"]),(2,0))
            self.assertEqual(sorted(first["episodes"]+last["episodes"]),list(range(1,6)))
            self.assertEqual(site.call_count,1)
            self.assertEqual(len({row[1]["link"] for row in self.srv.calls}),5)

    def test_page_quick_batch_partial_error(self):
        with self.independent("星海 - 01","星海 - 02","星海 - 03"):
            self.ctx["params"].update(backfill=True)
            self.act("control",op="start",ids=[self.key],send=True)
            prepare=m.prepare
            def check(*args):
                if self.srv.calls:raise RuntimeError("模拟预览失败")
                return prepare(*args)
            with patch.object(m,"prepare",side_effect=check):
                result=self.act("submit_scan",id=self.key,confirmed=True,quickBatch=True)
            self.assertTrue(result["batchError"])
            self.assertEqual(result["accepted"],1)
            self.assertEqual(len(self.srv.calls),1)

    def test_page_control_limits_dispatch(self):
        self.episodic("星海 S01E01","星海 S01E02","星海 S01E03")
        self.ctx["params"].update(inventory=False,auto_fill=True)
        self.act("control",op="start",ids=[self.key],send=True)
        self.act("scan",id=self.key)
        self.assertEqual(self.act("submit_scan",id=self.key,confirmed=True)["accepted"],1)
        self.act("control",op="pause")
        self.assertIn("problem",self.act("submit_scan",id=self.key,confirmed=True))
        self.act("control",op="resume")
        self.act("control",op="start",ids=[self.key],send=True)
        self.assertEqual(self.act("submit_scan",id=self.key,confirmed=True)["accepted"],1)
        self.assertEqual(len(self.srv.calls),2)
        self.assertNotEqual(self.srv.calls[0][1]["link"],self.srv.calls[1][1]["link"])

    def test_inventory_unknown_defers_history(self):
        self.episodic("星海 - 01","星海 - 02")
        with patch.object(m,"media_get",return_value=lambda path:{}):
            self.assertEqual(self.go(auto_fill=True)["accepted"],0)
            self.assertEqual(self.act("status")["wall"][0]["available"],[])
            self.episodic("星海 - 01","星海 - 02","星海 - 03")
            self.assertEqual(self.go(auto_fill=True)["accepted"],1)
            self.assertTrue(self.srv.calls[0][1]["link"].endswith("3"))

    def test_inventory_match(self):
        self.episodic("星海 - 01","星海 - 02","星海 - 03")
        self.ctx["params"]["inventory"]=True
        def get(path):
            if "/search?" in path:self.fail(path)
            if path.endswith("/servers"):return {"servers":[{"id":5,"last_sync_at":__import__("time").time()}]}
            if "/works?" in path:return {"items":[{"key":"tv:42","tmdb_id":42,"title":"星海"}],"inventory_token":["demo"]}
            if "/gaps?" in path:
                self.assertIn("season=1",path)
                self.assertIn("inventory_token",path)
                return {"present":[1,3],"missing":[2]}
            return {}
        with patch.object(m,"media_get",return_value=get):
            self.assertEqual(self.go(auto_fill=True,inventory=True)["accepted"],1)
            self.assertTrue(self.srv.calls[0][1]["link"].endswith('2'))
            self.assertEqual(self.act("status")["wall"][0]["confirmed"],[1,3])

    def test_proxy_and_redaction(self):
        params={}
        with patch.object(m,"media_get",return_value=lambda _:dict(proxy="http://proxy:8080",bot_token="private")):
            self.assertEqual(m.checked_proxy(params),"http://proxy:8080")
            self.assertNotIn("private",str(params))
            self.assertNotIn("private",str(m.probe(params)))

    def test_batch_and_pick(self):
        self.episodic("[A] 星海 - 01 [720P]","[B] 星海 - 01 [1080P]")
        sid=self.act("scan",id=self.key)["wall"][0]["id"]
        self.act("batch",ids=[sid],op="pause")
        self.assertEqual(self.go(backfill=True)["accepted"],0)
        self.act("batch",ids=[sid],op="resume")
        self.act("batch",ids=[sid],op="preferences",quality="1080",subtitle="sc")
        choices=self.act("versions",id=sid)["items"]
        self.assertEqual(choices[0]["quality"],"1080")
        item=next(c for c in choices if c["quality"]=="720")
        self.assertNotIn("magnet:",str(item))
        self.act("pick",id=sid,key=item["key"])
        self.assertEqual(self.go(backfill=True)["accepted"],1)
        self.assertTrue(self.srv.calls[0][1]["link"].endswith('1'))

    def test_history_source(self):
        self.episodic("星海 - 03")
        self.go()
        st=m.load_state(self.ctx)
        show=next(iter(st["series"].values()))
        show.update(mikan_hash="a"*40,bangumi="123")
        m.save_state(st,self.ctx)
        orig=m.request
        def lookup(url,*args,**kw):
            if url.startswith("https://mikanani.me/RSS/Bangumi?"):
                return ("<rss><channel><item><title>星海 - 01</title><link>magnet:?xt=urn:btih:"+"a"*40+"</link></item></channel></rss>").encode()
            return orig(url,*args,**kw)
        with patch.object(m,"request",lookup):
            self.assertEqual(self.go(auto_fill=True,inventory=False,metadata=False)["accepted"],2)
            self.assertEqual(self.act("status")["cards"][0]["count"],1)

    def test_search_no_unlock(self):
        self.episodic("星海 - 03")
        self.go()
        state=m.load_state(self.ctx)
        next(iter(state["series"].values()))["tmdb"]="9"
        m.save_state(state,self.ctx)
        orig=m.request
        def route(url,*args,**kw):
            if url.endswith("/resources/plugins"):
                return dict(sources=[dict(key="plugin:test:rss",available=True),dict(key="plugin:mikan-rss:rss",available=True)])
            if url.endswith("/resources/search"):
                self.assertEqual(kw["body"]["sources"],["plugin:test:rss"])
                row=dict(source="plugin:test:rss",title="星海 - 01",link_type="offline",share_url="magnet:?xt=urn:btih:"+"e"*40)
                return dict(items=[row,dict(row,title="星海 - 02",resolve_id="paid",share_url="magnet:?xt=urn:btih:"+"f"*40)])
            return orig(url,*args,**kw)
        with patch.object(m,"request",route):
            self.assertEqual(self.go(auto_fill=True,inventory=False,search_fill=True,metadata=False)["accepted"],2)
        self.assertEqual({body["link"][-1] for _,body in self.srv.calls},{"e","1"})

    def test_no_future_gaps(self):
        show=dict(name="星海",latest=1,season=1)
        show.update(aired=2,next_air=["2099-10-10",3])
        self.assertTrue(m.future_episode(show,3))
        self.assertEqual(m.series.progress(show,set())["gaps"],[1,2])

    def test_guard_slow_direct(self):
        original=m.request
        with patch.object(m.guard,"now",return_value=1800000000) as clock:
            def slow(url,*args,**kw):
                if url.endswith("/resources/offline"):clock.return_value+=9
                return original(url,*args,**kw)
            with patch.object(m,"request",slow):
                result=self.go(backfill=True)
            self.assertEqual((result["accepted"],result["waitSeconds"]),(1,5))
            self.assertEqual(len(self.srv.calls),1)

    def test_guard_direct_spacing(self):
        with patch.object(m.guard,"now",return_value=1800000000) as clock:
            first=self.go(backfill=True)
            self.assertEqual((first["accepted"],first["queued"],first["waitSeconds"]),(1,1,5))
            self.assertEqual(self.go()["accepted"],0)
            self.assertEqual(len(self.srv.calls),1)
            clock.return_value+=5
            self.assertEqual(self.go()["accepted"],1)
            self.assertEqual(len(self.srv.calls),2)

    def test_retry_429(self):
        self.feed(1)
        orig=m.request
        def reject(url,*a,**kw):
            if url.endswith("/resources/offline"):raise m.Rejected("429")
            return orig(url,*a,**kw)
        with patch.object(m,"request",reject):
            result=self.go(backfill=True)
            self.assertTrue(result["drivePaused"])
            self.assertEqual(result["queued"],1)
        self.assertTrue(self.go()["drivePaused"])
        with patch.object(m.guard,"now",return_value=1800000600):
            self.assertEqual(self.go()["accepted"],1)
        self.assertEqual(self.go()["accepted"],0)

    def test_mikan_same_season(self):
        self.episodic("[A] 星海 / Star 4th Season - 24 [1080P]","[B] 海洋「星 第4期」Star S04E24 1080p","[C] 星海别名 - 24 [1080P]")
        url="https://mikanani.me/RSS/Bangumi?bangumiId=3953"
        orig=m.request
        def route(u,*a,**kw):
            return self.srv.feed if u==url else orig(u,*a,**kw)
        with patch.object(m,"request",route):
            self.assertEqual(self.go(feeds=url,metadata=False,backfill=True)["accepted"],1)
            wall=self.act("status")["wall"]
            self.assertEqual(len(wall),1)
            self.assertEqual((wall[0]["season"],wall[0]["latest"]),(4,24))

    def personal_setup(self):
        self.episodic("[A] 星海 - 12 [1080P]")
        url="https://mikanani.me/RSS/MyBangumi?token=private-example"
        self.key=m.uid(url)
        self.ctx["params"].update(feeds=url,metadata=False,inventory=False)
        original=m.request
        self.history_ok=True
        def route(address,*args,**kw):
            if address==url:
                return self.srv.feed
            self.assertNotIn("private-example",address)
            if address.startswith("https://mikanani.me/Home/Episode/"):
                if not self.history_ok:raise RuntimeError("offline")
                return b'<a href="/RSS/Bangumi?bangumiId=4114&subgroupid=615"></a><a href="/Home/PublishGroup/392">Kirara Fantasia</a>'
            if address.startswith("https://mikanani.me/RSS/"):
                if not self.history_ok:raise RuntimeError("offline")
                self.assertTrue(address.endswith("4114&subgroupid=615"))
                saved=self.srv.feed
                context=self.ctx
                self.episodic(*[f"[A] 星海 - {i:02} [1080P]" for i in range(12,0,-1)],"[A] 星海 S02E03","[A] 星海 01-12 合集")
                raw=self.srv.feed
                self.srv.feed=saved
                self.ctx=context
                self.key=m.uid(url)
                self.ctx["params"].update(feeds=url,metadata=False,inventory=False)
                return raw
            return original(address,*args,**kw)
        return patch.object(m,"request",route)

    def test_history_read_only_and_restart(self):
        with self.personal_setup():
            r=self.act("scan",id=self.key)
            self.assertEqual(r["cards"][0]["pending"],1)
            self.assertEqual(r["wall"][0]["available"],[12])
            self.act("discover",id=self.key)
            x=self.act("status")["wall"][0]
            self.assertEqual(x["resources"],12)
            self.assertEqual(x["available"],list(range(1,13)))
            self.assertIn("Kirara Fantasia",x["lanes"][0])
            self.assertNotIn("private-example",str(x))
            self.assertEqual(self.srv.calls,[])
            self.ctx["params"]["blacklist"]="1080P"
            self.assertFalse(self.act("status")["wall"][0]["available"])
            self.ctx["params"]["blacklist"]=""
            self.history_ok=False
            with patch.object(m.time,"time",return_value=m.time.time()+90000):
                x=self.act("discover",id=self.key)["wall"][0]
                self.assertEqual((x["found"],x["available"]),(12,[12]))
            self.feed()
            x=self.act("scan",id=self.key)["wall"][0]
            self.assertEqual((x["found"],x["available"]),(12,[]))
            self.ctx["params"]["auto_fill"]=True
            self.assertEqual(self.act("submit_scan",id=self.key,confirmed=True)["accepted"],0)

    def test_import_seven_plus_two(self):
        self.episodic(*[f"星海{i} S01E02" for i in range(7)])
        url="https://mikanani.me/RSS/MyBangumi?token=sample"
        self.ctx["params"].update(feeds=url,metadata=False,inventory=False)
        fid=m.uid(url)
        original=m.request
        def route(address,*args,**kw):
            if address==url:return self.srv.feed
            if "bangumiId=" in address:
                mid=int(address.split("=")[-1])
                name={3887:"飙马野郎",4110:"雪女与诅咒戒指"}[mid]
                return f"<rss><channel><title>Mikan Project - {name}</title><item><title>[A] {name} - 01</title><link>magnet:?xt=urn:btih:{mid:040x}</link></item></channel></rss>".encode()
            return original(address,*args,**kw)
        with patch.object(m,"request",route):
            self.assertEqual(self.act("scan",id=fid)["wallCount"],7)
            for mid in ("3887","4110","4110"):
                self.act("import_show",id=fid,mid=mid)
            self.assertEqual(self.act("scan",id=fid)["wallCount"],9)
            self.assertEqual(self.act("status")["wallCount"],9)
            self.assertFalse(self.srv.calls)

    def test_import_then_new_release(self):
        self.episodic()
        url="https://mikanani.me/RSS/MyBangumi?token=example"
        self.ctx["params"].update(feeds=url,auto_fill=False,metadata=False,inventory=False)
        fid=m.uid(url)
        original=m.request
        def route(address,*args,**kw):
            if address==url:return b"<rss><channel/></rss>"
            if address.endswith("bangumiId=3887"):
                return self.srv.feed.replace(b"<channel>","<channel><title>Mikan Project - 星海</title>".encode())
            return original(address,*args,**kw)
        def resources(n):
            rows="".join(f"<item><title>[A] 星海 - {i:02}</title><link>magnet:?xt=urn:btih:{i:040x}</link></item>" for i in range(1,n+1))
            self.srv.feed=f"<rss><channel>{rows}</channel></rss>".encode()
        with patch.object(m,"request",route):
            resources(2)
            with self.assertRaises(ValueError):self.act("import_show",id=fid,mid="3887&evil")
            self.assertFalse(self.act("import_show",id=fid,mid="3887")["existing"])
            self.assertTrue(self.act("import_show",id=fid,mid="3887")["existing"])
            self.assertEqual(self.act("status")["wall"][0]["feeds"],[fid])
            resources(3)
            self.assertEqual(self.act("scan",id=fid)["cards"][0]["pending"],1)
            self.assertEqual(self.act("discover",id=fid)["wall"][0]["latest"],3)
            self.assertEqual(self.srv.calls,[])
            self.assertEqual(self.act("submit_scan",id=fid,confirmed=True)["accepted"],1)
            self.assertTrue(self.srv.calls[0][1]["link"].endswith("3"))
            self.assertEqual(self.act("submit_scan",id=fid,confirmed=True)["accepted"],0)
            self.ctx["params"]["auto_fill"]=True
            self.assertEqual(self.act("submit_scan",id=fid,confirmed=True)["accepted"],2)

    def test_archived_group_and_backup(self):
        with self.personal_setup():
            fid=self.key
            self.act("scan",id=fid)
            self.act("discover",id=fid)
            self.feed()
            self.act("scan",id=fid)
            self.assertEqual(self.act("discover",id=fid)["wall"][0]["feeds"],[fid])
            self.assertEqual(self.act("submit_scan",id=fid,confirmed=True)["accepted"],0)
            original=m.request
            def backup(address,*a,**kw):
                if address.endswith("bangumiId=4114"):
                    return ("<rss><channel>"+"".join(f"<item><title>[B] 星海 - {i:02} [2160P]</title><link>magnet:?xt=urn:btih:{i+100:040x}</link></item>" for i in (1,13))+"</channel></rss>").encode()
                return original(address,*a,**kw)
            with patch.object(m,"request",backup):
                self.ctx["params"]["auto_fill"]=True
                self.ctx["params"]["upgrade"]=False
                self.act("scan",id=fid)
                for i in range(2):self.act("discover",id=fid)
                self.assertEqual(self.act("submit_scan",id=fid,confirmed=True)["accepted"],13)
                self.assertFalse(any(x[1]["link"].endswith("065") for x in self.srv.calls))
                self.assertEqual(self.act("submit_scan",id=fid,confirmed=True)["accepted"],0)
                self.ctx["params"]["upgrade"]=True
                self.assertEqual(self.act("submit_scan",id=fid,confirmed=True)["accepted"],1)
                self.assertTrue(self.srv.calls[-1][1]["link"].endswith("065"))
                self.assertEqual(self.act("submit_scan",id=fid,confirmed=True)["accepted"],0)

    def test_manual_submit_and_switch(self):
        with self.personal_setup():
            self.act("scan",id=self.key)
            self.act("discover",id=self.key)
            def submit():
                return self.act("submit_scan",id=self.key,confirmed=True)
            self.ctx["params"]["active"]=False
            with self.assertRaises(ValueError):self.act("submit_scan",id=self.key)
            self.assertEqual(submit()["accepted"],0)
            self.assertFalse(self.act("status")["active"])
            self.ctx["params"].update(active=True)
            self.assertEqual(submit()["accepted"],0)
            self.ctx["params"]["auto_fill"]=True
            self.assertEqual(submit()["accepted"],12)
            self.ctx["params"]["auto_fill"]=False
            self.assertEqual(submit()["accepted"],0)
            self.ctx["params"]["auto_fill"]=True
            self.assertEqual(submit()["accepted"],0)
            self.assertEqual(submit()["accepted"],0)
            self.assertEqual(submit()["accepted"],0)
            self.assertEqual(len({r[1]["link"] for r in self.srv.calls}),12)

    def test_focused_submit(self):
        self.episodic("星海 S01E01","月光 S01E01")
        row=self.act("scan",id=self.key)["wall"][0]
        def submit():
            return self.act("submit_scan",id=self.key,season=row["id"],confirmed=True)
        self.assertEqual(submit()["accepted"],0)
        self.episodic("星海 S01E01","月光 S01E01","星海 S01E02","月光 S01E02")
        self.assertEqual(submit()["accepted"],1)
        self.assertTrue(self.srv.calls[0][1]["link"].endswith("3"))
        self.assertEqual(submit()["accepted"],0)
        self.assertEqual(self.go()["accepted"],0)

    def test_manual_repair_continues(self):
        with self.personal_setup():
            self.act("scan",id=self.key)
            x=self.act("discover",id=self.key)["wall"][0]
            self.act("repair",id=x["id"])
            for n in [12,0]:
                self.assertEqual(self.act("submit_scan",id=self.key,confirmed=True)["accepted"],n)

    def test_daily_fill_ceiling(self):
        self.episodic(*[f"星海 - {n:02}" for n in range(1,23)])
        self.assertEqual(self.go(auto_fill=True,inventory=False,limit=30,fill_limit="30")["accepted"],22)
        self.assertEqual(self.go(auto_fill=True,inventory=False)["accepted"],0)
        with patch.object(m.time,"time",return_value=m.time.time()+86400):
            self.assertEqual(self.go(auto_fill=True,inventory=False)["accepted"],0)

    def test_lanes_resume(self):
        with self.personal_setup():
            self.srv.feed=("<rss><channel>"+"".join(f"<item><title>星海{i} S01E12</title><link>magnet:?xt=urn:btih:{i:040x}</link></item>" for i in range(100))+"</channel></rss>").encode()
            r=self.act("scan",id=self.key)
            self.assertEqual(r["cards"][0]["pending"],100)
            self.history_ok=False
            self.assertEqual(self.act("discover",id=self.key,brief=True)["pending"],99)
            self.assertEqual(self.act("status")["cards"][0]["pending"],99)

    def test_one_time_without_schedule(self):
        self.episodic("星海 - 01")
        self.ctx["params"].update(active=False,auto_fill=True,inventory=False)
        self.act("scan",id=self.key)
        self.assertEqual(self.srv.calls,[])
        self.assertEqual(self.act("submit_scan",id=self.key,confirmed=True)["accepted"],1)
        self.assertFalse(self.act("status")["active"])
        self.assertEqual(self.act("submit_scan",id=self.key,confirmed=True)["accepted"],0)
        self.assertTrue(m.defaults()["active"])
        self.assertFalse(m.defaults()["auto_fill"])
        self.assertEqual(len(m.manifest()["ui"]["components"][0]["children"]),3)

    def test_pack_only_discovery(self):
        with self.personal_setup():
            self.srv.feed=("<rss><channel><item><title>[A] 星海 / Stars [01-12 Fin][1080P]</title><link>magnet:?xt=urn:btih:"+f"{1:040x}"+"</link></item></channel></rss>").encode()
            x=self.act("scan",id=self.key)["wall"][0]
            self.assertEqual(x["packs"],["1–12"])
            self.assertEqual(x["available"],[])
            x=self.act("discover",id=self.key)["wall"][0]
            self.assertEqual(x["available"],list(range(1,13)))
            self.assertEqual(self.srv.calls,[])

    def test_verified_alternate_name(self):
        self.episodic("[组] 标题甲 / Same English Name [01-02 Fin]")
        url="https://mikanani.me/RSS/MyBangumi?token=example"
        self.ctx["params"].update(feeds=url,auto_fill=True,inventory=False)
        feed=self.srv.feed
        original=m.request
        def route(address,*args,**kw):
            if address==url:return feed
            if "/Home/Episode/" in address:return b'<a href="/RSS/Bangumi?bangumiId=1&subgroupid=2">'
            if "/RSS/Bangumi?" in address:
                items="".join(f"<item><title>{title}</title><link>magnet:?xt=urn:btih:{idx:040x}</link></item>" for idx,title in enumerate([
                    "[组] 标题乙 / Same English Name [01]","[组] 标题甲 / Same English Name [02]","[组] 别的剧 / Different [01]"],2))
                return feed.replace(b"</channel>",items.encode()+b"</channel>")
            return original(address,*args,**kw)
        with patch.object(m,"request",route):
            key=m.uid(url)
            self.act("scan",id=key)
            r=self.act("discover",id=key)
            self.assertEqual(r["wallCount"],1)
            self.assertEqual(r["wall"][0]["resources"],2)
            self.assertEqual(self.act("submit_scan",id=key,confirmed=True)["accepted"],2)
            self.assertEqual(self.act("submit_scan",id=key,confirmed=True)["accepted"],0)

    def test_nine_shows(self):
        self.episodic(*[f"星海{i} S01E02" for i in range(7)],
            "[桜都字幕组] 不擅交际的未亡人雪女与诅咒戒指 / Yubiwa [01-08 Fin][1080P][简繁内封]",
            "[桜都字幕组] 飙马野郎 JOJO的奇妙冒险 / Steel Ball Run [01-12 Fin][1080P]")
        r=self.act("scan",id=self.key)
        self.assertEqual(r["wallCount"],9)
        self.assertEqual(r["unknownCount"],0)
        self.assertEqual(self.go(auto_fill=True,inventory=False,limit=20)["accepted"],7)
        self.assertFalse(any(m.series.collection(t) for t in ["动画 - 12","动画 [13-02]","动画 [1080-720]"]))

    def test_selected_only(self):
        self.episodic("星海 S01E01","星海 S01E02","星海 S01E03","月光 S01E02")
        self.ctx["params"]["inventory"]=False
        self.ctx["params"]["auto_fill"]=True
        show=next(x for x in self.act("scan",id=self.key)["wall"] if x["name"]=="星海")
        def submit():
            return self.act("submit_scan",id=self.key,confirmed=True,season=show["id"],episodes=[2])
        self.assertEqual(submit()["accepted"],1)
        self.assertEqual(submit()["accepted"],0)
        self.assertEqual(len(self.srv.calls),1)
        self.assertTrue(self.srv.calls[0][1]["link"].endswith("2"))
        self.assertEqual(self.act("task_list",sid=show["id"],episodes=[2])["count"],1)
        self.assertEqual(self.act("task_list",sid=show["id"],episodes=[1])["count"],0)
        with self.assertRaises(ValueError):
            self.act("submit_scan",id=self.key,confirmed=True,episodes=[2])

    def test_episode_management(self):
        self.episodic("[A] 星海 S01E01 1080P","[B] 星海 S01E01 720P","星海 S01E02")
        self.ctx["params"]["inventory"]=False
        key=self.act("scan",id=self.key)["wall"][0]["id"]
        def change(op):
            return self.act("episodes",id=key,op=op,episodes=[1,2])["wall"][0]
        self.assertEqual(change("owned")["confirmed"],[1,2])
        self.assertEqual(change("unown")["confirmed"],[])
        self.assertEqual(change("ignore")["gaps"],[])
        self.assertEqual(change("restore")["gaps"],[1,2])
        with self.assertRaises(ValueError):self.act("episodes",id=key,op="owned",episodes=[0])
        rows=self.act("versions",id=key,ep=1,group="A",quality="1080")
        self.assertEqual(rows["total"],1)
        self.assertTrue(rows["items"][0]["recommended"])
        self.assertEqual(self.srv.calls,[])

    def test_parsing(self):
        for title,season,ep in [("[组] 星海 / Stars S04 - 19 [1080P]",4,19),("星海S02E08",2,8),
                                ("星海 第7集",1,7),("[组][星海][09][1080p]",1,9)]:
            self.assertEqual(m.series.parse(title)[2:],(season,ep))
        for title in ("星海 01-12 合集","星海 第1-3集","星海 1080p","星海 - 01.5"):
            self.assertIsNone(m.series.parse(title))


if __name__=="__main__":
    unittest.main()


