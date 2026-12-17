function recommendationUrl(value){
 if(typeof value!=='string')return null;
 try{
  const url=new URL(value);
  return ['https:','http:'].includes(url.protocol)&&!url.username&&!url.password?url.href:null;
 }catch{return null;}
}

function recommendationLink(label,value){
 const url=recommendationUrl(value);
 if(!url)return null;
 const link=document.createElement('a');
 link.textContent=label;
 link.href=url;
 link.target='_blank';
 link.rel='noopener noreferrer';
 return link;
}

function recommendationDate(value){
 return typeof value==='string'&&Number.isFinite(Companion.day(value))?value:null;
}

function renderPlaceCards(places){
 const cards=places.filter(place=>place&&typeof place.id==='string'&&
  Object.hasOwn(DESTINATIONS,place.city)&&['attraction','restaurant'].includes(place.kind)&&
  typeof place.name==='string'&&place.name.trim()&&typeof place.summary==='string'
 ).slice(0,3);
 if(!cards.length)return [];
 const section=document.createElement('section');
 section.className='recommendations';
 section.setAttribute('aria-label','Рекомендации');
 for(const place of cards){
  const card=document.createElement('article');
  card.className='recommendation';
  const heading=document.createElement('h3');
  heading.textContent=place.name;
  const summary=document.createElement('p');
  summary.textContent=place.summary;
  card.append(heading,summary);
  if(typeof place.address==='string'&&place.address.trim()){
   const address=document.createElement('p');
   address.textContent=place.address;
   card.append(address);
  }
  if(Number.isFinite(place.distance_m)&&place.distance_m>=0){
   const distance=document.createElement('p');
   distance.textContent=Math.round(place.distance_m)+' м по прямой';
   card.append(distance);
  }
  const visit=place.visit;
  const date=recommendationDate(visit?.date);
  const schedule=recommendationUrl(visit?.source_url);
  const checked=typeof visit?.checked_at==='string'&&Number.isFinite(Date.parse(visit.checked_at));
  const status=date&&schedule&&checked&&['open','closed'].includes(visit.status)?visit.status:'unknown';
  const availability=document.createElement('p');
  availability.className='recommendation-status';
  const formatted=date?date.split('-').reverse().join('.'):'';
  availability.textContent=status==='open'?'Открыто '+formatted:status==='closed'?'Закрыто '+formatted:
   formatted?'Часы работы на '+formatted+' не подтверждены':'Часы работы не подтверждены';
  card.append(availability);

  const links=document.createElement('div');
  links.className='recommendation-links';
  const catalog=[...createPlan(place.city,3,'active').flat(),verifiedStops[place.city]];
  const mapped=place.kind==='attraction'
   ?catalog.find(item=>item&&item.id===(place.catalog_id??place.id))
   :null;
  if(mapped&&place.city===state.city)card.append(wantButton({...mapped,city:place.city}));
  const map=Number.isFinite(place.lat)&&Math.abs(place.lat)<=90&&Number.isFinite(place.lon)&&Math.abs(place.lon)<=180
   ?'https://www.openstreetmap.org/?mlat='+place.lat+'&mlon='+place.lon+'#map=17/'+place.lat+'/'+place.lon:null;
  for(const [label,url] of [
   ['Официальный сайт',place.official_url],['Карта',map],
   ['Билетная касса',place.ticket_url|| (mapped&&TravelTools.ticket(mapped))]
  ]){
   const link=recommendationLink(label,url);
   if(!link)continue;
   links.append(link);
   if(label==='Билетная касса'&&mapped&&date&&place.city===state.city){
    const day=state.plan.findIndex(stops=>stops.some(item=>item.id===mapped.id));
    const time=day>=0&&routeDayKey(day)===date?scheduleDay(day).find(item=>item.place.id===mapped.id)?.start:null;
    showCruiseAvailability(link,mapped,date,time,ticketParty());
   }
  }
  if(links.childElementCount)card.append(links);

  const details=document.createElement('details');
  const label=document.createElement('summary');
  label.textContent='Источники';
  details.append(label);
  if(schedule){
   const caption=checked?'Расписание · проверено '+new Date(visit.checked_at).toLocaleString('ru-RU'):'Расписание';
   details.append(recommendationLink(caption,schedule));
  }
  for(const source of Array.isArray(place.sources)?place.sources:[]){
   const date=typeof source?.checked_at==='string'&&Number.isFinite(Date.parse(source.checked_at))?new Date(source.checked_at).toLocaleString('ru-RU'):null;
   const title=source?.title||source?.id||'Источник';
   const link=recommendationLink(date?title+' · проверено '+date:title,source?.url);
   if(link)details.append(link);
  }
  if(details.childElementCount>1)card.append(details);

  const reason=place.city!==state.city?'Место в другом городе.':!mapped?'Для этого места доступны справочные ссылки.':
   state.plan.flat().some(item=>item.id===mapped.id)?'Уже в маршруте.':status==='closed'?'На указанную дату место закрыто.':
   requiresVerifiedTickets(state)&&!mapped.free?'Для этой остановки нужен подтверждённый слот в маршруте.':'';
  const tripDays=Array.from({length:state.days},(_,day)=>day);
  const matching=date&&state.dates?.start?tripDays.filter(day=>routeDayKey(day)===date):tripDays;
  if(reason||!matching.length){
   const note=document.createElement('p');
   note.textContent=reason||'Дата карточки за пределами поездки.';
   card.append(note);
  }else{
   const add=document.createElement('button');
   add.type='button';
   add.className='secondary';
   add.textContent=matching.length===1?'В маршрут · день '+(matching[0]+1):'В маршрут';
   const trip=state;
   add.onclick=()=>{
    if(busy||state!==trip)return;
    const apply=day=>{
     if(busy||state!==trip||state.plan.flat().some(item=>item.id===mapped.id))return;
     const stop={...mapped,city:place.city,pinned:true};
     const existing=state.plan.length>0;
     const plan=existing?state.plan:Array.from({length:state.days},()=>[]);
     const stops=[...plan[day],stop];
     if(TravelTools.daySchedule(stops,state.startTimes?.[day]).some(item=>item.missedBooking||item.endsNextDay)){
      toast('Выберите другой день. Остановка не помещается в расписание.');
      return;
     }
     plan[day]=stops;
     if(!existing)rebuild(plan);
     state.day=day;
     state.ticketCheck=null;
     renderChat();
     renderRoute();
     save();
     toast('Добавлено в маршрут · день '+(day+1));
     if(!existing){location.hash='route';navigate();}
     else input.focus();
    };
    if(matching.length===1){apply(matching[0]);return;}
    const dialog=$('recommendation-day-dialog');
    const choices=$('recommendation-days');
    dialog.querySelector('p').textContent=place.name;
    choices.replaceChildren(...matching.map(day=>{
     const choose=document.createElement('button');
     choose.type='button';
     choose.className='secondary';
     choose.textContent='День '+(day+1)+(routeDate(day)?' · '+routeDate(day):'');
     choose.onclick=()=>{dialog.close();apply(day);};
     return choose;
    }));
    dialog.showModal();
    choices.firstElementChild.focus();
   };
   card.append(add);
  }
  section.append(card);
 }
 return [section];
}
