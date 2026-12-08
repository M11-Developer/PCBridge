'use strict';
const status=document.getElementById('status');
async function refresh(){const x=await chrome.storage.local.get(['enabled','status']);status.textContent=(x.enabled?'● ':'○ ')+(x.status||'متوقف')}
document.getElementById('start').onclick=async()=>{await chrome.runtime.sendMessage({action:'start'});refresh()};
document.getElementById('stop').onclick=async()=>{await chrome.runtime.sendMessage({action:'stop'});refresh()};
chrome.storage.onChanged.addListener(refresh); refresh();
