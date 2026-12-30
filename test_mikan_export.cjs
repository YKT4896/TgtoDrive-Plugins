const {chromium}=require('playwright'),assert=require('assert');
(async()=>{
 const b=await chromium.launch({channel:'chrome',headless:true});
 try{
  const p=await b.newPage();
  await p.goto(require('url').pathToFileURL(require('path').resolve('mikan-export-v0.1.5.html')).href);
  const script=await p.locator('#export').getAttribute('href');
  assert(script.startsWith('javascript:'));
  let requests=[];
  await p.route('**/*',async r=>{
   const url=new URL(r.request().url());requests.push(url);
   const year=url.searchParams.get('year');
   const body=!year?'<span data-year="2025" data-season="冬"></span><span data-year="2026" data-season="夏"></span><span data-year="2026" data-season="秋"></span>':year==='2025'?'<div class="no-subscribe-bangumi"></div>':'<a title="测试" href="/Home/Bangumi/3887"></a><a title="番剧" href="/Home/Bangumi/4110"></a>';
   await r.fulfill({contentType:'text/html;charset=utf-8',body})
  });
  await p.goto('https://mikanani.me/Home/MyBangumi');
  await p.evaluate(s=>location.href=s,script);
  await p.waitForSelector('dialog button:enabled:first-of-type',{timeout:4500});
  assert.equal(await p.locator('textarea').inputValue(),'https://mikanani.me/Home/Bangumi/3887\nhttps://mikanani.me/Home/Bangumi/4110');
  assert(requests.length===4&&requests.every(u=>u.origin==='https://mikanani.me'));
  console.log(await p.locator('dialog p').innerText())
 }finally{await b.close()}
})().catch(e=>{console.error(e);process.exitCode=1})
