"""«Карточки» — HTML-виджет тренажёра (Bot API 10.4 `sendWidget`): только разметка, стиль и скрипт виджета.

Слова приходят в chat_data (`{"f": "🇳🇱", "c": [["de kater", "похмелье"], …]}`), код виджета один на всех.
Ответ — запрос `r:<строка>`: по символу на карточку, «1» — помню, «0» — не помню, «-» — ещё не было.
Строка накопительная, поэтому пропавший запрос (BUSY, RATE_LIMITED) доезжает со следующим нажатием;
«Ещё карточки» — `m:<строка>`: бот записывает ответы и присылает новый набор.
"""
import json

from telegram import InlineKeyboardMarkup

from .navigation import nav_row
from .text import ru_plural

_HTML = """<style>
body{margin:0;font:var(--tg-text-font-size,15px)/1.35 system-ui,sans-serif;color:var(--tg-theme-text-color)}
.w{padding:12px 12px 10px;user-select:none}
.top{display:flex;justify-content:space-between;align-items:center;color:var(--tg-theme-hint-color);font-size:13px}
.bar{height:3px;border-radius:2px;background:var(--tg-theme-secondary-bg-color);margin:8px 0 12px;overflow:hidden}
.bar i{display:block;height:100%;width:0;background:var(--tg-theme-button-color);transition:width .25s}
.card{background:var(--tg-theme-secondary-bg-color);border-radius:14px;min-height:132px;padding:18px 14px;
display:flex;flex-direction:column;justify-content:center;align-items:center;text-align:center;gap:10px}
.t{font-size:24px;font-weight:600;overflow-wrap:anywhere}
.r{font-size:17px;overflow-wrap:anywhere}
.h{color:var(--tg-theme-hint-color);font-size:13px}
.row{display:flex;gap:8px;margin-top:10px}
.row button{flex:1}
.no{background:var(--tg-theme-secondary-bg-color)!important;color:var(--tg-theme-text-color)!important}
.big{font-size:34px;font-weight:700}
</style>
<div class="w"><div class="top"><span id="ttl"></span><span id="cnt"></span></div>
<div class="bar"><i id="pb"></i></div><div class="card" id="cd"></div><div class="row" id="bt"></div>
<div class="h" id="msg" style="text-align:center;margin-top:6px"></div></div>
<script>
const W=window.TelegramWidget;let D={c:[]};try{D=JSON.parse(W.chatData)||D}catch(e){}
const C=D.c||[],N=C.length,K='cards';let S={i:0,a:''};
try{S=JSON.parse(localStorage.getItem(K))||S}catch(e){}
let open=false,sent='';
const $=id=>document.getElementById(id);
function el(t,c,x){const e=document.createElement(t);if(c)e.className=c;if(x!=null)e.textContent=x;return e}
function save(){try{localStorage.setItem(K,JSON.stringify(S))}catch(e){}}
function res(){let s='';for(let k=0;k<N;k++)s+=S.a[k]||'-';return s}
function ask(q,ok){try{W.request(q).then(x=>{const v=x&&x.result;
if(v==='stale'){$('msg').textContent='Карточки устарели — открой их заново в Обучении.';return}
if(ok)ok();$('msg').textContent=''},
e=>{$('msg').textContent=S.i>=N?'Не сохранилось — нажми «Сохранить».':''})}catch(e){}}
function btn(x,f,c){const b=el('button',c,x);b.onclick=f;$('bt').appendChild(b)}
function draw(){const cd=$('cd'),bt=$('bt');cd.textContent='';bt.textContent='';
$('ttl').textContent=(D.f||'')+' Карточки';$('cnt').textContent=Math.min(S.i+1,N)+' / '+N;
$('pb').style.width=(N?S.i/N*100:0)+'%';
if(S.i>=N){const y=(S.a.match(/1/g)||[]).length;$('cnt').textContent=N+' / '+N;
cd.appendChild(el('div','big','Готово'));cd.appendChild(el('div','h','Помню '+y+' из '+N));
if(sent!==res())btn('Сохранить',()=>ask('r:'+res(),()=>{sent=res();draw()}),'no');
btn('Ещё карточки',()=>ask('m:'+res(),()=>{sent=res()}));return}
const c=C[S.i];cd.appendChild(el('div','t',c[0]));
if(open){cd.appendChild(el('div','r',c[1]));
btn('Не помню',()=>mark('0'),'no');btn('Помню',()=>mark('1'))}
else{cd.appendChild(el('div','h','Вспомни перевод'));btn('Показать перевод',()=>{open=true;
W.HapticFeedback&&W.HapticFeedback.selectionChanged();draw()})}}
function mark(v){S.a=S.a.slice(0,S.i)+v;S.i++;open=false;save();const r=res();
ask('r:'+r,()=>{sent=r;if(S.i>=N)draw()});
W.HapticFeedback&&W.HapticFeedback.impactOccurred(v==='1'?'light':'soft');draw()}
draw();W.ready&&W.ready();
</script>"""


def widget_html() -> str:
    return _HTML


def chat_data(flag, cards, limit=1024) -> str:
    """Состояние виджета: флаг и пары «слово → перевод»; лишние карточки с конца отбрасываются, чтобы уложиться
    в 1024 байта chat_data."""
    cards = list(cards)
    while True:
        data = json.dumps({"f": flag, "c": cards}, ensure_ascii=False, separators=(",", ":"))
        if len(data.encode("utf-8")) <= limit or not cards:
            return data
        cards.pop()


def caption(flag, count) -> str:
    """Подпись под виджетом: её же видят клиенты без виджетов."""
    return f"{flag} Карточки · {count} {ru_plural(count, 'слово', 'слова', 'слов')}"


def keyboard(back="m_learn"):
    return InlineKeyboardMarkup([nav_row(back)])
