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
let current,defaults={source:'',targets:[]},names=new Map(),initialized=false;
function folderId(k){
  return $(k).value.trim()||(k==='source'?defaults.source:defaults.targets.length===1?defaults.targets[0]:'');
}
function renderPaths(){
  for(const k of ['source','target']){
    const id=folderId(k);
    $(k+'Name').textContent=names.get(id)||(id?'目录 '+id:!initialized?'跟随 TTD 配置':k==='target'&&defaults.targets.length>1?'请选择扫描来源':'请手动选择目录');
  }
}
async function lookup(id){
  if(!id||names.has(id))return;
  try{
    const r=await call('resolve',{id});
    if(r.name)names.set(id,r.name);
  }catch{ /* A directory can still be selected with the picker. */ }
  renderPaths();
}
async function readDefaults(){
  const d=await call('detect');
  defaults=d;initialized=true;renderPaths();
  $('targets').replaceChildren();
  if(d.targets.length>1)for(const id of d.targets){
    button($('targets'),names.get(id)||'来源 '+id,()=>selectFolder('target',id));
  }
  await lookup(folderId('source'));
  if(!$('local').checked)await lookup(folderId('target'));
}
function selectFolder(k,id){
  $(k).value=id;$(k).dispatchEvent(new Event('input'));
}
function modeUI(){
  const local=$('local').checked;
  $('destination').hidden=$('targetField').hidden=local;
  $('modeHint').textContent=local?'文件留在原文件夹，不移动、不启动整理。':'文件将移至所选目录，交给 TTD 整理。';
  $('apply').textContent=local?'执行改名':'执行改名并移动';
  $('confirm').hidden=true;
  if(dirty){
    if(current?.config.auto)show('原定时任务仍在运行。保存更改后将关闭自动处理。');
    $('apply').disabled=true;
    $('execution').textContent='选择已更改，请点击「立即检测」保存并重新检查。';
    $('auto').disabled=!current?.config.auto;
  }
  renderPaths();
}
function overview(d){
  const last=d.last,c=last?.counts;
  const local=d.config.in_place!==false;
  $('preview').disabled=!!d.pending||!!d.queued;
  $('apply').disabled=!d.preview||!!d.queued||(!d.pending&&d.eligible===0);
  $('historyCheck').hidden=!d.needs_history;
  $('awaiting').textContent=d.pending?'移动结果待核实':(d.awaiting||0)+' 个视频等待确认入库';
  $('openRun').hidden=d.queued!=='apply';
  $('cancel').hidden=$('cancel').disabled=!d.queued;
  $('status').textContent=(d.config.auto?'自动':'手动')+' · '+(local?'仅改名':'改名并移动');
  $('auto').disabled=!d.config.auto&&(!d.ready||!!d.queued);
  $('auto').textContent=d.config.auto?'关闭自动处理':'开启自动处理';
  $('interval').textContent=d.config.auto?'每 '+d.hours+' 小时处理一次，下次检查不早于 '+date(d.due):
    d.ready?'已完成手动验证。开启后，每 '+d.hours+' 小时按当前设置处理。':(local?'手动改名成功后可开启。':'手动移动后，请先检查入库结果。至少核实一个视频已入库才能开启。');
  $('plan').textContent=d.queued?(d.queued==='apply'?'本次确认码 '+d.code+' · 10 分钟内有效':'只读检测，等待运行'):
    !last?'先检测，再决定是否修改':last.mode==='apply'?'已完成处理':'检测完成，尚未修改文件';
  $('summary').textContent=d.queued?(d.queued==='apply'?'打开运行窗口，输入上方确认码并点击「运行」。无需保存，未填码不会执行本次写入。':'请在 TTD 弹窗点「运行」，完成后刷新结果。'):
    last?date(last.time)+' · 扫描 '+c.扫描+' 个视频，'+(last.mode==='apply'?'已处理 '+(c.已原地改名||c.已回送||0):'建议处理 '+c.预览)+' 个，待确认 '+c.待确认+' 个，跳过 '+c.跳过+' 个。':'检测后会在这里对比原名和建议名称。';
  $('examples').replaceChildren();
  if(!d.preview&&last&&!d.pending&&!d.queued)$('plan').textContent='上次结果 · 请按当前设置重新检测';
  for(const x of last?.examples||[]){
    const r=node($('examples'),'div');r.className='comparison';
    for(const [label,name] of [['原文件名',x.old],['建议名称',x.new]]){
      const col=node(r,'div');node(col,'small',label);node(col,'div',name);
    }
  }
  $('execution').textContent=d.preview?'只处理本轮清单。文件变化、复核失败或静置不足 10 分钟会跳过。':'完成检测后才能执行。';
  modeUI();
}
async function load(){
  const d=await call('state',{page,waiting:tab==='waiting'});
  current=d;
  for(const b of TTD.root.querySelectorAll('[data-tab]')) b.setAttribute('aria-current',String(b.dataset.tab===tab));
  $('home').hidden=tab!=='home';$('history').hidden=tab==='home';
  if(!dirty){
    for(const k of ['source','target']) $(k).value=d.config[k]||'';
    $('local').checked=d.config.in_place!==false;
    $('send').checked=d.config.in_place===false;
  }
  $('abandon').hidden=!d.pending;
  if(d.pending)show(d.preview?'上次操作中断，继续前请核对文件位置。':'旧任务已暂停。请核对文件位置，点「停止恢复」后重新检测。');
  overview(d);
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
    button(p,'选中当前目录',()=>{names.set(parent,'/'+stack.map(x=>x.name).join('/'));selectFolder(k,parent);p.hidden=true;});
  }
  button(p,'关闭',()=>p.hidden=true);
  const list=node(p,'div');for(const x of d.items)button(list,x.name||x.id,()=>browse(k,[...stack,x]));
  if(num)button(p,'上一页',()=>browse(k,stack,num-1));
  if(d.more)button(p,'下一页',()=>browse(k,stack,num+1));
}
for(const b of TTD.root.querySelectorAll('[data-tab]'))bind(b,()=>{tab=b.dataset.tab;page=0;return load();});
for(const k of ['source','target','local','send'])$(k).addEventListener('input',()=>{
  dirty=true;
  if(k==='send')lookup(folderId('target'));
  if(k==='local'||k==='send')$('picker').hidden=true;
  modeUI();
});
async function refresh(){
  let result;
  try{if(current?.needs_history)result=await call('history');}
  finally{await load();}
  if(result)show(result.count?'本次核实入库 '+result.count+' 个视频。':'暂无新的入库记录，请稍后再查。');
}
bind($('reload'),refresh);
bind($('checkHistory'),refresh);
bind($('openRun'),()=>TTD.openSettings());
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
bind($('detect'),async()=>{names.clear();await readDefaults();});
async function save(auto=false){
  await call('save',{source:$('source').value.trim(),target:$('target').value.trim(),in_place:$('local').checked,auto});
  dirty=false;
}
bind($('save'),async()=>{await save(!dirty&&current.config.auto);await load();show('已保存。');});
bind($('auto'),async()=>{
  if(dirty&&current.config.auto){
    await call('save',{...current.config,auto:false});
  }else await save(!current.config.auto);
  await load();
});
async function submit(mode){
  if(dirty&&mode==='check')await save();
  if(dirty&&mode==='apply')return show('当前选择已更改，请重新检测。');
  await call('queue',{mode});await load();
  if(mode==='check')TTD.openSettings();
  if(mode==='apply')$('plan').scrollIntoView({block:'center'});
}
bind($('preview'),()=>submit('check'));
bind($('cancel'),()=>submit('cancel'));
bind($('apply'),()=>{
  $('notice').textContent=($('local').checked?'将修改原目录内的文件名，不移动。':'将改名并移动到 '+$('targetName').textContent+'。')+' 只处理本轮检测或已指定的文件及匹配字幕，新增文件留到下次检测。';
  $('confirm').hidden=false;
});
bind($('back'),()=>{$('confirm').hidden=true;});
bind($('commitAction'),()=>submit('apply'));
bind($('abandon'),async()=>{
  if(!$('abandon').dataset.confirm){
    $('abandon').dataset.confirm='1';
    return show('再次点击将停止恢复，已改名或移动的文件不会回滚。');
  }
  await call('abandon');delete $('abandon').dataset.confirm;dirty=false;await load();
});
bind($('refresh'),refresh);bind($('prev'),()=>{page--;return load();});bind($('next'),()=>{page++;return load();});
load().then(()=>{if(current.connected)return readDefaults();}).catch(()=>show('未能读取目录，请重新读取或手动选择。'));
