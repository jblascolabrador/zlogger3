import collections
import functools
import http.server
import json
import os
import socket
import sys
import threading
import time
import traceback
import webbrowser
from datetime import datetime
from getpass import getpass

import pandas as pd
import requests
from requests.auth import HTTPBasicAuth

PROC = os.environ.get("ZL_PROCESADOS", r"F:\python\web zlogger3\procesados")
SALIDA = os.environ.get("ZL_PANEL", r"F:\python\web zlogger3\panel")
PUERTO = 8080
DIAS_GRAFICA = 30
CODE = {"OCUPADA": 0, "VACIA": 1, "DURMIENDO": 1, "DESCONOCIDO": 3}


def nums(s, nd=2):
    return [0 if pd.isna(v) else round(float(v), nd) for v in s]


def construir():
    res = pd.read_csv(os.path.join(PROC, "resumen_diario.csv"), index_col=0, parse_dates=True)
    seg = pd.read_csv(os.path.join(PROC, "segmentos_puerta.csv"), parse_dates=["INI", "FIN"])
    al = pd.read_csv(os.path.join(PROC, "alertas.csv"))
    ep = pd.read_csv(os.path.join(PROC, "episodios_carga.csv"), parse_dates=["INI"])
    d = pd.read_csv(os.path.join(PROC, "datos_con_ocupacion_final.csv"), parse_dates=["TIMESTAMP"],
                    usecols=["TIMESTAMP", "KW", "T_INTERIOR", "T_EXTERIOR", "ESTADO"])

    # --- días (todos) ---
    dias = []
    for f, r in res.iterrows():
        dias.append({"f": f.strftime("%Y-%m-%d"), "dia": r["DIA"], "per": int(r["PERSONAS"]),
                     "kwh": round(float(r["kWh"]), 2), "altas": round(float(r["kWh_cargas_altas"]), 2),
                     "noche": round(float(r["kWh_23a7"]), 2), "hv": round(float(r["h_VACIA"]), 2),
                     "kv": round(float(r["kWh_VACIA"]), 3), "sal": int(r["SALIDAS"]),
                     "te": round(float(r["T_EXT_MEDIA"]), 1), "ti": round(float(r["T_INT_MEDIA"]), 1),
                     "completo": bool(r["COMPLETO"])})

    # --- por horas (todo el periodo) ---
    d["C"] = d["ESTADO"].map(CODE).fillna(3).astype(int)
    hh = d.groupby(d["TIMESTAMP"].dt.floor("h")).agg(kw=("KW", "mean"), kx=("KW", "max"), ti=("T_INTERIOR", "mean"),
                                                     te=("T_EXTERIOR", "mean"), e=("C", lambda s: int(s.mode().iloc[0])))
    hora = {"t": hh.index.strftime("%Y-%m-%d %H:%M").tolist(), "kw": nums(hh["kw"], 3), "kx": nums(hh["kx"], 2),
            "ti": nums(hh["ti"], 1), "te": nums(hh["te"], 1), "e": hh["e"].tolist()}

    # --- bloques de 5 min (últimos 14 días) ---
    t = d[d["TIMESTAMP"] >= d["TIMESTAMP"].max().normalize() - pd.Timedelta(days=13)].reset_index(drop=True)
    g = t.groupby(t.index // 5)
    m5 = {"t": g["TIMESTAMP"].last().dt.strftime("%Y-%m-%d %H:%M").tolist(), "kw": nums(g["KW"].mean(), 3),
          "e": g["C"].last().tolist()}

    # --- línea de ocupación (todos los días) ---
    dd = d.copy()
    dd["F"] = dd["TIMESTAMP"].dt.strftime("%Y-%m-%d")
    dd["M"] = dd["TIMESTAMP"].dt.hour * 60 + dd["TIMESTAMP"].dt.minute
    linea = []
    for f, gd in dd.groupby("F"):
        runs = (gd["C"] != gd["C"].shift()).cumsum()
        linea.append({"f": f, "r": [[int(s["M"].iloc[0]), int(s["M"].iloc[-1]) + 1, int(s["C"].iloc[0])]
                                    for _, s in gd.groupby(runs)]})

    ult = seg.iloc[-1]
    return {
        "generado": datetime.now().strftime("%d/%m/%Y %H:%M"),
        "ultimo": d["TIMESTAMP"].max().strftime("%d/%m/%Y %H:%M"),
        "primero": d["TIMESTAMP"].min().strftime("%Y-%m-%d"),
        "ultimo_dia": d["TIMESTAMP"].max().strftime("%Y-%m-%d"),
        "estado": {"e": "VACIA" if ult["ESTADO"] == "DURMIENDO" else ult["ESTADO"], "desde": ult["INI"].strftime("%d/%m %H:%M")},
        "dias": dias, "hora": hora, "m5": m5, "linea": linea,
        "alertas": al.fillna("").values.tolist(),
        "ep": [[r["INI"].strftime("%Y-%m-%d %H:%M"), int(r["DURACION_MIN"]), round(float(r["kW_medio"]), 2),
                round(float(r["kWh"]), 2), int(r["EN_VACIA"])] for _, r in ep.iterrows()],
    }


PLANTILLA = r"""<!doctype html>
<html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="refresh" content="300">
<title>Panel Z-Logger3</title>
<style>
:root{--bg:#f6f7f9;--card:#fff;--tx:#1b1f24;--mut:#6b7380;--ln:#e3e6ea;--c1:#2563eb;--c2:#f59e0b;--c3:#16a34a;
--ocu:#bfdbfe;--vac:#fca5a5;--dor:#c4b5fd;--des:#d1d5db}
@media(prefers-color-scheme:dark){:root{--bg:#0f1317;--card:#171c22;--tx:#e8ebef;--mut:#8b94a1;--ln:#262d36;--c1:#60a5fa;
--c2:#fbbf24;--c3:#4ade80;--ocu:#1e3a5f;--vac:#7f2d2d;--dor:#4c3d7a;--des:#3a414b}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--tx);font:14px/1.4 system-ui,sans-serif}
main{max-width:980px;margin:0 auto;padding:12px}h1{font-size:18px;margin:4px 0}h2{font-size:14px;margin:0 0 8px}
.sub{color:var(--mut);font-size:12px;margin-bottom:10px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin-bottom:10px}
.card{background:var(--card);border:1px solid var(--ln);border-radius:12px;padding:12px;margin-bottom:10px}
.grid .card{margin:0}.k{font-size:24px;font-weight:600}.l{color:var(--mut);font-size:12px}
canvas{width:100%;height:200px;display:block}.sc{overflow-x:auto}
table{border-collapse:collapse;width:100%;font-size:12px}th,td{padding:4px 8px;text-align:left;border-bottom:1px solid var(--ln);white-space:nowrap}
th{color:var(--mut);font-weight:500}.row{display:flex;align-items:center;gap:6px;margin:3px 0;font-size:11px;color:var(--mut)}
.row b{width:42px;font-weight:400}.bar{position:relative;flex:1;height:14px;background:var(--des);border-radius:3px;overflow:hidden}
.bar i{position:absolute;top:0;bottom:0}.lg{display:flex;flex-wrap:wrap;gap:10px;font-size:11px;color:var(--mut);margin-top:6px}
.lg span::before{content:"";display:inline-block;width:10px;height:10px;margin-right:4px;border-radius:2px;background:var(--b)}
.ctl{display:flex;flex-wrap:wrap;gap:8px;align-items:center}.ctl label{font-size:12px;color:var(--mut)}.ctl input,.ctl button{font:inherit;color:var(--tx);background:var(--bg);border:1px solid var(--ln);border-radius:8px;padding:5px 8px}.ctl button{cursor:pointer}
#tip{position:fixed;display:none;pointer-events:none;z-index:9;background:var(--card);color:var(--tx);border:1px solid var(--ln);border-radius:8px;padding:6px 8px;font-size:12px;box-shadow:0 2px 8px rgba(0,0,0,.25)}
.vg{display:grid;grid-template-columns:repeat(auto-fit,minmax(115px,1fr));gap:8px;margin:8px 0}.vg div{font-size:12px;color:var(--mut)}.vg b{display:block;font-size:18px;color:var(--tx);font-weight:600}.dot{display:inline-block;width:10px;height:10px;border-radius:50%;margin-right:6px;background:var(--des)}.dot.on{background:var(--c2)}
</style></head><body><main>
<h1>Casa · Z-Logger3</h1>
<div class="sub" id="sub"></div>
<div class="card" id="vivo" style="display:none"><h2>En vivo <span class="l" id="v_est"></span></h2><div class="vg" id="v_val"></div><div class="vg" id="v_luz"></div><canvas id="c_viv" style="height:70px"></canvas><div class="l" id="v_cnt"></div><div class="l">Lo de &laquo;última&raquo; se cuenta desde que arrancó este servidor, y una apertura muy rápida puede no verse.</div></div>
<div class="card ctl"><label>Desde <input type="date" id="d1"></label><label>Hasta <input type="date" id="d2"></label><button id="ant" title="Periodo anterior">&#9664;</button><button id="sig" title="Periodo siguiente">&#9654;</button><button data-r="1">Hoy</button><button data-r="7">7 días</button><button data-r="30">30 días</button><button data-r="0">Todo</button></div>
<div class="grid" id="kpi"></div>
<div class="card"><h2>Energía diaria (kWh) · azul: resto, naranja: cargas altas (&ge;1 kW) · tenue: día incompleto</h2><canvas id="c_dias"></canvas></div>
<div class="card"><h2 id="h_tl"></h2><div id="tl"></div>
<div class="lg"><span style="--b:var(--ocu)">Ocupada</span><span style="--b:var(--vac)">Vacía</span><span style="--b:var(--des)">Desconocido</span></div></div>
<div class="card"><h2 id="h_pot"></h2><canvas id="c_pot"></canvas></div>
<div class="card"><h2 id="h_temp"></h2><canvas id="c_temp"></canvas></div>
<div class="card"><h2>Días del rango</h2><div class="sc"><table id="t_dias"></table></div></div>
<div class="card"><h2>Alertas del rango</h2><div class="sc"><table id="t_al"></table></div></div>
<div class="card"><h2>Cargas altas del rango</h2><div class="sc"><table id="t_ep"></table></div></div>
</main><div id="tip"></div><script>
const D=__DATA__;
const $=i=>document.getElementById(i);
const css=n=>getComputedStyle(document.documentElement).getPropertyValue(n).trim();
const COL=["--ocu","--vac","--dor","--des"];
const E={OCUPADA:"Ocupada",VACIA:"Vacía",DESCONOCIDO:"Desconocido"};
const dm=f=>f.slice(8,10)+"/"+f.slice(5,7);
const lb=t=>dm(t)+" "+t.slice(11,16);
const suma=(a,k)=>a.reduce((s,d)=>s+d[k],0);
const dayAdd=(f,n)=>{const x=new Date(f+"T12:00:00");x.setDate(x.getDate()+n);return x.toISOString().slice(0,10)};
const nDias=(a,b)=>Math.round((new Date(b+"T12:00:00")-new Date(a+"T12:00:00"))/864e5)+1;
let R={a:"",b:""},H={};const CH={},NOM=["Ocupada","Vacía","Vacía","Desconocido"],hm=m=>String(Math.floor(m/60)).padStart(2,"0")+":"+String(m%60).padStart(2,"0");
function setup(id){const c=$(id),r=devicePixelRatio||1,w=c.clientWidth,h=c.clientHeight;c.width=w*r;c.height=h*r;
const x=c.getContext("2d");x.scale(r,r);x.font="11px system-ui";return[x,w,h]}
function axes(x,w,h,pl,pt,pb,mn,mx){x.strokeStyle=css("--ln");x.fillStyle=css("--mut");
for(let i=0;i<=4;i++){const v=mn+(mx-mn)*i/4,y=pt+(h-pt-pb)*(1-i/4);x.beginPath();x.moveTo(pl,y);x.lineTo(w,y);x.stroke();
x.fillText(v.toFixed(mx>10?0:1),2,y+3)}}
function barras(L){const[x,w,h]=setup("c_dias"),n=L.length,pl=30,pt=6,pb=18,
mx=Math.max(1,...L.map(d=>d.kwh))*1.1,bw=(w-pl)/Math.max(n,1),H2=(h-pt-pb)/mx;axes(x,w,h,pl,pt,pb,0,mx);
CH.c_dias={pl,w,n,b:1,t:i=>{const d=L[i];return d?dm(d.f)+" ("+d.dia+")<br>"+d.kwh+" kWh · cargas altas "+d.altas+(d.completo?"":"<br>día incompleto"):""}};
L.forEach((d,i)=>{const X=pl+i*bw+bw*.15,W=Math.max(bw*.7,1),a=(d.kwh-d.altas)*H2,b=d.altas*H2;x.globalAlpha=d.completo?1:.4;
x.fillStyle=css("--c1");x.fillRect(X,h-pb-a,W,a);x.fillStyle=css("--c2");x.fillRect(X,h-pb-a-b,W,b);x.globalAlpha=1;
if(i%Math.ceil(n/10)==0){x.fillStyle=css("--mut");x.fillText(dm(d.f),X-4,h-4)}})}
function lineas(id,lab,ser,bandas,cero,fmt){const[x,w,h]=setup(id),n=lab.length,pl=30,pt=6,pb=18,pw=w-pl,ph=h-pt-pb;
if(n<2){delete CH[id];x.fillStyle=css("--mut");x.fillText("Sin datos en el rango",pl+10,h/2);return}
CH[id]={pl,w,n,t:i=>lab[i]+"<br>"+fmt(i)};
const todo=[].concat(...ser.map(s=>s.v));let mn=cero?0:Math.floor(Math.min(...todo)),mx=Math.max(...todo);if(mx<=mn)mx=mn+1;
if(bandas){bandas.forEach((e,i)=>{if(e>0){x.globalAlpha=.6;x.fillStyle=css(COL[e]);x.fillRect(pl+pw*i/n,pt,Math.max(pw/n,1),ph)}});x.globalAlpha=1}
axes(x,w,h,pl,pt,pb,mn,mx);
ser.forEach(s=>{x.strokeStyle=css(s.c);x.lineWidth=1.5;x.beginPath();s.v.forEach((v,i)=>{const X=pl+pw*i/(n-1),Y=pt+ph*(1-(v-mn)/(mx-mn));i?x.lineTo(X,Y):x.moveTo(X,Y)});x.stroke()});
x.fillStyle=css("--mut");[0,.25,.5,.75,1].forEach(f=>{const i=Math.round((n-1)*f);x.fillText(lab[i],Math.min(pl+pw*f-14,w-60),h-4)})}
function tabla(id,cols,filas){$(id).innerHTML="<tr>"+cols.map(c=>"<th>"+c+"</th>").join("")+"</tr>"+
(filas.length?filas.map(r=>"<tr>"+r.map(v=>"<td>"+v+"</td>").join("")+"</tr>").join(""):"<tr><td>Sin datos</td></tr>")}
function dibujar(){barras(H.dias);lineas("c_pot",H.pot.lab,[{v:H.pot.kw,c:"--c1"}],H.pot.e,true,i=>H.pot.kw[i].toFixed(3)+" kW · "+NOM[H.pot.e[i]]);
lineas("c_temp",H.temp.lab,[{v:H.temp.ti,c:"--c1"},{v:H.temp.te,c:"--c2"}],null,false,i=>"interior "+H.temp.ti[i]+" °C · exterior "+H.temp.te[i]+" °C")}
function sel(P,a,b){const ix=[];P.t.forEach((t,i)=>{const f=t.slice(0,10);if(f>=a&&f<=b)ix.push(i)});return ix}
function aplicar(){const a=R.a,b=R.b,n=nDias(a,b),L=D.dias.filter(d=>d.f>=a&&d.f<=b),C=L.filter(d=>d.completo);
const tot=suma(L,"kwh"),hv=suma(L,"hv"),kv=suma(L,"kv"),al=suma(L,"altas");H.dias=L;
$("kpi").innerHTML=[["Ahora (provisional)",E[D.estado.e]||D.estado.e,"desde "+D.estado.desde],
["Energía del rango",tot.toFixed(1)+" kWh",L.length+" días con datos"],
["Media diaria",C.length?(suma(C,"kwh")/C.length).toFixed(2)+" kWh":"-",C.length+" días completos"],
["Casa vacía",hv.toFixed(1)+" h",suma(L,"sal")+" salidas · "+kv.toFixed(2)+" kWh"],
["Consumo con casa vacía",hv>0?Math.round(kv/hv*1000)+" W":"-","media del rango"],
["Cargas altas (≥1 kW)",al.toFixed(1)+" kWh",tot?Math.round(100*al/tot)+" % de la energía":""]]
.map(k=>'<div class="card"><div class="l">'+k[0]+'</div><div class="k">'+k[1]+'</div><div class="l">'+k[2]+"</div></div>").join("");
const T=D.linea.filter(d=>d.f>=a&&d.f<=b);$("h_tl").textContent="Ocupación por día (0 a 24 h)"+(T.length>31?" · últimos 31 días del rango":"");
H.tl=T.slice(-31);$("tl").innerHTML=H.tl.map((d,k)=>'<div class="row"><b>'+dm(d.f)+'</b><div class="bar" data-i="'+k+'">'+
d.r.map(r=>'<i style="left:'+r[0]/14.4+"%;width:"+(r[1]-r[0])/14.4+"%;background:var("+COL[r[2]]+')"></i>').join("")+"</div></div>").join("");
const f5=n<=3&&D.m5.t.length&&a>=D.m5.t[0].slice(0,10),P=f5?D.m5:D.hora,ix=sel(P,a,b),pk=k=>ix.map(i=>P[k][i]);
H.pot={lab:ix.map(i=>lb(P.t[i])),kw:pk("kw"),e:pk("e")};
$("h_pot").textContent="Potencia (kW), "+(f5?"bloques de 5 min":"media por hora")+" · fondo: vacía";
if(n<=14){const jx=sel(D.hora,a,b),hk=k=>jx.map(i=>D.hora[k][i]);H.temp={lab:jx.map(i=>lb(D.hora.t[i])),ti:hk("ti"),te:hk("te")}}
else H.temp={lab:L.map(d=>dm(d.f)),ti:L.map(d=>d.ti),te:L.map(d=>d.te)};
$("h_temp").textContent="Temperatura (°C), "+(n<=14?"media horaria":"media diaria")+" · azul: interior, naranja: exterior";
tabla("t_dias",["Día","","Pers.","kWh","23-7 h","Vacía h","Salidas","T ext"],
L.slice().reverse().slice(0,60).map(d=>[dm(d.f)+(d.completo?"":" *"),d.dia,d.per,d.kwh,d.noche,d.hv.toFixed(1),d.sal,d.te]));
tabla("t_al",["Fecha","Tipo","Detalle"],D.alertas.filter(r=>r[0]>=a&&r[0]<=b).reverse().slice(0,40));
tabla("t_ep",["Inicio","Min","kW medio","kWh","Min con casa vacía"],
D.ep.filter(r=>r[0].slice(0,10)>=a&&r[0].slice(0,10)<=b).reverse().slice(0,40).map(r=>[lb(r[0])].concat(r.slice(1))))}
function poner(a,b){if(!a||!b)return;const mn=D.primero,mx=D.ultimo_dia;a=a<mn?mn:a>mx?mx:a;b=b>mx?mx:b<mn?mn:b;if(a>b)a=b;
R={a,b};$("d1").value=a;$("d2").value=b;history.replaceState(null,"","#"+a+"_"+b);aplicar();dibujar()}
$("sub").textContent="Último dato: "+D.ultimo+" · panel generado: "+D.generado;
$("d1").min=$("d2").min=D.primero;$("d1").max=$("d2").max=D.ultimo_dia;
document.querySelectorAll("[data-r]").forEach(bt=>bt.onclick=()=>{const k=+bt.dataset.r;poner(k?dayAdd(D.ultimo_dia,1-k):D.primero,D.ultimo_dia)});
$("d1").onchange=()=>poner($("d1").value,R.b);$("d2").onchange=()=>poner(R.a,$("d2").value);
$("ant").onclick=()=>{const n=nDias(R.a,R.b);poner(dayAdd(R.a,-n),dayAdd(R.a,-1))};
$("sig").onclick=()=>{const n=nDias(R.a,R.b);poner(dayAdd(R.b,1),dayAdd(R.b,n))};
const ago=s=>s==null?"—":s<90?"hace "+s+" s":s<5400?"hace "+Math.round(s/60)+" min":"hace "+(s/3600).toFixed(1)+" h";
function sp(h){const[x,w,hh]=setup("c_viv"),v=h.map(p=>p[1]||0),n=v.length;if(n<2)return;const mx=Math.max(...v,.3);
x.strokeStyle=css("--c1");x.lineWidth=1.5;x.beginPath();v.forEach((y,i)=>{const X=w*i/(n-1),Y=hh-4-(hh-14)*y/mx;i?x.lineTo(X,Y):x.moveTo(X,Y)});x.stroke();
x.fillStyle=css("--mut");x.fillText("últimos "+Math.round(n/6)+" min · máx "+mx.toFixed(2)+" kW",4,10)}
async function viv(){let j;try{j=await(await fetch("api/vivo",{cache:"no-store"})).json()}catch(e){$("vivo").style.display="block";$("v_est").textContent="· sin servidor: abre el panel con python generar_panel.py";return}
if(!j.activo){$("vivo").style.display="block";$("v_est").textContent="· desactivado: reinicia el panel y acepta los datos en vivo";return}$("vivo").style.display="block";
const v=j.var||{},a=j.ain||{},d=j.dio||{},f=(x,n)=>x==null?"—":x.toFixed(n);
$("v_est").textContent=j.edad==null?"· sin lecturas: "+j.err:(j.ok?"· actualizado "+ago(j.edad):"· sin conexión con el registrador ("+j.err+"), última lectura "+ago(j.edad));
$("v_val").innerHTML=[["Potencia",f(v.KW,3)+" kW"],["Tensión",f(v.TENSION,1)+" V"],["Intensidad",f(v.INTENSIDAD,2)+" A"],["Frecuencia",f(v.HZ,2)+" Hz"],["cos φ",f(v.COS_FI,2)],["T interior",f(a.T_INTERIOR,1)+" °C"],["T exterior",f(a.T_EXTERIOR,1)+" °C"]].map(k=>"<div>"+k[0]+"<b>"+k[1]+"</b></div>").join("");
const L=(n,on,t1,t0)=>'<div><span class="dot'+(on?" on":"")+'"></span>'+n+"<b>"+(on?t1:t0)+"</b></div>";
$("v_luz").innerHTML=L("Puerta",d.PUERTA_CASA,"abierta","cerrada")+L("Salón y cocina",d.SALON_Y_COCINA,"presencia","sin presencia")+L("Habitaciones",d.HABITACIONES,"presencia","sin presencia")+L("Día / noche",d.DIA_NOCHE,"noche","día")+
"<div>Última presencia<b>"+ago(j.ult_pres)+"</b></div><div>Última puerta abierta<b>"+ago(j.ult_puerta)+"</b></div>";
$("v_cnt").textContent=(j.cnt&&j.cnt.length)?"Contadores del registrador: "+j.cnt.map(c=>c[0]+" "+c[1]).join(" · "):"";
sp(j.hist||[])}
const tip=$("tip");
function mostrar(h,e){if(!h){tip.style.display="none";return}tip.innerHTML=h;tip.style.display="block";
const p=e.touches?e.touches[0]:e;tip.style.left=Math.max(4,Math.min(p.clientX+12,innerWidth-tip.offsetWidth-4))+"px";
tip.style.top=Math.max(4,p.clientY-tip.offsetHeight-8)+"px"}
["c_dias","c_pot","c_temp"].forEach(id=>{const c=$(id),mv=e=>{const k=CH[id];if(!k)return mostrar();const p=e.touches?e.touches[0]:e,
px=p.clientX-c.getBoundingClientRect().left,i=k.b?Math.floor((px-k.pl)/((k.w-k.pl)/k.n)):Math.round((px-k.pl)/(k.w-k.pl)*(k.n-1));
mostrar(i>=0&&i<k.n?k.t(i):"",e)};c.onmousemove=c.ontouchstart=c.ontouchmove=mv;c.onmouseleave=c.ontouchend=()=>mostrar()});
const mt=e=>{const b=e.target.closest(".bar");if(!b)return mostrar();const p=e.touches?e.touches[0]:e,r=b.getBoundingClientRect(),
m=Math.max(0,Math.min(1439,Math.floor((p.clientX-r.left)/r.width*1440))),d=H.tl[+b.dataset.i],q=d.r.find(z=>m>=z[0]&&m<z[1]);
mostrar(dm(d.f)+" "+hm(m)+" · "+NOM[q?q[2]:3],e)};
$("tl").onmousemove=$("tl").ontouchstart=$("tl").ontouchmove=mt;$("tl").onmouseleave=$("tl").ontouchend=()=>mostrar();
const m=location.hash.match(/^#(\d{4}-\d{2}-\d{2})_(\d{4}-\d{2}-\d{2})$/);
m?poner(m[1],m[2]):poner(dayAdd(D.ultimo_dia,-29),D.ultimo_dia);
addEventListener("resize",dibujar);
viv();setInterval(viv,5000);
</script></body></html>
"""


LOGGER = "http://casacebolo.mooo.com/maintenance"
CADA_S = 10   # segundos entre lecturas (el mismo ritmo que las páginas del registrador)
# Solo lecturas fijas: act=0 / id=0, igual que hacen las páginas. Nunca se reenvía nada que venga del navegador.
VIVO = {"activo": False, "t": None, "ok": False, "err": "sin lecturas todavía", "ain": {}, "dio": {}, "var": {},
        "cnt": [], "hist": collections.deque(maxlen=180), "ult_pres": None, "ult_puerta": None}
CERROJO = threading.Lock()


def num(v):
    try:
        return float(v.replace(",", "."))
    except ValueError:
        return None


def leer(s, prog, params, saltar=0):
    r = s.get(f"{LOGGER}/{prog}", params={**params, "sid": str(int(time.time()))}, timeout=8)
    r.raise_for_status()
    filas = [l.split(";", 1) for l in r.text.splitlines()[saltar:] if ";" in l]
    return [(a.strip(), b.strip()) for a, b in filas]


def sondear(s):
    while True:
        try:
            ain = dict(leer(s, "gain.cgi", {"act": "0"}))
            dio = dict(leer(s, "gdio.cgi", {"act": "0"}))
            var = dict(leer(s, "glvar.cgi", {"id": "0"}, saltar=1))
            try:
                cnt = leer(s, "gcnt.cgi", {"act": "0"})
            except Exception:
                cnt = []
            ahora = time.time()
            with CERROJO:
                VIVO["ain"] = {k: num(v) for k, v in ain.items()}
                VIVO["dio"] = {k: v.upper() in ("ON", "1") for k, v in dio.items()}
                VIVO["var"] = {k: num(v) for k, v in var.items()}
                VIVO["cnt"] = [list(c) for c in cnt]
                VIVO["t"], VIVO["ok"], VIVO["err"] = ahora, True, ""
                VIVO["hist"].append([round(ahora), VIVO["var"].get("KW")])
                if VIVO["dio"].get("SALON_Y_COCINA") or VIVO["dio"].get("HABITACIONES"):
                    VIVO["ult_pres"] = ahora
                if VIVO["dio"].get("PUERTA_CASA"):
                    VIVO["ult_puerta"] = ahora
        except Exception as e:
            with CERROJO:
                VIVO["ok"], VIVO["err"] = False, str(e)[:120]
        time.sleep(CADA_S)


class Manejador(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *a, **k):
        super().__init__(*a, directory=SALIDA, **k)

    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.path.split("?")[0] == "/api/vivo":
            ahora = time.time()
            with CERROJO:
                d = dict(VIVO)
                d["hist"] = list(VIVO["hist"])
            for k in ("t", "ult_pres", "ult_puerta"):
                d["edad" if k == "t" else k] = None if d[k] is None else round(ahora - d[k])
            cuerpo = json.dumps(d).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(cuerpo)))
            self.end_headers()
            self.wfile.write(cuerpo)
        else:
            super().do_GET()


