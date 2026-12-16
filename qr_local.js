// local QR encoder (byte mode, error correction L, versions 1-6): no network, no library
function qrMatrix(text){
 const data=[...new TextEncoder().encode(text)],T=[null,[19,7,1],[34,10,1],[55,15,1],[80,20,1],[108,26,1],[136,18,2]],AL=[0,[],[6,18],[6,22],[6,26],[6,30],[6,34]];
 let ver=1;while(ver<=6&&data.length>T[ver][0]-2)ver++;if(ver>6)return null;
 const [dcw,ecl,nb]=T[ver],size=17+4*ver,bits=[],put=(v,n)=>{for(let i=n-1;i>=0;i--)bits.push((v>>>i)&1)};
 put(4,4);put(data.length,8);data.forEach(b=>put(b,8));put(0,Math.min(4,dcw*8-bits.length));while(bits.length%8)bits.push(0);
 for(let p=0xEC;bits.length<dcw*8;p^=0xEC^0x11)put(p,8);
 const cw=[];for(let i=0;i<bits.length;i+=8){let v=0;for(let j=0;j<8;j++)v=v<<1|bits[i+j];cw.push(v)}
 const EXP=new Array(512),LOG=new Array(256);{let x=1;for(let i=0;i<255;i++){EXP[i]=x;LOG[x]=i;x<<=1;if(x&256)x^=0x11D}for(let i=255;i<512;i++)EXP[i]=EXP[i-255]}
 const mul=(a,b)=>a&&b?EXP[LOG[a]+LOG[b]]:0;
 let gen=[1];for(let i=0;i<ecl;i++){const n=new Array(gen.length+1).fill(0);gen.forEach((c,j)=>{n[j]^=c;n[j+1]^=mul(c,EXP[i])});gen=n}
 const per=dcw/nb,blocks=[],ecs=[];for(let b=0;b<nb;b++){const d=cw.slice(b*per,(b+1)*per),res=new Array(ecl).fill(0);
  d.forEach(x=>{const f=x^res.shift();res.push(0);for(let i=0;i<ecl;i++)res[i]^=mul(gen[i+1],f)});blocks.push(d);ecs.push(res)}
 const all=[];for(let i=0;i<per;i++)blocks.forEach(b=>all.push(b[i]));for(let i=0;i<ecl;i++)ecs.forEach(b=>all.push(b[i]));
 const M=Array.from({length:size},()=>new Array(size).fill(false)),F=Array.from({length:size},()=>new Array(size).fill(false));
 const setF=(x,y,d)=>{if(x>=0&&y>=0&&x<size&&y<size){M[y][x]=d;F[y][x]=true}};
 for(let i=0;i<size;i++){setF(6,i,i%2===0);setF(i,6,i%2===0)}
 const finder=(x,y)=>{for(let dy=-4;dy<=4;dy++)for(let dx=-4;dx<=4;dx++){const d=Math.max(Math.abs(dx),Math.abs(dy));setF(x+dx,y+dy,d!==2&&d!==4)}};
 finder(3,3);finder(size-4,3);finder(3,size-4);
 const ap=AL[ver];ap.forEach((a,i)=>ap.forEach((b,j)=>{if((i===0&&j===0)||(i===0&&j===ap.length-1)||(i===ap.length-1&&j===0))return;for(let dy=-2;dy<=2;dy++)for(let dx=-2;dx<=2;dx++)setF(a+dx,b+dy,Math.max(Math.abs(dx),Math.abs(dy))!==1)}));
 const fmt=mask=>{const d=(1<<3)|mask;let r=d;for(let i=0;i<10;i++)r=(r<<1)^((r>>>9)*0x537);const b=((d<<10)|r)^0x5412,g=i=>((b>>>i)&1)===1;
  for(let i=0;i<=5;i++)setF(8,i,g(i));setF(8,7,g(6));setF(8,8,g(7));setF(7,8,g(8));for(let i=9;i<15;i++)setF(14-i,8,g(i));
  for(let i=0;i<8;i++)setF(size-1-i,8,g(i));for(let i=8;i<15;i++)setF(8,size-15+i,g(i));setF(8,size-8,true)};
 fmt(0);
 let k=0;const total=all.length*8;for(let right=size-1;right>=1;right-=2){if(right===6)right=5;for(let v=0;v<size;v++)for(let j=0;j<2;j++){const x=right-j,y=((right+1)&2)===0?size-1-v:v;if(!F[y][x]&&k<total){M[y][x]=((all[k>>>3]>>>(7-(k&7)))&1)===1;k++}}}
 const MASK=[(x,y)=>(x+y)%2===0,(x,y)=>y%2===0,(x,y)=>x%3===0,(x,y)=>(x+y)%3===0,(x,y)=>(Math.floor(x/3)+Math.floor(y/2))%2===0,(x,y)=>x*y%2+x*y%3===0,(x,y)=>(x*y%2+x*y%3)%2===0,(x,y)=>((x+y)%2+x*y%3)%2===0];
 const apply=m=>{for(let y=0;y<size;y++)for(let x=0;x<size;x++)if(!F[y][x]&&MASK[m](x,y))M[y][x]=!M[y][x]};
 const pen=()=>{let p=0;for(let y=0;y<size;y++){let run=1;for(let x=1;x<size;x++){if(M[y][x]===M[y][x-1])run++;else{if(run>=5)p+=run-2;run=1}}if(run>=5)p+=run-2}
  for(let x=0;x<size;x++){let run=1;for(let y=1;y<size;y++){if(M[y][x]===M[y-1][x])run++;else{if(run>=5)p+=run-2;run=1}}if(run>=5)p+=run-2}
  for(let y=0;y<size-1;y++)for(let x=0;x<size-1;x++)if(M[y][x]===M[y][x+1]&&M[y][x]===M[y+1][x]&&M[y][x]===M[y+1][x+1])p+=3;
  let dark=0;M.forEach(r=>r.forEach(c=>{if(c)dark++}));p+=Math.floor(Math.abs(dark*20-size*size*10)/(size*size))*10;return p};
 let best=0,bp=1e9;for(let m=0;m<8;m++){apply(m);fmt(m);const p=pen();if(p<bp){bp=p;best=m}apply(m)}
 apply(best);fmt(best);return M}
function qrSvg(text){const M=qrMatrix(text);if(!M)return '';const n=M.length,q=2;let d='';M.forEach((r,y)=>r.forEach((c,x)=>{if(c)d+='M'+(x+q)+' '+(y+q)+'h1v1h-1z'}));
 return '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 '+(n+2*q)+' '+(n+2*q)+'" shape-rendering="crispEdges" role="img" aria-label="QR-код для входа через Telegram"><rect width="100%" height="100%" fill="#fff"/><path d="'+d+'" fill="#000"/></svg>'}
