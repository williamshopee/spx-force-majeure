const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const context={Intl,Date,Map};vm.createContext(context);vm.runInContext(fs.readFileSync('rainfall14.js','utf8'),context);
const api=context.SPX14Rainfall,grid={north:6.5,west:94,step:.25,rows:73,cols:191};
for(const [lat,lon] of [[-6.16,106.93],[-2.54,140.7],[-8.65,115.22]]){
 const cell=api.cellFor(grid,lat,lon);assert(cell);assert(Math.abs(cell.lat-lat)<=.125);assert(Math.abs(cell.lon-lon)<=.125);
 assert.equal(api.cellAt(grid,cell.index).lat,cell.lat);assert.equal(api.cellAt(grid,cell.index).lon,cell.lon);
}
assert.equal(api.cellFor(grid,-6,150),null);assert.equal(api.cellFor(grid,NaN,106),null);
assert.equal(api.cellAt(grid,-1),null);assert.equal(api.cellAt(grid,13943),null);
assert.equal(api.valueAt({mm:[0,null,undefined,NaN,'25',25]},0),0);
for(const i of [1,2,3,4])assert.equal(api.valueAt({mm:[0,null,undefined,NaN,'25',25]},i),null);
assert.equal(api.valueAt({mm:[0,null,undefined,NaN,'25',25]},5),25);
const available=api.periods({periods:[{end:'2026-12-07T00:00:00Z'},{end:'2026-12-08T00:00:00Z'}]},Date.parse('2026-12-07T12:00:00Z'));
assert.equal(available.length,1);assert.equal(api.date('2026-12-08T00:00:00Z'),'08 Dec');
assert.notEqual(api.color(0),api.color(50));assert.equal(api.color(100),api.color(200));
console.log('14-day rainfall: Indonesia grid lookup, null versus zero, expired windows and color bins passed.');
