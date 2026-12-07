(function(root){
  'use strict';
  var COLORS={light:'#77c8ef',moderate:'#3c91e6',heavy:'#9c78ed',storm:'#e39bdf',other:'#829ba9'};
  function el(tag,cls,text){var n=document.createElement(tag);if(cls)n.className=cls;if(text!=null)n.textContent=text;return n;}
  function category(desc){
    if(/petir|thunder/i.test(desc||''))return 'storm';
    if(/hujan\s+(sangat\s+)?lebat|heavy rain/i.test(desc||''))return 'heavy';
    if(/hujan\s+sedang|moderate rain/i.test(desc||''))return 'moderate';
    if(/hujan|rain|gerimis|drizzle/i.test(desc||''))return 'light';return 'other';
  }
  function time(value,zone){try{return new Intl.DateTimeFormat('en-GB',{timeZone:zone||'Asia/Jakarta',day:'2-digit',month:'short',hour:'2-digit',minute:'2-digit',hourCycle:'h23'}).format(new Date(value));}catch(e){return 'Unavailable';}}
  function future(row,now){return (row.periods||[]).filter(function(p){var t=Date.parse(p.valid_at);return Number.isFinite(t)&&t>=(now||Date.now());});}
  function at(row,valid,now){return future(row,now).find(function(p){return p.valid_at===valid;})||null;}
  function sourceLink(code,label){if(!/^\d{2}\.\d{2}\.\d{2}\.\d{4}$/.test(code||''))return null;var a=el('a',null,label);a.href='https://api.bmkg.go.id/publik/prakiraan-cuaca?adm4='+code;a.target='_blank';a.rel='noopener noreferrer';return a;}
  function readState(){try{return JSON.parse(sessionStorage.getItem('spx-general-forecast-ui'))||{};}catch(e){return {};}}
  function createBMKG(options){
    var host=options.host,map=options.map,L=options.L,payload=options.snapshot||{rows:[]},rows=payload.rows||[],state=readState(),markers=L.layerGroup().addTo(map),selected=null;
    var enabled=state.enabled!==false,rainOnly=state.rainOnly===true,valid=state.valid||'',selectedCode=payload.selection&&payload.selection.code||state.code||'',active=true;
    function save(){try{sessionStorage.setItem('spx-general-forecast-ui',JSON.stringify({enabled:enabled,rainOnly:rainOnly,valid:valid,code:selectedCode}));}catch(e){}}
    host.replaceChildren();var heading=el('div','section-heading');heading.appendChild(el('h2',null,'Prakiraan hujan'));heading.appendChild(el('p',null,'BMKG village forecasts · next 3 days'));host.appendChild(heading);
    host.appendChild(el('p','muted-note','Search for a facility below, or zoom in and load forecast points in the map area.'));
    var search=el('input','forecast-search');search.type='search';search.placeholder='Search a facility…';search.setAttribute('aria-label','Find a facility forecast');host.appendChild(search);
    var results=el('div','forecast-search-results');results.setAttribute('aria-label','Forecast facility matches');host.appendChild(results);
    var load=el('button','secondary-button','Load this map area');load.type='button';host.appendChild(load);
    var status=el('p','muted-note');status.setAttribute('role','status');status.textContent=payload.message||'Forecast locations load when requested.';host.appendChild(status);
    var controls=el('div','forecast-controls'),showLabel=el('label','layer-toggle'),show=el('input');show.type='checkbox';show.checked=enabled;showLabel.appendChild(el('span',null,'Show forecast points'));showLabel.appendChild(show);controls.appendChild(showLabel);
    var rainLabel=el('label','layer-toggle'),rain=el('input');rain.type='checkbox';rain.checked=rainOnly;rainLabel.appendChild(el('span',null,'Rain forecasts only'));rainLabel.appendChild(rain);controls.appendChild(rainLabel);
    var timeLabel=el('label','forecast-time-label','Forecast time · WIB'),times=el('select');times.setAttribute('aria-label','Forecast time in WIB');timeLabel.appendChild(times);controls.appendChild(timeLabel);host.appendChild(controls);
    var legend=el('div','forecast-legend');[['light','Light rain'],['moderate','Moderate'],['heavy','Heavy'],['storm','Thunderstorm'],['other','Other weather']].forEach(function(item){var label=el('span',null,item[1]);label.style.borderLeft='3px solid '+COLORS[item[0]];legend.appendChild(label);});host.appendChild(legend);
    var count=el('p','muted-note');host.appendChild(count);
    var picker=el('details','forecast-picker'),pickerTitle=el('summary'),locations=el('div','forecast-locations');picker.appendChild(pickerTitle);picker.appendChild(locations);host.appendChild(picker);
    var detail=el('section','forecast-detail');detail.setAttribute('aria-label','Selected village forecast');host.appendChild(detail);
    var note=el('details','settings-group');note.appendChild(el('summary',null,'Source and coverage'));
    note.appendChild(el('p','muted-note','Source: BMKG (Badan Meteorologi, Klimatologi, dan Geofisika). Weather conditions are forecast categories, not observed rainfall or confirmed delivery disruptions. Each point represents the named village; no weather surface is interpolated between points.'));
    note.appendChild(el('p','muted-note','An area request samples up to 12 village centers. A facility lookup uses the nearest available village center within 25 km, with distance shown. This does not establish that the facility is inside that village.'));
    note.appendChild(el('p','muted-note','Forecasts are cached for 6 hours; failures retry after 5 minutes. Village lookup: rafiyq/wilayah v0.6.2 (Kemendagri/BIG-derived centers, MIT); some locations use district-center fallbacks.'));
    var docs=el('a',null,'BMKG open-data documentation ↗');docs.href='https://data.bmkg.go.id/prakiraan-cuaca/';docs.target='_blank';docs.rel='noopener noreferrer';note.appendChild(docs);host.appendChild(note);
    function request(event){load.disabled=true;status.textContent='Loading BMKG forecasts…';options.onRequest(event);}
    function facility(i){if(Number.isInteger(i)&&options.stations[i]){options.onActivate();request({type:'forecast_facility',station_index:i});}}
    search.addEventListener('input',function(){results.replaceChildren();var q=search.value.trim().toLowerCase();if(q.length<2)return;
      options.stations.map(function(s,i){return{s:s,i:i};}).filter(function(x){return x.s[0].toLowerCase().includes(q);}).slice(0,6).forEach(function(x){
        var b=el('button',null,x.s[0]);b.type='button';b.addEventListener('click',function(){search.value=x.s[0];results.replaceChildren();facility(x.i);});results.appendChild(b);
      });
    });
    load.addEventListener('click',function(){var b=map.getBounds();var bounds=[b.getSouth(),b.getWest(),b.getNorth(),b.getEast()];
      if(bounds[2]-bounds[0]>5||bounds[3]-bounds[1]>8){status.textContent='Zoom in to an island or local area, then load the forecasts.';return;}
      request({type:'forecast_area',bounds:bounds});
    });
    function drawDetail(row){
      detail.replaceChildren();selected=row;if(!row)return;
      selectedCode=row.code;save();detail.appendChild(el('h3',null,row.village||row.code));detail.appendChild(el('p','muted-note',[row.district,row.city,row.province].filter(Boolean).join(', ')));
      var sel=payload.selection||{};
      if(sel.facility&&sel.code===row.code&&Number.isFinite(sel.distance_km))detail.appendChild(el('p','forecast-match',sel.facility+' → '+Number(sel.distance_km).toFixed(1)+' km to this forecast point. Nearest village center; not a facility-specific prediction.'));
      if(row.issued_at)detail.appendChild(el('p','forecast-stamp','BMKG issued '+time(row.issued_at)+' WIB · Fetched '+time(row.fetched_at)+' WIB'));
      if(row.status!=='ok')detail.appendChild(el('p','forecast-warning',(row.status==='cached'?'Cached forecast. ':'')+(row.message||'Forecast unavailable.')));
      var periods=future(row),zone=row.timezone||'Asia/Jakarta',suffix={'Asia/Jakarta':'WIB','Asia/Makassar':'WITA','Asia/Jayapura':'WIT'}[zone]||'local';
      if(!periods.length){detail.appendChild(el('p','forecast-warning','No unexpired forecast periods are available. Load this location again to check BMKG.'));return;}
      detail.appendChild(el('p','forecast-stamp','Village times below: '+suffix));
      var table=el('table','forecast-table'),thead=el('thead'),tr=el('tr');['Time','BMKG condition','°C'].forEach(function(t){var th=el('th',null,t);th.scope='col';tr.appendChild(th);});thead.appendChild(tr);table.appendChild(thead);
      var body=el('tbody');periods.forEach(function(p){var r=el('tr');r.appendChild(el('td',null,time(p.valid_at,zone)));r.appendChild(el('td',null,p.condition));r.appendChild(el('td',null,p.temperature_c==null?'—':String(p.temperature_c)));body.appendChild(r);});table.appendChild(body);detail.appendChild(table);
      var a=sourceLink(row.code,'Open BMKG forecast data ↗');if(a)detail.appendChild(a);
    }
    function render(){
      var allTimes=Array.from(new Set(rows.flatMap(function(r){return future(r).map(function(p){return p.valid_at;});}))).sort();
      if(!allTimes.includes(valid))valid=allTimes[0]||'';times.replaceChildren();
      allTimes.forEach(function(v){var o=el('option',null,time(v)+' WIB');o.value=v;times.appendChild(o);});times.value=valid;times.disabled=!allTimes.length;controls.hidden=!rows.length;legend.hidden=!rows.length;
      markers.clearLayers();locations.replaceChildren();var shown=0;
      picker.hidden=rows.length<2;pickerTitle.textContent='Choose forecast village ('+rows.length+')';
      rows.forEach(function(row){var p=at(row,valid),cat=category(p&&p.condition),usable=p&&Number.isFinite(row.lat)&&Number.isFinite(row.lon);
        var button=el('button','forecast-location',row.village||row.code);button.type='button';button.appendChild(el('small',null,p?p.condition:row.message||'No forecast at this time'));button.addEventListener('click',function(){drawDetail(row);picker.open=false;if(usable)map.setView([row.lat,row.lon],Math.max(map.getZoom(),10));});locations.appendChild(button);
        if(!active||!enabled||!usable||(rainOnly&&cat==='other'))return;
        shown++;var tooltip=el('span',null,(row.village||row.code)+' · '+p.condition+' · '+time(valid)+' WIB');
        L.circleMarker([row.lat,row.lon],{radius:9,color:COLORS[cat],weight:2,fillColor:COLORS[cat],fillOpacity:.65,dashArray:row.status==='ok'?null:'3 3',bubblingMouseEvents:false}).bindTooltip(tooltip).on('click',function(){options.onActivate();drawDetail(row);}).addTo(markers);
      });
      count.textContent=rows.length?shown+' forecast points shown · '+rows.length+' requested locations. '+(rainOnly?'Other weather is hidden.':''):'No locations loaded yet.';
      if(!selected&&rows.length)drawDetail(rows.find(function(r){return r.code===selectedCode;})||rows[0]);
      save();
    }
    show.addEventListener('change',function(){enabled=show.checked;render();});rain.addEventListener('change',function(){rainOnly=rain.checked;render();});times.addEventListener('change',function(){valid=times.value;render();});
    render();var expiry=setInterval(function(){render();if(selected)drawDetail(selected);},60000);
    return {facility:facility,render:render,setActive:function(value){active=value;render();},destroy:function(){clearInterval(expiry);markers.clearLayers();}};
  }
  function create(options){
    var host=options.host;host.replaceChildren();
    var label=el('label','forecast-time-label','Forecast source'),choice=el('select');choice.setAttribute('aria-label','Forecast source');
    [['rainfall','14-day rainfall · ECMWF'],['bmkg','3-day village weather · BMKG']].forEach(function(item){var option=el('option',null,item[1]);option.value=item[0];choice.appendChild(option);});label.appendChild(choice);host.appendChild(label);
    var modelHost=el('div'),bmkgHost=el('div');host.appendChild(modelHost);host.appendChild(bmkgHost);
    var bmkg=createBMKG(Object.assign({},options,{host:bmkgHost}));
    var rainfall=SPX14Rainfall.create(Object.assign({},options,{host:modelHost,snapshot:options.rainfall}));
    function switchSource(value){choice.value=value;modelHost.hidden=value!=='rainfall';bmkgHost.hidden=value!=='bmkg';bmkg.setActive(value==='bmkg');rainfall.setActive(value==='rainfall');try{sessionStorage.setItem('spx-forecast-source',value);}catch(e){}}
    var initial='rainfall';try{initial=sessionStorage.getItem('spx-forecast-source')||initial;}catch(e){}switchSource(initial==='bmkg'?'bmkg':'rainfall');
    choice.addEventListener('change',function(){switchSource(choice.value);});
    return {facility:function(i){switchSource('bmkg');bmkg.facility(i);},rainfallFacility:function(i){switchSource('rainfall');rainfall.facility(i);},render:function(){bmkg.render();},destroy:function(){bmkg.destroy();rainfall.destroy();}};
  }
  root.SPXForecast={create:create,category:category,future:future,at:at,time:time,sourceLink:sourceLink};
})(typeof window!=='undefined'?window:globalThis);
