// Eseguire con Node, Playwright ed Edge. Tavole di controllo locali in sorgenti/.
const {chromium}=require('playwright')
const {pathToFileURL}=require('node:url')
const fs=require('node:fs'),path=require('node:path')
const out=path.resolve(__dirname,'..')
;(async()=>{
  const browser=await chromium.launch({channel:'msedge',args:['--disable-background-networking','--disable-component-update','--disable-sync','--no-proxy-server','--host-resolver-rules=MAP * ~NOTFOUND']})
  const still=await chromium.launch({channel:'msedge',args:['--force-prefers-reduced-motion','--disable-background-networking','--disable-component-update','--disable-sync','--no-proxy-server','--host-resolver-rules=MAP * ~NOTFOUND']})
  try{
    const ctx=await browser.newContext({offline:true})
    const p=await ctx.newPage()
    const frozen=await still.newPage({offline:true})
    for(const file of fs.readdirSync(out).filter(f=>f.endsWith('.svg'))){
      const url=pathToFileURL(path.join(out,file)).href
      await p.goto(url)
      const [width,height]=await p.evaluate(()=>{const v=document.documentElement.viewBox.baseVal;return [v.width,v.height]})
      const frames=file.startsWith('apertura')?[0,.5,.95,2.5,4.5,5.5,8,10,11,12,13.5,16]:
        file.startsWith('agenti')?[0,2.5,6,10.5,12.5,13.8]:[0,3,6,8.5,10.5,13]
      for(const w of [380,900]){
        const h=Math.round(w*height/width)
        await p.setViewportSize({width:w,height:h})
        const shots=[]
        for(const t of [...frames,-1]){
          await p.emulateMedia({reducedMotion:t===-1?'reduce':'no-preference'})
          const count=await p.evaluate(t=>{
            const a=document.getAnimations()
            for(const anim of a){anim.pause();anim.currentTime=t*1000}
            return a.length
          },t)
          if((t===-1)!==(count===0))throw Error(file+' animazioni: '+count)
          if(file.startsWith('apertura')){
            const states=await p.evaluate(()=>[0,1,2].map(i=>{
              const opacity=key=>Number(getComputedStyle(document.querySelector('.'+key+i)).opacity)
              return [opacity('label'),opacity('done')]
            }))
            for(const [i,[name,check]] of states.entries()){
              const expected=t===-1||t>=4.5+i*5.4
              if(check!==Number(expected)||name!==Number(t===-1||t>=2+i*5.4))
                throw Error(file+' a '+t+'s, cartella '+i+': '+[name,check])
            }
          }
          shots.push(await p.screenshot())
        }
        await frozen.setViewportSize({width:w,height:h})
        await frozen.setContent('<body style="margin:0"><img width="'+w+'" src="data:image/svg+xml;base64,'+fs.readFileSync(path.join(out,file)).toString('base64')+'">')
        const first=await frozen.screenshot()
        await frozen.waitForTimeout(240)
        if(!first.equals(await frozen.screenshot()))throw Error(file+' immagine in movimento')
        shots.push(first)
        const proof=await ctx.newPage()
        await proof.setViewportSize({width:w*2,height:h*shots.length/2})
        await proof.setContent('<body style="margin:0;display:grid;grid-template-columns:1fr 1fr">'+shots.map(buf=>'<img src="data:image/png;base64,'+buf.toString('base64')+'">').join(''))
        await proof.emulateMedia({reducedMotion:'reduce'})
        await proof.screenshot({path:path.join(__dirname,file+'-'+w+'.png')})
        await proof.close()
      }
      console.log(file)
    }
  }finally{await browser.close();await still.close()}
})()
