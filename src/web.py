"""Small web GUI for volvo2mqtt-flat: status, OTP / token input, values, charts, log.
Plain standard library, no external files. Optional password: env WEB_PASSWORD (user: admin)."""
import base64
import json
import logging
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import flat

PASSWORD = os.environ.get("WEB_PASSWORD", "")


def _state_json():
    import volvo
    with flat.lock:
        cars = {}
        for vin, car in flat.state["cars"].items():
            cars[vin] = {"name": car["name"], "values": dict(car["values"])}
        hist = {k: list(v)[-1500:] for k, v in flat.history.items()}
        data = {
            "status": flat.state["status"],
            "error": flat.state["error"],
            "since": flat.state["since"],
            "token_expires_at": flat.state["token_expires_at"],
            "login_at": flat.state["login_at"],
            "login_expires_at": flat.state["login_expires_at"],
            "login_expires_source": flat.state["login_expires_source"],
            "login_days_left": flat.days_left(),
            "token_warn_days": flat.TOKEN_WARN_DAYS,
            "token_valid_days": flat.TOKEN_VALID_DAYS,
            "vcc_keys": _vcc_key_status(volvo.vcc_api_keys),
            "last_update": flat.state["last_update"],
            "cars": cars,
            "history": hist,
            "log": list(flat.log_lines)[-120:],
            "prefix": flat.prefix(),
            "vins": list(volvo.vins),
            "names": {v: flat.car_name(v) for v in volvo.vins},
            "vccapikeys": [k[:4] + "…" + k[-4:] for k in (flat.load_gui_settings().get("vccapikeys") or [])],
            "now": time.time(),
            "scopes": {n: (k in flat.state["scopes"]) for k, n in flat.COMMAND_SCOPES.items()} if flat.state["scopes"] else None,
            "last_command": flat.state["last_command"],
        }
    return json.dumps(data, ensure_ascii=False, default=str)


def _vcc_key_status(keys):
    """VCC-API-Keys maskiert mit Zustand. Ein Ablaufdatum liefert Volvo für die Keys nicht."""
    out = []
    for k in list(keys or []):
        key = str(k.get("key") or "")
        until = k.get("extended_until")
        if k.get("in_use"):
            st = "in Benutzung"
        elif not k.get("extended"):
            st = "funktioniert"
        elif until:
            st = "Tageskontingent aufgebraucht bis " + until.strftime("%d.%m. %H:%M")
        else:
            st = "abgelehnt (ungültig?)"
        out.append({"key": key[:4] + "…" + key[-4:] if len(key) > 8 else "…", "status": st})
    return out


class Handler(BaseHTTPRequestHandler):
    server_version = "volvo2mqtt-flat"

    def log_message(self, fmt, *args):
        logging.debug("web: " + fmt % args)

    def _auth_ok(self):
        if not PASSWORD:
            return True
        h = self.headers.get("Authorization", "")
        if h.startswith("Basic "):
            try:
                user, pw = base64.b64decode(h[6:]).decode().split(":", 1)
                return pw == PASSWORD
            except Exception:
                return False
        return False

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        b = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(b)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(b)

    def _deny(self):
        self.send_response(401)
        self.send_header("WWW-Authenticate", 'Basic realm="volvo2mqtt"')
        self.end_headers()

    def do_GET(self):
        if not self._auth_ok():
            return self._deny()
        if self.path in ("/", "/index.html"):
            return self._send(200, PAGE, "text/html; charset=utf-8")
        if self.path == "/api/state":
            return self._send(200, _state_json())
        return self._send(404, '{"error":"not found"}')

    def do_POST(self):
        if not self._auth_ok():
            return self._deny()
        try:
            n = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(n) or b"{}")
        except Exception:
            return self._send(400, '{"ok":false,"msg":"ungültige Anfrage"}')
        import mqtt
        import volvo
        msg, ok = "", True
        if self.path == "/api/otp":
            ok = mqtt.set_otp(body.get("code", ""))
            msg = "Code übernommen" if ok else "Der Code muss 6 Ziffern haben"
            if ok and flat.state["status"] != "waiting_for_otp":
                msg = "Code gespeichert – es läuft gerade aber kein Login. Erst 'Login starten' klicken."
        elif self.path == "/api/login":
            mqtt.request_login()
            msg = "Login gestartet – gleich kommt eine E-Mail von Volvo mit dem Code"
        elif self.path == "/api/refresh_token":
            tok = str(body.get("token", "")).strip()
            if len(tok) < 10:
                ok, msg = False, "Token zu kurz"
            else:
                volvo.manual_refresh_token = tok
                volvo.login_event.set()
                if flat.state["status"] not in ("login_required", "waiting_for_otp"):
                    # running: try it right away in the background
                    threading.Thread(target=_use_token_now, daemon=True).start()
                msg = "Token übernommen – wird geprüft"
        elif self.path == "/api/vccapikey":
            key = str(body.get("key", "")).strip()
            if len(key) < 16:
                ok, msg = False, "VCC-API-Key zu kurz"
            else:
                keys = [k for k in (flat.load_gui_settings().get("vccapikeys") or []) if k != key]
                flat.save_gui_settings({"vccapikeys": ([key] + keys)[:3]})
                msg = "VCC-API-Key gespeichert – wirkt nach Neustart des Containers"
        elif self.path == "/api/update":
            threading.Thread(target=lambda: mqtt.update_car_data(True), daemon=True).start()
            msg = "Aktualisierung angefordert"
        else:
            return self._send(404, '{"ok":false,"msg":"unbekannt"}')
        logging.info("web: %s -> %s", self.path, msg)
        return self._send(200, json.dumps({"ok": ok, "msg": msg}, ensure_ascii=False))


