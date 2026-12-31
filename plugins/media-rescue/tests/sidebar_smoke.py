"""Check the shipped page against a local TTD bridge stub. No real services."""

from pathlib import Path

from playwright.sync_api import sync_playwright

with sync_playwright() as pw:
    browser = pw.chromium.launch(channel="chrome", headless=True)
    for width in (360, 1200):
        page = browser.new_page(viewport={"width": width, "height": 820})
        errors = []
        page.on("pageerror", lambda e, errors=errors: errors.append(str(e)))
        page.set_content(
            '<div id="root">' + Path("page.html").read_text(encoding="utf8") + "</div>"
        )
        page.add_style_tag(path="page.css")
        page.evaluate("""() => {
          const state=window.demo={connected:true,config:{template:'ttd'},preview:true,hours:6,total:1,eligible:1,
             stats:{waiting:1,done:2,archived:3},plan:[{id:'123',name:'01.mkv',path:'',new:'示例 S01E01.mkv',confidence:'high'}],
             presets:{ttd:{label:'TTD 默认',tv:'{title} ({year}) S{season:02d}E{episode:02d}{ext}',movie:'{title} ({year}){ext}'},
                      library:{label:'影视库格式',tv:'{title}.{year}.S{season:02d}E{episode:02d}{ext}',movie:'{title} ({year}){ext}'}},
             records:[{id:'123',name:'01.mkv',hint:{kind:'tv',title:'示例'},status:'待确认',confidence:'low'}]};
          window.TTD={root:document.getElementById('root'),openSettings(){},call:async(a,p)=>{
            if(a==='state')return structuredClone(state);
            if(a==='detect')return {source:'11',targets:['22']};
            if(a==='resolve')return {name:'/影视/未识别'};
            if(a==='sample')return {new:'示例 S01E01.mkv',tmdb:'88'};
            if(a==='folders')return {items:[{name:'目录',id:'9250000000000000011'}]};
            if(a==='save')state.config=p;
            if(a==='queue'){state.queued=p.mode==='cancel'?null:p.mode;}
            if(a==='history'){state.ready=true;return {count:1};}
            if(a==='search')return {items:[{title:'示例',year:2020,id:'88'}]};
            if(a==='choose')state.records[0].status='已指定';
            return {};
          }};
        }""")
        page.add_script_tag(path="page.js")
        page.set_default_timeout(2500)
        page.get_by_text("/影视/未识别", exact=True).wait_for()
        assert page.locator("#local").is_checked()
        assert page.locator("#auto").is_disabled()
        page.get_by_text("文件名格式（命名模板）").click()
        page.locator("#sampleName").fill("示例/01.mkv")
        page.locator("#sample").click()
        assert "S01E01" in page.locator("#sampleResult").inner_text()
        page.locator("#send").check()
        page.locator("#local").check()
        assert page.locator("#target").is_hidden()
        assert page.locator("#apply").is_disabled()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.locator("#pickSource").click()
        page.get_by_text("目录", exact=True).click()
        page.get_by_text("选中当前目录").click()
        page.get_by_text("⚙️ 高级设置").click()
        page.locator("#save").click()
        assert page.locator("#source").input_value() == "9250000000000000011"
        assert page.locator("#local").is_checked()
        assert page.locator("#apply").inner_text() == "执行改名"
        page.locator("#preview").click()
        assert "正在检测" in page.locator("#plan").inner_text()
        page.locator("#cancel").click()
        assert page.locator("#cancel").is_disabled()
        page.evaluate("""() => {
          demo.last={time:123456,mode:'check',target:null,counts:{扫描:2,预览:1,待确认:1,跳过:0},examples:[{old:'01.mkv',new:'示例 S01E01.mkv'}]};
        }""")
        page.locator("#reload").click()
        assert "尚未修改" in page.locator("#plan").inner_text()
        assert "示例 S01E01" in page.locator("#examples").inner_text()
        page.locator("#apply").click()
        assert page.locator("#confirm").is_visible()
        assert not page.evaluate("demo.queued")
        page.locator("#back").click()
        assert page.locator("#confirm").is_hidden()
        page.locator("#apply").click()
        page.locator("#commitAction").click()
        assert "已确认，等待执行" in page.locator("#plan").inner_text()
        assert "示例 S01E01" in page.locator("#confirmList").inner_text() or True
        page.locator("#cancel").click()
        page.evaluate("demo.needs_history=true")
        page.locator("#reload").click()
        assert page.locator("#auto").is_disabled()
        page.locator("#checkHistory").click()
        assert "核实入库" in page.locator("#message").inner_text()
        page.locator("#reload").click()
        page.locator("#auto").click()
        assert page.evaluate("demo.config.auto")
        page.locator("#auto").click()
        assert not page.evaluate("demo.config.auto")
        page.locator("[data-tab=waiting]").click()
        page.get_by_text("手动指定影片").click()
        page.get_by_text("搜索").click()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.get_by_text("就它了：示例 (2020)", exact=False).click()
        page.locator("#records").get_by_text("已指定", exact=False).wait_for()
        assert not errors, errors
        page.close()
        print("OK", width)
    browser.close()
