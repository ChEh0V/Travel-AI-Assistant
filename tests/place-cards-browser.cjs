const assert = require('node:assert/strict');
const path = require('node:path');
const { chromium } = require('playwright');

const source = {id:'VIE-test',title:'Справка площадки',url:'https://example.test/visit',checked_at:null};
const attraction = {
 id:'vienna-3',city:'vienna',kind:'attraction',name:'Бельведер',
 summary:'Фикстура проверяемого описания',address:'Prinz Eugen-Straße 27',lat:48.19,lon:16.38,
 official_url:'https://example.test/belvedere',ticket_url:'https://example.test/tickets',
 visit:{date:'2030-07-12',status:'open',checked_at:'2030-07-11T09:00:00Z',source_url:source.url},sources:[source]
};
const restaurant = {
 ...attraction,id:'restaurant-fixture',kind:'restaurant',name:'Ресторан рядом',summary:'Австрийская кухня',
 ticket_url:null,official_url:'javascript:alert(1)',distance_m:126,visit:{date:null,status:'unknown',checked_at:null,source_url:null}
};

(async()=>{
 const browser=await chromium.launch(process.env.PLAYWRIGHT_EXECUTABLE_PATH?{executablePath:process.env.PLAYWRIGHT_EXECUTABLE_PATH}:{});
 try{
  const page=await browser.newPage();
  const base='http://poputchik.test';
  let release, reached;
  const held=new Promise(resolve=>{release=resolve;});
  const started=new Promise(resolve=>{reached=resolve;});
  const errors=[];
  page.on('pageerror',error=>errors.push(error.message));
  await page.route('**/*',async route=>{
   const url=new URL(route.request().url());
   if(url.origin!==base)return route.abort();
   if(url.pathname==='/api/intent')return route.fulfill({json:{intent:'lookup',query:'Переписанный вопрос'}});
   if(url.pathname==='/api/chat'){
    const request=route.request().postDataJSON();
    const question=request.messages.at(-1).content;
    if(question==='Задержанный ответ'){reached();await held;}
    if(question==='Ошибка источника')return route.fulfill({status:503,body:'Unavailable'});
    if(question==='Старый формат')return route.fulfill({json:{reply:'Старый формат ответа',sources:[]}});
    if(question==='Пустые карточки')return route.fulfill({json:{reply:'Пустой список',places:[]}});
    if(question==='А где рядом поесть?'){
     assert.ok(request.messages.some(m=>m.role==='assistant'&&m.content==='Совет: Бельведер'));
     return route.fulfill({json:{reply:'Рядом есть ресторан.',places:[restaurant]}});
    }
    if(question==='Билетная площадка'){
     return route.fulfill({json:{reply:'Билеты проверяются отдельно.',places:[{
      ...attraction,id:'prague-9',city:'prague',name:'Круиз по Влтаве',visit:{...attraction.visit,status:'unknown'}
     }]}});
    }
    if(question!=='Задержанный ответ'){
     assert.equal(question,'Что посмотреть в Вене завтра?');
     assert.equal(request.city,'vienna');
     assert.deepEqual(request.trip_dates,{start:'2030-07-11',end:'2030-07-12'});
    }
    return route.fulfill({json:{reply:'Совет: Бельведер',places:[attraction,
     {...attraction,id:'vienna-1',name:'Музей истории искусств',visit:{...attraction.visit,status:'closed'}}]}});
   }
   if(url.pathname==='/api/ticket-availability')return route.fulfill({status:503,body:'Unavailable'});
   const file=url.pathname==='/'?'index.html':url.pathname.slice(1);
   return route.fulfill({path:path.resolve(__dirname,'../app',file)});
  });
  await page.goto(base+'/#chat');
  await page.evaluate(()=>{
   state.city='vienna';
   state.dates={start:'2030-07-11',end:'2030-07-12'};
   const stop=createPlan('vienna',1,'slow').flat()[0];
   state.plan=[[{...stop,pinned:true}],[]];
   state.messages=[{role:'assistant',content:'Начинаем поездку по Вене.'}];
   threads=[{...freshState(),id:'prague-test',city:'prague',messages:[{role:'user',content:'Поездка в Прагу'}]}];
   save();
   renderChat();
  });
  const ask=async text=>{
   await page.locator('#input').fill(text);
   await page.locator('#input').press('Enter');
   await page.waitForFunction(()=>!document.querySelector('#send').disabled);
  };
  await ask('Что посмотреть в Вене завтра?');
  const card=page.locator('.recommendation').first();
  assert.match(await card.innerText(),/Открыто 12.07.2030/);
  await card.locator('summary').focus();
  await page.keyboard.press('Enter');
  assert.equal(await card.locator('details').getAttribute('open'),'');
  await card.getByRole('button',{name:'В маршрут · день 2'}).click();
  assert.deepEqual(await page.evaluate(()=>state.plan.map(day=>day.map(p=>[p.id,p.pinned]))),
    [[['vienna-0',true]],[['vienna-3',true]]]);
  assert.match(await card.innerText(),/Уже в маршруте/);
  assert.match(await page.locator('.recommendation').nth(1).innerText(),/Закрыто 12.07.2030/);
  await ask('А где рядом поесть?');
  const food=page.locator('.recommendation').last();
  assert.match(await food.innerText(),/126 м по прямой/);
  assert.equal(await food.locator('a[href^="javascript:"]').count(),0);
  await ask('Старый формат');
  assert.match(await page.locator('#chat').innerText(),/Старый формат ответа/);
  await ask('Пустые карточки');
  await ask('Ошибка источника');
  assert.match(await page.locator('#chat').innerText(),/Не удалось получить ответ/);
  await page.locator('#input').fill('Задержанный ответ');
  await page.locator('#input').press('Enter');
  await started;
  await page.locator('[data-page="trips"]').first().click();
  await page.locator('.trip-card').filter({hasText:'Поездка в Прагу'}).getByRole('button',{name:'Открыть чат'}).click();
  await page.waitForFunction(()=>state.id==='prague-test'&&!busy);
  const completed=page.waitForResponse(response=>response.url().endsWith('/api/chat')&&
   response.request().postDataJSON().messages.at(-1).content==='Задержанный ответ');
  release();
  await completed;
  await ask('Билетная площадка');
  assert.match(await page.locator('.recommendation').last().innerText(),/Часы работы на 12.07.2030 не подтверждены/);
  assert.match(await page.locator('.recommendation').last().locator('.availability-status').innerText(),/Не удалось проверить/);
  assert.doesNotMatch(await page.locator('#chat').innerText(),/Бельведер/);
  await page.reload();
  await page.locator('.recommendation').waitFor();
  assert.equal(await page.evaluate(()=>state.id),'prague-test');
  assert.deepEqual(errors,[]);
  console.log('Edge: карточки Вены, выбор и добавление дня, сохранение закрепления, ресторан, старый формат, пустой ответ, ошибка API, переключение поездки, отказ билетного API, перезагрузка');
 }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