def _use_token_now():
    import volvo
    tok, volvo.manual_refresh_token = volvo.manual_refresh_token, None
    if tok and volvo._try_refresh_token(tok):
        flat.set_status("running")


def start(port):
    def run():
        try:
            srv = ThreadingHTTPServer(("0.0.0.0", port), Handler)
            logging.info(f"Web GUI on port {port}")
            srv.serve_forever()
        except Exception as e:
            logging.error(f"Web GUI could not start: {e}")
    threading.Thread(target=run, name="web_thread", daemon=True).start()


PAGE = r"""<!doctype html>
<html lang="de"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Volvo2MQTT</title>
<style>
:root{--bg:#f5f6f8;--card:#fff;--fg:#1b1f24;--mut:#66707c;--line:#e3e6ea;--acc:#1c6bd6;--ok:#1f9d55;--warn:#d98a00;--bad:#d64545;--c1:#1c6bd6;--c2:#16a085;--c3:#8e44ad;--c4:#e67e22}
@media (prefers-color-scheme:dark){:root{--bg:#121417;--card:#1b1e23;--fg:#e8eaed;--mut:#9aa3ad;--line:#2b3037;--acc:#5b9cff;--c1:#5b9cff;--c2:#3ccf9e;--c3:#b583e0;--c4:#f0a050}}
*{box-sizing:border-box}body{margin:0;font:15px/1.45 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;background:var(--bg);color:var(--fg)}
header{display:flex;align-items:center;gap:12px;padding:14px 16px;border-bottom:1px solid var(--line);background:var(--card);position:sticky;top:0;z-index:2}
header h1{font-size:17px;margin:0;font-weight:600}.pill{padding:3px 10px;border-radius:99px;font-size:13px;font-weight:600;color:#fff}
main{max-width:1100px;margin:0 auto;padding:16px;display:grid;gap:16px;grid-template-columns:minmax(0,1fr)}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:16px}
.card h2{font-size:14px;text-transform:uppercase;letter-spacing:.04em;color:var(--mut);margin:0 0 12px}
.grid{display:grid;gap:16px;grid-template-columns:repeat(auto-fit,minmax(min(320px,100%),1fr))}.grid>*{min-width:0}
.kpis{display:grid;gap:12px;grid-template-columns:repeat(auto-fit,minmax(150px,1fr))}
.kpi .v{font-size:clamp(20px,5vw,28px);overflow-wrap:anywhere;font-weight:650;font-variant-numeric:tabular-nums}.kpi .l{color:var(--mut);font-size:13px}.kpi .t{color:var(--mut);font-size:12px}
input{width:100%;padding:9px 10px;border:1px solid var(--line);border-radius:7px;background:var(--bg);color:var(--fg);font:inherit}
button{padding:9px 14px;border:0;border-radius:7px;background:var(--acc);color:#fff;font:inherit;font-weight:600;cursor:pointer}
button.sec{background:transparent;color:var(--acc);border:1px solid var(--acc)}
.row{display:flex;gap:8px;margin:6px 0 12px}.row input{flex:1;min-width:0}
.msg{min-height:20px;font-size:13px;color:var(--mut)}
table{width:100%;border-collapse:collapse;font-size:14px}#vals{table-layout:fixed}#vals td{overflow-wrap:anywhere}#vals .lng{display:-webkit-box;-webkit-line-clamp:3;-webkit-box-orient:vertical;overflow:hidden;text-align:left}td,th{padding:6px 8px;border-bottom:1px solid var(--line);text-align:left;vertical-align:top}
th{color:var(--mut);font-weight:500;font-size:13px}td.num{font-variant-numeric:tabular-nums;text-align:right}
.old{color:var(--warn)}.log{font:12px/1.4 ui-monospace,Consolas,monospace;white-space:pre-wrap;max-height:300px;overflow:auto;color:var(--mut)}
.chart svg{width:100%;height:auto;display:block}.chart .h{display:flex;justify-content:space-between;align-items:baseline}
.chart .h b{font-size:15px}.chart .h span{color:var(--mut);font-size:13px}
.tabs{display:flex;gap:6px;margin-bottom:10px}.tabs button{padding:4px 10px;font-size:13px}
.hint{color:var(--mut);font-size:13px;margin:0 0 8px}
</style></head><body>
<header><h1>Volvo2MQTT</h1><span id="pill" class="pill" style="background:var(--mut)">…</span><span id="err" style="color:var(--mut);font-size:13px"></span></header>
<main>
<section class="card"><h2>Fahrzeug</h2><div class="kpis" id="kpis"></div></section>
<div class="grid">
 <section class="card"><h2>Anmeldung</h2>
  <p class="hint">1. „Login starten“ – Volvo schickt eine E-Mail mit 6-stelligem Code.<br>2. Code hier eintragen (10 Minuten Zeit).</p>
  <div class="row"><button id="bLogin">Login starten</button><button class="sec" id="bUpd">Jetzt aktualisieren</button></div>
  <label>OTP-Code aus der E-Mail</label>
  <div class="row"><input id="otp" inputmode="numeric" maxlength="6" placeholder="123456" autocomplete="one-time-code"><button id="bOtp">Senden</button></div>
  <label>Refresh-Token (optional, statt OTP-Login)</label>
  <div class="row"><input id="tok" placeholder="Token einfügen"><button id="bTok">Übernehmen</button></div>
  <label>VCC-API-Key (optional, aus developer.volvocars.com)</label>
  <div class="row"><input id="key" placeholder="Key einfügen"><button id="bKey">Speichern</button></div>
  <div class="msg" id="msg"></div>
  <table id="meta"></table>
 </section>
 <section class="card"><h2>Verlauf</h2>
  <div class="tabs"><button class="sec" data-h="24">24 h</button><button class="sec" data-h="72">3 Tage</button><button class="sec" data-h="336">14 Tage</button></div>
  <div id="charts"></div></section>
</div>
<section class="card"><h2>Alle übertragenen Werte</h2><table id="vals"></table></section>
<section class="card"><h2>Protokoll</h2><div class="log" id="log"></div></section>
</main>
<script>
const $=id=>document.getElementById(id);let S=null,hours=24;
const ST={running:['läuft','var(--ok)'],waiting_for_otp:['wartet auf OTP-Code','var(--warn)'],login_required:['Login nötig','var(--bad)'],error:['Fehler','var(--bad)'],starting:['startet','var(--mut)']};
const fmtT=t=>t?new Date(t*1000).toLocaleString('de-DE',{day:'2-digit',month:'2-digit',hour:'2-digit',minute:'2-digit'}):'–';
const fmtD=t=>t?new Date(t*1000).toLocaleDateString('de-DE',{day:'2-digit',month:'2-digit',year:'numeric'}):'–';
const age=t=>{if(!t)return'';const m=Math.round((Date.now()/1000-t)/60);return m<1?'gerade eben':m<60?`vor ${m} min`:m<2880?`vor ${Math.round(m/60)} h`:`vor ${Math.round(m/1440)} Tagen`};
const carTs=s=>s?Date.parse(s)/1000:null;
async function post(p,b){const r=await fetch(p,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(b||{})});const j=await r.json();$('msg').textContent=j.msg;$('msg').style.color=j.ok?'var(--ok)':'var(--bad)';load()}
$('bLogin').onclick=()=>post('/api/login');$('bUpd').onclick=()=>post('/api/update');
$('bOtp').onclick=()=>{post('/api/otp',{code:$('otp').value});$('otp').value=''};
$('bTok').onclick=()=>{post('/api/refresh_token',{token:$('tok').value});$('tok').value=''};
$('bKey').onclick=()=>{post('/api/vccapikey',{key:$('key').value});$('key').value=''};
document.querySelectorAll('[data-h]').forEach(b=>b.onclick=()=>{hours=+b.dataset.h;draw()});
const esc=x=>String(x).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'})[c]);
function val(v){if(v===null||v===undefined)return'–';if(typeof v==='object')return JSON.stringify(v);if(typeof v==='number')return v.toLocaleString('de-DE');return String(v)}
function loginCell(){const d=S.login_days_left;
 if(d===null||d===undefined)return'<span class="hint">unbekannt – Login-Zeitpunkt nicht gespeichert. Nach dem nächsten OTP-Login („Login starten“) wird er angezeigt.</span>';
 const col=d<0?'var(--bad)':d<=S.token_warn_days?'var(--warn)':'var(--ok)';
 const txt=d<0?`seit ${-d} Tagen überfällig`:`in ${d} Tagen`;
 const src=S.login_expires_source==='estimated'?` <span class="hint">(geschätzt: Login am ${fmtD(S.login_at)} + ${S.token_valid_days} Tage)</span>`:' <span class="hint">(laut Volvo)</span>';
 return `<b style="color:${col}">${fmtD(S.login_expires_at)} – ${txt}</b>${src}`}
function render(){
 const [t,c]=ST[S.status]||[S.status,'var(--mut)'];$('pill').textContent=t;$('pill').style.background=c;
 const d=S.login_days_left,soon=S.status==='running'&&d!==null&&d!==undefined&&d<=S.token_warn_days;
 $('err').textContent=S.error||(soon?(d<0?'Volvo-Login vermutlich abgelaufen – bitte neu einloggen':`Volvo-Login läuft in ${d} Tagen ab – bitte bald neu einloggen`):'');$('err').style.color=!S.error&&soon?'var(--warn)':'var(--mut)';
 const vin=S.vins[0]||Object.keys(S.cars)[0];const car=(S.cars[vin]||{values:{}}).values;
 const K=[['battery_charge_level','Ladestand'],['electric_range','Reichweite'],['charging_system_status','Laden'],['charging_connection_status','Stecker'],['odometer','Kilometerstand'],['average_energy_consumption','Ø Verbrauch']];
 $('kpis').innerHTML=K.filter(k=>car[k[0]]).map(([id,l])=>{const e=car[id];const ts=carTs(e.car_ts);const old=ts&&Date.now()/1000-ts>6*3600;
  return `<div class="kpi"><div class="l">${l}</div><div class="v">${esc(val(e.value))}<small style="font-size:14px;font-weight:400"> ${e.unit||''}</small></div><div class="t ${old?'old':''}">${ts?'Auto: '+age(ts):''}</div></div>`}).join('')||'<span class="hint">Noch keine Daten.</span>';
 $('meta').innerHTML=`<tr><th>MQTT-Präfix</th><td>${S.prefix}/${S.names[vin]||vin}/…</td></tr><tr><th>Letzte Abfrage</th><td>${fmtT(S.last_update)} ${age(S.last_update)}</td></tr><tr><th>Neuer Login nötig ab</th><td>${loginCell()}</td></tr><tr><th>Zugriffstoken</th><td>bis ${fmtT(S.token_expires_at)} <span class="hint">(erneuert sich automatisch alle 30 min)</span></td></tr>${S.vcc_keys.length?`<tr><th>VCC-API-Keys</th><td>${S.vcc_keys.map(k=>esc(k.key+': '+k.status)).join('<br>')}<br><span class="hint">Volvo meldet für die Keys kein Ablaufdatum.</span></td></tr>`:''}<tr><th>Status seit</th><td>${fmtT(S.since)}</td></tr>`+`<tr><th>Rechte für Befehle</th><td>${S.scopes?Object.entries(S.scopes).map(([n,ok])=>(ok?'✓ ':'✗ ')+n).join(' · '):'unbekannt (erst nach Login/Token-Erneuerung)'}</td></tr><tr><th>Letzter Befehl</th><td>${esc(S.last_command||'–')}</td></tr>`+(S.vccapikeys.length?`<tr><th>GUI-API-Keys</th><td>${S.vccapikeys.join(', ')}</td></tr>`:'');
 const rows=Object.entries(car).sort((a,b)=>a[0].localeCompare(b[0]));
 $('vals').innerHTML='<colgroup><col style="width:22%"><col style="width:34%"><col style="width:28%"><col style="width:16%"></colgroup><tr><th>Wert</th><th>Topic</th><th style="text-align:right">Inhalt</th><th>vom Auto</th></tr>'+rows.map(([id,e])=>{const ts=carTs(e.car_ts);const v=val(e.value)+' '+(e.unit||'');const lang=v.length>40;
  return `<tr><td>${esc(e.name)}</td><td style="color:var(--mut)">${esc(S.prefix+'/'+(S.names[vin]||vin)+'/'+id)}</td><td class="num"${lang?` title="${esc(v)}"`:''}>${lang?`<span class="lng">${esc(v)}</span>`:esc(v)}</td><td class="${ts&&Date.now()/1000-ts>6*3600?'old':''}">${ts?fmtT(ts):''}</td></tr>`}).join('');
 $('log').textContent=S.log.slice().reverse().join('\n');draw()}
function chart(pts,color,unit,title){
 const W=600,H=170,P={l:52,r:10,t:10,b:22};const now=Date.now()/1000,from=now-hours*3600;
 const p=pts.filter(x=>x[0]>=from);if(p.length<1)return`<div class="chart"><div class="h"><b>${title}</b><span>keine Daten im Zeitraum</span></div></div>`;
 let lo=Math.min(...p.map(x=>x[1])),hi=Math.max(...p.map(x=>x[1]));if(hi-lo<3){lo-=2;hi+=2}const pad=(hi-lo)*.1;lo-=pad;hi+=pad;
 const X=t=>P.l+(t-from)/(now-from)*(W-P.l-P.r),Y=v=>P.t+(1-(v-lo)/(hi-lo))*(H-P.t-P.b);
 let d='';p.forEach((x,i)=>{d+=(i?`H${X(x[0]).toFixed(1)}V${Y(x[1]).toFixed(1)}`:`M${X(x[0]).toFixed(1)},${Y(x[1]).toFixed(1)}`)});d+=`H${X(now).toFixed(1)}`;
 let g='';for(let i=0;i<=3;i++){const v=lo+(hi-lo)*i/3;g+=`<line x1="${P.l}" x2="${W-P.r}" y1="${Y(v)}" y2="${Y(v)}" stroke="var(--line)"/><text x="${P.l-6}" y="${Y(v)+4}" text-anchor="end" font-size="11" fill="var(--mut)">${Math.round(v).toLocaleString('de-DE')}</text>`}
 const steps=hours<=24?6:hours<=72?24:48;for(let t=Math.ceil(from/3600/steps)*3600*steps;t<now;t+=3600*steps){const dt=new Date(t*1000);g+=`<text x="${X(t)}" y="${H-6}" text-anchor="middle" font-size="11" fill="var(--mut)">${hours<=24?dt.getHours()+' h':dt.getDate()+'.'+(dt.getMonth()+1)+'.'}</text>`}
 const last=p[p.length-1];g+=`<circle cx="${X(last[0])}" cy="${Y(last[1])}" r="3.5" fill="${color}"/>`;
 return `<div class="chart"><div class="h"><b>${title}</b><span>${last[1].toLocaleString('de-DE')} ${unit}</span></div><svg viewBox="0 0 ${W} ${H}">${g}<path d="${d}" fill="none" stroke="${color}" stroke-width="2"/></svg></div>`}
function draw(){if(!S)return;const vin=S.vins[0]||Object.keys(S.cars)[0];
 const C=[['battery_charge_level','Ladestand','%','var(--c1)'],['electric_range','Reichweite','km','var(--c2)'],['odometer','Kilometerstand','km','var(--c3)'],['average_energy_consumption','Ø Verbrauch','kWh/100 km','var(--c4)']];
 $('charts').innerHTML=C.map(([id,t,u,c])=>chart(S.history[vin+'|'+id]||[],c,u,t)).join('')}
async function load(){try{S=await (await fetch('/api/state')).json();render()}catch(e){$('err').textContent='GUI-Verbindung unterbrochen'}}
load();setInterval(load,15000);
</script></body></html>"""
