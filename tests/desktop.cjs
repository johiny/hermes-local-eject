const fs = require('node:fs')
const assert = require('node:assert/strict')
const vm = require('node:vm')
const path = require('node:path')
const source = fs.readFileSync(path.join(__dirname, '../desktop/plugin.js'), 'utf8')
const data = {
  operation_api: 1, enabled: true, server: true, models: { A: 'unloaded' },
  resident: [], strata: [], scan: { entries: [{ id:'B', exists:true, staged:false }], unstaged:['B'] }
}
const sdk = Object.fromEntries(source.split('import {')[1].split('}')[0].split(',').map(x => [x.trim(), x.trim()]))
const jsx = (type, props) => type?.name === 'LocalCatalog' ? type(props) : ({ ...props, type })
let sid = 'first'
const changes = [], errors = []
const env = {
  useState:v=>[v,()=>{}],useRef:current=>({current}),
  ...sdk, jsx, jsxs:jsx, cn:()=>'', icons:{}, useQuery:()=>({data}), useValue:a=>a.get(),
  atom:v=>({get:()=>v,set:x=>{v=x}}), usePluginI18n:()=>()=>'', setTimeout:fn=>setImmediate(fn),
  host:{ state:{focusedSessionId:{get:()=>sid}}, request:async (_,body)=>changes.push(body),
    notifyError:e=>errors.push(e.message) },
  queryClient:{getQueryData:()=>data,invalidateQueries(){}}
}
vm.runInNewContext(source.slice(source.indexOf('const PLUGIN_ID'),source.indexOf('export default'))+
  "\n$lang.set('en');this.busy=$busy",env)
