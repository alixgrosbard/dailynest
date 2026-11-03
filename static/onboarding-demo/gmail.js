'use strict';
const iconPaths={menu:'M3 5h18M3 12h18M3 19h18',search:'M16 16l5 5M18 10a8 8 0 1 1-16 0 8 8 0 0 1 16 0',sliders:'M3 6h9m4 0h5M3 18h4m4 0h10M12 3v6M7 15v6',pencil:'m4 16 12-12 4 4L8 20H4v-4m10-10 4 4',inbox:'M4 4h16v16H4V4m0 10h5l2 3h2l2-3h5',star:'m12 3 3 6 6 1-4.5 4.5 1 6.5-5.5-3-5.5 3 1-6.5L3 10l6-1 3-6',clock:'M12 7v6l4 2M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0',send:'m3 3 19 9-19 9 4-9-4-9m4 9h15',file:'M5 3h9l5 5v13H5V3m9 0v6h5',label:'M3 5h9l9 7-9 7H3V5m5 6v2',refresh:'M20 7V2m0 5h-5M20 7a9 9 0 1 0 1 8',people:'M16 21v-3a5 5 0 0 0-10 0v3M15 4a4 4 0 1 1 0 7M20 15a5 5 0 0 1 2 4M14 7a4 4 0 1 1-8 0 4 4 0 0 1 8 0'};
document.querySelectorAll('[data-icon]').forEach(el=>el.innerHTML=`<svg viewBox="0 0 24 24" aria-hidden="true"><path d="${iconPaths[el.dataset.icon]}"></path></svg>`);
let mailFolder='inbox',mailTab='primary';
const shell=document.querySelector('.gmail-shell');
function updateUnread(){document.getElementById('unread-count').textContent=document.querySelectorAll('.gmail-row.unread').length;}
window.updateUnread=updateUnread;
function filterMail(){
  const query=document.getElementById('mail-search').value.toLowerCase().trim();let count=0;
  document.querySelectorAll('.gmail-row').forEach(row=>{
    const starred=row.querySelector('.mail-star').getAttribute('aria-pressed')==='true';
    const match=(mailFolder==='inbox'||(mailFolder==='starred'&&starred))&&mailTab==='primary'&&row.querySelector('.message').textContent.toLowerCase().includes(query);
    row.hidden=!match;if(match)count++;
  });
  document.getElementById('mail-empty').hidden=count>0;
  document.getElementById('mail-range').textContent=count?`1–${count} of ${count}`:'0 of 0';
  document.querySelectorAll('[data-folder]').forEach(b=>{b.classList.toggle('active',b.dataset.folder===mailFolder);b.setAttribute('aria-pressed',b.dataset.folder===mailFolder);});
  document.querySelectorAll('[data-tab]').forEach(b=>{b.classList.toggle('active',b.dataset.tab===mailTab);b.setAttribute('aria-pressed',b.dataset.tab===mailTab);});
  updateSelection();
}
function updateSelection(){const rows=[...document.querySelectorAll('.gmail-row')].filter(r=>!r.hidden);const count=rows.filter(r=>r.querySelector('.mail-check').checked).length;const all=document.getElementById('mail-select-all');all.checked=rows.length>0&&count===rows.length;all.indeterminate=count>0&&count<rows.length;document.getElementById('selection-status').textContent=count?`${count} selected`:'';}
window.resetMailView=()=>{mailFolder='inbox';mailTab='primary';document.getElementById('mail-search').value='';document.querySelectorAll('.mail-check').forEach(c=>c.checked=false);filterMail();};
document.getElementById('mail-search').oninput=filterMail;
document.querySelectorAll('[data-folder]').forEach(b=>b.onclick=()=>{mailFolder=b.dataset.folder;mailTab='primary';filterMail();shell.classList.remove('folders-open');syncFolderState();});
document.querySelectorAll('[data-tab]').forEach(b=>b.onclick=()=>{mailTab=b.dataset.tab;filterMail();});
document.getElementById('mail-menu').onclick=()=>{const narrow=matchMedia('(max-width:1100px)').matches;const cls=narrow?'folders-open':'folders-hidden';shell.classList.toggle(cls);document.getElementById('mail-menu').setAttribute('aria-expanded',narrow?shell.classList.contains(cls):!shell.classList.contains(cls));};
document.getElementById('mail-refresh').onclick=()=>{setCase(current);updateUnread();};
document.getElementById('mail-select-all').onchange=e=>{document.querySelectorAll('.gmail-row:not([hidden]) .mail-check').forEach(c=>c.checked=e.target.checked);updateSelection();};
document.getElementById('messages').addEventListener('click',e=>{const star=e.target.closest('.mail-star');if(star){const active=star.getAttribute('aria-pressed')!=='true';star.setAttribute('aria-pressed',active);star.textContent=active?'★':'☆';filterMail();}if(e.target.matches('.mail-check'))updateSelection();});
document.querySelectorAll('[data-case]').forEach(b=>b.addEventListener('click',()=>{filterMail();updateUnread();}));
updateUnread();

function syncFolderState(){const narrow=matchMedia('(max-width:1100px)').matches;document.getElementById('mail-menu').setAttribute('aria-expanded',narrow?shell.classList.contains('folders-open'):!shell.classList.contains('folders-hidden'));}
window.addEventListener('resize',syncFolderState);syncFolderState();
