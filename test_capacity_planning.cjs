const assert=require('node:assert/strict'),vm=require('node:vm'),fs=require('node:fs');
class Element{
  constructor(tag){this.tag=tag;this.children=[];this.textContent='';this.events={};this.value='';}
  appendChild(el){this.children.push(el);return el;}
  replaceChildren(){this.children=[];}
  setAttribute(name,value){this[name]=value;}
  addEventListener(name,fn){this.events[name]=fn;}
}
const ctx={document:{createElement:t=>new Element(t)},SPXStuck:{stamp:()=> '01 Dec 2026, 09:00 WIB'},Date,URL,Intl};
vm.createContext(ctx);vm.runInContext(fs.readFileSync('capacity_planning.js','utf8'),ctx);
const api=ctx.SPXPlanning,stations=[['Example DC',-6,110,2],['Other DC',-7,110,2],['Hub',-6,110,0]];
const url='https://docs.google.com/spreadsheets/d/1hydnmo3QtRmVMS4PQ0Ov0OqoEkifdxkY1KWIc9_oWPE/edit#gid=1932833251';
function all(n){return [n,...n.children.flatMap(all)];}
function text(n){return [n.textContent,...n.children.map(text)].join(' ');}
const rows=[{name:'Example DC',station_index:0,flagged:true,backlog:0,judgment:'Sorting Issue',action_url:url+'&range=AB3',plan:'<img onerror=alert(1)>'},
 {name:'Other DC',station_index:1,flagged:false,backlog:20,judgment:'No Issue',action_url:url+'&range=AB4'},
 {name:'Unmapped DC',source_row:7,station_index:null,flagged:true,backlog:null,judgment:'Sorting Issue',action_url:'javascript:alert(1)'}];
const original=rows.slice();
assert.deepEqual(Array.from(api.filterRows(rows,'campaign',{all:false})).map(r=>r.name),['Example DC','Unmapped DC']);
assert.equal(api.filterRows(rows,'campaign',{all:true,search:'Other'}).length,1);
assert.deepEqual(rows,original,'filters do not mutate source ordering');
assert.equal(api.mapped(rows[0],stations),true);
assert.equal(api.mapped({...rows[0],station_index:2},stations),false);
assert.equal(api.mapped({...rows[0],name:'Wrong DC'},stations),false);
assert.equal(api.link('https://docs.google.com.evil.test/spreadsheets/d/id/edit#gid=1','bad'),null);
assert.equal(api.link('javascript:alert(1)','bad'),null);
assert.equal(api.month('2029-01'),'Jan 2029');assert.equal(api.month('2029-33'),'—');
const host=new Element('section');let selected=null,fitted=null,inputRow=null;
const snapshot={status:'ok',fetched_at:new Date().toISOString(),rows,flagged_count:2,known_backlog:0,missing_backlog:1,
 matched:2,unmatched:1,ambiguous:0,campaign:'12.12',source_url:url};
api.mount(host,snapshot,'campaign',stations,{onSelect:i=>{selected=i;},onFit:r=>{fitted=r;},onInput:i=>{inputRow=i;}});
assert.match(text(host),/12.12 Campaign/);assert.match(text(host),/known values only/);
assert.match(text(host),/No map location/);
const button=all(host).find(n=>n.tag==='button'&&n.textContent==='Example DC');button.events.click();assert.equal(selected,0);
const table=all(host).find(n=>n.tag==='tbody');assert.equal(table.children.length,2);
assert.equal(table.children[0].children[1].textContent,'0','zero backlog remains visible');
assert.ok(all(host).some(n=>n.textContent==='<img onerror=alert(1)>'&&n.children.length===0),'plan is literal text, not HTML');
assert.ok(!all(host).some(n=>n.tag==='a'&&/^javascript/.test(n.href)));
const need=all(host).find(n=>n.tag==='button'&&n.textContent==='Need input');
assert.ok(need&&!need.href,'Need input is a form button, not an external link');
need.events.click();assert.equal(inputRow,rows[2].source_row);
all(host).find(n=>n.tag==='button'&&n.textContent==='Fit on map').events.click();assert.equal(fitted.length,1);
all(host).find(n=>n.tag==='button'&&n.textContent==='Show all SOCs').events.click();assert.equal(table.children.length,3);
const search=all(host).find(n=>n.tag==='input');search.value='unmapped';search.events.input();assert.equal(table.children.length,1);
const capRows=[{name:'Example DC',state:'issue',overload_month:'2029-01',gap:100,station_index:0},
 {name:'Other DC',state:'issue',overload_month:'2027-04',gap:10,station_index:1},{name:'Unknown DC',state:'unknown',overload_month:null,gap:null}];
assert.equal(api.filterRows(capRows,'capacity',{})[0].name,'Other DC');
assert.equal(api.filterRows(capRows,'capacity',{sort:'gap'})[0].name,'Example DC');
assert.equal(api.filterRows(capRows,'capacity',{year:'2029'}).length,1);
assert.equal(api.filterRows(capRows,'capacity',{all:true}).length,3);
api.mount(host,{...snapshot,rows:capRows},'capacity',stations,{onSelect(){},onFit(){}});
const take=all(host).find(n=>n.tag==='button'&&n.textContent==='Take action');
assert.ok(take&&!take.href&&!take.events.click,'Take action remains clickable with no effect');
api.mount(host,{...snapshot,status:'cached',message:'Network unavailable'},'campaign',stations,{onSelect(){},onFit(){}});
assert.match(text(host),/Cached snapshot/);assert.match(text(host),/retry after 5 minutes/);
api.mount(host,{status:'error',rows:[],message:'Denied'},'capacity',stations,{onSelect(){},onFit(){}});
assert.match(text(host),/Denied/);assert.ok(!all(host).some(n=>n.tag==='table'),'missing data has no fabricated metrics');
api.mount(host,{...snapshot,rows:[],flagged_count:0,missing_backlog:0},'campaign',stations,{onSelect(){},onFit(){}});
assert.match(text(host),/No facilities match/);
console.log('SOC planning: source filters, dates, safe links/text, unmapped rows, map actions, empty and cached states passed.');
