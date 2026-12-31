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
function modeUI(){
  const local=$('local').checked;
  $('destination').hidden=local;
  $('modeHint').textContent=local?'仅修改原目录内的文件名，不移动文件，不触发整理。':'改名后移至指定目录，由 TTD 继续整理。';
  $('apply').textContent=local?'仅改名一次':'改名并回送一次';
  if(dirty){$('apply').disabled=true;$('execution').textContent='请先保存设置。';}
}
async function load(){
  const d=await call('state',{page,waiting:tab==='waiting'});
  for(const b of TTD.root.querySelectorAll('[data-tab]')) b.setAttribute('aria-current',String(b.dataset.tab===tab));
  $('home').hidden=tab!=='home';$('history').hidden=tab==='home';
  if(!dirty){
    for(const k of ['source','target']) $(k).value=d.config[k]||'';
    $('auto').checked=!!d.config.auto;
    $('local').checked=!!d.config.in_place;
    $('send').checked=!d.config.in_place;
  }
  if(!d.connected) show('首次使用请点「连接与设置」，保存 TTD OpenAPI Token。');
  $('abandon').hidden=!d.pending;
  if(d.pending) show('上次任务中断，下次执行将先核对文件位置。');
  $('stats').replaceChildren();
  for(const k of ['扫描','预览','待确认',d.last?.target===null?'已原地改名':'已回送']){
    const card=node($('stats'),'div');node(card,'small','上轮'+k);node(card,'strong',d.last?.counts[k]??'—');
  }
  $('preview').disabled=d.pending; $('apply').disabled=!d.preview;$('cancel').disabled=!d.queued;
  const operation=d.config.in_place?'仅改名':'改名并回送';
  $('interval').textContent='每 '+d.hours+' 小时';
  $('plan').textContent=d.queued ? '已排队 · '+(d.queued==='apply'?operation:'只读检测') : d.config.auto?'自动处理 · '+operation:'自动处理已关闭';
  $('summary').textContent=d.last?'上次完成 '+date(d.last.time)+' · '+d.last.source+(d.last.target?' → '+d.last.target:' · 原地'):'尚未检测，先选目录或直接测试文件名。';
  if(d.config.auto)$('summary').textContent+=' · 下次检查不早于 '+date(d.due);
  $('execution').textContent=d.preview?'将重新扫描并实际修改符合条件的文件。':'先检测监控目录，再执行。';
  modeUI();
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
    button(p,'选中当前目录',()=>{$(k).value=parent;$(k).dispatchEvent(new Event('input'));p.hidden=true;});
  }
  button(p,'关闭',()=>p.hidden=true);
  const list=node(p,'div');for(const x of d.items)button(list,x.name||x.id,()=>browse(k,[...stack,x]));
  if(num)button(p,'上一页',()=>browse(k,stack,num-1));
  if(d.more)button(p,'下一页',()=>browse(k,stack,num+1));
}
for(const b of TTD.root.querySelectorAll('[data-tab]'))bind(b,()=>{tab=b.dataset.tab;page=0;return load();});
for(const k of ['source','target','auto','local','send'])$(k).addEventListener('input',()=>{
  dirty=true;
  if(k!=='auto')$('auto').checked=false;
  if(k==='local'||k==='send')$('picker').hidden=true;
  modeUI();
});
bind($('reload'),load);
bind($('results'),()=>{tab='all';page=0;return load();});
bind($('sample'),async()=>{
  const name=$('sampleName').value.trim();
  if(!name)return show('请输入影片文件名，例如 庆余年第二季/01.mkv。');
  $('sampleResult').textContent='正在识别…';
  try{
    const r=await call('sample',{name});
    $('sampleResult').textContent=r.new?'建议名称 · '+r.new+' · TMDB '+r.tmdb:'未能唯一匹配，请补充片名、年份或季集信息。';
  }catch(e){$('sampleResult').textContent='';throw e;}
});
$('sampleName').addEventListener('keydown',e=>{if(e.key==='Enter'&&!e.isComposing)$('sample').click();});
bind($('pickSource'),()=>browse('source'));bind($('pickTarget'),()=>browse('target'));
bind($('settings'),()=>TTD.openSettings());
bind($('detect'),async()=>{
  const d=await call('detect');$('targets').replaceChildren();
  $('detected').textContent='未识别目录 '+(d.source||'未读到，请手选')+' · 扫描来源 '+(d.targets.length||'未读到');
  for(const id of d.targets)button($('targets'),'回送至 '+id,()=>{$('target').value=id;$('target').dispatchEvent(new Event('input'));});
});
async function save(){
  await call('save',{source:$('source').value.trim(),target:$('target').value.trim(),in_place:$('local').checked,auto:$('auto').checked});
  dirty=false;
}
bind($('save'),async()=>{await save();await load();show('已保存。');});
for(const mode of ['preview','apply','cancel'])bind($(mode),async()=>{
  if(dirty&&mode==='preview')await save();
  if(dirty&&mode==='apply')return show('请先保存设置。');
  await call('queue',{mode:mode==='preview'?'check':mode});await load();if(mode!=='cancel')TTD.openSettings();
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
