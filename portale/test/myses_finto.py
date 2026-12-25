"""Un mySES inventato, con le stesse pagine e gli stessi nomi dei campi: ingresso, fatture, consumi e immissione. Numeri tutti finti."""
import re
import threading
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

IMPIANTI = {"9000000001": [("19.04.2031", "900000000011"), ("19.07.2031", "900000000012")], "9000000002": [("19.04.2031", "900000000021")]}
CONTRATTI = {"9000000001": "8000000001", "9000000002": "8000000002"}  # il valore interno del campo non è il numero d'impianto
APEX = """<input type=hidden id=pInstance value=777><input type=hidden id=pFlowStepId value=%s><script>
var apex={item:n=>{const e=document.getElementById(n);return{node:e,getValue:()=>e.value,setValue:v=>{e.value=v}}}};</script>"""


def _pdf(numero):
    import pymupdf
    with pymupdf.open() as d:
        d.new_page().insert_text((72, 72), f"Fattura {numero}")
        return d.tobytes()


def avvia(codice=False, elenco=True):
    """(indirizzo, richieste viste, chiudi)."""
    visti = []

    class Sito(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _manda(self, corpo, tipo="text/html; charset=utf-8", **capi):
            b = corpo if isinstance(corpo, bytes) else corpo.encode()
            self.send_response(200)
            for k, v in {"Content-Type": tipo, "Content-Length": str(len(b)), **{k.replace("_", "-"): v for k, v in capi.items()}}.items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(b)

        def _vai(self, dove):
            self.send_response(303)
            self.send_header("Location", dove)
            self.end_headers()

        def _csv(self, q):
            a, b = (datetime.strptime(q[k][0], "%d.%m.%Y") for k in "ab")
            righe = ["Data;Consumi (kWh);Potenza (kW)"]
            while a < b:
                righe.append(f"{a + timedelta(minutes=15):%d.%m.%Y %H:%M};{0.25 if q['k'][0] == '221' or 9 <= a.hour < 17 else 0:.3f};1")
                a += timedelta(minutes=15)
            return self._manda("\n".join(righe), "text/csv", Content_Disposition='attachment; filename="dati.csv"')

        def do_POST(self):
            corpo = self.rfile.read(int(self.headers["Content-Length"])).decode()
            if self.path.startswith("/myses/csv"):
                visti.append("MODULO")
                return self._csv({"k": parse_qs(urlsplit(self.path).query)["k"]} | {k: [v] for k, v in re.findall(r'name="(\w)"\r\n\r\n([^\r]*)', corpo)})
            f = {k: v[0] for k, v in parse_qs(corpo).items()}
            visti.append("POST")
            buono = f.get("u") == "mario@prova.test" and f.get("p") == 'gi"us\\ta è'
            self._vai("/myses/f?p=100:" + ("CODICE:777" if buono and codice else "HOME:777" if buono else "LOGIN_DESKTOP:1"))

        def do_GET(self):
            u = urlsplit(self.path)
            q = parse_qs(u.query)
            p = (q.get("p") or [""])[0].split(":")
            quale = p[1] if len(p) > 1 else ""
            visti.append(quale or u.path)
            if u.path == "/":
                return self._vai("/myses/f?p=100:LOGIN_DESKTOP:1")
            if quale == "LOGIN_DESKTOP":
                return self._manda('<form method=post action=/myses/entra><input id=USERNAME name=u><input id=PASSWORD name=p type=password><button id=ACCEDI>Login</button></form>')
            if quale == "HOME":
                return self._manda(APEX % 1 + "<h1>Benvenuto</h1>")
            if quale == "CODICE":
                return self._manda("<h1>Scrivi il codice ricevuto</h1><input id=codice>")
            if quale == "PDF":
                return self._manda(_pdf(p[3]), "application/pdf")
            if quale == "120":
                n = {v: k for k, v in CONTRATTI.items()}.get((q.get("n") or [""])[0], "9000000001")  # si apre con un impianto già scelto
                righe = "".join(f'<tr><td>{g}</td><td>{x}</td><td>Saldata</td><td><a href="#">vedi</a><a href="f?p=100:PDF:777:{x}">PDF</a></td></tr>' for g, x in IMPIANTI.get(n, []))
                voci = "".join(f'<li onclick="location.href=location.pathname+\'?p=100:120:777&n={CONTRATTI[x]}\'"><span>Stabile, Prova - via Finta 1 - {x}</span></li>' for x in IMPIANTI)
                return self._manda(APEX % 120 + f"""<div id=P120_CONTRACT_NUM_CONTAINER><input id=P120_CONTRACT_NUM value="Stabile, Prova - via Finta 1 - {n}"><input type=hidden id=P120_CONTRACT_NUM_HIDDENVALUE value={CONTRATTI[n]}>
                    <button type=button id=P120_CONTRACT_NUM_lov_btn onclick="{"setTimeout(()=>document.querySelector('.riquadro').style.display='block',1500)" if elenco else ''}">v</button></div>
                    <div class=riquadro style="display:none"><input placeholder=Cerca><ul>{voci}</ul></div><table><tr><td><table>{righe}</table></td></tr></table>""")
            if quale in ("221", "230"):
                return self._manda(APEX % quale + f"""<input id=P{quale}_DATE_FROM><input id=P{quale}_DATE_TO><form id=modulo method=post enctype="multipart/form-data" action="/myses/csv?k={quale}"><input type=hidden name=a><input type=hidden name=b></form>
                    <button type=button onclick="modulo.a.value=P{quale}_DATE_FROM.value;modulo.b.value=P{quale}_DATE_TO.value;{'modulo.submit()' if quale == '221' else "location.href='/myses/csv?k=230&a='+modulo.a.value+'&b='+modulo.b.value"}">Scaricare dati</button>""")
            if u.path == "/myses/csv":
                return self._csv(q)
            self.send_error(404)

    s = ThreadingHTTPServer(("127.0.0.1", 0), Sito)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{s.server_port}", visti, s.shutdown
