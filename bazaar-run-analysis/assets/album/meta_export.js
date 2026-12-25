const imageCache=new Map();
function loadPicture(id) {
  if(!imageCache.has(id)) imageCache.set(id,(async()=>{
    const img=new Image();img.src=cards[id].art;await img.decode();return img;
  })());
  return imageCache.get(id);
}
async function albumPng() {
  const library=state.view==='skills', sections=library?[]:visibleGroups.filter(b=>b.runs.length);
  const skills=visibleSkills();
  const count=library?skills.length:sections.reduce((n,b)=>n+b.runs.length,0);
  if(!count)throw Error('当前筛选下没有可保存的卡图');
  const width=1344, margin=32, gap=12, cell=(width-margin*2-gap)/2;
  const skillCols=13, skillRow=85, top=108, skillTop=139;
  const skillSize=38, skillGap=6, skillPitch=skillSize+skillGap;
  const skillsPerRow=Math.floor((cell-24+skillGap)/skillPitch);
  const canvas=document.createElement('canvas'), ctx=canvas.getContext('2d');
  const font=(size,weight=500)=>weight+' '+size+'px "Microsoft YaHei UI","Microsoft YaHei",sans-serif';
  let bottom=top;
  const blocks=sections.map(section=>{
    const headingY=bottom, tiles=[];
    bottom+=49;
    for(let i=0;i<section.runs.length;i+=2) {
      const pair=section.runs.slice(i,i+2);
      const rows=Math.ceil(Math.max(...pair.map(run=>run.skills.length))/skillsPerRow);
      const height=skillTop+Math.max(0,rows*skillPitch-skillGap)+11;
      pair.forEach((run,col)=>tiles.push({run,x:margin+col*(cell+gap),y:bottom,height}));
      bottom+=height+9;
    }
    bottom+=20;
    return {section,headingY,tiles};
  });
  const height=(library?top+Math.ceil(count/skillCols)*skillRow:bottom)+margin;
  const title=library?'通用技能':(state.core==='all'?'十胜阵容图册':coreByKey.get(state.core).name+' · 阵容图册');
  const subtitle=library?knownSkillRuns+' 局有技能快照　/　'+count+' 种技能':
    count+' 局　/　'+sections.length+' 个 Meta'+(state.pins.length?'　/　'+state.pins.map(id=>cards[id].name).join(' · '):'')+
    (state.query?'　/　'+state.query:'');
  const needed=new Set(library?skills.map(([id])=>id):sections.flatMap(b=>b.runs.flatMap(r=>[...r.items.map(item=>item[0]),...r.skills])));
  const images=new Map(await Promise.all([...needed].map(async id=>[id,await loadPicture(id)])));
  canvas.width=width;canvas.height=height;
  function rect(x,y,w,h,r,color) {
    ctx.fillStyle=color;ctx.beginPath();ctx.roundRect(x,y,w,h,r);ctx.fill();
  }
  function line(text,x,y,size,color='#203d31',weight=500,maxWidth) {
    ctx.fillStyle=color;ctx.font=font(size,weight);
    if(maxWidth===undefined)ctx.fillText(text,x,y);else ctx.fillText(text,x,y,maxWidth);
  }
  function pic(id,x,y,s,r=7) {
    ctx.save();ctx.beginPath();ctx.roundRect(x,y,s,s,r);ctx.clip();ctx.drawImage(images.get(id),x,y,s,s);ctx.restore();
  }
  rect(0,0,width,height,0,'#f5f4ee');
  rect(0,0,width,84,0,library?'#3d3448':'#244536');
  line(title,margin,54,36,'#fffef6',700);
  ctx.textAlign='right';line(subtitle,width-margin,51,19,'#dce7d5',500,width*.65);ctx.textAlign='left';
  if(library) {
    const sw=(width-2*margin)/skillCols;
    skills.forEach(([id,n],i)=>{
      const x=margin+(i%skillCols)*sw, yy=top+Math.floor(i/skillCols)*skillRow;
      rect(x,yy,sw-6,skillRow-6,9,'#fffefa');pic(id,x+(sw-66)/2,yy+4,60,30);
      ctx.textAlign='center';line(n+' / '+knownSkillRuns,x+(sw-6)/2,yy+75,12,'#6a5875');ctx.textAlign='left';
    });
  } else {
    for(const {section,headingY,tiles} of blocks) {
      const {group,stats,runs}=section;
      rect(margin,headingY+6,5,28,2,'#6b9272');
      line(group.name,margin+16,headingY+31,26,'#19372e',680,width-230);
      ctx.textAlign='right';line(runs.length+' 局',width-margin,headingY+29,17,'#607368');ctx.textAlign='left';
      for(const {run:r,x,y:yy,height:tileHeight} of tiles) {
        rect(x,yy,cell,tileHeight,10,'#d7ddd0');rect(x+1,yy+1,cell-2,tileHeight-2,9,'#fffefa');
        let next=x+13;
        const cores=r.items.filter(item=>r.cores.includes(item[0]));
        for(const core of cores) {
          pic(core[0],next,yy+9,25,5);next+=30;
          const label=shortCore(coreById.get(core[0]));line(label,next,yy+28,14);next+=ctx.measureText(label).width+14;
        }
        if(!cores.length) {line('∅ 无核',next,yy+28,14);next+=60;}
        line(stamp(r),next,yy+28,14,'#607368');
        ctx.textAlign='right';line(dayLabel(r),x+cell-13,yy+28,14,'#607368');ctx.textAlign='left';
        const items=orderedItems(r,stats), side=Math.min(60,(cell-25-Math.max(0,items.length-1)*5)/Math.max(1,items.length));
        items.forEach(([id,tier,enchant],j)=>{
          const xx=x+12+j*(side+5), py=yy+40;
          rect(xx,py,side,side,7,tiers[tier]?.[1]||'#9b9e8b');pic(id,xx+2,py+2,side-4,5);
          if(enchant) {
            ctx.save();ctx.translate(xx+side-7,py+side-7);ctx.rotate(Math.PI/4);
            rect(-3,-3,6,6,0,enchants[enchant]?.[1]||'#eacb84');ctx.restore();
          }
        });
        rect(x+12,yy+107,cell-24,1,0,'#e5dfe6');
        line('本局技能  '+(r.skillsKnown===false?'未记录':r.skills.length),x+12,yy+129,15,'#6e5379',600);
        r.skills.forEach((id,index)=>{
          const xx=x+12+(index%skillsPerRow)*skillPitch, py=yy+skillTop+Math.floor(index/skillsPerRow)*skillPitch;
          rect(xx,py,skillSize,skillSize,skillSize/2,'#bbafc0');
          rect(xx+1,py+1,skillSize-2,skillSize-2,(skillSize-2)/2,'#423948');
          pic(id,xx+2,py+2,skillSize-4,(skillSize-4)/2);
        });
      }
    }
  }
  return new Promise((resolve,reject)=>canvas.toBlob(blob=>blob?resolve(blob):reject(Error('图片生成失败')),'image/png'));
}
