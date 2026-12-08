'use strict';
importScripts('config.js');
const BASE = 'http://127.0.0.1:18787';
let polling = false;
async function call(path, body, timeout=25000) {
  const res = await fetch(BASE + path, {method:'POST', headers:{'Content-Type':'application/json','Authorization':'Bearer '+PCB_EYE_TOKEN}, body:JSON.stringify(body), signal:AbortSignal.timeout(timeout)});
  if (!res.ok) throw new Error('Local bridge HTTP '+res.status);
  return await res.json();
}
const send = (target, method, params={}) => chrome.debugger.sendCommand(target, method, params);
function httpUrl(value) {
  let u;
  try { u=new URL(value); } catch (_) { throw Error('Invalid target URL'); }
  if (!['http:','https:'].includes(u.protocol) || u.username || u.password) throw Error('Only ordinary HTTP(S) pages are supported');
  return u;
}
async function safeTarget(tabId, expectedOrigin) {
  if (!Number.isInteger(tabId)) throw Error('tabId must be an integer');
  const tab = await chrome.tabs.get(tabId);
  const target=httpUrl(tab.url || '');
  if (expectedOrigin) {
    const e=httpUrl(expectedOrigin);
    if (e.origin!==expectedOrigin || target.origin!==e.origin) throw Error('Tab origin changed or does not match expected origin');
  }
  return tab;
}
async function execute(task) {
  if (task.op === 'list') {
    const tabs = await chrome.tabs.query({});
    return {tabs:tabs.filter(t=>{try{return !!httpUrl(t.url||'')}catch(_){return false}}).map(t=>{const u=httpUrl(t.url);return {id:t.id,title:String(t.title||'').slice(0,200),url:u.origin+u.pathname,active:t.active,windowId:t.windowId}})};
  }
  if (task.op==='create_tab') { const u=httpUrl(task.url || ''); const t=await chrome.tabs.create({url:u.href,active:false}); return {tabId:t.id,origin:u.origin}; }
  if (!['screenshot','inspect','click','details','scroll','write_code','solver','retry','scripts','evidence','evaluate','cdp','navigate','reload','close_tab'].includes(task.op)) throw Error('Unsupported operation');
  const broad=['evaluate','cdp','navigate','reload','close_tab'].includes(task.op);
  if (broad && (typeof task.expectedOrigin!=='string' || !task.expectedOrigin)) throw Error('Expected tab origin is required for general controls');
  const tab = await safeTarget(task.tabId, broad ? task.expectedOrigin : null);
  if (task.op==='close_tab') { await chrome.tabs.remove(tab.id); return {tabId:tab.id,closed:true}; }
  if (task.op==='reload') { await chrome.tabs.reload(tab.id); return {tabId:tab.id,reloading:true}; }
  if (task.op==='navigate') {
    const destination=httpUrl(task.url || '');
    await chrome.tabs.update(tab.id,{url:destination.href});return {tabId:tab.id,navigating:true,origin:destination.origin};
  }
  const target = {tabId:tab.id};
  let attached=false;
  try {
    await chrome.debugger.attach(target, '1.3'); attached=true;
    if (broad) await safeTarget(task.tabId, task.expectedOrigin);
    if (task.op==='evaluate') {
      if (typeof task.expression!=='string' || !task.expression.trim() || task.expression.length>50000) throw Error('Invalid expression');
      const expression=`(async()=>{if(location.origin!==${JSON.stringify(task.expectedOrigin)})throw Error('Tab origin changed');return await (${task.expression}\n);})()`;
      const r=await send(target,'Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true,timeout:15000});
      if(r.exceptionDetails) throw Error(String(r.exceptionDetails.exception?.description||r.exceptionDetails.text||'Evaluation failed').slice(0,1200));
      if(r.result?.unserializableValue) return {tabId:tab.id,value:r.result.unserializableValue};
      const value=r.result?.value ?? null;
      const encoded=JSON.stringify(value);
      if(encoded && encoded.length>150000) throw Error('Result exceeds size limit');
      return {tabId:tab.id,value};
    }
    if (task.op==='cdp') {
      const methods=new Set(['Input.dispatchMouseEvent','Input.dispatchKeyEvent','Input.insertText','Input.dispatchMouseEvent','DOM.getDocument','DOM.querySelector','DOM.querySelectorAll','DOM.describeNode','DOM.getBoxModel','DOM.getOuterHTML','Page.getLayoutMetrics','Page.captureScreenshot']);
      if(!methods.has(task.method)) throw Error('CDP method is not enabled');
      if(!task.params || typeof task.params!=='object' || Array.isArray(task.params) || JSON.stringify(task.params).length>50000) throw Error('Invalid CDP parameters');
      const result=await send(target,task.method,task.params);
      if (JSON.stringify(result).length>9000000) throw Error('Result exceeds size limit');
      return {tabId:tab.id,data:result};
    }
    if (task.op === 'screenshot') {
      await send(target, 'Page.enable');
      const data=await send(target, 'Page.captureScreenshot', {format:'jpeg',quality:70,fromSurface:true});
      return {tabId:tab.id, title:tab.title, imageBase64:data.data, format:'jpeg'};
    }
    await send(target, 'Runtime.enable');
    if (task.op === 'click') {
      httpUrl(tab.url || '');
      if (!Number.isFinite(task.x) || !Number.isFinite(task.y)) throw Error('Invalid coordinates');
      const expr = `(() => {
        const x=${JSON.stringify(task.x)}, y=${JSON.stringify(task.y)};
        const el=document.elementFromPoint(x,y);
        if (!el) throw Error('No element at coordinates');
        const target=el.closest('a,button,[role=button],input,select') || el;
        const text=String(target.innerText||target.getAttribute('aria-label')||target.getAttribute('title')||'').replace(/\\s+/g,' ').slice(0,120);
        if (/log\\s*out|sign\\s*out|delete|remove account|purchase|payment|تسجيل الخروج|حذف الحساب|دفع/i.test(text)) throw Error('Sensitive action blocked');
        if (target.type==='password' || target.closest('input[type=password]')) throw Error('Password field blocked');
        const link=target.closest('a[href]');
        if (link) { const u=new URL(link.href,location.href); if (!['http:','https:'].includes(u.protocol) || u.username || u.password) throw Error('Non-web navigation blocked'); }
        target.click(); return {clicked:true,tag:target.tagName,text};
      })()`;
      const r=await send(target,'Runtime.evaluate',{expression:expr,returnByValue:true});
      if(r.exceptionDetails) throw Error(r.exceptionDetails.exception?.description || 'Click failed');
      return {tabId:tab.id, info:r.result.value};
    }
    if (task.op==='evidence') {
      if (!/^https:\/\/(?:[^/]+\.)?qureo\.education(?:[/:]|$)/i.test(tab.url || '')) throw Error('Qureo only');
      if (!Number.isInteger(task.index) || task.index<0 || task.index>30) throw Error('Invalid editor index');
      const expression=`(() => {
        const ed=document.querySelectorAll('.ace_editor')[${JSON.stringify(task.index)}];
        if(!ed)throw Error('Editor not found');
        const m=/^editor_talk_(\\d+)$/.exec(ed.id||'');
        if(!m)return {found:false,reason:'Not a lecture editor',editorId:ed.id||''};
        const id=m[1];
        for(let dom=ed, d=0;dom&&d<10;dom=dom.parentElement,d++){
          const key=Object.keys(dom).find(k=>k.startsWith('__reactFiber$')||k.startsWith('__reactInternalInstance$'));
          let fiber=key&&dom[key];
          for(let n=0;fiber&&n<35;n++,fiber=fiber.return){
            const p=fiber.memoizedProps;
            if(!p||typeof p!=='object')continue;
            if(String(p.talkId??'')===id && p.model && typeof p.model.answer==='string' && p.model.answer.length && p.model.answer.length<=10000)
              return {found:true,editorId:ed.id,talkId:id,lang:String(p.model.lang||''),source:'matching component model.answer',candidate:p.model.answer};
            const talk=p.talk;
            if(talk && String(talk.id??'')===id && Array.isArray(talk.body?.codes)){
              const c=talk.body.codes.find(c=>c && c.editable && typeof c.modelAnswer==='string' && c.modelAnswer.length && c.modelAnswer.length<=10000);
              if(c)return {found:true,editorId:ed.id,talkId:id,lang:String(c.lang||''),source:'matching talk codes.modelAnswer',candidate:c.modelAnswer};
            }
          }
        }
        return {found:false,editorId:ed.id,reason:'No matching model answer field in nearby component props'};
      })()`;
      const r=await send(target,'Runtime.evaluate',{expression,returnByValue:true});
      if(r.exceptionDetails)throw Error(r.exceptionDetails.exception?.description||'Evidence inspection failed');
      return {tabId:tab.id,info:r.result.value};
    }
    if (task.op==='scripts') {
      if (!/^https:\/\/(?:[^/]+\.)?qureo\.education(?:[/:]|$)/i.test(tab.url || '')) throw Error('Qureo only');
      // Read only the public same-origin JavaScript resources already loaded in this page.
      // Omit cookies/credentials; never query APIs or inspect browser storage.
      const expression=`(async () => {
        const urls=[...new Set([...document.scripts].map(s=>s.src).filter(Boolean).map(s=>{try{let u=new URL(s);return u.origin===location.origin && /\\.js$/i.test(u.pathname)?u.origin+u.pathname:null}catch(_){return null}}).filter(Boolean))].slice(0,25);
        const clean=s=>s.replace(/[A-Z0-9._%+-]+@[A-Z0-9.-]+\\.[A-Z]{2,}/gi,'[email]').replace(/(?:AIza[A-Za-z0-9_-]{20,}|AQ\\.[A-Za-z0-9_-]{20,}|sk-[A-Za-z0-9_-]{12,})/g,'[key]');
        const results=await Promise.all(urls.map(async u=>{try {
          const r=await fetch(u,{credentials:'omit',cache:'force-cache',signal:AbortSignal.timeout(8000)});
          if(!r.ok)return {path:new URL(u).pathname,status:r.status};
          if(!/(?:javascript|ecmascript|text\\/plain)/i.test(r.headers.get('content-type')||''))return {path:new URL(u).pathname,status:'not javascript'};
          const reader=r.body?.getReader();if(!reader)return {path:new URL(u).pathname,status:'no body'};
          const decoder=new TextDecoder();let size=0, text='';while(size<2000000){const c=await reader.read();if(c.done)break;size+=c.value.byteLength;text+=decoder.decode(c.value,{stream:true});}reader.cancel().catch(()=>{});
          let re=/(?:correctAnswer|correct_answer|isCorrect|expectedOutput|expected_output|answerKey|answer_key|rightAnswer|正解|解答)/gi,m, snippets=[];while((m=re.exec(text))&&snippets.length<5){snippets.push(clean(text.slice(Math.max(0,m.index-90),Math.min(text.length,m.index+210))).replace(/\\s+/g,' '));}return {path:new URL(u).pathname,bytesRead:size,truncated:size>=2000000,matches:snippets};
        }catch(e){return {path:new URL(u).pathname,error:String(e.name||'unavailable')}}}));
        return {resourceCount:urls.length,results};
      })()`;
      const r=await send(target,'Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});
      if(r.exceptionDetails) throw Error(r.exceptionDetails.exception?.description||'Script scan failed');
      return {tabId:tab.id,info:r.result.value};
    }
    if (task.op==='retry') {
      if (!/^https:\/\/(?:[^/]+\.)?qureo\.education(?:[/:]|$)/i.test(tab.url || '')) throw Error('Qureo only');
      if (!Number.isInteger(task.index) || task.index<0 || task.index>30) throw Error('Invalid retry index');
      const expr=`(() => {const xs=[...document.querySelectorAll('button')].filter(b=>/^\\s*أعد المحاولة\\s*$/.test((b.innerText||'').trim())&&!b.disabled&&b.getBoundingClientRect().width>0&&b.getBoundingClientRect().height>0);const b=xs[${JSON.stringify(task.index)}];if(!b)throw Error('Retry button not found');b.scrollIntoView({block:'center'});b.click();return {clicked:true,label:'أعد المحاولة',index:${JSON.stringify(task.index)},total:xs.length};})()`;
      const r=await send(target,'Runtime.evaluate',{expression:expr,returnByValue:true});
      if(r.exceptionDetails)throw Error(r.exceptionDetails.exception?.description||'Retry failed');
      return {tabId:tab.id,info:r.result.value};
    }
    if (task.op==='solver') {
      if (!/^https:\/\/(?:[^/]+\.)?qureo\.education(?:[/:]|$)/i.test(tab.url || '')) throw Error('Qureo only');
      if (!['start','stop','diagnose','status'].includes(task.action)) throw Error('Unsupported solver action');
      const expr=`(() => {const r=document.getElementById('elattal-root')?.shadowRoot;if(!r)throw Error('Qureo Solver interface not found on page');const action=${JSON.stringify(task.action)};const ids={start:'start',stop:'end',diagnose:'diagnose'};if(ids[action]){const b=r.getElementById(ids[action]);if(!b||b.disabled)throw Error('Requested action unavailable');b.click();}return {action,state:r.getElementById('state')?.textContent||'',logs:[...r.querySelectorAll('#log .ln')].slice(-8).map(e=>e.innerText||e.textContent),diagnostic:r.getElementById('hintbox')?.innerText||''};})()`;
      const result=await send(target,'Runtime.evaluate',{expression:expr,returnByValue:true});
      if(result.exceptionDetails) throw Error(result.exceptionDetails.exception?.description||'Solver control failed');
      return {tabId:tab.id,info:result.result.value};
    }
    if (['details','scroll','write_code'].includes(task.op)) {
      if (!/^https:\/\/(?:[^/]+\.)?qureo\.education(?:[/:]|$)/i.test(tab.url || '')) throw Error('Qureo only');
      let expr;
      if (task.op==='details') {
        expr=`(() => {
          const clean=s=>String(s||'').replace(/[A-Z0-9._%+-]+@[A-Z0-9.-]+\\.[A-Z]{2,}/gi,'[email]').replace(/\\b(?:AIza[A-Za-z0-9_-]{20,}|AQ\\.[A-Za-z0-9_-]{20,}|sk-[A-Za-z0-9_-]{12,})\\b/g,'[key]').trim();
          const box=e=>{let r=e.getBoundingClientRect();return {x:Math.round(r.x),y:Math.round(r.y),width:Math.round(r.width),height:Math.round(r.height)}};
          const editors=[...document.querySelectorAll('.ace_editor')].map((e,index)=>{
            let editor=e.env?.editor; let chain=[]; for(let p=e, i=0;p&&i<6;p=p.parentElement,i++) chain.push({tag:p.tagName,id:clean(p.id),cls:clean(typeof p.className==='string'?p.className:'').slice(0,160),text:clean(p.innerText).slice(0,2200)});
            return {index,box:box(e),readOnly:editor?editor.getReadOnly():null,code:editor?clean(editor.getValue()).slice(0,6000):null,chain};
          });
          const buttons=[...document.querySelectorAll('button,[role=button]')].slice(0,200).map(e=>({tag:e.tagName,cls:clean(e.className).slice(0,150),text:clean(e.innerText||e.getAttribute('aria-label')).slice(0,200),disabled:!!e.disabled,box:box(e)}));
          return {viewport:{width:innerWidth,height:innerHeight,scrollY},editors,buttons};
        })()`;
      } else if (task.op==='scroll') {
        if (![task.x,task.y,task.dy].every(Number.isFinite)) throw Error('Invalid coordinates');
        expr=`(() => {let e=document.elementFromPoint(${JSON.stringify(task.x)},${JSON.stringify(task.y)});let c=e;for(;c;c=c.parentElement){let s=getComputedStyle(c);if(/auto|scroll/.test(s.overflowY)&&c.scrollHeight>c.clientHeight+5) break;} c=c||document.scrollingElement;let before=c.scrollTop;c.scrollTop+=${JSON.stringify(task.dy)};return {before,after:c.scrollTop,tag:c.tagName};})()`;
      } else {
        if (!Number.isInteger(task.index) || task.index<0 || typeof task.code!=='string' || task.code.length>10000) throw Error('Invalid editor arguments');
        expr=`(() => {let e=document.querySelectorAll('.ace_editor')[${JSON.stringify(task.index)}];let ed=e?.env?.editor;if(!ed)throw Error('Ace editor unavailable');if(ed.getReadOnly())throw Error('Editor is read-only');ed.setValue(${JSON.stringify(task.code)},-1);return {changed:true,index:${JSON.stringify(task.index)},length:ed.getValue().length};})()`;
      }
      const result=await send(target,'Runtime.evaluate',{expression:expr,returnByValue:true});
      if(result.exceptionDetails) throw Error(result.exceptionDetails.exception?.description||'Operation failed');
      return {tabId:tab.id,info:result.result.value};
    }
    const expression = `(() => {
      const v = e => { const r=e.getBoundingClientRect(), s=getComputedStyle(e); return r.width>0 && r.height>0 && s.visibility!=="hidden" && s.display!=="none"; };
      const clean = t => String(t||'').replace(/[A-Z0-9._%+-]+@[A-Z0-9.-]+\\.[A-Z]{2,}/gi,'[email]').replace(/\\s+/g,' ').trim().slice(0,250);
      const excluded = e => !!e.closest('header,footer,nav,[role=navigation],input,textarea,[contenteditable=true],.ace_editor,.monaco-editor,.CodeMirror,.cm-editor');
      return { title:clean(document.title), path:location.pathname.replace(/\\d{5,}/g,'[id]'),
        visibleText:[...document.querySelectorAll('h1,h2,h3,h4,h5,p,button,label,[role=button],[role=radio]')].filter(e=>v(e)&&!excluded(e)).slice(0,150).map(e=>({tag:e.tagName,role:e.getAttribute('role'),text:clean(e.innerText||e.textContent)})).filter(x=>x.text),
        editors:[...document.querySelectorAll('.ace_editor,.monaco-editor,.CodeMirror,.cm-editor,textarea,[contenteditable=true]')].slice(0,100).map(e=>({tag:e.tagName,classes:String(e.className).slice(0,150),visible:v(e),readOnly:!!e.readOnly})),
        frames:[...document.querySelectorAll('iframe')].map(e=>({visible:v(e),sameOrigin:(()=>{try{return !!e.contentDocument}catch(_){return false}})()})),
        inputs:[...document.querySelectorAll('input')].reduce((a,e)=>(a[e.type]=(a[e.type]||0)+1,a),{})
      };
    })()`;
    const r=await send(target,'Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});
    if (r.exceptionDetails) throw Error('DOM inspection failed');
    return {tabId:tab.id,info:r.result.value};
  } finally { if(attached) try { await chrome.debugger.detach(target); } catch (_) {} }
}
async function loop() {
  if (polling) return; polling=true;
  try {
    while ((await chrome.storage.local.get('enabled')).enabled) {
      let next;
      try { next=await call('/poll',{},25000); }
      catch(e) { await chrome.storage.local.set({status:'الخدمة المحلية غير متصلة'}); await new Promise(r=>setTimeout(r,5000)); continue; }
      if (!(await chrome.storage.local.get('enabled')).enabled) { if(next.task) try { await call('/result',{id:next.task.id,ok:false,error:'Stopped by user'},12000); } catch (_) {} break; }
      await chrome.storage.local.set({status:'متصل — انتظار الأوامر'});
      if (!next.task) continue;
      let result;
      try { result={ok:true,result:await execute(next.task)}; }
      catch(e) { result={ok:false,error:String(e.message||e)}; }
      try { await call('/result',{id:next.task.id,...result},12000); } catch (_) {}
    }
  } finally { polling=false; }
}
chrome.runtime.onInstalled.addListener(async()=>{await chrome.storage.local.set({enabled:false,status:'متوقف'}); chrome.alarms.create('wake',{periodInMinutes:0.5});});
chrome.alarms.onAlarm.addListener(async()=>{if ((await chrome.storage.local.get('enabled')).enabled) loop();});
chrome.runtime.onMessage.addListener((msg, _sender, reply)=>{
  if (msg.action==='start') { chrome.storage.local.set({enabled:true,status:'جاري الاتصال'}).then(()=>{loop();reply({ok:true})}); return true; }
  if (msg.action==='stop') { chrome.storage.local.set({enabled:false,status:'متوقف'}).then(()=>reply({ok:true})); return true; }
});