def ip_local():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"
    finally:
        s.close()


def main():
    datos = construir()
    os.makedirs(SALIDA, exist_ok=True)
    ruta = os.path.join(SALIDA, "index.html")
    with open(ruta, "w", encoding="utf-8") as f:
        f.write(PLANTILLA.replace("__DATA__", json.dumps(datos, ensure_ascii=False)))
    print("Panel generado:", ruta)
    print(f"Datos hasta {datos['ultimo']} | {len(datos['dias'])} días | {len(datos['alertas'])} alertas")

    if "--archivo" not in sys.argv:
        if input("¿Activar datos en vivo del registrador? (S/n): ").strip().lower() != "n":
            ses = requests.Session()
            ses.auth = HTTPBasicAuth(input("Usuario: "), getpass("Contraseña: "))
            VIVO["activo"] = True
            threading.Thread(target=sondear, args=(ses,), daemon=True).start()
            print(f"Lecturas en vivo cada {CADA_S} s (solo lectura).")
        manejador = Manejador
        print(f"\nPanel en red local: http://{ip_local()}:{PUERTO}  (en el móvil, con la misma wifi)")
        print(f"En este PC: http://localhost:{PUERTO}   |   Ctrl+C para parar")
        try:
            srv = http.server.ThreadingHTTPServer(("0.0.0.0", PUERTO), manejador)
        except OSError:
            raise SystemExit(f"El puerto {PUERTO} ya está en uso: cierra la otra ventana del panel y vuelve a ejecutarlo.")
        webbrowser.open(f"http://localhost:{PUERTO}/")
        srv.serve_forever()
    else:
        webbrowser.open("file:///" + ruta.replace("\\", "/"))


try:
    main()
except KeyboardInterrupt:
    print("\nServidor parado.")
except Exception:
    print("\n*** ERROR ***")
    traceback.print_exc()

input("\nPulsa ENTER para salir...")
