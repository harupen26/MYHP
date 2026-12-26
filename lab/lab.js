'use strict';
(() => {
 const $ = id => document.getElementById(id);
 const bytes = s => Uint8Array.from(atob(s), ch => ch.charCodeAt(0));
 let projects, version = 0;
 function route(){
   const id = location.hash.slice(1);
   const item = projects?.find(p => p.id === id);
   $('stage').replaceChildren();
   $('appTitle').textContent = item?.title || '';
   $('viewer').hidden = !item;
   document.body.style.overflow = item ? 'hidden' : '';
   document.querySelector('header').hidden = !!item;
   $('gate').hidden = !!projects;
   $('lock').hidden = !projects;
   $('library').hidden = !projects || !!item;
   $('intro').textContent = id ? 'Enter your password to open this prototype.' : 'Enter your password to view the prototypes.';
   if (!item) return;
   const frame = document.createElement('iframe');
   frame.title = item.title;
   frame.allow = "camera 'self'";
   frame.srcdoc = item.html;
   $('stage').append(frame);
 }
 function reset(){
   version++;
   projects = null;
   $('cards').replaceChildren();
   $('password').value = '';
   $('status').textContent = '';
   $('enter').disabled = false;
   route();
 }
 function lock(){
   history.replaceState(null,'',location.pathname);
   reset();
   $('password').focus();
 }
 $('back').onclick = () => {history.replaceState(null,'',location.pathname); route();};
 $('lock').onclick = $('relock').onclick = lock;
 window.addEventListener('hashchange',route);
 window.addEventListener('pagehide',reset);
 $('unlock').addEventListener('submit',async event=>{
   event.preventDefault();
   if ($('enter').disabled) return;
   const attempt = ++version;
   $('enter').disabled = true;
   $('status').textContent = 'Unlocking…';
   try{
     if (!crypto.subtle || !window.DecompressionStream) throw Error('unsupported');
     const response = await fetch('vault.json',{cache:'no-store',credentials:'omit'});
     if(!response.ok) throw Error('load');
     const v = await response.json();
     const material = await crypto.subtle.importKey('raw',new TextEncoder().encode($('password').value),'PBKDF2',false,['deriveKey']);
     const key = await crypto.subtle.deriveKey({name:'PBKDF2',salt:bytes(v.salt),iterations:v.iterations,hash:'SHA-256'},material,{name:'AES-GCM',length:256},false,['decrypt']);
     const packed = await crypto.subtle.decrypt({name:'AES-GCM',iv:bytes(v.iv)},key,bytes(v.data));
     const items = await new Response(new Blob([packed]).stream().pipeThrough(new DecompressionStream('gzip'))).json();
     if (attempt !== version) return;
     $('password').value = '';
     $('status').textContent = '';
     projects = items;
     $('cards').innerHTML = items.map(p=>p.card).join('');
     if(!items.length) $('cards').textContent = 'No prototypes in the lab.';
     route();
   }catch(error){
     if (attempt !== version) return;
     $('status').textContent = error.name === 'OperationError' ? 'Incorrect password or damaged data. Try again.' : 'Could not open the lab. Reload in a current browser using HTTPS.';
     $('password').select();
   }finally{if (attempt === version) $('enter').disabled = false;}
 });
 reset();
})();
