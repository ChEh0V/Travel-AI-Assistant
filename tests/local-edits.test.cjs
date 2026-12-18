const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs'),vm=require('node:vm');
const api={};
vm.runInNewContext(fs.readFileSync(require.resolve('../app/planner.js'),'utf8'),api);
const trip={city:'rome',days:2,plan:[[],[]],pace:'balanced'};
test('добавление одного дня в активной поездке',()=>{
 assert.equal(api.routeEdit('Добавь ещё один день',trip).days,3);
 assert.equal(api.routeEdit('Добавь ещё один день',{...trip,plan:[]}),null);
});
test('пожелания с городом и продолжения',()=>{
 assert.equal(api.routeEdit('Хочу в Рим на 2 дня без музеев',{...trip,plan:[]}).walks,true);
 assert.equal(api.routeEdit('А теперь без музеев',trip).walks,true);
 assert.equal(api.routeEdit('Сделай всё бесплатным',trip).free,true);
 assert.equal(api.routeEdit('Сделай маршрут поспокойнее',trip).slow,true);
 assert.equal(api.routeEdit('Где поесть бесплатно?',trip),null);
});
for(const city of ['rome','vienna','lisbon','paris','barcelona','prague']){
 test(city+' — фильтры, темп, дубли и закрепление',()=>{
  const fixed={pinned:true,free:false,name:'Музей',id:'pin'};
  const plan=api.constrainedPlan({...trip,city,days:3,freeOnly:true,avoidMuseums:true,pace:'slow'},[[],[fixed]],[]);
  assert.equal(plan[1][0],fixed);
  assert.ok(plan.every(day=>day.length>0&&day.length<=2));
  assert.ok(plan.flat().every(p=>p===fixed||p.free&&!/музе|лувр|галере|бельведер/i.test(p.name)));
  assert.equal(new Set(plan.flat().map(p=>p.id)).size,plan.flat().length);
 });
}

test('третий день без повторов при исчерпанном каталоге',()=>{
 const stop={name:'Парк',free:true},fixed={name:'Площадь',free:true,pinned:true};
 const before=[[fixed,stop],[{name:'Набережная',free:true}]];
 const after=api.extendDays(before,[],{freeOnly:true});
 assert.equal(after.plan[0][0],fixed);
 assert.equal(after.plan[2][0],stop);
 assert.equal(after.plan.flat().length,3);
 assert.equal(before[0].length,2);
 assert.match(after.moved,/Парк/);
});
test('нет свободных мест — не переносить бронь и не добавлять пустой день',()=>{
 assert.equal(api.extendDays([[{free:true,pinned:true},{free:true,booking:{}}],[{free:true}]],[],{}),null);
});
