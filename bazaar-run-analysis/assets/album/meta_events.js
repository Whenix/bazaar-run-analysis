const previewTargets='[data-item],[data-skill],[data-core-item],.core-tab,[data-unpin],.index-link img';
function previewTarget(node) {return node instanceof Element?node.closest(previewTargets):null;}
function showLoupe(tile) {
  if(!tile || !tile.isConnected || draggedRun) return;
  const picture=tile.matches('img')?tile:tile.querySelector('img[data-art]');
  if(!picture) return;
  const card=cards[picture.dataset.art], panel=$('loupe');
  const host=tile.closest('dialog[open]')||document.body;
  if(panel.parentElement!==host) host.append(panel);
  $('loupe-art').src=card.art;
  $('loupe-name').textContent=card.name;
  $('loupe-variant').textContent=tile.dataset.variant||'';
  panel.classList.toggle('skill-preview',card.skill);
  panel.hidden=false;
  const box=tile.getBoundingClientRect();
  panel.style.left=Math.max(4,Math.min(innerWidth-panel.offsetWidth-5,box.left+(box.width-panel.offsetWidth)/2))+'px';
  panel.style.top=(box.top>panel.offsetHeight+9?box.top-panel.offsetHeight-6:Math.max(3,Math.min(innerHeight-panel.offsetHeight-5,box.bottom+6)))+'px';
}
function hideLoupe() {$('loupe').hidden=true;}
document.addEventListener('pointerover',e=>{if(e.pointerType!=='touch')showLoupe(previewTarget(e.target));});
document.addEventListener('pointerout',e=>{if(previewTarget(e.target)!==previewTarget(e.relatedTarget))hideLoupe();});
document.addEventListener('pointerdown',e=>{if(e.pointerType==='touch')showLoupe(previewTarget(e.target));});
document.addEventListener('pointerup',e=>{if(e.pointerType==='touch')hideLoupe();});
document.addEventListener('pointercancel',hideLoupe);
document.addEventListener('focusin',e=>{if(e.target.matches(':focus-visible'))showLoupe(previewTarget(e.target));});
document.addEventListener('focusout',hideLoupe);
document.addEventListener('click',hideLoupe);
document.addEventListener('dragstart',hideLoupe);
window.addEventListener('blur',hideLoupe);
window.addEventListener('scroll',hideLoupe,{passive:true,capture:true});
window.addEventListener('keydown',e=>{if(e.key==='Escape') hideLoupe();});
function changeView(next) {
  if(next===state.view)return;
  state.view=next;writeRoute();render();window.scrollTo(0,0);
}
function toggleItem(id) {
  state.pins=state.pins.includes(id)?state.pins.filter(i=>i!==id):[...state.pins,id];
  renderGroups();
  $('scope-title').scrollIntoView({block:'nearest'});
}
document.addEventListener('click',async event=>{
  const el=event.target.closest('button,summary');
  if(!event.target.closest('#files')) $('files').open=false;
  if(!el)return;
  const d=el.dataset;
  if(el.closest('#files')&&el.tagName!=='SUMMARY') $('files').open=false;
  if(d.core!==undefined) {
    state.core=d.core;state.current=null;writeRoute();render();return;
  }
  if(d.jump) return jumpTo(d.jump);
  if(d.pin!==undefined) {
    if($('dialog').open) $('dialog').close();
    if(state.view!=='items') changeView('items');
    return toggleItem(Number(d.pin));
  }
  if(d.position) return showPosition(runsById.get(d.position));
  if(d.nearest) return showNearest(runsById.get(d.nearest));
  if(d.pairA) return showComparison(runsById.get(d.pairA),runsById.get(d.pairB));
  if(d.compare) {
    if(compareId && compareId!==d.compare) return showComparison(runsById.get(compareId),runsById.get(d.compare));
    compareId=compareId?null:d.compare;
    renderGroups();return;
  }
  if(d.item!==undefined) return toggleItem(Number(d.item));
  if(d.unpin!==undefined) return toggleItem(Number(d.unpin));
  if(d.skill!==undefined) return showSkill(Number(d.skill));
  if(d.runSkills) return showRunSkills(d.runSkills);
  if(el.hasAttribute('data-new')) return editGroup();
  if(d.editGroup) return editGroup(d.editGroup);
  if(d.move) return showMove(d.move);
  if(d.step) { const [kind,delta]=d.step.split(':');return nudge(kind,Number(delta)); }
  if(el.hasAttribute('data-delete')) return removeGroup(dialogState.id);
  if(el.hasAttribute('data-cancel')) return $('dialog').close();
  if(el.hasAttribute('data-delete-confirm')) {
    changeLayout(list=>{
      const i=list.findIndex(g=>g.id===dialogState.id);
      if(i<0||list[i].id==='inbox')return false;
      list.find(g=>g.id==='inbox').runs.push(...list[i].runs);list.splice(i,1);
    });
    $('dialog').close();return;
  }
  if(el.hasAttribute('data-import-confirm')) {
    const next=dialogState.candidate;
    changeLayout(list=>{list.splice(0,list.length,...next);});$('dialog').close();return;
  }
  switch(el.id) {
    case 'cancel-compare':compareId=null;renderGroups();return;
    case 'reset-query':
      state.core='all';state.pins=[];state.query='';$('item-search').value='';writeRoute();render();return;
    case 'view-items':return changeView('items');
    case 'view-skills':return changeView('skills');
    case 'edit':state.editing=!state.editing;render();return;
    case 'close':return $('dialog').close();
    case 'backup':return exportBackup();
    case 'restore':return $('file-input').click();
    case 'png': {
      const name=state.view==='skills'?'通用技能':state.core==='all'?'Meta阵容总图':coreByKey.get(state.core).name+'-Meta阵容';
      try {download(await albumPng(),'最近'+book.runs.length+'个十胜-'+name+'.png');}
      catch(error){announce(error.message);}
    }
  }
});
document.addEventListener('submit',event=>{
  if(event.target.id==='group-form'){event.preventDefault();nameGroup();}
  if(event.target.id==='move-form') {
    event.preventDefault();
    const dest=$('destination').value;
    const id=dialogState.id;
    if(!groups.find(g=>g.id===dest)?.runs.includes(id)) moveRun(id,dest);
    $('dialog').close();jumpTo(dest);
  }
});
$('dialog').addEventListener('click',event=>{if(event.target===$('dialog')) {
  const b=$('dialog').getBoundingClientRect();
  if(event.clientX<b.left||event.clientX>b.right||event.clientY<b.top||event.clientY>b.bottom)$('dialog').close();
}});
$('dialog').addEventListener('close',()=>{dialogState=null;});
$('item-search').addEventListener('input',event=>{state.query=event.target.value.trim().toLocaleLowerCase();renderGroups();});
$('skill-search').addEventListener('input',event=>{state.skillQuery=event.target.value.trim().toLocaleLowerCase();renderSkills();});
$('jump').addEventListener('change',event=>jumpTo(event.target.value));
$('file-input').addEventListener('change',event=>{const file=event.target.files[0];event.target.value='';chooseBackup(file);});
window.addEventListener('hashchange',()=>{readRoute();render();});
const dates=book.runs.map(r=>r.end.slice(0,10)).sort();
$('period').textContent=dates[0].replaceAll('-','.')+' — '+dates.at(-1).slice(5).replace('-','.')+'　/　'+book.runs.length+' 局十胜';
groups=startLayout();readRoute();render();
