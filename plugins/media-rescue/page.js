const $ = id => TTD.root.querySelector('#'+id);
const call = (action,payload={}) => TTD.call(action,payload);
let tab='home',page=0,dirty=false;
const show = msg => $('message').textContent=msg;
const date = t => t ? new Date(t*1000).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai'}) : '暂无';
function bind(el,fn){
  el.addEventListener('click',async ()=>{
    if(el.dataset.busy) return;
    el.dataset.busy='1';
    try {show('');await fn();}
    catch(e){if(e.code!=='PLUGIN_BUSY') show(e.message||'请稍后重试');}
    finally{delete el.dataset.busy;}
  });
}
function node(parent,tag,text=''){
  const el=document.createElement(tag);el.textContent=text;parent.append(el);return el;
}
function button(parent,text,fn){const b=node(parent,'button',text);bind(b,fn);return b;}
function row(parent){const r=node(parent,'div');r.className='row';return r;}
function input(parent,label,value,type='text'){
  const el=node(parent,'input');el.type=type;el.value=value;el.setAttribute('aria-label',label);el.placeholder=label;return el;
}
function check(parent,text){const l=node(parent,'label');const c=input(l,text,'','checkbox');l.append(text);return c;}
function edit(r,a){
  const box=node(a,'div');box.hidden=true;
  button(a,'选择影片',()=>{box.hidden=!box.hidden;});
  const fields=row(box),title=input(fields,'影片名',r.hint.title);
  const kind=node(fields,'select');kind.setAttribute('aria-label','类型');
  node(kind,'option','电影').value='movie';node(kind,'option','剧集').value='tv';kind.value=r.hint.kind;
  const numbers=row(box);
  const season=input(numbers,'季号',r.hint.season||1,'number'),episode=input(numbers,'集号',r.hint.episode||1,'number');
  const batch=check(numbers,'同目录同剧，保留各自集号');
  const sync=()=>numbers.hidden=kind.value!=='tv';kind.addEventListener('change',sync);sync();
  const remember=check(box,'记住本次片名匹配');
  const results=node(box,'div');
  button(fields,'搜索',async()=>{
    results.replaceChildren();
    const hits=await call('search',{id:r.id,title:title.value,kind:kind.value});
    if(!hits.items.length) node(results,'p','没有找到，请换个片名。');
    hits.items.forEach((it,index)=>button(results,it.title+' ('+it.year+') · TMDB '+it.id,async()=>{
      await call('choose',{id:r.id,index,season:season.value,episode:episode.value,batch:batch.checked,remember:remember.checked,tmdb:it.id});
      await load();show('已保存匹配，将在下次任务复核。');
    }));
  });
}
async function load(){
  const d=await call('state',{page,waiting:tab==='waiting'});
  for(const b of TTD.root.querySelectorAll('[data-tab]')) b.setAttribute('aria-current',String(b.dataset.tab===tab));
  $('home').hidden=tab!=='home';$('history').hidden=tab==='home';
  if(!dirty){
    for(const k of ['source','target']) $(k).value=d.config[k]||'';
    $('auto').checked=!!d.config.auto;
  }
  if(!d.connected) show('首次使用请点「连接与设置」，保存 TTD OpenAPI Token。');
  $('abandon').hidden=!d.pending;
  if(d.pending) show('有未完成的移动，下次回送先核对文件位置。');
  $('stats').replaceChildren();
  for(const k of ['扫描','预览','待确认','已回送']){
    const card=node($('stats'),'div');node(card,'small','上轮'+k);node(card,'strong',d.last?.counts[k]??'—');
  }
  $('preview').disabled=d.pending; $('apply').disabled=!d.preview;$('cancel').disabled=!d.queued;
  $('plan').textContent=d.queued ? (d.queued==='apply'?'已排队 · 实际回送':'已排队 · 只预览') : d.config.auto?'自动运行 · 每 '+d.hours+' 小时':'自动回送已关闭';
  $('summary').textContent='上次完成（北京时间） '+date(d.last?.time)+(d.last?' · '+d.last.source+' → '+d.last.target:'')+(d.config.auto?' · 下次检查不早于 '+date(d.due):'');
  $('records').replaceChildren();
  $('total').textContent=(tab==='waiting'?'待确认':'文件最近状态')+' · '+d.total;
  $('page').textContent=page+1;$('prev').disabled=!page;$('next').disabled=(page+1)*20>=d.total;
  for(const r of d.records){
    const a=node($('records'),'article');node(a,'small',date(r.updated)+' · '+r.status+' '+(r.reason||''));
    node(a,'h3',[r.path,r.name].filter(Boolean).join('/'));
    if(r.new)node(a,'p','→ '+r.new);
    if(['已回送','已入库','中断 · 已暂停'].includes(r.status))continue;
    edit(r,a);
    if(r.status==="再次退回 · 已暂停")continue;
    const reset=r.status==='已忽略'||r.status==='待确认';
    button(a,reset?'重新检查':'忽略',async()=>{await call(reset?'reset':'ignore',{id:r.id});await load();});
    if(r.status==='待确认')button(a,'忽略',async()=>{await call('ignore',{id:r.id});await load();});
  }
}
async function browse(k,stack=[],num=0){
  const parent=stack.at(-1)?.id||'0',d=await call('folders',{parent,page:num});
  const p=$('picker');p.hidden=false;p.replaceChildren();
  node(p,'h3','115 / '+stack.map(x=>x.name).join(' / '));
  if(stack.length){
    button(p,'返回上级',()=>browse(k,stack.slice(0,-1)));
    button(p,'选中当前目录',()=>{$(k).value=parent;dirty=true;p.hidden=true;});
  }
  button(p,'关闭',()=>p.hidden=true);
  const list=node(p,'div');for(const x of d.items)button(list,x.name||x.id,()=>browse(k,[...stack,x]));
  if(num)button(p,'上一页',()=>browse(k,stack,num-1));
  if(d.more)button(p,'下一页',()=>browse(k,stack,num+1));
}
for(const b of TTD.root.querySelectorAll('[data-tab]'))bind(b,()=>{tab=b.dataset.tab;page=0;return load();});
for(const k of ['source','target','auto'])$(k).addEventListener('input',()=>dirty=true);
bind($('pickSource'),()=>browse('source'));bind($('pickTarget'),()=>browse('target'));
bind($('settings'),()=>TTD.openSettings());
bind($('detect'),async()=>{
  const d=await call('detect');$('targets').replaceChildren();
  $('detected').textContent='未识别目录 '+(d.source||'未读到，请手选')+' · 扫描来源 '+(d.targets.length||'未读到');
  for(const id of d.targets)button($('targets'),'回送至 '+id,()=>{$('target').value=id;dirty=true;});
});
bind($('save'),async()=>{
  await call('save',{source:$('source').value.trim(),target:$('target').value.trim(),auto:$('auto').checked});
  dirty=false;await load();show('已保存。');
});
for(const mode of ['preview','apply','cancel'])bind($(mode),async()=>{
  if(dirty&&mode!=='cancel')return show('请先保存目录与开关。');
  await call('queue',{mode});await load();if(mode!=='cancel')TTD.openSettings();
});
bind($('abandon'),async()=>{
  if(!$('abandon').dataset.confirm){
    $('abandon').dataset.confirm='1';
    return show('再次点击将停止恢复，已改名或移动的文件不会回滚。');
  }
  await call('abandon');delete $('abandon').dataset.confirm;dirty=false;await load();
});
bind($('refresh'),load);bind($('prev'),()=>{page--;return load();});bind($('next'),()=>{page++;return load();});
load().catch(e=>show(e.message));
