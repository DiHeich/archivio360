// Node e Python con fontTools (variabile PYTHON facoltativa). Per il PNG, Playwright ed Edge.
// Il disegno usa coordinate SVG. I caratteri sono tracciati riutilizzati con <use>.
const fs = require('node:fs')
const path = require('node:path')
const {execFileSync} = require('node:child_process')
const out = path.resolve(__dirname,'..')
const alphabet = JSON.parse(execFileSync(process.env.PYTHON || 'python',
  ['-B',path.join(__dirname,'tracciati.py')],{encoding:'utf8'}))
const icon = fs.readFileSync(path.resolve(out,'../../portale/app/portale/statici/icona.svg'),'utf8')
const logo = icon.match(/<svg\b[^>]*>([\s\S]*?)<\/svg>/)[1]
const light = {
  ground:'#e9e9e9', panel:'#ffffff', ink:'#161c25', sub:'#485568',
  active:'#1159ad', pale:'#d9eaff', off:'#707c8a', line:'#c8cfd7',
  blue:'#206ac9', deep:'#104886', sky:'#93c4fd', white:'#ffffff',
  sheet:'#fffefa', print:'#182b42', rule:'#adc0d3', dark:'#132337',
  metal:'#b4c1ce', side:'#8093a8', top:'#dfe6ed', shade:'#243445',
  warm:'#ffdba3', rust:'#ab472d', mint:'#aee4d6', teal:'#00675e'
}
const night = {...light,ground:'#0a0a0a',panel:'#171717',ink:'#fafafa',sub:'#c3cad4',
  active:'#93c4ff',pale:'#173755',off:'#66717e',line:'#39424e',shade:'#020202'}
