(function(root){
  'use strict';
  var SOURCE='https://www.ecmwf.int/en/forecasts/datasets/open-data';
  function el(tag,cls,text){var n=document.createElement(tag);if(cls)n.className=cls;if(text!=null)n.textContent=text;return n;}
  function cellFor(grid,lat,lon){
    if(!grid||!Number.isFinite(lat)||!Number.isFinite(lon)||lat>grid.north||lat<grid.north-(grid.rows-1)*grid.step||lon<grid.west||lon>grid.west+(grid.cols-1)*grid.step)return null;
    var row=Math.round((grid.north-lat)/grid.step),col=Math.round((lon-grid.west)/grid.step);
    return {index:row*grid.cols+col,lat:grid.north-row*grid.step,lon:grid.west+col*grid.step};
  }
  function cellAt(grid,index){if(!grid||!Number.isInteger(index)||index<0||index>=grid.rows*grid.cols)return null;return {index:index,lat:grid.north-Math.floor(index/grid.cols)*grid.step,lon:grid.west+(index%grid.cols)*grid.step};}
  function valueAt(period,index){var v=period&&period.mm&&period.mm[index];return typeof v==='number'&&Number.isFinite(v)&&v>=0?v:null;}
  function periods(data,now){return (data.periods||[]).filter(function(p){return Date.parse(p.end)>(now||Date.now());});}
  function date(value){return new Intl.DateTimeFormat('en-GB',{timeZone:'UTC',day:'2-digit',month:'short'}).format(new Date(value));}
  function stamp(value){if(!value)return 'Unavailable';try{return new Intl.DateTimeFormat('en-GB',{timeZone:'Asia/Jakarta',day:'2-digit',month:'short',hour:'2-digit',minute:'2-digit',hourCycle:'h23'}).format(new Date(value))+' WIB';}catch(e){return 'Unavailable';}}
  function color(mm){if(mm==null)return '#8192a2';if(mm>=100)return '#db7da9';if(mm>=50)return '#a18bdf';if(mm>=25)return '#669ee8';if(mm>=10)return '#62bfdb';if(mm>=1)return '#8bcfc3';return '#8b9da9';}
  function km(a,b){var p=Math.PI/180,dl=(a[1]-b[1])*p,dp=(a[0]-b[0])*p,h=Math.sin(dp/2)**2+Math.cos(a[0]*p)*Math.cos(b[0]*p)*Math.sin(dl/2)**2;return 12742*Math.asin(Math.sqrt(Math.min(1,h)));}
  function create(options){
    var host=options.host,map=options.map,L=options.L,data=options.snapshot||{},grid=data.grid,active=false,layer=L.layerGroup().addTo(map),saved={};
    try{saved=JSON.parse(sessionStorage.getItem('spx-rainfall14-ui'))||{};}catch(e){}
    var selected=null,valid=saved.valid||'',cells=[],show=saved.show!==false,popup=null,popupCell=null;
    // Keep forecast points above the facility canvas so their click targets stay usable.
    if(!map.getPane('rainfallForecast'))map.createPane('rainfallForecast').style.zIndex=450;
    var renderer=L.svg({pane:'rainfallForecast'});
    host.replaceChildren();var header=el('div','section-heading');header.appendChild(el('h2',null,'14-day rainfall outlook'));header.appendChild(el('p',null,'ECMWF IFS · Indonesia · mm / 24 hours'));host.appendChild(header);
    var status=el('p','forecast-stamp');status.setAttribute('role','status');host.appendChild(status);
    var warning=el('p','forecast-warning');host.appendChild(warning);
    host.appendChild(el('p','muted-note','Search a facility or show rainfall in this map area. Click a rainfall point to see its total in mm.'));
    var search=el('input','forecast-search');search.type='search';search.placeholder='Search a facility…';search.setAttribute('aria-label','Find a facility rainfall outlook');host.appendChild(search);
    var results=el('div','forecast-search-results');results.setAttribute('aria-label','Rainfall facility matches');host.appendChild(results);
    var area=el('button','secondary-button','Show rainfall in this map area');area.type='button';host.appendChild(area);
    var showLabel=el('label','layer-toggle'),toggle=el('input');toggle.type='checkbox';toggle.checked=show;showLabel.appendChild(el('span',null,'Show rainfall points'));showLabel.appendChild(toggle);host.appendChild(showLabel);
    var timeLabel=el('label','forecast-time-label','24-hour period starting'),times=el('select');times.setAttribute('aria-label','Rainfall forecast day');timeLabel.appendChild(times);host.appendChild(timeLabel);
    host.appendChild(el('p','forecast-stamp','Daily window: 07:00–07:00 WIB · 08:00–08:00 WITA · 09:00–09:00 WIT. Dates below name the start of each window.'));
    var legend=el('div','forecast-legend');[[0,'<1'],[1,'1–<10'],[10,'10–<25'],[25,'25–<50'],[50,'50–<100'],[100,'100+ mm']].forEach(function(item){var n=el('span',null,item[1]);n.style.borderLeft='3px solid '+color(item[0]);legend.appendChild(n);});host.appendChild(legend);
    var count=el('p','muted-note');host.appendChild(count);
    var detail=el('section','forecast-detail');detail.setAttribute('aria-label','Selected 14-day rainfall outlook');host.appendChild(detail);
    var coverage=el('details','settings-group');coverage.appendChild(el('summary',null,'Source and coverage'));
    coverage.appendChild(el('p','muted-note','Source: ECMWF IFS control forecast, open data, CC BY 4.0. This app converts cumulative precipitation in metres into 24-hour totals in millimetres. Values describe a 0.25° model grid (about 28 km spacing near the equator), not measured rain at a building. Grid cells can extend across coasts.'));
    coverage.appendChild(el('p','muted-note','The scheduled job checks hourly for a new complete 00/12 UTC long-range run, allowing nine hours for publication. Normally two new runs per day. Failed checks retain the previous issue time and show a cached warning. Expired windows are removed. Week two is a planning outlook. These values are separate from BMKG forecasts, official warnings and confirmed facility impacts.'));
    coverage.appendChild(el('p','muted-note','Area display samples at most 350 unique model cells near mapped Indonesian facilities. Unsampled cells and places without a facility marker remain outside this display. Color bands show rainfall amounts, not HSE action thresholds or flood probability.'));
    var link=el('a',null,'ECMWF open data and attribution ↗');link.href=SOURCE;link.target='_blank';link.rel='noopener noreferrer';coverage.appendChild(link);host.appendChild(coverage);
    function save(){try{sessionStorage.setItem('spx-rainfall14-ui',JSON.stringify({valid:valid,show:show,cell:selected&&selected.cell.index,station:selected&&selected.station,stationName:selected&&selected.station!=null?options.stations[selected.station][0]:null}));}catch(e){}}
    function choose(cell,station){if(!cell)return;selected={cell:cell,station:station==null?null:station};save();render();}
    function closePopup(){if(popup){var previous=popup;popup=null;popupCell=null;previous.remove();}}
    function popupContent(cell,p){
      var box=el('div','rainfall-popup-content'),v=valueAt(p,cell.index);
      box.appendChild(el('h3',null,'Rainfall forecast'));
      box.appendChild(el('p','rainfall-value',v==null?'Rainfall unavailable':v.toFixed(1)+' mm / 24 h'));
      box.appendChild(el('p',null,date(p.start)+' 07:00 → '+date(p.end)+' 07:00 WIB'));
      box.appendChild(el('p','forecast-stamp','08:00–08:00 WITA · 09:00–09:00 WIT'));
      box.appendChild(el('p','forecast-stamp','Grid center '+cell.lat.toFixed(2)+', '+cell.lon.toFixed(2)));
      box.appendChild(el('p','forecast-stamp','ECMWF IFS · Issued '+stamp(data.issued_at)));
      if((Date.parse(p.end)-Date.parse(data.issued_at))/86400000>7)box.appendChild(el('p','forecast-stamp','Week 2 planning outlook'));
      box.appendChild(el('p','forecast-stamp','Model estimate for a 0.25° grid cell.'));
      var source=el('a',null,'ECMWF source ↗');source.href=SOURCE;source.target='_blank';source.rel='noopener noreferrer';source.style.color='#8bcbe5';box.appendChild(source);
      return box;
    }
    function openPopup(cell){
      var p=periods(data).find(function(p){return p.start===valid;});if(!p||valueAt(p,cell.index)==null)return;
      closePopup();popupCell=cell;
      var item=L.popup({maxWidth:280,minWidth:210,className:'rainfall-popup'}).setLatLng([cell.lat,cell.lon]).setContent(popupContent(cell,p));
      popup=item;item.on('remove',function(){if(popup===item){popup=null;popupCell=null;}});item.openOn(map);
    }
    function facility(i){var s=options.stations[i];if(!s)return;options.onActivate();search.value=s[0];results.replaceChildren();var cell=cellFor(grid,s[1],s[2]);
      if(!cell){count.textContent='No usable Indonesia rainfall grid is available for this facility.';return;}
      map.setView([s[1],s[2]],10,{animate:false});choose(cell,i);
    }
    search.addEventListener('input',function(){results.replaceChildren();var q=search.value.trim().toLowerCase();if(q.length<2)return;
      options.stations.map(function(s,i){return{s:s,i:i};}).filter(function(x){return x.s[0].toLowerCase().includes(q);}).slice(0,6).forEach(function(x){var b=el('button',null,x.s[0]);b.type='button';b.addEventListener('click',function(){facility(x.i);});results.appendChild(b);});
    });
    area.addEventListener('click',function(){var bounds=map.getBounds(),unique=new Map();options.stations.forEach(function(s){if(!bounds.contains([s[1],s[2]]))return;var cell=cellFor(grid,s[1],s[2]);if(cell)unique.set(cell.index,cell);});
      var all=Array.from(unique.values()).sort(function(a,b){return a.index-b.index;});cells=all.length<=350?all:Array.from({length:350},function(_,i){return all[Math.floor(i*all.length/350)];});
      count.dataset.total=String(all.length);render();if(!all.length)count.textContent='No mapped Indonesian facilities with forecast cells in this area. Move the map or search a facility.';
    });
    function drawDetail(available){detail.replaceChildren();if(!selected){detail.appendChild(el('p','muted-note','Choose a facility or a rainfall point to see its daily outlook.'));return;}
      var s=selected.station==null?null:options.stations[selected.station],cell=selected.cell;
      detail.appendChild(el('h3',null,s?s[0]:'Selected model cell'));
      detail.appendChild(el('p','forecast-stamp','Grid center '+cell.lat.toFixed(2)+', '+cell.lon.toFixed(2)+(s?' · '+km([s[1],s[2]],[cell.lat,cell.lon]).toFixed(1)+' km from facility':'')));
      var p=available.find(function(p){return p.start===valid;}),v=valueAt(p,cell.index);
      detail.appendChild(el('p','rainfall-value',v==null?'Rainfall unavailable':v.toFixed(1)+' mm / 24 h'));
      if(p){detail.appendChild(el('p','forecast-stamp',date(p.start)+' → '+date(p.end)+' · '+(Date.parse(p.start)<Date.now()?'Current window is in progress.':'Forecast window.')));}
      var table=el('table','forecast-table'),thead=el('thead'),tr=el('tr');['Window starts','mm / 24h','Lead'].forEach(function(t){var th=el('th',null,t);th.scope='col';tr.appendChild(th);});thead.appendChild(tr);table.appendChild(thead);
      var body=el('tbody');available.forEach(function(p){var row=el('tr'),mm=valueAt(p,cell.index),later=(Date.parse(p.end)-Date.parse(data.issued_at))/86400000>7;row.className=p.start===valid?'rainfall-selected':'';
        var td=el('td'),b=el('button','rainfall-day-button',date(p.start));b.type='button';b.setAttribute('aria-label','Show rainfall for '+date(p.start));b.addEventListener('click',function(){valid=p.start;render();});td.appendChild(b);row.appendChild(td);row.appendChild(el('td',null,mm==null?'—':mm.toFixed(1)));row.appendChild(el('td',null,later?'Week 2 outlook':'Shorter range'));body.appendChild(row);
      });table.appendChild(body);detail.appendChild(table);detail.appendChild(el('p','muted-note','Model estimates support planning. Rainfall alone does not confirm flooding or a delivery disruption.'));
    }
    function render(){
      var available=periods(data);if(!available.some(function(p){return p.start===valid;}))valid=available.length?available[0].start:'';
      times.replaceChildren();available.forEach(function(p){var opt=el('option',null,date(p.start)+' · 07:00 WIB');opt.value=p.start;times.appendChild(opt);});times.value=valid;times.disabled=!available.length;area.disabled=!available.length;
      status.textContent=data.issued_at?'Model issued '+stamp(data.issued_at)+' · Processed '+stamp(data.generated_at)+' · '+available.length+' daily windows available.':'14-day source unavailable.';
      var overdue=data.issued_at&&Date.now()-Date.parse(data.issued_at)>30*3600000;
      warning.textContent=(data.message||'')+(overdue&&!/overdue/.test(data.message||'')?' Forecast update is overdue.':'')+(!available.length?' No unexpired rainfall periods are available.':'');warning.hidden=!warning.textContent.trim();
      layer.clearLayers();var p=available.find(function(p){return p.start===valid;}),display=new Map(cells.map(function(c){return[c.index,c];}));if(selected)display.set(selected.cell.index,selected.cell);
      var drawn=0;if(active&&show&&p)display.forEach(function(cell){var v=valueAt(p,cell.index);if(v==null)return;drawn++;
        var tip=el('span',null,date(p.start)+' · '+v.toFixed(1)+' mm /24h · ECMWF model cell');
        function inspect(){marker.closeTooltip();options.onActivate();choose(cell,null);openPopup(cell);}
        var marker=L.circleMarker([cell.lat,cell.lon],{pane:'rainfallForecast',renderer:renderer,radius:selected&&cell.index===selected.cell.index?11:7,color:color(v),weight:2,fillColor:color(v),fillOpacity:.7,bubblingMouseEvents:false}).bindTooltip(tip).on('click',inspect);
        marker.on('add',function(){var path=marker.getElement();if(!path)return;path.setAttribute('role','button');path.setAttribute('tabindex','0');path.setAttribute('aria-label','Rainfall '+cell.lat.toFixed(2)+', '+cell.lon.toFixed(2)+' · '+date(p.start)+' · '+v.toFixed(1)+' mm / 24 h');path.addEventListener('keydown',function(event){if(event.key==='Enter'||event.key===' '){event.preventDefault();inspect();}});});
        marker.addTo(layer);
      });
      count.textContent=cells.length?drawn+' model cells shown · '+cells.length+' sampled of '+(count.dataset.total||cells.length)+' facility-area cells.':selected?(drawn?'Selected facility model cell shown.':'Rainfall point is hidden or unavailable.'):'No model points loaded yet.';
      if(popup){if(!active||!show||!p||valueAt(p,popupCell.index)==null)closePopup();else popup.setContent(popupContent(popupCell,p));}
      drawDetail(available);save();
    }
    toggle.addEventListener('change',function(){show=toggle.checked;render();});times.addEventListener('change',function(){valid=times.value;render();});
    if(Number.isInteger(saved.station)&&options.stations[saved.station]&&options.stations[saved.station][0]===saved.stationName){var s=options.stations[saved.station];var c=cellFor(grid,s[1],s[2]);if(c){selected={cell:c,station:saved.station};search.value=s[0];}}
    else if(Number.isInteger(saved.cell)){var c=cellAt(grid,saved.cell);if(c)selected={cell:c,station:null};}
    render();var timer=setInterval(render,60000);
    return {facility:facility,setActive:function(value){active=value;render();},destroy:function(){clearInterval(timer);closePopup();layer.clearLayers();}};
  }
  root.SPX14Rainfall={create:create,cellFor:cellFor,cellAt:cellAt,valueAt:valueAt,periods:periods,color:color,date:date};
})(typeof window!=='undefined'?window:globalThis);