function nodes(x) {
  return Array.isArray(x)?x.flatMap(nodes):x && typeof x==='object'?[x,...nodes(x.children)]:[x]
}
async function test() {
  const cleanupMenu=nodes(env.CleanupControls({ctx:{}, t:x=>x, menu:true}))
  assert.equal(cleanupMenu.filter(n=>n?.type==='DropdownMenuItem').length,1)
  assert(cleanupMenu.includes('gc.label'))
  data.gc_modes=['configured']
  const requestsGC=[]
  const gcCtx={i18n:{},rest:async(url,opts)=>{
    requestsGC.push([url,opts.body])
    return {mode:'configured',ok:true,plan:'checked',confirm:true,endpoints:['http://127.0.0.1:8188/free']}
  }}
  await env.cleanVram(gcCtx)
  assert.equal(requestsGC.length,1)
  const dialog=env.CleanupDialog({scope:'chip'})
  assert.match(dialog.description,/8188/)
  dialog.onClose()
  assert.equal(env.CleanupDialog({scope:'chip'}),null)
  const initialQuery=env.useQuery
  env.useQuery=()=>({data:{config:{llama:true,strata:true,comfy:true,helpers:false,orphans:false,free_memory:true,endpoints:[]}}})
  const config=nodes(env.CleanupSettings({ctx:{},t:x=>x}))
  assert(config.includes('gc.comfy') && config.includes('gc.add') && config.includes('gc.queue'))
  env.useQuery=initialQuery
  data.strata_port = 8090
  const portSettings = nodes(env.PluginSettings({ctx:{}})).find(n=>n?.type===env.StrataPort)
  assert.equal(portSettings.port,8090)
  let draft=null, saved
  const original=env.useState
  env.useState=v=>v===null?[draft,x=>{draft=x}]:original(v)
  const portNodes=()=>nodes(env.StrataPort({...portSettings,ctx:{rest:async(url,opts)=>{
    assert.equal(url,'/strata/port')
    assert.equal(opts.method,'POST')
    saved=opts.body.port
    return {ok:true}
  }}}))
  const input=portNodes().find(n=>n?.id==='local-eject-strata-port')
  assert.equal(input.value,'8090')
  input.onChange({target:{value:'65536'}})
  assert(portNodes().find(n=>n?.type==='button').disabled)
  input.onChange({target:{value:'8091'}})
  await portNodes().find(n=>n?.type==='button').onClick()
  assert.equal(saved,8091)
  env.useState=original
  let finish
  const ctx={i18n:{},rest:async (url,opts)=>{
    if (url==='/mount') {
      assert.equal(opts.body.model_id,'A')
      assert.equal(opts.body.background,true)
      return {pending:true,id:'task',percent:37}
    }
    assert.equal(url,'/operation?job_id=task')
    return finish()
  }}
  const menu=nodes(env.EjectChip({ctx}))
  assert(!menu.some(n=>n?.['aria-label']?.startsWith('Eject')))
  assert(menu.some(n=>n?.['data-slot']==='model-catalog-menu'))
  assert(menu.some(n=>n?.type==='input' && n.autoFocus))
  const rows=menu.filter(n=>n?.type==='DropdownMenuItem' && nodes(n).includes('B'))
  assert.equal(rows.length,1)
  assert(rows[0].disabled)
  finish=()=>{
    assert.equal(changes.length,0)
    assert(nodes(env.EjectChip({ctx})).some(x=>typeof x==='string' && x.includes('37%')))
    sid='second'
    return {id:'task',pending:false,ok:true,mounted:'A'}
  }
  await env.mountModel(ctx,'A')
  assert.equal(changes.length,0)
  assert.equal(errors.length,0)
  finish=()=>({id:'task',pending:false,ok:false,error:'load failed'})
  await env.mountModel(ctx,'A')
  assert.deepEqual(errors,['load failed'])
  assert.equal(env.busy.get(),null)
  assert.equal(changes.length,0)
  finish=()=>({id:'task',pending:false,ok:true,mounted:'A'})
  await env.mountModel(ctx,'A')
  assert.equal(changes.length,1)
  assert.equal(changes[0].session_id,'second')
  assert.equal(changes[0].value,'A --provider llamacpp')
  data.resident=['A']
  data.models.A='loaded'
  data.models.C='unloaded'
  const single=nodes(env.EjectChip({ctx}))
  const left=single.find(n=>n?.type==='button')
  const right=single.find(n=>n?.type==='DropdownMenuTrigger')
  assert(left && right && single.indexOf(left)<single.indexOf(right))
  assert.equal(left['aria-label'],'Eject · llama.cpp · A')
  assert.equal(right['aria-label'],'Switch · A')
  let stored
  ctx.storage={set:(key,value)=>{if(key==='overrides')stored=value}}
  const side=nodes(env.PluginSettings({ctx})).find(n=>n?.type==='SegmentedControl' && n.value==='left')
  side.onChange('right')
  assert.equal(stored.ejectSide,'right')
  const flipped=env.EjectChip({ctx})
  assert.equal(flipped.children[0].type,'DropdownMenu')
  assert.equal(flipped.children[2]['aria-label'],'Eject · llama.cpp · A')
  side.onChange('left')
  assert(!right.onClick && !nodes(right).includes(left))
  assert(!single.includes('Eject · llama.cpp · A'))
  const row=id=>single.find(n=>n?.type==='DropdownMenuItem' && nodes(n).includes(id))
  assert(row('A').disabled)
  const requests=[]
  ctx.rest=async (url,opts)=>{
    requests.push([url,opts.body])
    return {ok:true,pending:false,mounted:'C'}
  }
  row('C').onSelect()
  await new Promise(setImmediate)
  assert.equal(requests.length,1)
  assert.equal(requests[0][0],'/switch')
  assert.equal(requests[0][1].source.model_id,'A')
  assert.equal(requests[0][1].model_id,'C')
  left.onClick()
  await new Promise(setImmediate)
  assert.equal(requests.length,2)
  assert.equal(requests[1][0],'/eject')
  assert.equal(requests[1][1].model_id,'A')
  data.strata=[{id:'S',name:'S',status:'loaded',exists:true}]
  const both=nodes(env.EjectChip({ctx}))
  assert(both.includes('Eject · llama.cpp · A'))
  assert(both.includes('Eject · Strata · S'))
  assert(!both.some(n=>n?.['aria-label']?.startsWith('Eject')))
  data.resident=[]
  data.models.A='unloaded'
  const strata=nodes(env.EjectChip({ctx}))
  strata.find(n=>n?.type==='button').onClick()
  await new Promise(setImmediate)
  assert.equal(requests.length,3)
  assert.equal(requests[2][0],'/eject')
  assert.equal(requests[2][1].runtime,'strata')
  assert.equal(requests[2][1].model_id,'S')
  console.log('PASS: progress, unconfigured GGUF, failed load, chat switch, picker, dual residency, switch menu, direct eject for both engines')
}
test().catch(e=>{console.error(e);process.exitCode=1})
