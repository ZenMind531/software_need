const $ = id => document.getElementById(id);
const biz = '/api/v1/business/';
const local = location.pathname === '/' ? '/local/' : biz+'local/';
let batch, images, plan, live, busy = false;
const statusName = {pending:'待生成',needs_info:'待补充',draft:'待校验',valid:'通过',
  invalid:'未通过',submitted:'已填报',failed:'失败'};
function notify(message, bad=false) {
  $('notice').textContent = message;
  $('notice').className = bad ? 'warn' : 'good';
}
async function call(path, data) {
  const res = await fetch(path, data === undefined ? {} : data instanceof FormData ?
    {method:'POST',body:data} : {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});
  const obj = await res.json();
  if (!res.ok) throw Error(obj.message || '操作失败');
  return obj;
}
function action(id, fn) {
  $(id).onclick = async () => {
    if (busy) return;
    busy = true;
    notify('处理中，请稍候…');
    const fields = [...document.querySelectorAll('input,textarea,select,button')].filter(x=>!x.disabled);
    fields.forEach(x=>x.disabled=true);
    try {notify(await fn() || '完成');}
    catch (e) {notify(e.message,true);}
    finally {fields.forEach(x=>x.disabled=false);busy=false;}
  };
}
document.querySelectorAll('nav button').forEach(b=>b.onclick=()=>{
  document.querySelectorAll('section').forEach(s=>s.hidden=s.id!==b.dataset.tab);
  document.querySelectorAll('nav button').forEach(x=>x.classList.toggle('on',x===b));
  notify('');
});
function task() {
  const id = $('task').value.trim();
  if (!id) throw Error('请填写任务编号');
  return id;
}
function cell(tr,value) {const td=tr.insertCell();td.textContent=value;return td;}
function draw(data) {
  batch=data;
  $('rows').replaceChildren();
  $('auth').checked=false;
  for(const r of batch.rows) {
    const tr=$('rows').insertRow();
    cell(tr,r.row);cell(tr,r.original);
    const box=document.createElement('textarea');
    box.rows=3;box.value=r.copy_text||'';box.readOnly=r.status==='submitted';
    cell(tr,'').append(box);
    const count=cell(tr,r.count??'—');
    const state=cell(tr,[statusName[r.status],r.reason,r.receipt_id].filter(Boolean).join(' · '));
    state.className=['submitted','valid'].includes(r.status)?'good':'warn';
    box.oninput=()=>{
      r.copy_text=box.value;r.status='draft';delete r.reason;
      count.textContent=r.count=Array.from(box.value).length;
      state.textContent='待校验';state.className='warn';$('auth').checked=false;summary();
    };
  }
  summary();
}
function summary(){
  const counts={};
  for(const r of batch.rows) counts[r.status]=(counts[r.status]||0)+1;
  $('summary').textContent=batch.rows.length+' 行　'+Object.entries(counts).map(([k,n])=>statusName[k]+' '+n).join('　');
}
async function upload(file) {
  if (!file) throw Error('请选择文件');
  const form=new FormData();
  form.append('file',file,file.name);form.append('source',$('source').value);
  form.append('authorized',$('permit').checked);
  return (await call(local+'upload',form)).file_id;
}
action('sample',async()=>draw(await call(local+'sample',{})));
action('load',async()=>draw(await call(biz+'excel',{batch_id:crypto.randomUUID(),file_id:await upload($('sheet').files[0])})));
function current(){
  if (!batch) throw Error('请先载入 Excel');
  if (batch.task_id && batch.task_id!==task()) throw Error('任务已切换，请重新读取样表');
  return {...batch,task_id:task()};
}
for(const [id,route] of [['generate','copy'],['validate','validate']])
  action(id,async()=>draw(await call(biz+route,current())));
