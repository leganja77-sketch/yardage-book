// 공개 전 점검: 앱(index.html)의 홀 만들기 코드를 그대로 돌려 목록과 실제 책이 맞는지 본다.
//   node tools/check_courses.js          점검만
//   node tools/check_courses.js --write  courses.json의 홀 수(h)와 번호를 추정한 홀 수(gn)를 고친다
const fs=require('fs'),path=require('path'),R=path.join(__dirname,'..')+'/',write=process.argv.includes('--write');
const src=fs.readFileSync(R+'index.html','utf8'),grab=(a,b)=>{const i=src.indexOf(a);if(i<0)throw Error('앱 코드가 바뀜: '+a);return src.slice(i,src.indexOf(b,i))};
const F=new Function(`const rad=d=>d*Math.PI/180;${grab('function dist(a,b)','const YD')}const path=h=>[h.tee,...h.targets,h.green].filter(Boolean);${src.match(/^const M=.*$/m)[0]}
${grab('function segDist','function fb(h)')}${grab('function keyPoints','/* 사람이')}${grab('function buildCourse','let list=[]')}return{buildCourse,path,dist}`)();
const P=R+'data/courses.json',raw=fs.readFileSync(P,'utf8'),J=JSON.parse(raw),out={수불일치:[],번호추정:[],길이이상:[]};let n=0,holes=0;
for(const c of J.courses){if(!c.h)continue;n++;const a=F.buildCourse(JSON.parse(fs.readFileSync(R+`data/c/${c.id}.json`,'utf8')));holes+=a.length;const g=a.filter(h=>h.guess).length;
  if(a.length!==c.h)out.수불일치.push(`${c.n}: 목록 ${c.h}, 책 ${a.length}`);if(g)out.번호추정.push(`${c.n}: ${g}/${a.length}${c.draft?' (AI 초안)':''}`);
  for(const h of a){const p=F.path(h),l=p.slice(1).reduce((s,q,i)=>s+F.dist(p[i],q),0);if(l<60||h.par===3&&l>270||h.par===4&&(l<200||l>500)||h.par===5&&l<380)out.길이이상.push(`${c.n} ${h.lab}번 파${h.par} ${Math.round(l)}m`)}
  c.h=a.length;if(g)c.gn=g;else delete c.gn}
console.log(`${n}곳 ${holes}홀`);for(const k in out)console.log(`\n[${k}] ${out[k].length}\n`+out[k].join('\n'));
if(write){const nl=raw.includes('},\n');fs.writeFileSync(P,nl?JSON.stringify(J).replace(/\},\{"id"/g,'},\n{"id"'):JSON.stringify(J));console.log('\ncourses.json 저장')}else if(out.수불일치.length)process.exitCode=1;
