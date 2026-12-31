const {chromium}=require('playwright'),assert=require('assert'),fs=require('fs');
(async()=>{
const b=await chromium.launch({channel:'chrome',headless:true});
try{
for(const width of (process.env.RSS_LAYOUT_UI?[360,768,1280,1920,2560]:process.env.RSS_UPDATE_UI||process.env.RSS_STOCK_UI||process.env.RSS_RECOVERY_UI||process.env.RSS_PROGRESS_UI?[360,1280]:[360,1280,1680,2100])){
const page=await b.newPage({viewport:{width,height:780}});
page.setDefaultTimeout(3500);
const errors=[];page.on('pageerror',e=>errors.push(e.message));
await page.route(/https?:\/\/[^/]*(tmdb|themoviedb)\.org\//i,r=>{errors.push('外部图片请求');return r.abort()});
const read=f=>fs.readFileSync(process.argv[2]+'/'+f,'utf8');
await page.setContent('<meta charset=utf-8><style>'+read('page.css')+'</style><div id="app">'+read('page.html')+'</div>');
await page.evaluate(()=>{
const s=window.demo={cards:[],history:[],shares:[],target:'none',wall:[]};
window.TTD={root:document.querySelector('#app'),onThemeChange(fn){window.themeChanged=fn},theme:'light',notify(){},openSettings(){window.opened=true},async call(a,p){
 if(a==='status'&&!window.loaded){window.loaded=true;await new Promise(resolve=>window.ready=resolve);throw Error('模拟加载失败')}
 if(a==='control'&&p.op==='pause'&&!window.wasBusy){window.wasBusy=true;throw Object.assign(Error('busy'),{code:'PLUGIN_BUSY'})}
 if(a==='control'&&p.op==='status')return s.control;
 if(a==='control'){s.control={mode:({start:'running',pause:'paused',stop:'stopped'})[p.op]||'idle'};return s.control}
 if(a==='submit_scan'){if(window.freeze)await new Promise(resolve=>window.thaw=resolve);window.sent=(window.sent||0)+1;return {accepted:1,fills:0,queued:0}}
 if(a==='unknown')return {count:1,items:[{id:'one',source:'来源',title:'测试合集'}],shows:[]};
 if(a==='posters'){window.filled=(window.filled||0)+1;return s}
 if(a==='delete_shows'){
  if(!p.confirmed)return {remove:p.ids,keep:[],token:'archive-preview'};
  window.deleted=p;
  return Object.assign(s,{wall:[],wallIds:[],wallCount:0,counts:{archived:0,all:0}})
 }
 if(a==='batch')window.lastBatch=p;
 if(a==='workspace'&&p.op==='view'){s.view=p;return s}
 if(a==='workspace'&&p.op==='preview')return {name:'示例 S01E08 1080p.mkv'};
 if(a==='wall_page')return {...s,mode:p.mode,query:p.query,wall:s.wall.filter(x=>x.name.includes(p.query))};
 if(a==='probe'){if(p.quick)window.quick=true;
 if(window.failed)return {status:'失败',ms:32,detail:p.api?'HTTP 401，请核对令牌':'订阅超时'};
 return {status:'通过',ms:52,detail:p.api?'本体可访问':'已读取订阅',targets:[{id:'123',path:'/Video',ready:!window.unset}]};
 }
 if(a==='stage_default')return {id:'1',path:'/115闪推'};
 if(a==='stage_on'){s.stage={enabled:true,stage:{path:'/RSS追更暂存'},target:{path:'/115闪推'}};return s}
 if(a==='sites'){
  if(p.op==='search'){window.siteQuery=p;return {count:1,items:[{host:'example.org',title:'星海 - 01 1080P'}],failed:[]}}
  if(p.op==='add'){window.siteAdded=true;s.siteCount=1}
  if(p.op==='preset')window.preset=p.value;
  return {view:s,items:window.siteAdded?[{host:'example.org',enabled:true,checked:'今天',count:3}]:[],preset:window.preset||''}
 }
 if(a==='show_info')return {description:'公开番剧简介',total:'12'};
 if(a==='browse'){window.searchArgs=p;if(p.query==='长列表')return {items:Array.from({length:101},(_,i)=>({name:'测试'+i,mid:String(i+1)}))};return {items:[{mid:'3887',name:'星海',weekday:'星期三'},{mid:'4110',name:'雪女',weekday:'星期一'}]}}
 if(a==='follow_show'){(window.followed??=[]).push(p.mid);return {id:p.mid,existing:false}}
 if(a==='versions')return {total:1,items:[{key:'one',group:'A',title:'星海',ep:2,quality:'1080',subtitle:'sc',recommended:true}]};
 if(a==='episodes')window.marked=p.episodes;
 if(a==='task_list'&&window.large)return {count:515,issues:0,rows:Array.from({length:Math.min(p.compact?500:p.limit,515-p.offset)},(_,i)=>({id:'big'+(i+p.offset),sid:'big',title:'test',phase:'已移交',checkable:true}))};
 if(a==='task_check'&&window.large&&p.ids){window.batches.push(p.ids.length);await new Promise(resolve=>window.finishBatch=resolve);return {...s,checkedIds:p.ids}}
 if(a==='task_list'&&window.many)return {count:32,issues:2,rows:Array.from({length:Math.min(p.compact?500:p.limit,32-p.offset)},(_,i)=>({id:'job'+(p.offset+i),sid:'show',title:'星海 '+(p.offset+i),phase:(i+p.offset)%30?'已移交':'下载失败',issue:(i+p.offset)%30===0}))};
 if(a==='task_list')return {count:1,issues:1,rows:[{id:'demo',sid:'show',title:'星海 S01E02',phase:'下载失败',issue:true}]};
 if(a==='task_change'&&p.op==='delete'){
  if(!p.confirmed)return {count:p.ids.length,token:'safe',protected:0,stopped:1};
  window.removedJobs=p;return {deleted:p.ids.length,tasks:{counts:{}}}
 }
 if(a==='task_change'){window.changed=p.op;return s}
 if(a==='providers')return {drives:[{id:'123',path:'/Video',ready:true},{id:'115',ready:false}]};
 if(a==='connect'){s.wizard=true;s.connected=true;s.targets=p.targets;s.target=p.targets[0]}
 if(a==='verify_stock'){window.verified=(window.verified||0)+1;return s}
 if(a==='scan'){
 if(window.freeze)await new Promise(resolve=>window.thaw=resolve);
 s.wall=[{id:'show',name:'星海',season:1,latest:3,sent:[1],gaps:[2,3],available:[2]}];
 s.history=[{time:'今天',text:'模拟检查',sent:[],errors:[],count:1}]
 }
 if(a==='log')return {details:[['星海','同集另有优先版本']],holds:[]};
 if(a==='preview')return {name:'测试订阅',count:4,links:2,examples:['更新一','更新二'],key:'example'};
 if(a==='add')s.cards.push({id:'example',name:p.name,enabled:true,recent:['第一集','第二集'],count:2,matched:2});
 if(a==='toggle')s.cards[0].enabled=p.enabled;
 if(a==='remove')s.cards=[];
 return s;
}}});
if(width===360&&!process.env.RSS_STOCK_UI){
 const busy=await b.newPage({viewport:{width,height:780}});
 busy.on('pageerror',e=>errors.push(e.message));
 await busy.setContent(await page.content());
 await busy.evaluate(()=>{
  window.calls=0;
  window.TTD={root:document.querySelector('#app'),theme:'light',onThemeChange(){},notify(){},
   async getState(){return {wall:[['上次的番剧',1,4]],total:1,at:Date.now()/1000}},
   async call(a){
    if(a==='libraries')return {servers:[]};
    if(a==='status'&&++window.calls===1)throw Object.assign(Error('busy'),{code:'PLUGIN_BUSY'});
    return {cards:[],history:[],shares:[],target:'none',wall:[],connected:true}
   }}
 });
 await busy.addScriptTag({content:read('page.js')});
 await busy.getByText('上次的番剧').waitFor({timeout:1200});
 assert(await busy.locator('#stockCheck').isDisabled());
 assert.strictEqual(await busy.textContent('#error'),'');
 await busy.waitForFunction(()=>window.calls===2,null,{timeout:4500});
 await busy.locator('#preferences').click();await busy.locator('.settingsNav').getByText('库存管理').click();await busy.getByRole('button',{name:'核对库存',exact:true}).click();
 await busy.getByText(/影视发现 → 库存管理 → 添加服务器/).last().waitFor({timeout:2500});
 await busy.locator('#panelClose').click();
 await busy.locator('#preferences').click();await busy.getByRole('button',{name:'追番说明'}).click();
 await busy.getByText('独立追番说明',{exact:true}).waitFor({timeout:2000});
 assert.strictEqual(await busy.locator('input[type=password]').count(),0);
 await busy.close();
}
await page.addScriptTag({content:read('page.js')});
await page.locator('.ghost').first().waitFor();
assert((await page.textContent('#activity')).includes('正在加载'));
assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
assert.deepStrictEqual(errors,[]);await page.evaluate(()=>window.ready());
await page.locator('#retryLoad').click();
await page.locator('.ghost').first().waitFor({state:'detached'});
const click=t=>page.getByRole('button',{name:t,exact:true}).click();
if(process.env.RSS_LAYOUT_UI){
 await page.evaluate(async()=>{
  const call=window.TTD.call;
  window.demo.remaining=9;window.demo.control={mode:'idle',auto:true};
  window.TTD.call=async(a,p)=>{
   if(a==='control'&&p.op==='cancel'){window.cancelled=p;window.demo.remaining=0;return window.demo.control}
   return call(a,p)
  };
  await document.querySelector('#refresh').onclick()
 });
 await page.locator('#background').getByText(/等待检查 9 个订阅/).waitFor();
 await click('取消本轮');await page.waitForFunction(()=>window.cancelled?.op==='cancel'&&!window.cancelled.all);
 await page.locator('#background').getByText('后台空闲').waitFor();
 const fits=async()=>assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth&&[...document.querySelectorAll('dialog[open]')].every(d=>d.scrollWidth<=d.clientWidth+1)),String(width));
 await page.evaluate(()=>{
  const call=window.TTD.call;
  window.TTD.call=async(a,p)=>{
   if(a==='task_list')return {rows:Array.from({length:p.limit},(_,i)=>({sid:'s'+i,name:'番剧'+i,title:'测试资源'.repeat(40),id:''+i,ep:i+1,phase:'待提交',drive:'115'})),count:50,issues:0};
   if(a==='sites')return {items:Array.from({length:30},(_,i)=>({host:'long-example-'+i+'.example.org',enabled:true})),rss:[]};
   return call(a,p)
  }
 });
 await page.locator('#tasks').click();await page.getByLabel('每页任务数').selectOption('50');
 await page.waitForFunction(()=>document.querySelectorAll('.compactJob').length===50);
 await fits();
 await page.evaluate(()=>window.scrollTo(0,1450));await page.locator('#toTop').click();await page.waitForFunction(()=>window.scrollY===0);
 await page.locator('#sites').click();await page.locator('#panel .taskRow').first().waitFor();await fits();
 await page.evaluate(()=>document.querySelector('#panel').scrollTop=1000);
 await page.locator('#panelTop').click();await page.waitForFunction(()=>document.querySelector('#panel').scrollTop===0);
 await click('关闭面板');await page.locator('#preferences').click();await fits();
 assert.deepStrictEqual(errors,[]);console.log('layout',width);await page.close();continue
}
if(process.env.RSS_UPDATE_UI){
 await page.evaluate(()=>{
  const base=window.TTD.call;
  window.TTD.call=async(a,p)=>{
   if(a==='workspace'&&p.op==='refills')return {pending:window.plan?2:0,items:[{id:'a',name:'星海',season:1,missing:3,waiting:1,available:[3],gaps:[3,4],suggested:true},{id:'b',name:'云海',season:2,missing:1,waiting:0,available:[2],gaps:[2]}]};
   if(a==='workspace'&&p.op==='plan_refill'){window.plan=p.items;return {pending:2}}
   if(a==='workspace'&&p.op==='cancel_refill'){window.plan=null;return {cancelled:true}}
   if(a==='task_list'){window.reads=(window.reads||0)+1;return {count:1,issues:0,rows:[{id:'demo',title:'星海',phase:'待改名',stalled:true}]}}
   if(a==='task_change'){
    if(!p.confirmed)return {token:'preview',count:1,stopped:1,protected:0};
    window.action=p;return {deleted:1,page:{offset:0,count:1,issues:0,rows:[{id:'second',title:'云海',phase:'待改名'}]},tasks:{counts:{}}}
   }
   if(a==='sites')return p.op==='health'?{reports:p.ids.map(host=>({host,status:'可用',ms:85,samples:2}))}:{items:[{host:'example.org',enabled:true,hits:2,errors:0,sampleCount:9,checked:'now'}]};
   return base(a,p)
  }
 });
 await click('补番中心');await click('全选有候选的集数');await click('确认补番');
 await click('确认后台补番 2 集');
 await page.getByText(/已确认计划剩余 2 集/).waitFor();
 assert.deepStrictEqual(await page.evaluate(()=>window.plan),{a:[3],b:[2]});
 await click('停止剩余补番');await page.getByText(/实际待补 3/).waitFor();
 assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
 await click('关闭面板');
 await page.locator('#tasks').click();
 await page.getByText('任务操作',{exact:true}).click();
 await click('删除并保留防重');
 await click('确认删除记录');assert(!await page.evaluate(()=>window.action));
 await page.getByLabel(/停止跟踪 1 条/).check();await click('确认删除记录');
 await page.waitForFunction(()=>window.action?.mode==='keep'&&action.stopTracking&&!action.allowRetry);
 await page.getByText('任务操作',{exact:true}).click();
 await click('删除此项并允许重新下载');
 await page.getByLabel(/停止跟踪 1 条/).check();await page.getByLabel(/已核实网盘及下载队列/).check();await click('确认删除记录');
 await page.waitForFunction(()=>action.mode==='release'&&action.allowRetry);
 assert.equal(await page.evaluate(()=>window.reads),1);assert.equal(await page.evaluate(()=>action.ids[0]),'second');
 await page.locator('#sites').click();
 await click('测试全部');await page.getByText(/已测 1 · 可用 1/).waitFor();
 assert.equal(await page.getByText('测订阅覆盖率').count(),0);
 assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
 assert.deepStrictEqual(errors,[]);console.log('update UI',width);await page.close();continue
}
if(process.env.RSS_PROGRESS_UI){
 await page.evaluate(()=>{
  Object.assign(window.demo,{connected:true,inventoryEnabled:false,siteCount:1,cards:[{id:'test',name:'星海',enabled:true,recent:[]}]});
  const call=TTD.call;window.batches=0;
  TTD.call=async(a,p)=>{
   if(a==='stage_verify'){
    if(window.verifyFail)return {problem:'暂存目录待核实'};
    return {verified:true,repaired:['暂存'],stage:window.demo.stage,resume:!window.queueWarn,queueWarning:window.queueWarn}
   }
   if(a==='control'&&p.op==='drive_resume'){
    window.demo.drivePauses=[];window.released=p;return {drivePauses:[]}
   }
   if(a==='submit_scan'&&window.longWait)return {waitSeconds:8,queued:1,accepted:0,incomplete:true};
   if(a==='submit_scan'&&window.throttle){
    if(++window.throttle===2)return {waitSeconds:1,queued:1,accepted:0,incomplete:true};
    window.demo.drivePauses=[{provider:'115',until:Date.now()/1000+7200}];
    return {drivePaused:true,reason:'115 请求受限，已暂停',accepted:0,queued:1}
   }
   if(a==='submit_scan'&&p.resumeQueue){
    window.retryPayload=p;
    Object.assign(window.demo,{stageFeeds:0,stageError:'',pollError:''});
    window.demo.cards[0].resumeQueue=false;
    return {accepted:1,queued:0}
   }
   if(a==='submit_scan'&&p.quickBatch){
    if(++window.batches===1)return {accepted:3,episodes:[1,2,3],queued:7,scanned:20};
    await new Promise(resolve=>window.thaw=resolve);
    return {accepted:1,queued:6,batchError:true,reason:'模拟中断'}
   }
   if(a==='browse'){
    if(p.query&&!window.retried){window.retried=true;throw Error('模拟网络异常')}
    return {items:[{name:p.query||'上次结果',mid:'b123'}]}
   }
   return call(a,p)
  };
  document.querySelector('#refresh').onclick()
 });
 await page.waitForFunction(()=>document.querySelector('#apiSignal').textContent==='本体 已配置');
 assert(!await page.evaluate(()=>window.quick));
 await page.evaluate(async()=>{
  window.demo.control={mode:'running',at:Date.now()/1000,plan:{ids:['test'],send:true},progress:{phase:'submit_scan',index:0,here:3,accepted:3,queued:7}};
  await document.querySelector('#refresh').onclick()
 });
 await page.locator('#activity').getByText(/累计受理 3 项.*排队 7 项/).waitFor();
 assert.strictEqual(await page.locator('#runProgress').evaluate(x=>x.value),0.3);
 assert.strictEqual(await page.evaluate(()=>window.batches),0);
 await page.evaluate(async()=>{
  window.demo.stage={enabled:true,stage:{path:'/番剧中转'},target:{path:'/整理'}};
  window.demo.control={mode:'idle'};window.demo.stageError='115 校验失败 · 暂存目录无法访问';
  await document.querySelector('#refresh').onclick()
 });
 await page.locator('#issue').getByText('检查 115 目录').click();
 await click('核对两个目录');
 await page.locator('#panel').getByText(/已恢复暂存目录/).waitFor();
 assert(!(await page.textContent('#issue')).includes('115 校验失败'));
 await page.evaluate(()=>window.verifyFail=true);
 await click('核对两个目录');
 await page.locator('#panelError').getByText('暂存目录待核实').waitFor();
 assert(!(await page.textContent('#panel')).includes('已恢复暂存目录'));
 await page.evaluate(()=>{window.verifyFail=false;window.queueWarn='排队任务未能重新调度'});
 await click('核对两个目录');
 await page.locator('#panel').getByText(/均可访问.*排队任务未能重新调度/).waitFor();
 assert.strictEqual(await page.textContent('#panelError'),'');
 await page.locator('#panelClose').click();
 await page.locator('#runProgress').waitFor({state:'hidden'});
 await page.locator('#checkMenu summary').click();await click('检查并转存');await page.waitForFunction(()=>window.thaw);
 await page.locator('#runTime').getByText(/已等待 [1-9]/).waitFor();
 assert((await page.textContent('#activity')).includes('刚受理第 1、2、3 集 · 本订阅排队 7 项'));
 assert.strictEqual(await page.locator('#runProgress').evaluate(x=>x.value),0.3);
 assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
 await page.evaluate(()=>window.thaw());
 await page.locator('#runTime').waitFor({state:'hidden'});
 assert((await page.textContent('#activity')).includes('已确认受理 4 个任务'));
 assert.strictEqual(await page.evaluate(()=>window.batches),2);
 await page.evaluate(async()=>{
  const now=Date.now()/1000;
  Object.assign(window.demo,{stageFeeds:1,stageRetryAt:now+300,lastCheck:now,nextCheck:now+21600,
   stageError:'115 校验失败 · 暂未取得 115 授权',pollError:'下载状态待复核'});
  window.demo.cards[0].resumeQueue=true;
  await document.querySelector('#refresh').onclick()
 });
 await page.locator('#issue').getByText(/预计重试/).waitFor();
 assert.strictEqual(await page.locator('#issue details').evaluate(x=>x.open),false);
 assert((await page.textContent('#stockNote')).includes('下次检查'));
 assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
 await page.locator('#issue').getByText('立即重试').click();
 await page.waitForFunction(()=>window.retryPayload?.id==='test'&&!document.querySelector('#sendNow').disabled);
 assert.strictEqual(await page.evaluate(()=>window.batches),2);
 await page.evaluate(()=>window.longWait=true);
 await page.locator('#checkMenu summary').click();await click('检查并转存');
 await page.locator('#activity').getByText(/网盘操作间隔保护.*后可继续.*进度已保留/).waitFor();
 await page.waitForFunction(()=>!document.querySelector('#sendNow').disabled);
 assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
 await page.evaluate(()=>{window.longWait=false;window.throttle=1});
 await page.locator('#checkMenu summary').click();await click('检查并转存');
 await page.locator('#activity').getByText(/1 秒后继续/).waitFor();
 await page.locator('#issue').getByText(/请求受限.*后可重试/).waitFor();
 await page.waitForFunction(()=>!document.querySelector('#sendNow').disabled);
 assert.strictEqual(await page.evaluate(()=>window.throttle),3);
 assert((await page.textContent('#activity')).includes('进度已保留'));
 await page.evaluate(async()=>{
  window.throttle=0;
  window.demo.drivePauses=[{provider:'115',manual:true}];
  await document.querySelector('#refresh').onclick()
 });
 assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
 await page.locator('#issue button').getByText(/已完成验证/).click();
 assert(await page.evaluate(()=>window.released.confirmed&&window.released.provider==='115'));
 await page.locator('#preferences').click();
 await page.locator('.settingsNav').getByText('后台与限额').click();
 await page.getByLabel('自动转存总数').waitFor();
 await page.locator('.settingsNav').getByText('记录与诊断').click();
 await click('测试本体连接');
 await page.locator('#checks summary').getByText(/测试完成/).waitFor();
 assert.strictEqual(await page.locator('#checks details').evaluate(x=>x.open),false);
 await click('订阅番剧');await page.locator('.discoverBox').waitFor();
 assert(await page.evaluate(()=>{
  const color=()=>getComputedStyle(document.querySelector('#panel')).backgroundColor;
  const light=color();window.themeChanged('dark');const dark=color();window.themeChanged('light');
  return light!==dark&&light===color()
 }));
 await page.getByLabel('搜索公开番剧').fill('星海');await click('搜索');
 await page.getByRole('button',{name:'重试',exact:true}).waitFor();
 assert.strictEqual(await page.locator('.discoverBox').count(),0);
 await click('重试');await page.getByRole('button',{name:'简介 星海',exact:true}).waitFor();
 assert.deepStrictEqual(errors,[]);console.log(width,'progress OK');await page.close();continue
}
if(process.env.RSS_RECOVERY_UI){
 await page.evaluate(()=>{
  const s=window.demo,call=window.TTD.call;
  Object.assign(s,{connected:true,inventoryEnabled:true,siteCount:1,tasks:{counts:{下载中:1}},
   cards:[{id:'example',name:'星海',enabled:true,recent:[],failedSites:['example.org'],retryAt:Date.now()/1000+900}]});
  window.order=[];
  window.TTD.call=async(a,p)=>{
   order.push(a);
   if(a==='calendar')return {items:[['2099-01-01','远期新番',2,'show']]};
   if(a==='scan')s.cards[0].preview={at:Date.now()/1000,titles:['星海 - 02'],keys:['show-2'],count:1};
   if(a==='task_list'){
    if(order.filter(v=>v===a).length===1)throw Object.assign(Error('busy'),{code:'PLUGIN_BUSY'});
    window.category=p.category;
    return {count:1,issues:1,rows:[{id:'demo',title:'星海',phase:'待移交',nextCheck:Date.now()/1000+360,issue:true}]}
   }
   if(a==='task_check'||a==='submit_scan')throw Object.assign(Error('busy'),{code:'PLUGIN_BUSY'});
   if(a==='sites')return {items:[{host:'example.org',enabled:true,resume_at:Date.now()/1000+900}]};
   return call(a,p)
  };
  document.querySelector('#refresh').onclick()
 });
 await click('任务中心 · 1');
 await page.locator('.taskRow').getByText(/预计重试/).waitFor();
 assert.strictEqual(await page.evaluate(()=>order.filter(a=>a==='task_list').length),2);
 await page.getByLabel('任务分类').selectOption({label:'失去关联'});
 await page.waitForFunction(()=>window.category==='orphan');
 await click('全选本页');await click('删除所选');
 await page.locator('.deletePlan').getByText(/库存确认缺集/).waitFor();
 await click('取消');await click('清空选择');
 await click('继续处理全部任务');await click('确认继续全部改名和移交');
 await page.locator('#error').getByText(/本次操作未执行/).waitFor();
 assert.strictEqual(await page.evaluate(()=>order.filter(a=>a==='task_check').length),1);
 assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
 await click('我的订阅');await click('异常');
 await page.locator('#list').getByText(/预计重试/).waitFor();
 await page.locator('#sites').click();await page.getByText(/后台暂缓至/).waitFor();await click('关闭面板');
 await click('追更墙');await page.locator('#checkMenu summary').click();await click('同步订阅');
 await page.waitForFunction(()=>document.querySelector('#activity').textContent.includes('未提交下载'));
 assert.strictEqual(await page.evaluate(()=>order.filter(a=>a==='task_check').length),1);
 await page.locator('#matches summary').click();await page.locator('#matches').getByText('星海 - 02').waitFor();
 await page.locator('.art .dot[data-color=green]').waitFor();
 await page.locator('#checkMenu summary').click();await click('转存已匹配资源（1）');await page.waitForFunction(()=>document.querySelector('#activity').textContent.includes('提交中断'));
 assert.strictEqual(await page.evaluate(()=>order.filter(a=>a==='verify_stock').length),1);
 assert.strictEqual(await page.evaluate(()=>order.filter(a=>a==='scan').length),1);
 assert.strictEqual(await page.evaluate(()=>order.filter(a=>a==='submit_scan').length),1);
 await page.evaluate(()=>{
  const call=window.TTD.call;
  window.TTD.call=async(a,p)=>{
   if(a==='submit_scan')return {stageBlocked:true,reason:'115 校验失败 · 移交目录已移动',accepted:0,queued:1};
   if(a==='browse')return {items:Array.from({length:4},(_,i)=>({name:'星海'+i,mid:'b'+(10+i),poster:'https://lain.bgm.tv/r/400/pic/cover/l/aa/bb/'+i+'_abc.jpg'}))};
   return call(a,p)
  }
 });
 await page.locator('#checkMenu summary').click();await page.locator('#sendNow').click();
 await page.waitForFunction(()=>document.querySelector('#issue').textContent.includes('移交目录已移动'));
 assert.strictEqual(await page.getByRole('button',{name:'检查 115 目录'}).count(),1);
 assert(!(await page.textContent('#activity')).includes('移交目录已移动'));
 await click('追番日历');await click('全部追番');await page.getByText(/远期新番/).waitFor();
 await click('运行记录');await click('查看明细');await page.getByLabel('筛选明细').fill('无结果');
 await page.getByText('没有匹配的明细').waitFor();await click('关闭面板');
 await click('追番日历');await click('全部追番');
 assert.strictEqual(await page.evaluate(()=>order.filter(a=>a==='calendar').length),1);
 await click('追更墙');
 assert((await page.textContent('#activity')).includes('排队 1'));
 await page.route('https://lain.bgm.tv/**',route=>route.request().url().includes('/r/400/pic/cover/l/aa/bb/0_')?route.abort():
   route.fulfill({contentType:'image/svg+xml',body:'<svg xmlns="http://www.w3.org/2000/svg" width="20" height="30"/>'}));
 await click('订阅番剧');
 await page.getByLabel('搜索公开番剧').fill('星海');
 await page.locator('.discoverTools button').first().click();
 await page.locator('.discoverArt img').last().scrollIntoViewIfNeeded();
 await page.waitForFunction(()=>[...document.querySelectorAll('.discoverArt img')].filter(img=>img.naturalWidth>0).length===4);
 assert((await page.locator('.discoverArt img').first().getAttribute('src')).includes('tv/pic/cover/'));
 assert(await page.locator('#panel').evaluate(e=>e.scrollWidth<=e.clientWidth+1));
 await page.locator('.discoverTile').first().click();
 assert(await page.locator('.discoverBox details').first().evaluate(d=>d.open));
 assert.strictEqual(await page.locator('.followButton').count(),4);
 await click('关闭面板');
 await page.evaluate(()=>{
  window.demo.cards=Array.from({length:100},(_,i)=>({enabled:true,id:String(i),name:'订阅'+i,recent:[],rule:{},direct:i<66}));
  document.querySelector('#refresh').onclick()
 });
 await click('我的订阅');await click('全部');
 await page.getByLabel('订阅页码',{exact:true}).selectOption('3');
 assert.strictEqual(await page.locator('#list article').count(),6);
 await click('追更墙');await click('我的订阅');
 assert.strictEqual(await page.getByLabel('订阅页码',{exact:true}).inputValue(),'3');
 await page.locator('#find').fill('订阅92');
 await click('追更墙');await click('我的订阅');
 assert.strictEqual(await page.locator('#list article').count(),1);
 assert.strictEqual(await page.locator('#find').inputValue(),'订阅92');
 assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
 assert.deepStrictEqual(errors,[]);console.log(width,'recovery OK');
 await page.close();continue
}
if(process.env.RSS_STOCK_UI){
 await page.evaluate(()=>{const s=window.demo;Object.assign(s,{inventoryEnabled:true,stockSynced:Date.now()/1000,stockDue:Date.now()/1000+21600,stockServer:'测试库',connected:true,cards:[{id:'example',name:'星海',enabled:true}]});const call=window.TTD.call;window.order=[];window.TTD.call=async(a,p)=>{window.order.push(a);if(a==='submit_scan')window.payload=p;return call(a,p)};document.querySelector('#refresh').onclick()});
 await page.locator('#healthText').click();await page.getByText(/预计核对/).first().waitFor();
 await page.locator('#checkMenu summary').click();await click('同步订阅');
 await page.waitForFunction(()=>document.querySelector('#activity').textContent.includes('未提交下载'));
 assert(await page.evaluate(()=>order.includes('verify_stock')&&order.indexOf('verify_stock')<order.indexOf('scan')));
 await page.evaluate(()=>{
  const s=window.demo;
  Object.assign(s.cards[0],{skip:'已追平'});
  Object.assign(s.wall[0],{tracking:'已追平',feeds:['example']});
  const call=window.TTD.call;
  window.TTD.call=async(a,p)=>{if(a==='scan')window.forced=p.forceSearch;return call(a,p)}
 });
 await page.locator('#checkMenu summary').click();await page.locator('#all').click();
 await page.locator('#activity').getByText(/已追平 1 部.*无需检索/).waitFor();
 await page.locator('.art .dot[data-color=blue]').waitFor();
 const stockCalls=await page.evaluate(()=>window.verified);
 await page.locator('#checkMenu summary').click();await page.locator('#sendNow').click();
 await page.waitForFunction(()=>document.querySelector('#activity').textContent.includes('本轮无需检索')&&!document.querySelector('#sendNow').disabled);
 assert(await page.evaluate(n=>window.verified===n&&!order.includes('submit_scan'),stockCalls));
 assert.strictEqual(await page.evaluate(()=>order.filter(a=>a==='scan').length),1);
 await page.locator('.cardMore summary').first().click();
 await click('强制重新检索');
 await page.waitForFunction(()=>window.forced&&document.querySelector('#activity').textContent.includes('未提交下载'));
 await page.evaluate(()=>{delete window.demo.cards[0].skip;delete window.demo.wall[0].tracking});
 await page.evaluate(()=>{
  const gaps=Array.from({length:11},(_,i)=>i+1);
  Object.assign(window.demo.wall[0],{name:'FX战士久留美',latest:12,verified:true,stockRequired:true,library:[12],inventory:[12],stockGaps:gaps,gaps,available:[],sent:[],confirmed:[12],feeds:['example']});
  document.querySelector('#refresh').onclick()
 });
 await page.locator('.cover').getByText(/已入库 1 集.*缺 11 集/).waitFor();
 await page.locator('.cover').click();
 await page.getByLabel('第 12 集 已入库',{exact:true}).waitFor();
 assert.strictEqual(await page.locator('.episodeGrid button').filter({hasText:'库存缺集'}).count(),11);
 assert.deepStrictEqual(await page.locator('.stats b').allTextContents(),['1','11','11','0','0']);
 assert(await page.evaluate(()=>document.querySelector('#panel').scrollWidth<=document.querySelector('#panel').clientWidth));
 await click('关闭面板');
 await page.evaluate(()=>{
  Object.assign(window.demo.wall[0],{gaps:[11],queuedEpisodes:[1],processing:[2],downloaded:[3],organized:[4]});
  document.querySelector('#refresh').onclick()
 });
 await page.locator('.cover').getByText(/实际待补 1 集.*排队 1 集.*待同步 1 集/).waitFor();
 await page.locator('.cover').click();
 await page.getByLabel('第 1 集 排队待提交',{exact:true}).waitFor();
 await page.getByLabel('第 4 集 已整理，待核实',{exact:true}).waitFor();
 await click('关闭面板');
 await page.evaluate(()=>{
  Object.assign(window.demo.wall[0],{queuedEpisodes:[],processing:[],downloaded:[],organized:[],verified:false,summaryMissing:11,previousStock:{count:1},library:[],confirmed:[],gaps:[]});
  document.querySelector('#refresh').onclick()
 });
 await page.locator('.cover').getByText(/上次确认已入库 1 集/).waitFor();
 await page.locator('.cover').click();
 assert.deepStrictEqual(await page.locator('.stats b').allTextContents(),['—','11','0','—']);
 await click('关闭面板');
 await page.evaluate(()=>{delete window.demo.wall[0].summaryMissing;delete window.demo.wall[0].previousStock;Object.assign(window.demo.wall[0],{available:[2],latest:5,verified:true,stockRequired:true,library:[1,3],inventory:[1,3],stockGaps:[2,4,5],gaps:[2,4,5],feeds:['example'],confirmed:[1,3],synced:Date.now()/1000});document.querySelector('#refresh').onclick()});
 await page.locator('.cover').click();
 await page.getByText(/中间缺集 2/).first().waitFor();
 const beforeVerify=await page.evaluate(()=>window.verified);
 await page.locator('#panel').getByRole('button',{name:'核对库存',exact:true}).click();
 await page.waitForFunction(v=>window.verified===v+1,beforeVerify);
 await click('补全已播缺集');
 await page.getByRole('button',{name:'确认检索并转存 3 集'}).waitFor();
 await click('取消');
 await click('补齐中间缺集');
 assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
 await click('确认检索并转存 1 集');
 await page.waitForFunction(()=>window.sent===1);
 assert.deepStrictEqual(await page.evaluate(()=>window.payload.episodes),[2]);
 assert(await page.evaluate(()=>window.payload.stockOnly));
 assert.deepStrictEqual(errors,[]);
 console.log(width,'stock OK');
 await page.close();
 continue
}
assert(await page.locator('#settings').isHidden());assert(await page.locator('#primaryNav #sites').isVisible());
assert.strictEqual(await page.textContent('h1'),'番剧追更');
assert.strictEqual(await page.getAttribute('#wall','aria-pressed'),'true');
assert((await page.textContent('#summary')).includes('已启用 0 个资源站'));assert(await page.getByText('先添加资源站',{exact:true}).isVisible());
assert.strictEqual(await page.textContent('#apiSignal'),'本体 未连接');
await page.locator('#preferences').click();await click('一键自检');await page.getByLabel('脱敏诊断信息').waitFor();
await page.locator('#panel .diagnosis').getByText('本体可访问').waitFor();
assert(await page.locator('#refresh').isHidden());
await click('关闭面板');await page.locator('#preferences').click();await click('选择保存位置');await click('打开设置');
await page.evaluate(()=>window.demo.connected=true);await page.evaluate(()=>document.querySelector('#refresh').onclick());await page.locator('#preferences').click();await click('选择保存位置');
assert.strictEqual(await page.locator('.drive').first().getAttribute('aria-pressed'),'true');
await click('保存设置');await page.locator('#healthText').click();await page.locator('#locations').getByText(/Video/).waitFor();
await page.locator('#preferences').click();await page.locator('.settingsNav').getByText('资源偏好').click();await click('添加备用 RSS');await page.fill('#url','https://example.org/rss');await click('测试此链接');
await page.locator('#single').getByText('已读取订阅').waitFor();
await click('预览内容');await click('确认添加');assert.strictEqual(await page.locator('.cover').count(),0);await click('我的订阅');
await click('筛选与偏好');await page.selectOption('#panel select:last-of-type >> nth=1','1080');await click('保存规则');await click('追更墙');
await page.locator('#checkMenu summary').click();await click('同步订阅');await page.waitForFunction(()=>window.verified>0);
assert(!await page.evaluate(()=>window.sent));
await click('追更墙');await page.locator('.cover').click();
await page.getByLabel('第 2 集 可补集').click();await click('查看版本');await page.getByText('偏好推荐').waitFor();
await click('剧集管理');await page.getByLabel('第 3 集 暂无合适资源').click();await click('标记已拥有');
assert.deepStrictEqual(await page.evaluate(()=>window.marked),[3]);
await click('运行记录');await click('查看明细');await page.getByText('同集另有优先版本').waitFor();
await click('关闭面板');await click('我的订阅');
await page.locator('#preferences').click();await page.locator('.settingsNav').getByText('记录与诊断').click();await click('测试本体连接');await page.locator('#checks summary').getByText(/测试完成/).click();
await page.locator('#checks').getByText('本体可访问').waitFor();
assert.strictEqual(await page.textContent('#apiSignal'),'本体 已连通');
const prevRss=await page.textContent('#rssSignal');
await click('追更墙');
await page.evaluate(()=>{
 const s=window.demo;s.wall=Array.from({length:7},(_,i)=>({...s.wall[0],id:'x'+i,canCover:i===0,poster:i===1?'https://image.tmdb.org/t/p/w342/old.jpg':'',name:['星海','新网球王子 U-17 世界杯','萤火虫的出嫁','百妖谱·京师篇(日配版)','魔法少女育成计划 restart','时光旅行','夜空'][i],groups:['字幕组 A'],feeds:['example']}));
 s.wallCount=s.totalShows=7;s.unknownCount=3;s.metadata=true;
 if(innerWidth>=1500)document.querySelector("main").classList.add("dark");if(innerWidth>=1500)document.documentElement.style.cssText='--ttd-bg:#111b2b;--ttd-text:#ebf1fa;--ttd-sub:#b1bfd2;--ttd-border:#314054';
});
await page.evaluate(()=>document.querySelector('#refresh').onclick());await page.locator('.showCard').nth(7).waitFor();
const layout=await page.evaluate(()=>[document.querySelector('#list').clientWidth/innerWidth,getComputedStyle(document.querySelector('#list')).gridTemplateColumns.split(' ').length,document.documentElement.scrollWidth]);
assert(layout[0]>.90&&layout[2]<=width,layout);
if(width>=1500)assert.strictEqual(layout[1],8);
if(width===360)assert.strictEqual(layout[1],2);
if(process.env.RSS_SHOT)await page.screenshot({path:process.env.RSS_SHOT+width+'.png'});
await page.locator('.art.unknown').click();await page.getByText('测试合集').waitFor();await click('关闭面板');
await page.fill('#find','星海');await page.waitForFunction(()=>document.querySelectorAll('.cover').length===1);
await page.fill('#find','');await page.waitForFunction(()=>document.querySelectorAll('.cover').length===8);
assert(!await page.evaluate(()=>window.filled));await click('补全海报');await page.waitForFunction(()=>window.filled===1);
assert.strictEqual(await page.locator('img[src*=tmdb]').count(),0);
await click('紧凑列表');await page.locator('#list.compact').waitFor();await click('海报视图');
await click('批量管理');await page.getByLabel('全选本页').check();
await page.getByText('修改画质、字幕和升级偏好',{exact:true}).click();
await click('高画质优先');await click('应用偏好到所选番剧');await click('应用偏好到所选番剧');
assert.deepStrictEqual(await page.evaluate(()=>window.lastBatch.fields),['quality']);
await click('批量管理');await page.getByLabel('全选本页').check();await click('暂停所选');
await page.locator('.cover').first().click();if(process.env.RSS_SHOT)await page.screenshot({path:process.env.RSS_SHOT+'detail'+width+'.png'});
assert(await page.evaluate(()=>document.querySelector('#panel').scrollWidth<=document.querySelector('#panel').clientWidth+1));
await page.getByLabel('集数范围').fill('1-2,3');await click('按范围选择');
assert.strictEqual(await page.locator('.episodeGrid [aria-pressed=true]').count(),3);
await click('追更偏好');await page.getByLabel('沿用订阅与全局偏好').uncheck();await click('＋ 字幕组 A');
await click('关闭面板');assert((await page.textContent('#panelError')).includes('尚未保存'));await click('关闭面板');
await click('补全海报');await page.waitForFunction(()=>window.filled===2);
await page.evaluate(()=>window.failed=true);await page.locator('#preferences').click();await page.locator('.settingsNav').getByText('记录与诊断').click();await click('测试本体连接');
await page.locator('#issue').getByText(/401/).waitFor();
assert.strictEqual(await page.textContent('#apiSignal'),'本体 连接失败');
assert.strictEqual(await page.textContent('#rssSignal'),prevRss);
await page.evaluate(()=>{window.failed=false;window.unset=true});
await page.locator('#preferences').click();await page.locator('.settingsNav').getByText('记录与诊断').click();await click('测试本体连接');await page.locator('#issue').getByText(/未配置/).waitFor();
await click('我的订阅');await page.locator('#preferences').click();await page.locator('.settingsNav').getByText('记录与诊断').click();await click('测试本体连接');
assert.strictEqual(await page.locator('#checks .probe').count(),1);
assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));await page.locator('#checks summary').click();await click('收起结果');
await click('暂停');await click('恢复');await click('运行记录');await click('我的订阅');
await page.locator('#preferences').click();await click('基础设置');assert(await page.evaluate(()=>window.opened));
assert(!await page.evaluate(()=>window.sent));
await page.evaluate(()=>window.demo.active=true);await page.evaluate(()=>document.querySelector('#refresh').onclick());await click('追更墙');
await page.locator('#checkMenu summary').click();await click('同步订阅');await page.waitForFunction(()=>document.querySelector('#activity').textContent.includes('未提交下载'));
assert(!await page.evaluate(()=>window.sent));
await page.locator('#checkMenu summary').click();const [send,scan]=await Promise.all(['#sendNow','#all'].map(sel=>page.locator(sel).boundingBox()));
assert(send.y+send.height<=scan.y+1);await page.locator('#checkMenu summary').click();
await page.evaluate(()=>{
 Object.assign(window.demo.wall[0],{latest:12,stockRequired:true,verified:true,inventory:[12],stockGaps:Array.from({length:11},(_,i)=>i+1),unconfirmed:[1,2]});
 window.demo.active=false
});
await click('追更墙');
await page.locator('.cover').getByText(/已入库 1 集 · 缺 11 集/).waitFor();
await page.locator('.cover').getByText(/转存任务 · 2 集/).waitFor();
await page.evaluate(()=>window.freeze=true);
await page.locator('#checkMenu summary').click();await click('检查并转存');await page.waitForFunction(()=>window.thaw);
await click('暂停');await page.evaluate(()=>{window.freeze=false;window.thaw()});
await click('继续');await page.waitForFunction(()=>window.sent===2);
await page.waitForFunction(()=>document.querySelector('#controls').hidden);
await page.evaluate(()=>{window.freeze=true;window.thaw=null});
await page.locator('#checkMenu summary').click();await click('检查并转存');await page.waitForFunction(()=>window.thaw);
await click('停止本次任务');await page.evaluate(()=>{window.freeze=false;window.thaw()});
await page.waitForFunction(()=>!document.querySelector('#all').disabled);
assert.strictEqual(await page.evaluate(()=>window.sent),3);
assert(await page.evaluate(()=>!window.demo.active));
await click('资源管理');await page.getByText('批量导入',{exact:true}).click();
await page.getByLabel('批量地址').fill('example.org');await click('开始导入');
await page.locator('#panel strong').filter({hasText:'example.org'}).first().waitFor();
await page.getByLabel('搜索范围').selectOption('example.org');
await page.getByLabel('资源片名').fill('星海');await click('试搜资源');
await page.getByText('星海 - 01 1080P',{exact:false}).first().waitFor();
assert.strictEqual(await page.evaluate(()=>window.siteQuery.host),'example.org');
await page.getByLabel('全局偏好').selectOption('small');await click('保存预设');
assert.strictEqual(await page.evaluate(()=>window.preset),'small');
assert(await page.locator('#panel').evaluate(e=>e.scrollWidth<=e.clientWidth+1));
await click('关闭面板');
await click('订阅番剧');await click('周三');
assert.strictEqual(await page.evaluate(()=>window.searchArgs.provider),'bgm');
assert.strictEqual(await page.locator('.discoverTile').count(),1);
assert(await page.locator('#panel').evaluate(e=>e.scrollWidth<=e.clientWidth+1));
await page.locator('.discoverBox summary').click();await page.getByText(/公开番剧简介/).waitFor();
await click('追番 星海');await page.waitForFunction(()=>window.followed?.length===1);
await page.getByLabel('搜索公开番剧').fill('雪女');await page.locator('.discoverTools button').first().click();
await click('追番 雪女');await page.waitForFunction(()=>window.followed?.length===2);
assert.deepStrictEqual(await page.evaluate(()=>window.followed),['3887','4110']);
assert.strictEqual(await page.evaluate(()=>window.searchArgs.query),'雪女');
await page.getByLabel('搜索公开番剧').fill('长列表');await page.locator('.discoverTools button').first().click();
await page.getByRole('button',{name:'收起番剧结果 · 101'}).waitFor();
assert.strictEqual(await page.locator('.discoverTile').count(),width===360?6:12);
await click('下一页');await click('收起番剧结果 · 101');
assert.strictEqual(await page.locator('.discoverTile').count(),0);
await click('展开番剧结果 · 101');
await page.getByLabel('番剧结果页码').selectOption(width===360?'16':'8');
assert.strictEqual(await page.locator('.discoverTile').count(),5);
assert(await page.locator('#panel').evaluate(e=>e.scrollWidth<=e.clientWidth+1));
await page.locator('#panelClose').click();assert.strictEqual(await page.locator('#account').count(),0);
await page.locator('#preferences').click();await click('选择保存位置');await click('115 自动改名 · 设置');
await page.getByText('试试看文件会改成什么名字').click();await click('预览改名');await page.getByText('示例 S01E08 1080p.mkv').waitFor();
await click('保存并开启自动改名');assert((await page.textContent('#panelError')).includes('监控'));
await page.locator('#panelBody input[type=checkbox]').check();await click('保存并开启自动改名');
if(width===360){
 await page.evaluate(()=>{window.batches=[];window.large=true});
 await click('任务中心');await click('全选筛选结果');await page.getByText('已选 515 / 515',{exact:true}).waitFor();
 await click('核对所选');await page.waitForFunction(()=>window.finishBatch);
 await click('停止后续批次');await page.evaluate(()=>window.finishBatch());
 await page.getByText(/未执行 507 项/).waitFor();
 assert.deepStrictEqual(await page.evaluate(()=>window.batches),[8]);
 await click('追更墙');await page.evaluate(()=>window.large=false)
}
// 每组模拟数据切换前让任务列表的 10 秒缓存过期。
const switchTasks=many=>page.evaluate(flag=>{
 const now=Date.now;Date.now=()=>now()+11000;window.many=flag
},many);
await switchTasks(true);
await click('任务中心');await click('全选本页');
assert.strictEqual(await page.locator('.taskRow input:checked').count(),10);
await click('反选本页');assert.strictEqual(await page.locator('.taskRow input:checked').count(),0);
await click('全选筛选结果');await click('删除所选');await click('取消');
assert(!await page.evaluate(()=>window.removedJobs));
await click('删除所选');await click('确认删除记录');assert(!await page.evaluate(()=>window.removedJobs));
await page.getByLabel(/停止跟踪 1 条/).check();await click('确认删除记录');
await page.waitForFunction(()=>window.removedJobs?.ids.length===32);
await click('全选筛选结果');await page.getByLabel('任务页码').selectOption('30');await page.getByText('31–32 / 32',{exact:true}).waitFor();await page.getByText('已选 32 / 32',{exact:true}).waitFor();
await click('清空选择');await click('只选失败');await page.getByText('已选 2 / 32',{exact:true}).waitFor();
assert.strictEqual(await page.locator('.taskRow input:checked').count(),1);
await click('追更墙');await switchTasks(false);
await click('任务中心');await page.getByText('下载失败',{exact:true}).waitFor();
await page.locator('#secondary input[type=checkbox]').check();await click('换源补集');
assert(!await page.evaluate(()=>window.changed));await click('换源补集');
await page.waitForFunction(()=>window.changed==='alternate');await click('追更墙');
assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
await page.evaluate(()=>{
 const s=window.demo,ids=Array.from({length:53},(_,i)=>'archive'+i);
 Object.assign(s,{mode:'archived',counts:{archived:53,all:0},wallCount:53,wallIds:ids,
  wall:ids.slice(0,24).map(id=>({...s.wall[0],id,name:id,season:1,archived:true}))});
 return document.querySelector('#refresh').onclick()
});
await click('追更墙');
await page.getByRole('button',{name:'已归档 53',pressed:true}).waitFor();
for(const confirm of [false,true]){
 await click('批量管理');await click('全选筛选结果');await click('删除所选');
 await page.getByText('将删除 53 部',{exact:true}).waitFor();
 assert(await page.evaluate(()=>document.querySelector('#panelBody').scrollWidth<=innerWidth));
 if(!confirm){await click('取消');assert(!await page.evaluate(()=>window.deleted))}
 else await click('确认删除 53 部')
}
const removed=await page.evaluate(()=>window.deleted);
assert.deepStrictEqual(removed.ids,Array.from({length:53},(_,i)=>'archive'+i));
assert.strictEqual(removed.mode,'archived');assert.strictEqual(removed.token,'archive-preview');
await click('我的订阅');await click('移除');await click('确认移除');await click('查看设置步骤');
assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));assert.deepStrictEqual(errors,[]);console.log(width,'OK')
}
}finally{await b.close()}
})().catch(e=>{console.error(e);process.exitCode=1})
