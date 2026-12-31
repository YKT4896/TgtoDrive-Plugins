(()=>{
const $=id=>TTD.root.querySelector('#'+id), main=TTD.root.querySelector('main');
let state, logs='wall', draft, apiResult, scanning=false, chaseFilter='all', chaseData=null;
const feedResults=new Map(),seenAlerts=new Set();
let rememberTimer,restorePage,refreshTimer,guardTimer,waiting=0,loading=false;
const inventoryPath='TTD 左侧「影视发现 → 库存管理 → 添加服务器」';
function inventoryHelp(host){
 const steps=el(host,'ol');
 for(const t of [inventoryPath+'，填写 Emby 地址和 API Key。','测试连接，选择媒体库，配对两端 STRM 路径，点击「保存并同步」。','等同步完成，回到「番剧追更 → 设置 → 核对库存」，选择服务器并点「重新核对」。'])el(steps,'li',t);
 note('看到已核实的季数后，打开番剧详情查看缺集。115 影视整理的入库通知单独配置。没有库存仍能追新。',host)
}
const needsStatus=Array.from(main.querySelectorAll('header button:not(#settings),#guide button,#scheduleToggle,nav button:not(#refresh):not([disabled]),#filters input,#filters select,#density'));
for(const b of needsStatus)b.disabled=true;
function safePoster(url){return /^https:\/\/lain\.bgm\.tv\/(?:r\/[1-9][0-9]{1,3}\/)?pic\/cover\/[\w/-]+\.(jpg|jpeg|png|webp)$/i.test(url||"")||/^https:\/\/mikanani\.me\/images\/Bangumi\/[\w/-]+\.(jpg|jpeg|png|webp)$/i.test(url||'')}
function snapshot(){
 const wall=state.wall.slice(0,24).map(x=>[String(x.name).slice(0,72),Number(x.season)||1,Number(x.latest)||0]);
 return {page:state.page||0,mode:state.mode||'all',y:window.scrollY,wall,at:state.snapshotTime,total:state.totalShows||0}
}
function cachedView(cache){
 if(!cache||!Array.isArray(cache.wall)||!cache.wall.length||!Number.isFinite(cache.at))return;
 $('summary').textContent='上次查看 · '+relative(cache.at)+' · '+cache.total+' 部番剧';
 const list=$('list');list.replaceChildren();
 for(const row of cache.wall.slice(0,24)){
  if(!Array.isArray(row))continue;
  const card=el(list,'article','','showCard');
  el(card,'strong',row[0]);note('第 '+row[1]+' 季 · '+(row[2]?'更新至 '+row[2]+' 集':'等待更新'),card)
 }
}
function rememberPosition(){
 if(secondary||!TTD.setState||!state||logs!=='wall')return;
 clearTimeout(rememberTimer);
 rememberTimer=setTimeout(async()=>{
  try{await TTD.setState(snapshot())}catch{}
 },180)
}
window.addEventListener('scroll',rememberPosition,{passive:true});
for(const [id,path] of Object.entries({
 wall:'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z',
 subs:'M5 3h14v18l-7-5-7 5z',
 refill:'M4 4h16v16H4z M7 12h10 M12 7v10',
 tasks:'M3 5l2 2 4-4 M12 6h9 M3 13l2 2 4-4 M12 14h9 M12 20h9',
 logs:'M5 3h14v18H5z M9 8h6 M9 12h6 M9 16h4',
 chase:'M4 6h16 M4 12h10 M4 18h13',
 calendar:'M3 5h18v16H3z M3 10h18 M8 3v4 M16 3v4 M8 15h2'
})){
 const svg=document.createElementNS('http://www.w3.org/2000/svg','svg');
 svg.setAttribute('viewBox','0 0 24 24');svg.setAttribute('aria-hidden','true');
 const line=document.createElementNS(svg.namespaceURI,'path');line.setAttribute('d',path);svg.append(line);$(id).prepend(svg)
}
function signal(id,text,tone='idle'){
 const node=$(id);node.textContent=text;node.dataset.tone=tone;
}
$('health').append($('signals'),$('stockNote'),$('locations'));
$('discover').onclick=()=>discoverShows();
$('preferences').onclick=()=>setup();
$('quickCheck').onclick=()=>$(state.active&&state.connected?'sendNow':'all').click();
$('forceCheck').onclick=()=>checkNow(state.cards.filter(x=>x.enabled&&!x.waitingSite),$('forceCheck'),undefined,false,[],false,true);
$('checkMenu').addEventListener('click',e=>{if(e.target.tagName==='BUTTON')$('checkMenu').open=false});
document.addEventListener('click',e=>{for(const id of ['health','checkMenu'])if(!$(id).contains(e.target))$(id).open=false});
function signals(){
 if(!state)return;
 const feeds=state.cards.filter(c=>c.enabled&&!c.waitingSite);
 const results=feeds.map(c=>feedResults.get(c.id)||{status:c.error||c.failedSites?.length?'失败':c.checked?'通过':'未检查',detail:c.error||(c.failedSites?.length?c.name+' · 部分来源异常，继续使用可用来源':'')});
 const bad=results.filter(r=>r.status==='失败'),ok=results.filter(r=>r.status==='通过').length;
 const api=state.connected?apiResult:null,pass=api?.status==='通过',fail=api?.status==='失败';
 signal('rssSignal',!feeds.length?(state.cards.length?'订阅 已暂停':'订阅 未添加'):bad.length?'订阅 '+bad.length+' 个异常':ok===feeds.length?'订阅 上次正常':ok?'订阅 '+ok+'/'+feeds.length+' 正常':'订阅 待检查',bad.length?'bad':ok===feeds.length&&ok?'ok':'idle');
 signal('apiSignal',!state.connected?'本体 未连接':pass?'本体 已连通':fail?'本体 连接失败':api?'本体 未验证':'本体 已配置',pass?'ok':fail?'bad':'idle');
 const disks=selectedDisks(api?.targets||[]);
 const targets=[...new Set([...disks,...state.shares])];
 const paths=$('locations');paths.replaceChildren();
 if(pass){
  for(const id of targets){
   const d=api.targets?.find(x=>x.id===id);
   el(paths,'div',(disks.includes(id)?'磁链':'分享')+' · '+drive(id)+'　'+locationText(d));
  }
  if(!disks.length)el(paths,'div','请在「保存位置」选择磁链网盘。');
 }
 const invalid=api?.targets?.filter(d=>targets.includes(d.id)&&!d.ready)||[];
 signal('saveSignal',state.control?.auto===false||state.control?.checksOff?'定时已暂停':state.active?'自动转存 已开':'自动转存 已关',state.active?'ok':'idle');
 signal('fillSignal',state.autoFill?'补全已播 已开':state.fillGaps?'自动补缺 已开':'自动补缺 已关',state.autoFill||state.fillGaps?'ok':'idle');
 const problems=[];
 const counts=state.tasks?.counts||{};
 $('sourceBatch').hidden=logs!==false||state.cards.filter(c=>!c.manual).length<2;

 $('setup').textContent=state.cards.length?'追更设置':'新手设置';
 $('rssSignal').hidden=false;
 if(state.stageError)problems.unshift(state.stageError);
 else if(state.stageFeeds)problems.unshift('115 有未提交任务');
 if(state.pollError)problems.push(state.pollError);
 const pending=Object.entries(counts).reduce((n,[k,v])=>n+(['已入库','已归档','已换源','已忽略'].includes(k)?0:v),0);
 $('tasks').hidden=false;
 $('tasks').setAttribute('aria-label',pending?'任务中心 · '+pending:'任务中心');
 $('tasks').dataset.count=pending?String(Math.min(99,pending)):'';
 $('wall').classList.toggle('updated',!!state.todayCount);
 if(state.savePath)el(paths,'div','115 存放路径 · '+state.savePath.path+(state.savePath.rename?'（转存后改名）':'（不改名直送）'));
 else if(state.stage?.enabled)el(paths,'div','115 自动改名 · '+state.stage.stage.path+' → '+state.stage.target.path);
 else if(disks.includes('115'))btn(paths,'115 直转 · 未启用暂存，点此设置',stagePanel);
 const issue=state.tasks?.rows?.find(x=>x[2]&&!x[2].startsWith('等待'));
 if(issue)problems.push(issue[1]+' · '+issue[2]);
 if(fail)problems.push(api.detail);
 if(bad.length)problems.push(bad[0].detail||'订阅读取失败，请测试连接。');
 if(invalid.length)problems.push(invalid.map(d=>drive(d.id)).join('、')+' 未配置，请在影视探索中设置目录。');
 if(!state.connected&&feeds.length)problems.push('仅查看更新无需令牌。要转存，请在「设置」填写 OpenAPI 令牌。');
 else if(pass&&!targets.length)problems.push('请在保存位置中选择网盘。');
 else if(state.active&&pass&&!api.targets?.length)problems.push('本体可访问，但未返回网盘配置。请打开保存位置核对目录。');
 const health=$('healthText');
 const warn=problems.length||state.counts?.stockAlarms||state.drivePauses?.length;
 health.dataset.tone=warn?'bad':pass?'ok':'idle';
 health.textContent=(warn?'需核对':state.control?.auto===false?'后台已关闭':pass?'运行正常':state.connected?'本体已配置':'待配置')+(state.nextCheck&&!state.control?.checksOff&&state.control?.auto!==false?' · '+when(state.nextCheck):'');
 clearTimeout(guardTimer);
 const pauses=(state.drivePauses||[]).filter(x=>x.manual||x.until>Date.now()/1000);
 const limited=pauses.some(x=>x.provider==='115');
 const due=pauses.filter(x=>!x.manual).map(x=>x.until);
 if(due.length)guardTimer=setTimeout(signals,Math.min(2147483000,Math.max(100,Math.min(...due)*1000-Date.now()+100)));
 for(const x of pauses)problems.unshift(drive(x.provider)+(x.manual?'已暂停，请先在网盘完成安全验证':'请求受限，已暂停 · '+when(x.until)+' 后可重试'));
 const box=$('issue');box.replaceChildren();box.hidden=!problems.length;
 if(problems.length){
  const [main,...more]=[...new Set(problems)];
  el(box,'div',main);
  const pendingFeeds=state.cards.filter(c=>c.resumeQueue&&c.enabled&&!c.waitingSite);
  if(state.stageFeeds&&!limited){
   const hint=['paused','stopped'].includes(state.control?.mode)?'原计划已暂停，请继续或停止':state.stageRetryManual?'请先检查 TTD 授权和 115 登录':state.stageRetryAt!=null&&state.control?.auto!==false?(state.stageRetryAt>Date.now()/1000?'预计重试 '+when(state.stageRetryAt):'等待下次调度'):'等待手动重试';
   el(box,'div',state.stageFeeds+' 个订阅待续传 · '+hint)
  }
  const actions=el(box,'div','','tools');
  for(const x of pauses.filter(x=>x.manual)){
   btn(actions,'已完成验证，恢复'+drive(x.provider),async e=>{
    const r=await invoke('control',{op:'drive_resume',provider:x.provider,confirmed:true},e.currentTarget);
    if(r){state.drivePauses=r.drivePauses;signals();activity('已更新保护状态，受理结果不明的任务仍需核对')}
   })
  }
  if(!limited&&pendingFeeds.length)btn(actions,'立即重试',e=>checkNow(pendingFeeds,e.currentTarget,undefined,true));
  if(!limited&&state.stageError&&!/授权|登录|凭据/.test(state.stageError))btn(actions,'检查 115 目录',stagePanel);
  if(fail||!state.connected||state.stageRetryManual)btn(actions,'前往设置',openSettings);
  if(more.length){
   const details=el(box,'details');el(details,'summary','其他提示（'+more.length+'）');
   for(const text of more)el(details,'div',text);
   if(bad.length)btn(details,'重新测试',()=>$('test').click());
   if(state.pollError||pending)btn(details,'查看任务',()=>tasksPanel())
  }else if(bad.length)btn(actions,'重新测试',()=>$('test').click());
  else if(state.pollError||pending)btn(actions,'查看任务',()=>tasksPanel());
  if(pass&&(!targets.length||invalid.length))btn(actions,'选择目录',wizard)
 }
}
async function verifyAPI(quick=false){
 apiResult=null;signals();
 if(!state?.connected)return;
 try{apiResult=await requestAction('probe',{api:true,quick})}
 catch{apiResult={status:'未验证'}}
 signals()
}
const theme=t=>main.classList.toggle('dark',t==='dark');
theme(TTD.theme);TTD.onThemeChange(theme);
const drive=k=>({none:'未选择',guangya:'光鸭','115':'115 网盘','123':'123 云盘'})[k]||k;
function el(parent,tag,text='',cls=''){
 const e=document.createElement(tag);e.textContent=text;e.className=cls;parent.append(e);return e;
}
function btn(parent,text,fn,cls=''){
 const b=el(parent,'button',text,cls);b.type='button';b.onclick=fn;return b;
}
// 页面请求串行，同一读取尚未完成时复用结果，写操作不自动重放。
let pendingCall=null,queuedCalls=0,revision=0;
const recentReads=new Map(),inProgress=new Map();
let secondary='',subQuery='',lastStock=0;
const positions=new Map();
let taskDirty=false;
let taskSize=10,taskView=[],subPage=0,subFilter='',calendarToday=true;
function switchPage(next){
 clearTimeout(timer);clearTimeout(rememberTimer);++finding;
 const previous=secondary||logs;
 positions.set(previous,window.scrollY);
 if(!logs)subQuery=$('find').value;
 secondary=['tasks','calendar'].includes(next)?next:'';
 if(!secondary)logs=next;
 if(!logs)$('find').value=subQuery;
 $('secondary').replaceChildren();
 if(state)render(state);
 refreshAfterTasks();
 window.scrollTo(0,positions.get(next)||0)
}
function mark(node,color){
 node.classList.add('dot');node.dataset.color=color;return node
}
let lastActivity=Date.now(),lastNotice=0,activityTimer;
function userActivity(){
 lastActivity=Date.now();
 if(lastActivity-lastNotice<25000||document.hidden)return;
 clearTimeout(activityTimer);
 activityTimer=setTimeout(()=>{
  if(!queuedCalls&&!scanning&&!document.hidden&&Date.now()-lastNotice>=25000)
   requestAction('control',{op:'status'}).catch(()=>{})
 },250)
}
for(const name of ['pointerdown','keydown','wheel'])TTD.root.addEventListener(name,userActivity,{passive:true,capture:true});
document.addEventListener('visibilitychange',()=>{if(!document.hidden)userActivity()});
function requestAction(action,payload={}){
 const read=(action==='control'&&payload.op==='status')||['status','wall_page','task_list','browse','probe','calendar','show_info','libraries','log','chase_log'].includes(action)||(action==='sites'&&payload.op==='list')||(action==='workspace'&&payload.op==='show');
 const key=read?JSON.stringify([action,payload]):null;
 if(!read){
  revision++;recentReads.clear();
  if(!['control','scan','discover','verify_stock'].includes(action))lastStock=0
 }
 const generation=revision,token=generation+':'+key;
 const ttl=action==='calendar'?60000:action==='task_list'&&!payload.compact?10000:0;
 if(ttl&&recentReads.get(key)?.until>Date.now())return Promise.resolve(recentReads.get(key).value);
 if(key&&inProgress.has(token))return inProgress.get(token);
 const prior=pendingCall?.promise;
 const item={key};queuedCalls++;
 item.promise=(prior?prior.catch(()=>{}):Promise.resolve()).then(async()=>{
  // 首页刷新有自己的退避。其他只读请求仅在宿主明确拒绝执行时短暂重试。
  const delays=key&&action!=='status'?[350,850]:[];
  for(let n=0;;n++){
   if(action==='calendar'&&secondary!=='calendar'||action==='task_list'&&!payload.sid&&secondary!=='tasks')return;
   if(action==='wall_page'&&payload.op==='view'&&(secondary||logs!=='wall'||payload.query!==$('find').value.trim()))return;
   try{
    const attention=!document.hidden&&Date.now()-lastActivity<60000&&Date.now()-lastNotice>=25000;
    const value=await TTD.call(action,attention?{...payload,_foreground:true}:payload);
    if(attention)lastNotice=Date.now();
    if(ttl&&generation===revision&&value&&!value.problem){
     if(recentReads.size>=12)recentReads.delete(recentReads.keys().next().value);
     recentReads.set(key,{until:Date.now()+ttl,value})
    }
    return value
   }
   catch(e){
    if(e.code!=='PLUGIN_BUSY'||n>=delays.length||document.hidden)throw e;
    await new Promise(resolve=>setTimeout(resolve,delays[n]))
   }
  }
 }).finally(()=>{
  if(key)inProgress.delete(token);queuedCalls--;if(pendingCall===item)pendingCall=null
 });
 if(key)inProgress.set(token,item.promise);pendingCall=item;return item.promise
}
async function invoke(action,payload={},button){
 const err=$('panel').open?$('panelError'):$('dialogtitle').closest('dialog').open?$('warning'):$('error');
 err.textContent='';if(button){button.disabled=true;button.setAttribute('aria-busy','true')}
 try{const result=await requestAction(action,payload);if(result?.problem){
   if(result.drivePauses&&state){state.drivePauses=result.drivePauses;signals()}
   err.textContent=result.problem;return
  }return result}
 catch(e){
  if(e.code==='PLUGIN_BUSY'){
   if(action==='status'&&button===$('refresh'))return {busy:true};
   err.textContent='TTD 正忙，本次操作未执行。已保留当前页面，请稍后重试。';
   return
  }
  if(action==='submit_scan'&&(e.code==='PLUGIN_TIMEOUT'||/页面动作失败/.test(e.message||''))){
   err.textContent='本次转存未收到回执，请先到任务中心核对。已受理的任务将保留，勿重复提交。';return
  }
  err.textContent=e.code==='PLUGIN_TIMEOUT'?'页面操作超时，请查看任务记录后再操作。':e.message||'暂时无法操作，请稍后再试。'
 }
 finally{if(button){button.disabled=false;button.removeAttribute('aria-busy')}}
}
const dialog=TTD.root.querySelector('dialog');
function reset(){draft=null;$('sample').replaceChildren();$('single').replaceChildren();$('warning').textContent='';$('confirm').textContent='预览内容'}
async function check(parent,name,args){
 const row=el(parent,'div','','probe');el(row,'b',name);
 const result=el(row,'span','测试中…','muted');
 try{
  const r=await requestAction('probe',args);
  result.className=r.status==='通过'?'ok':r.status==='失败'?'warn':'muted';
  result.textContent=r.status+(r.ms==null?'':' · '+r.ms+' ms');
  el(row,'p',r.detail);
  if(args.api)apiResult=r;else if(args.id)feedResults.set(args.id,r);signals();
 }catch(e){
  result.className='warn';result.textContent=e.code==='PLUGIN_BUSY'?'任务运行中，稍后再试':'测试未完成，请刷新后重试';
  if(args.api)apiResult={status:'未验证'};else if(args.id)feedResults.set(args.id,{status:'未验证'});signals();
 }
}
$('tryUrl').onclick=async()=>{
 if(!$('url').reportValidity())return;
 $('single').replaceChildren();$('tryUrl').disabled=true;
 try{await check($('single'),'订阅地址',{url:$('url').value.trim()})}
 finally{$('tryUrl').disabled=false}
};
$('test').onclick=()=>testConnections($('checks'));
async function testConnections(box){
 const b=$('test');box.hidden=false;box.replaceChildren();
 const step=el(box,'p','正在读取订阅设置…','muted');
 b.disabled=true;b.textContent='正在测试…';
 try{
  const current=await invoke('status');
  if(!current){step.textContent='未能读取设置，请等当前任务结束后重试';return}
  step.remove();
  state={...state,cards:current.cards,connected:current.connected,active:current.active,targets:current.targets,autoDisk:current.autoDisk,pinned:current.pinned,target:current.target,shares:current.shares,autoFill:current.autoFill};
  const output=box===$('checks')?el(box,'details'):box;
  const heading=output!==box?el(output,'summary','正在测试本体接口…'):null;
  await check(output,'TgtoDrive 接口',{api:true});
  if(box!==$('checks'))return current;
  heading.textContent='本体测试完成，展开查看详情';
  if(state.connected)btn(output,'测试蜜柑公开 RSS',async e=>{const r=await invoke('proxy_test',{},e.currentTarget);if(r)note(r.text,box)});
  btn(output,'收起结果',()=>{box.hidden=true});
 }finally{b.disabled=false;b.textContent='测试连接'}
};
function discoverShows(initial=''){
 showPanel('订阅番剧');panel.classList.add('wide','subscribe');
 const tools=el(body,'div','','tools discoverTools');
 const field=el(tools,'input');field.type='search';field.maxLength=60;
 field.placeholder='输入片名，搜索新番或旧番';field.setAttribute('aria-label','搜索公开番剧');
 const search=btn(tools,'搜索',()=>load(field.value.trim()),'primary');
 const back=btn(tools,'新番日历',()=>{field.value=quarter.value='';load('')});
 btn(tools,'管理资源站',manageSites);
 const seasons=el(body,'div','','tools');
 const sources=el(seasons,'details');el(sources,'summary','资料来源');
 const provider=choice(sources,'番剧资料',[['bgm','Bangumi'],['mikan','蜜柑']],'bgm');
 provider.onchange=()=>load(field.value.trim());
 const year=new Date().getFullYear();
 const quarter=choice(seasons,'季度',[['','本季'],...Array.from({length:year-2013},(_,n)=>['秋','夏','春','冬'].map(s=>[String(year+1-n)+s,year+1-n+' 年 · '+s+'季'])).flat()]);
 quarter.onchange=()=>{field.value='';load('')};
 const startMode=choice(seasons,'订阅起点',[['new','仅追后续更新'],['fill','追新并提示手动补齐'],['custom','指定起始集']]);
 const startAt=input('从第几集开始',1,'number',seasons);
 startAt.min=1;startAt.max=999;startAt.parentElement.hidden=true;
 startMode.onchange=()=>{startAt.parentElement.hidden=startMode.value!=='custom'};
 note('默认以首次核实的库存和已播进度建立起点。已开启自动补番时仍按补番设置执行。',body);
 const days=el(body,'div','','tools discoverDays');
 const info=el(body,'p','','muted');info.setAttribute('role','status');
 const results=el(body,'div');
 let adding=false;
 field.onkeydown=e=>{if(e.key==='Enter'&&!e.isComposing){e.preventDefault();search.click()}};
 async function load(query){
  if(adding||search.disabled)return;
  days.replaceChildren();quarter.parentElement.hidden=!!query;days.hidden=!!query;info.textContent=query?'正在搜索…':'正在读取新番日历…';
  search.disabled=back.disabled=provider.disabled=quarter.disabled=true;
  results.replaceChildren();
  const finish=elapsed(info,query?'正在搜索「'+query+'」':'正在读取新番日历',()=>panel.open&&body.contains(info));
  const data=await invoke('browse',{provider:provider.value,query,quarter:query?'':quarter.value});
  finish();
  search.disabled=back.disabled=provider.disabled=quarter.disabled=false;
  if(!panel.open||!body.contains(results))return;
  if(!data){
   info.textContent=query?'本次搜索未完成，可重试或切换资料来源。':'日历读取失败，可重试或切换资料来源。';
   btn(info,'重试',()=>load(field.value.trim()));return
  }
  const items=data.items||[];
  function draw(day){
   for(const b of days.children)b.setAttribute('aria-pressed',String(b.dataset.day===day));
   const rows=items.filter(x=>!day||(x.weekday||'待定').replace('天','日')===day);
   info.textContent=[data.warning,rows.length?rows.length+' 部 · '+(state.siteCount?'点海报看简介，点＋追番':'可先浏览，追番前请添加资源站'):'没有找到番剧，试试简称或其他译名'].filter(Boolean).join(' · ');
   results.replaceChildren();
   pageList(results,rows,matchMedia('(max-width:640px)').matches?6:12,(grid,slice)=>{
   for(const x of slice){
    const box=el(grid,'div','','discoverBox');
    const cover=btn(box,'',()=>{more.open=!more.open},'discoverTile');
    cover.setAttribute('aria-label','简介 '+x.name);
    const tile=btn(box,'',async()=>{
     if(adding||x.status)return;
     if(!state.siteCount){manageSites();return}
     adding=true;quarter.disabled=search.disabled=back.disabled=tile.disabled=true;tag.textContent='保存中…';
     try{
      const r=await invoke('follow_show',{mid:x.mid,quick:true,mode:state.mode,startAt:startMode.value==='custom'?+startAt.value:null,manualFill:startMode.value==='fill'});
      if(!r){tag.textContent='重试追番';tile.disabled=false;return}
      x.status='已追番';tag.textContent=x.status;tile.setAttribute('aria-label',x.status+' '+x.name);
      if(r.view)render(r.view);
      info.textContent='《'+x.name+'》'+(r.existing?'已在我的订阅中':'已追番，等待定时检查。可在我的订阅中立即同步。');
     }finally{adding=provider.disabled=quarter.disabled=search.disabled=back.disabled=false}
    },'followButton');
    tile.disabled=!!x.status;tile.setAttribute('aria-label',(x.status||'追番')+' '+x.name);
    const art=el(cover,'span',x.name.slice(0,2),'discoverArt');
    if(safePoster(x.poster)){
     const img=el(art,'img');img.alt='';img.loading='lazy';img.referrerPolicy='no-referrer';img.onerror=()=>{
      const original=x.poster.replace(/\/r\/[1-9][0-9]{1,3}\/pic\/cover\//,'/pic/cover/');
      if(original!==x.poster&&img.src!==original){img.src=original;return}
      img.remove()
     };img.src=x.poster
    }
    el(cover,'strong',x.name);
    const tag=el(tile,'span',x.status||(state.siteCount?'＋ 追番':'添加资源站'),'discoverTag');
    if(x.weekday||x.score)el(art,'small',[x.weekday,x.score&&'★ '+x.score].filter(Boolean).join(' · '));
    const more=el(box,'details');el(more,'summary','简介');
    more.ontoggle=async()=>{
     if(!more.open||more.dataset.loaded)return;
     more.dataset.loaded='1';const desc=el(more,'p','读取中…','muted');
     const r=await invoke('show_info',{mid:x.mid});
     if(!r){delete more.dataset.loaded;desc.remove();return}
     desc.textContent=[r.warning,r.original,r.score&&'评分 '+r.score,r.start,r.total&&'共 '+r.total+' 集',r.description].filter(Boolean).join(' · ')||'暂无简介';
     if(!body.contains(more))return;
     for(const row of r.related||[])btn(more,row.relation+' · '+row.name,()=>{field.value=row.name;load(row.name)})
    }
   }
   },'番剧结果','discoverGrid')
  }
  if(!query)for(const day of ['','星期一','星期二','星期三','星期四','星期五','星期六','星期日','待定']){
   const b=btn(days,day?day.replace('星期','周'):'全部',()=>{if(!adding)draw(day)});b.dataset.day=day
  }
  draw('')
 }
 if(typeof initial==='string')field.value=initial;
 load(field.value)
}
function open(){reset();dialog.showModal();$('url').focus()}
const panel=$('panel'),body=$('panelBody');
function refreshAfterTasks(){
 if(!taskDirty||secondary==='tasks'||panel.open)return;
 taskDirty=false;
 invoke('status',{mode:state.mode,page:state.page,query:state.query}).then(s=>{if(s)render(s);else taskDirty=true})
}
panel.addEventListener('close',refreshAfterTasks);
let dirty=false;
body.addEventListener('input',e=>{
 if(e.target.closest('.seasonForm,.batchPreferences'))dirty=true
});
function canLeave(){
 if(!dirty)return true;
 dirty=false;$('panelError').textContent='偏好尚未保存，再次点击将放弃本次修改。';return false
}
panel.oncancel=e=>{if(!canLeave())e.preventDefault()};
function showPanel(title){
 dirty=false;
 panel.classList.remove('wide','detail','subscribe');panel.scrollTop=0;
 $('panelTop').hidden=true;
 $('panelTitle').textContent=title;body.replaceChildren();$('panelError').textContent='';
 if(!panel.open)panel.showModal();
}
$('panelClose').onclick=()=>{if(canLeave())panel.close()};
function input(label,value='',type='text',parent=body){
 const wrap=el(parent,'label',label),field=el(wrap,'input');field.type=type;
 if(type==='checkbox')field.checked=!!value;else field.value=value;
 field.autocomplete='off';return field;
}
$('toTop').onclick=()=>window.scrollTo(0,0);
function topButton(){$('toTop').hidden=window.scrollY<Math.min(480,innerHeight*.75)}
window.addEventListener('scroll',topButton,{passive:true});
window.addEventListener('resize',topButton);
$('panelTop').onclick=()=>{panel.scrollTop=0};
panel.addEventListener('scroll',()=>{$('panelTop').hidden=panel.scrollTop<240},{passive:true});
// 只挂载当前页。选择和筛选数据保留在列表外，收起不清空。
function pageList(host,rows,size,draw,label='结果',css='',initial=0){
 const top=el(host,'div','','tools pages localPager');
 const target=el(host,'div','',css),bottom=el(host,'div','','tools pages localPager');
 let page=0,folded=false;
 const pages=Math.ceil(rows.length/size);
 function show(next,move=false){
  page=next;top.replaceChildren();bottom.replaceChildren();target.replaceChildren();
  top.hidden=rows.length<2;bottom.hidden=folded||pages<2;target.hidden=folded;
  if(rows.length>1){
   const fold=btn(top,(folded?'展开':'收起')+label+' · '+rows.length,()=>{folded=!folded;show(page,true)});
   fold.setAttribute('aria-expanded',String(!folded))
  }
  if(!folded){
   if(pages>1){
    const nav=bar=>{
     btn(bar,'上一页',()=>show(page-1,true)).disabled=!page;
     const jump=el(bar,'select');jump.setAttribute('aria-label',label+'页码');
     for(let i=0;i<pages;i++)el(jump,'option',(i+1)+' / '+pages).value=i;
     jump.value=page;jump.onchange=()=>show(+jump.value,true);
     btn(bar,'下一页',()=>show(page+1,true)).disabled=page+1===pages
    };
    nav(top);nav(bottom);
    bottom.querySelectorAll('button,select').forEach(b=>b.setAttribute('aria-label','底部'+(b.textContent==='下一页'||b.textContent==='上一页'?b.textContent:'页码')))
   }
   draw(target,rows.slice(page*size,page*size+size),page)
  }
  if(move)top.scrollIntoView({block:'start'})
 }
 show(Math.max(0,Math.min(initial,pages-1)))
}
function pageNodes(host,size,label){
 if(host.children.length<=size)return;
 const nodes=[...host.children],css=host.className;
 host.replaceChildren();host.className='pagedHost';
 pageList(host,nodes,size,(root,page)=>root.append(...page),label,css)
}
function note(text,parent=body){return el(parent,'p',text,'muted')}
async function update(action,payload,e){
 if(action==='batch')Object.assign(payload,{page:state.page,mode:state.mode,query:state.query});
 const s=await invoke(action,payload,e.currentTarget);
 if(s){if(action==='posters')brokenImages.delete(payload.id);panel.close();if(['connect','disconnect'].includes(action))apiResult=null;render(s);if(['connect','disconnect'].includes(action))await verifyAPI();TTD.notify(action==='episode_number'?'已确认，下一次同步时生效':'已更新','success')}
}
function locationText(d){
 return !d?.ready?'目录未配置':d.path&&!/^(?:目录\s*)?\d+$/.test(d.path)?d.path:'已配置，TTD 未返回完整路径';
}
function selectedDisks(drives){
 if(!state.autoDisk)return state.targets||[state.target].filter(x=>x&&x!=='none');
 const ready=drives.filter(x=>x.ready);
 return ready.length===1&&(!state.pinned||state.pinned===ready[0].id)?[ready[0].id]:[];
}
$('sourceBatch').onclick=()=>{
 showPanel('批量管理订阅');
 note('仅修改侧栏添加的订阅。设置中的 RSS 请到设置修改。');
 const tools=el(body,'div','','tools'),count=el(tools,'strong');
 const list=el(body,'div','','batchList');
 const rows=state.cards.filter(c=>!c.manual).map(c=>[c,input(c.name+(c.enabled?' · 追更中':' · 已暂停'),false,'checkbox',list)]);
 const refresh=()=>count.textContent='已选 '+rows.filter(([,b])=>b.checked).length+' / '+rows.length;
 shiftRange(rows.map(([,b])=>b),refresh);
 for(const [t,match] of [['只选启用',c=>c.enabled],['只选暂停',c=>!c.enabled],['只选异常',c=>c.error]])
  btn(tools,t,()=>{for(const [c,b] of rows)b.checked=!!match(c);refresh()});
 for(const [title,fn] of [['全选',()=>true],['反选',b=>!b.checked],['清空选择',()=>false]]){
  btn(tools,title,()=>{for(const [,b] of rows)b.checked=fn(b);refresh()})
 }
 tools.classList.add('stickyTools');body.append(tools);refresh();
 btn(tools,'批量设置筛选',()=>{
  const ids=rows.filter(([,b])=>b.checked).map(([c])=>c.id);
  if(!ids.length){$('panelError').textContent='请先选择订阅';return}
  editRules({ids,name:'所选 '+ids.length+' 条订阅'})
 });
 for(const [title,enabled] of [['暂停所选',false],['恢复所选',true]])btn(tools,title,e=>{
  const ids=rows.filter(([c,b])=>b.checked&&c.enabled!==enabled).map(([c])=>c.id);
  if(!ids.length){$('panelError').textContent='没有需要更改的订阅';return}
  update('source_batch',{ids,enabled},e)
 })
};
function shiftRange(fields,refresh){
 let anchor=-1;
 fields.forEach((field,i)=>field.onclick=e=>{
  if(e.shiftKey&&anchor>=0)for(let n=Math.min(anchor,i);n<=Math.max(anchor,i);n++)if(!fields[n].disabled)fields[n].checked=field.checked;
  anchor=i;refresh()
 })
}
const when=t=>new Date(t*1000).toLocaleString('zh-CN',{hour12:false});
function relative(t){
 const minutes=Math.floor((Date.now()/1000-t)/60);
 return minutes<0?when(t):minutes<1?'刚刚':minutes<60?minutes+' 分钟前':minutes<1440?Math.floor(minutes/60)+' 小时前':when(t)
}
async function tasksPanel(offset=0,issues=false,sid="",episodes=[],chosen=new Map(),query='',group=true,summary='',disk='',snapshot=null,origin='',wait=''){
 const returning=!sid&&secondary!=='tasks';
 if(sid)showPanel('本季任务');
 else if(secondary!=='tasks')switchPage('tasks');
 const body=sid?$('panelBody'):$('secondary');
 const present=()=>sid?panel.open:secondary==='tasks';
 if(!sid){
  taskView=[offset,issues,'',[],new Map(),query,group,'',disk,null,origin,wait];
  body.replaceChildren()
 }
 const busy=el(body,'p','正在读取任务…','muted');
 if(sid)panel.classList.add('wide');
 const fetchPage=(i,compact=false)=>invoke('task_list',{offset:i,compact,limit:taskSize,sid,episodes,query,group,drive:disk,origin,wait,issues:issues===true,category:typeof issues==='string'?issues:''});
 const stopClock=elapsed(busy,'正在读取任务',()=>present()&&body.contains(busy));
 const list=snapshot||await fetchPage(offset);
 stopClock();
 if(!body.contains(busy))return;
 if(!list){busy.textContent='暂未读取到任务。';btn(body,'重新读取任务',()=>tasksPanel(offset,issues,sid,episodes,chosen,query,group,summary,disk,null,origin,wait));return}
 busy.remove();
 if(Number.isInteger(list.offset))offset=list.offset;
 const again=async(n=offset,selected=chosen,result='',page=null)=>{
  const y=sid?panel.scrollTop:window.scrollY;
  const expanded=new Set([...body.querySelectorAll('.taskGroup[open]')].map(d=>d.dataset.key));
  await tasksPanel(n,issues,sid,episodes,selected,query,group,result,disk,page,origin,wait);
  if(!present())return;
  if(n===offset)for(const d of body.querySelectorAll('.taskGroup'))if(expanded.has(d.dataset.key))d.open=true;
  if(sid)panel.scrollTop=n===offset?y:0;else window.scrollTo(0,n===offset?y:0)
 };
 if(offset&&!list.rows.length)return again(0,chosen,summary);
 const filters=el(body,'details','','taskFilters');filters.open=!!(query||disk||origin||wait);el(filters,'summary','搜索与筛选'+(query?' · '+query:'')+(disk?' · '+drive(disk):''));
 const controls=el(filters,'div','','tools');
 const search=input('搜索任务',query,'search',controls);search.placeholder='番名、集数或文件名';search.maxLength=100;
 const source=choice(controls,'网盘',[['','全部网盘'],['115','115 网盘'],['123','123 云盘'],['guangya','光鸭']],disk);
 const label=choice(controls,'任务来源',[['','全部来源'],...['手动补番','手动转存','自动追新','自动补番','画质升级','失败重试'].map(k=>[k,k])],origin);
 const duration=choice(controls,'等待时长',[['','不限时长'],['600','至少 10 分钟'],['3600','至少 1 小时'],['21600','至少 6 小时']],wait);
 const resetSearch=()=>tasksPanel(0,issues,sid,episodes,new Map(),search.value.trim(),group,'',source.value,null,label.value,duration.value);
 source.onchange=label.onchange=duration.onchange=resetSearch;
 search.onkeydown=e=>{if(e.key==='Enter')resetSearch()};
 btn(controls,'搜索',resetSearch);
 if(query)btn(controls,'清空搜索',()=>{search.value='';resetSearch()});
 btn(controls,group?'取消分组':'按番剧分组',()=>tasksPanel(0,issues,sid,episodes,chosen,query,!group,'',disk,null,origin,wait));
 const tabs=el(body,'div','','tools taskTabs');
 const groups=[[false,'全部任务'],[true,'需核对 '+list.issues],['queue','待提交'],['working','下载中'],['rename','已下载待改名'],['handoff','待移交'],['organize','整理中'],['sync','等待库存同步'],['library','已入库'],['verify','已提交待核实'],['done','已完成'],['failed','下载失败或缺失'],['organize_failed','整理失败'],['active','进行中'],['paused','已暂停处理'],['stalled','阶段等待过久'],['retained','已保留防重'],['orphan','失去关联'],['hidden','已隐藏']];
 const filterTasks=k=>tasksPanel(0,k,sid,episodes,new Map(),query,group,'',disk,null,origin,wait);
 if(matchMedia('(max-width:640px)').matches){
  const menu=el(tabs,'select');menu.setAttribute('aria-label','任务分类');
  for(const [k,v] of groups)el(menu,'option',v).selected=issues===k;
  menu.onchange=()=>filterTasks(groups[menu.selectedIndex][0])
 }else{
  const primary=[false,'active',true,'done','paused'];
  for(const k of primary)btn(tabs,groups.find(g=>g[0]===k)[1],()=>filterTasks(k)).setAttribute('aria-pressed',String(issues===k));
  const extra=groups.filter(([k])=>!primary.includes(k));
  const menu=el(tabs,'select');menu.setAttribute('aria-label','任务分类');
  el(menu,'option','更多分类').disabled=true;
  for(const [k,v] of extra)el(menu,'option',v);
  menu.selectedIndex=1+extra.findIndex(([k])=>issues===k);
  menu.onchange=()=>filterTasks(extra[menu.selectedIndex-1][0])
 }
 const actions=el(body,'div','','tools');
 if(!sid)btn(actions,'管理缺集',()=>refillPanel());
 btn(actions,'刷新列表',()=>{recentReads.clear();again()});
 btn(actions,'继续处理全部任务',async e=>{
  const b=e.currentTarget;
  if(!b.dataset.ask){b.dataset.ask='1';b.textContent='确认继续全部改名和移交';return}
  const finish=elapsed(b,'核对下载、改名和移交');
  const s=await invoke('task_check',{advance:true},b);
  finish();b.textContent='继续处理全部任务';delete b.dataset.ask;
  if(s){render(s);if(body.contains(b))again()}
 });
 note('翻页保留选择。继续处理会推进所有待改名、移交任务。',filters);
 if(summary)note(summary,body);
 if(!list.rows.length){note('没有匹配的任务',body);return}
 const selector=el(body,'div','','tools selectTools');
 const msg=el(body,'p','','muted');msg.setAttribute('role','status');
 const tools=el(body,'div','','tools stickyTools taskActions');
 const count=el(tools,'strong'),checks=[],buttons=[];
 tools.append(msg);
 let ask='',anchor=-1,working=false,cancel=false;
 const fail=r=>['下载失败','文件缺失'].includes(r.phase);
 const eligible=(r,op)=>{
  if(issues==='retained')return false;
  if(op==='suspend'||op==='proceed')return r.pausable&&!!r.paused===(op==='proceed');
  if(op==='check')return r.checkable;
  if(r.orphan&&!['hide','unhide'].includes(op))return false;
  if(op==='hide')return !r.hidden;
  if(op==='unhide')return r.hidden;
  if(op==='retry'||op==='alternate')return fail(r);
  if(op==='missing')return ['已受理','已移交','已整理，待核实','整理失败','待核对','移交待核对','提交待核对'].includes(r.phase);
  return op==='restore'?r.ignored:!r.ignored
 };
 const stop=btn(tools,'停止后续批次',()=>{cancel=true;msg.textContent='等待本批完成…'});
 function reflect(){
  ask='';msg.textContent='';tools.hidden=false;stop.hidden=!working;
  count.textContent='已选 '+chosen.size+' / '+list.count;
  remove.hidden=working||!chosen.size||issues==='retained';
  release.hidden=working||!chosen.size;
  for(const [r,b] of checks){b.checked=chosen.has(r.id);b.disabled=working}
  for(const [op,b] of buttons)b.hidden=working||![...chosen.values()].some(r=>eligible(r,op));
  for(const parent of [tabs,controls,actions,selector,nav])for(const b of parent.querySelectorAll('button,input,select'))b.disabled=working
 }
 async function select(test){
  working=true;cancel=false;reflect();
  const found=new Map(),seen=new Set();let error='';
  try{
   for(let i=0;i<list.count;){
    msg.textContent='正在读取 '+i+' / '+list.count;
    const page=list.count===list.rows.length?list:await fetchPage(i,true);
    if(cancel||!body.contains(tools)||!present())return;
    if(!page||page.count!==list.count){error='列表发生变化或读取失败，请刷新重选';return}
    if(!page.rows.length){error='列表已变化，请刷新';return}
    i+=page.rows.length;
    for(const r of page.rows){seen.add(r.id);if(test(r))found.set(r.id,r)}
   }
   if(seen.size!==list.count){error='任务有变化，请刷新后重选';return}
   chosen.clear();for(const [k,v] of found)chosen.set(k,v);
   if(!found.size)error='没有符合条件的任务'
  }finally{working=false;reflect();msg.textContent=error}
 }
 for(const [op,title] of [['all','全选本页'],['invert','反选本页'],['clear','清空选择']])
  btn(selector,title,()=>{
   if(op==='clear')chosen.clear();
   else for(const [r,b] of checks)if(!b.disabled)op==='all'||!chosen.has(r.id)?chosen.set(r.id,r):chosen.delete(r.id);
   reflect()
  });
 if(list.count>list.rows.length)btn(selector,'全选筛选结果',()=>select(()=>true));
 btn(selector,'只选需核对',()=>select(r=>r.issue));
 btn(selector,'只选失败',()=>select(fail));
 if(issues==='done')btn(selector,'只选完成超过 30 天',()=>select(r=>r.events?.length&&Date.now()/1000-r.events.at(-1)[0]>=30*86400));
 btn(selector,'核对全部可查记录',async()=>{await select(r=>r.checkable);if(!cancel&&chosen.size&&!msg.textContent&&body.contains(tools))run('check','核对所选')});
 const remove=btn(tools,'删除所选',()=>deletion('keep'),'danger');
 const release=btn(tools,issues==='retained'?'解除所选防重':'删除并允许重新下载',()=>deletion('release'),'danger');
 async function deletion(mode){
  if(working||!chosen.size)return;
  cancel=false;
  working=true;reflect();
  const ids=[...chosen.keys()],plans=[];
  const reset=()=>{working=false;reflect()};
  for(let i=0;i<ids.length;i+=500){
   if(cancel||!present()||!body.contains(tools)){reset();return}
   const part=ids.slice(i,i+500);
   msg.textContent='正在核对所选记录…';
   const plan=await invoke('task_change',{op:'delete',mode,ids:part});msg.textContent='';
   if(!plan){reset();return}
   plans.push({...plan,ids:part})
  }
  if(cancel||!present()||!body.contains(tools)){reset();return}
  stop.hidden=true;
  const total=k=>plans.reduce((n,x)=>n+x[k],0);
  const box=el(tools,'div','','deletePlan');
  el(box,'strong',issues==='retained'?'将解除 '+total('count')+' 条防重标记':'将删除 '+total('count')+' 条记录 · 保护 '+total('protected')+' 条在途任务');
  note('不删除网盘文件，不撤回网盘下载。'+(mode==='keep'?'保留防重，即使库存确认缺集也不会自动重下。可在「已保留防重」中解除。':'解除这些记录的防重，库存确认缺集且符合规则时可能重新下载。'),box);
  const retry=mode==='release'?input('已核实网盘及下载队列，允许重新下载',false,'checkbox',box):null;
  box.scrollIntoView({block:'nearest'});
  const ack=total('stopped')?input('停止跟踪 '+total('stopped')+' 条任务，后续请手动核对网盘文件',false,'checkbox',box):null;
  const actions=el(box,'div','','tools');
  btn(actions,'取消',()=>{box.remove();reset()});
  if(!total('count'))return;
  btn(actions,issues==='retained'?'确认解除防重':'确认删除记录',async()=>{
   if(retry&&!retry.checked){msg.textContent='请先确认允许重新下载';return}
   if(ack&&!ack.checked){msg.textContent='请先确认停止跟踪所选任务';return}
   box.remove();stop.hidden=false;let done=0,error='';
   let snapshot=null;
   const view={offset,limit:taskSize,issues:issues===true,category:typeof issues==='string'?issues:'',sid,episodes,query,group,drive:disk,origin,wait};
   for(const plan of plans){
    if(cancel||!present()||!body.contains(tools))break;
    if(!plan.count)continue;
    const intermediate=plan!==plans.at(-1);
    const finish=elapsed(msg,'正在处理 '+done+' / '+ids.length);
    const r=await invoke('task_change',{op:'delete',mode,intermediate,view:intermediate?null:view,allowRetry:!!retry?.checked,ids:plan.ids,token:plan.token,confirmed:true,stopTracking:!!ack?.checked});finish();
    if(!r){error=$(sid?'panelError':'error').textContent||'操作中断，请刷新核对';break}
    done+=r.deleted;snapshot=r.page;if(r.tasks){state.tasks=r.tasks;signals()}
   }
   const text=(issues==='retained'?'已解除防重 ':'已删除 ')+done+' 条，保留 '+(ids.length-done)+' 条。'+error;
   TTD.notify(text,error?'warning':'success');
   if(done){taskDirty=true;refreshAfterTasks()}
   if(present()&&body.contains(tools))again(offset,new Map(),text,snapshot)
  },'danger')
 }
 async function run(op,title){
  if(working)return;
  const risky=['missing','retry','alternate'].includes(op);
  const targets=[...chosen.values()].filter(r=>eligible(r,op));
  const key=r=>r.ep?r.sid+'/'+r.ep:r.id;
  const keys=new Set(),duplicates=new Set();
  for(const r of targets){if(keys.has(key(r)))duplicates.add(key(r));keys.add(key(r))}
  const rows=targets.filter(r=>!risky||!duplicates.has(key(r)));
  const skipped=chosen.size-rows.length;
  if(!rows.length){msg.textContent='同集有多条记录，请每集仅选择一条';return}
  if(op!=='check'&&(risky||rows.length>1||skipped)&&ask!==op){
   ask=op;msg.textContent='将处理 '+rows.length+' 项，跳过 '+skipped+' 项。'+(duplicates.size?'同集冲突已跳过。':'')+(risky?'请确认网盘内没有文件和进行中任务。':'')+'再次点击「'+title+'」确认。';return
  }
  working=true;cancel=false;reflect();
  let latest,done=0,unavailable=0,failed=0,reason='';
  const size=op==='check'?8:100;
  for(let i=0;i<rows.length&&!cancel&&present()&&body.contains(tools);i+=size){
   const ids=rows.slice(i,i+size).map(r=>r.id);
   const finish=elapsed(count,title+' · 第 '+(i+1)+'–'+(i+ids.length)+' 项 / '+rows.length);
   const s=await invoke(op==='check'?'task_check':'task_change',{op,ids,advance:false,confirmed:true,partial:true,brief:rows.length>size});
   finish();
   if(!s){reason=$(sid?'panelError':'error').textContent||'请求中断';break}
   latest=s;
   const rejected=s.skippedJobs||{};
   if(Object.keys(rejected).length)reason=[...new Set(Object.values(rejected))].slice(0,3).join('，');
   const ok=op==='check'?s.checkedIds||[]:ids.filter(id=>!Object.hasOwn(rejected,id));
   for(const id of ok)chosen.delete(id);
   done+=ok.length;unavailable+=s.skippedIds?.length||0;
   unavailable+=Object.keys(rejected).length;
   failed+=ids.length-ok.length-(s.skippedIds?.length||0)-Object.keys(rejected).length
  }
  working=false;
  if(latest)render(latest.cards?latest:await invoke('status',{mode:state.mode,page:state.page,query:state.query}));
  const result=title+'完成 '+done+' 项 · 跳过 '+(skipped+unavailable)+' 项 · 未核实 '+failed+' 项 · 未执行 '+(rows.length-done-unavailable-failed)+' 项。'+reason;
  TTD.notify(result,reason||failed||cancel?'warning':'success');
  if(present()&&body.contains(tools))again(offset,chosen,result)
 }
 for(const [op,title] of [['suspend','暂停所选'],['proceed','继续所选'],['check','核对所选'],['retry','重试原资源'],['alternate','换源补集'],['missing','标记文件已不存在'],['ignore','忽略此集'],['restore','恢复追更'],['hide','隐藏记录'],['unhide','恢复显示']])
  buttons.push([op,btn(tools,title,()=>run(op,title))]);
 let last=null,section;
 for(const row of list.rows){
  if(group&&last!==(row.sid||row.name||'_')){
   last=row.sid||row.name||'_';
   const members=list.rows.filter(x=>(x.sid||x.name||'_')===last);
   section=el(body,'details','','taskGroup');section.dataset.key=last;section.open=members.length<=3||!!sid;
   const done=members.filter(x=>x.done).length,bad=members.filter(x=>x.issue).length;
   el(section,'summary',(row.name||'未识别番剧')+(row.season?' · 第 '+row.season+' 季':'')+' · 本页 '+members.length+' 项 · 完成 '+done+(bad?' · 异常 '+bad:''));
   if(row.sid)btn(section,'选择本季全部匹配项',()=>select(r=>r.sid===row.sid));
  }else if(!group&&row.done&&!section){
   section=el(body,'details','','taskGroup');el(section,'summary','已完成 · 本页 '+list.rows.filter(r=>r.done).length+' 项')
  }
  if(chosen.has(row.id))chosen.set(row.id,row);
  const box=el(section||body,'div','','taskRow compactJob'),label=el(box,'label');
  const check=el(label,'input');check.type='checkbox';
  const i=checks.push([row,check])-1;
  check.onclick=e=>{
   const first=e.shiftKey&&anchor>=0?anchor:i;
   for(let j=Math.min(first,i);j<=Math.max(first,i);j++){
    const [v,field]=checks[j];if(field.disabled)continue;
    if(check.checked)chosen.set(v.id,v);else chosen.delete(v.id)
   }
   anchor=i;reflect()
  };
  const title=el(label,'span',group&&row.ep?'第 '+row.ep+' 集 · '+(row.title.match(/(?:2160p|1080p|720p|4k)/i)?.[0]||row.title):row.title);
  title.title=row.title;if(row.orphan)el(box,'small','失去关联 · 可清理记录','warn');
  el(box,'small',[row.drive&&drive(row.drive),row.origin].filter(Boolean).join(' · '));
  mark(el(box,'small',(row.ignored?'已忽略 · ':'')+row.phase+(row.note?' · '+row.note:''),row.issue?'warn':'muted'),row.issue?'red':/入库/.test(row.phase)?'green':/整理|移交/.test(row.phase)?'purple':/下载|改名/.test(row.phase)?'blue':'gray');
  if(row.paused)el(box,'small','已暂停插件处理，网盘下载不受影响','warn');
  if(row.waitingSeconds)el(box,'small','本阶段无新进展 '+(row.waitingSeconds<60?'不足 1 分钟':Math.floor(row.waitingSeconds/60)+' 分钟'));
  if(row.stalled)el(box,'small',row.issue?'等待过久，请核对当前阶段':'等待过久，后台将按计划复核','warn');
  if(row.probeNote)el(box,'small',row.probeNote);
  const menu=el(box,'details');el(menu,'summary','任务操作');
  const one=el(menu,'div','','tools');
  const single=fn=>{if(working)return;chosen.clear();chosen.set(row.id,row);reflect();fn()};
  if(issues!=='retained'){
   if(row.pausable)btn(one,row.paused?'继续此项':'暂停此项',()=>single(()=>run(row.paused?'proceed':'suspend',row.paused?'继续处理':'暂停处理')));
   btn(one,row.hidden?'恢复此项':'隐藏此项',()=>single(()=>run(row.hidden?'unhide':'hide',row.hidden?'恢复显示':'隐藏记录')));
   btn(one,'删除并保留防重',()=>single(()=>deletion('keep')),'danger')
  }
  btn(one,issues==='retained'?'解除本条防重':'删除此项并允许重新下载',()=>single(()=>deletion('release')),'danger');
  if(row.lastChecked)el(menu,'small','最近核对 '+relative(row.lastChecked)+(row.evidence?' · '+row.evidence:''));
  if(row.observedName)el(menu,'small',row.observedName+(row.fileBytes?' · '+(row.fileBytes/1048576).toFixed(1)+' MiB':''));
  if(row.nextCheck>Date.now()/1000&&row.issue)el(box,'small',state.control?.auto===false?'自动检查已暂停':'预计重试 '+when(row.nextCheck));
  const d=el(box,'details');el(d,'summary','处理记录与文件名');
  for(const [at,phase] of row.events||[])el(d,'small',when(at)+' · '+(phase==='已入库'?'TTD 已整理':phase));
  if(!row.events?.length)note('没有早期步骤记录，以当前状态为准。',d);
  if(row.phase==='已整理，待核实')note('等待 Emby 库存确认，无需重复下载。',d);
  if(fail(row))note('核实网盘和下载队列后，勾选此项可重试或换源。',d);
  const files=el(d,'textarea');files.readOnly=true;files.value=[row.title,...(row.files||[]),...(row.original||[])].join('\n');files.setAttribute('aria-label','任务名称与原文件名');files.onclick=()=>files.select();
  btn(d,'复制文件名',async()=>{
   files.select();
   try{await navigator.clipboard.writeText(files.value);TTD.notify('已复制','success')}
   catch{note('已选中文字，长按或按 Ctrl+C 复制。',d)}
  })
 }
 const nav=el(body,'div','','tools pages');selector.before(nav);
 const perPage=el(nav,'select');perPage.setAttribute('aria-label','每页任务数');
 for(const n of [10,20,50])el(perPage,'option','每页 '+n+' 条').value=n;
 perPage.value=taskSize;perPage.onchange=()=>{taskSize=+perPage.value;again(0)};
 if(list.count>taskSize){
  const jump=el(nav,'select');jump.setAttribute('aria-label','任务页码');
  for(let i=0;i<list.count;i+=taskSize)el(jump,'option',Math.floor(i/taskSize)+1+' / '+Math.ceil(list.count/taskSize)).value=i;
  jump.value=offset;jump.onchange=()=>again(+jump.value)
 }
 if(offset)btn(nav,'上一页',()=>again(Math.max(0,offset-taskSize)));
 el(nav,'span',(offset+1)+'–'+(offset+list.rows.length)+' / '+list.count);
 if(offset+list.rows.length<list.count)btn(nav,'下一页',()=>again(offset+list.rows.length));
 if(matchMedia('(max-width:640px)').matches)body.append(tools);
 reflect();if(returning)window.scrollTo(0,positions.get('tasks')||0)
}
$('tasks').onclick=()=>{if(secondary!=='tasks')tasksPanel(...taskView)};
$('refill').onclick=refillPanel;
async function refillPanel(only=""){
 if(typeof only!=="string")only="";
 showPanel('补番中心');
 const host=el(body,'div');
 const data=await invoke('workspace',{op:'refills'});
 if(!data||!body.contains(host))return;
 if(only&&!data.pending){
  data.items=data.items.filter(x=>x.id===only);
  btn(host,'显示全部番剧',()=>refillPanel())
 }
 if(data.note)note(data.note,host);
 if(data.pending){
  note('已确认计划剩余 '+data.pending+' 集。停止后不再派发剩余集数，网盘已接单的任务继续。',host);
  btn(host,'停止剩余补番',async e=>{
   const r=await invoke('workspace',{op:'cancel_refill'},e.currentTarget);
   if(r){state.manualPending=0;background(state);refillPanel()}
  });return
 }
 const sum=fn=>data.items.reduce((n,x)=>n+fn(x),0);
 note('库存缺集 '+sum(x=>x.missing)+' · 在途 '+sum(x=>x.waiting)+' · 实际待补 '+sum(x=>x.gaps.length)+' · 有候选 '+sum(x=>x.gaps.filter(ep=>x.available.includes(ep)).length),host);
 if(!data.items.length)note('暂无可补的已核实缺集。请确认已选择媒体库并同步库存。',host);
 const help=el(host,'details');el(help,'summary','哪些集数可以补？');
 note('已核实缺集会排除在途、已拥有和忽略项。确认计划后按集复查，未找到候选的集数也可检索。',help);
 const tools=el(host,'div','','tools');
 btn(tools,'重新核对库存',()=>$('stockCheck').click());
 const fields=[],counter=note('',host);
 let asking=false;
 const submit=btn(tools,'确认补番',async e=>{
  const picked=fields.filter(x=>x.field.checked);
  if(!picked.length)return;
  if(!asking){asking=true;submit.textContent='确认后台补番 '+picked.length+' 集';return}
  const items={};for(const x of picked)(items[x.id]??=[]).push(x.ep);
  const r=await invoke('workspace',{op:'plan_refill',items,confirmed:true},e.currentTarget);
  if(r){state.manualPending=r.pending;background(state);refillPanel()}
 },'primary');
 function count(){
  asking=false;submit.textContent='确认补番';
  const n=fields.filter(x=>x.field.checked).length;
  counter.textContent='已选 '+n+' 集 · 每次最多 500 集';
  submit.disabled=!n||n>500||state.control?.auto===false
 }
 if(state.control?.auto===false)note('后台已暂停，恢复自动检查后才能派发计划。',host);
 btn(tools,'全选有候选的集数',()=>{for(const f of fields)f.field.checked=f.available;count()});
 btn(tools,'清空选择',()=>{for(const f of fields)f.field.checked=false;count()});
 for(const x of data.items){
  const d=el(host,'details','','taskGroup');d.open=!!only||!!x.suggested;
  el(d,'summary',x.name+' · 第 '+x.season+' 季 · 待补 '+x.gaps.length+' 集 · 在途 '+x.waiting+' 集');
  const bar=el(d,'div','','tools');
  btn(bar,'选择本季',()=>{for(const f of fields)if(f.id===x.id)f.field.checked=true;count()});
  btn(bar,'查看或更换资源',async e=>{
   const r=await invoke('workspace',{op:'show',id:x.id},e.currentTarget);
   if(r?.show)editSeason(r.show)
  });
  btn(bar,'仅检索',e=>{panel.close();checkNow(state.cards.filter(c=>x.feeds.includes(c.id)),e.currentTarget,x.id,false,[],false,true)});
  const group=el(d,'div','','tools');
  for(const ep of x.gaps){
   const available=x.available.includes(ep);
   const field=input('第 '+ep+' 集'+(available?'':' · 待检索'),false,'checkbox',group);
   field.onchange=count;fields.push({field,id:x.id,ep,available})
  }
 }
 count()
}
function stagePanel(){
 showPanel('115 磁链自动改名');
 const config=state.stage||{};
 let target=config.target,stage=config.stage||{id:'auto',path:'/番剧中转'};
 note('仅处理 115 磁链。下载到暂存目录，再移入存放目录。配合「整理增强」时建议关闭下方改名、把存放目录指向它监控的未识别目录，由整理增强改名入库，避免重复改名。已提交任务仍按原位置核对。');
 const renameBox=input('移交前自动改名（配合整理增强时建议关闭）',config.rename!==false,'checkbox');
 const preview=el(body,'details');el(preview,'summary','试试看文件会改成什么名字');
 const title=input('标准片名（可含年份）','星海 (2026)','text',preview);
 const season=input('季号',1,'number',preview),ep=input('集号',8,'number',preview);
 const name=input('原始文件名','[字幕组] Star S01E08 1080p WEB-DL HEVC AAC.mkv','text',preview);
 const result=note('仅预览，不会改动文件。实际改名还会参考发布标题。',preview);
 btn(preview,'预览改名',async e=>{
  const r=await invoke('workspace',{op:'preview',title:title.value,season:+season.value,episode:+ep.value,name:name.value},e.currentTarget);
  if(r)result.textContent=r.name
 });
 const summary=el(body,'div','','taskRow');
 const describe=()=>summary.textContent='暂存 '+stage.path+' → 移交 '+(target?.path||'请选择目录');
 describe();
 const box=el(body,'div');
 async function browse(which,id='0'){
  box.replaceChildren();note('正在读取 115 目录…',box);
  const dir=await invoke('folders',{id});box.replaceChildren();if(!dir||!body.contains(box))return;
  el(box,'strong',dir.path);
  if(dir.id!=='0'){
   btn(box,'上一级',()=>browse(which,dir.parent));
   btn(box,'选用当前目录',()=>{if(which==='stage')stage=dir;else target=dir;describe();box.replaceChildren();ack.checked=false},'primary')
  }
  const folders=el(box,'div');
  for(const [key,name] of dir.folders){
   const line=el(folders,'div','','folderLine');
   btn(line,name+' ›',()=>browse(which,key),'folderRow');
   btn(line,'选这里',async e=>{
    const chosen=await invoke('folders',{id:key},e.currentTarget);
    if(!chosen||!box.contains(line))return;
    if(which==='stage')stage=chosen;else target=chosen;
    describe();box.replaceChildren();ack.checked=false
   })
  }
  pageNodes(folders,10,'目录')
 }
 btn(body,'更改暂存目录',()=>browse('stage'));
 btn(body,'更改移交目录',()=>browse('target'));
 const use=btn(body,'读取 TTD 保存位置',async e=>{
  const result=await invoke('stage_default',{},e.currentTarget);
  if(result&&body.contains(summary)){target=result;describe();ack.checked=false}
 });
 note('如果使用默认暂存位置，启用时将创建目录。若已有同名目录，请手动选用。');
 const ack=input('我确认暂存目录不受监控，移交目录由 TTD 监控',false,'checkbox');
 btn(body,'保存并开启自动改名',async e=>{
  if(!target||!ack.checked){$('panelError').textContent='请选择移交位置并确认监控范围';return}
  const saved=await invoke('stage_on',{stage:stage.id,target:target.id,confirmed:true,rename:renameBox.checked},e.currentTarget);
  if(saved){panel.close();render(saved);activity('已启用 115 暂存 · '+saved.stage.stage.path+' → '+saved.stage.target.path)}
 },'primary');
 const verification=el(body,'div','','muted');
 verification.setAttribute('role','status');
 if(config.enabled)btn(body,'核对两个目录',async e=>{
  verification.textContent='正在核对已保存的暂存和移交目录…';
  const r=await invoke('stage_verify',{},e.currentTarget);
  if(!body.contains(verification))return;
  verification.textContent='';
  if(r?.verified){
   if(r.stage){
    if(stage===config.stage)stage=r.stage.stage;
    if(target===config.target)target=r.stage.target;
    describe();
    Object.assign(config,r.stage);state.stage=config
   }
   const message=r.repaired?.length?'已恢复'+r.repaired.join('、')+'目录。':'115 目录已核对。';
   state.stageError='';signals();activity(message);
   verification.textContent=message+'已保存的暂存和移交目录均可访问。'+(r.queueWarning||(r.resume?'后台下次调度会重新检查排队任务。':''))
  }
 });
 if(config.enabled)btn(body,'关闭自动改名',e=>update('stage_off',{},e));
 if(!target)use.click()
}

async function wizard(){
 if(!state)return;
 showPanel('保存位置');
 if(!state?.connected){
  note('先在「设置 → 基础设置」填写 OpenAPI 令牌，保存后即可读取网盘。');
  btn(body,'打开设置',()=>{panel.close();openSettings()},'primary');return
 }
 btn(body,state.stage?.enabled?'115 自动改名 · 已开':'115 自动改名 · 设置',stagePanel);
 const saveLine=el(body,'div','','taskRow');
 saveLine.textContent=state.savePath?'115 存放路径 · '+state.savePath.path+(state.savePath.rename?'（改名后移入）':'（不改名直送）'):'115 存放路径 · 跟随 TTD 影视探索目录';
 btn(body,'选择存放路径',()=>savePathPanel(null),'primary');
 note('存放目录由你手动选择。若把这里选成与「整理增强」监控的未识别目录相同，并保持不改名直送，即可联动由它改名、分类和入库验证。每部番可在追更墙卡片里单独覆盖。');
 const read=btn(body,'重新读取网盘',async e=>{
  options.replaceChildren();const busy=note('正在读取 TTD 网盘与目录…',options);
  const values={};
  const r=await invoke('providers',values,e.currentTarget);busy.remove();
  if(!r||!panel.open||!body.contains(options))return;

  el(options,'h3','磁链转存到');
  note('可多选，每个网盘分别保存一份。路径跟随 TTD「影视探索」。',options);
  const selected=new Set(selectedDisks(r.drives).filter(id=>r.drives.some(d=>d.id===id&&d.ready)));
  const ready=r.drives.filter(d=>d.ready);
  if(!selected.size&&ready.length===1&&!state.pinned)selected.add(ready[0].id);
  for(const d of r.drives){
   const b=btn(options,'',()=>{
    if(selected.has(d.id))selected.delete(d.id);else selected.add(d.id);
    b.setAttribute('aria-pressed',String(selected.has(d.id)));save.disabled=!selected.size;
   },'drive');
   b.disabled=!d.ready;b.setAttribute('aria-pressed',String(selected.has(d.id)));
   const col=el(b,'div');el(col,'strong',drive(d.id));el(col,'small',locationText(d));
  }
  if(!ready.length)note('请先在 TTD 登录网盘并设置影视探索保存目录。',options);
  note(state.active?'自动转存已开启，保存后下一轮生效。':'保存位置不会开启自动转存。',options);
  const save=btn(options,'保存设置',ev=>update('connect',{...values,targets:[...selected]},ev),'primary');
  save.disabled=!selected.size;
 });
 const options=el(body,'div');

 if(state?.wizard)btn(body,'恢复自动选择网盘',async e=>{
  const b=e.currentTarget;if(!b.dataset.ask){b.dataset.ask='yes';b.textContent='确认恢复自动选择';return}
  await update('disconnect',{},e);
 });
 if(state?.connected)read.click();
}
$('wizard').onclick=wizard;
function subtitles(parent,value){
 const box=el(el(parent,'label','字幕偏好'),'select');
 for(const [v,t] of [['','跟随上级'],['sc','简体'],['tc','繁体'],['both','简繁双版本'],['any','不限']])el(box,'option',t).value=v;
 box.value=value||'';return box;
}
function groupOrder(parent,field,known){
 const bar=el(parent,'div','','tools');
 const draw=()=>{
  bar.replaceChildren();
  const groups=[...new Set(field.value.split(/[,，]/).map(x=>x.trim()).filter(Boolean))];
  const move=(from,to)=>{
   if(to<0||to>=groups.length)return;
   groups.splice(to,0,groups.splice(from,1)[0]);field.value=groups.join(',');draw();
  };
  let dragged;
  groups.forEach((g,i)=>{
   const row=el(bar,'div','','priority');row.draggable=true;
   row.ondragstart=()=>{dragged=i};row.ondragover=e=>e.preventDefault();
   row.ondrop=e=>{e.preventDefault();if(dragged!==undefined)move(dragged,i)};
   el(row,'span',(i+1)+' · '+g);
   btn(row,'↑',()=>move(i,i-1)).disabled=i===0;
   btn(row,'↓',()=>move(i,i+1)).disabled=i===groups.length-1;
   btn(row,'移除',()=>{groups.splice(i,1);field.value=groups.join(',');draw()});
  });
  for(const g of [...new Set(known)].filter(x=>!groups.includes(x)).slice(0,18))
   btn(bar,'＋ '+g,()=>{field.value=[...groups,g].join(',');draw()});
 };
 field.oninput=draw;bar.addEventListener('click',()=>field.dispatchEvent(new Event('input')));draw();
}
async function deleteShows(request){
 const mode=state.mode||'all';
 const preview=await invoke('delete_shows',request);
 if(!preview)return;
 showPanel(request.kind==='source'?'移除来源并删除关联番剧':'删除番剧');
 const count=preview.remove.length;
 el(body,'h3','将删除 '+count+' 部'+(preview.keep.length?' · 保留 '+preview.keep.length+' 部':''));
 note('清除番剧资料、海报、进度、偏好和资源索引，无法撤销。保留转存历史，不会删除网盘文件。');
 if(request.kind==='source')note('同时移除当前来源。其他来源仍在使用的番剧将保留。');
 else if(request.kind==='selected')note('独立追番将取消。来自备用 RSS 的番剧不会被该来源再次导入。');
 for(const [rows,title] of [[preview.remove,'删除名单'],[preview.keep,'多个来源共用，已保护']]){
  if(!rows.length)continue;
  const group=el(body,'details');group.open=true;el(group,'summary',title+' · '+rows.length);
  const names=el(group,'div','','batchList');
  pageList(names,rows,10,(root,items)=>{for(const name of items)el(root,'div',name)},'名单')
 }
 const tools=el(body,'div','','tools');
 btn(tools,'取消',()=>panel.close());
 if(count||request.kind==='source')btn(tools,count?'确认删除 '+count+' 部':'仅移除来源',async e=>{
  const r=await invoke('delete_shows',{...request,mode,confirmed:true,token:preview.token},e.currentTarget);
  if(!r)return;
  panel.close();render(r);rememberPosition();
  TTD.notify(count?'已删除 '+r.deleted+' 部番剧':'来源已移除','success')
 },'danger')
}
function batch(){
 showPanel('批量管理');
 note('筛选结果可跨页选择。归档仅收起卡片，仍按原规则追更。');
 const all=input('全选本页',false,'checkbox');
 const list=el(body,'div','','batchList'),selected=new Set();
 let choosing=0;
 const boxes=state.wall.map(x=>[x.id,input(x.name+' · 第 '+x.season+' 季',false,'checkbox',list)]);
 const tools=el(body,'div','','tools'),count=el(tools,'strong');
 function paint(){
  for(const [id,b] of boxes)b.checked=selected.has(id);
  const n=boxes.filter(([,b])=>b.checked).length;
  all.indeterminate=n>0&&n<boxes.length;all.checked=n===boxes.length&&n>0;
  count.textContent='已选 '+selected.size+' / '+(state.wallCount||boxes.length);
  $('panelError').textContent=''
 }
 function sync(){choosing++;for(const [id,b] of boxes)b.checked?selected.add(id):selected.delete(id);paint()}
 all.onchange=()=>{for(const [,b] of boxes)b.checked=all.checked;sync()};
 shiftRange(boxes.map(([,b])=>b),sync);
 btn(tools,'反选本页',()=>{for(const [,b] of boxes)b.checked=!b.checked;sync()});
 btn(tools,'清空选择',()=>{choosing++;selected.clear();paint()});
 if(state.wallCount>boxes.length)btn(tools,'全选筛选结果',()=>{
  if(state.wallIds?.length===state.wallCount){choosing++;selected.clear();for(const id of state.wallIds)selected.add(id);paint()}
  else choose(()=>true)
 });
 for(const [label,test] of [['只选追更中',x=>!x.stopped&&!x.ended],['只选暂停',x=>x.stopped],['只选已完结',x=>x.ended],['只选可补集',x=>x.available?.length],['只选缺海报',x=>!x.poster],['只选待识别',x=>!x.tmdb]])
  btn(tools,label,()=>choose(test));
 async function choose(test){
  const request=++choosing;
  const picked=new Set();
  for(let i=0;i<Math.ceil((state.wallCount||boxes.length)/24);i++){
   const s=i===(state.page||0)?state:await invoke('wall_page',{page:i,mode:state.mode,query:state.query});
   if(request!==choosing||!s||!panel.open||!body.contains(list))return;
   if(s.wallCount!==state.wallCount){$('panelError').textContent='列表已变化，请刷新重选';return}
   for(const x of s.wall)if(test(x))picked.add(x.id)
  }
  selected.clear();for(const id of picked)selected.add(id);paint()
 }
 const prefs=el(body,'details','','batchPreferences');el(prefs,'summary','修改画质、字幕和升级偏好');
 note('只更新勾选的字段。选择跟随上级可恢复默认。',prefs);
 const mark={},fields={};
 const flag=(k,t)=>mark[k]=input('修改'+t,false,'checkbox',prefs);
 flag('quality','画质');
 fields.quality=choice(prefs,'画质',[['','跟随订阅'],['auto','最高画质'],['2160','4K'],['1440','1440P'],['1080','1080P'],['720','720P']]);
 flag('subtitle','字幕');fields.subtitle=subtitles(prefs);
 flag('groups','字幕组');fields.groups=input('优先字幕组','','text',prefs);fields.groups.maxLength=300;
 groupOrder(prefs,fields.groups,state.wall.flatMap(x=>x.groups||[]));
 const tri=[['','跟随上级'],['on','开启'],['off','关闭']];
 flag('upgrade','升级策略');fields.upgrade=choice(prefs,'允许更优版本再次转存',tri);
 flag('fill_override','补集策略');fields.fill_override=choice(prefs,'补集（开为补全，关为仅追新）',tri);
 note('只追新集或仅查看模式优先。自动补集可能下载旧集。',prefs);
 flag('disk_override','保存网盘');fields.disk_override=choice(prefs,'磁链网盘',[['','跟随订阅'],...(state.targets||[]).map(d=>[d,drive(d)])]);
 note('只能选已启用的网盘，订阅未启用该盘时跳过。网盘分享仍按原设置处理。',prefs);
 for(const [k,f] of Object.entries(fields))f.addEventListener('input',()=>mark[k].checked=true);
 function template(values){
  dirty=true;
  for(const [k,f] of Object.entries(fields)){
   mark[k].checked=k in values;
   f.value=typeof values[k]==='boolean'?(values[k]?'on':'off'):values[k]||''
  }
 }
 const presets=el(prefs,'div','','tools');
 btn(presets,'日常追番',()=>template({quality:'1080',subtitle:'sc',upgrade:true}));
 btn(presets,'高画质优先',()=>template({quality:'auto'}));
 btn(presets,'节省空间',()=>template({quality:'720',upgrade:false}));
 btn(presets,'恢复订阅偏好',()=>template({quality:'',subtitle:'',groups:'',upgrade:'',fill_override:'',disk_override:''}));
 btn(presets,'保存常用模板',async e=>{
  const keys=['quality','subtitle','groups','upgrade'].filter(k=>mark[k].checked);
  if(!keys.length){$('panelError').textContent='请先选择画质、字幕、字幕组或升级策略';return}
  const values=Object.fromEntries(keys.map(k=>[k,fields[k].value]));
  const r=await invoke('workspace',{op:'template',values},e.currentTarget);
  if(r){state.template=r.template;usePreset.hidden=false;TTD.notify('已保存常用模板','success')}
 });
 const usePreset=btn(presets,'载入常用模板',()=>template(state.template));
 usePreset.hidden=!state.template;
 const source=choice(prefs,'复制本页番剧偏好',[['','选择番剧'],...state.wall.map(x=>[x.id,x.name+' S'+x.season])]);
 source.onchange=()=>{const x=state.wall.find(x=>x.id===source.value);if(x)template({quality:x.quality,groups:x.preferred,subtitle:x.subtitle})};
 const footer=el(body,'div','','tools stickyTools');footer.append(count);
 let confirm='',running=false;
 async function apply(op,e){
  if(running)return;
  const ids=[...selected],keys=Object.keys(mark).filter(k=>mark[k].checked);
  if(!ids.length){$('panelError').textContent='先选择番剧';return}
  if(op==='preferences'&&!keys.length){$('panelError').textContent='请勾选要修改的字段';return}
  const payload={op,fields:keys};
  for(const k of keys){
   const v=fields[k].value;payload[k]=['upgrade','fill_override'].includes(k)&&v?v==='on':v
  }
  const signature=JSON.stringify([ids,payload]);
  if((ids.some(id=>!boxes.some(([k])=>k===id))||op==='preferences')&&confirm!==signature){
   confirm=signature;$('panelError').textContent='将修改 '+ids.length+' 部'+(op==='preferences'?' · '+keys.map(k=>mark[k].parentNode.textContent).join('、'):'')+'，再次点击确认';return
  }
  choosing++;running=true;let latest,n=0;
  for(let i=0;i<ids.length&&panel.open&&body.contains(list);i+=500){
   const part=ids.slice(i,i+500);
   const result=await invoke('batch',{...payload,ids:part,page:state.page,mode:state.mode,query:state.query},e.currentTarget);
   if(!result)break;
   latest=result;n+=part.length;for(const id of part)selected.delete(id);
   count.textContent='已处理 '+n+' / '+ids.length;
  }
  running=false;
  if(latest)render(latest.cards?latest:await invoke('status',{mode:state.mode,page:state.page,query:state.query}));
  if(n===ids.length&&body.contains(list))panel.close();
  if(body.contains(list)&&n<ids.length)for(const [id,b] of boxes)b.checked=selected.has(id);
  TTD.notify('已修改 '+n+' 部，未处理 '+(ids.length-n)+' 部',n===ids.length?'success':'warning')
 }
 btn(prefs,'应用偏好到所选番剧',e=>apply('preferences',e),'primary');
 for(const [op,t] of [['pause','暂停所选'],['resume','恢复所选'],state.mode==='archived'?['unarchive','取消归档']:['archive','归档所选']])btn(footer,t,e=>apply(op,e));
 btn(footer,'删除所选',()=>{
  if(!selected.size){$('panelError').textContent='请先选择番剧';return}
  if(!running)deleteShows({kind:'selected',ids:[...selected]})
 },'danger');
 paint()
}
$('batch').onclick=batch;
function choice(parent,label,choices,value=''){
 const box=el(el(parent,'label',label),'select');
 for(const [v,t] of choices)el(box,'option',t).value=v;
 box.value=value;return box
}
const forms={hard:'内嵌',soft:'内封',external:'外挂'};
const langs={both:'简繁',sc:'简体',tc:'繁体'};
function versions(x,host,ep=''){
 const filters=el(host,'div','','searchRow');
 const num=input('集数',ep,'number',filters);num.min=1;num.max=999;num.placeholder='全部';
 const group=input('字幕组','','text',filters);group.placeholder='全部';
 const q=choice(filters,'画质',[['','全部'],['2160','4K'],['1440','1440P'],['1080','1080P'],['720','720P']]);
 const sub=choice(filters,'字幕',[['','全部'],...Object.entries(langs)]);
 const result=el(host,'div');let rev=0,timer;
 async function draw(offset=0){
  const token=++rev;
  result.replaceChildren();note('正在查找资源…',result);
  const r=await invoke('versions',{id:x.id,offset,ep:num.value,quality:q.value,subtitle:sub.value,group:group.value.trim()});
  if(token!==rev||!body.contains(result))return;
  result.replaceChildren();
  if(!r)return;
  if(!r.items.length){note('没有匹配的资源。试试清空筛选条件，或重新检查订阅。',result);return}
  note('共 '+r.total+' 条 · 推荐按字幕组、画质和字幕偏好排序。指定后锁定本集版本，取消指定后恢复自动选源。',result);
  if(r.groups?.length){
   const compare=el(result,'details');el(compare,'summary','对比字幕组与集数覆盖');
   for(const g of r.groups){
    const line=el(compare,'div','','tools');
    const label=[g.group||'未知组',g.quality&&g.quality+'P',langs[g.subtitle],forms[g.subtype]].filter(Boolean).join(' · ');
    btn(line,label,()=>{group.value=g.group;q.value=g.quality;sub.value=g.subtitle;draw()});
    note('第 '+compact(g.episodes)+' 集',line)
   }
  }
  pageList(result,r.items,8,(group,items)=>{
  for(const item of items){
   const row=el(group,'div','','resource');
   el(row,'strong','第 '+item.ep+' 集');
   const col=el(row,'div');
   el(col,'b',item.group||item.kind||'未知字幕组');
   const info=el(col,'details');el(info,'summary','查看原名');note(item.title,info);
   if(item.reason)el(col,'small',item.reason,'warn');else if(item.explain)el(col,'small',item.explain,'muted');
   const meta=el(row,'div');
   el(meta,'span',[item.quality&&item.quality+'P',langs[item.subtitle],item.mb&&item.mb+' MiB'].filter(Boolean).join(' · ')||'规格未知');
   if(item.recommended)el(meta,'small','偏好推荐','ok');
   if(!item.reason||item.selected)btn(row,item.selected?'取消指定':'指定版本',async ev=>{
    const s=await invoke('pick',{id:x.id,key:item.key},ev.currentTarget);
    if(s){render(s);await draw(offset)}
   },item.selected?'primary':'')
  }
  },'资源列表');
  if(offset)btn(result,'上一批资源',()=>{panel.scrollTop=0;draw(offset-150)});
  if(offset+r.items.length<r.total)btn(result,'下一批资源',()=>{panel.scrollTop=0;draw(offset+150)})
 }
 filters.oninput=()=>{clearTimeout(timer);timer=setTimeout(()=>draw(),260)};draw()
}
function editRules(c){
 showPanel('订阅规则');
 note(c.name+' · 在全局筛选基础上继续筛选，留空使用默认规则。');
 const r=c.rule||{},include=input('标题包含（多个词用 +）',r.include),exclude=input('排除词（逗号分隔）',r.exclude);
 const groups=input('字幕组优先顺序（逗号分隔）',r.groups);groups.placeholder='喵萌奶茶屋,LoliHouse';
 groupOrder(body,groups,state.wall.filter(x=>x.feeds?.includes(c.id)).flatMap(x=>x.groups||[]));
 const sub=subtitles(body,r.subtitle);
 const select=el(el(body,'label','同集优先分辨率'),'select');
 for(const [v,t] of [['','跟随全局'],['auto','最高画质'],['2160','4K'],['1440','1440P'],['1080','1080P'],['720','720P']])el(select,'option',t).value=v;
 select.value=r.quality||'';
 note('不填写的项目沿用全局偏好。');
 const options=[];
 if(state.targets?.length>1||r.targets?.length){
  el(body,'h3','磁链网盘');note('留空时跟随「保存位置」的全部选择。');
  for(const id of state.targets||[])options.push([id,input(drive(id),r.targets?.includes(id),'checkbox')]);
 }
 const codec=choice(body,'视频编码',[['','跟随全局'],['H265','HEVC'],['H264','H.264'],['AV1','AV1'],['any','不限']],r.video_codec||'');
 const mode=choice(body,'选源策略',[['','跟随全局'],['smart','智能优选'],['strict','严格筛选'],['wait','等待优选']],r.mode||'');
 const extra=el(body,'details');el(extra,'summary','文件大小与资源站');
 const low=input('最小体积 MB',r.min_mb||'','number',extra),high=input('最大体积 MB',r.max_mb||'','number',extra);
 const sites=c.direct?(state.siteHosts||[]).map(h=>[h,input(h,r.sites?.includes(h),'checkbox',extra)]):[];
 if(sites.length)note('不勾选时使用全部启用站点。自定义 RSS 与附加模板单独生效。',extra);
 if(c.ids)note('保存将统一替换所选订阅的筛选和网盘规则，空项恢复跟随全局。');
 const params=()=>({id:c.id,ids:c.ids,brief:true,min_mb:low.value,max_mb:high.value,sites:c.direct?sites.filter(([,v])=>v.checked).map(([h])=>h):undefined,targets:options.filter(([,v])=>v.checked).map(([id])=>id),include:include.value,exclude:exclude.value,groups:groups.value,subtitle:sub.value,quality:select.value,advanced:{video_codec:codec.value,mode:mode.value}});
 const preview=el(body,'div');
 btn(body,'预览筛选',async e=>{
  const res=await invoke('rules',{...params(),preview:true},e.currentTarget);
  if(!res?.rows)return;
  preview.replaceChildren();
  note('按最近标题试算，未标注体积的资源按未知处理，不提交下载。',preview);
  if(!res.rows.length)note('暂无标题，请先同步订阅。',preview);
  pageList(preview,res.rows,5,(box,items)=>{for(const [name,why] of items){el(box,'p',name);note(why,box)}},'试算结果')
 });
 btn(body,'保存规则',async e=>{
  const result=await invoke('rules',params(),e.currentTarget);
  if(!result)return;
  if(result.changedRules){
   for(const item of state.cards)if(result.changedRules.includes(item.id)){item.rule=result.rule;delete item.preview}
   if(c.direct)render(await invoke('status',{page:state.page,query:state.query,mode:state.mode})||state);else render(state)
  }else render(result);
  panel.close();TTD.notify('筛选规则已保存','success')
 },'primary')
}
function inventoryLine(x){
 if(Number.isInteger(x.estimatedMissing))return '预计缺 '+x.estimatedMissing+' 集 · '+x.stock_reason;
 if(Number.isInteger(x.summaryMissing))return 'TTD 库存摘要 · S'+String(x.target_season||x.season).padStart(2,'0')+' 缺 '+x.summaryMissing+' 集 · 集号未核实'+(x.previousStock?' · 上次确认已入库 '+x.previousStock.count+' 集':'');
 const old=x.previousStock;
 if(!x.verified&&!old)return x.stock_reason||'库存尚未核实';
 const gaps=x.verified?x.stockGaps||[]:old.missing;
 const known=x.verified?x.stock_reason!=='缺号字段待核实':old.known;
 const season='S'+String(x.target_season||x.season).padStart(2,'0');
 const prefix=x.verified?'TTD 库存':'上次库存（仅参考）';
 const present=x.verified?(x.inventory||[]).length:old.count;
 const nums=gaps.map(n=>n+(x.offset||0));
 return prefix+' · '+season+' 已入库 '+present+' 集 · '+(!known?'缺号未知':nums.length?'缺 '+nums.length+' 集（'+compact(nums)+'）':'未发现缺号')
}
function compact(xs){
 const parts=[];let i=0;
 while(i<xs.length){const a=xs[i];while(i+1<xs.length&&xs[i+1]===xs[i]+1)i++;parts.push(a===xs[i]?a:a+'-'+xs[i]);i++}
 return parts.join(', ')
}
function moreSeason(x,host){
 const alias=el(host,'details');el(alias,'summary','同一季的不同译名');
 for(const a of x.aliases||[])btn(alias,'解除归并 · '+a.name+' S'+a.season,e=>update('alias',{id:a.id,dest:''},e));
 if(!x.aliases?.length){
  note('归并后沿用主卡片的进度和设置，合并受理记录与候选。可在主卡片解除。请确认是同一季。',alias);
  const sel=el(alias,'select');el(sel,'option','选择主卡片').value='';
  for(const y of state.wall)if(y.id!==x.id)el(sel,'option',y.name+' · 第 '+y.season+' 季').value=y.id;
  btn(alias,'确认归并',e=>{if(sel.value)update('alias',{id:x.id,dest:sel.value},e)});
 }
 if(x.attached?.length){const group=el(host,'details');el(group,'summary','手动关联的种子');for(const t of x.attached)note(t,group)}
 if(!x.poster||brokenImages.has(x.id)){note(x.poster_note||'暂时没有海报',host);if(state.metadata&&x.canCover)btn(host,'重试海报',e=>update('posters',{id:x.id,manual:true,broken:brokenImages.has(x.id)},e))}
 if(x.stock_reason)note(x.stock_reason,host);
 if(!state.connected){note('连接 TTD 后可搜索库存。',host);return}
 const title=input('关联已有库存（片名）',x.name,'text',host);
 btn(host,'搜索库存',async e=>{
  matches.replaceChildren();
  const r=await invoke('lookup',{id:x.id,name:title.value},e.currentTarget);
  if(!r)return;
  if(!r.items.length)note('库存中暂无匹配，请核对片名或先同步库存。',matches);
  for(const item of r.items){
   btn(matches,item.title+' '+item.year,ev=>update('match',{id:x.id,tmdb:item.tmdb},ev),'drive');

  }
 });
 const matches=el(host,'div')
}
function seasonSettings(x,host){
 const pref=el(host,'div','','seasonForm');
 const inherit=input('沿用订阅与全局偏好',!x.preferred&&!x.quality&&!x.subtitle,'checkbox',pref);
 const custom=el(pref,'div');
 const preferred=input('优先字幕组',x.preferred||'','text',custom);
 preferred.placeholder='按顺序选择或输入，多个用逗号分隔';
 groupOrder(custom,preferred,x.groups||[]);
 const subtitle=subtitles(custom,x.subtitle);
 const quality=choice(custom,'优先画质',[['','跟随订阅'],['auto','最高画质'],['2160','4K'],['1440','1440P'],['1080','1080P'],['720','720P']],x.quality||'');
 inherit.onchange=()=>custom.hidden=inherit.checked;inherit.onchange();
 const limits=el(pref,'details');limits.open=!!x.rangeHold;
 el(limits,'summary',x.rangeHold?'长番需确认追番范围':'追番范围与备用版本');
 const first=input('起始集',x.first_ep||1,'number',limits),last=input('结束集（留空持续追新）',x.last_ep||'','number',limits);
 for(const f of [first,last]){f.min=1;f.max=999}
 const confirmed=input('确认以上范围，允许长番按当前规则转存',!!x.range_ok,'checkbox',limits);
 first.oninput=last.oninput=()=>confirmed.checked=false;
 const lock=choice(limits,'仅使用指定字幕组',[['','自动选组'],...[...new Set([...(x.groups||[]),x.locked_group])].filter(Boolean).map(g=>[g,g])],x.locked_group||'');
 const subOrder=choice(limits,'没有首选字幕时',[['','默认排序'],['sc','优先简体'],['tc','优先繁体'],['both','优先简繁双字幕']],x.sub_order||'');
 const fallback=choice(limits,'没有首选画质时',[['','默认排序'],['720','优先 720P，再尝试 4K'],['2160','优先 4K，再尝试 720P']],x.fallback||'');
 note('严格筛选不会放宽要求。锁定字幕组后不会自动换组。',limits);
 const advanced=el(pref,'details');el(advanced,'summary','编码、字幕形式、降级与排除规则');
 const options={};
 for(const [key,label,values] of [
  ['video_codec','编码',[['H265','HEVC'],['H264','AVC'],['AV1','AV1'],['any','不限']]],
  ['subtype','字幕形式',[...Object.entries(forms),['any','不限']]],
  ['dual','双语字幕',[['sj','简日'],['tj','繁日'],['any','不限']]],
  ['mode','选源策略',[['smart','智能优先'],['strict','严格筛选'],['wait','等待优选']]],
  ['hours','优选等待时间',[6,12,24,48,72].map(n=>[String(n),n+' 小时'])]
 ])options[key]=choice(advanced,label,[['','跟随全局'],...values],x.advanced?.[key]||'');
 options.ladder=input('自定义备用画质顺序',x.advanced?.ladder||'','text',advanced);
 options.ladder.placeholder='例如 1080,720,2160';
 options.pattern=input('排除正则',x.advanced?.pattern||'','text',advanced);
 options.pattern.placeholder='例如 预告|特典|RAW';options.pattern.maxLength=96;
 note('自定义顺序优先于备用画质。排除正则不支持分组、花括号或超过两个量词。',advanced);
 const rss=x.independent?input('单番附加 RSS（留空保留原设置）','','url',advanced):null;
 const clear=x.hasRss?input('移除已保存的单番 RSS',false,'checkbox',advanced):null;
 const total=input('本季总集数',x.total||'','number',pref);total.placeholder='不知道可留空';total.max=999;total.min=1;
 const ended=input('标记为已完结',x.ended,'checkbox',pref);
 const auto=input('收齐后自动停追',x.auto!==false,'checkbox',pref);
 const stop=input('暂停本季追更',x.stop,'checkbox',pref);
 const owned=input('已拥有的集数（也可以在剧集管理里点选）',compact(x.owned||[]),'text',pref);
 owned.placeholder='例如 1-5,8';
 const mapping=el(pref,'details');el(mapping,'summary','修正库存季集');
 const target=input('库存目标季',x.target_season||x.season,'number',mapping);
 const offset=input('集数偏移',String(x.offset||0),'number',mapping);
 note('例如原第 13 集对应第 1 集，填 -12。仅影响库存匹配及之后的 115 自动改名。',mapping);
 btn(pref,'保存偏好',e=>update('season',{id:x.id,advanced:Object.fromEntries(Object.entries(options).map(([k,v])=>[k,v.value])),rss:rss?.value||'',clear_rss:!!clear?.checked,first_ep:first.value,last_ep:last.value,range_ok:confirmed.checked,locked_group:lock.value,sub_order:subOrder.value,fallback:fallback.value,target_season:target.value,offset:offset.value,subtitle:inherit.checked?'':subtitle.value,preferred:inherit.checked?'':preferred.value,quality:inherit.checked?'':quality.value,owned:owned.value,total:total.value,ended:ended.checked,auto:auto.checked,stop:stop.checked},e),'primary');
 const more=el(host,'details');el(more,'summary','关联库存、重试海报或合并番剧');moreSeason(x,more)
}
function editSeason(x){
 showPanel('番剧详情');panel.classList.add('wide','detail');
 const top=el(body,'div','','seasonTop'),art=el(top,'div','','seasonArt');
 el(art,'b',x.name);
 if(safePoster(x.poster)&&!brokenImages.has(x.id)){
  const img=el(art,'img');img.alt='';img.referrerPolicy='no-referrer';img.onerror=()=>img.remove();img.src=x.poster
 }
 const info=el(top,'div'),latest=Math.max(x.latest||0,x.aired||0),total=Math.min(999,Math.max(latest,x.total||0,...(x.owned||[]),...(x.gaps||[]),...(x.verified?x.stockGaps||[]:[]),...(x.library||[])));
 el(info,'small','第 '+x.season+' 季 · '+(x.stopped?'已停追':x.ended?'已完结':'追更中')+' · '+(latest?'更新至第 '+latest+' 集':'等待更新'),'ok');
 el(info,'h2',x.name);
 if(x.source_off)note('来源已暂停或移除。请在我的订阅中恢复，或到订阅番剧重新追番。',info);
 const owned=x.confirmed||x.owned||[],available=x.available||[],inFlight=new Set([...(x.sent||[]),...(x.processing||[]),...(x.downloaded||[]),...(x.pending_check||[]),...(x.queuedEpisodes||[]),...(x.organized||[])].filter(i=>!owned.includes(i)));
 const quick=el(info,'div','','tools');
 const linked=state.cards.filter(c=>c.enabled&&!c.waitingSite&&x.feeds?.includes(c.id));
 if(linked.length)btn(quick,'检查本季更新',e=>{panel.close();checkNow(linked,e.currentTarget,x.id,false)});
 if(x.verified&&!x.stopped&&x.gaps?.length)btn(quick,'手动补番',()=>refillPanel(x.id),'primary');
 if(inFlight.size)btn(quick,'查看在途任务',()=>tasksPanel(0,false,x.id,[...inFlight]));
 const stats=el(info,'div','','stats');
 const uncertain=x.stockRequired&&!x.verified;
 const gapCount=x.verified&&x.stock_reason!=='缺号字段待核实'?(x.stockGaps||[]).length:x.summaryMissing;
 const metrics=[[uncertain&&!owned.length?'—':owned.length,uncertain&&owned.length?'手动拥有':'已拥有']];
 if(x.stockRequired)metrics.push([gapCount??x.estimatedMissing??'—',Number.isInteger(x.estimatedMissing)?'预计缺集':'库存缺集']);
 if(x.verified&&x.stock_reason!=='缺号字段待核实')metrics.push([(x.gaps||[]).length,'实际待补']);
 metrics.push([inFlight.size,'处理中或待核实'],[uncertain?'—':available.length,'可补集']);
 for(const [v,t] of metrics){const a=el(stats,'div');el(a,'b',String(v));el(a,'span',t)}
 if(x.stockAlarm){
  note('库存数量异常下降，已暂停本番自动保存。请先到 TTD 核对媒体库。',info);
  btn(info,'接受当前库存',e=>{
   const b=e.currentTarget;
   if(!b.dataset.ask){b.dataset.ask='1';b.textContent='已核实，确认接受库存';return}
   update('workspace',{op:'accept_stock',id:x.id,confirmed:true},e)
  })
 }
 if(x.followSince)note('订阅于 '+when(x.followSince)+' · '+(x.stock_start==null?'等待建立起点':'从第 '+(x.stock_start+1)+' 集追新'),info);
 const progress=el(info,'progress');if(x.stockRequired&&!x.verified){progress.hidden=!owned.length;note('尚未核实 Emby 库存，自动补旧集已暂缓。',info)}progress.max=total||1;progress.value=owned.length;progress.setAttribute('aria-label','已拥有集数');
 if(x.stockRequired)note(inventoryLine(x),info);
 const stocked=x.library||[],first=stocked[0],last=stocked[stocked.length-1];
 const holes=(x.gaps||[]).filter(n=>n>first&&n<last);
 if(x.verified){
  const outer=(x.gaps||[]).filter(n=>!holes.includes(n));
  const summary=[state.stockServer||'TTD',x.synced?when(x.synced):'',holes.length?'中间缺集 '+compact(holes):'',outer.length?'首尾待补 '+compact(outer):''].filter(Boolean);
  note(summary.join(' · '),info)
 }
 if(x.stockRequired&&state.connected)btn(info,'核对库存',async e=>{
  const b=e.currentTarget;
  const s=await invoke('verify_stock',{season:x.id},b);
  if(!s||!body.contains(b))return;
  render(s);
  const row=s.wall.find(y=>y.id===x.id)||(await invoke('workspace',{op:'show',id:x.id}))?.show;
  if(row&&body.contains(b))editSeason(row)
 });
 if(x.stockRequired&&!x.verified)note((x.stock_reason||state.stock||'')+' · 设置 → 核对库存',info);
 if(x.verified&&x.stock_reason)note(x.stock_reason,info);
 const dest=x.savePath?.path||(state.stage?.enabled?state.stage.target?.path:'');
 const diskText=(apiResult?.targets||[]).filter(d=>selectedDisks(apiResult.targets).includes(d.id)).map(d=>drive(d.id)+' · '+(d.id==='115'&&dest?dest:locationText(d))).join(' / ');
 if(diskText)note('默认保存到 '+diskText,info);
 if(x.bgm){
  const bio=el(info,'details');el(bio,'summary','Bangumi 资料与关联作品');
  bio.ontoggle=async()=>{
   if(!bio.open||bio.dataset.busy)return;
   bio.dataset.busy='1';
   const r=await invoke('show_info',{mid:'b'+x.bgm});
   if(!r){delete bio.dataset.busy;return}
   note([r.warning,r.original,r.score&&'评分 '+r.score,r.start,r.description].filter(Boolean).join(' · '),bio);
   for(const rel of r.related||[])btn(bio,rel.relation+' · '+rel.name,()=>discoverShows(rel.name))
  }
 }
 const tabs=el(body,'div','','seasonTabs'),host=el(body,'div','','seasonContent');
 const controls=[];
 for(const label of ['剧集管理','资源列表','追更偏好','操作记录'])controls.push(btn(tabs,label,()=>tab(controls.findIndex(b=>b.textContent===label))));
 function tab(n,ep){
  if(!canLeave())return;
  controls.forEach((b,i)=>b.setAttribute('aria-pressed',String(n===i)));
  host.replaceChildren();$('panelError').textContent='';
  if(n===0)episodes();
  if(n===1)versions(x,host,ep);
  if(n===2)seasonSettings(x,host);
  if(n===3){
   const log=el(host,'div');
   note('正在读取本季任务…',log);
   invoke('task_list',{sid:x.id}).then(r=>{
    if(!r)return;
    log.replaceChildren();
    if(!r.rows.length)note('本季还没有转存记录。',log);
    for(const row of r.rows){const line=el(log,'div','','taskRow');el(line,'strong','第 '+row.ep+' 集 · '+row.phase);note(row.title, line);if(row.note)note(row.note,line)}
    pageNodes(log,6,'本季任务');
    if(r.count>30)note('这里只显示前 30 条，更多记录见任务中心。',log)
   });
   btn(host,'管理本季任务',()=>tasksPanel(0,false,x.id));
   const detail=el(host,'details');el(detail,'summary','查看来源与核对信息');
   for(const text of x.lanes||[])note(text,detail);
   if(x.packs?.length)note('合集覆盖第 '+x.packs.join('、')+' 集。自动转存仅处理单集。',detail);
   for(const [k,eps] of Object.entries(x.by_disk||{}))if(eps.length)note(drive(k)+' 已提交第 '+compact(eps)+' 集',detail);
   note('已拥有包括已核实的库存和手动标记。任务提交后还需等待下载与整理。',detail)
  }
 }
 function episodes(){
  const feeds=state.cards.filter(c=>x.feeds?.includes(c.id)&&c.enabled);
  const run=(e,send=false,eps=[],stockOnly=false)=>{
   if(scanning){$('panelError').textContent='其他订阅正在检查，请稍后再试。';return}
   if(send&&!state.connected){$('panelError').textContent='请先在设置中填写 OpenAPI 令牌。';return}
   panel.close();checkNow(feeds,e.currentTarget,x.id,send,eps,stockOnly)
  };
  const selected=new Set(),buttons=new Map();
  function status(i){
   if(x.library?.includes(i))return ['ok','已入库'];
   if(x.organized?.includes(i))return ['purple','已整理，待核实'];
   if(owned.includes(i))return ['ok','已拥有'];
   if(x.ignored?.includes(i))return ['idle','已忽略'];
   if(x.issues?.[i])return ['fail',x.issues[i]];
   if(x.pending_check?.includes(i))return ['wait','待核对'];
   if(x.downloaded?.includes(i))return ['purple','待整理'];
   if(x.queuedEpisodes?.includes(i))return ['wait','排队待提交'];
   if(x.processing?.includes(i))return ['blue','处理中'];
   if(inFlight.has(i))return ['wait','已提交待核实'];
   if(available.includes(i))return ['ready','可补集'];
   if(x.verified&&x.stockGaps?.includes(i))return ['wait','库存缺集'];
   if(i>latest&&!x.ended)return ['idle','待更新'];
   if(x.stockRequired&&!x.verified)return ['wait','库存待核实'];
   return ['idle','暂无合适资源']
  }
  const intro=el(host,'div','','episodeIntro');
  if(x.rangeHold)btn(intro,'超过 25 集，先确认追番范围',()=>tab(2),'primary');
  if(x.ambiguous?.length){
   const d=el(intro,'details');el(d,'summary','待确认集号 · '+x.ambiguous.length);
   for(const a of x.ambiguous){
    note(a.title,d);
    for(const ep of a.episodes)btn(d,'确认是第 '+ep+' 集',e=>update('episode_number',{id:x.id,key:a.key,ep},e))
   }
  }
  const missing=x.gaps.filter(i=>!available.includes(i));
  note(x.stale?'上次检查未完成，请先重新检查。':missing.length?'第 '+compact(missing)+' 集暂未找到合适资源。':total?'点选剧集可查看资源、补集或标记进度。':'暂时没有集数信息，可先检查订阅。',intro);
  const select=btn(intro,'全选',()=>{if(selected.size===buttons.size)selected.clear();else for(const i of buttons.keys())selected.add(i);paint()});select.hidden=!total;
  if(total){
   btn(intro,'反选',()=>{for(const i of buttons.keys())selected.has(i)?selected.delete(i):selected.add(i);paint()});
   for(const [label,nums] of [['只选可补集',available],['只选待核实',[...inFlight]],['只选已忽略',x.ignored||[]]]){
    if(nums.length)btn(intro,label,()=>{selected.clear();for(const i of nums)if(buttons.has(i))selected.add(i);paint()})
   }
  }
  let anchor=0;
  if(total){
   if(x.gaps.length)btn(intro,'只选缺集',()=>{selected.clear();for(const i of x.gaps)if(buttons.has(i))selected.add(i);paint()});
   if(x.verified&&!x.stopped&&feeds.some(c=>!c.waitingSite)&&state.connected){
    const offer=(label,nums)=>{
     if(!nums.length)return;
     btn(intro,label,()=>{
      selected.clear();for(const i of nums)selected.add(i);paint();
      const confirm=el(bar,'div','','tools');
      note('本次仅检索并转存第 '+compact(nums)+' 集，不更改追更偏好。',confirm);
      btn(confirm,'确认检索并转存 '+nums.length+' 集',e=>run(e,true,nums,true),'primary');
      btn(confirm,'取消',()=>{selected.clear();paint()});
      confirm.scrollIntoView({block:'nearest'})
     })
    };
    offer('补齐中间缺集',holes);
    if(x.gaps.length>holes.length)offer('补全已播缺集',x.gaps)
   }
   const range=input('集数范围','','text',intro);range.placeholder='1-12,15,18-20';range.maxLength=200;
   btn(intro,'按范围选择',()=>{
    const picks=new Set();
    for(const part of range.value.split(/[,，]/)){
     const m=part.trim().match(/^(\d{1,3})(?:\s*-\s*(\d{1,3}))?$/);
     if(!m||+m[1]<1||+(m[2]||m[1])>total||+m[2]<+m[1]){$('panelError').textContent='请输入 1 至 '+total+' 内的集数，例如 1-3,5';return}
     for(let n=+m[1];n<=+(m[2]||m[1]);n++)picks.add(n)
    }
    $('panelError').textContent='';selected.clear();for(const n of picks)selected.add(n);paint()
   })
  }
  const grid=el(host,'div','','episodeGrid'),bar=el(host,'div','','episodeBar');
  for(let i=1;i<=total;i++){
   const [tone,label]=status(i);
   const b=btn(grid,'',e=>{
    const first=e.shiftKey&&anchor?anchor:i,remove=selected.has(i);
    for(let j=Math.min(first,i);j<=Math.max(first,i);j++)remove?selected.delete(j):selected.add(j);
    anchor=i;paint()
   },tone);
   el(b,'b',String(i).padStart(2,'0'));el(b,'span',label);b.setAttribute('aria-label','第 '+i+' 集 '+label);
   buttons.set(i,b)
  }
  pageNodes(grid,36,'剧集');
  function paint(){
   select.textContent=selected.size===buttons.size?'清空选择':'全选';
   for(const [i,b] of buttons)b.setAttribute('aria-pressed',String(selected.has(i)));
   bar.replaceChildren();
   const nums=[...selected].sort((a,b)=>a-b),targets=nums.length?nums.filter(i=>available.includes(i)):available;
   if(nums.length){
    btn(bar,'已选 '+nums.length+' 集 ×',()=>{selected.clear();paint()});
    if(nums.length===1)btn(bar,'查看版本',()=>tab(1,nums[0]));
    const change=(label,op)=>btn(bar,label,e=>update('episodes',{id:x.id,episodes:nums,op},e));
    if(nums.some(i=>!owned.includes(i)))change('标记已拥有','owned');
    if(nums.some(i=>x.owned?.includes(i)))change('取消手动标记','unown');
    if(nums.some(i=>x.ignored?.includes(i)))change('恢复追更','restore');
    if(nums.some(i=>!owned.includes(i)&&!x.ignored?.includes(i)))change('忽略所选','ignore');
    if(nums.some(i=>inFlight.has(i)||x.issues?.[i]||x.library?.includes(i)))btn(bar,'核对或重试',()=>tasksPanel(0,false,x.id,nums))
   }else{
    if(!x.source_off)btn(bar,x.stop?'恢复追更':'暂停追更',e=>update('batch',{ids:[x.id],op:x.stop?'resume':'pause'},e));
    btn(bar,'重新检查',e=>run(e)).disabled=!feeds.length;
    if(!x.stopped&&feeds.length)btn(bar,'检查并转存本季',e=>run(e,true))
   }
   if(targets.length&&!x.stopped&&feeds.length)btn(bar,'立即补齐 '+targets.length+' 集',e=>run(e,true,targets),'primary')
  }
  paint()
 }
 tab(0)
}
let finding=0, timer, filling=false, subMode='all';
const brokenImages=new Set(),retried=new Set();
let posterTimer;
function schedulePosters(){clearTimeout(posterTimer);posterTimer=setTimeout(()=>{if(!secondary&&!queuedCalls&&logs==='wall'&&!scanning&&!panel.open&&!dialog.open&&Date.now()-lastActivity>=8000)fillPosters()},8500)}
async function wallPage(page=0,mode=state.mode||'all',b){
 const id=++finding,query=$('find').value.trim();
 const s=await invoke(mode!==(state.mode||'all')?'workspace':'wall_page',{op:'view',page,mode,query,sort:$('sort').value,compact:!!state.view?.compact},b);
 if(id===finding&&logs==='wall'&&s)render(s);
}
$('find').oninput=()=>{
 clearTimeout(timer);
 if(!state)return;
 if(!logs){render(state);return}
 ++finding;timer=setTimeout(()=>wallPage(),240);
};
function filterBar(s){
 $('filters').hidden=!!secondary||logs===true||logs==='chase';
 $('sort').hidden=$('density').hidden=logs!=='wall';
 $('sort').value=s.view?.sort||'default';
 $('density').textContent=s.view?.compact?'海报视图':'紧凑列表';
 const wall=logs==='wall';
 $('find').placeholder=wall?'搜索番剧或字幕组':'搜索订阅、标题或字幕组';
 if(wall)$('find').value=s.query||'';
 const chips=$('chips');chips.replaceChildren();
 const tabs=wall?[['all','全部'],['live','追更中'],['gaps','可补集'],['paused','停追与完结'],['issues','需处理']]:[['all','全部'],['direct','资源站追番'],['rss','备用 RSS'],['on','已启用'],['off','已暂停'],['bad','异常']];
 if(wall&&s.counts)for(const [id,label] of [['today','今日更新'],['ended','已完结'],['archived','已归档'],['missing','缺海报']])if(s.counts[id]||s.mode===id)tabs.push([id,label]);
 for(const [id,label] of tabs){
  const b=btn(chips,wall&&s.counts?label+' '+s.counts[id]:label,()=>{if(wall)wallPage(0,id);else{subMode=id;render(state)}});
  b.setAttribute('aria-pressed',String((wall?s.mode||'all':subMode)===id));
 }
 $('batch').hidden=!wall||!s.wall?.length;
 $('posters').hidden=!wall||!s.metadata||!s.wall?.some(x=>x.canCover&&(!x.poster||brokenImages.has(x.id)));
}
async function fillPosters(force=false){
 if(scanning||filling||!state?.metadata)return;
 const missing=state.wall.filter(x=>x.canCover&&(!x.poster||brokenImages.has(x.id))&&(force||(!retried.has(x.id)&&Date.now()/1000-(x.attempt||0)>=21600)));
 if(!missing.length)return;
 filling=true;
 const b=$('posters');b.disabled=true;
 try{
  for(const [i,x] of missing.entries()){
   b.textContent='补图 '+(i+1)+' / '+missing.length;
   if(scanning||(!force&&(i>=2||panel.open||dialog.open||logs!=='wall'||queuedCalls)))break;
   const before=state;retried.add(x.id);
   const s=await invoke('posters',{id:x.id,manual:force,broken:brokenImages.has(x.id),page:state.page,mode:state.mode,query:state.query});
   if(!s||state!==before||logs==='wall'&&$('find').value!==(before.query||''))break;
   brokenImages.delete(x.id);render(s);
  }
 }finally{filling=false;b.disabled=false;b.textContent='补全海报'}
}
$('posters').onclick=()=>fillPosters(true);
async function unknown(offset=0){
 const r=await invoke('unknown',{offset});if(!r)return;
 showPanel('未知种子 · '+r.count);
 note('这些磁链未识别出单集。关联只用于追更墙归类，不改变转存和进度。');
 pageList(body,r.items,5,(group,items)=>{
 for(const item of items){
  const box=el(group,'article');el(box,'strong',item.title);note(item.source+' · '+(item.date||'无发布日期'),box);
  const sel=el(box,'select');sel.setAttribute('aria-label','关联到番剧');el(sel,'option','选择已有番剧').value='';
  for(const [id,name,season] of r.shows)el(sel,'option',name+' · 第 '+season+' 季').value=id;
  btn(box,'关联',e=>{if(sel.value)update('unknown',{id:item.id,dest:sel.value},e)});
  btn(box,'隐藏此条',e=>update('unknown',{id:item.id,dest:'ignore'},e));
 }
 },'待归类资源');
 if(offset)btn(body,'上一批',()=>unknown(offset-25));
 if(offset+25<r.count)btn(body,'下一批',()=>unknown(offset+25));
}
function renderChase(list,s){
 const data=chaseData||{chase:s.chase||[],chaseCounts:s.chaseCounts||{}};
 const counts=data.chaseCounts||{};
 const bar=el(list,'div','','tools chaseFilters');
 for(const [id,label] of [['all','全部'],['transferred','已转存'],['attention','需关注']]){
  const b=btn(bar,label+(counts[id]!=null?' '+counts[id]:''),async e=>{
   chaseFilter=id;
   const r=await invoke('chase_log',{filter:id},e.currentTarget);
   if(r){chaseData=r;if(logs==='chase'&&state)render(state)}
  });
  b.setAttribute('aria-pressed',String(chaseFilter===id));
 }
 note('每轮检查后按番剧记录：已转存标明集数与来源，需关注请按提示处理，无新集紧凑显示。未到检查时间的订阅不会刷屏。',list);
 const days=data.chase||[];
 if(!days.length){el(list,'div','还没有追更记录。点「立即检查」跑一轮，或等下轮自动检查。','empty');return}
 for(const day of days){
  el(list,'h3',day.label,'chaseDay');
  for(const group of day.shows){
   if(group.compact){
    const row=el(list,'div','','chaseCompact');
    el(row,'span',group.name+(group.season?' · 第 '+group.season+' 季':''));
    el(row,'small','无新集'+(group.records.length>1?' × '+group.records.length:'')+' · '+group.records[0].time);
    continue;
   }
   const card=el(list,'article','','chaseCard');
   el(card,'strong',group.name+(group.season?' · 第 '+group.season+' 季':''));
   for(const r of group.records){
    const line=el(card,'div','','chaseLine');
    mark(el(line,'span',r.label),r.result==='transferred'?'green':r.result==='attention'?'red':'gray');
    el(line,'span',(r.episodes?.length?'第 '+compact(r.episodes)+' 集 · ':'')+(r.note||'')+(r.source?' · '+r.source:''));
    el(line,'small',r.time);
   }
  }
 }
}
function savePathPanel(show){
 showPanel(show?'本番存放路径 · '+show.name:'存放路径');
 const current=show?show.savePath:state.savePath;
 let chosen=current?{id:current.id,path:current.path}:null;
 note(show?'只影响这部番的 115 磁链转存；不设置时跟随全局存放路径。':'影响全部订阅的 115 磁链转存；每部番还可单独覆盖。目录由你手动选择；若选成与「整理增强」监控目录相同并保持不改名直送，即可联动由它改名入库。');
 const summary=el(body,'div','','taskRow');
 const describe=()=>summary.textContent='存放到 '+(chosen?chosen.path:(show?'跟随全局存放路径':'跟随 TTD 影视探索目录'));
 describe();
 const renameBox=input('移交前自动改名（配合整理增强时建议关闭）',!!current?.rename,'checkbox');
 const box=el(body,'div');
 async function browse(id='0'){
  box.replaceChildren();note('正在读取 115 目录…',box);
  const dir=await invoke('folders',{id});box.replaceChildren();if(!dir||!body.contains(box))return;
  el(box,'strong',dir.path);
  if(dir.id!=='0'){
   btn(box,'上一级',()=>browse(dir.parent));
   btn(box,'选用当前目录',()=>{chosen=dir;describe();box.replaceChildren()},'primary');
  }
  const folders=el(box,'div');
  for(const [key,name] of dir.folders){
   const line=el(folders,'div','','folderLine');
   btn(line,name+' ›',()=>browse(key),'folderRow');
   btn(line,'选这里',async e=>{
    const picked=await invoke('folders',{id:key},e.currentTarget);
    if(picked&&box.contains(line)){chosen=picked;describe();box.replaceChildren()}
   });
  }
  pageNodes(folders,10,'目录');
 }
 btn(body,'浏览 115 目录',()=>browse());
 const advanced=el(body,'details');el(advanced,'summary','高级：手填目录 CID');
 const cid=input('目录 CID','','text',advanced);
 btn(advanced,'按 CID 选用',async e=>{
  if(!cid.value.trim()){$('panelError').textContent='请填写目录 CID';return}
  const dir=await invoke('folders',{id:cid.value.trim()},e.currentTarget);
  if(dir){chosen=dir;describe();box.replaceChildren()}
 });
 btn(body,'保存存放路径',async e=>{
  if(!chosen){$('panelError').textContent='请先点选一个目录';return}
  const saved=await invoke('save_path',{op:'set',scope:show?'show':'global',sid:show?.id,id:chosen.id,rename:renameBox.checked},e.currentTarget);
  if(saved){panel.close();render(saved);activity('已保存存放路径 · '+chosen.path)}
 },'primary');
 if(current)btn(body,show?'清除本番覆盖，跟随全局':'清除存放路径，跟随 TTD',async e=>{
  const saved=await invoke('save_path',{op:'clear',scope:show?'show':'global',sid:show?.id},e.currentTarget);
  if(saved){panel.close();render(saved);activity('已清除存放路径')}
 });
}
function renderWall(list){
 list.className=state.view?.compact?'wall compact':'wall';
 const shows=state.wall||[];
 const extra=state.unknownCount&&!state.query&&(!state.mode||state.mode==='all')&&(state.page||0)*24+24>=(state.wallCount||0);
 if(!shows.length&&!extra){
  if(state.query||state.mode&&state.mode!=='all'){el(list,'div','没有符合条件的番剧','empty');return}
  const box=el(list,'div','','empty');
  const any=state.cards.length>0;
  el(box,'h3',!state.siteCount&&!any?'先添加资源站':!any?'还没有追番':'暂时没有可显示的番剧');
  note(!any?'添加资源站 → 订阅番剧 → 点击「＋ 追番」':'已有来源可在设置中管理。已归档的番剧可从筛选栏查看。',box);
  if(!state.siteCount)btn(box,'添加资源站',manageSites,'primary');
  else btn(box,'去选番',discoverShows,'primary');
  if(any)btn(box,'查看订阅',()=>$('subs').click());
  return
 }
 if(state.wallCount>24){
  const bar=el(list,'div','','tools pages');
  const turn=async(page,b)=>{await wallPage(page,state.mode,b);$('filters').scrollIntoView({block:'start'})};
  btn(bar,'上一页',e=>turn(state.page-1,e.currentTarget)).disabled=state.page===0;
  const jump=el(bar,'select');jump.setAttribute('aria-label','追更墙页码');
  for(let i=0;i<Math.ceil(state.wallCount/24);i++)el(jump,'option',(i+1)+' / '+Math.ceil(state.wallCount/24)).value=i;
  jump.value=state.page;jump.onchange=()=>turn(+jump.value,jump);
  btn(bar,'下一页',e=>turn(state.page+1,e.currentTarget)).disabled=(state.page+1)*24>=state.wallCount;
 }
 for(const x of shows){
  const card=el(list,'div','','showCard');const a=el(card,'button','','cover');a.onclick=()=>editSeason(x);a.title=x.name;
  const art=el(a,'div','','art');el(art,'b',x.name);
  if(safePoster(x.poster)&&!brokenImages.has(x.id)){const img=el(art,'img');img.loading='lazy';img.alt='';img.referrerPolicy='no-referrer';img.onerror=()=>{img.remove();brokenImages.add(x.id);if(!retried.has(x.id))schedulePosters();el(a,'small','海报加载失败','warn');if(state.metadata&&logs==='wall')$('posters').hidden=false};img.onload=()=>brokenImages.delete(x.id);img.src=x.poster}
  const label=x.orphan?'无来源':x.source_off?'来源未启用':x.stop||x.unfollowed?'已停追':
   Object.keys(x.issues||{}).length||x.pending_check?.length?'需处理':
   x.tracking&&x.tracking!=='追更中'?x.tracking:x.complete?'已收齐':x.stopped?'已停追':x.ended?'已播完':'追更中 · 第 '+x.season+' 季';
  mark(el(art,'span',label),({'已追平':'blue','已收齐':'purple','已播完':'purple','待补集':'orange','需处理':'red','待核实':'yellow'})[label]||(label.startsWith('追更中')?'green':'gray'));
  el(a,'strong',x.name);el(a,'small',Math.max(x.latest,x.aired||0)?'更新至 '+Math.max(x.latest,x.aired||0)+(x.total?' / '+x.total:'')+' 集':'等待资源');
  const bar=el(a,'progress');bar.max=Math.max(1,x.latest,x.aired||0,x.ended?x.total||0:0);if(x.verified)bar.max=Math.max(bar.max,...(x.inventory||[]),...(x.stockGaps||[]));bar.value=((x.verified?x.inventory:x.confirmed)||[]).filter(ep=>ep<=bar.max).length;bar.setAttribute('aria-label','已核实拥有集数');
  const busy=new Set([...(x.unconfirmed||[]),...(x.processing||[]),...(x.downloaded||[]),...(x.pending_check||[]),...(x.queuedEpisodes||[]),...(x.organized||[])]);
  if(x.stockRequired){
   const stock=el(a,'small',inventoryLine(x),'stockLine');
   stock.title=stock.textContent;
   if(x.verified&&x.stock_reason!=='缺号字段待核实'){
    const gaps=(x.stockGaps||[]).length;
    stock.textContent=(x.officialCount?'已播 '+x.officialCount+' 集 · ':'')+'已入库 '+(x.inventory||[]).length+' 集 · '+(gaps?'缺 '+gaps+' 集':x.officialCount?'已播集齐全':'季内无缺号')
    if(gaps)el(a,'small','实际待补 '+(x.gaps||[]).length+' 集'+(x.queuedEpisodes?.length?' · 排队 '+x.queuedEpisodes.length+' 集':'')+(x.organized?.length?' · 待同步 '+x.organized.length+' 集':''))
   }
   else if(Number.isInteger(x.estimatedMissing))stock.textContent='预计缺 '+x.estimatedMissing+' 集 · 库存未匹配';
   else if(!x.verified&&!x.previousStock&&!Number.isInteger(x.summaryMissing))stock.textContent=x.stock_reason||'库存待核实'
  }
  if(busy.size)el(a,'small','转存任务 · '+busy.size+' 集处理中或待确认');
  const issues=Object.keys(x.issues||{}).length+(x.pending_check?.length||0);
  const badge=x.rangeHold?'待确认范围':x.ambiguous?.length?'待确认集号':issues?issues+' 集需处理':x.stale?'待重新检查':x.available.length?'可补 '+x.available.length+' 集':x.complete?'已收齐':x.gaps.length?'待找资源':'';
  const row=el(a,'div','','cardMeta');
  const unknown=x.stockRequired&&!x.verified&&!x.owned?.length;
  if(unknown)bar.hidden=true;
  if(!unknown&&!x.verified)el(row,'span',(x.verified?'已入库 ':'已拥有 ')+bar.value+'/'+bar.max);
  if(x.updates?.length)mark(el(a,'small','今日发现第 '+compact(x.updates)+' 集','ok'),'blue');
  if(x.next_air?.length)el(a,'small','预计 '+x.next_air[0]+' 播出第 '+x.next_air[1]+' 集');
  if(badge)mark(el(row,'span',badge,issues?'warn':'ok'),issues?'red':x.complete?'green':'orange');
  if(x.chase)mark(el(row,'span','进度 '+x.chase.progress_label),'blue');
  if(x.waitingLanding?.length)mark(el(row,'span','等待落地第 '+compact(x.waitingLanding)+' 集'),'orange');
  else if(x.chase?.gaps?.length&&x.verified)mark(el(row,'span','缺第 '+compact(x.chase.gaps)+' 集'),'orange');
  if(x.finishState==='collected_waiting')mark(el(row,'span','已集齐，待确认完结'),'purple');
  const more=el(card,'details','','cardMore');el(more,'summary','快捷操作');
  const feeds=state.cards.filter(c=>x.feeds?.includes(c.id)&&c.enabled);
  if(feeds.length)btn(more,'强制重新检索',e=>checkNow(feeds,e.currentTarget,x.id,false,[],false,true));
  if(feeds.length&&x.available.length&&state.connected)btn(more,'补齐 '+x.available.length+' 集',e=>checkNow(feeds,e.currentTarget,x.id,true,x.available));
  btn(more,'本季任务',()=>tasksPanel(0,false,x.id));
  btn(more,'存放路径',()=>savePathPanel(x));
  if(!x.source_off)btn(more,x.stopped?'恢复本番':'暂停本番',e=>update('batch',{ids:[x.id],op:x.stopped?'resume':'pause'},e));
  btn(more,'删除番剧',()=>deleteShows({kind:'selected',ids:[x.id]}),'danger');
  btn(more,x.archived?'取消归档':'归档本番',e=>update('batch',{ids:[x.id],op:x.archived?'unarchive':'archive'},e));
  if(state.metadata&&x.canCover)btn(more,'刷新本番海报',e=>update('posters',{id:x.id,manual:true,broken:true},e))
 }
 if(extra){
  const card=el(list,'div','','showCard');
  const a=btn(card,'',()=>unknown(),'cover');
  const art=el(a,'div','','art unknown');el(art,'b','未知种子');el(art,'span',state.unknownCount+' 个资源');
  el(a,'strong','待归类');el(a,'small','查看原始标题与来源');
 }
}
async function logDetail(i,e){
 const r=await invoke('log',{index:i},e.currentTarget);if(!r)return;
 showPanel('本轮明细');
 pageList(body,r.holds,5,(group,items)=>{
 for(const [title,ticket] of items){
  el(group,'p',title);note('结果不明，请先核对网盘。编号 '+ticket,group);
  btn(group,'核对 TTD 转存历史',async ev=>{const result=await invoke('history_check',{ticket},ev.currentTarget);if(result)note(result.text)});
  btn(group,'确认网盘未收到，重新入队',async ev=>{
   const b=ev.currentTarget;
   if(await invoke('retry_job',{ticket,confirmed:true},b)){b.disabled=true;b.textContent='已重新入队'}
  })
 }
 },'待核对记录');
 const filter=input('筛选明细','','search',body),out=el(body,'div');
 filter.placeholder='番名、集数或原因';
 filter.oninput=()=>{
 out.replaceChildren();
 const rows=r.details.filter(row=>row.join(' ').toLowerCase().includes(filter.value.trim().toLowerCase()));
 if(!rows.length)note('没有匹配的明细',out);
 pageList(out,rows,10,(group,items)=>{
  for(const [title,why] of items){const row=el(group,'div','','probe');el(row,'p',title);el(row,'small',why)}
 },'运行明细')
 };filter.oninput()
}
// 用实际请求耗时提示等待，不根据时间推算完成百分比。
function elapsed(node,label,valid=()=>node.isConnected){
 const start=performance.now();
 const tick=()=>{
  if(!valid()){clearInterval(timer);return}
  const seconds=Math.floor((performance.now()-start)/1000);
  node.textContent=label+' · 已等待 '+seconds+' 秒'+(seconds>=8?' · 尚未收到返回，请勿重复操作':'')
 };
 const timer=setInterval(tick,1000);tick();
 return ()=>clearInterval(timer)
}
let endWait;
function activity(text,busy=false){
 if(scanning&&busy){
  endWait?.();
  endWait=elapsed($('runTime'),'等待当前请求')
 }
 $('activity').textContent=text;$('activity').classList.toggle('busy',busy);
}
let interrupted='', savedPlan, signaling=false,runId,watchTimer;
function restoreRun(c){
 clearTimeout(watchTimer);
 const meter=$('runProgress'),box=$('runFeedback'),clock=$('runTime');
 const active=c.mode==='running',paused=c.mode==='paused';
 if(!active&&!paused){
  if(box.classList.contains('restored')){
   meter.hidden=clock.hidden=true;box.classList.remove('running','restored');
   activity(c.mode==='stopped'?'本轮已停止':'本轮已结束，请在运行记录查看结果')
  }
  return
 }
 const p=c.progress||{},ids=c.plan?.ids||[],index=p.index||0;
 const current=state.cards.find(v=>v.id===ids[index]);
 box.classList.add('running','restored');
 meter.hidden=false;meter.max=ids.length||1;
 if(!p.phase||['start','verify_stock'].includes(p.phase))meter.removeAttribute('value');
 else meter.value=index+(p.done?1:p.here?p.here/(p.here+(p.queued||1)):0);
 const phase=({start:'准备检查',verify_stock:'核对库存',scan:'同步订阅',discover:'核对栏目',submit_scan:'检查并转存'})[p.phase]||'检查任务';
 const age=Math.max(0,Math.floor(Date.now()/1000-(c.at||Date.now()/1000)));
 const status=c.interrupted?'页面任务中断，点继续重新核对':paused?'已手动暂停':age>=60?'进度未更新，可暂停后继续':'上次进度';
 activity([status,phase,ids.length&&p.phase!=='verify_stock'?'订阅 '+(index+1)+'/'+ids.length+' '+(current?.name||''):'',
  c.plan?.send?'累计受理 '+(p.accepted||0)+' 项':'',p.queued?'排队 '+p.queued+' 项':''].filter(Boolean).join(' · '));
 clock.hidden=!active;clock.textContent=age+' 秒前更新';
 if(active&&!document.hidden)watchTimer=setTimeout(watchRun,4000)
}
async function watchRun(){
 if(!main.isConnected||document.hidden||scanning||signaling||state?.control?.mode!=='running')return;
 const before=state.control;
 try{
  const c=await requestAction('control',{op:'status'});
  if(scanning||signaling||state.control!==before)return;
  if(!c?.mode){restoreRun(before);return}
  state.control=c;controls(c);
  if(c.mode==='idle')$('refresh').click()
 }catch{if(!scanning&&state.control===before)restoreRun(before)}
}
document.addEventListener('visibilitychange',()=>{if(!document.hidden)watchRun()});
function controls(c={}){
 const mode=scanning&&interrupted?interrupted:c.mode;
 const paused=mode==='paused', active=mode==='running'||(scanning&&!interrupted);
 $('controls').hidden=!(active||paused);
 $('hold').textContent=paused?'继续':'暂停';
 $('hold').disabled=signaling||(paused&&scanning);
 $('runTools').hidden=active||paused||signaling||!!secondary||logs!== 'wall';
 if(c.plan)savedPlan=c.plan;
 if(!scanning&&!signaling)restoreRun(c)
}
async function interrupt(op){
 interrupted=op==='pause'?'paused':'stopped';
 activity('正在等待当前批次结束，随后停止派发…',true);
 signaling=true;const wanted=interrupted,run=runId||state.control?.run;
 controls({mode:wanted});
 let c;
 for(let n=0;n<6&&interrupted===wanted;n++){
  try{c=await requestAction('control',{op,run});break}
  catch(err){
   if(err.code!=='PLUGIN_BUSY')break;
   await new Promise(resolve=>setTimeout(resolve,[500,1000,2000,4000,6000,0][n]))
  }
 }
 if(interrupted!==wanted)return;
 signaling=false;
 if(!c||c.problem){controls(state.control);activity('当前页面已停止派发，请刷新核对后台状态');return}
 if(state)state.control=c;
 controls(c);
 activity(op==='pause'?'已请求暂停，已提交的下载将继续':'已停止本轮派发，已提交的下载将继续');
}
$('halt').onclick=()=>interrupt('stop');
$('hold').onclick=async()=>{
 if($('hold').textContent!=='继续')return interrupt('pause');
 const plan=state.control?.plan||savedPlan;
 if(!await invoke('control',{op:'resume',run:state.control?.run}))return;
 interrupted='';state.control={mode:'idle'};controls(state.control);
 if(!plan){activity('已恢复自动检查');return}
 const cards=state.cards.filter(c=>plan.ids.includes(c.id));
 if(!cards.length){activity('原订阅已停用，请重新选择');return}
 await checkNow(cards,$('hold'),plan.season||undefined,plan.send,plan.episodes||[],plan.stockOnly,plan.forceSearch);
};
$('connectMikan').onclick=()=>{
 showPanel('独立追番说明');
 note('打开「订阅番剧」，点击海报查看简介，点「＋ 追番」保存。订阅保存在 TTD，资料来自 Bangumi 或蜜柑，资源来自已启用的站点。追番日历只显示你已追的番剧。');
 note('已添加的旧来源仍保留。可在「我的订阅」暂停，高级设置中填写的旧地址请在原位置清空。');
 btn(body,'订阅番剧',discoverShows,'primary');
 if(state.legacyLogin){
  note('旧版登录会话已停用。清除凭据会保留订阅和追番进度。');
  btn(body,'清除旧版登录凭据',async e=>{
   const b=e.currentTarget;
   if(!b.dataset.confirm){b.dataset.confirm='1';b.textContent='确认清除旧版凭据';return}
   const result=await invoke('account_off',{},b);if(result){render(result);panel.close()}
  })
 }
};
$('stockCheck').onclick=async()=>{
 showPanel('核对库存');
 note('读取 TTD 已同步的影视库存，不需要在这里填写 Emby 密钥。');
 if(!state.connected){note('请先在设置中连接 TTD。');btn(body,'打开设置',()=>{panel.close();openSettings()});return}
 const result=await invoke('libraries');
 if(!result)return;
 if(!result.servers.length){inventoryHelp(body);return}
 const list=el(body,'select');list.setAttribute('aria-label','目标 Emby 服务器');
 if(result.servers.length>1)el(list,'option','请选择服务器').value='';
 for(const row of result.servers)el(list,'option',row.name).value=row.id;
 if(result.selected&&result.servers.some(x=>x.id===result.selected))list.value=result.selected;
 const msg=el(body,'p',state.stock||'','muted');
 const verify=btn(body,state.stockPending?'继续核对':'重新核对',async e=>{
  if(!list.value){msg.textContent='请选择一个服务器';return}
  const s=await invoke('verify_stock',{server:list.value},e.currentTarget);
  if(s){
   render(s);verify.textContent=s.stockPending?'继续核对':'重新核对';
   msg.textContent=stockSummary(s);
   if(s.counts?.gaps)btn(body,'查看可补集番剧',()=>{panel.close();switchPage('wall');$('find').value='';wallPage(0,'gaps')})
  }
 },'primary')
};
$('calendar').onclick=async()=>{
 switchPage('calendar');
 const body=$('secondary'),busy=note('读取播出安排…',body);
 const r=await invoke('calendar');
 if(!body.contains(busy))return;
 busy.remove();
 const tabs=el(body,'div','','tools'),content=el(body,'div');
 const now=btn(tabs,'今天',()=>draw(true)),all=btn(tabs,'全部追番',()=>draw(false));
 btn(tabs,'发现新番',discoverShows);
 if(!r?.items?.length&&!r?.weekly?.length){
  now.disabled=all.disabled=true;note(r?'暂无已知播出安排。':'读取失败，请稍后重试。',content);
  btn(tabs,'重新读取',()=>{recentReads.clear();$('calendar').click()});return
 }
 const entries=[...(r.items||[]),...(r.weekly||[]).map(([day,name,id])=>[day,name,null,id])];
 const today='星期'+'日一二三四五六'[new Date(Date.now()+28800000).getUTCDay()];
 const isToday=date=>String(date).replace('天','日')===today||date===new Date(Date.now()+28800000).toISOString().slice(0,10);
 entries.sort((a,b)=>Number(isToday(b[0]))-Number(isToday(a[0])));
 function draw(only){
 calendarToday=only;
 now.setAttribute('aria-pressed',String(only));all.setAttribute('aria-pressed',String(!only));
 content.replaceChildren();
 const visible=only?entries.filter(row=>isToday(row[0])):entries;
 if(!visible.length)note('今天没有已追番剧播出。',content);
 pageList(content,visible,10,(group,items)=>{
 for(const [date,title,episode,id] of items)btn(group,(isToday(date)?'今天 · ':'')+date+'　'+title+(episode?' · 第 '+episode+' 集':' · 周播'),async e=>{
  const x=await invoke('workspace',{op:'show',id},e.currentTarget);if(x?.show)editSeason(x.show)
 })
 },'播出安排')
 }
 draw(calendarToday);window.scrollTo(0,positions.get('calendar')||0)
};
$('scheduleToggle').onclick=async e=>{
 const c=await invoke('control',{op:state.control?.auto===false?'on':'off'},e.currentTarget);
 if(c){state.control=c;render(state);activity(c.auto?'自动检查已恢复':'已暂停定时检查及后台移交，仍可手动检查')}
};

let expiryTimer;
function fresh(c){return c.preview&&Date.now()/1000-c.preview.at<900}
function sendLabel(cards){
 if(!cards.length||!cards.every(fresh))return '检查并转存';
 const keys=new Set(cards.flatMap(c=>c.preview.keys||[]));
 const exact=cards.every(c=>c.preview.keys?.length===c.preview.count);
 return exact&&keys.size?'转存已匹配资源（'+keys.size+'）':'检查并转存'
}
function showMatches(cards){
 $('sendNow').textContent=sendLabel(cards);
 const ready=cards.filter(fresh),box=$('matches');
 $('all').textContent=ready.length?'重新同步':'同步订阅';
 box.replaceChildren();box.hidden=!ready.length;
 if(!ready.length)return;
 const titles=[...new Set(ready.flatMap(c=>c.preview.titles||[]))];
 const time=Math.min(...ready.map(c=>c.preview.at));
 el(box,'summary',when(time)+' · 已同步 '+ready.length+'/'+cards.length+' 个订阅 · '+(state.siteCount||0)+' 个资源站已启用 · '+(state.stockReport?.verified?'库存已核实 '+state.stockReport.verified+' 部 · ':'')+(titles.length?'查看匹配结果':'暂无匹配集数'));
 if(box.open)draw();
 box.ontoggle=()=>{if(box.open&&box.children.length===1)draw()};
 function draw(){
  note('15 分钟内复用检索结果。转存前重新检查偏好、库存和在途任务。每个订阅最多展示 6 条。',box);
  pageList(box,titles,6,(host,rows)=>rows.forEach(t=>el(host,'p',t)),'匹配结果')
 }
}
async function scan(c,b,brief=false,forceSearch=false){
 activity((scanning?'订阅 '+($('runProgress').value+1)+' / '+$('runProgress').max+' · ':'')+'正在读取 '+c.name+'…',true);
 let s=await invoke('scan',{id:c.id,prechecked:scanning,brief,forceSearch,run:runId},b);
 if(!s){activity('订阅检查失败，请稍后重试');return}
 feedResults.delete(c.id);if(!brief)render(s);
 let pending=s.cards.find(v=>v.id===c.id)?.pending||0,total=pending,budget=2;
 while(pending>0&&!interrupted&&budget-->0){
  activity('正在核对蜜柑栏目 · 还剩 '+pending+' 项',true);
  const r=await invoke('discover',{id:c.id,brief:true,run:runId});
  if(!r){activity('历史检查中断，已保留进度');return}
  pending=r.pending;total=Math.max(total,pending);
  if(!brief&&(!pending||(total-pending)%5===0)){s=await invoke('status');if(!s){activity('未能刷新历史，已保留进度');return}render(s)}
 }
 if(!scanning){activity('已添加订阅，首次预览完成');await fillPosters()}
 return s
}
function stockSummary(s){
 const r=s.stockReport;
 return (s.stock||'库存尚未核对')+(r?' · 已核实 '+r.verified+' 部'+(r.known?' · 已知缺 '+r.gaps+' 集':' · 缺集数未知')+' · 未核实 '+r.unknown+' 部':'')
}
async function syncStock(progress,stop=()=>false,reuse=false){
 let result;
 for(let i=0;i<4&&!stop();i++){
  progress(result?.stock||'正在读取 TTD 库存…');
  result=await invoke('verify_stock',{reuse,run:reuse?runId:undefined});
  if(!result?.stockPending)break
 }
 return result
}
async function checkNow(cards,b,season,send=false,episodes=[],stockOnly=false,forceSearch=false){
 if(scanning||!state)return;
 const reasons=new Set();
 interrupted='';
 const selected=(b===$('all')||b===$('sendNow'))?state.cards.filter(c=>c.enabled&&!c.waitingSite):cards;
 savedPlan={ids:selected.map(c=>c.id),season,send,episodes,stockOnly,forceSearch};
 const skips={},reused=[],startedAtStock=lastStock;
 const summary=()=>Object.entries(skips).map(([k,n])=>k+' '+n+' 部').join(' · ');
 scanning=true;b.disabled=true;$('all').disabled=$('sendNow').disabled=true;clearTimeout(posterTimer);
 const feedback=$('runFeedback'),clock=$('runTime');
 clearTimeout(watchTimer);feedback.classList.remove('restored');feedback.classList.add('running');clock.hidden=false;
 activity(send?'准备检查并转存…':'准备同步订阅…',true);
 let failed=0,used=0,queued=0,miss=0,stopped=false,pausedDrive='';
 try{
  const started=await invoke('control',{op:'start',...savedPlan});
  if(interrupted)return;
  if(!started){interrupted='blocked';activity($('error').textContent||'未能开始任务，请重试');return}
  runId=started.run;state.control=started;
  $('runProgress').hidden=false;$('runProgress').removeAttribute('value');
  controls(started);
  let latest=state;
  if(interrupted)return;
  cards=latest.cards.filter(c=>c.enabled&&!c.waitingSite&&(b===$('all')||b===$('sendNow')||cards.some(v=>v.id===c.id)));
  if(latest.connected&&latest.inventoryEnabled!==false&&!(send&&Date.now()-lastStock<55000&&!latest.stockPending)){
   const stock=await syncStock(text=>activity(text,true),()=>!!interrupted,true);
   if(interrupted)return;
   if(!stock||stock.stockPending){activity(stock?.stock||'库存核对失败，请稍后重试');return}
   lastStock=Date.now();latest=stock;
   render(stock)
  }
  if(latest.connected&&latest.inventoryEnabled!==false&&!forceSearch&&!season&&lastStock){
    const options=new Map(latest.cards.map(c=>[c.id,c]));
    cards=cards.map(c=>options.get(c.id)||c).filter(c=>{
     if(!c.skip||c.skipUntil&&Date.now()/1000>=c.skipUntil)return true;
     if(latest===state&&startedAtStock===lastStock)reused.push(c.id);
     skips[c.skip]=(skips[c.skip]||0)+1;return false
    });
    cards.sort((a,b)=>Number(!!b.resumeQueue)-Number(!!a.resumeQueue))
  }
  if(interrupted)return;
  if(!cards.length){activity(summary()?summary()+' · 本轮无需检索':'没有启用的订阅');return}
  if(send&&!latest.connected){activity('请先在设置中填写 OpenAPI 令牌');return}
  const meter=$('runProgress');meter.hidden=false;meter.max=cards.length;meter.value=0;
  for(const [i,c] of cards.entries()){
   meter.value=i;
   if(interrupted)return;
   const s=send?latest:await scan(c,null,i<cards.length-1,forceSearch);
   if(interrupted)return;
   if(!s){failed++;reasons.add($('error').textContent||'订阅读取失败');continue}
   if(!send&&s.skipped?.length)for(const k of s.skipped)skips[k]=(skips[k]||0)+1;
   miss+=s.cards.find(v=>v.id===c.id)?.failedHistory||0;
   if(send&&!stopped){
    let receipt='',sentHere=0,deferrals=0;
    while(true){
     if(interrupted)return;
     const resumeQueue=!!c.resumeQueue&&!season&&!forceSearch&&!stockOnly;
     const stage=resumeQueue?'继续未提交任务':sentHere?'继续转存':'检索、选源并转存';
     activity((summary()?summary()+' · ':'')+'订阅 '+(i+1)+'/'+cards.length+' · '+c.name+' · '+stage+' · 累计受理 '+used+' 项'+receipt,true);
     const r=await invoke('submit_scan',{id:c.id,resumeQueue,confirmed:true,season,episodes,stockOnly,forceSearch,prechecked:true,quickBatch:true,run:runId});
     if(interrupted)return;
     if(!r){failed++;stopped=true;break}
     if(r.sourceFailed){failed++;reasons.add(c.name+' · '+r.reason);break}
     if(r.drivePaused){
      pausedDrive=r.reason;used+=r.accepted;queued+=r.queued||0;stopped=true;break
     }
     if(r.incomplete&&!r.waitSeconds&&!r.stageBlocked&&!r.batchError)failed++;
     if(r.stageBlocked||r.batchError){
      failed++;stopped=true;used+=r.accepted;queued+=r.queued||0;
      $('error').textContent=r.reason;break
     }
     if(r.skipped?.length){for(const k of r.skipped)skips[k]=(skips[k]||0)+1}
     else if(r.reason&&!r.accepted)reasons.add(r.reason);
     used+=r.accepted;sentHere+=r.accepted;
     receipt=(r.scanned?' · 本批扫描 '+r.scanned+' 条':'')+(r.episodes?.length?' · 刚受理第 '+r.episodes.join('、')+' 集':'')+' · 本订阅排队 '+(r.queued||0)+' 项';
     if(r.accepted&&r.queued)meter.value=i+sentHere/(sentHere+r.queued);
     if(r.accepted)deferrals=0;
     if(r.waitSeconds&&r.queued){
      if(++deferrals>3||r.waitSeconds>5){
       queued+=r.queued;pausedDrive='网盘操作间隔保护 · '+when(Date.now()/1000+r.waitSeconds)+' 后可继续';stopped=true;break
      }
      for(let left=r.waitSeconds;left>0&&!interrupted;left--){
       activity(c.name+' · 已受理 '+used+' 项 · 本订阅排队 '+r.queued+' 项 · '+left+' 秒后继续',true);
       await new Promise(resolve=>setTimeout(resolve,1000))
      }
      continue
     }
     if(!r.accepted||!r.queued){queued+=r.queued||0;break}
    }
    if(stopped)break
   }
  }
  if(!stopped)meter.value=cards.length;
  const reason=$('error').textContent;
  if(send||failed){
   activity('正在刷新结果 · 已确认受理 '+used+' 项'+(stopped?' · 提交中断':''),true);
   const fresh=await invoke('status');
   if(interrupted)return;
   if(fresh)render(fresh);else{failed++;reasons.add('页面刷新失败，请到任务中心核对')}
  }
  const msg=reason.includes('115 校验失败')?reason+' · 已受理 '+used+' 项 · 排队 '+queued+' 项':(failed?'部分检查未完成':'检查完成')+(summary()?' · '+summary():'')+(send?' · 已确认受理 '+used+' 个任务':' · 未提交下载')+
    (reasons.size?' · '+[...reasons].slice(0,2).join('，'):'')+
    (queued?' · 排队 '+queued:'')+(miss?' · '+miss+' 个栏目历史待核实':'')+
    (stopped?' · 提交中断，请先核对运行记录':'')+(reason?' · '+reason:'');
  if(pausedDrive){
   activity(pausedDrive+' · 已受理 '+used+' 项 · 本订阅排队 '+queued+' 项，进度已保留')
  }else if(reason.includes('115 校验失败')){
   state.stageError=reason;$('error').textContent='';signals();
   activity('已受理 '+used+' 项 · 排队 '+queued+' 项，未提交任务已保留')
  }else{activity(msg);TTD.notify(msg,failed||miss?'warning':'success')}
 }finally{
  endWait?.();endWait=null;clock.hidden=true;feedback.classList.remove('running');
  $('runProgress').hidden=true;
  if(!interrupted){
   const final=await invoke('control',{op:'finish',run:runId,reused,detached:stopped&&!pausedDrive});
   if(final?.mode)state.control=final;
   if(final?.lastCheck){state.lastCheck=final.lastCheck;state.nextCheck=final.nextCheck;renderTimes(state)}
  }
  runId=undefined;scanning=false;
  controls(state.control);
  if(interrupted==='paused'&&state.control?.mode!=='paused')activity('已暂停，继续时将跳过已提交的任务');
  if(interrupted==='stopped')activity('已停止本轮，已提交的下载将继续');
  b.disabled=false;$('sendNow').disabled=$('all').disabled=!state.cards.some(c=>c.enabled&&!c.waitingSite);
  if(logs==='wall')schedulePosters()
 }
}
$('sendNow').onclick=()=>checkNow([], $('sendNow'),undefined,true);
$('all').onclick=()=>checkNow(state.cards.filter(c=>c.enabled&&!c.waitingSite),$('all'));
$('wall').onclick=()=>switchPage('wall');


async function viewSettings(toggle){
 const s=await invoke('workspace',{op:'view',mode:state.mode||'all',sort:$('sort').value,compact:toggle?!state.view?.compact:!!state.view?.compact,query:state.query});
 if(s)render(s)
}
$('sort').onchange=()=>viewSettings(false);
$('density').onclick=()=>viewSettings(true);
$('undo').onclick=e=>update('workspace',{op:'undo'},e);
async function manageSites(){
 showPanel('资源管理');
 const host=el(body,'div');
 const data=await invoke('sites',{op:'list'});
 if(!data||!body.contains(host))return;
 function draw(data){
  host.replaceChildren();
  const imports=el(host,'details');el(imports,'summary','批量导入');
  const mode=choice(imports,'来源类型',[['auto','自动识别'],['site','资源站'],['rss','备用 RSS']]);
  const urls=el(imports,'textarea');urls.rows=5;urls.placeholder='每行一个官网或 RSS 地址';urls.setAttribute('aria-label','批量地址');
  note('只导入可信地址。自动识别常见 RSS 路径，其他订阅请指定类型。',imports);
  const report=el(imports,'p');let stopped=false;
  const cancel=btn(imports,'停止导入',()=>{stopped=true});cancel.hidden=true;
  const submit=btn(imports,'开始导入',async()=>{
   const lines=[...new Set(urls.value.split(/\r?\n/).map(x=>x.trim()).filter(Boolean))];
   if(!lines.length||lines.length>50){report.textContent='每次请输入 1 至 50 条地址';return}
   stopped=false;submit.disabled=true;cancel.hidden=false;
   let ok=0,skip=0,i=0;const failed=[],errors=[];
   for(const url of lines){
    if(stopped||!body.contains(host)||!panel.open)break;
    report.textContent='正在导入 '+(++i)+' / '+lines.length;
    const rss=mode.value==='rss'||mode.value==='auto'&&/(?:[/.](?:rss|atom|feed|xml)(?:[/?#.]|$)|[?&]page=rss)/i.test(url);
    try{
     let r;
     if(rss){
      const info=await requestAction('preview',{url});
      if(info?.key&&!stopped&&body.contains(host)&&panel.open)r=await requestAction('add',{url,key:info.key,name:info.name||'备用 RSS'});
      else throw Error(info?.problem||'未添加')
     }else r=await requestAction('sites',{op:'add',url,unique:true});
     if(!r||r.problem)throw Error(r?.problem||'未添加');
     if(r.duplicate)skip++;else ok++
    }catch(err){
     if(/已经添加/.test(err.message)){skip++;continue}
     failed.push(url);errors.push('第 '+i+' 行 · '+(/超时/.test(err.message)?'超时':'无法识别或连接，请核对类型及地址'))
    }
   }
   if(!body.contains(host))return;
   urls.value=failed.concat(lines.slice(i)).join('\n');report.textContent='成功 '+ok+' · 重复 '+skip+' · 失败 '+failed.length+' · 未处理 '+(lines.length-i)+' '+errors.join(' / ');
   submit.disabled=false;cancel.hidden=true;submit.textContent=urls.value?'重试剩余项':'开始导入';
   if(ok){
    $('refresh').click();
    const latest=await invoke('sites',{op:'list'});
    if(latest&&body.contains(host)){
     draw(latest);
     const fresh=host.firstChild;fresh.open=true;
     fresh.querySelector('textarea').value=urls.value;fresh.querySelector('select').value=mode.value;
     fresh.append(report)
    }
   }
  },'primary');
  btn(imports,'导出站点顺序',()=>{const field=el(imports,'textarea');field.readOnly=true;field.value=data.items.map(x=>'https://'+x.host).join('\n');field.select()});
  async function change(op,b,params={}){
   const result=await invoke('sites',{op,...params,refresh:true,mode:state.mode,page:state.page,wallQuery:state.query},b);
   if(result?.view)render(result.view)
   if(result&&body.contains(host)){draw(result);TTD.notify(op==='test'?'站点可用':'已更新','success')}
  }
  function group(scope,items){
   const box=el(host,'section'),ids=items.map(x=>x.id||x.host),selected=new Set();
   el(box,'h3',(scope==='site'?'资源站':'备用 RSS')+' · '+ids.length);
   const bar=el(box,'div','','tools');
   const checks=[];
   btn(bar,'全选',()=>{const on=checks.some(x=>!x.checked);for(const x of checks){x.checked=on;x.onchange()}});
   for(const [action,text] of [['enable','启用'],['disable','停用'],['remove','移除']]){
    const b=btn(bar,text,()=>{
     if(!selected.size)return;
     if(action==='remove'&&b.dataset.ask!==JSON.stringify([...selected])){b.dataset.ask=JSON.stringify([...selected]);b.textContent='确认移除 '+selected.size+' 项';return}
     change('batch',b,{action,scope,ids:[...selected],confirmed:true})
    })
   }
   let from;
   function move(i,to){
    if(i==null||to<0||to>=ids.length||i===to)return;
    const order=ids.slice();order.splice(to,0,...order.splice(i,1));change('batch',null,{scope,action:'order',ids:order})
   }
   function row(item){
    const id=item.id||item.host,i=ids.indexOf(id),line=el(box,'div','','taskRow'),tools=el(line,'div','','tools');
    const check=el(tools,'input');check.type='checkbox';check.setAttribute('aria-label','选择 '+(item.name||id));check.disabled=!!item.locked;
    if(!item.locked)checks.push(check);
    check.onchange=()=>check.checked?selected.add(id):selected.delete(id);
    el(tools,'strong',(i+1)+' · '+(item.name||id));
    line.draggable=true;line.ondragstart=()=>from=i;line.ondragend=()=>from=null;line.ondragover=e=>e.preventDefault();line.ondrop=e=>{e.preventDefault();move(from,i)};
    if(i){btn(tools,'置顶',()=>move(i,0));btn(tools,'上移',()=>move(i,i-1))}
    if(i<ids.length-1)btn(tools,'下移',()=>move(i,i+1));
    if(scope==='rss')note((item.enabled?'启用':'停用')+(item.locked?' · 本体设置管理':''),line);
    return line
   }
   return {row,selected,bar}
  }
  const strategy=choice(host,'检索方式',[['ordered','按站点顺序查找'],['compare','综合比较全部站点']],data.strategy||'ordered');
  strategy.onchange=()=>change('strategy',strategy,{value:strategy.value});
  const sites=group('site',data.items),healthRows=new Map(),bad=new Set(data.items.filter(x=>x.health&&x.health!=='可用').map(x=>x.host));
  let testing=false,abort=false;
  const stop=btn(sites.bar,'停止测试',()=>{abort=true;stop.textContent='正在停止…'});stop.hidden=true;
  const summary=note('',host);
  async function testSites(ids){
   if(testing)return;
   if(!ids.length){summary.textContent='没有待测站点';return}
   testing=true;abort=false;stop.hidden=false;
   let done=0,ok=0;
   try{
    for(let i=0;i<ids.length&&!abort&&body.contains(host)&&panel.open;i+=3){
     summary.textContent='仅测试站点 · '+done+' / '+ids.length;
     const result=await invoke('sites',{op:'health',ids:ids.slice(i,i+3)});
     if(!result?.reports)break;
     for(const r of result.reports){
      done++;if(r.status==='可用'){ok++;bad.delete(r.host)}else bad.add(r.host);
      healthRows.get(r.host).textContent=r.status+' · '+r.ms+' ms · 有效样本 '+r.samples
     }
    }
   }finally{summary.textContent=(abort?'已停止 · ':'')+'已测 '+done+' · 可用 '+ok+' · 待核对 '+(done-ok);stop.hidden=true;stop.textContent='停止测试';testing=false}
  }
  btn(sites.bar,'测试全部',()=>testSites(data.items.map(x=>x.host)));
  btn(sites.bar,'测试选中',()=>testSites([...sites.selected]));
  btn(sites.bar,'重试异常',()=>testSites([...bad]));
  for(const site of data.items){
   const line=sites.row(site);
   const output=note([site.enabled?'启用':'已停用',site.health||(site.checked?'已检测':'未检测'),site.ms!=null&&site.ms+' ms'].filter(Boolean).join(' · '),line);
   healthRows.set(site.host,output);
   const tools=el(line,'div','','tools');
   if(site.lastOK||site.failures)note([site.lastOK&&('上次成功 '+relative(site.lastOK)),site.failures&&('连续失败 '+site.failures+' 次')].filter(Boolean).join(' · '),line);
   if(site.resume_at>Date.now()/1000)note('连续失败，后台暂缓至 '+when(site.resume_at)+'。可立即检测。',line);
   for(const [op,label] of [['test','重新检测'],['toggle',site.enabled?'暂停站点':'启用站点'],['remove','移除站点']]){
    const b=btn(tools,label,()=>{
     if(op==='remove'&&!b.dataset.ask){b.textContent='确认移除';b.dataset.ask='1';return}
     if(op==='test')return testSites([site.host]);
     change(op,b,{host:site.host})
    })
   }
  }
  const feeds=group('rss',data.rss||[]);for(const item of data.rss||[])feeds.row(item);
  btn(feeds.bar,'添加备用 RSS',()=>$('backupFeed').click());
  const active=data.items.filter(x=>x.enabled);
  if(!active.length)note(data.items.length?'所有资源站已暂停，追番名单保留。':'尚未添加资源站，输入官网即可开始。',host);
  const select=choice(host,'搜索范围',[['','全部启用站点'],...active.map(x=>[x.host,x.host])]);
  const term=input('资源片名','','search',host);term.maxLength=60;
  const find=btn(host,'试搜资源',async e=>{
   results.replaceChildren();note('检索中…',results);
   const r=await invoke('sites',{op:'search',query:term.value,host:select.value},e.currentTarget);
   results.replaceChildren();if(!r)return;
   note('去重后 '+r.count+' 条，最多显示 100 条。'+(r.failed.length?'暂不可用 · '+r.failed.join('、'):''),results);
   pageList(results,r.items,8,(box,items)=>{
    for(const row of items){const p=el(box,'p',row.title);el(p,'small',' · '+row.host,'muted')}
   },'试搜结果')
  });find.disabled=!active.length;
  const results=el(host,'div');
  el(host,'h3','追番预设');
  const preset=choice(host,'全局偏好',[['','跟随插件设置'],['daily','日常追番 · 1080P 简体'],['quality','高画质 · 4K HEVC'],['small','节省空间 · 720P 小体积'],['fast','极速追更 · 优先最早发现']],data.preset);
  btn(host,'保存预设',e=>change('preset',e.currentTarget,{value:preset.value}));
  btn(host,'进入订阅番剧',discoverShows,'primary');
  btn(host,'返回追更设置',setup)
 }
 draw(data)
}
$('sites').onclick=manageSites;
function setup(){
 if(!state){activity('等待读取订阅后再打开追更设置。');return}
 showPanel('设置');panel.classList.add('wide');
 const layout=el(body,'div','','settingsLayout'),tabs=el(layout,'div','','settingsNav'),content=el(layout,'div');
 const groups=new Map();
 function category(name){
  const box=el(content,'section');el(box,'h3',name);
  const b=btn(tabs,name,()=>activate(name));
  groups.set(name,{box,b});return box
 }
 function activate(name){
  for(const [key,{box,b}] of groups){box.hidden=key!==name;b.setAttribute('aria-pressed',String(key===name))}
  panel.scrollTop=0
 }
 const base=category('连接与入门'),policy=category('追更策略'),disk=category('下载与保存'),stock=category('库存管理'),auto=category('后台与限额'),resources=category('资源偏好'),records=category('记录与诊断'),storage=category('数据管理');
 note('配置本体和网盘，添加资源站，再选择要追的番剧。',base);
 const sources=el(base,'div','','tools');
 btn(sources,'基础设置',()=>{panel.close();openSettings()});
 btn(sources,'选择保存位置',wizard);
 btn(sources,'管理资源站与预设',manageSites);
 btn(sources,'订阅番剧',discoverShows,'primary');
 btn(base,'追番说明',()=>$('connectMikan').click());
 btn(disk,'保存位置',wizard,'primary');btn(disk,'115 文件命名',stagePanel);
 note(state.stage?.enabled?'115 中转已开启':'可在此配置网盘目录、暂存和移交。',disk);
 btn(stock,'核对库存',()=>$('stockCheck').click(),'primary');inventoryHelp(stock);
 note('按优先级查找资源站和备用 RSS。也可在番剧详情单独调整字幕与画质。',resources);
 btn(resources,'来源与画质预设',manageSites);btn(resources,'添加备用 RSS',()=>$('backupFeed').click());
 btn(records,'运行记录',()=>{panel.close();switchPage(true)});
 btn(records,'测试本体连接',()=>{panel.close();$('test').click()});
 const checksSwitch=btn(auto,'',async e=>{
  const c=await invoke('control',{op:'checks',enabled:!!state.control?.checksOff},e.currentTarget);
  if(c){state.control=c;render(state);labelChecks()}
 });
 function labelChecks(){checksSwitch.textContent=state.control?.checksOff?'开启自动检查':'关闭自动检查（保留下载跟踪）'}
 labelChecks();
 const backgroundSwitch=btn(auto,'',async e=>{
  const c=await invoke('control',{op:state.control?.auto===false?'on':'off'},e.currentTarget);
  if(c){state.control=c;render(state);labelSwitch()}
 });
 function labelSwitch(){backgroundSwitch.textContent=state.control?.auto===false?'恢复自动检查':'关闭自动检查和后台移交'}
 labelSwitch();
 note('当前检查间隔 '+(state.interval||6)+' 小时。限额与追更方式一起保存。',auto);
 btn(auto,'调整检查间隔',()=>{panel.close();openSettings()});
 const start=el(body,'div');
 note($('apiSignal').textContent+' · '+(state.connected?(apiResult?.targets||[]).filter(d=>d.ready).map(d=>drive(d.id)+' '+locationText(d)).join(' / ')||'请核对网盘目录':'转存需要在 TTD 设置中填写令牌'),start);
 const tools=el(start,'div','','tools');
 btn(tools,'一键自检',async e=>{
  const b=e.currentTarget;b.disabled=true;
  body.querySelector('.diagnosis')?.remove();
  const r=el(body,'div','','taskRow diagnosis');tools.after(r);
  r.setAttribute('aria-live','polite');r.scrollIntoView({block:'nearest'});
  let current;
  try{
   current=await testConnections(r);
   if(!current||!body.contains(b))return;
   const msg=el(r,'p','正在核对 TTD 库存…');
   if(!current.connected)msg.textContent='库存未检查，请在基础设置填写 OpenAPI 令牌。';
   else if(current.inventoryEnabled===false)msg.textContent='已关闭库存核对。';
   else{
    const stock=await syncStock(text=>msg.textContent=text);
    if(!body.contains(b))return;
    if(stock){current=stock;render(stock)}else current={...current,stock:'库存读取失败'}
    msg.textContent=stock?stockSummary(stock):'库存读取失败，请检查 OpenAPI 权限或稍后重试。'
   }
  }finally{b.disabled=false}
  if(!body.contains(b))return;
  const net=current.network||{};
  note('今日插件请求（上次刷新时） · 蜜柑 '+(net.mikan||0)+' · 其他站点 '+(net.rss||0)+' · 库存 '+(net.inventory||0)+' · 其他 TTD '+(net.ttd||0)+'。不含浏览器图片和本体后台任务。',r);
  const report=el(r,'textarea');report.readOnly=true;report.setAttribute('aria-label','脱敏诊断信息');
  report.value=JSON.stringify({version:TTD.info?.version,inventory:current.inventoryEnabled&&current.connected?current.stock:undefined,network:net,feeds:state.cards.length,failed:state.cards.filter(c=>c.error).length,api:$('apiSignal').dataset.tone,active:state.active,autoFill:state.autoFill,shows:state.totalShows,issues:state.counts?.issues});
  report.onclick=()=>report.select();note('点击选中脱敏诊断信息，可复制给开发者。',r)
 });
 base.append(start);
 const guide=el(body,'details');el(guide,'summary','在哪里配置 Emby 库存？');inventoryHelp(guide);
 start.append(guide);
 const marker=el(body,'div');
 if(state.reviewPolicy)note('旧版补番与画质升级已暂缓，未提交队列请在任务中心「已保留防重」核对。原设置保留，确认后可选择跟随 TTD 插件设置。');
 const mode=choice(body,'追更方式',[['host','自定义 · 跟随 TTD 插件设置'],['new','标准追番 · 仅追新，不补缺（推荐）'],['fill','追新并补全所有已播集'],['view','仅查看更新']],state.policy||'host');
 const info=note('');
 mode.onchange=()=>info.textContent=({host:'自定义模式，使用本体的转存、补番和画质升级开关及单番偏好。',new:'仅保存新集，补旧集请手动选择。自动画质升级关闭。',fill:'可能转存大量旧集。库存过期或无法核实会暂缓自动补集。',view:'定时检查不提交新下载，已提交的任务继续处理。'})[mode.value];
 mode.onchange();
 note('当前 '+$('saveSignal').textContent+' · '+$('fillSignal').textContent+'。更改本体自动转存或补番设置后，请重新核对追更方式。');
 const quota=el(body,'details');el(quota,'summary','每轮自动任务限额');
 const fields={};
 for(const [key,title,value] of [['total','自动转存总数',10],['pending','待提交上限',10],['fill','补番总数',5],['season','单部补番',2],['active','115 中转同时下载',5],['upgrade','画质升级',1]]){
  fields[key]=input(title,state.limits?.[key]??value,'number',quota);fields[key].min=1;fields[key].max=50
 }
 note('每项 1–50。手动选集不计入自动补番额度。TTD 直转无法读取实时在途数。',quota);
 const save=btn(body,'保存追更方式',e=>{
  if(mode.value==='fill'&&!save.dataset.ask){save.dataset.ask='1';save.textContent='确认补全所有已播集';return}
  update('workspace',{op:'policy',mode:mode.value,limits:Object.fromEntries(Object.entries(fields).map(([k,v])=>[k,+v.value]))},e)
 },'primary');
 mode.addEventListener('change',()=>{delete save.dataset.ask;save.textContent='保存追更方式'});
 while(marker.nextSibling)policy.append(marker.nextSibling);
 marker.remove();auto.append(quota);quota.open=true;
 btn(auto,'保存限额',()=>{if(mode.value==='fill'){activate('追更策略');save.click()}else save.click()},'primary');
 btn(policy,'调整任务限额',()=>activate('后台与限额'));
 note('用于恢复订阅和单番偏好，导出文件请妥善保管。',storage);
 if(state.orphanCount)btn(storage,'清理无来源番剧',()=>$('cleanOrphans').click());
 const advanced=el(storage,'details');advanced.open=true;el(advanced,'summary','高级设置与偏好备份');
 activate('连接与入门');
 btn(advanced,'打开 TTD 插件设置',()=>{panel.close();openSettings()});
 btn(advanced,'115 文件命名',stagePanel);
 btn(advanced,'强制重新检索全部订阅',e=>{
  panel.close();checkNow(state.cards.filter(c=>c.enabled&&!c.waitingSite),e.currentTarget,undefined,false,[],false,true)
 });
 note('强制检索会跳过追平判断和检索缓存，仅刷新资源，不转存。',advanced);
 const archive=el(advanced,'details');el(archive,'summary','独立追番名单备份');
 note('仅包含番剧编号、名称和季号。恢复时跳过已有番剧，新恢复的订阅默认暂停。',archive);
 const data=el(archive,'textarea');data.setAttribute('aria-label','追番名单');
 btn(archive,'导出追番名单',async e=>{
  const r=await invoke('workspace',{op:'list_export'},e.currentTarget);
  if(r){data.value=JSON.stringify(r);data.select()}
 });
 btn(archive,'从文本恢复名单',async e=>{
  const r=await invoke('workspace',{op:'list_restore',data:data.value},e.currentTarget);
  if(r){panel.close();render(r);TTD.notify('已恢复 '+r.restored+' 部，请在我的订阅中启用','success')}
 });
 note('备份本地番剧的画质、字幕、字幕组、编码、排除规则和降级偏好，不含单番 RSS。恢复按同一番剧编号匹配。',advanced);
 const backup=el(advanced,'textarea');backup.setAttribute('aria-label','偏好备份');backup.placeholder='复制备份文本，或在此粘贴备份';
 btn(advanced,'生成备份',async e=>{
  const r=await invoke('workspace',{op:'export'},e.currentTarget);if(r){backup.value=JSON.stringify(r);backup.select()}
 });
 let asked='';
 btn(advanced,'恢复偏好',e=>{
  if(!backup.value)return;
  if(asked!==backup.value){asked=backup.value;$('panelError').textContent='将覆盖匹配番剧的偏好，再次点击确认';return}
  update('workspace',{op:'import',data:backup.value},e)
 })
}
$('setup').onclick=setup;
function subscriptionCard(host,c){
  const a=el(host,'article');mark(el(a,'span',!c.enabled?'暂停中':c.rssOff?'备用 RSS 已关闭':c.waitingSite?'等待添加资源站':c.error?'检查失败':c.failedSites?.length?'部分来源异常':!c.checked?'等待首次检查':c.new?'新增 '+c.new+' 条':'已检查','badge'),!c.enabled||c.rssOff?'gray':c.error||c.failedSites?.length?'red':c.waitingSite||!c.checked?'orange':c.new?'blue':'green');
  el(a,'h3',c.name);if(c.shows)el(a,'strong',c.shows+' 张追更卡片');el(a,'small',c.checked?c.checked+' · '+c.count+' 条近期更新':'下轮自动检查，或在设置中立即运行');
  const tags=el(a,'div','','tags');
  el(tags,'span',c.rule?.groups||'不限字幕组');el(tags,'span',!c.rule?.quality?'跟随全局':c.rule.quality==='auto'?'最高画质':c.rule.quality+'P');
  if(c.rule?.targets?.length)el(tags,'span',c.rule.targets.map(drive).join(' / '));
  if(c.failedSites?.length)note('暂不可用 · '+c.failedSites.join('、'),a);
  if(c.error)el(a,'p',c.error,'warn');
  if(c.enabled&&!c.rssOff&&!c.waitingSite&&c.retryAt>Date.now()/1000&&state.control?.auto!==false)note('预计重试 '+when(c.retryAt)+' · 可手动同步',a);
  const stats=c.stats;
  if(stats?.notes){
   el(a,'p','本次识别 '+stats.titles+' 部作品 · '+stats.episodes+' 个单集 · '+stats.unique+' 个不同资源链接（重复 '+stats.duplicates+' 个）');
   if(stats.history)note('另有 '+stats.history+' 张历史卡片 · '+stats.previous.join('、')+(stats.history>3?' 等':''),a);
   if(c.personal)note('旧个人来源，可暂停后在订阅番剧中重新选番。',a);
   if(stats.filtered||stats.unknown||stats.empty||stats.packs)note('关键词过滤 '+stats.filtered+' 条 · 未识别季集 '+stats.unknown+' 条 · 无支持链接 '+stats.empty+' 条 · 合集 '+stats.packs+' 条',a)
  }
  if(c.recent?.length){
   const title=i=>[stats?.notes?.[i],c.recent[i]].filter(Boolean).join(' · ');
   el(a,'p',title(0));if(c.recent?.length>1){const d=el(a,'details');el(d,'summary','查看更多标题');for(let i=1;i<c.recent?.length;i++)el(d,'p',title(i),'muted')}
  }
  const actions=el(a,'div','','tools');btn(actions,'筛选与偏好',()=>editRules(c));
  if(c.enabled&&!c.waitingSite){btn(actions,sendLabel([c]),e=>checkNow([c],e.currentTarget,undefined,true),'sendOnce');btn(actions,fresh(c)?'重新同步':'同步订阅',e=>checkNow([c],e.currentTarget))}
  const f=el(a,'footer');el(f,'small',c.manual?'在设置中管理':c.direct?'资源站追番':'备用 RSS');
  if(c.manual)btn(f,'管理',openSettings);
  else{
   btn(f,c.enabled?'暂停':'恢复',async e=>render(await invoke('toggle',{id:c.id,enabled:!c.enabled},e.currentTarget)));
   btn(f,'移除并清理番剧',()=>deleteShows({kind:'source',feed:c.id}),'danger');
   const del=btn(f,'移除',()=>{del.hidden=true;const cancel=btn(f,'取消',()=>{del.hidden=false;cancel.remove();ok.remove()});const ok=btn(f,'确认移除',async e=>render(await invoke('remove',{id:c.id},e.currentTarget)))});
  }
}
let foregroundTimer;
function background(s){
 const box=$('background'),c=s.control||{};
 box.replaceChildren();
 const paused=c.until>Date.now()/1000,waiting=s.remaining||s.manualPending||s.stageFeeds;
 const text=c.cancel?'正在停止，等待当前操作结束':c.auto===false?'后台已关闭':paused?'后台已暂停'+(c.until<253402300799?'至 '+when(c.until):''):c.checksOff?'自动检查已关闭 · 保留下载跟踪':waiting?'等待检查 '+(s.remaining||0)+' 个订阅 · 手动补番 '+(s.manualPending||0)+' 集'+(s.stageFeeds?' · 待重试 '+s.stageFeeds+' 个来源':''):'后台空闲';
 const details=el(box,'details');el(details,'summary',text);
 const bar=el(details,'div','','tools');
 async function command(data,b){
  const result=await invoke('control',data,b);
  if(!result)return;
  s.control=result;
  if(data.op==='suspend')activity(data.hours?'后台暂停已保存，当前请求结束后停止派发':'后台已恢复，等待下次调度');
  if(data.op==='cancel'&&!result.cancel){s.remaining=0;if(data.all)s.manualPending=0;activity('计划已取消，不撤回已提交的下载');$('refresh').click()}
  background(s)
 }
 if(!c.cancel)btn(s.remaining||s.stageFeeds?box:bar,'取消本轮',e=>command({op:'cancel'},e.currentTarget));
 if(c.cancel)btn(box,'刷新停止状态',()=>$('refresh').click());
 if(s.manualPending&&!c.cancel)btn(box,'管理手动计划',()=>refillPanel());
 btn(bar,paused?'继续后台':'暂停后台',e=>command({op:'suspend',hours:paused?0:-1},e.currentTarget));
 for(const hours of [1,6,24])btn(bar,'暂停 '+hours+' 小时',e=>command({op:'suspend',hours},e.currentTarget));
 btn(bar,'取消全部待执行任务',e=>{
  const b=e.currentTarget;if(!b.dataset.ask){b.dataset.ask='1';b.textContent='确认取消自动和手动计划（不撤回下载）';return}
  command({op:'cancel',all:true,confirmed:true},b)
 })
}
function renderTimes(s){
 background(s);
 clearTimeout(foregroundTimer);
 const times=[];
 if(s.control?.auto===false)times.push('后台已暂停');
 else if(s.control?.foregroundAt&&Date.now()/1000-s.control.foregroundAt<60){
  times.push('前台优先至 '+when(s.control.foregroundAt+60));
  foregroundTimer=setTimeout(()=>{if(state===s)renderTimes(s)},Math.max(50,(s.control.foregroundAt+60)*1000-Date.now()+50))
 }
 else if(s.remaining)times.push('本轮剩余 '+s.remaining+' 个订阅');
 if(s.manualPending)times.push('手动补番剩余 '+s.manualPending+' 集');
 if(s.reviewPolicy)times.push('旧版补番与升级已暂缓，请核对追更设置');
 if(s.lastCheck)times.push('上次完成 '+when(s.lastCheck));
 const suspended=['paused','stopped'].includes(s.control?.mode);
 if(suspended)times.push(s.control.interrupted?'页面已中断，原计划等待恢复':'本轮已暂停或停止');
 if(!suspended&&s.nextCheck&&!s.control?.checksOff&&s.control?.auto!==false)times.push(s.nextCheck<=Date.now()/1000?'订阅已到期，等待调度':'下次检查 '+when(s.nextCheck));
 const stockNote=$('stockNote');stockNote.replaceChildren();
 if(s.inventoryEnabled&&s.connected){
  if(s.stockSynced)times.push((s.stockServer||'TTD')+' 库存同步 '+when(s.stockSynced));
  if(s.stockPending||/失败|不可用|异常|过期|同步中|请选择|未匹配/.test(s.stock||''))times.push(s.stock);
  if(s.stockDue>Date.now()/1000&&s.control?.auto!==false)times.push('预计核对 '+when(s.stockDue));
  if(s.comparisonNote)times.push(s.comparisonNote);
 }
 if(times.length)stockNote.textContent=times.join(' · ')+(suspended||s.control?.auto===false?'':' · 每分钟调度')
}
function render(s){
 if(!s)return;
 if(s.alerts?.length){
  const fresh=s.alerts.filter(a=>!seenAlerts.has(a.key));
  if(fresh.length){
   TTD.notify(fresh[0].name+' 第 '+fresh[0].ep+' 集仍缺失'+(fresh.length>1?'，共 '+fresh.length+' 集':''),'warning');
   fresh.forEach(a=>seenAlerts.add(a.key));
   invoke('workspace',{op:'ack_alerts',keys:fresh.map(a=>a.key)}).then(r=>{if(!r)fresh.forEach(a=>seenAlerts.delete(a.key))})
  }
 }
 if(!state)for(const b of needsStatus)b.disabled=false;
 state=s;state.snapshotTime??=Date.now()/1000;filterBar(s);
 controls(s.control);
 $('undo').hidden=!s.undo;
 const overview=$('overview');overview.replaceChildren();
 if(logs==='wall'&&s.orphanCount)btn(overview,'清理无来源番剧 · '+s.orphanCount,()=>deleteShows({kind:'orphans'}));
 if(s.counts&&logs==='wall'&&s.totalShows){

  if(s.counts.stockAlarms)el(overview,'span',s.counts.stockAlarms+' 部库存骤降，自动保存已暂停，请到番剧详情核对','warn');
  const phases=s.tasks?.counts||{};
  const sum=names=>names.reduce((n,k)=>n+(phases[k]||0),0);
  if(s.counts.needed!=null)btn(overview,'实际待补 '+s.counts.needed+' 集',()=>$('refill').click());
  const working=sum(['下载中','网盘排队中','已提交待查询','已下载','待改名','待移交','已移交','等待整理','已整理，待核实']);
  if(working)btn(overview,'处理中 '+working+' 项',()=>$('tasks').click());
  if(s.todayCount)btn(overview,'今日发现更新 '+s.todayCount+' 集',()=>wallPage(0,'today'));
  if(s.counts.gaps)btn(overview,s.counts.gaps+' 部可补集',()=>wallPage(0,'gaps'));
  if(s.counts.issues)btn(overview,s.counts.issues+' 部需要处理',()=>wallPage(0,'issues'));
 }
 $('scheduleToggle').textContent=s.control?.auto===false?'恢复自动检查':'暂停自动检查';

 renderTimes(s);
 $('checks').hidden=true;
 const list=$('list');list.hidden=!!secondary;
 $('secondary').hidden=!secondary;
 overview.hidden=!!secondary;
 $('tasks').setAttribute('aria-pressed',String(secondary==='tasks'));
 $('calendar').setAttribute('aria-pressed',String(secondary==='calendar'));
 $('subs').setAttribute('aria-pressed',String(!logs));$('logs').setAttribute('aria-pressed',String(logs===true));$('chase').setAttribute('aria-pressed',String(logs==='chase'));$('wall').setAttribute('aria-pressed',String(logs==='wall'));$('all').disabled=!s.cards.some(c=>c.enabled&&!c.waitingSite);
 const enabled=s.cards.filter(c=>c.enabled&&!c.waitingSite);
 clearTimeout(expiryTimer);
 const nextExpiry=Math.min(...enabled.filter(fresh).map(c=>(c.preview.at+900)*1000));
 if(isFinite(nextExpiry))expiryTimer=setTimeout(()=>{if(!scanning)render(state)},Math.max(50,nextExpiry-Date.now()+50));
 $('all').disabled=scanning||!enabled.length;
 $('sendNow').disabled=$('all').disabled;
 $('sendNow').hidden=$('all').hidden=!enabled.length||logs===false;
 $('summary').textContent='已追 '+(s.trackingCount??s.totalShows??0)+' 部 · 已启用 '+(s.siteCount||0)+' 个资源站';
 $('quickCheck').disabled=$('forceCheck').disabled=$('all').disabled;
 $('quickCheck').textContent=enabled.length?'立即检查':'暂无订阅';
 const hint=$('siteHint');hint.replaceChildren();
 hint.hidden=!!s.siteCount||(!s.totalShows&&!s.cards.length);
 if(!hint.hidden){
  el(hint,'span',s.siteTotal?'资源站已全部暂停':'尚未添加资源站');
  btn(hint,s.siteTotal?'启用资源站':'添加资源站',manageSites)
 }
 $('cleanOrphans').hidden=!s.orphanCount;
 $('cleanOrphans').textContent='清理无来源番剧 · '+(s.orphanCount||0);
 $('help').hidden=false;
 $('help').textContent=$('manual').open?'收起设置步骤':'查看设置步骤';
 signals();
 $('matches').hidden=true;
 if(secondary){
  for(const id of ['wall','subs','logs','chase'])$(id).setAttribute('aria-pressed','false');
  $('runTools').hidden=true;return
 }
 list.replaceChildren();list.className=logs?'':'cards';
 if(logs===true||logs==='chase')$('runTools').hidden=true;
 else if(logs==='wall')showMatches(enabled);
 if(logs==='wall'){renderWall(list);rememberPosition();if(!filling)schedulePosters();return}
 if(logs==='chase'){renderChase(list,s);return}
 if(logs){
  if(!s.history.length)el(list,'div','还没有检查记录。可在设置中运行一次，或等下轮自动检查。','empty');
  for(const [i,r] of s.history.entries()){
   const a=el(list,'article');el(a,'small',r.time+' · 北京时间');
   const text=r.text.replace('只读预览 · 扫描','只检查资源 · 读取').replace(' · 未提交','').replace('已受理 ','已提交 ').replace('队列 ','排队 ');
   el(a,'h3',text);
   if(r.reasons?.length)note(r.reasons.map(([why,n])=>why+' × '+n).join(' · '),a);
   if(r.count)btn(a,'查看明细',e=>logDetail(i,e));
   for(const err of r.errors)el(a,'p',err,'warn');
   if(r.sent.length){
    const d=el(a,'details');el(d,'summary','查看本轮内容');
    for(const [title,kind,target] of r.sent)el(d,'p',target?title+' · '+kind+' → '+drive(target):title)
   }
  }
 }else if(!s.cards.length){
  const a=el(list,'div','','empty');el(a,'h3','订阅列表还是空的');el(a,'p','资讯可以看最新标题，磁链、ED2K 和支持的网盘分享可以自动转存。','muted');btn(a,'去选番',discoverShows,'primary')
 }else{
  const query=$('find').value.trim().toLowerCase();
  if(subFilter!==subMode+':'+query){subFilter=subMode+':'+query;subPage=0}
  const cards=s.cards.filter(c=>{
   if(subMode==='direct'&&!c.direct||subMode==='rss'&&c.direct||subMode==='on'&&(!c.enabled||c.rssOff)||subMode==='off'&&c.enabled&&!c.rssOff||subMode==='bad'&&!c.error&&!c.failedSites?.length)return false;
   return !query||[c.name,...(c.recent||[]),c.rule?.groups].join(' ').toLowerCase().includes(query)
  }).sort((a,b)=>Number(!!b.direct)-Number(!!a.direct));
  if(cards.length>6){
   list.className='pagedHost';
   pageList(list,cards,6,(host,rows,page)=>{subPage=page;rows.forEach(c=>subscriptionCard(host,c))},'订阅','cards',subPage)
  }else cards.forEach(c=>subscriptionCard(list,c))
 }
 if(logs===true)pageNodes(list,6,'运行记录');
 if(!logs&&!list.children.length)el(list,'div','没有符合条件的订阅','empty');
}
$('close').onclick=()=>dialog.close();$('plus').onclick=discoverShows;
let settingsPending=false;
function openSettings(){
 settingsPending=true;
 TTD.openSettings();
}
function syncSettings(){
 if(!settingsPending||scanning||document.hidden)return;
 settingsPending=false;$('refresh').click()
}
window.addEventListener('focus',syncSettings);
document.addEventListener('visibilitychange',syncSettings);
$('settings').onclick=openSettings;
$('backupFeed').onclick=()=>{if(panel.open)panel.close();open()};
$('cleanOrphans').onclick=()=>deleteShows({kind:'orphans'});
$('help').onclick=()=>{$('manual').open=!$('manual').open};
$('manual').ontoggle=()=>{$('help').textContent=$('manual').open?'收起设置步骤':'查看设置步骤'};
$('subs').onclick=()=>switchPage(false);$('logs').onclick=()=>switchPage(true);$('chase').onclick=()=>switchPage('chase');
$('refresh').onclick=async()=>{
 if(scanning||loading)return;
 loading=true;clearTimeout(refreshTimer);
 $('retryLoad').hidden=true;$('list').setAttribute('aria-busy','true');
 activity(state?'正在刷新，保留上次结果…':'正在加载追更墙…',true);
 const slow=setTimeout(()=>activity('仍在读取订阅和运行记录，请稍候…',true),3500);
 if(!state&&TTD.getState){
  try{restorePage=await TTD.getState();cachedView(restorePage)}catch{}
 }
 const page=state?.page??(Number.isSafeInteger(restorePage?.page)?restorePage.page:0);
 const s=await invoke('status',{page,mode:state?.mode,query:state?.query},$('refresh'));
 clearTimeout(slow);loading=false;$('list').setAttribute('aria-busy','false');
 if(s?.busy){
  const delay=[2,5,10,20,30,60][waiting++];
  if(!state&&!restorePage?.wall?.length){$('summary').textContent='等待 TTD 空闲';$('list').replaceChildren()}
  activity('TTD 正忙，'+(state||restorePage?.wall?.length?'保留上次结果。':'订阅数据尚未读取。')+(delay?delay+' 秒后自动刷新。':'请在任务结束后刷新。'));
  $('retryLoad').hidden=!!delay;
  if(delay)refreshTimer=setTimeout(()=>{if(!document.hidden&&!scanning&&!panel.open&&!dialog.open)$('refresh').click();else $('retryLoad').hidden=false},delay*1000);
  return
 }
 waiting=0;
 if(!s){
  if(!state&&!restorePage?.wall?.length){$('list').replaceChildren();$('summary').textContent='未能读取订阅'}
  activity(state?'刷新失败，已保留上次结果':'加载失败，请重试');$('retryLoad').hidden=false;return
 }
 activity('');feedResults.clear();render(s);
 if(!s.connected)apiResult=null;
 if(restorePage?.mode===s.mode&&Number.isFinite(restorePage?.y))window.scrollTo(0,restorePage.y);
 restorePage=null
};
$('url').oninput=reset;
TTD.root.querySelector('form').onsubmit=async e=>{
 e.preventDefault();const url=$('url').value.trim(),b=$('confirm');
 if(!draft){
  b.textContent='正在读取…';const x=await invoke('preview',{url},b);
  if(url!==$('url').value.trim()||!dialog.open)return;
  b.textContent='预览内容';if(!x)return;
  draft=x;const a=$('sample');el(a,'h3',x.name);el(a,'small',x.count+' 条内容 · '+x.links+' 个资源链接（筛选前）');
  for(const t of x.examples)el(a,'p',t);
  if(!x.links)el(a,'p','可查看更新，当前没有支持自动转存的资源。','muted');

  if(x.globalFeed)el(a,'p','这是蜜柑全站更新。自动转存前请在筛选设置中填写片名。','warn');
  if(state?.active)el(a,'p',state.autoFill?'已开启补全所有已播集，可能下载多集。':state.fillGaps?'自动转存已开启，会补齐库存中间缺集。':'自动转存已开启，后续新资源将按设置处理。','warn');
  b.textContent='确认添加';
 }else{
  const s=await invoke('add',{url,key:draft.key,name:draft.name},b);
  if(s){
   $('url').value='';dialog.close();switchPage('wall');render(s);
   TTD.notify('订阅已保存，可在我的订阅中立即同步','success');
  }
 }
};
$('retryLoad').onclick=()=>$('refresh').click();
$('refresh').click()
})();

