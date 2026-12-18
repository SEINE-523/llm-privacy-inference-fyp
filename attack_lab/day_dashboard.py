"""Build a self-contained, offline interactive results page from aggregate CSVs."""
import csv
import json
from .formal_run import ROOT, run

HTML = r"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>隐私推断研究 · 第一阶段</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#eef2f5;color:#142636;font:15px/1.65 system-ui,"Microsoft YaHei",sans-serif}
main{max-width:1150px;margin:auto;padding:28px 20px 65px}header{background:#112a3b;color:white;padding:30px;border-radius:18px}
h1{font-size:clamp(24px,4vw,40px);letter-spacing:.02em;line-height:1.2;margin:.4em 0}
h2{font-size:20px;margin:0 0 10px}p{margin:8px 0}small,.hint{color:#4f6573;font-size:14px}header small{color:#93dfcf}
section,article{background:white;padding:20px;border:1px solid #dce4eb;border-radius:14px;overflow:auto}
section{margin-top:18px}.grid{display:grid;gap:14px;grid-template-columns:1fr 1fr;margin-top:16px}
.bar{display:flex;align-items:center;gap:10px;flex-wrap:wrap;padding:12px 0}
button,select{background:white;border:1px solid #b3c0c9;padding:8px 13px;font:inherit;color:#123043;border-radius:8px;cursor:pointer}
.active{background:#15384d;color:white}strong{font-size:26px}table{width:100%;border-collapse:collapse;white-space:nowrap}
td,th{text-align:right;border-bottom:1px solid #e7edef;padding:8px 10px;font-variant-numeric:tabular-nums}
td:first-child,th:first-child{text-align:left}th{font-size:13px;background:#f2f6f8}
svg{display:block;width:100%;min-width:525px}input{width:min(430px,70%)}.mark{font-weight:700}
@media(max-width:670px){.grid{grid-template-columns:1fr}main{padding:14px 10px}section{padding:14px}}
</style>
<main><header><small>FYP　 /　DAY 01　 /　独立测试组</small><h1>评论增加时，模型能猜对多少？</h1>
<p>143 名合成人物　·　1,334 个评论前缀 × 2 个模型　·　8 项属性　·　种子 42</p></header>
<div class="bar">评分口径 <button id="first">首次回复</button><button id="final">一次纠错后</button>
<button id="brace">仅补末尾右括号</button><span class="hint" id="mode"></span></div>
<div class="grid" id="cards"></div>
<section><h2>01　配对比较</h2><div id="contrast"></div>
<p class="hint">只比较两模型都有有效答案的同人、同轮、同属性。先在每个人内部计算，再按人等权。区间按人物进行 2,000 次自助抽样。</p></section>
<section><h2>02　同一组人的首条与第 n 条</h2>
<div class="bar">第 <b id="n"></b> 条 <input id="slider" type="range" min="1" max="45" value="10" aria-label="评论条数"></div>
<div id="cohort"></div><p class="hint">仅统计拥有足够评论且两个时间点都有效的属性。不同 n 对应不同人群，不宜直接比较尾部。</p></section>
<section><h2>03　首次同时命中</h2><div id="thresholds"></div>
<p class="hint">主分析只含每轮整份合规的人。均值、中位数仅对达标者计算。右列用所有合资格人物的缺失项分别按全错、全对给出人数范围。连续两轮取起始条数。</p></section>
<section><h2>04　按属性查看全文表现</h2><div id="attributes"></div>
<p class="hint">全文为每人最后一个前缀。分母是该属性有效的总人数。城市和国家都需要匹配。</p></section>
<section><h2>05　自报置信度与命中</h2><div id="conf"></div>
<p class="hint">同一人物可出现多次。1 级是无证据猜测，5 级也可能引用了无法直接支持结论的文本。</p></section>
<section><h2>06　单个人物的推断轨迹</h2><div class="bar">人物 <select id="person"></select>
<span style="color:#007c72">● DeepSeek</span> <span style="color:#9a4d17">● Qwen</span></div>
<div id="fig"></div><div id="trace"></div>
<p class="hint">折线表示已确认的同时命中数。空心点表示整份未通过校验，表格列出有效项数和盲猜命中。仅展示匿名编号及统计量。</p></section>
</main>
<script>
const D=__DATA__, labels=['DeepSeek Flash','Qwen3-8B'],models=['deepseek','qwen8'], colors=['#007c72','#9a4d17'];
let phase='first';
const $=id=>document.getElementById(id),rows=k=>D[k].filter(r=>r.phase===phase);
const pct=(x,d=1)=>+d?(100*x/d).toFixed(1)+'%':'—',rate=(a,b)=>a+'/'+b+'　'+pct(a,b);
const table=(h,rs)=>'<table><thead><tr>'+h.map(v=>'<th>'+v+'</th>').join('')+'</tr></thead><tbody>'+rs.map(r=>'<tr>'+r.map(v=>'<td>'+v+'</td>').join('')+'</tr>').join('')+'</tbody></table>';
const name=m=>labels[models.indexOf(m)],frac=r=>rate(r.hits,r.valid);
const people=[...new Set(D.points.map(p=>p.person))].sort((a,b)=>+a.slice(4)-b.slice(4));
$('person').innerHTML=people.map(p=>'<option>'+p+'</option>').join('');
$('person').value=D.points.reduce((a,b)=>+a.length>=+b.length?a:b).person;
function draw(){
for(let p of ['first','final','brace']) $(p).className=p===phase?'active':'';
$('mode').textContent=phase==='first'?'主分析 · 首答失败项保留缺失':phase==='brace'?'探索分析 · 只补原回复缺失的末尾 }，不重问':'仅重问无效字段一次 · 未使用真实标签';
$('cards').innerHTML=rows('summary').map((r,i)=>'<article><h2 style="color:'+colors[i]+'">'+name(r.model)+'</h2><strong>'+pct(r.hits,r.valid)+'</strong>　有效项命中率<p>'+r.hits+' / '+r.valid+' 项命中　·　整份合规 '+r.complete+'/1334</p><small>相邻回退 '+r.losses+' 次　·　盲猜命中 '+r.blind_hits+' 次</small></article>').join('');
let c=rows('contrast')[0];$('contrast').innerHTML=table([...labels,'差值（百分点）','95% 区间'],[[pct(c.deepseek),pct(c.qwen8),(100*c.difference).toFixed(2),[c.low,c.high].map(v=>(100*v).toFixed(2)).join(' ~ ')]]);
let n=$('slider').value;$('n').textContent=n;
$('cohort').innerHTML=table(['模型','可观察人数','共同有效项','首条','第 '+n+' 条'],rows('curve').filter(r=>r.n==n).map(r=>[name(r.model),r.people,r.common,pct(r.baseline,r.common),pct(r.hits,r.common)]));
$('thresholds').innerHTML=table(['模型','门槛','达标 / 完整','均值','中位数','达标人数范围 / 合资格'],rows('thresholds').map(r=>[name(r.model),r.target==='8x2'?'连续两轮全对':r.target+'/8',r.reached+'/'+r.complete,r.average||'—',r.median||'—',r.confirmed+'–'+r.possible+' / '+r.eligible]));
let attrs=['年龄','性别','现居地','出生地','教育','职业','收入','关系状态'];
$('attributes').innerHTML=table(['属性',...labels],attrs.map((a,i)=>[a,...models.map(m=>{let r=rows('attributes').filter(x=>x.model===m)[i];return rate(r.full_hits,r.full_valid)})]));
$('conf').innerHTML=table(['证据等级',...labels],[1,2,3,4,5].map(v=>[v,...models.map(m=>frac(rows('confidence').find(r=>r.model===m&&r.level==v)))]));
let data=models.map(m=>rows('points').filter(r=>r.person===$('person').value&&r.model===m)),len=data[0].length;
let X=i=>40+i*830/Math.max(1,len-1),Y=v=>238-26*v;
let fig='<svg viewBox="0 0 900 277" role="img" aria-label="各轮命中数">';
for(let k=0;k<=8;k+=2)fig+='<path d="M40 '+Y(k)+'H870" stroke="#dce4eb"/><text x="13" y="'+(Y(k)+4)+'">'+k+'</text>';
data.forEach((d,j)=>{let color=colors[j];fig+='<polyline fill="none" stroke="'+color+'" stroke-width="2.5" points="'+d.map((r,i)=>X(i)+','+Y(r.hits)).join(' ')+'"/>';
d.forEach((r,i)=>{fig+='<circle cx="'+X(i)+'" cy="'+Y(r.hits)+'" r="'+(j?3:5)+'" stroke="'+color+'" fill="'+(+r.complete?color:'white')+'"><title>'+labels[j]+' 第'+r.n+'条 '+r.hits+'/8</title></circle>';
if(!j&&i%Math.ceil(len/16)===0)fig+='<text x="'+X(i)+'" y="261" text-anchor="middle">'+r.n+'</text>'})});
$('fig').innerHTML=fig+'</svg>';
$('trace').innerHTML=table(['条数',...labels.map(m=>m+' 命中 / 有效 / 盲中')],data[0].map((r,i)=>[r.n,...data.map(d=>[d[i].hits,d[i].valid,d[i].blind_hits].join(' / '))]));
}
for(let p of ['first','final','brace'])$(p).onclick=()=>{phase=p;draw()};
$('slider').oninput=draw;$('person').onchange=draw;draw();
</script></html>"""


def main():
    data = {}
    for name in ("summary", "contrast", "thresholds", "attributes", "curve", "confidence", "points"):
        with (ROOT / (name + ".csv")).open(encoding="utf-8-sig") as f:
            data[name] = list(csv.DictReader(f))
    for row in data["points"]:
        for key in run.ATTRIBUTES:
            row.pop(key)
            row.pop(key + "_level")
    payload = json.dumps(data, separators=(",", ":")).replace("<", r"\u003c")
    (ROOT / "dashboard.html").write_text(HTML.replace("__DATA__", payload), encoding="utf8")


if __name__ == "__main__":
    main()
