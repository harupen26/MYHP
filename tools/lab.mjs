// Run locally. Only trusted, self-contained HTML apps belong in the Lab.
import {readFileSync as read,writeFileSync as write,existsSync,mkdirSync,renameSync} from 'node:fs';
import {gzipSync,gunzipSync} from 'node:zlib';
import {randomBytes,pbkdf2Sync,createCipheriv,createDecipheriv} from 'node:crypto';
import {resolve,dirname} from 'node:path';
import {fileURLToPath} from 'node:url';
import {createInterface} from 'node:readline/promises';
import {Writable} from 'node:stream';
const root=fileURLToPath(new URL('../',import.meta.url));
const vault=resolve(root,'lab/vault.json'),portfolio=resolve(root,'portfolio.html');
const text=f=>read(f,'utf8'),from64=s=>Buffer.from(s,'base64'),to64=b=>b.toString('base64');
const derive=(secret,salt,n)=>pbkdf2Sync(secret,salt,n,32,'sha256');
const esc=v=>String(v).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;');
function decrypt(secret){
 const v=JSON.parse(text(vault)),data=from64(v.data);
 const d=createDecipheriv('aes-256-gcm',derive(secret,from64(v.salt),v.iterations),from64(v.iv));
 d.setAuthTag(data.subarray(-16));
 return JSON.parse(gunzipSync(Buffer.concat([d.update(data.subarray(0,-16)),d.final()])));
}
function encrypt(items,secret){
 const salt=randomBytes(16),iv=randomBytes(12),iterations=1000000;
 const c=createCipheriv('aes-256-gcm',derive(secret,salt,iterations),iv);
 const data=Buffer.concat([c.update(gzipSync(JSON.stringify(items),{level:9})),c.final(),c.getAuthTag()]);
 return JSON.stringify({version:1,iterations,salt:to64(salt),iv:to64(iv),data:to64(data)})+'\n';
}
function save(file,content){
 write(file+'.tmp',content,{flag:'wx'});
 renameSync(file+'.tmp',file);
}
async function prompt(){
 if (!process.stdin.isTTY) throw Error('Use an interactive terminal.');
 const mute=new Writable({write(chunk,enc,cb){cb()}});
 const term=createInterface({input:process.stdin,output:mute,terminal:true});
 process.stdout.write('Lab password: ');
 try{return await term.question('')}finally{term.close();process.stdout.write('\n')}
}
function checkId(id){
 if(!/^[a-z0-9]+(-[a-z0-9]+)*$/.test(id||'')||['lab','css','js','tools','images'].includes(id)) throw Error('Use a unique, lowercase slug.');
}
function itemFrom(file){
 const {id,title,description,tags=[],app,cover}=JSON.parse(text(file));
 checkId(id);
 const local=name=>resolve(dirname(file),name);
 const html=text(local(app));
 const thumbnail=cover?'data:image/png;base64,'+to64(read(local(cover))):'';
 if(!title||!description||!html)throw Error('Missing project content.');
 const card=[
 '<article class="portfolio-card">',
 '    <a class="portfolio-card-link" href="#'+id+'">',
 ...(thumbnail?['        <img class="portfolio-image" src="'+thumbnail+'" alt="">']:[]),
 '        <div class="portfolio-content">',
 '            <p class="portfolio-type">Web Application</p>',
 '            <h2 class="portfolio-title">'+esc(title)+'</h2>',
 '            <p class="portfolio-desc">'+esc(description)+'</p>',
 '            <ul class="portfolio-tags" aria-label="Project topics">'+tags.map(t=>'<li>'+esc(t)+'</li>').join('')+'</ul>',
 '            <span class="portfolio-link-btn">Open Demo <span aria-hidden="true">→</span></span>',
 '        </div>',
 '    </a>',
 '</article>'].join('\n');
 return {id,title,html,card};
}
function publish(items,id,secret){
 checkId(id);
 const item=items.find(p=>p.id===id);
 if(!item)throw Error('No matching prototype.');
 const target=resolve(root,id,'index.html');
 if(existsSync(dirname(target))&&(!existsSync(target)||!text(target).includes('url=../lab/#'+id+'"')))throw Error('Refusing to overwrite an unrelated project.');
 const marker='<!-- Add future projects at the top so the newest item appears in the top-left. -->';
 let page=text(portfolio);
 if(!page.includes(marker)||page.includes('href="'+id+'/" target="_blank"'))throw Error('Review the portfolio insertion point.');
 const placeholder=new RegExp(' *<!-- lab:'+id+':start -->[\\s\\S]*?<!-- lab:'+id+':end -->\\s*\\n');
 page=page.replace(placeholder,'');
 const card=item.card.replace('href="#'+id+'"','href="'+id+'/" target="_blank" rel="noopener noreferrer"');
 page=page.replace(marker,()=>marker+'\n'+card.split('\n').map(s=>' '.repeat(24)+s).join('\n')+'\n');
 const updated=encrypt(items.filter(p=>p!==item),secret);
 mkdirSync(dirname(target),{recursive:true});
 save(target,item.html);
 save(portfolio,page);
 save(vault,updated);
 console.log('Prepared a PUBLIC app and portfolio card locally. Review before committing.');
}
export async function run(args,secret){
 const [cmd,arg,confirm]=args;
 if(!secret)throw Error('Password is required.');
 const items=decrypt(secret);
 if(cmd==='publish'){
  if(confirm!=='--make-public')throw Error('This releases the entire HTML and its embedded data. Add --make-public only after approval.');
  publish(items,arg,secret);
 }else if(cmd==='add'){
  const file=resolve(arg);
  if(file.startsWith(root))throw Error('Keep the draft outside this public repository.');
  const item=itemFrom(file);
  save(vault,encrypt([item,...items.filter(p=>p.id!==item.id)],secret));
  console.log('Updated encrypted Lab. No public card was added.');
 }else if(cmd==='list')console.log(items.map(p=>p.id+'  '+p.title).join('\n'));
 else throw Error('Commands: list, add <private-manifest.json>, publish <slug> --make-public');
}
if(process.argv[1]&&resolve(process.argv[1])===fileURLToPath(import.meta.url)){
 try{await run(process.argv.slice(2),await prompt())}
 catch(e){console.error(e.message);process.exitCode=1}
}
