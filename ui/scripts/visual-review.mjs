import { chromium } from 'playwright';
import { mkdir } from 'node:fs/promises';
import assert from 'node:assert/strict';
import { installFixtures } from './visual-fixtures.mjs';
const output = process.env.VERDELL_REVIEW_OUTPUT || '../docs/design-review';
await mkdir(output,{recursive:true});
const browser=await chromium.launch({executablePath:process.env.CHROMIUM_PATH || '/usr/bin/chromium',args:['--no-sandbox']});
const context=await browser.newContext({viewport:{width:1440,height:1000},colorScheme:'light'});
const page=await context.newPage();
const errors=[];
page.on('pageerror',e=>{errors.push(e.message);console.error(e.message);});
const state={scenario:'pulse'};
await installFixtures(page,state);
await page.addInitScript(()=>{if(!localStorage.getItem('review-seeded')){localStorage.setItem('verdell-system','LAB');localStorage.setItem('verdell-lab-project','p1');localStorage.setItem('verdell-product-project','p1');localStorage.setItem('review-seeded','yes');}});
async function ready(){await page.waitForTimeout(450);await page.evaluate(()=>document.fonts.ready);}
let reviewTheme='light';
async function shot(name){await ready();assert.deepEqual(errors,[],`Runtime at ${name}`);assert.equal(await page.locator('html').getAttribute('data-appearance'),reviewTheme,`Theme of ${name}`);assert.ok((await page.locator('#verdell-favicon').getAttribute('href')).endsWith(`-${reviewTheme}.svg`),'Favicon follows explicit theme');await page.screenshot({path:`${output}/${name}.png`});}
await page.goto('http://127.0.0.1:3001');
await ready();
for(const theme of ['light','dark']){
 reviewTheme=theme;
 await page.getByLabel('Appearance',{exact:true}).selectOption(theme);
 for(const scenario of ['pulse','needs','proposal','experiment','evidence','working']){
  state.scenario=scenario;await page.reload();await ready();
  assert.equal(await page.locator('html').getAttribute('data-appearance'),theme,'explicit preference survives backend sync/reload');
  await shot(`lab-${scenario}-${theme}`);
 }
 state.scenario='proposal';await page.reload();await ready();
 await page.route('**/api/v1/lab/**/approve',route=>route.fulfill({status:503,json:{detail:'The planner is temporarily unavailable. Please try again.'}}));
 await page.getByRole('button',{name:'Go ahead',exact:true}).click();
 await page.getByRole('alert').waitFor();await shot(`lab-error-${theme}`);
 await page.getByRole('button',{name:'Dismiss',exact:true}).click();assert.equal(await page.getByRole('alert').count(),0);
 await page.unroute('**/api/v1/lab/**/approve');
 state.scenario='experiment';await page.reload();await ready();
 await page.getByRole('button',{name:/Brain/}).click();await ready();await shot(`brain-${theme}`);
 await page.locator('.practice summary').click();await shot(`practice-${theme}`);
 await page.getByRole('button',{name:'Close',exact:true}).click();
 await page.getByRole('button',{name:'Materials',exact:true}).click();await shot(`materials-${theme}`);
 await page.getByRole('button',{name:'Close',exact:true}).click();
 await page.getByRole('button',{name:/Remember…/}).click();await shot(`remember-${theme}`);
 await page.getByRole('button',{name:'Close',exact:true}).click();
 const room=page.getByRole('button',{name:/Agent Room/});if(await room.count()){await room.first().click();await shot(`agent-room-${theme}`);await page.getByRole('button',{name:'Close',exact:true}).click();}
 await page.getByRole('tab',{name:'COLLECTIVE',exact:true}).click();await shot(`collective-${theme}`);
 for(const view of ['COLLECTIVE','WORKSHOP','COUNCIL']) {await page.getByRole('navigation',{name:'Primary'}).getByRole('button',{name:view,exact:true}).click();await shot(`${view.toLowerCase()}-view-${theme}`);}
 await page.getByRole('navigation',{name:'Primary'}).getByRole('button',{name:'VERDELL',exact:true}).click();
 await page.getByRole('button',{name:'Open command palette',exact:true}).click();await shot(`command-menu-${theme}`);await page.keyboard.press('Escape');
 await page.getByRole('button',{name:'Project memory',exact:true}).click();await shot(`collective-brain-${theme}`);await page.keyboard.press('Escape');assert.equal(await page.getByRole('dialog',{name:'Project memory'}).count(),0);
 await page.setViewportSize({width:760,height:1000});await shot(`collective-tablet-${theme}`);
 await page.setViewportSize({width:390,height:844});await shot(`collective-mobile-${theme}`);
 assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),'Collective fits narrow viewport');
 await page.getByRole('tab',{name:'LAB',exact:true}).click();await shot(`lab-mobile-${theme}`);
 assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),'LAB fits narrow viewport');
 await page.setViewportSize({width:760,height:1000});await shot(`lab-tablet-${theme}`);
 await page.setViewportSize({width:1440,height:1000});
}
await page.getByLabel('Appearance',{exact:true}).selectOption('system');
await page.emulateMedia({colorScheme:'dark'});await ready();assert.equal(await page.locator('html').getAttribute('data-appearance'),'dark');
await page.emulateMedia({colorScheme:'light'});await ready();assert.equal(await page.locator('html').getAttribute('data-appearance'),'light');
await page.getByLabel('Appearance',{exact:true}).selectOption('dark');await page.emulateMedia({colorScheme:'light'});await ready();assert.equal(await page.locator('html').getAttribute('data-appearance'),'dark');
state.scenario='working';await page.reload();await ready();
await page.emulateMedia({reducedMotion:'reduce'});
assert.ok(await page.locator('.lab-pulse-dot').evaluate(el=>parseFloat(getComputedStyle(el).animationDuration)<=.00001),'Working motion respects reduced motion');
await page.getByLabel('Appearance',{exact:true}).focus();
assert.equal(await page.getByLabel('Appearance',{exact:true}).evaluate(el=>getComputedStyle(el).outlineStyle),'solid','Visible keyboard focus');
assert.deepEqual(errors,[],'No browser runtime errors');
console.log('Visual captures, persistence, System changes, explicit override, narrow layouts and runtime checks passed.');
await browser.close();
