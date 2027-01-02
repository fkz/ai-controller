'use strict'

const scriptHistoryUI=(()=>{
  function button(label,onclick){
    const btn=el('button',label)
    btn.type='button'
    btn.onclick=onclick
    return btn
  }

  function runRow(run,origin){
    const row=el('details','','history-run')
    const summary=el('summary','')
    const heading=el('span','','history-title')
    const badge=formatRunStatusBadge(run)
    heading.append(el('strong',run.script),el('span',badge.cls==='ok'?'Erfolgreich':badge.text,'secret-pill '+badge.cls))
    const context=[formatRunSource(run.source,run.job,run.widget),run.projectName||run.project||'Ohne Projekt']
    if(run.chat)context.push(run.chatName||run.chat)
    const timing=[formatRunTimestamp(run.startedAt)]
    if(Number.isFinite(run.durationMs))timing.push((run.durationMs/1000).toLocaleString('de-DE',{maximumFractionDigits:2})+' s')
    summary.append(heading,el('span',context.join(' · '),'history-context'),el('span',timing.join(' · '),'history-time'))
    const log=el('div','','history-output')
    row.append(summary,log)
    let loading=false,loaded=false
    row.ontoggle=async()=>{
      if(!row.open||loading||loaded||config!==origin)return
      loading=true
      log.textContent='Ausgabe wird geladen …'
      try{
        const data=await request('/script-runs?id='+encodeURIComponent(run.id))
        if(config!==origin||!row.isConnected)return
        const result=data.find(item=>item.id===run.id)
        if(!result){log.textContent='Dieser Aufruf ist nicht mehr im Verlauf.';return}
        loaded=result.status!=='running'
        const meta=[result.target==='worker'?'Worker-VM':'Controller']
        if(result.exitCode!=null)meta.push('Exit '+result.exitCode)
        if(result.args?.length)meta.push('Argumente '+result.args.map(a=>JSON.stringify(a)).join(' '))
        if(result.truncated)meta.push('Ausgabe gekürzt')
        log.replaceChildren(el('div',meta.join(' · '),'script-output-meta'))
        if(result.error)log.append(el('div',result.error,'script-run-error'))
        const output=[result.stdout,result.stderr&&'[stderr]\n'+result.stderr].filter(Boolean)
        if(output.length)log.append(el('pre',output.join('\n'),'script-output'))
        else if(!result.error)log.append(el('div',loaded?'Keine Textausgabe.':'Läuft noch. Die Ausgabe erscheint nach Abschluss.','muted-note'))
        const links=renderTriggerChips(result.triggers)
        if(links)log.append(links)
      }catch(e){
        if(config===origin)log.textContent='Ausgabe nicht verfügbar. '+e.message
      }finally{loading=false}
    }
    return row
  }

  function list(root,{compact=false,scripts=[],title='',project=''}={}){
    const origin=config,step=compact?5:25
    const params=new URLSearchParams({summary:'1',limit:'500'})
    if(compact)for(const script of scripts)params.append('script',script)
    const filters=el('div','','history-filters')
    const info=el('div','','history-info')
    info.setAttribute('role','status')
    const rows=el('div','','history-rows')
    const more=button('Weitere anzeigen',()=>{limit+=step;draw()})
    more.hidden=true
    const scriptFilter=el('select',''),projectFilter=el('select',''),sourceFilter=el('select','')
    const scope=scripts.length&&!compact?'@widget':''
    let runs=[],limit=step,generation=0,first=true,failed=false
    function add(label,select){
      const field=el('label',label)
      field.append(select)
      filters.append(field)
      select.onchange=()=>{limit=step;draw()}
    }
    if(!compact||scripts.length>1)add('Skript',scriptFilter)
    if(!compact){
      add('Projekt',projectFilter)
      add('Herkunft',sourceFilter)
      filters.append(button('Zurücksetzen',()=>{
        scriptFilter.value=projectFilter.value=sourceFilter.value=''
        limit=step
        draw()
      }))
    }
    root.replaceChildren(filters,info,rows,more)
    if(compact)root.append(button('Im Skriptverlauf öffnen →',()=>{
      if(config!==origin)return
      $('widgetDialog').close()
      open({scripts:scriptFilter.value?[scriptFilter.value]:scripts,title})
    }))
    function options(select,all,entries,selected=select.value){
      select.replaceChildren(new Option(all,''))
      for(const [id,label] of entries)select.append(new Option(label,id))
      select.value=selected
      if(select.selectedIndex<0)select.value=''
    }
    function draw(){
      const name=scriptFilter.value,pid=projectFilter.value,source=sourceFilter.value
      const matches=runs.filter(r=>(!name||(name==='@widget'?scripts.includes(r.script):name===r.script))
        &&(!pid||pid===(r.project||'@none'))&&(!source||source===r.source))
      info.textContent=matches.length?(matches.length===1?'1 Aufruf':matches.length+' Aufrufe'):
        runs.length?'Keine Aufrufe für diese Auswahl.':'Noch keine Aufrufe im Verlauf.'
      const previous=new Map([...rows.children].map(node=>[node.runKey,node]))
      rows.replaceChildren(...matches.slice(0,limit).map(run=>{
        const key=JSON.stringify([run.id,run.status,run.projectName,run.chatName])
        const node=previous.get(key)||runRow(run,origin)
        node.runKey=key
        return node
      }))
      more.hidden=matches.length<=limit
    }
    async function refresh(){
      if(config!==origin)return
      const ticket=++generation
      if(first)info.textContent='Verlauf wird geladen …'
      try{
        const data=await request('/script-runs?'+params)
        if(ticket!==generation||config!==origin||!info.isConnected)return
        const next=compact?data.filter(r=>scripts.includes(r.script)):data
        if(!first&&!failed&&JSON.stringify(next)===JSON.stringify(runs))return
        failed=false
        runs=next
        const names=[...new Set([...scripts,...runs.map(r=>r.script)])].sort().map(n=>[n,n])
        if(scope&&scripts.length>1)names.unshift([scope,'Widget · '+title])
        options(scriptFilter,'Alle Skripte',names,first?(scripts.length===1?scripts[0]:scope):scriptFilter.value)
        if(!compact){
          const projects=new Map(runs.map(r=>[r.project||'@none',r.projectName||r.project||'Ohne Projekt']))
          if(project&&!projects.has(project))projects.set(project,project)
          options(projectFilter,'Alle Projekte',[...projects].sort((a,b)=>a[1].localeCompare(b[1],'de')),first?project:projectFilter.value)
          options(sourceFilter,'Alle',['agent','manual','cron','widget'].map(s=>[s,formatRunSource(s)]))
        }
        first=false
        draw()
      }catch(e){
        if(config===origin&&ticket===generation){
          failed=true
          info.textContent='Verlauf nicht verfügbar. '+e.message
        }
      }
    }
    return refresh
  }

  function widget(scripts,title){
    const panel=el('details','','widget-history')
    const content=el('div','')
    panel.append(el('summary','Letzte Ausführungen'),content)
    panel.scope=JSON.stringify(scripts)
    panel.refresh=list(content,{compact:true,scripts,title})
    panel.ontoggle=()=>{if(panel.open)return panel.refresh()}
    return panel
  }

  function open(filters={}){
    if(!config)return
    if($('connection').open)selectSettings('scriptHistory')
    else openSettings('scriptHistory')
    const refresh=list($('scriptHistoryList'),filters)
    $('refreshHistory').onclick=refresh
    return refresh()
  }
  $('scriptHistoryTab').onclick=()=>open()
  $('openCronHistory').onclick=()=>open()
  return {open,widget}
})()