let css, defs, used
const v=k=>'var(--'+k+')'
const rect=(x,y,w,h,r,c)=>`<rect x="${x}" y="${y}" width="${w}" height="${h}" rx="${r}" fill="${v(c)}"/>`
const dot=(x,y,r,c)=>`<circle cx="${x}" cy="${y}" r="${r}" fill="${v(c)}"/>`
const fill=(d,c)=>`<path d="${d}" fill="${v(c)}"/>`
const pen=(d,c,w)=>`<path d="${d}" stroke="${v(c)}" stroke-width="${w}" stroke-linecap="round" stroke-linejoin="round" fill="none"/>`
const g=(attrs,s)=>`<g ${attrs}>${s}</g>`
const at=(x,y,s,k=1,a=0)=>g(`transform="translate(${x} ${y}) rotate(${a}) scale(${k})"`,s)
const fade=(n,s)=>g(`opacity="${n}"`,s)
const cl=(name,s)=>g('class="'+name+'"',s)
const repeat=(n,f)=>Array.from({length:n},(_,i)=>f(i)).join('')
function text(x,y,str,size,color='ink',font='s',max=1200,align='start'){
  let width=0, result=''
  for(const ch of str){
    const id=font+ch.codePointAt(0)
    const [advance,d]=alphabet[id]
    if(d){
      if(!used.has(id)){defs+=`<path id="${id}" d="${d}"/>`; used.add(id)}
      result+=`<use href="#${id}" x="${width}"/>`
    }
    width+=advance
  }
  const k=Math.min(size/1000,max/width)
  if(k<.026)throw Error(str+' troppo piccolo '+k)
  if(align==='end')x-=k*width
  if(align==='middle')x-=k*width/2
  return g(`aria-label="${str}" fill="${v(color)}" transform="translate(${x} ${y}) scale(${k})"`,result)
}
// L'attributo di base della classe descrive la tavola ferma, anche senza animazioni.
function anim(name,rest,frames,seconds=15,delay=0,ease='ease-in-out'){
  css+='.'+name+'{'+rest+';animation:'+name+' '+seconds+'s '+ease+' '+delay+'s infinite}\n'
  css+='@keyframes '+name+'{'+frames.map(([p,s])=>p+'%{'+s+'}').join('')+'}\n'
}
function opacity(name,rest,stops,sec=15,delay=0){
  anim(name,'opacity:'+rest,stops.map(([p,n])=>[p,'opacity:'+n]),sec,delay)
}
function svg(theme,w,h,title,draw){
  used=new Set();defs=''
  css=':root{'+
    Object.entries(theme).map(([k,c])=>'--'+k+':'+c).join(';')+'}\n'
  const art=draw()
  css+='@media (prefers-reduced-motion: reduce){*{animation:none!important}}'
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${w} ${h}" role="img" aria-labelledby="title" lang="it">
<title id="title">${title}</title>
<style>${css}</style>
<defs>${defs}</defs>
${rect(0,0,w,h,0,'ground')}${art}
</svg>\n`
}
const colors=['blue','teal','rust']
function symbol(i,c){
  return [
    fill('M23 0 3 24H16L12 42 35 16H21Z',c),
    rect(13,1,14,38,3,c)+rect(1,13,38,14,3,c),
    fill('M0 11 20 0 40 11V14H0Z',c)+rect(0,35,40,5,1,c)+repeat(3,j=>rect(4+13*j,17,6,15,1,c))
  ][i]
}
function qr(){
  const box=rect(0,0,18,18,1,'print')+rect(4,4,10,10,0,'sheet')+rect(7,7,4,4,0,'print')
  return box+at(30,0,box)+at(0,30,box)+
    fill('M22 0h4v9h-4zM22 14h4v8h10v5H20v-4h2zM0 22h9v5H0zM13 22h4v4h-4zM40 21h8v5h-8zM23 31h5v12h-5zM23 45h8v3h-8zM33 31h10v5h-5v6h-5zM44 37h4v11H36v-4h8z','print')
}
function page(i){
  const c=colors[i]
  return fade(.14,rect(-90,-109,180,234,9,'shade'))+
    fill('M-82 -117H58L90 -85V109Q90 117 82 117H-82Q-90 117 -90 109V-109Q-90 -117 -82 -117','sheet')+
    fill('M58 -117V-93Q58 -85 66 -85H90Z','rule')+
    at(-71,-96,symbol(i,c))+
    rect(-15,-87,58,8,4,'print')+rect(-15,-69,43,6,3,'rule')+
    repeat(3,j=>rect(-69,-28+j*19,[137,117,92][j],6,3,'rule'))+
    [at(-69,49,qr())+rect(0,53,69,7,3,'rule')+rect(12,75,57,11,4,c),
     pen('M-68 90H68M-68 65H68M-68 40H68','rule',2)+pen('M-64 77 -33 53 -6 69 30 37 64 51',c,6),
     repeat(5,j=>rect(-68+j*29,93-[26,40,35,56,48][j],18,[26,40,35,56,48][j],2,c))][i]
}
function mark(){
  return at(0,0,logo,80/256)
}
const names=['2025-02-14 Azienda Elettrica Prova','2025-03-05 Laboratorio Prova','2025-01-31 Ditta Finta']
const areas=['Casa','Salute','Imposte']
function filename(i){
  const name=names[i]
  return g('aria-label="'+name+'"',text(0,28,name.slice(0,10),29,'deep')+
    text(0,66,name.slice(11),34,'print','s',390))
}
function scanner(){
  // Il prossimo originale scende dietro il corpo dello scanner.
  defs+='<clipPath id="ingresso"><path d="M0 -60H372V195H0Z"/></clipPath>'
  const originals=repeat(3,i=>{
    const start=i*30
    anim('feed'+i,'transform:translateY('+(i?200:0)+'px)',[
      [0,'transform:translateY('+(i?200:0)+'px)'],
      ...(i?[[start-7,'transform:translateY(200px)'],[start,'transform:translateY(0)']]:[]),
      [start+3,'transform:translateY(0)'],[start+8,'transform:translateY(200px)'],
      [93,'transform:translateY(200px)'],[100,'transform:translateY('+(i?200:0)+'px)']
    ],18,lead)
    return cl('feed'+i,at(186,181,page(i),1.19,-3))
  })
  return fade(.13,rect(6,396,364,28,14,'shade'))+
    rect(44,54,282,258,22,'side')+rect(50,54,270,220,16,'metal')+
    at(111,143,page(2),1.05,-12)+at(260,119,page(1),1.06,11)+
    g('clip-path="url(#ingresso)"',originals)+
    fill('M15 226 51 174Q56 166 72 166H299Q315 166 321 174L357 226Z','top')+
    rect(0,202,372,208,32,'side')+rect(0,194,372,198,32,'metal')+
    rect(0,194,372,123,29,'white')+
    rect(34,298,304,83,16,'dark')+
    fill('M59 369H313L351 465Q354 478 337 478H35Q19 478 22 465Z','metal')+
    fill('M71 369H301L331 459H41Z','top')+
    rect(61,329,250,11,5,'side')+rect(61,333,250,11,5,'shade')+
    at(34,218,mark(),.73)+rect(227,226,100,41,20,'top')+dot(304,246,15,'blue')+
    pen('M244 246h7m9 0h7','side',5)
}
const folderY=i=>18+i*190
function pocket(i){
  return at(620,folderY(i),
    fade(.12,rect(4,45,540,132,17,'shade'))+
    fill('M0 145V21Q0 5 16 5H128Q141 5 151 17L165 32H523Q540 32 540 49V145Z','deep')+
    rect(15,14,480,110,10,'rule')+rect(37,21,489,110,9,'top')+
    rect(23,28,494,104,9,'sheet')+
    cl('blank'+i,at(48,49,rect(0,0,47,44,6,'top')+rect(68,5,275,9,4,'rule')+rect(68,27,201,8,4,'top')))+
    fill('M0 126Q0 110 16 110H142L160 102Q167 99 176 99H524Q540 99 540 115V154Q540 170 524 170H16Q0 170 0 154Z','blue')+
    at(28,122,symbol(i,'white'),.89)+text(90,153,areas[i],42,'white','t')+
    cl('done'+i,pen('M478 135l10 10 22 -24','white',6)))
}
// Apri il ciclo con la prima bolletta già a metà della fessura.
const lead=-.73
const pos=(x,y,r=0,k=1)=>'transform:translate('+x+'px,'+y+'px) rotate('+r+'deg) scale('+k+')'
function opening(){
  // Un solo foglio opaco dalla fessura alla cartella. Il ritaglio si apre
  // soltanto quando anche il bordo posteriore ha lasciato lo scanner.
  const routes=repeat(3,i=>{
    const tip=[149,319,493][i]
    const curve='M427 395C511 395 492 '+tip+' 591 '+tip
    const arrow=g('stroke-dasharray="5 17"',pen(curve,'active',7))+
      at(595,tip,pen('M-20 -17 0 0 -20 17','active',7))
    const start=i*30
    opacity('route'+i,i===0 ? .7 : 0,i?
      [[0,0],[start-2,0],[start+1,.7],[start+6,.7],[start+9,0],[100,0]]:
      [[0,.7],[6,.7],[9,0],[90,0],[94,.7],[100,.7]],18,lead)
    return cl('route'+i,arrow)
  })
  const scene=at(36,62,scanner())+routes+repeat(3,pocket)
  return scene+repeat(3,i=>{
    const y=folderY(i), start=i*30
    const offset=steps=>steps.map(([p,s])=>[p+start,s])
    // Esplicitare lo stato iniziale anche quando la versione ferma è completa.
    const cycle=steps=>[[0,0],...offset(steps),[94,1],[99,0],[100,0]]
    const done=cycle([[26,0],[28,1]])
    opacity('done'+i,1,done,18,lead)
    opacity('blank'+i,0,cycle([[22,0],[24,1]]).map(([p,n])=>[p,1-n]),18,lead)
    opacity('label'+i,1,cycle([[11,0],[14,1]]),18,lead)
    opacity('paper'+i,1,[[0,1],[94,1],[99,0],[100,0]],18,lead)
    opacity('shadow'+i,0,[[0,1],...offset([[23,1],[25,0]]),[100,0]],18,lead)
    const gate='clip-path:inset(398px 0 0 0) view-box',free='clip-path:inset(0) view-box'
    anim('slot'+i,free,[[0,gate],...offset([[7,gate],[8,free]]),[100,free]],18,lead)
    // Le due componenti della curva cambiano velocità in momenti diversi.
    // La miniatura si accosta alla sinistra del nome prima di entrare.
    function move(name,steps){
      const first=steps[0][1], last=steps.at(-1)[1]
      const frames=offset(steps)
      if(frames[0][0]>0)frames.unshift([0,first])
      anim(name+i,last,[...frames,[100,last]],18,lead)
    }
    move('across',[[7,pos(222,0)],[14,pos(505,0)],[20,pos(505,0)],[26,pos(690,0)]])
    move('fly',[[0,pos(0,294,0,.78)],[7,pos(0,491,0,.78)],[9,pos(0,445,-18,.8)],
      [14,pos(0,252,7,.86)],[20,pos(0,243,4,.86)],[25,pos(0,y+53,-5,.34)],[27,pos(0,y+68,-3,.32)]])
    move('slide',[[20,pos(211,0)],[24,pos(732,0)]])
    const hover=i===0?48:363
    move('name',[[11,pos(0,hover+32)],[14,pos(0,hover+9)],[20,pos(0,hover)],
      [25,pos(0,y+13)],[27,pos(0,y+28)]])
    return cl('paper'+i,
      cl('slot'+i,cl('across'+i,cl('fly'+i,page(i))))+
      cl('label'+i,cl('slide'+i,cl('name'+i,
        cl('shadow'+i,fade(.18,rect(-14,7,418,76,10,'shade')))+
        rect(-14,0,418,76,10,'sheet')+filename(i)))))
  })
}

// Il foglio resta leggibile mentre i campi vengono riconosciuti uno alla volta.
function journey(){
  const fields=[
    [114,78,387,'Azienda Elettrica Prova',36],
    [78,245,230,'Mario Prova',37],
    [78,399,233,'CHF 487.35',40],
    [339,399,198,'16.03.2025',38]
  ]
  const highlights=fields.map(([x,y,w,label,size],i)=>{
    const start=6+9*i
    opacity('field'+i,1,[[0,0],[start,0],[start+5,1],[90,1],[98,0],[100,0]])
    return cl('field'+i,rect(x-9,y-37,w+18,51,6,'warm'))+text(x,y,label,size,'print','s',w)
  }).join('')
  const bill=fade(.13,rect(42,42,533,590,14,'shade'))+
    fill('M54 30H512L572 90V608Q572 620 560 620H54Q42 620 42 608V42Q42 30 54 30','sheet')+
    fill('M512 30V78Q512 90 524 90H572Z','rule')+
    at(67,47,symbol(0,'blue'),.9)+
    text(78,157,'Fattura',56,'print','t')+
    text(78,201,'Intestata a',30,'deep')+
    pen('M80 293H515M80 310H385','rule',7)+
    text(78,357,'Importo',30,'deep')+text(339,357,'Scadenza',30,'deep')+
    pen('M43 452H571','rule',2)+at(79,480,qr(),2.22)+
    repeat(4,j=>rect(218,489+j*26,[264,184,292,152][j],8,4,'rule'))+highlights
  opacity('stored',1,[[0,0],[44,0],[54,1],[89,1],[98,0],[100,0]])
  opacity('due',1,[[0,0],[61,0],[71,1],[89,1],[98,0],[100,0]])
  anim('insert','transform:none',[[0,'transform:translateY(-30px)'],[44,'transform:translateY(-30px)'],
    [56,'transform:translateY(0)'],[100,'transform:translateY(0)']])
  const folder=at(624,30,
    fill('M0 182V20Q0 0 20 0H163Q179 0 192 16L211 37H510Q534 37 534 57V182Z','deep')+
    rect(15,43,493,128,10,'rule')+rect(30,50,488,130,10,'top')+
    cl('stored',cl('insert',rect(22,55,490,119,9,'white')+
      at(42,77,symbol(0,'blue'),1.2)+at(109,57,filename(0))))+
    fill('M0 155Q0 137 18 137H175L196 131H516Q534 131 534 149V191Q534 211 514 211H20Q0 211 0 191Z','blue')+
    text(32,192,'Casa',46,'white','t')+text(500,186,'OneDrive',33,'white','s',210,'end'))
  const dueRow=(date,company,price)=>text(33,33,date,33,'active')+
    text(501,33,price,33,'ink','s',220,'end')+text(33,72,company,33)
  const portal=at(624,282,
    rect(0,0,534,338,20,'panel')+at(24,18,mark(),.65)+
    text(98,60,'Scadenze',44,'ink','t')+
    at(0,83,dueRow('28.02.2025','Assicurazione Prova','CHF 312.00'))+
    cl('due',rect(14,172,506,95,12,'pale')+at(0,179,dueRow('16.03.2025','Azienda Elettrica Prova','CHF 487.35')))+
    pen('M25 281H509','line',2)+
    text(28,319,'Spese',29,'sub')+text(235,319,'Spese fisse',29,'sub','s',180,'middle')+
    text(506,319,'Movimenti',29,'sub','s',151,'end'))
  return bill+folder+portal+cl('stored',pen('M583 158h30m-12 -12 12 12 -12 12','active',6))+
    cl('due',pen('M891 249v24m-12 -12 12 12 12 -12','active',5))
}
function lock(c){
  return pen('M9 24V15A13 13 0 0 1 35 15V24',c,6)+rect(0,22,44,33,7,c)+
    dot(22,36,4,'panel')+rect(20,35,4,10,2,'panel')
}
function agents(){
  const on=[[0,0],[9,0],[13,1],[73,1],[77,0],[100,0]]
  opacity('on',0,on)
  opacity('off',1,on.map(([p,n])=>[p,1-n]))
  opacity('startState',0,[[0,1],[6,1],[9,0],[96,0],[99,1],[100,1]])
  opacity('ended',1,[[0,0],[77,0],[81,1],[93,1],[96,0],[100,0]])
  opacity('read',1,[[0,0],[26,0],[32,1],[93,1],[96,0],[100,0]])
  anim('knob','transform:none',on.map(([p,n])=>[p,'transform:translateX('+n*48+'px)']))
  anim('time','stroke-dashoffset:1',[[0,'stroke-dashoffset:0'],[13,'stroke-dashoffset:0'],
    [75,'stroke-dashoffset:1'],[95,'stroke-dashoffset:1'],[100,'stroke-dashoffset:0']],15,0,'linear')
  const timer=dot(96,90,51,'panel')+
    '<circle class="time" cx="96" cy="90" r="51" pathLength="1" stroke-dasharray="1" transform="rotate(-90 96 90)" fill="none" stroke="'+v('active')+'" stroke-width="9"/>'+
    pen('M96 60V90L118 100','ink',6)+dot(96,90,5,'ink')
  const headline=(str)=>text(1150,106,str,40,'active','s',485,'end')
  const header=timer+text(184,108,'Agente MCP',56,'ink','t')+
    cl('startState',headline('Accesso disattivato'))+cl('on',headline('Casa per 1 ora'))+
    cl('ended',headline('Accesso scaduto'))
  function row(i){
    const sw=rect(0,0,110,62,31,'off')+(i?'':cl('on',rect(0,0,110,62,31,'blue')))+
      (i?dot(31,31,24,'white'):cl('knob',dot(31,31,24,'white')))
    const status=i?text(562,85,'Referto chiuso',39,'sub')+at(1010,42,lock('sub')):
      text(562,85,'Bolletta',39)+
      cl('off',at(1010,42,lock('sub')))+
      cl('on',at(1033,69,page(0),.41,-4))
    return at(42,168+i*155,rect(0,0,1116,134,19,'panel')+at(39,36,sw)+
      text(184,84,areas[i],46,'ink','t')+
      (i?at(478,43,symbol(1,'sub'),1.12):at(478,43,symbol(0,'active'),1.12))+
      status)
  }
  const log=at(42,480,rect(0,0,1116,112,19,'panel')+
    pen('M79 40h51M79 57h51M79 74h36M64 40h1M64 57h1M64 74h1','sub',6)+
    text(184,72,'Registro',43,'ink','t')+
    cl('read',pen('M484 58l11 11 23 -26','active',6)+text(562,71,'Bolletta letta',39,'active')))
  return header+row(0)+row(1)+log
}

function social(){
  return at(75,76,mark(),1.32)+text(72,315,'Archivio360',100,'ink','t',660)+
    text(78,410,'Dalla carta sullo scanner',49,'sub')+
    text(78,472,'a un archivio di famiglia',49,'sub')+
    text(78,534,'ordinato e privato.',49,'sub')+
    at(883,247,page(1),1.36,-18)+
    at(1038,246,page(2),1.36,14)+at(964,349,page(0),1.50,-5)+
    at(744,364,fill('M0 61Q0 41 20 41H131L158 17Q165 11 181 11H449Q469 11 469 31V170Q469 192 447 192H22Q0 192 0 170Z','blue')+
      text(36,143,'Archivio',65,'white','t',289)+pen('M365 108l21 21 42 -48','white',12))
}
async function renderSocial(){
  const {chromium}=require('playwright')
  const browser=await chromium.launch({channel:'msedge',args:['--disable-background-networking','--disable-component-update','--disable-sync','--no-proxy-server','--host-resolver-rules=MAP * ~NOTFOUND']})
  try{
    const p=await browser.newPage({offline:true,viewport:{width:1280,height:640},reducedMotion:'reduce'})
    await p.setContent('<body style="margin:0">'+svg(light,1280,640,'Archivio360',social)+'</body>')
    await p.screenshot({path:path.join(out,'anteprima-social.png')})
  }finally{await browser.close()}
}
if(!process.argv.includes('--solo-svg'))renderSocial()
for(const [theme,suffix] of [[light,''],[night,'-scuro']]){
  for(const [name,h,title,draw] of [
    ['apertura',600,'I fogli escono dallo scanner e trovano posto in Casa, Salute e Imposte',opening],
    ['percorso',660,'La fattura di Mario Prova diventa un PDF in Casa e una scadenza nel portale',journey],
    ['agenti',630,'Accesso a Casa per un’ora. Il registro conserva la lettura della bolletta anche dopo la scadenza. Salute resta chiusa.',agents]
  ]){
    const content=svg(theme,1200,h,title,draw)
    if(Buffer.byteLength(content)>=250000)throw Error(name+' supera 250 KB')
    fs.writeFileSync(path.join(out,name+suffix+'.svg'),content)
    // Dentro <img> i browser non passano «riduci movimento» all'SVG: serve un file fermo, scelto da <picture>.
    fs.writeFileSync(path.join(out,name+suffix+'-fermo.svg'),content.replace('@media (prefers-reduced-motion: reduce){*{animation:none!important}}','*{animation:none!important}'))
  }
}