for(const id of ['send','retry']) action(id,async()=>{
  const data=current();
  if(!$('auth').checked) throw Error('请先核实并授权');
  if(!data.rows.some(r=>r.status===(id==='send'?'valid':'failed'))) throw Error('没有可操作行，请先校验或检查失败原因');
  draw(await call(local+'submit',{batch:data,authorized:true,retry:id==='retry'}));
  return live?'请核对团队回执':'本地模拟完成，未发送至团队';
});
action('save',()=>{
  const link=document.createElement('a');
  link.href=URL.createObjectURL(new Blob([JSON.stringify(current(),null,2)],{type:'application/json'}));
  link.download='CopyBatch.json';link.click();setTimeout(()=>URL.revokeObjectURL(link.href),1000);
});
function clearPlan(){
  plan=null;$('confirm').checked=false;$('mapping').replaceChildren();
  $('warnings').textContent='';$('downloads').replaceChildren();
}
for(const id of ['folder','source','permit','meaning','task']) $(id).onchange=()=>{
  clearPlan();if(id!=='meaning') images=null;
};
action('demo',async()=>{
  clearPlan();$('folder').value='';images=await call(local+'demo',{});
  return '已载入 12 张标签卡，点击预览查看七类选图';
});
action('preview',async()=>{
  clearPlan();
  if (!images) {
    const files=[...$('folder').files].filter(f=>/\.(jpe?g|webp|png)$/i.test(f.name));
    if (!files.length) throw Error('请选择图片目录或载入模拟标签卡');
    if (!$('permit').checked || !$('source').value.trim()) throw Error('请登记来源并确认授权');
    const collected=[];
    for (const file of files) collected.push({relative_path:file.webkitRelativePath,file_id:await upload(file)});
    images={batch_id:crypto.randomUUID(),images:collected};
  }
  const body={...images,task_id:task()};
  if($('meaning').value) body.clarification=$('meaning').value;
  plan=await call(biz+'images/preview',body);
  for(const m of plan.mapping){
    const tr=$('mapping').insertRow();
    cell(tr,m.category);cell(tr,images.images.find(x=>x.file_id===m.file_id).relative_path);cell(tr,m.target);
  }
  $('warnings').textContent='缺图：'+(plan.missing.join('、')||'无')+'\n'+plan.conflicts.join('\n');
  return '已预览 '+plan.mapping.length+' 项，尚未生成副本';
});
action('rename',async()=>{
  if(!plan || !$('confirm').checked) throw Error('请先预览并核对映射');
  const out=await call(biz+'images/rename',{preview_id:plan.preview_id,confirmed:true});
  const names=plan.mapping.filter(m=>!out.skipped.includes(m.target));
  out.created_ids.forEach((id,i)=>{
    const a=document.createElement('a');a.textContent=names[i].target;
    a.href=local+'files/'+encodeURIComponent(id);a.download=a.textContent;$('downloads').append(a);
  });
  return '新增 '+out.created_ids.length+' 张，跳过 '+out.skipped.length+' 张。点击文件名下载副本。';
});
action('run',async()=>{
  if(!$('report').checked) throw Error('请确认登记结果');
  const r=await call(local+'regression',{task_id:task(),version:$('version').value,test_id:$('case').value,confirmed:true});
  $('result').textContent='预期：'+r.expected+'\n'+r.results.map(x=>x.test_id+' · r'+x.revision+'　'+x.actual+'　'+x.verdict).join('\n');
  $('report').checked=false;
});
call(local+'config').then(c=>{
  live=c.live;
  $('demo').hidden=live && !c.mock;
  $('mode').textContent=c.mock?'B 平台 · 模拟模型':live?'团队联调':'本地模拟 · MOCK';
  $('hint').textContent=c.mock?'文案来自样例库，图片按标签或文件名选取。填报会写入 B 的测试库。':
    live?'使用 B 的文件、模型和填报服务，向 D 登记结果':'文案用样例库，图片用标签或文件名，回执仅保存在本机。';
  if(live) $('task').value='';
  if(c.mounted){
    $('task').value=new URLSearchParams(location.search).get('task')||'';
    $('task').readOnly=true;
    $('task').style.width='min(360px, 100%)';
  }
}).catch(e=>notify(e.message,true));
