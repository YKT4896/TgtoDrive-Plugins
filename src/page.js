(()=>{
const $=id=>TTD.root.querySelector('#'+id), main=TTD.root.querySelector('main');
let state, logs=false, draft;
const theme=t=>main.classList.toggle('dark',t==='dark');
theme(TTD.theme);TTD.onThemeChange(theme);
const drive=k=>({none:'未选择',guangya:'光鸭','115':'115','123':'123'})[k]||k;
function el(parent,tag,text='',cls=''){
 const e=document.createElement(tag);e.textContent=text;e.className=cls;parent.append(e);return e;
}
function btn(parent,text,fn,cls=''){
 const b=el(parent,'button',text,cls);b.type='button';b.onclick=fn;return b;
}
async function invoke(action,payload={},button){
 const err=$('panel').open?$('panelError'):$('dialogtitle').closest('dialog').open?$('warning'):$('error');
 err.textContent='';if(button)button.disabled=true;
 try{return await TTD.call(action,payload)}
 catch(e){if(e.code!=='PLUGIN_BUSY')err.textContent=e.message||'暂时无法操作，请稍后再试。'}
 finally{if(button)button.disabled=false}
}
const dialog=TTD.root.querySelector('dialog');
function reset(){draft=null;$('sample').replaceChildren();$('single').replaceChildren();$('warning').textContent='';$('confirm').textContent='预览内容'}
async function check(parent,name,args){
 const row=el(parent,'div','','probe');el(row,'b',name);
 const result=el(row,'span','测试中…','muted');
 try{
  const r=await TTD.call('probe',args);
  result.className=r.status==='通过'?'ok':r.status==='失败'?'warn':'muted';
  result.textContent=r.status+(r.ms==null?'':' · '+r.ms+' ms');
  el(row,'p',r.detail);
 }catch(e){
  result.className='warn';result.textContent=e.code==='PLUGIN_BUSY'?'任务运行中，稍后再试':'测试未完成，请刷新后重试';
 }
}
$('tryUrl').onclick=async()=>{
 if(!$('url').reportValidity())return;
 $('single').replaceChildren();$('tryUrl').disabled=true;
 try{await check($('single'),'订阅地址',{url:$('url').value.trim()})}
 finally{$('tryUrl').disabled=false}
};
$('test').onclick=async()=>{
 const box=$('checks'),b=$('test');box.hidden=false;box.replaceChildren();
 b.disabled=true;b.textContent='正在测试…';
 try{
  const current=await invoke('status');if(!current)return;
  const feeds=current.cards.filter(c=>c.enabled);
  if(!feeds.length)el(box,'p','还没有启用的订阅。添加订阅时可先测试链接。');
  for(const c of feeds)await check(box,c.name==='等待检查'?'订阅 '+(feeds.indexOf(c)+1):c.name,{id:c.id});
  await check(box,'TgtoDrive 接口',{api:true});
  btn(box,'收起结果',()=>{box.hidden=true});
 }finally{b.disabled=false;b.textContent='测试连接'}
};
function open(){reset();$('url').value='';dialog.showModal();$('url').focus()}
const panel=$('panel'),body=$('panelBody');
function showPanel(title){
 $('panelTitle').textContent=title;body.replaceChildren();$('panelError').textContent='';
 if(!panel.open)panel.showModal();
}
$('panelClose').onclick=()=>panel.close();
function input(label,value='',type='text',parent=body){
 const wrap=el(parent,'label',label),field=el(wrap,'input');field.type=type;
 if(type==='checkbox')field.checked=!!value;else field.value=value;
 field.autocomplete='off';return field;
}
function note(text,parent=body){return el(parent,'p',text,'muted')}
async function update(action,payload,e){
 const s=await invoke(action,payload,e.currentTarget);
 if(s){panel.close();render(s);TTD.notify('已更新','success')}
}
function wizard(){
 showPanel('连接 TgtoDrive');
 note('1　打开「实用工具 → OpenAPI」，创建并复制访问令牌。已有配置可直接读取。');
 const token=input('OpenAPI 令牌','','password');
 token.placeholder='留空使用已有令牌';
 const more=el(body,'details');el(more,'summary','本体端口（通常不用改）');
 const port=input('内部端口','','text',more);port.placeholder='12366';
 note('向导仅在验证通过并确认后保存。令牌保存在服务端插件数据目录，管理员可读。');
 const read=btn(body,'验证并读取网盘',async e=>{
  options.replaceChildren();
  const values={token:token.value,port:port.value};
  const r=await invoke('providers',values,e.currentTarget);
  if(!r||token.value!==values.token||port.value!==values.port)return;
  el(options,'h3','2　选择磁链保存位置');
  note('目录沿用影视探索设置。选择后重新验证并保存。',options);
  for(const d of r.drives){
   const b=btn(options,drive(d.id)+'　'+(d.ready?(d.path||'目录未返回'):'未配置'),async ev=>{
    if(!b.dataset.ask){b.dataset.ask='yes';b.textContent='确认使用 '+drive(d.id)+' · '+(d.path||'本体默认目录');return}
    await update('connect',{...values,target:d.id},ev);
   },'drive');b.disabled=!d.ready;
  }
  note('3　保存后到「转存设置」打开自动转存。向导网盘优先于表单选择。',options)
 },'primary');
 const options=el(body,'div');
 token.oninput=port.oninput=()=>options.replaceChildren();
 if(state?.wizard)btn(body,'清除向导配置，恢复原表单设置',async e=>{
  const b=e.currentTarget;if(!b.dataset.ask){b.dataset.ask='yes';b.textContent='确认恢复原表单的令牌和网盘';return}
  await update('disconnect',{},e);
 });
 if(state?.connected)read.click();
}
$('wizard').onclick=wizard;
function editRules(c){
 showPanel('订阅规则');
 note(c.name+' · 在全局筛选基础上继续筛选，留空使用默认规则。');
 const r=c.rule||{},include=input('标题包含（多个词用 +）',r.include),exclude=input('排除词（逗号分隔）',r.exclude);
 const groups=input('字幕组优先顺序（逗号分隔）',r.groups);groups.placeholder='喵萌奶茶屋,LoliHouse';
 const select=el(el(body,'label','同集优先分辨率'),'select');
 for(const [v,t] of [['auto','最高画质'],['2160','4K'],['1080','1080P'],['720','720P']])el(select,'option',t).value=v;
 select.value=r.quality||'auto';
 note('先按字幕组顺序，再选分辨率。已提交的同集不会重复下载。');
 btn(body,'保存规则',e=>update('rules',{id:c.id,include:include.value,exclude:exclude.value,groups:groups.value,quality:select.value},e),'primary')
}
function compact(xs){
 const parts=[];let i=0;
 while(i<xs.length){const a=xs[i];while(i+1<xs.length&&xs[i+1]===xs[i]+1)i++;parts.push(a===xs[i]?a:a+'-'+xs[i]);i++}
 return parts.join(', ')
}
function editSeason(x){
 showPanel(x.name+' · 第 '+x.season+' 季');
 note('已受理 '+(compact(x.sent)||'无')+'　·　缺集 '+(compact(x.gaps)||'无'));
 note('受理仅代表网盘接受了请求。核对文件后填写实际拥有的集数。');
 const owned=input('已拥有（示例 1-5,8）',compact(x.owned||[]));
 const total=input('本季总集数（未知留空）',x.total||'','number');
 const ended=input('已播完，检查到最后一集',x.ended,'checkbox');
 const auto=input('确认全部拥有后自动停追',x.auto!==false,'checkbox');
 const stop=input('手动停追本季',x.stop,'checkbox');
 btn(body,'保存进度',e=>update('season',{id:x.id,owned:owned.value,total:total.value,ended:ended.checked,auto:auto.checked,stop:stop.checked},e),'primary');
 if(x.available.length&&!x.stopped){
  note('当前订阅可补 '+compact(x.available)+' 集。仅使用已保存的进度，下轮检查时提交。');
  const repair=btn(body,x.repair?'已安排补集':'安排补集',e=>update('repair',{id:x.id},e));repair.disabled=x.repair;
 }
 const alias=el(body,'details');el(alias,'summary','同一季的不同译名');
 for(const a of x.aliases||[])btn(alias,'解除归并 · '+a.name+' S'+a.season,e=>update('alias',{id:a.id,dest:''},e));
 if(!x.aliases?.length){
  note('归并后沿用主卡片的进度和设置，合并受理记录与候选。可在主卡片解除。请确认是同一季。',alias);
  const sel=el(alias,'select');el(sel,'option','选择主卡片').value='';
  for(const y of state.wall)if(y.id!==x.id)el(sel,'option',y.name+' · 第 '+y.season+' 季').value=y.id;
  btn(alias,'确认归并',e=>{if(sel.value)update('alias',{id:x.id,dest:sel.value},e)});
 }
 const title=input('匹配海报与总集数',x.name);
 btn(body,'搜索片名',async e=>{
  matches.replaceChildren();
  const r=await invoke('lookup',{id:x.id,name:title.value},e.currentTarget);
  if(!r)return;
  if(!r.items.length)note('没有匹配结果，请修改片名后重新搜索。',matches);
  for(const item of r.items){
   const b=btn(matches,item.title+' '+item.year,ev=>update('match',{id:x.id,tmdb:item.tmdb},ev),'drive');
   if(item.poster){const img=el(b,'img');img.width=34;img.src=item.poster}
  }
 });
 const matches=el(body,'div')
}
function renderWall(list){
 list.className='wall';
 const shows=state.wall||[];
 if(!shows.length){el(list,'p','检查订阅后，能识别季集的资源会出现在这里。普通资讯仍在「我的订阅」。','empty');return}
 if(state.wallCount>24){
  const bar=el(list,'div','','tools pages');
  const turn=async (page,b)=>render(await invoke('wall_page',{page},b));
  btn(bar,'上一页',e=>turn(state.page-1,e.currentTarget)).disabled=state.page===0;
  el(bar,'span',(state.page+1)+' / '+Math.ceil(state.wallCount/24));
  btn(bar,'下一页',e=>turn(state.page+1,e.currentTarget)).disabled=(state.page+1)*24>=state.wallCount;
 }
 for(const x of shows){
  const a=el(list,'button','','cover');a.onclick=()=>editSeason(x);
  const art=el(a,'div','','art');el(art,'b',x.name.slice(0,12));
  if(x.poster){const img=el(art,'img');img.loading='lazy';img.alt='';img.referrerPolicy='no-referrer';img.onerror=()=>img.remove();img.src=x.poster}
  el(art,'span',x.complete?'已收齐':x.stopped?'已停追':x.ended?'已播完':x.repair?'待补集':'第 '+x.season+' 季');
  el(a,'strong',x.name);el(a,'small','更新至 '+x.latest+(x.total?' / '+x.total:'')+' 集');
  el(a,'small','已拥有 '+(x.owned||[]).length+' · 受理 '+x.sent.length);
  el(a,'small',x.gaps.length?'缺 '+x.gaps.length+' 集 · 可补 '+x.available.length:'暂无缺集',x.gaps.length?'warn':'ok');
 }
}
async function logDetail(i,e){
 const r=await invoke('log',{index:i},e.currentTarget);if(!r)return;
 showPanel('本轮明细');
 for(const [title,ticket] of r.holds){
  el(body,'p',title);note('结果不明，请先核对网盘。编号 '+ticket);
  btn(body,'确认网盘未收到，重新入队',async ev=>{
   const b=ev.currentTarget;
   if(await invoke('retry_job',{ticket,confirmed:true},b)){b.disabled=true;b.textContent='已重新入队'}
  })
 }
 for(const [title,why] of r.details){const row=el(body,'div','','probe');el(row,'p',title);el(row,'small',why)}
}
async function scan(c,b){
 const s=await invoke('scan',{id:c.id},b);
 if(s){render(s);TTD.notify('已检查订阅，未提交下载','success')}
 return s
}
$('all').onclick=async()=>{
 const b=$('all'),cards=state?.cards.filter(c=>c.enabled)||[];
 b.disabled=true;
 try{
  for(const [i,c] of cards.entries()){
   b.textContent='检查 '+(i+1)+' / '+cards.length;
   if(!await scan(c))break;
  }
 }finally{b.disabled=false;b.textContent='全部检查'}
};
$('wall').onclick=()=>{logs='wall';render(state)};


function render(s){
 if(!s)return;state=s;
 $('checks').hidden=true;
 const list=$('list');list.replaceChildren();list.className=logs?'':'cards';
 $('subs').setAttribute('aria-pressed',String(!logs));$('logs').setAttribute('aria-pressed',String(logs===true));$('wall').setAttribute('aria-pressed',String(logs==='wall'));$('all').disabled=!s.cards.some(c=>c.enabled);
 const total=s.cards.length,enabled=s.cards.filter(c=>c.enabled).length;
 $('summary').textContent=enabled+' 个订阅启用 · 每 5 分钟检查';
 const targets=[...new Set([s.target,...s.shares].filter(k=>k!=='none').map(drive))];
 $('tip').textContent=!total?'先添加一个订阅':!enabled?'所有订阅已暂停':!s.active?'正在追更 · 仅查看更新':!s.connected?'自动转存需要连接 TgtoDrive':'自动转存已开启 · '+(targets.join(' / ')||'未选择网盘');
 $('hint').textContent=!total?'添加一次蜜柑个人 RSS，以后直接在蜜柑选番。也支持其他 RSS 和 Atom。':!enabled?'恢复订阅后会在下一轮继续检查。':!s.active?'点「转存设置」，填写 OpenAPI 令牌，选择网盘并开启自动转存。':!s.connected?'请在「实用工具 → OpenAPI」创建访问令牌，再到「转存设置」第一栏粘贴并保存。':s.backfill?'正在补存订阅中仍可见的历史资源。':'首次只记录已有资源，之后有新资源再转存。';
 if(s.diagnose){$('tip').textContent='仅测试连接 · 已暂停转存';$('hint').textContent='在「连接与帮助」关闭「仅测试连接」并保存，即可恢复正常检查。'}
 $('help').textContent=$('manual').open?'收起设置步骤':'查看设置步骤';
 if(s.wizard&&!s.diagnose)$('hint').textContent='已连接 '+drive(s.target)+' · '+(s.active?'每 5 分钟自动检查。':'请在转存设置里开启自动转存。');
 if(logs==='wall'){renderWall(list);return}
 if(logs){
  if(!s.history.length)el(list,'div','还没有检查记录。可在转存设置中运行一次，或等下轮自动检查。','empty');
  for(const [i,r] of s.history.entries()){
   const a=el(list,'article');el(a,'small',r.time+' · 北京时间');el(a,'h3',r.text);
   if(r.count)btn(a,'查看明细',e=>logDetail(i,e));
   for(const err of r.errors)el(a,'p',err,'warn');
   for(const [title,kind,target] of r.sent)el(a,'p',target?title+' · '+kind+' → '+drive(target):title);
  }
 }else if(!total){
  const a=el(list,'div','','empty');el(a,'h3','订阅列表还是空的');el(a,'p','资讯可以看最新标题，磁链、ED2K 和支持的网盘分享可以自动转存。','muted');btn(a,'＋ 添加第一个订阅',open,'primary')
 }else for(const c of s.cards){
  const a=el(list,'article');el(a,'span',!c.enabled?'暂停中':c.error?'检查失败':!c.checked?'等待首次检查':c.new?'新增 '+c.new+' 条':'已检查','badge');
  el(a,'h3',c.name);el(a,'small',c.checked?c.checked+' · '+c.count+' 条内容 · '+c.matched+' 个匹配链接':'下轮自动检查，或在转存设置中立即运行');
  if(c.error)el(a,'p',c.error,'warn');
  if(c.recent.length){
   el(a,'p',c.recent[0]);if(c.recent.length>1){const d=el(a,'details');el(d,'summary','查看更多标题');for(const t of c.recent.slice(1))el(d,'p',t,'muted')}
  }
  if(c.enabled){const actions=el(a,'div','','tools');btn(actions,'立即检查',e=>scan(c,e.currentTarget));btn(actions,'筛选与偏好',()=>editRules(c))}
  const f=el(a,'footer');el(f,'small',c.manual?'在转存设置中管理':'独立订阅');
  if(c.manual)btn(f,'管理',()=>TTD.openSettings());
  else{
   btn(f,c.enabled?'暂停':'恢复',async e=>render(await invoke('toggle',{id:c.id,enabled:!c.enabled},e.currentTarget)));
   const del=btn(f,'移除',()=>{del.hidden=true;const cancel=btn(f,'取消',()=>{del.hidden=false;cancel.remove();ok.remove()});const ok=btn(f,'确认移除',async e=>render(await invoke('remove',{id:c.id},e.currentTarget)))});
  }
 }
}
$('close').onclick=()=>dialog.close();$('plus').onclick=open;
$('settings').onclick=()=>TTD.openSettings();
$('help').onclick=()=>{$('manual').open=!$('manual').open};
$('manual').ontoggle=()=>{$('help').textContent=$('manual').open?'收起设置步骤':'查看设置步骤'};
$('subs').onclick=()=>{logs=false;render(state)};$('logs').onclick=()=>{logs=true;render(state)};
$('refresh').onclick=async()=>render(await invoke('status',{},$('refresh')));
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
  if(x.personal)el(a,'p','已识别蜜柑个人订阅。以后直接在蜜柑选番，每 5 分钟检查一次。','muted');
  if(x.globalFeed)el(a,'p','这是蜜柑全站更新。自动转存前请在筛选设置中填写片名。','warn');
  if(state?.active)el(a,'p',state.backfill?'已开启补存，添加后可能下载旧资源。':'自动转存已开启，后续新资源将按设置处理。','warn');
  b.textContent='确认添加';
 }else{
  const s=await invoke('add',{url,key:draft.key,name:draft.name},b);
  if(s){dialog.close();logs=false;render(s);TTD.notify('已添加订阅','success')}
 }
};
$('refresh').click()
})();
