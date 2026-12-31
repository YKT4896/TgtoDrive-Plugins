const $ = id => TTD.root.querySelector('#'+id);
const call = (action,payload={}) => TTD.call(action,payload);
let tab='home',page=0,dirty=false,tplDirty=false,preset='ttd',pollTimer=null,lastStamp=0;
const checked=new Set();
const show = msg => $('message').textContent=msg;
const date = t => t ? new Date(t*1000).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai'}) : '暂无';
const confLabel = c => ({high:'✅ 识别可靠',medium:'⚠️ 需留意',low:'❓ 不确定'})[c]||'';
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
  button(a,'手动指定影片',()=>{box.hidden=!box.hidden;});
  const fields=row(box),title=input(fields,'影片名',r.hint.title);
  const kind=node(fields,'select');kind.setAttribute('aria-label','类型');
  node(kind,'option','电影').value='movie';node(kind,'option','剧集').value='tv';kind.value=r.hint.kind;
  const numbers=row(box);
  const season=input(numbers,'季号',r.hint.season||1,'number'),episode=input(numbers,'集号',r.hint.episode||1,'number');
  const batch=check(numbers,'同目录同剧一起处理，保留各自集号');
  const sync=()=>numbers.hidden=kind.value!=='tv';kind.addEventListener('change',sync);sync();
  const remember=check(box,'记住这次匹配，下次同名自动用');
  const results=node(box,'div');
  button(fields,'搜索',async()=>{
    results.replaceChildren();node(results,'p','正在搜索…');
    const hits=await call('search',{id:r.id,title:title.value,kind:kind.value});
    results.replaceChildren();
    if(!hits.items.length) node(results,'p','没有找到，换个片名试试。');
    hits.items.forEach((it,index)=>button(results,'就它了：'+it.title+' ('+it.year+')',async()=>{
      await call('choose',{id:r.id,index,season:season.value,episode:episode.value,batch:batch.checked,remember:remember.checked,tmdb:it.id});
      await load();show('已保存。回到「开始整理」重新检测后即可执行。');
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
  $('modeHint').textContent=local?'文件留在原文件夹，只改名字，不移动、不启动整理。':'文件改名后移至所选目录，交给 TTD 整理入库。';
  $('apply').textContent=local?'执行改名':'执行改名并移动';
  if(dirty){
    if(current?.config.auto)show('原定时任务仍在运行。保存更改后将关闭自动处理。');
    $('apply').disabled=true;
    $('execution').textContent='选择已更改，请点击「立即检测」保存并重新检查。';
    $('auto').disabled=!current?.config.auto;
  }
  renderPaths();
}
function tplPayload(){
  return {template:preset,template_tv:$('tplTv').value.trim(),template_movie:$('tplMovie').value.trim()};
}
function renderPresets(d){
  const box=$('presetCards');box.replaceChildren();
  const cards=[...Object.entries(d.presets||{}),['custom',{label:'自定义'}]];
  for(const [key,p] of cards){
    const l=node(box,'label');const r=input(l,p.label,'','radio');r.name='preset';r.checked=preset===key;
    l.append(p.label);
    if(p.tv)node(l,'small','剧集示例模板：'+p.tv);
    r.addEventListener('change',()=>{preset=key;tplDirty=true;$('customTpl').hidden=key!=='custom';previewSample();});
  }
  $('customTpl').hidden=preset!=='custom';
}
function overview(d){
  const last=d.last,c=last?.counts;
  const local=d.config.in_place!==false;
  $('wizard').hidden=d.connected;
  $('statWaiting').textContent=d.stats?.waiting??'–';
  $('statDone').textContent=d.stats?.done??'–';
  $('statArchived').textContent=d.stats?.archived??'–';
  $('statLast').textContent=last?date(last.time):'还没运行过';
  $('statAuto').textContent=d.config.auto?'每 '+d.hours+' 小时':'未开启';
  $('waitingBadge').textContent=d.stats?.waiting?'('+d.stats.waiting+')':'';
  $('preview').disabled=!!d.pending||!!d.queued||!d.connected;
  $('apply').disabled=!d.preview||!!d.queued||(!d.pending&&d.eligible===0);
  $('historyCheck').hidden=!d.needs_history;
  $('awaiting').textContent=d.pending?'移动结果待核实':(d.awaiting||0)+' 个视频等待确认入库';
  $('openRun').hidden=!d.queued;
  $('cancel').hidden=$('cancel').disabled=!d.queued;
  $('queueHint').textContent=d.queued?'⏳ 任务已排队。点「打开运行窗口」再点「运行」立即执行，或等宿主每小时心跳自动执行；本页会自动刷新。':'';
  $('status').textContent=(d.config.auto?'自动':'手动')+' · '+(local?'只改名':'改名并移动');
  $('auto').disabled=!d.config.auto&&(!d.ready||!!d.queued);
  $('auto').textContent=d.config.auto?'关闭自动处理':'开启自动处理';
  $('interval').textContent=d.config.auto?'每 '+d.hours+' 小时处理一次，下次检查不早于 '+date(d.due)+'。识别不确定的文件会留到「待确认」，不会乱改。':
    d.ready?'✅ 已手动成功处理过。开启后，每 '+d.hours+' 小时按当前设置自动处理新文件。':'手动成功处理一次后即可开启，不用等入库核实。';
  $('plan').textContent=d.queued?(d.queued==='apply'?'已确认，等待执行':d.queued==='undo'?'撤销已排队，等待执行':'正在检测，等待执行'):
    !last?'先点上面的「立即检测」。':last.mode==='apply'?'✅ 已完成处理':last.mode==='undo'?'↩️ 已撤销改名':'检测完成，尚未修改文件';
  $('summary').textContent=d.queued?'执行完成后这里会自动更新，不用手动刷新。':
    last?date(last.time)+' · 扫描 '+c.扫描+' 个视频，'+(last.mode==='apply'?'已处理 '+(c.已原地改名||c.已回送||0):'建议处理 '+c.预览)+' 个，待确认 '+c.待确认+' 个，跳过 '+c.跳过+' 个。'+(c.待确认?'点上方「待确认」可以逐个或批量处理。':''):'检测后会在这里对比原名和建议名称。';
  $('examples').replaceChildren();
  if(!d.preview&&last&&!d.pending&&!d.queued)$('plan').textContent='上次结果 · 请按当前设置重新检测';
  for(const x of last?.examples||[]){
    const r=node($('examples'),'div');r.className='comparison';
    for(const [label,name] of [['原文件名',x.old],['建议名称',x.new]]){
      const col=node(r,'div');node(col,'small',label);node(col,'div',name);
    }
  }
  $('execution').textContent=d.preview?'只处理本轮检测清单里的文件，新增文件留到下次检测。':'完成检测后才能执行。';
  modeUI();
}
function schedulePoll(d){
  clearTimeout(pollTimer);
  if(d.queued)pollTimer=setTimeout(()=>load().catch(()=>{}),5000);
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
  if(!tplDirty){
    preset=d.config.template||'ttd';
    $('tplTv').value=d.config.template_tv||'';
    $('tplMovie').value=d.config.template_movie||'';
    renderPresets(d);
  }
  $('abandon').hidden=!d.pending;
  if(d.pending)show(d.preview?'上次操作中断，继续前请核对文件位置。':'旧任务已暂停。请核对文件位置，点「停止恢复」后重新检测。');
  overview(d);
  schedulePoll(d);
  $('records').replaceChildren();
  $('total').textContent=(tab==='waiting'?'待确认（识别不确定，需要你拍板）':'处理记录')+' · 共 '+d.total+' 条';
  $('batchBar').hidden=tab!=='waiting'||!d.total;
  $('batchCount').textContent=checked.size?'已勾选 '+checked.size+' 个':'勾选后可批量处理';
  $('page').textContent='第 '+(page+1)+' 页';$('prev').disabled=!page;$('next').disabled=(page+1)*20>=d.total;
  if(!d.records.length)node($('records'),'p',tab==='waiting'?'🎉 没有待确认的文件。':'还没有记录，先去「开始整理」检测一次吧。');
  for(const r of d.records){
    const a=node($('records'),'article');
    if(tab==='waiting'){
      const c=check(a,' 勾选批量处理');c.checked=checked.has(r.id);
      c.addEventListener('change',()=>{c.checked?checked.add(r.id):checked.delete(r.id);
        $('batchCount').textContent=checked.size?'已勾选 '+checked.size+' 个':'勾选后可批量处理';});
    }
    node(a,'small',date(r.updated)+' · '+r.status+' '+(r.reason||'')+' '+confLabel(r.confidence));
    node(a,'h3',[r.path,r.name].filter(Boolean).join('/'));
    if(r.new)node(a,'p','→ '+r.new);
    if(r.undoable)button(a,'↩️ 撤销改名',async()=>{
      if(!a.dataset.confirmUndo){a.dataset.confirmUndo='1';return show('再点一次「撤销改名」确认还原原名'+(r.status==='已回送'?'并移回原目录':'')+'。');}
      await call('undo',{id:r.id});await load();
      show('撤销已排队。点「打开运行窗口」运行可立即执行，或等心跳自动执行。');
    });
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
for(const b of TTD.root.querySelectorAll('[data-tab]'))bind(b,()=>{tab=b.dataset.tab;page=0;checked.clear();return load();});
for(const k of ['source','target','local','send'])$(k).addEventListener('input',()=>{
  dirty=true;
  if(k==='send')lookup(folderId('target'));
  if(k==='local'||k==='send')$('picker').hidden=true;
  $('confirm').hidden=true;
  modeUI();
});
for(const k of ['tplTv','tplMovie'])$(k).addEventListener('input',()=>{tplDirty=true;});
async function refresh(){
  let result;
  try{if(current?.needs_history)result=await call('history');}
  finally{await load();}
  if(result)show(result.count?'本次核实入库 '+result.count+' 个视频。':'暂无新的入库记录，请稍后再查。');
}
bind($('reload'),refresh);
bind($('checkHistory'),refresh);
bind($('openRun'),()=>TTD.openSettings());
bind($('wizardSettings'),()=>TTD.openSettings());
bind($('wizardReload'),async()=>{await load();if(current.connected)await readDefaults();});
bind($('results'),()=>{tab='all';page=0;return load();});
async function previewSample(){
  const name=$('sampleName').value.trim();
  if(!name)return;
  $('sampleResult').textContent='正在识别…';
  try{
    const r=await call('sample',{name,...tplPayload()});
    $('sampleResult').textContent=r.new?'预览：'+r.new+'　'+confLabel(r.confidence)+'（TMDB '+r.tmdb+'）':'未能唯一匹配，请补充片名、年份或季集信息。';
  }catch(e){$('sampleResult').textContent='预览失败：'+(e.message||'请稍后重试');}
}
bind($('sample'),async()=>{
  if(!$('sampleName').value.trim())return show('先粘贴一个带扩展名的文件名，例如 [GM-Team][国漫][仙逆][2023][173][AVC][GB][1080P].mp4');
  await previewSample();
});
$('sampleName').addEventListener('keydown',e=>{if(e.key==='Enter'&&!e.isComposing)$('sample').click();});
bind($('pickSource'),()=>browse('source'));bind($('pickTarget'),()=>browse('target'));
bind($('settings'),()=>TTD.openSettings());
bind($('detect'),async()=>{names.clear();await readDefaults();show('已重新读取 TTD 目录。');});
async function save(auto=false){
  await call('save',{source:$('source').value.trim(),target:$('target').value.trim(),in_place:$('local').checked,auto,...tplPayload()});
  dirty=false;tplDirty=false;
}
bind($('save'),async()=>{await save(!dirty&&current.config.auto);await load();show('✅ 已保存。');});
bind($('saveTpl'),async()=>{await save(current.config.auto&&!dirty);await load();show('✅ 文件名格式已保存，重新检测后生效。');});
bind($('auto'),async()=>{
  if(dirty&&current.config.auto){
    await call('save',{...current.config,auto:false});
  }else await save(!current.config.auto);
  await load();
  show(current.config.auto?'✅ 自动处理已开启。':'自动处理已关闭。');
});
async function submit(mode){
  if(dirty&&mode==='check')await save();
  if(dirty&&mode==='apply')return show('当前选择已更改，请重新检测。');
  await call('queue',{mode});await load();
  if(mode==='check')show('⏳ 检测已排队。点「打开运行窗口」再点「运行」立即检测，或等心跳自动执行；结果会自动刷新。');
  if(mode==='apply'){$('confirm').hidden=true;show('⏳ 已确认并排队。点「打开运行窗口」运行可立即执行，或等心跳自动执行。');}
}
bind($('preview'),()=>submit('check'));
bind($('cancel'),()=>submit('cancel'));
bind($('apply'),()=>{
  const list=$('confirmList');list.replaceChildren();
  const plan=current.plan||[];
  if(!plan.length)node(list,'p','本轮清单为空，请重新检测。');
  for(const x of plan){
    const r=node(list,'div');r.className='comparison';
    const a=node(r,'div');node(a,'small','原文件名');node(a,'div',[x.path,x.name].filter(Boolean).join('/'));
    const b=node(r,'div');node(b,'small','新名称 '+confLabel(x.confidence));node(b,'div',x.new);
  }
  if(current.eligible>plan.length)node(list,'p','…共 '+current.eligible+' 个文件，上方只显示前 '+plan.length+' 个。');
  $('notice').textContent=($('local').checked?'将修改原目录内的文件名，不移动。':'将改名并移动到 '+$('targetName').textContent+'，交给 TTD 整理。')+' 只处理本轮检测或已指定的文件及匹配字幕，新增文件留到下次检测。';
  $('confirm').hidden=false;
  $('confirm').scrollIntoView({block:'center'});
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
bind($('batchIgnore'),async()=>{
  if(!checked.size)return show('先勾选要忽略的文件。');
  const r=await call('batch_ignore',{ids:[...checked]});checked.clear();await load();
  show('已忽略 '+r.count+' 个文件。');
});
bind($('batchReset'),async()=>{
  if(!checked.size)return show('先勾选要重新检查的文件。');
  const r=await call('batch_reset',{ids:[...checked]});checked.clear();await load();
  show('已标记 '+r.count+' 个文件重新检查，下次检测会再试。');
});
bind($('refresh'),refresh);bind($('prev'),()=>{page--;return load();});bind($('next'),()=>{page++;return load();});
load().then(()=>{if(current.connected)return readDefaults();}).catch(()=>show('未能读取状态，请点「刷新状态」重试。'));
