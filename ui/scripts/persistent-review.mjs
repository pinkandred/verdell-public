// Uses real API responses from a snapshot of the persisted application database.
// No fixture routes, model calls, or work submissions.
import { chromium } from 'playwright';
import { mkdir, writeFile } from 'node:fs/promises';
import assert from 'node:assert/strict';
import { fileURLToPath } from 'node:url';
const output=fileURLToPath(new URL('../../docs/design-review/persistent',import.meta.url));
await mkdir(output,{recursive:true});
const browser=await chromium.launch({executablePath:process.env.CHROMIUM_PATH || '/usr/bin/chromium',args:['--no-sandbox']});
const page=await browser.newPage({viewport:{width:1440,height:1000}});
const errors=[];
page.on('pageerror',error=>errors.push(error.message));
await page.goto('http://127.0.0.1:3001');
const projects=await page.evaluate(async()=> (await (await fetch('/api/v1/product/projects')).json()).projects);
const lab=await page.evaluate(async()=> (await (await fetch('/api/v1/lab/projects')).json()).projects);
await writeFile(`${output}/coverage.json`,JSON.stringify({projects:projects.map(p=>({id:p.id,name:p.name,active:p.active.length,needs_you:p.needs_you.length,recent:p.recent.length,workbench:p.workbench.length})),labProjects:lab.length},null,2));
async function ready(){await page.waitForTimeout(1000);await page.evaluate(()=>document.fonts.ready);}
async function shot(name){await ready();assert.deepEqual(errors,[]);await page.screenshot({path:`${output}/${name}.png`});}
for(const theme of ['light','dark']){
 for(const project of projects){
  await page.evaluate(({id,theme})=>{localStorage.setItem('verdell-system','COLLECTIVE');localStorage.setItem('verdell-product-project',id);localStorage.setItem('verdell-appearance',theme);},{id:project.id,theme});
  await page.reload();await ready();
  await shot(`${project.id}-conversation-${theme}`);
  await page.getByRole('navigation',{name:'Primary'}).getByRole('button',{name:'WORKSHOP',exact:true}).click();
  await shot(`${project.id}-workshop-${theme}`);
 }
 await page.getByRole('button',{name:'Project memory',exact:true}).click();await shot(`brain-${theme}`);await page.keyboard.press('Escape');
 await page.setViewportSize({width:390,height:844});await shot(`collective-mobile-${theme}`);
 assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
 await page.setViewportSize({width:1440,height:1000});
 const idea=page.locator('.project-ideas button').filter({hasText:'The Last Constellation'});
 if(await idea.count()){await idea.click();await shot(`saved-idea-${theme}`);}
}

await browser.close();
console.log('Persistent database review captured; no browser runtime errors.');
