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
 const err=$('dialogtitle').closest('dialog').open?$('warning'):$('error');
 err.textContent='';if(button)button.disabled=true;
 try{return await TTD.call(action,payload)}
 catch(e){if(e.code!=='PLUGIN_BUSY')err.textContent=e.message||'暂时无法操作，请稍后再试。'}
 finally{if(button)button.disabled=false}
}
const dialog=TTD.root.querySelector('dialog');
function reset(){draft=null;$('sample').replaceChildren();$('single').replaceChildren();$('warning').textContent='';$('confirm').textContent='预览内容'}
async function check(parent,name,args){
 const row=el(parent,'div','','probe'), label=el(row,'b',name);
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
function render(s){
 if(!s)return;state=s;
 $('checks').hidden=true;
 const list=$('list');list.replaceChildren();list.className=logs?'':'cards';
 $('subs').setAttribute('aria-pressed',String(!logs));$('logs').setAttribute('aria-pressed',String(logs));
 const total=s.cards.length,enabled=s.cards.filter(c=>c.enabled).length;
 $('summary').textContent=enabled+' 个订阅启用 · 每 5 分钟检查';
 const targets=[...new Set([s.target,...s.shares].filter(k=>k!=='none').map(drive))];
 $('tip').textContent=!total?'先添加一个订阅':!enabled?'所有订阅已暂停':!s.active?'正在追更 · 仅查看更新':!s.connected?'自动转存需要连接 TgtoDrive':'自动转存已开启 · '+(targets.join(' / ')||'未选择网盘');
 $('hint').textContent=!total?'添加一次蜜柑个人 RSS，以后直接在蜜柑选番。也支持其他 RSS 和 Atom。':!enabled?'恢复订阅后会在下一轮继续检查。':!s.active?'点「转存设置」，填写 OpenAPI 令牌，选择网盘并开启自动转存。':!s.connected?'请在「实用工具 → OpenAPI」创建访问令牌，再到「转存设置」第一栏粘贴并保存。':s.backfill?'正在补存订阅中仍可见的历史资源。':'首次只记录已有资源，之后有新资源再转存。';
 if(s.diagnose){$('tip').textContent='仅测试连接 · 已暂停转存';$('hint').textContent='在「连接与帮助」关闭「仅测试连接」并保存，即可恢复正常检查。'}
 $('help').textContent=$('manual').open?'收起设置步骤':'查看设置步骤';
 if(logs){
  if(!s.history.length)el(list,'div','还没有检查记录。可在转存设置中运行一次，或等下轮自动检查。','empty');
  for(const r of s.history){
   const a=el(list,'article');el(a,'small',r.time+' · 北京时间');el(a,'h3',r.text);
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
