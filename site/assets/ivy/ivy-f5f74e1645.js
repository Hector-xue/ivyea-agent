(()=>{
'use strict';
const $=(s,r=document)=>r.querySelector(s),all=(s,r=document)=>[...r.querySelectorAll(s)],root=document.documentElement;
const store=(key,v)=>{try{if(v===undefined)return localStorage.getItem(key);localStorage.setItem(key,v)}catch{}};
const texts=all('[data-en]').map(el=>[el,el.innerHTML,el.dataset.en]);
let en=false;
function language(english){
 en=english;root.lang=en?'en':'zh-CN';
 for(const [el,zh,eng] of texts)el.innerHTML=en?eng:zh;
 $('.lang').textContent=en?'中':'EN';
 all('a[href^="https://qianmian.ivyea.com/"]').forEach(a=>{let u=new URL(a.href);u.pathname=en?'/en':'/';a.href=u.href});
}
let pref=new URLSearchParams(location.search).get('lang');
if(!['en','zh'].includes(pref))pref=store('ivyea-lang')||(navigator.language.startsWith('zh')?'zh':'en');
if(pref==='en')language(true);
$('.lang').onclick=()=>{language(!en);store('ivyea-lang',en?'en':'zh')};
$('.theme').onclick=()=>{root.dataset.theme=root.dataset.theme==='dark'?'light':'dark';store('ivyea-theme',root.dataset.theme)};
const toggle=$('.toggle'),nav=$('nav');
function menu(show){toggle.setAttribute('aria-expanded',String(show));nav.classList.toggle('open',show)}
toggle.onclick=()=>{menu(!nav.classList.contains('open'));if(nav.classList.contains('open'))$('a',nav).focus()};
document.addEventListener('click',e=>{if(!toggle.contains(e.target))menu(false)});
document.addEventListener('keydown',e=>{if(e.key==='Escape'&&nav.classList.contains('open')){menu(false);toggle.focus()}});
all('[data-switch]').forEach(group=>{
 const buttons=all('.tabs button',group),panels=all('.panels > *',group);
 buttons.forEach((b,i)=>b.onclick=()=>{buttons.forEach((n,j)=>{n.setAttribute('aria-pressed',String(j===i));panels[j].hidden=j!==i})});
});
all('.tabs').forEach(t=>t.onkeydown=e=>{
 if(!['ArrowRight','ArrowLeft','Home','End'].includes(e.key))return;
 e.preventDefault();const b=all('button',t),i=b.indexOf(document.activeElement);
 const next=b[e.key==='Home'?0:e.key==='End'?b.length-1:(i+(e.key==='ArrowLeft'?-1:1)+b.length)%b.length];
 next.focus();next.click();
});
all('[data-filter]').forEach(b=>b.onclick=()=>{
 all('[data-filter]').forEach(x=>x.setAttribute('aria-pressed',String(x===b)));
 all('[data-category]').forEach(x=>x.hidden=b.dataset.filter!=='all'&&b.dataset.filter!==x.dataset.category);
});
const dialog=$('dialog');
if(dialog&&dialog.showModal){
 all('.zoom').forEach(a=>a.onclick=e=>{
  if(e.ctrlKey||e.metaKey||e.shiftKey)return;
  e.preventDefault();const img=$('img',dialog);img.src=a.href;img.alt=$('img',a).alt;dialog.showModal()
 });
 dialog.onclick=e=>{
  if(e.target.tagName==='IMG'){dialog.classList.toggle('expanded');return}
  dialog.close()
 };
 dialog.onclose=()=>dialog.classList.remove('expanded')
}
let timeout;
all('[data-copy],[data-clip]').forEach(b=>b.onclick=async()=>{
 const code=$('code',b.closest('.shell')||b),message=$('.notice');
 const text=b.dataset.clip||code.textContent;
 try{await navigator.clipboard.writeText(text);message.textContent=en?'Copied':'已复制'}
 catch{if(code){const range=document.createRange();range.selectNodeContents(code);const s=getSelection();s.removeAllRanges();s.addRange(range)}
 message.textContent=code?(en?'Select and copy manually':'请手动复制所选命令'):text}
 clearTimeout(timeout);timeout=setTimeout(()=>message.textContent='',2800);
});
const release=$('[data-release]');
if(release)fetch('/download/version.json',{cache:'no-cache'}).then(r=>r.ok?r.json():null).then(info=>{
 if(info&&/^v[0-9]+(?:[.][0-9]+){2}$/.test(info.tag))release.textContent=info.tag
}).catch(()=>{});
const dust=$('.dust');
if(dust&&!matchMedia('(prefers-reduced-motion:reduce)').matches){
 for(let i=0;i<26;i++){const b=document.createElement('b');b.style.cssText='left:'+(40+(i*47)%59)+'%;top:'+((i*29)%100)+'%;animation-delay:-'+i*.77+'s';dust.append(b)}
}
if('IntersectionObserver' in window&&!matchMedia('(prefers-reduced-motion:reduce)').matches){
 const io=new IntersectionObserver(entries=>entries.forEach(e=>{if(e.isIntersecting){io.unobserve(e.target);e.target.animate?.([{opacity:.5,transform:'translateY(15px)'},{opacity:1,transform:'none'}],{duration:500,easing:'ease-out'})}}));
 all('.heading,.steps,.catalog,.others').forEach(x=>io.observe(x));
}
})();
