const storageKey='bazaar.tenwin.meta-album.v1';
const backupFormat='bazaar-tenwin-meta';
const defaultGroups=()=>book.metas.map(g=>({id:g.id,name:g.name,runs:g.runs.slice()}));
let memoryOnly=false, dialogState=null, draggedRun=null;
function validateLayout(value, matchCurrent=true) {
  if(value?.format!==backupFormat || ![1,2].includes(value.version) || !Array.isArray(value.groups)) throw Error('文件格式不符');
  const ids=new Set(), runIds=new Set();
  for(const g of value.groups) {
    if(!g || typeof g.id!=='string' || !/^[a-z][a-z0-9-]{0,80}$/.test(g.id) || ids.has(g.id) ||
       typeof g.name!=='string' || !g.name.trim() || g.name.length>64 || !Array.isArray(g.runs)) throw Error('Meta 分组无效');
    ids.add(g.id);
    for(const id of g.runs) {
      if(typeof id!=='string' || (matchCurrent&&!runsById.has(id)) || runIds.has(id)) throw Error('备份中的对局与当前图册不符');
      runIds.add(id);
    }
  }
  if(!ids.has('inbox') || (matchCurrent&&runIds.size!==book.runs.length)) throw Error('备份缺少分组或对局');
  return value.groups.map(g=>({id:g.id,name:g.name.trim(),runs:g.runs.slice()}));
}
const envelope=g=>({format:backupFormat,version:2,cutoff:book.cutoff,groups:g});
function readSaved(forEdit=false) {
  const text=localStorage.getItem(storageKey);
  if(!text) return null;
  const value=JSON.parse(text);
  if(forEdit && Date.parse(value.cutoff)>Date.parse(book.cutoff)) {
    announce('图册已更新，刷新后可继续整理');
    return false;
  }
  const saved=validateLayout(value,false), kept=new Set();
  const module=value.version===1?coreByKey.get('module'):null;
  for(const group of saved) {
    group.runs=group.runs.filter(id=>{
      const run=runsById.get(id);
      return run && !(module && group.id==='inbox' && run.cores.includes(module.card));
    });
    for(const id of group.runs) kept.add(id);
  }
  for(const seed of book.metas) {
    const incoming=seed.runs.filter(id=>!kept.has(id));
    if(!incoming.length) continue;
    let target=saved.find(g=>g.id===seed.id);
    if(!target) {
      target={id:seed.id,name:seed.name,runs:[]};
      saved.splice(saved.findIndex(g=>g.id==='inbox'),0,target);
    }
    target.runs.unshift(...incoming);
  }
  return saved;
}
function startLayout() {
  try {return readSaved()||defaultGroups();}
  catch {announce('本地编排无法读取，可从备份导入');return defaultGroups();}
}
function changeLayout(edit) {
  let next=structuredClone(groups);
  if(!memoryOnly) {
    try {
      const saved=readSaved(true);
      if(saved===false) return false;
      next=saved||next;
    } catch {}
  }
  if(edit(next)===false) return false;
  next=validateLayout(envelope(next));
  try { localStorage.setItem(storageKey,JSON.stringify(envelope(next))); memoryOnly=false; }
  catch {memoryOnly=true;announce('浏览器未能保存，请导出我的编排');}
  groups=next;
  render();
  return true;
}
function moveRun(id,destination,adjacent=null,after=false) {
  return changeLayout(list=>{
    const from=list.find(g=>g.runs.includes(id)), to=list.find(g=>g.id===destination);
    if(!from || !to || adjacent===id) return false;
    from.runs.splice(from.runs.indexOf(id),1);
    const at=to.runs.indexOf(adjacent);
    to.runs.splice(at===-1?to.runs.length:at+Number(after),0,id);
  });
}
function moveOneStep(values,index,delta) {
  const next=index+delta;
  if(index<0 || next<0 || next>=values.length) return false;
  [values[index],values[next]]=[values[next],values[index]];
  return true;
}
function stepButtons(kind,index,length) {
  return '<button type="button" class="button" data-step="'+kind+':-1" '+(index<=0?'disabled':'')+'>'+icon('up')+'上移</button>'+
    '<button type="button" class="button" data-step="'+kind+':1" '+(index>=length-1?'disabled':'')+'>'+icon('down')+'下移</button>';
}
function editGroup(id=null) {
  const group=groups.find(g=>g.id===id);
  if(id&&!group) return;
  dialogState={kind:'group',id};
  const order=group?'<div class="dialog-actions">'+stepButtons('group',groups.indexOf(group),groups.length)+'</div>':'';
  const remove=group&&id!=='inbox'?'<button class="button danger" type="button" data-delete>删除 Meta</button>':'';
  setDialog(group?'编辑 Meta':'新建 Meta','<form id="group-form"><label>Meta 名称<input id="group-name" maxlength="64" required autocomplete="off" value="'+esc(group?.name||'')+'"></label>'+
    '<p class="dialog-error" id="group-error" hidden></p>'+order+'<div class="dialog-actions"><button class="button primary" type="submit">'+(group?'保存名称':'创建')+'</button>'+remove+'</div></form>');
  $('group-name').focus();$('group-name').select();
}
function nameGroup() {
  const name=$('group-name').value.trim();
  if(!name) { $('group-name').focus();return; }
  const id=dialogState.id;
  const fresh=id||('m-'+crypto.randomUUID());
  const ok=changeLayout(list=>{
    if(list.some(g=>g.id!==id&&g.name===name)) {
      $('group-error').textContent='已有同名 Meta';$('group-error').hidden=false;return false;
    }
    if(id) {
      const found=list.find(g=>g.id===id);
      if(!found) return false;
      found.name=name;
    } else list.unshift({id:fresh,name,runs:[]});
    state.editing=true;
  });
  if(ok) {$('dialog').close();jumpTo(fresh);}
}
function removeGroup(id) {
  const g=groups.find(g=>g.id===id), inbox=groups.find(g=>g.id==='inbox');
  if(!g || id==='inbox') return;
  setDialog('删除「'+g.name+'」','<p class="dialog-note">'+g.runs.length+' 局阵容将移至「'+esc(inbox.name)+'」。</p><div class="dialog-actions"><button class="button" data-cancel>取消</button><button class="button danger" data-delete-confirm>删除 Meta</button></div>');
  dialogState={kind:'delete',id};
}
function showMove(id) {
  const r=runsById.get(id), group=groups.find(g=>g.runs.includes(id));
  dialogState={kind:'move',id};
  setDialog(stamp(r)+' · 移动阵容','<form id="move-form"><label>目标 Meta<select id="destination">'+groups.map(g=>'<option value="'+g.id+'" '+(g===group?'selected':'')+'>'+esc(g.name)+'</option>').join('')+'</select></label>'+
    '<div class="dialog-actions">'+stepButtons('run',group.runs.indexOf(id),group.runs.length)+'</div><div class="dialog-actions"><button class="button primary" type="submit">移到这里</button></div></form>');
}
function nudge(kind,delta) {
  const id=dialogState.id;
  if(kind==='group') {
    const draft=$('group-name').value;
    changeLayout(list=>moveOneStep(list,list.findIndex(g=>g.id===id),delta));
    editGroup(id);$('group-name').value=draft;
  } else {
    changeLayout(list=>{const g=list.find(g=>g.runs.includes(id));return g&&moveOneStep(g.runs,g.runs.indexOf(id),delta);});showMove(id);
  }
}
function download(blob,name) {
  const url=URL.createObjectURL(blob), link=document.createElement('a');
  link.href=url;link.download=name;document.body.append(link);link.click();link.remove();
  setTimeout(()=>URL.revokeObjectURL(url),30000);
}
function exportBackup() {
  download(new Blob([JSON.stringify(envelope(groups),null,2)],{type:'application/json'}),'十胜阵容-Meta编排.json');
}
async function chooseBackup(file) {
  if(!file) return;
  try {
    const candidate=validateLayout(JSON.parse(await file.text()));
    dialogState={kind:'import',candidate};
    setDialog('导入我的编排','<p class="dialog-note">用备份中的 '+candidate.length+' 个分组和 '+book.runs.length+' 局阵容替换当前编排。</p>'+
      '<div class="dialog-actions"><button class="button" data-cancel>取消</button><button class="button primary" data-import-confirm>导入</button></div>');
  } catch(e) {announce('无法导入：'+(e instanceof SyntaxError?'文件不是有效的 JSON':e.message));}
}
window.addEventListener('storage',event=>{
  if(event.key!==storageKey) return;
  try { groups=readSaved()||defaultGroups();render();if($('dialog').open) $('dialog').close(); }
  catch {announce('其他窗口保存的编排无法读取');}
});
document.addEventListener('dragstart',event=>{
  const tile=event.target.closest('.run');
  if(!state.editing||!tile||!event.dataTransfer)return;
  draggedRun=tile.dataset.run;event.dataTransfer.effectAllowed='move';
  event.dataTransfer.setData('text/plain',draggedRun);tile.classList.add('dragging');
});
function dropTarget(event) {
  if(!state.editing||!draggedRun) return null;
  return event.target.closest('[data-side-drop],.run,[data-drop]');
}
document.addEventListener('dragover',event=>{
  const target=dropTarget(event);
  if(!target)return;
  event.preventDefault();event.dataTransfer.dropEffect='move';
  document.querySelectorAll('.drop-target').forEach(el=>{if(el!==target)el.classList.remove('drop-target');});
  target.classList.add('drop-target');
});
function clearDrag() {
  draggedRun=null;document.querySelectorAll('.drop-target,.dragging').forEach(el=>el.classList.remove('drop-target','dragging'));
}
document.addEventListener('drop',event=>{
  const target=dropTarget(event);if(!target)return;
  event.preventDefault();
  const section=target.closest('[data-drop]');
  const dest=target.dataset.sideDrop||section?.dataset.drop;
  const box=target.getBoundingClientRect();
  if(dest) moveRun(draggedRun,dest,target.dataset.run||null,event.clientX>box.left+box.width/2);
  clearDrag();
});
document.addEventListener('dragend',clearDrag);
