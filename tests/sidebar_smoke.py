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
          const state={connected:true,config:{},preview:true,hours:6,total:1,
             records:[{id:'123',name:'01.mkv',hint:{kind:'tv',title:'示例'},status:'待确认'}]};
          window.TTD={root:document.getElementById('root'),openSettings(){},call:async(a,p)=>{
            if(a==='state')return state;
            if(a==='sample')return {new:'示例 S01E01.mkv',tmdb:'88'};
            if(a==='folders')return {items:[{name:'目录',id:'9250000000000000011'}]};
            if(a==='save')state.config=p;
            if(a==='queue')state.queued=p.mode==='cancel'?null:p.mode;
            if(a==='search')return {items:[{title:'示例',year:2020,id:'88'}]};
            if(a==='choose')state.records[0].status='已指定';
            return {};
          }};
        }""")
        page.add_script_tag(path="page.js")
        page.set_default_timeout(2500)
        page.locator("#sampleName").fill("示例/01.mkv")
        page.locator("#sample").click()
        assert "S01E01" in page.locator("#sampleResult").inner_text()
        page.locator("#local").check()
        assert page.locator("#target").is_hidden()
        assert page.locator("#apply").is_disabled()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.locator("#pickSource").click()
        page.get_by_text("目录", exact=True).click()
        page.get_by_text("选中当前目录").click()
        page.locator("#save").click()
        assert page.locator("#source").input_value() == "9250000000000000011"
        assert page.locator("#local").is_checked()
        assert page.locator("#apply").inner_text() == "仅改名一次"
        page.locator("#preview").click()
        assert "只读检测" in page.locator("#plan").inner_text()
        page.locator("#cancel").click()
        assert page.locator("#cancel").is_disabled()
        page.locator("[data-tab=waiting]").click()
        page.get_by_text("选择影片").click()
        page.get_by_text("搜索").click()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.get_by_text("示例 (2020)", exact=False).click()
        page.get_by_text("已指定", exact=False).wait_for()
        assert not errors, errors
        page.close()
        print("OK", width)
    browser.close()
