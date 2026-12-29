'use strict'
;(()=>{
  const dialog=$('limitsDialog'), panel=$('quotaTimeline'), plot=$('qhPlot')
  const colors=['#0d6e56','#5064cf','#cc7026','#b53c78','#14799a','#8550a4']
  const names={chatgpt:'Codex',google:'Gemini',mistral:'Mistral Vibe'}
  const date=t=>new Date(t*1000)
  const day=new Intl.DateTimeFormat('de-DE',{day:'numeric',month:'short',year:'numeric'})
  const time=new Intl.DateTimeFormat('de-DE',{hour:'2-digit',minute:'2-digit'})
  let days=7, generation=0, data, times=[], index=0, pointer=null
  const windows={300:'5 Std.',10080:'1 Woche',43200:'1 Monat'}
  const excluded=new Set()
  let visibleSeries=[]
  const left=45, top=18
  let width, height
  const x=t=>left+width*(t-data.start)/(data.end-data.start)
  const y=p=>top+height*(1-p/100)

  function context(id){
    const c=$(id), scale=window.devicePixelRatio||1
    c.width=Math.round(plot.clientWidth*scale)
    c.height=Math.round(plot.clientHeight*scale)
    const ctx=c.getContext('2d')
    ctx.scale(scale,scale)
    ctx.font='12px system-ui, sans-serif'
    ctx.lineJoin='round'
    return ctx
  }
  function line(ctx,x1,y1,x2,y2,color,dash=[]){
    ctx.strokeStyle=color
    ctx.setLineDash(dash)
    ctx.beginPath()
    ctx.moveTo(x1,y1)
    ctx.lineTo(x2,y2)
    ctx.stroke()
  }
  function dot(ctx,t,p,color,size){
    ctx.beginPath()
    ctx.arc(x(t),y(p),size,0,Math.PI*2)
    ctx.fillStyle=color
    ctx.fill()
  }
  function draw(){
    if(!data||!times.length||!plot.clientWidth)return
    width=plot.clientWidth-left-14
    height=plot.clientHeight-top-32
    const ctx=context('qhGraph')
    ctx.fillStyle='#576572'
    ctx.textAlign='right'
    for(let p=0;p<=100;p+=25){
      ctx.fillText(p+' %',left-8,y(p)+4)
      line(ctx,left,y(p),left+width,y(p),'#e5eaed')
    }
    const ticks=days===7&&width>245?7:Math.max(3,Math.floor(width/71))
    const fmt=days===1?time:new Intl.DateTimeFormat('de-DE',
      days===7?{day:'2-digit'}:{day:'2-digit',month:'2-digit'})
    for(let i=0;i<ticks;i++){
      const t=data.start+(i+1)*(data.end-data.start)/ticks
      ctx.textAlign=i===ticks-1?'right':'center'
      ctx.fillText(fmt.format(date(t))+(days===7?'.':''),x(t),y(0)+22)
    }
    for(const {points,color} of visibleSeries){
      // Batch connected segments so a long range does not require a stroke per reading.
      const trace=new Path2D(), resets=new Path2D(), drops=new Path2D()
      let prev, lastReset=-Infinity, pendingReset=null, connected=false
      const markReset=ts=>{
        if(!ts||ts<data.start||ts>data.end)return
        const rx=x(ts)
        if(rx-lastReset<4)return
        lastReset=rx
        resets.moveTo(rx,top)
        resets.lineTo(rx,y(0))
      }
      for(const point of points){
        const [t,p,reset]=point
        const gap=!prev || t-prev[0]>2700
        const resetPassed=prev && prev[1]>0 && prev[2] && prev[2]<=t
        if(pendingReset && (pendingReset<=t || (prev && p<prev[1] && (!reset || Math.abs(reset-pendingReset)>60)))){
          markReset(pendingReset)
          pendingReset=null
        }
        if(p>0 && reset)pendingReset=reset
        if(gap||resetPassed||p<prev[1]){
          if(prev&&!connected)dot(ctx,prev[0],prev[1],color,2)
          if(!gap&&resetPassed){
            drops.moveTo(x(prev[0]),y(prev[1]))
            drops.lineTo(x(prev[2]),y(prev[1]))
            drops.lineTo(x(prev[2]),y(p))
            drops.lineTo(x(t),y(p))
          }
          trace.moveTo(x(t),y(p))
          connected=false
        }else{
          trace.lineTo(x(t),y(p))
          connected=true
        }
        prev=point
      }
      if(pendingReset)markReset(pendingReset)
      if(prev&&!connected)dot(ctx,prev[0],prev[1],color,2)
      ctx.setLineDash([3,4])
      ctx.strokeStyle='#a6b3bb'
      ctx.lineWidth=1
      ctx.stroke(resets)
      ctx.strokeStyle=color
      ctx.lineWidth=1.6
      ctx.stroke(drops)
      ctx.setLineDash([])
      ctx.lineWidth=2
      ctx.stroke(trace)
    }
    select(index)
  }
  function select(i){
    if(i<0||i>=times.length)return
    index=i
    const t=times[i], ctx=context('qhMarker')
    line(ctx,x(t),top,x(t),y(0),'#667886')
    $('qhTime').textContent=day.format(date(t))+' · '+time.format(date(t))+' Uhr'
    plot.setAttribute('aria-valuenow',i+1)
    plot.setAttribute('aria-valuetext',$('qhTime').textContent)
    $('qhPrev').disabled=i===0
    $('qhNext').disabled=i===times.length-1
    for(const series of visibleSeries){
      const entry=series.values.get(t)
      const p=entry?.[0], reset=entry?.[1]
      if(p!=null){
        dot(ctx,t,p,'white',6)
        dot(ctx,t,p,series.color,4.5)
      }
      series.fill.style.width=(p??0)+'%'
      series.value.textContent=p==null?'–':p.toLocaleString('de-DE',{maximumFractionDigits:1})+' %'
      series.reset.textContent=p>0&&reset&&reset>t?budgetReset(reset,t*1000):''
    }
  }
  function row(series,i){
    const color=colors[i]||'hsl('+Math.round(i*137.5)+' 55% 40%)'
    const item=el('div','','qh-row'), key=el('i'), bar=el('span','','quota-bar')
    const fill=el('span','','quota-fill'), value=el('b'), reset=el('time','','qh-eta')
    key.style.background=fill.style.background=color
    bar.append(fill)
    item.append(key,el('span',(series.name||names[series.provider])+' · '+windows[series.window]),bar,value,reset)
    series.group=series.provider==='google'&&/claude|gpt|partner|anthropic|openai/i.test(series.name)?'partner':series.provider
    Object.assign(series,{item,color,fill,value,reset,values:new Map(series.points.map(([t,p,r])=>[t,[p,r]]))})
  }
  function filter(){
    if(!data)return
    const t=times[index]
    visibleSeries=data.series.filter(s=>!excluded.has(s.group)&&!excluded.has(String(s.window)))
    $('qhValues').replaceChildren(...visibleSeries.map(s=>s.item))
    times=[...new Set(visibleSeries.flatMap(s=>Array.from(s.values.keys())))].sort((a,b)=>a-b)
    $('qhEmpty').hidden=times.length>0
    $('qhDetails').hidden=plot.hidden=!times.length
    if(!times.length)return
    plot.setAttribute('aria-valuemax',times.length)
    index=times.findIndex(v=>v>=t)
    if(index<0)index=times.length-1
    draw()
  }
  function seek(e){
    if(!times.length)return
    const target=e.clientX-plot.getBoundingClientRect().left
    let lo=0,hi=times.length-1
    while(lo<hi){
      const mid=(lo+hi)>>1
      if(x(times[mid])<target)lo=mid+1
      else hi=mid
    }
    if(lo && target-x(times[lo-1])<x(times[lo])-target)lo--
    if(lo!==index)select(lo)
  }
  plot.onpointerdown=e=>{
    if(!e.isPrimary||e.button!==0)return
    pointer=e.pointerId
    plot.setPointerCapture(pointer)
    seek(e)
  }
  plot.onpointermove=e=>{if(pointer===e.pointerId)seek(e)}
  plot.onlostpointercapture=()=>{pointer=null}
  plot.onkeydown=e=>{
    const i={ArrowLeft:index-1,ArrowRight:index+1,Home:0,End:times.length-1}[e.key]
    if(i!=null){e.preventDefault();select(i)}
  }
  $('qhPrev').onclick=()=>select(index-1)
  $('qhNext').onclick=()=>select(index+1)
  new ResizeObserver(draw).observe(plot)

  function clear(){
    generation++
    visibleSeries=[]
    data=null
    times=[]
    $('qhResult').hidden=true
    $('qhValues').replaceChildren()
  }
  async function load(){
    clear()
    const id=generation, origin=config
    const status=$('qhStatus')
    status.textContent='Verlauf wird geladen …'
    try{
      const result=await request('/limits/history?window=all&days='+days)
      if(id!==generation||origin!==config)return
      if(!Array.isArray(result.series))throw new Error()
      if(!result.series.length){
        status.textContent='Für diesen Zeitraum liegen noch keine Messwerte vor.'
        return
      }
      data=result
      data.series.sort((a,b)=>Object.keys(names).indexOf(a.provider)-Object.keys(names).indexOf(b.provider))
      data.series.forEach(row)
      $('qhDates').textContent=day.formatRange(date(data.start),date(data.end))
      status.textContent=''
      $('qhResult').hidden=false
      filter()
    }catch{
      if(id!==generation||origin!==config)return
      clear()
      const retry=el('button','Erneut versuchen')
      retry.onclick=load
      status.replaceChildren(el('p','Verlauf konnte nicht geladen werden.'),retry)
    }
  }
  function toggle(history){
    $('quotaOverview').setAttribute('aria-pressed',!history)
    $('quotaHistory').setAttribute('aria-pressed',history)
    $('quotaSummary').hidden=history
    panel.hidden=!history
    dialog.scrollTop=0
    if(history)load()
    else clear()
  }
  $('sectionQuotaHistory').onclick=()=>{
    $('limits').click()
    toggle(true)
  }
  $('quotaOverview').onclick=()=>toggle(false)
  $('quotaHistory').onclick=()=>toggle(true)
  dialog.addEventListener('close',()=>toggle(false))
  for(const button of panel.querySelectorAll('[data-window],[data-group]')){
    const key=button.dataset.window||button.dataset.group
    button.setAttribute('aria-pressed',true)
    button.onclick=()=>{
      if(excluded.has(key))excluded.delete(key)
      else excluded.add(key)
      button.setAttribute('aria-pressed',!excluded.has(key))
      filter()
    }
  }
  const choices=panel.querySelectorAll('[data-days]')
  for(const button of choices){
    button.setAttribute('aria-pressed',Number(button.dataset.days)===days)
    button.onclick=()=>{
      for(const other of choices)other.setAttribute('aria-pressed',other===button)
      days=Number(button.dataset.days)
      load()
    }
  }
})()
