const test=require('node:test')
const assert=require('node:assert/strict')
const vm=require('node:vm')
const fs=require('node:fs')

const appSource=fs.readFileSync(__dirname+'/ui/app.js','utf8')
const historySource=fs.readFileSync(__dirname+'/ui/quota_history.js','utf8')

class FakePath2D{
  constructor(){this.ops=[]}
  moveTo(x,y){this.ops.push(['M',x,y])}
  lineTo(x,y){this.ops.push(['L',x,y])}
}

function loadHistory(response){
  const nodes={}
  const make=(tag,text='',cls='')=>{
    const node={
      tag,text,textContent:text,cls,style:{},attrs:{},children:[],dataset:{},
      hidden:false,disabled:false,clientWidth:600,clientHeight:240,
      append(...items){this.children.push(...items)},
      replaceChildren(...items){this.children=[...items]},
      setAttribute(k,v){this.attrs[k]=String(v)},
      addEventListener(){},
      querySelectorAll(){return []},
      click(){}
    }
    return node
  }
  const strokes={resets:[],drops:[],trace:[]}
  const makeCtx=()=>{
    let dash=[], color='', width=1
    return {
      scale(){},
      fillText(){},
      beginPath(){},
      moveTo(){},
      lineTo(){},
      arc(){},
      fill(){},
      set strokeStyle(v){color=v},
      set lineWidth(v){width=v},
      setLineDash(d){dash=d},
      stroke(path){
        if(!path)return
        if(dash.length&&color==='#a6b3bb')strokes.resets.push(...path.ops)
        else if(dash.length)strokes.drops.push(...path.ops)
        else strokes.trace.push(...path.ops)
      }
    }
  }
  const $=id=>{
    if(!nodes[id]){
      nodes[id]=make('div')
      if(id==='qhGraph'||id==='qhMarker')nodes[id].getContext=makeCtx
    }
    return nodes[id]
  }
  const budgetResetStart=appSource.indexOf('function budgetReset(')
  const budgetResetEnd=appSource.indexOf('function budgetWindow(')
  const budgetResetCode=appSource.slice(budgetResetStart,budgetResetEnd)
  const ctx=vm.createContext({
    $,el:make,config:{url:'https://a'},
    request:async()=>response,
    Path2D:FakePath2D,
    ResizeObserver:class{observe(){}},
    window:{devicePixelRatio:1},
    Intl,Date,Map,Set,Array,Number,Math,Object,String,Error
  })
  vm.runInNewContext(budgetResetCode,ctx)
  vm.runInNewContext(historySource,ctx)
  return {$,strokes}
}

test('draw ignores sliding 0% reset forecasts and emits one reset line per active cycle',async()=>{
  const base=1798425600 // 24h window start
  const end=base+86400
  const points=[
    // First active cycle ending at base+10800 (3h)
    [base+3600,65,base+10800],
    [base+9900,65,base+10800],
    // 2h idle at 0% with sliding now+5h forecasts every 15 min
    [base+11400,0,base+11400+18000],
    [base+12300,0,base+12300+18000],
    [base+13200,0,base+13200+18000],
    [base+14100,0,base+14100+18000],
    [base+15000,0,base+15000+18000],
    [base+15900,0,base+15900+18000],
    [base+16800,0,base+16800+18000],
    [base+17700,0,base+17700+18000],
    // Second active cycle starting at base+18600, with a mid-cycle reset shift
    [base+18600,10,base+36600],
    [base+20400,40,base+38400],
    [base+37500,66,base+38400],
    // Reset passes at base+38400
    [base+39000,0,base+39000+18000],
  ]
  const {$,strokes}=loadHistory({
    start:base,
    end,
    series:[{provider:'chatgpt',name:'Codex',window:300,points}]
  })
  $('quotaHistory').onclick()
  await new Promise(resolve=>setImmediate(resolve))

  const resetLines=strokes.resets.filter(([op])=>op==='M')
  assert.equal(resetLines.length,2,'expected exactly two reset lines (one per active cycle)')
  const x=t=>45+(600-45-14)*(t-base)/(end-base)
  assert.ok(Math.abs(resetLines[0][1]-x(base+10800))<0.5)
  assert.ok(Math.abs(resetLines[1][1]-x(base+38400))<0.5)
})

test('selected measurement shows planned reset countdown only when usage is active',async()=>{
  const base=1798425600
  const end=base+86400
  const points=[
    [base+3600,65,base+3600+5400], // 1 Std. 30 Min.
    [base+10800,0,base+10800+18000], // 0% idle -> no countdown
    [base+14400,100,base+14400+1500], // 25 Min.
  ]
  const {$}=loadHistory({
    start:base,
    end,
    series:[{provider:'chatgpt',name:'Codex',window:300,points}]
  })
  $('quotaHistory').onclick()
  await new Promise(resolve=>setImmediate(resolve))

  const row=$('qhValues').children[0]
  const value=row.children[3]
  const eta=row.children[4]
  assert.equal(value.textContent,'100 %')
  assert.equal(eta.textContent,'Reset in 25 Min.')

  // Step back to 0% idle point
  $('qhPrev').onclick()
  assert.equal(value.textContent,'0 %')
  assert.equal(eta.textContent,'')

  // Step back to 65% active point
  $('qhPrev').onclick()
  assert.equal(value.textContent,'65 %')
  assert.equal(eta.textContent,'Reset in 1 Std. 30 Min.')
})
