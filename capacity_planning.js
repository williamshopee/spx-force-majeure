(function(root){
  'use strict';
  var BOOK='1hydnmo3QtRmVMS4PQ0Ov0OqoEkifdxkY1KWIc9_oWPE';
  function el(tag,cls,content){var n=document.createElement(tag);if(cls)n.className=cls;if(content!=null)n.textContent=content;return n;}
  function fmt(v){return typeof v==='number'&&Number.isFinite(v)?v.toLocaleString('en-US',{maximumFractionDigits:1}):'—';}
  function month(v){if(!/^\d{4}-\d{2}$/.test(v||''))return '—';var m=Number(v.slice(5));return m>=1&&m<=12?'Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split(' ')[m-1]+' '+v.slice(0,4):'—';}
  function link(url,label,cls){
    try{var u=new URL(url);if(u.origin!=='https://docs.google.com'||u.pathname!=='/spreadsheets/d/'+BOOK+'/edit'||!/^#gid=\d+(&range=[A-Z]+\d+)?$/.test(u.hash))return null;
      var a=el('a',cls,label);a.href=u.href;a.target='_blank';a.rel='noopener noreferrer';return a;
    }catch(e){return null;}
  }
  function mapped(row,stations){var i=row.station_index;return Number.isInteger(i)&&i>=0&&stations[i]&&stations[i][3]===2&&stations[i][0].trim().replace(/\s+/g,' ').toLowerCase()===row.name.trim().replace(/\s+/g,' ').toLowerCase();}
  function filterRows(rows,kind,state){
    var search=(state.search||'').trim().toLowerCase();
    return rows.filter(function(r){
      if(search && r.name.toLowerCase().indexOf(search)<0)return false;
      if(!state.all && (kind==='campaign'?!r.flagged:r.state!=='issue'))return false;
      if(state.category && r.judgment!==state.category)return false;
      if(state.year && (r.overload_month||'').slice(0,4)!==state.year)return false;
      if(state.group && r.group!==state.group)return false;
      return true;
    }).sort(function(a,b){
      if(kind==='campaign')return (b.backlog==null?-1:b.backlog)-(a.backlog==null?-1:a.backlog)||a.name.localeCompare(b.name);
      if(state.sort==='gap')return (b.gap==null?-1:b.gap)-(a.gap==null?-1:a.gap)||a.name.localeCompare(b.name);
      return (a.overload_month||'9999').localeCompare(b.overload_month||'9999')||(b.gap||0)-(a.gap||0)||a.name.localeCompare(b.name);
    });
  }
  function select(label,values,change){var box=el('label','planning-filter'),s=el('select');box.appendChild(el('span',null,label));s.setAttribute('aria-label',label);
    values.forEach(function(v){var o=el('option',null,v[1]);o.value=v[0];s.appendChild(o);});s.addEventListener('change',function(){change(s.value);});box.appendChild(s);return box;}
  function mount(host,snapshot,kind,stations,callbacks){
    host.replaceChildren();snapshot=snapshot||{status:'unconfigured',rows:[]};
    var heading=el('div','section-heading');heading.appendChild(el('p','planning-eyebrow',kind==='campaign'?'CAMPAIGN PREPARATION':'LONG-TERM CAPACITY PLANNING'));
    heading.appendChild(el('h2',null,kind==='campaign'?(snapshot.campaign?snapshot.campaign+' ':'')+'Campaign capacity monitoring':'SOC capacity monitoring'));
    heading.appendChild(el('p',null,kind==='campaign'?'Facility capacity risks for peak campaign readiness.':'Plan space needs before projected capacity is exceeded.'));host.appendChild(heading);
    var stale=snapshot.status!=='ok'||!snapshot.fetched_at||!Number.isFinite(Date.parse(snapshot.fetched_at))||Date.now()-Date.parse(snapshot.fetched_at)>21*3600000;
    if(snapshot.fetched_at)host.appendChild(el('p','planning-stamp',(stale?'Cached snapshot · ':'Fetched · ')+SPXStuck.stamp(snapshot.fetched_at)));
    if(stale)host.appendChild(el('p','planning-warning',(snapshot.message||'Planning data is unavailable.')+(snapshot.status==='unconfigured'?'':' Failed checks retry after 5 minutes while the app is open.')));
    if(!snapshot.fetched_at){host.appendChild(el('p','muted-note','Use Account → Refresh data after connecting the app’s service account to this workbook as Viewer.'));return;}
    var cards=el('div','planning-cards'+(kind==='campaign'?' campaign-cards':''));
    function card(label,value,unit,tone){var c=el('div','planning-card '+(tone||''));c.appendChild(el('span',null,label));c.appendChild(el('strong',null,value));if(unit)c.appendChild(el('small',null,unit));cards.appendChild(c);}
    if(kind==='campaign'){
      card('Facilities flagged',fmt(snapshot.flagged_count),'from Simulation Judgment');
      card(snapshot.missing_backlog?'Known projected backlog':'Total projected backlog',fmt(snapshot.known_backlog),'parcels','attention');
      if(snapshot.missing_backlog)host.appendChild(el('p','planning-warning',snapshot.missing_backlog+' flagged facilities have no valid backlog value; total includes known values only.'));
      if(snapshot.missing_judgment)host.appendChild(el('p','planning-warning',snapshot.missing_judgment+' facilities have no valid judgment in the source.'));
    }else{
      card('Available space',fmt(snapshot.available_space),'sqm · source total');
      card('Nationwide overload',snapshot.nationwide_overload?month(snapshot.nationwide_overload):snapshot.forecast_complete?'No overload':'Unavailable','within source horizon');
      card('Gap at that month',snapshot.nationwide_gap==null?'—':'+'+fmt(snapshot.nationwide_gap),'sqm','attention');
    }
    host.appendChild(cards);
    if(kind==='capacity')host.appendChild(el('p','planning-note','Campaign-day horizon: '+month(snapshot.horizon_start)+'–'+month(snapshot.horizon_end)+'. The nationwide gap uses the first month total demand exceeds total space.'));
    var rows=Array.isArray(snapshot.rows)?snapshot.rows:[],state={search:'',all:false,category:'',year:'',group:'',sort:'time'},limit=10;
    var toolbar=el('div','planning-toolbar');toolbar.appendChild(el('h3',null,kind==='campaign'?'Capacity gap overview':'Capacity gap issues'));
    var toggle=el('button','planning-small-button','Show all SOCs');toggle.type='button';toggle.setAttribute('aria-pressed','false');toolbar.appendChild(toggle);host.appendChild(toolbar);
    var filters=el('details','planning-filters'),summary=el('summary',null,'Filter & sort');filters.appendChild(summary);
    var input=el('input');input.type='search';input.placeholder='Filter facilities…';input.setAttribute('aria-label',kind==='campaign'?'Filter campaign facilities':'Filter capacity facilities');filters.appendChild(input);
    function options(key,label){return [['',label]].concat(Array.from(new Set(rows.map(function(r){return r[key];}).filter(Boolean))).sort().map(function(v){return [v,v];}));}
    if(kind==='campaign')filters.appendChild(select('Judgment',options('judgment','All judgments'),function(v){state.category=v;update();}));
    else{
      var years=Array.from(new Set(rows.map(function(r){return (r.overload_month||'').slice(0,4);}).filter(Boolean))).sort();
      filters.appendChild(select('First-overload year',[['','All years']].concat(years.map(function(v){return[v,v];})),function(v){state.year=v;update();}));
      filters.appendChild(select('Facility group',options('group','All groups'),function(v){state.group=v;update();}));
      filters.appendChild(select('Sort issues',[['time','Earliest overload'],['gap','Largest space gap']],function(v){state.sort=v;update();}));
    }
    host.appendChild(filters);
    var resultsBar=el('div','planning-results-bar'),count=el('p','planning-result-count');count.setAttribute('role','status');resultsBar.appendChild(count);
    var fit=el('button','planning-fit','Fit on map');fit.title='Fit all facilities matching these filters';fit.type='button';resultsBar.appendChild(fit);host.appendChild(resultsBar);
    var wrap=el('div','planning-table-wrap'),table=el('table','planning-table');table.setAttribute('aria-label',kind==='campaign'?'Campaign capacity overview':'Long-term capacity issues');
    var head=el('thead'),header=el('tr');(kind==='campaign'?['Facility name','Backlog','Final judgment','Action']:['SOC name','Gap (sqm)','Dock ratio','First overload','Action']).forEach(function(t){var th=el('th',null,t);th.scope='col';header.appendChild(th);});head.appendChild(header);table.appendChild(head);
    var body=el('tbody');table.appendChild(body);wrap.appendChild(table);host.appendChild(wrap);
    var empty=el('p','muted-note','No facilities match these filters.');host.appendChild(empty);
    var more=el('button','secondary-button');more.type='button';host.appendChild(more);
    host.appendChild(el('p','planning-note',kind==='campaign'?'Need input opens a response form. Responses are collected separately from the planning source. A filled source plan is displayed as reported.':'SOC gaps and dates come from each facility’s First Overcapacity fields. Blank dock ratios remain unavailable. Take action is reserved for a future update.'));
    var source=link(snapshot.source_url,'Open source worksheet ↗','planning-source');if(source)host.appendChild(source);
    host.appendChild(el('p','planning-note',fmt(snapshot.matched)+' mapped · '+fmt(snapshot.unmatched)+' without map locations · '+fmt(snapshot.ambiguous)+' ambiguous rows/locations skipped. Auto-check: 20 hours; failed checks retry after 5 minutes.'));
    var filtered=[];
    function render(){
      filtered=filterRows(rows,kind,state);body.replaceChildren();
      count.textContent=filtered.length+' '+(state.all?'SOCs':'flagged facilities')+' · '+Math.min(limit,filtered.length)+' shown';empty.hidden=filtered.length>0;
      fit.disabled=!filtered.some(function(r){return mapped(r,stations);});
      filtered.slice(0,limit).forEach(function(r){
        var tr=el('tr'),name=el('td'),canMap=mapped(r,stations),n=el(canMap?'button':'span','planning-facility',r.name);
        if(canMap){n.type='button';n.title='Show '+r.name+' and its network';n.addEventListener('click',function(){callbacks.onSelect(r.station_index);});}
        name.appendChild(n);if(!canMap)name.appendChild(el('small','planning-unmapped','No map location'));tr.appendChild(name);
        var gap=el('td','planning-number',kind==='campaign'?fmt(r.backlog):r.gap==null?'—':'+'+fmt(r.gap));tr.appendChild(gap);
        if(kind==='campaign'){
          var judgment=el('td'),badge=el('span','planning-judgment '+(r.judgment==='No Issue'?'safe':/staging.*sorting/i.test(r.judgment||'')?'critical':'attention'),r.judgment||'Unavailable');judgment.appendChild(badge);tr.appendChild(judgment);
        }else{
          tr.appendChild(el('td','planning-number',fmt(r.dock_ratio)));
          tr.appendChild(el('td',r.state==='safe'?'planning-safe':'',r.state==='safe'?'Safe in horizon':r.state==='issue'?month(r.overload_month):'Unavailable'));
        }
        var action=el('td'),a;
        if(kind==='campaign'&&r.plan){
          a=link(r.action_url,'View plan ↗','planning-action has-plan');
          if(a){a.title=r.plan;action.appendChild(a);}
        }else{
          a=el('button','planning-action',kind==='campaign'?'Need input':'Take action');a.type='button';
          if(kind==='campaign'){
            a.setAttribute('aria-label','Need input for '+r.name);
            a.addEventListener('click',function(){if(callbacks.onInput)callbacks.onInput(r.source_row);});
          }else a.title='Reserved for a future update';
          action.appendChild(a);
        }
        if(kind==='campaign'&&r.plan)action.appendChild(el('small','planning-plan',r.plan));tr.appendChild(action);body.appendChild(tr);
      });
      more.hidden=filtered.length<=limit;more.textContent='Show '+Math.min(10,Math.max(0,filtered.length-limit))+' more';
    }
    function update(){limit=10;render();}
    input.addEventListener('input',function(){state.search=input.value;update();});
    toggle.addEventListener('click',function(){state.all=!state.all;toggle.textContent=state.all?'Show issues only':'Show all SOCs';toggle.setAttribute('aria-pressed',String(state.all));update();});
    more.addEventListener('click',function(){limit+=10;render();});
    fit.addEventListener('click',function(){callbacks.onFit(filtered.filter(function(r){return mapped(r,stations);}),kind);});
    render();return {state:state,render:render};
  }
  root.SPXPlanning={mount:mount,filterRows:filterRows,mapped:mapped,month:month,link:link};
})(typeof window!=='undefined'?window:globalThis);
