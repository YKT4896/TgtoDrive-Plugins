(()=>{
const $=id=>TTD.root.querySelector('#'+id), main=TTD.root.querySelector('main');
let state, logs='wall', draft, apiResult, scanning=false;
const feedResults=new Map();
function signal(id,text,tone='idle'){
 const node=$(id);node.textContent=text;node.dataset.tone=tone;
}
function signals(){
 if(!state)return;
 const feeds=state.cards.filter(c=>c.enabled);
 const results=feeds.map(c=>feedResults.get(c.id)||{status:c.error?'失败':c.checked?'通过':'未检查',detail:c.error});
 const bad=results.filter(r=>r.status==='失败'),ok=results.filter(r=>r.status==='通过').length;
 const api=state.connected?apiResult:null,pass=api?.status==='通过',fail=api?.status==='失败';
 signal('rssSignal',!feeds.length?(state.cards.length?'RSS 已暂停':'RSS 未添加'):bad.length?'RSS '+bad.length+' 个异常':ok===feeds.length?'RSS 上次正常':ok?'RSS '+ok+'/'+feeds.length+' 正常':'RSS 待检查',bad.length?'bad':ok===feeds.length&&ok?'ok':'idle');
 signal('apiSignal',!state.connected?'本体 未连接':pass?'本体 已连通':fail?'本体 连接失败':api?'本体 未验证':'本体 检查中',pass?'ok':fail?'bad':'idle');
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
 signal('saveSignal',state.control?.auto===false?'定时已暂停':state.active?'自动转存 已开':'自动转存 已关',state.active?'ok':'idle');
 signal('fillSignal',state.autoFill?'自动补番 已开':'自动补番 已关',state.autoFill?'ok':'idle');
 const problems=[];
 const counts=state.tasks?.counts||{};
 $('sourceBatch').hidden=logs!==false||state.cards.filter(c=>!c.manual).length<2;
 $('bulkFeed').hidden=logs!==false||!feeds.some(c=>c.personal);
 $('bulkFeed').disabled=scanning;
 if(state.pollError)problems.push(state.pollError);
 const pending=Object.entries(counts).reduce((n,[k,v])=>n+(['已入库','已归档','已换源'].includes(k)?0:v),0);
 $('tasks').hidden=false;
 $('tasks').textContent=pending?'任务中心 · '+pending:'任务中心';
 if(state.stage?.enabled)el(paths,'div','115 自动改名 · '+state.stage.stage.path+' → '+state.stage.target.path);
 else if(disks.includes('115'))btn(paths,'115 直转 · 未启用暂存，点此设置',stagePanel);
 if(state.tasks?.rows?.some(x=>x[2]))problems.push('请到任务中心查看处理进度。');
 if(bad.length)problems.push(bad[0].detail||'订阅读取失败，请测试连接。');
 if(fail)problems.push(api.detail);
 if(invalid.length)problems.push(invalid.map(d=>drive(d.id)).join('、')+' 未配置，请在影视探索中设置目录。');
 if(!state.connected&&feeds.length)problems.push('仅查看更新无需令牌。要转存，请在「设置」填写 OpenAPI 令牌。');
 else if(pass&&!targets.length)problems.push('请在保存位置中选择网盘。');
 else if(state.active&&pass&&!api.targets?.length)problems.push('本体可访问，但未返回网盘配置。请打开保存位置核对目录。');
 $('issue').textContent=problems.join(' ');$('issue').hidden=!problems.length;
}
async function verifyAPI(){
 apiResult=null;signals();
 if(!state?.connected)return;
 try{apiResult=await TTD.call('probe',{api:true})}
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
async function invoke(action,payload={},button){
 const err=$('panel').open?$('panelError'):$('dialogtitle').closest('dialog').open?$('warning'):$('error');
 err.textContent='';if(button){button.disabled=true;button.setAttribute('aria-busy','true')}
 try{const result=await TTD.call(action,payload);if(result?.problem){err.textContent=result.problem;return}return result}
 catch(e){err.textContent=e.code==='PLUGIN_BUSY'?'任务正在运行，请稍后重试。':e.message||'暂时无法操作，请稍后再试。'}
 finally{if(button){button.disabled=false;button.removeAttribute('aria-busy')}}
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
$('test').onclick=async()=>{
 const box=$('checks'),b=$('test');box.hidden=false;box.replaceChildren();
 b.disabled=true;b.textContent='正在测试…';
 try{
  const current=await invoke('status');if(!current)return;
  state={...state,cards:current.cards,connected:current.connected,active:current.active,targets:current.targets,autoDisk:current.autoDisk,pinned:current.pinned,target:current.target,shares:current.shares,autoFill:current.autoFill};
  const feeds=current.cards.filter(c=>c.enabled);
  if(!feeds.length)el(box,'p','还没有启用的订阅。添加订阅时可先测试链接。');
  for(const c of feeds)await check(box,c.name==='等待检查'?'订阅 '+(feeds.indexOf(c)+1):c.name,{id:c.id});
  await check(box,'TgtoDrive 接口',{api:true});
  if(state.connected)btn(box,'测试 TTD 代理',async e=>{const r=await invoke('proxy_test',{},e.currentTarget);if(r)note(r.text,box)});
  btn(box,'收起结果',()=>{box.hidden=true});
 }finally{b.disabled=false;b.textContent='测试连接'}
};
function open(){reset();$('url').value='';dialog.showModal();$('url').focus()}
const panel=$('panel'),body=$('panelBody');
function showPanel(title){
 panel.classList.remove('wide','detail');panel.scrollTop=0;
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
 if(s){panel.close();if(['connect','disconnect'].includes(action))apiResult=null;render(s);if(['connect','disconnect'].includes(action))await verifyAPI();TTD.notify('已更新','success')}
}
function locationText(d){
 return !d?.ready?'目录未配置':d.path&&!/^(?:目录\s*)?\d+$/.test(d.path)?d.path:'已配置，TTD 未返回完整路径';
}
function selectedDisks(drives){
 if(!state.autoDisk)return state.targets||[state.target].filter(x=>x&&x!=='none');
 const ready=drives.filter(x=>x.ready);
 return ready.length===1&&(!state.pinned||state.pinned===ready[0].id)?[ready[0].id]:[];
}
function mikanLinks(text){
 const ids=new Set();
 for(const m of text.matchAll(/(?:^|[\s"'(（<])(?:https?:\/\/(?:www\.mikanani\.me|mikanani\.me|mikanime\.tv))?\/(?:Home\/Bangumi\/([1-9]\d{0,9})|RSS\/Bangumi\?bangumiId=([1-9]\d{0,9}))(?=$|[\s/?&#"'<>),，。；）])/gi))
  ids.add(m[1]||m[2]);
 return [...ids]
}
$('sourceBatch').onclick=()=>{
 showPanel('批量管理订阅');
 note('仅修改侧栏添加的订阅。设置中的 RSS 请到设置修改。');
 const tools=el(body,'div','','tools'),count=el(tools,'strong');
 const list=el(body,'div','','batchList');
 const rows=state.cards.filter(c=>!c.manual).map(c=>[c,input(c.name+(c.enabled?' · 追更中':' · 已暂停'),false,'checkbox',list)]);
 const refresh=()=>count.textContent='已选 '+rows.filter(([,b])=>b.checked).length+' / '+rows.length;
 for(const [,b] of rows)b.onchange=refresh;
 for(const [title,fn] of [['全选',()=>true],['反选',b=>!b.checked],['清空选择',()=>false]]){
  btn(tools,title,()=>{for(const [,b] of rows)b.checked=fn(b);refresh()})
 }
 refresh();
 for(const [title,enabled] of [['暂停所选',false],['恢复所选',true]])btn(body,title,e=>{
  const ids=rows.filter(([c,b])=>b.checked&&c.enabled!==enabled).map(([c])=>c.id);
  if(!ids.length){$('panelError').textContent='没有需要更改的订阅';return}
  update('source_batch',{ids,enabled},e)
 })
};
$('bulkFeed').onclick=()=>{
 if(scanning)return;
 const feeds=state.cards.filter(c=>c.enabled&&c.personal);
 showPanel('导入已有订阅');
 const select=el(body,'select');select.setAttribute('aria-label','关联个人 RSS');
 feeds.forEach((f,i)=>{el(select,'option','个人 RSS '+(i+1)+' · '+(f.shows||0)+' 部'+(f.recent?.length?' · '+f.recent[0].slice(0,25):'')).value=f.id});
 select.hidden=feeds.length===1;
 note('在蜜柑「我的订阅」选中番剧后复制粘贴，或每行粘贴一个单番页面链接。请勿粘贴密码或个人令牌。');
 const field=el(body,'textarea');field.rows=5;field.placeholder='https://mikanani.me/Home/Bangumi/3887';
 field.setAttribute('aria-label','蜜柑单番链接');
 const status=note('等待粘贴链接');
 const help=el(body,'details');el(help,'summary','以前订的老番没有显示？');
 note('个人 RSS 只包含近期发布。可用配套的历史导出工具在电脑浏览器逐季读取名单，再把生成的链接粘贴到这里。也可以从蜜柑逐季复制单番链接。',help);status.setAttribute('role','status');
 note('导入时只建档。之后按设置追新，开启自动补番也会补旧集。单番可能包含多个字幕组，取消订阅后请在追更墙停追。');
 const report=el(body,'div');
 const start=btn(body,'开始导入',async()=>{
  const ids=mikanLinks(field.value),id=select.value;
  if(!ids.length||scanning)return;
  const errors=[];let added=0,old=0;
  report.replaceChildren();scanning=true;clearTimeout(posterTimer);
  field.disabled=select.disabled=start.disabled=true;
  try{
   for(const [i,mid] of ids.entries()){
    if(!panel.open||!body.contains(field))break;
    status.textContent='正在读取 '+(i+1)+' / '+ids.length;
    const r=await invoke('import_show',{id,mid});
    if(!r){errors.push(mid);note('编号 '+mid+' · '+($('panelError').textContent||'读取失败'),report)}
    else if(r.existing)old++;else added++
   }
   const left=ids.length-added-old-errors.length;
   const msg='新增 '+added+' 部 · 已有 '+old+' 部 · 失败 '+errors.length+' 部'+(left?' · 未处理 '+left+' 部':'');
   status.textContent=msg;activity(msg);
   field.value=errors.map(mid=>'https://mikanani.me/Home/Bangumi/'+mid).join('\n');
   start.textContent=errors.length?'重试失败项':'开始导入';
  }finally{
   scanning=false;field.disabled=select.disabled=false;start.disabled=!field.value;
   const s=await invoke('status');if(s)render(s)
  }
 },'primary');
 start.disabled=true;
 field.oninput=()=>{
  const n=mikanLinks(field.value).length;start.disabled=!n;
  status.textContent=n?'已识别 '+n+' 部，重复链接已合并':'请粘贴单番链接，只有片名或个人 RSS 无法导入';
  start.textContent='开始导入'
 };
 field.onpaste=e=>{
  const html=e.clipboardData?.getData('text/html')||'';
  const ids=mikanLinks([...html.matchAll(/<a\b[^>]*?\bhref\s*=\s*["']([^"']+)["']/gi)].map(m=>m[1]).join('\n')+'\n'+(e.clipboardData?.getData('text/plain')||''));
  if(!ids.length)return;
  e.preventDefault();
  field.setRangeText('\n'+ids.map(mid=>'https://mikanani.me/Home/Bangumi/'+mid).join('\n')+'\n',field.selectionStart,field.selectionEnd,'end');
  field.oninput()
 }
};
async function tasksPanel(offset=0,issues=false,sid="",episodes=[],chosen=new Map()){
 showPanel(sid?'本季任务':'任务中心');
 const busy=el(body,'p','正在读取任务…','muted');
 panel.classList.add('wide');
 const list=await invoke('task_list',{offset,sid,episodes,issues:issues===true,category:typeof issues==='string'?issues:''});
 if(!list||!body.contains(busy)){busy.remove();return}
 busy.remove();
 const controls=el(body,'div','','tools');
 for(const [k,v] of [[false,'全部任务'],['working','下载中'],['organize','整理中'],['verify','已提交待核实'],['done','已完成'],[true,'需核对 '+list.issues]])
  btn(controls,v,()=>tasksPanel(0,k,sid,episodes)).setAttribute('aria-pressed',String(issues===k));
 btn(controls,'核对进度',async e=>{
  const s=await invoke('task_check',{advance:true},e.currentTarget);
  if(s){render(s);tasksPanel(offset,issues,sid,episodes)}
 },'primary');
 note('翻页保留已选项，切换筛选会清空。按住 Shift 可连续选择。核对进度会继续改名并移交。');
 if(!list.rows.length){note('本页暂无任务');if(offset)btn(body,'返回首页',()=>tasksPanel(0,issues,sid,episodes));return}
 const selection=chosen,checks=[],selector=el(body,'div','','tools selectTools');
 const tools=el(body,'div','','tools');
 const msg=el(body,'p','','muted');msg.setAttribute('role','status');
 let ask='',anchor=-1;
 const count=el(selector,'strong','','muted');
 function reflect(){
  ask='';msg.textContent='';tools.hidden=!selection.size;
  count.textContent='已选 '+selection.size+' / '+list.count;
  for(const [row,input] of checks)input.checked=selection.has(row.id);
 }
 function choose(mode){
  if(mode==='clear')selection.clear();
  for(const [row,input] of checks){
   if(input.disabled||mode==='clear')continue;
   const yes=mode==='all'||(mode==='invert'&&!selection.has(row.id))||(mode==='issue'&&row.issue)||(mode==='failed'&&['下载失败','文件缺失'].includes(row.phase));
   if(yes)selection.set(row.id,row);else selection.delete(row.id)
  }
  reflect()
 }
 for(const [op,title] of [['all','全选本页'],['invert','反选本页'],['issue','只选需核对'],['failed','只选失败'],['clear','清空选择']])
  btn(selector,title,()=>choose(op));
 if(list.count>list.rows.length)btn(selector,'全选筛选结果',async e=>{
  const b=e.currentTarget;b.disabled=true;
  const found=new Map();
  try{
   for(let i=0;i<list.count;i+=30){
    if(!body.contains(selector))return;
    const page=i===offset?list:await invoke('task_list',{offset:i,sid,episodes,issues:issues===true,category:typeof issues==='string'?issues:''});
    if(!page||page.count!==list.count){msg.textContent='列表发生变化，请刷新重选';return}
    for(const row of page.rows)if(row.sid)found.set(row.id,row)
   }
   if(found.size>500){msg.textContent='单次最多处理 500 项，请缩小筛选范围。';return}
   selection.clear();for(const [id,row] of found)selection.set(id,row);reflect()
  }finally{b.disabled=false}
 });
 btn(tools,'核对所选',async e=>{
  const ids=[...selection.keys()];
  if(!ids.length||ids.length>500){msg.textContent='请选择 1 至 500 项';return}
  const r=await invoke('task_check',{ids,advance:false},e.currentTarget);
  if(r){render(r);TTD.notify('已核对 '+(r.checked||0)+' 项整理记录，未改名或移动文件','success');tasksPanel(offset,issues,sid,episodes)}
 });
 for(const [op,title] of [['missing','确认已删除'],['retry','重试原资源'],['alternate','换源补集'],['ignore','忽略此集'],['restore','恢复追更']]){
  btn(tools,title,async e=>{
   const rows=[...selection.values()].filter(r=>{
    if(op==='retry'||op==='alternate')return ['下载失败','文件缺失'].includes(r.phase);
    if(op==='missing')return ['已受理','已移交','已整理，待核实','整理失败','待核对','移交待核对','提交待核对'].includes(r.phase);
    return op==='restore'?r.ignored:!r.ignored
   });
   const skipped=selection.size-rows.length;
   if(!rows.length){msg.textContent='没有适用的任务。仅下载失败或已确认缺失的任务可以重试、换源。';return}
   if(rows.length>500){msg.textContent='请分批操作，每次最多 500 项';return}
   if((!['ignore','restore'].includes(op)||rows.length>1||skipped)&&ask!==op){
    ask=op;msg.textContent='将处理 '+rows.length+' 项，跳过 '+skipped+' 项。'+(!['ignore','restore'].includes(op)?'请确认网盘内没有文件和进行中任务。':'')+'再次点击「'+title+'」确认。';return
   }
   ask='';
   const s=await invoke('task_change',{op,ids:rows.map(r=>r.id),confirmed:true},e.currentTarget);
   if(s){render(s);TTD.notify('已处理 '+rows.length+' 项，跳过 '+skipped+' 项','success');tasksPanel(offset,issues,sid,episodes)}
  })
 }
 for(const row of list.rows){
  const box=el(body,'div','','taskRow'),label=el(box,'label');
  const check=el(label,'input');check.type='checkbox';check.disabled=!row.sid;
  const i=checks.push([row,check])-1;
  check.onclick=e=>{
   const first=e.shiftKey&&anchor>=0?anchor:i;
   for(let j=Math.min(first,i);j<=Math.max(first,i);j++){
    const [v,field]=checks[j];if(field.disabled)continue;
    if(check.checked)selection.set(v.id,v);else selection.delete(v.id)
   }
   anchor=i;reflect()
  };
  el(label,'span',row.title);
  if(row.original?.length){const d=el(box,'details');el(d,'summary','原始文件名');for(const v of row.original)el(d,'small',v)}
  el(box,'small',(row.ignored?'已忽略 · ':'')+row.phase+(row.note?' · '+row.note:''),row.issue?'warn':'muted')
 }
 reflect();
 const nav=el(body,'div','','tools');
 if(offset)btn(nav,'上一页',()=>tasksPanel(offset-30,issues,sid,episodes,selection));
 el(nav,'span',(offset+1)+'–'+(offset+list.rows.length)+' / '+list.count);
 if(offset+30<list.count)btn(nav,'下一页',()=>tasksPanel(offset+30,issues,sid,episodes,selection))
}
$('tasks').onclick=()=>tasksPanel();
function stagePanel(){
 showPanel('115 磁链自动改名');
 const config=state.stage||{};
 let target=config.target,stage=config.stage||{id:'auto',path:'/RSS追更暂存'};
 note('仅处理 115 磁链。下载到暂存目录，改名后移入 TTD 监控目录。空文件夹会保留复用。已提交任务仍按原位置完成。');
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
  for(const [key,name] of dir.folders){
   const line=el(box,'div','','folderLine');
   btn(line,name+' ›',()=>browse(which,key),'folderRow');
   btn(line,'选这里',async e=>{
    const chosen=await invoke('folders',{id:key},e.currentTarget);
    if(!chosen||!box.contains(line))return;
    if(which==='stage')stage=chosen;else target=chosen;
    describe();box.replaceChildren();ack.checked=false
   })
  }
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
  const saved=await invoke('stage_on',{stage:stage.id,target:target.id,confirmed:true},e.currentTarget);
  if(saved){panel.close();render(saved);activity('已启用 115 暂存 · '+saved.stage.stage.path+' → '+saved.stage.target.path)}
 },'primary');
 if(config.enabled)btn(body,'核对两个目录',async e=>{
  const r=await invoke('stage_verify',{},e.currentTarget);
  if(r?.verified)note('已确认 115 账号、暂存和移交目录均可访问。')
 });
 if(config.enabled)btn(body,'关闭自动改名',e=>update('stage_off',{},e));
 if(!target)use.click()
}

async function wizard(){
 const latest=await invoke("status",{},$("wizard"));if(!latest)return;
 render(latest);
 showPanel('保存位置');
 if(!state?.connected){
  note('先在「设置 → 基础设置」填写 OpenAPI 令牌，保存后即可读取网盘。');
  btn(body,'打开设置',()=>{panel.close();openSettings()},'primary');return
 }
 btn(body,state.stage?.enabled?'115 自动改名 · 已开':'115 自动改名 · 设置',stagePanel);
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
 field.oninput=draw;draw();
}
function batch(){
 showPanel('批量管理');
 note('默认仅选择本页。修改偏好会统一覆盖所选番剧的字幕、字幕组和画质。');
 const all=input('全选本页',false,'checkbox');
 const list=el(body,'div','','batchList');
 const boxes=state.wall.map(x=>[x.id,input(x.name+' · 第 '+x.season+' 季',false,'checkbox',list)]);
 let across=false;
 const tools=el(body,'div','','tools'),count=el(tools,'strong');
 function paint(){
  across=false;for(const b of body.querySelectorAll('[data-confirm]'))delete b.dataset.confirm;
  const n=boxes.filter(([,b])=>b.checked).length;
  all.indeterminate=n>0&&n<boxes.length;all.checked=n===boxes.length&&n>0;
  count.textContent='已选 '+n+' / '+boxes.length
 }
 function choose(fn){boxes.forEach(([,b],i)=>b.checked=!!fn(state.wall[i],b));paint()}
 all.onchange=()=>choose(()=>all.checked);
 for(const [,box] of boxes)box.onchange=paint;
 btn(tools,'反选',()=>choose((x,b)=>!b.checked));
 btn(tools,'只选追更中',()=>choose(x=>!x.stopped&&!x.ended));
 btn(tools,'只选可补集',()=>choose(x=>x.available?.length));
 btn(tools,'清空选择',()=>choose(()=>false));paint();
 if(state.wallIds?.length>boxes.length)btn(tools,'全选筛选结果',()=>{
  choose(()=>true);across=true;count.textContent='已跨页选择 '+state.wallIds.length+' 部'
 });
 function apply(op,e){
  const ids=across?state.wallIds:boxes.filter(([,b])=>b.checked).map(([k])=>k);
  if(!ids.length){$('panelError').textContent='先选择番剧';return}
  if(across&&e.currentTarget.dataset.confirm!==String(ids.length)){
   e.currentTarget.dataset.confirm=String(ids.length);$('panelError').textContent='将修改筛选结果中的 '+ids.length+' 部番剧，请再次点击确认';return
  }
  update('batch',{ids,op,quality:q.value,subtitle:sub.value,groups:g.value},e);
 }
 btn(body,'暂停所选',e=>apply('pause',e));btn(body,'恢复所选',e=>apply('resume',e));
 const sub=subtitles(body);
 const q=el(el(body,'label','画质'),'select');
 for(const [v,t] of [['','跟随订阅'],['auto','最高画质'],['2160','4K'],['1440','1440P'],['1080','1080P'],['720','720P']])el(q,'option',t).value=v;
 const g=input('优先字幕组');groupOrder(body,g,state.wall.flatMap(x=>x.groups||[]));
 btn(body,'应用偏好到所选番剧',e=>apply('preferences',e),'primary');
}
$('batch').onclick=batch;
function choice(parent,label,choices,value=''){
 const box=el(el(parent,'label',label),'select');
 for(const [v,t] of choices)el(box,'option',t).value=v;
 box.value=value;return box
}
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
  note('共 '+r.total+' 条 · 推荐按字幕组、画质和字幕偏好排序。指定版本会在下次转存时使用。',result);
  for(const item of r.items){
   const row=el(result,'div','','resource');
   el(row,'strong','第 '+item.ep+' 集');
   const col=el(row,'div');
   el(col,'b',item.group||item.kind||'未知字幕组');
   const info=el(col,'details');el(info,'summary','查看原名');note(item.title,info);
   if(item.reason)el(col,'small',item.reason,'warn');
   const meta=el(row,'div');
   el(meta,'span',[item.quality&&item.quality+'P',langs[item.subtitle],item.mb&&item.mb+' MiB'].filter(Boolean).join(' · ')||'规格未知');
   if(item.recommended)el(meta,'small','偏好推荐','ok');
   if(!item.reason||item.selected)btn(row,item.selected?'取消指定':'指定版本',async ev=>{
    const s=await invoke('pick',{id:x.id,key:item.key},ev.currentTarget);
    if(s){render(s);await draw(offset)}
   },item.selected?'primary':'')
  }
  if(offset)btn(result,'上一页',()=>draw(offset-150));
  if(offset+r.items.length<r.total)btn(result,'下一页',()=>draw(offset+150))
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
 note('留空继承全局设置。勾选自动升级后，更优版本可以再次转存。');
 const options=[];
 if(state.targets?.length>1||r.targets?.length){
  el(body,'h3','磁链网盘');note('留空时跟随「保存位置」的全部选择。');
  for(const id of state.targets||[])options.push([id,input(drive(id),r.targets?.includes(id),'checkbox')]);
 }
 btn(body,'保存规则' ,e=>update('rules',{id:c.id,targets:options.filter(([,v])=>v.checked).map(([id])=>id),include:include.value,exclude:exclude.value,groups:groups.value,subtitle:sub.value,quality:select.value},e),'primary')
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
 if(!x.poster||brokenImages.has(x.id)){note(x.poster_note||'暂时没有海报',host);if(state.metadata)btn(host,'重试海报',e=>update('posters',{id:x.id,broken:brokenImages.has(x.id)},e))}
 const title=input('匹配海报与总集数',x.name,'text',host);
 btn(host,'搜索片名',async e=>{
  matches.replaceChildren();
  const r=await invoke('lookup',{id:x.id,name:title.value},e.currentTarget);
  if(!r)return;
  if(!r.items.length)note('没有匹配结果，请修改片名后重新搜索。',matches);
  for(const item of r.items){
   const b=btn(matches,item.title+' '+item.year,ev=>update('match',{id:x.id,tmdb:item.tmdb},ev),'drive');
   if(item.poster){const img=el(b,'img');img.width=34;img.src=item.poster}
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
 const total=input('本季总集数',x.total||'','number',pref);total.placeholder='不知道可留空';total.max=999;total.min=1;
 const ended=input('标记为已完结',x.ended,'checkbox',pref);
 const auto=input('收齐后自动停追',x.auto!==false,'checkbox',pref);
 const stop=input('暂停本季追更',x.stop,'checkbox',pref);
 const owned=input('已拥有的集数（也可以在剧集管理里点选）',compact(x.owned||[]),'text',pref);
 owned.placeholder='例如 1-5,8';
 const mapping=el(pref,'details');el(mapping,'summary','修正 TMDB 季集');
 const target=input('TMDB 目标季',x.target_season||x.season,'number',mapping);
 const offset=input('集数偏移',String(x.offset||0),'number',mapping);
 note('例如原第 13 集对应第 1 集，填 -12。仅影响库存匹配及之后的 115 自动改名。',mapping);
 btn(pref,'保存偏好',e=>update('season',{id:x.id,target_season:target.value,offset:offset.value,subtitle:inherit.checked?'':subtitle.value,preferred:inherit.checked?'':preferred.value,quality:inherit.checked?'':quality.value,owned:owned.value,total:total.value,ended:ended.checked,auto:auto.checked,stop:stop.checked},e),'primary');
 const more=el(host,'details');el(more,'summary','修正海报、片名或合并重复番剧');moreSeason(x,more)
}
function editSeason(x){
 showPanel('番剧详情');panel.classList.add('wide','detail');
 const top=el(body,'div','','seasonTop'),art=el(top,'div','','seasonArt');
 el(art,'b',x.name);
 if(x.poster&&!brokenImages.has(x.id)){
  const img=el(art,'img');img.alt='';img.referrerPolicy='no-referrer';img.onerror=()=>img.remove();img.src=x.poster
 }
 const info=el(top,'div'),latest=Math.max(x.latest||0,x.aired||0),total=Math.min(999,Math.max(latest,x.total||0,...(x.owned||[])));
 el(info,'small','第 '+x.season+' 季 · '+(x.stopped?'已停追':x.ended?'已完结':'追更中')+' · '+(latest?'更新至第 '+latest+' 集':'等待更新'),'ok');
 el(info,'h2',x.name);
 const owned=x.confirmed||x.owned||[],available=x.available||[],inFlight=new Set([...(x.sent||[]),...(x.processing||[]),...(x.downloaded||[]),...(x.pending_check||[])].filter(i=>!owned.includes(i)));
 const stats=el(info,'div','','stats');
 for(const [v,t] of [[owned.length,'已拥有'],[inFlight.size,'处理中或待核实'],[available.length,'可补集']]){const a=el(stats,'div');el(a,'b',String(v));el(a,'span',t)}
 const progress=el(info,'progress');if(x.stockRequired&&!x.verified){progress.hidden=!owned.length;note('尚未核实 Emby 库存，自动补旧集已暂缓。',info)}progress.max=total||1;progress.value=owned.length;progress.setAttribute('aria-label','已拥有集数');
 const dest=state.stage?.enabled?state.stage.target?.path:'';
 const diskText=(apiResult?.targets||[]).filter(d=>selectedDisks(apiResult.targets).includes(d.id)).map(d=>drive(d.id)+' · '+(d.id==='115'&&dest?dest:locationText(d))).join(' / ');
 if(diskText)note('默认保存到 '+diskText,info);
 const tabs=el(body,'div','','seasonTabs'),host=el(body,'div','','seasonContent');
 const controls=[];
 for(const label of ['剧集管理','资源列表','追更偏好','操作记录'])controls.push(btn(tabs,label,()=>tab(controls.findIndex(b=>b.textContent===label))));
 function tab(n,ep){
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
  const selected=new Set(),buttons=new Map();
  function status(i){
   if(x.library?.includes(i))return ['ok','已入库'];
   if(x.organized?.includes(i))return ['purple','已整理，待核实'];
   if(owned.includes(i))return ['ok','已拥有'];
   if(x.ignored?.includes(i))return ['idle','已忽略'];
   if(x.issues?.[i])return ['fail',x.issues[i]];
   if(x.pending_check?.includes(i))return ['wait','待核对'];
   if(x.downloaded?.includes(i))return ['purple','待整理'];
   if(x.processing?.includes(i))return ['blue','处理中'];
   if(inFlight.has(i))return ['wait','已提交待核实'];
   if(available.includes(i))return ['ready','可补集'];
   if(i>latest&&!x.ended)return ['idle','待更新'];
   if(x.stockRequired&&!x.verified)return ['wait','库存待核实'];
   return ['idle','暂无合适资源']
  }
  const intro=el(host,'div','','episodeIntro');
  const missing=x.gaps.filter(i=>!available.includes(i));
  note(x.stale?'上次检查未完成，请先重新检查。':missing.length?'第 '+compact(missing)+' 集暂未找到合适资源。':total?'点选剧集可查看资源、补集或标记进度。':'暂时没有集数信息，可先检查订阅。',intro);
  const select=btn(intro,'全选',()=>{if(selected.size===buttons.size)selected.clear();else for(const i of buttons.keys())selected.add(i);paint()});select.hidden=!total;
  if(total){
   btn(intro,'反选',()=>{for(const i of buttons.keys())selected.has(i)?selected.delete(i):selected.add(i);paint()});
   for(const [label,nums] of [['只选可补集',available],['只选待核实',[...inFlight]],['只选已忽略',x.ignored||[]]]){
    if(nums.length)btn(intro,label,()=>{selected.clear();for(const i of nums)if(buttons.has(i))selected.add(i);paint()})
   }
  }
  const grid=el(host,'div','','episodeGrid'),bar=el(host,'div','','episodeBar');
  for(let i=1;i<=total;i++){
   const [tone,label]=status(i);
   const b=btn(grid,'',()=>{selected.has(i)?selected.delete(i):selected.add(i);paint()},tone);
   el(b,'b',String(i).padStart(2,'0'));el(b,'span',label);b.setAttribute('aria-label','第 '+i+' 集 '+label);
   buttons.set(i,b)
  }
  function paint(){
   select.textContent=selected.size===buttons.size?'清空选择':'全选';
   for(const [i,b] of buttons)b.setAttribute('aria-pressed',String(selected.has(i)));
   bar.replaceChildren();
   const nums=[...selected].sort((a,b)=>a-b),targets=nums.length?nums.filter(i=>available.includes(i)):available;
   const run=(e,send=false,eps=[])=>{
    if(scanning){$('panelError').textContent='其他订阅正在检查，请稍后再试。';return}
    if(send&&!state.connected){$('panelError').textContent='请先在设置中填写 OpenAPI 令牌。';return}
    panel.close();checkNow(feeds,e.currentTarget,x.id,send,eps)
   };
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
    btn(bar,x.stop?'恢复追更':'暂停追更',e=>update('batch',{ids:[x.id],op:x.stop?'resume':'pause'},e));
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
function schedulePosters(){clearTimeout(posterTimer);posterTimer=setTimeout(()=>{if(logs==='wall'&&!scanning&&!panel.open&&!dialog.open)fillPosters()},700)}
async function wallPage(page=0,mode=state.mode||'all',b){
 const id=++finding,query=$('find').value.trim();
 const s=await invoke('wall_page',{page,mode,query},b);
 if(id===finding&&logs==='wall'&&s)render(s);
}
$('find').oninput=()=>{
 clearTimeout(timer);
 if(!state)return;
 if(!logs){render(state);return}
 ++finding;timer=setTimeout(()=>wallPage(),240);
};
function filterBar(s){
 $('filters').hidden=logs===true;
 const wall=logs==='wall';
 $('find').placeholder=wall?'搜索番剧或字幕组':'搜索订阅、标题或字幕组';
 if(wall)$('find').value=s.query||'';
 const chips=$('chips');chips.replaceChildren();
 const tabs=wall?[['all','全部'],['live','追更中'],['gaps','可补集'],['paused','停追与完结'],['issues','需处理']]:[['all','全部'],['on','已启用'],['off','已暂停'],['bad','异常']];
 for(const [id,label] of tabs){
  const b=btn(chips,wall&&s.counts?label+' '+s.counts[id]:label,()=>{if(wall)wallPage(0,id);else{subMode=id;render(state)}});
  b.setAttribute('aria-pressed',String((wall?s.mode||'all':subMode)===id));
 }
 $('batch').hidden=!wall||!s.wall?.length;
 $('posters').hidden=!wall||!s.metadata||!s.wall?.some(x=>!x.poster||brokenImages.has(x.id));
}
async function fillPosters(force=false){
 if(scanning||filling||!state?.metadata)return;
 const missing=state.wall.filter(x=>(!x.poster||brokenImages.has(x.id)||(state.connected&&!x.tmdb&&Date.now()/1000-(x.attempt||0)>3600))&&(force||!retried.has(x.id)));
 if(!missing.length)return;
 filling=true;
 const b=$('posters');b.disabled=true;
 try{
  for(const [i,x] of missing.entries()){
   b.textContent='补图 '+(i+1)+' / '+missing.length;
   if(scanning)break;
   const before=state;retried.add(x.id);
   const s=await invoke('posters',{id:x.id,broken:brokenImages.has(x.id),page:state.page,mode:state.mode,query:state.query});
   if(!s||state!==before||logs==='wall'&&$('find').value!==(before.query||''))break;
   render(s);
  }
 }finally{filling=false;b.disabled=false;b.textContent='补全海报'}
}
$('posters').onclick=()=>fillPosters(true);
async function unknown(offset=0){
 const r=await invoke('unknown',{offset});if(!r)return;
 showPanel('未知种子 · '+r.count);
 note('这些磁链未识别出单集。关联只用于追更墙归类，不改变转存和进度。');
 for(const item of r.items){
  const box=el(body,'article');el(box,'strong',item.title);note(item.source+' · '+(item.date||'无发布日期'),box);
  const sel=el(box,'select');sel.setAttribute('aria-label','关联到番剧');el(sel,'option','选择已有番剧').value='';
  for(const [id,name,season] of r.shows)el(sel,'option',name+' · 第 '+season+' 季').value=id;
  btn(box,'关联',e=>{if(sel.value)update('unknown',{id:item.id,dest:sel.value},e)});
  btn(box,'隐藏此条',e=>update('unknown',{id:item.id,dest:'ignore'},e));
 }
 if(offset)btn(body,'上一页',()=>unknown(offset-25));
 if(offset+25<r.count)btn(body,'下一页',()=>unknown(offset+25));
}
function renderWall(list){
 list.className='wall';
 const shows=state.wall||[];
 const extra=state.unknownCount&&!state.query&&(!state.mode||state.mode==='all')&&(state.page||0)*24+24>=(state.wallCount||0);
 if(!shows.length&&!extra){
  if(state.query||state.mode&&state.mode!=='all'){el(list,'div','没有符合条件的番剧','empty');return}
  const box=el(list,'div','','empty');
  const any=state.cards.length>0,on=state.cards.some(c=>c.enabled),hasContent=state.cards.some(c=>c.checked&&!c.error);
  el(box,'h3',!any?'从一条订阅开始':!on?'订阅已暂停':hasContent?'还没有识别到剧集':'订阅已添加');
  el(box,'p',!any?'粘贴蜜柑个人 RSS 或其他订阅链接，先看更新，再决定是否自动转存。':!on?'恢复订阅后即可继续检查。':hasContent?'带季集信息的资源会显示在这里，普通资讯可在「我的订阅」中查看。':'点击立即检查，读取最新的剧集和标题。','muted');
  if(!any){
   const steps=el(box,'div','','steps');
   for(const [i,title,desc] of [['1','粘贴订阅链接','个人 RSS 或通用订阅'],['2','连接 TTD','转存时才需要令牌'],['3','查看追更墙','先检查，再决定是否补番']]){
    const step=el(steps,'div');el(step,'b',i);el(step,'strong',title);note(desc,step)
   }
   btn(box,'＋ 添加第一个订阅',open,'primary');
   btn(box,'一次填写 RSS 和令牌',openSettings)
  }
  else btn(box,'查看我的订阅',()=>$('subs').click());
  return
 }
 if(state.wallCount>24){
  const bar=el(list,'div','','tools pages');
  const turn=(page,b)=>wallPage(page,state.mode,b);
  btn(bar,'上一页',e=>turn(state.page-1,e.currentTarget)).disabled=state.page===0;
  el(bar,'span',(state.page+1)+' / '+Math.ceil(state.wallCount/24));
  btn(bar,'下一页',e=>turn(state.page+1,e.currentTarget)).disabled=(state.page+1)*24>=state.wallCount;
 }
 for(const x of shows){
  const card=el(list,'div','','showCard');const a=el(card,'button','','cover');a.onclick=()=>editSeason(x);a.title=x.name;
  const art=el(a,'div','','art');el(art,'b',x.name);
  if(x.poster){const img=el(art,'img');img.loading='lazy';img.alt='';img.referrerPolicy='no-referrer';img.onerror=()=>{img.remove();brokenImages.add(x.id);if(!retried.has(x.id))schedulePosters();el(a,'small','海报加载失败','warn');if(state.metadata&&logs==='wall')$('posters').hidden=false};img.onload=()=>brokenImages.delete(x.id);img.src=x.poster}
  el(art,'span',x.complete?'已收齐':x.stopped?'已停追':x.ended?'已播完':x.repair?'待补集':'追更中 · 第 '+x.season+' 季');
  el(a,'strong',x.name);el(a,'small',Math.max(x.latest,x.aired||0)?'更新至 '+Math.max(x.latest,x.aired||0)+(x.total?' / '+x.total:'')+' 集':'等待资源');
  const bar=el(a,'progress');bar.max=Math.max(1,x.latest,x.aired||0,x.ended?x.total||0:0);bar.value=(x.confirmed||[]).filter(ep=>ep<=bar.max).length;bar.setAttribute('aria-label','已核实拥有集数');
  const busy=(x.unconfirmed?.length||0)+(x.processing?.length||0)+(x.downloaded?.length||0);
  const issues=Object.keys(x.issues||{}).length+(x.pending_check?.length||0);
  const badge=issues?issues+' 集需处理':x.stale?'待重新检查':x.available.length?'可补 '+x.available.length+' 集':busy?busy+' 集待核实':x.complete?'已收齐':x.gaps.length?'待找资源':'';
  const row=el(a,'div','','cardMeta');
  const unknown=x.stockRequired&&!x.verified&&!x.owned?.length;
  if(unknown)bar.hidden=true;
  el(row,'span',unknown?'库存待核实':'已拥有 '+bar.value+'/'+bar.max);
  if(x.next_air?.length)el(a,'small','预计 '+x.next_air[0]+' 播出第 '+x.next_air[1]+' 集');
  el(row,'span',badge,issues?'warn':'ok');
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
 for(const [title,ticket] of r.holds){
  el(body,'p',title);note('结果不明，请先核对网盘。编号 '+ticket);
  btn(body,'核对 TTD 转存历史',async ev=>{const result=await invoke('history_check',{ticket},ev.currentTarget);if(result)note(result.text)});
  btn(body,'确认网盘未收到，重新入队',async ev=>{
   const b=ev.currentTarget;
   if(await invoke('retry_job',{ticket,confirmed:true},b)){b.disabled=true;b.textContent='已重新入队'}
  })
 }
 for(const [title,why] of r.details){const row=el(body,'div','','probe');el(row,'p',title);el(row,'small',why)}
}
function activity(text,busy=false){
 $('activity').textContent=text;$('activity').classList.toggle('busy',busy);
}
let interrupted='', savedPlan, signaling=false;
function controls(c={}){
 const mode=scanning&&interrupted?interrupted:c.mode;
 const paused=mode==='paused', active=mode==='running'||(scanning&&!interrupted);
 $('controls').hidden=!(active||paused);
 $('hold').textContent=paused?'继续':'暂停';
 $('hold').disabled=signaling||(paused&&scanning);
 $('runTools').hidden=active||paused||signaling;
 if(c.plan)savedPlan=c.plan;
 if(!scanning&&paused)activity('已暂停，继续时会重新核对已提交任务');
 if(!scanning&&active)activity('上轮任务未结束，可暂停后继续或直接停止',true);
}
async function interrupt(op){
 interrupted=op==='pause'?'paused':'stopped';
 activity('正在等待当前请求结束…');
 signaling=true;const wanted=interrupted;
 controls({mode:wanted});
 let c;
 for(let n=0;n<34&&interrupted===wanted;n++){
  try{c=await TTD.call('control',{op});break}
  catch(err){
   if(err.code!=='PLUGIN_BUSY')break;
   await new Promise(resolve=>setTimeout(resolve,500))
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
 if(!await invoke('control',{op:'resume'}))return;
 interrupted='';state.control={mode:'idle'};controls(state.control);
 if(!plan){activity('已恢复自动检查');return}
 const cards=state.cards.filter(c=>plan.ids.includes(c.id));
 if(!cards.length){activity('原订阅已停用，请重新选择');return}
 await checkNow(cards,$('hold'),plan.season||undefined,plan.send,plan.episodes||[]);
};
async function syncMikan(id,b){
 const s=await invoke('account_sync',{id},b);
 if(!s)return;
 render(s);panel.close();
 const card=s.cards.find(c=>c.id===id);
 if(card)await checkNow([card],$('connectMikan'));
}
$('connectMikan').onclick=()=>{
 showPanel('同步蜜柑订阅');
 const a=state.binding||{};
 if(a.id){
  note('已找到 '+a.count+' 部 · 已读取 '+a.scanned+'/'+a.total+' 个季度。后台会继续核对历史季度。');
  if(a.error)el(body,'p',a.error,'warn');
  btn(body,'立即同步',e=>syncMikan(a.id,e.currentTarget),'primary');
  btn(body,'断开连接',async e=>{
   const s=await invoke('account_off',{},e.currentTarget);
   if(s){panel.close();render(s)}
  });
  if(!a.error)return;
 }
 note('只用 RSS 也能追新。想自动找回旧番，可连接蜜柑账号。请在可信的 TTD 连接下操作。密码仅用于本次登录，插件加密保存会话。');
 if(!state.connected){note('请先在设置中填写 TTD OpenAPI 令牌。');return}
 const user=input('蜜柑账号'),password=input('密码','','password');
 btn(body,'连接并同步',async e=>{
  const b=e.currentTarget;b.disabled=true;
  const id=a.id||'';
  try{
   const result=await invoke('account_prepare',{id});
   if(!result?.nonce)return;
   const nonce=result.nonce;
   if(!await invoke('account_login',{id,nonce,user:user.value,password:password.value}))return;
   password.value='';
   const verified=await invoke('account_verify',{id,nonce});
   if(verified?.fid)await syncMikan(verified.fid,b);
  }finally{password.value='';b.disabled=false}
 },'primary')
};
$('stockCheck').onclick=async()=>{
 showPanel('核对 Emby 媒体库');
 note('读取 TTD 已同步的影视库存，不需要在这里填写 Emby 密钥。');
 if(!state.connected){note('请先在设置中连接 TTD。');return}
 const result=await invoke('libraries');
 if(!result)return;
 if(!result.servers.length){note('请先在 TTD 影视库存中添加 Emby 并完成一次同步。');return}
 const list=el(body,'select');list.setAttribute('aria-label','目标 Emby 服务器');
 if(result.servers.length>1)el(list,'option','请选择服务器').value='';
 for(const row of result.servers)el(list,'option',row.name).value=row.id;
 if(result.selected)list.value=result.selected;
 const msg=el(body,'p',state.stock||'','muted');
 btn(body,'重新核对',async e=>{
  if(!list.value){msg.textContent='请选择一个服务器';return}
  const s=await invoke('verify_stock',{server:list.value},e.currentTarget);
  if(s){render(s);msg.textContent=s.stock}
 },'primary')
};
$('calendar').onclick=async()=>{
 showPanel('追番日历');
 note('按预计播出日期排列，字幕组发布时间可能不同。');
 const r=await invoke('calendar');
 if(!r?.items?.length){note('暂无已匹配的后续播出日期。');return}
 for(const [date,title,episode] of r.items)el(body,'p',date+'　'+title+' · 第 '+episode+' 集')
};
$('scheduleToggle').onclick=async e=>{
 const c=await invoke('control',{op:state.control?.auto===false?'on':'off'},e.currentTarget);
 if(c){state.control=c;render(state);activity(c.auto?'自动检查已恢复':'已暂停定时检查及后台移交，仍可手动检查')}
};

async function scan(c,b){
 activity('正在读取 '+c.name+'…',true);
 let s=await invoke('scan',{id:c.id},b);
 if(!s){activity('订阅检查失败，请稍后重试');return}
 feedResults.delete(c.id);render(s);
 let pending=s.cards.find(v=>v.id===c.id)?.pending||0,total=pending;
 while(pending>0&&!interrupted){
  activity('正在核对蜜柑栏目 · 还剩 '+pending+' 项',true);
  const r=await invoke('discover',{id:c.id,brief:true});
  if(!r){activity('历史检查中断，已保留进度');return}
  pending=r.pending;total=Math.max(total,pending);
  if(!pending||(total-pending)%5===0){s=await invoke('status');if(!s){activity('未能刷新历史，已保留进度');return}render(s)}
 }
 if(!scanning){activity('已添加订阅，首次预览完成');await fillPosters()}
 return s
}
async function checkNow(cards,b,season,send=false,episodes=[]){
 if(scanning||!state)return;
 const reasons=new Set();
 interrupted='';
 const selected=(b===$('all')||b===$('sendNow'))?state.cards.filter(c=>c.enabled):cards;
 savedPlan={ids:selected.map(c=>c.id),season,send,episodes};
 scanning=true;b.disabled=true;$('all').disabled=$('sendNow').disabled=true;clearTimeout(posterTimer);
 let failed=0,used=0,queued=0,miss=0,stopped=false;
 try{
  const started=await invoke('control',{op:'start',...savedPlan});
  if(!started){interrupted='blocked';return}
  controls({mode:'running'});
  const latest=await invoke('status');
  if(interrupted)return;
  if(!latest){activity('读取设置失败，请重试');return}
  render(latest);
  cards=latest.cards.filter(c=>c.enabled&&(b===$('all')||b===$('sendNow')||cards.some(v=>v.id===c.id)));
  if(Object.keys(latest.tasks?.counts||{}).length){
   activity('正在核对 115 文件与 TTD 整理结果…',true);
   const checked=await invoke('task_check',{advance:false});
   if(checked)render(checked);else reasons.add('网盘待核对')
  }
  if(interrupted)return;
  if(!cards.length){activity('没有启用的订阅');return}
  if(send&&!latest.connected){activity('请先在设置中填写 OpenAPI 令牌');return}
  for(const c of cards){
   if(interrupted)return;
   const s=await scan(c,null);
   if(interrupted)return;
   if(!s){failed++;reasons.add($('error').textContent||'订阅读取失败');continue}
   miss+=s.cards.find(v=>v.id===c.id)?.failedHistory||0;
   if(send&&!stopped){
    while(true){
     if(interrupted)return;
     activity('正在检查并转存 '+c.name+' · 已受理 '+used+' 个任务',true);
     const r=await invoke('submit_scan',{id:c.id,confirmed:true,season,episodes});
     if(interrupted)return;
     if(!r){failed++;stopped=true;break}
     if(r.reason&&!r.accepted)reasons.add(r.reason);
     used+=r.accepted;
     if(!r.accepted||!r.queued){queued+=r.queued||0;break}
    }
    if(stopped)break
   }
  }
  const reason=$('error').textContent;
  if(send||failed)render(await invoke('status'));
  const msg=(failed?'部分检查未完成':'检查完成')+(send?' · 已确认受理 '+used+' 个任务':' · 仅检查资源')+
    (reasons.size?' · '+[...reasons].slice(0,2).join('，'):'')+
    (queued?' · 排队 '+queued:'')+(miss?' · '+miss+' 个栏目历史待核实':'')+
    (stopped?' · 提交中断，请先核对运行记录':'')+(reason?' · '+reason:'');
  activity(msg);TTD.notify(msg,failed||miss?'warning':'success');
 }finally{
  if(!interrupted){
   const final=await invoke('control',{op:'finish'});
   if(final?.mode)state.control=final;
  }
  scanning=false;
  controls(state.control);
  if(interrupted==='paused')activity('已暂停，继续时将跳过已提交的任务');
  if(interrupted==='stopped')activity('已停止本轮，已提交的下载将继续');
  $('bulkFeed').disabled=false;b.disabled=false;$('sendNow').disabled=$('all').disabled=!state.cards.some(c=>c.enabled);
  if(logs==='wall')schedulePosters()
 }
}
$('sendNow').onclick=()=>checkNow([], $('sendNow'),undefined,true);
$('all').onclick=()=>checkNow(state.cards.filter(c=>c.enabled),$('all'));
$('wall').onclick=()=>{logs='wall';render(state)};


function render(s){
 if(!s)return;state=s;filterBar(s);
 controls(s.control);
 $('scheduleToggle').textContent=s.control?.auto===false?'恢复自动检查':'暂停自动检查';
 $('connectMikan').textContent=s.binding?.id?'蜜柑 · '+s.binding.count+' 部':'同步蜜柑';
 $('stockNote').textContent=[s.control?.auto===false?'自动检查已暂停':'',s.binding?.error,s.stock].filter(Boolean).join(' · ');
 $('checks').hidden=true;
 const list=$('list');list.replaceChildren();list.className=logs?'':'cards';
 $('subs').setAttribute('aria-pressed',String(!logs));$('logs').setAttribute('aria-pressed',String(logs===true));$('wall').setAttribute('aria-pressed',String(logs==='wall'));$('all').disabled=!s.cards.some(c=>c.enabled);
 const enabled=s.cards.filter(c=>c.enabled);
 $('all').disabled=scanning||!enabled.length;
 $('sendNow').disabled=$('all').disabled;
 $('sendNow').hidden=$('all').hidden=!enabled.length||logs===false;
 const interval=s.interval||6,next=((Math.floor((Date.now()/3600000+8)/interval)+1)*interval)%24;
 $('summary').textContent=(s.totalShows||0)+' 部番剧 · '+enabled.length+' 个订阅源 · 每 '+interval+' 小时检查'+(enabled.length&&s.control?.auto!==false?' · 下次 '+String(next).padStart(2,'0')+':00（北京时间）':'');
 $('help').hidden=false;

 $('help').textContent=$('manual').open?'收起设置步骤':'查看设置步骤';
 signals();
 if(logs==='wall'){renderWall(list);if(!filling)schedulePosters();return}
 if(logs){
  if(!s.history.length)el(list,'div','还没有检查记录。可在设置中运行一次，或等下轮自动检查。','empty');
  for(const [i,r] of s.history.entries()){
   const a=el(list,'article');el(a,'small',r.time+' · 北京时间');
   const text=r.text.replace('只读预览 · 扫描','只检查资源 · 读取').replace(' · 未提交','').replace('已受理 ','已提交 ').replace('队列 ','排队 ');
   el(a,'h3',text);
   if(r.count)btn(a,'查看明细',e=>logDetail(i,e));
   for(const err of r.errors)el(a,'p',err,'warn');
   if(r.sent.length){
    const d=el(a,'details');el(d,'summary','查看本轮内容');
    for(const [title,kind,target] of r.sent)el(d,'p',target?title+' · '+kind+' → '+drive(target):title)
   }
  }
 }else if(!s.cards.length){
  const a=el(list,'div','','empty');el(a,'h3','订阅列表还是空的');el(a,'p','资讯可以看最新标题，磁链、ED2K 和支持的网盘分享可以自动转存。','muted');btn(a,'＋ 添加第一个订阅',open,'primary')
 }else for(const c of s.cards){
  if(subMode==='on'&&!c.enabled||subMode==='off'&&c.enabled||subMode==='bad'&&!c.error)continue;
  if(![c.name,...c.recent,c.rule?.groups].join(' ').toLowerCase().includes($('find').value.trim().toLowerCase()))continue;
  const a=el(list,'article');el(a,'span',!c.enabled?'暂停中':c.error?'检查失败':!c.checked?'等待首次检查':c.new?'新增 '+c.new+' 条':'已检查','badge');
  el(a,'h3',c.name);if(c.shows)el(a,'strong',c.shows+' 部番剧');el(a,'small',c.checked?c.checked+' · '+c.count+' 条近期更新':'下轮自动检查，或在设置中立即运行');
  const tags=el(a,'div','','tags');
  el(tags,'span',c.rule?.groups||'不限字幕组');el(tags,'span',!c.rule?.quality?'跟随全局':c.rule.quality==='auto'?'最高画质':c.rule.quality+'P');
  if(c.rule?.targets?.length)el(tags,'span',c.rule.targets.map(drive).join(' / '));
  if(c.error)el(a,'p',c.error,'warn');
  if(c.recent.length){
   el(a,'p',c.recent[0]);if(c.recent.length>1){const d=el(a,'details');el(d,'summary','查看更多标题');for(const t of c.recent.slice(1))el(d,'p',t,'muted')}
  }
  if(c.enabled){const actions=el(a,'div','','tools');btn(actions,'立即检查并转存',e=>checkNow([c],e.currentTarget,undefined,true),'sendOnce');btn(actions,'立即检查',e=>checkNow([c],e.currentTarget));btn(actions,'筛选与偏好',()=>editRules(c))}
  const f=el(a,'footer');el(f,'small',c.manual?'在设置中管理':'独立订阅');
  if(c.manual)btn(f,'管理',openSettings);
  else{
   btn(f,c.enabled?'暂停':'恢复',async e=>render(await invoke('toggle',{id:c.id,enabled:!c.enabled},e.currentTarget)));
   const del=btn(f,'移除',()=>{del.hidden=true;const cancel=btn(f,'取消',()=>{del.hidden=false;cancel.remove();ok.remove()});const ok=btn(f,'确认移除',async e=>render(await invoke('remove',{id:c.id},e.currentTarget)))});
  }
 }
 if(!logs&&!list.children.length)el(list,'div','没有符合条件的订阅','empty');
}
$('close').onclick=()=>dialog.close();$('plus').onclick=open;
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
$('help').onclick=()=>{$('manual').open=!$('manual').open};
$('manual').ontoggle=()=>{$('help').textContent=$('manual').open?'收起设置步骤':'查看设置步骤'};
$('subs').onclick=()=>{logs=false;$('find').value='';render(state)};$('logs').onclick=()=>{logs=true;render(state)};
$('refresh').onclick=async()=>{
 if(scanning)return;
 $('retryLoad').hidden=true;$('list').setAttribute('aria-busy','true');
 activity(state?'正在刷新，保留上次结果…':'正在加载追更墙…',true);
 const slow=setTimeout(()=>activity('仍在读取订阅和运行记录，请稍候…',true),3500);
 const s=await invoke('status',{},$('refresh'));
 clearTimeout(slow);$('list').setAttribute('aria-busy','false');
 if(!s){
  if(!state){$('list').replaceChildren();$('summary').textContent='未能读取订阅'}
  activity(state?'刷新失败，已保留上次结果':'加载失败，请重试');$('retryLoad').hidden=false;return
 }
 activity('');feedResults.clear();render(s);await verifyAPI()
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
  if(x.personal)el(a,'p','无需登录。按设置定期发现新番，已核实栏目持续追新。退订时请在追更墙停追。','muted');
  if(x.globalFeed)el(a,'p','这是蜜柑全站更新。自动转存前请在筛选设置中填写片名。','warn');
  if(state?.active)el(a,'p',state.autoFill?'已开启自动补番，添加后可能下载旧资源。':'自动转存已开启，后续新资源将按设置处理。','warn');
  b.textContent='确认添加';
 }else{
  const key=draft.key;
  const s=await invoke('add',{url,key:draft.key,name:draft.name},b);
  if(s){
   dialog.close();logs='wall';render(s);
   const card=s.cards.find(c=>c.id===key);if(card)await scan(card);
  }
 }
};
$('retryLoad').onclick=()=>$('refresh').click();
$('refresh').click()
})();

