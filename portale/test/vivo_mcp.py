"""Prova dal vivo dell'MCP: spento, senza Salute, con Salute, sola lettura, modifica, spento a metà.  python vivo_mcp.py"""
import json
import subprocess
import sys
import time
from pathlib import Path

import httpx

sys.stdout.reconfigure(encoding="utf-8")
QUI = Path(__file__).resolve().parents[1]
H = {"Host": "portale.localhost:8411", "Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


def dentro(codice):
    r = subprocess.run(["docker", "compose", "-f", str(QUI / "deploy/compose.yml"), "exec", "-T", "portale", "python", "-"], capture_output=True, text=True,
                       encoding="utf-8", input="import sys\nsys.path.insert(0,'/app')\nfrom portale import db, permessi\nc=db.apri()\n" + codice)
    assert r.returncode == 0, r.stderr[-600:]
    return r.stdout.strip()


def rpc(chiave, metodo, **p):
    return httpx.post("http://127.0.0.1:8411/mcp", headers=H | {"Authorization": f"Bearer {chiave}"}, timeout=30,
                      json={"jsonrpc": "2.0", "id": 1, "method": metodo, "params": p})


def usa(strumento, **a):
    r = rpc(K, "tools/call", name=strumento, arguments=a).json()["result"]
    testo = r["content"][0]["text"] if r["content"] else "[]"
    if r.get("isError"):
        return "NO: " + testo
    s = r.get("structuredContent")
    return s.get("result", s) if s else json.loads(testo)


def accendi(aree, medici=False, modifica=False, imposte=None):
    dentro(f"permessi.attiva(c, {A}, {aree!r}, '1 ora', medici={medici}, modifica={modifica}, imposte={imposte})")


esiti = []


def ok(nome, vero, nota=""):
    esiti.append(bool(vero))
    print("ok " if vero else "NO ", nome, str(nota)[:160])


nome = f"Prova {time.time():.0f}"
K = dentro(f"print(permessi.crea_agente(c, {nome!r}))")
A = int(dentro(f"print(c.execute('SELECT id FROM agente WHERE nome=?', ({nome!r},)).fetchone()[0])"))
try:
    ok("chiave sbagliata", rpc("x", "tools/list").status_code == 401)
    ok("altro nome del sito", httpx.post("http://127.0.0.1:8411/mcp", headers=H | {"Host": "cattivo.example"}, json={}).status_code != 200)
    ok("elenco strumenti", len(rpc(K, "tools/list").json()["result"]["tools"]) == 9)
    ok("spento", "spento" in usa("cerca_documenti"))
    accendi(["Casa", "Assicurazioni"])
    r = usa("cerca_documenti", limite=50)
    ok("solo le aree accese", {d["area"] for d in r["documenti"]} == {"Casa", "Assicurazioni"}, r["trovati"])
    ok("conteggi della cassa malati nascosti", all(d["tipo"] != "Conteggio prestazioni" for d in r["documenti"]))
    ok("ricerca di parole mediche", usa("cerca_documenti", testo="Glucosio")["trovati"] == 0)
    ok("lettura medica vietata", "non trovato" in usa("leggi_documento", id="DOC-000006"))
    ok("inesistente e vietato uguali", usa("leggi_documento", id="DOC-999999").replace("999999", "000006") == usa("leggi_documento", id="DOC-000006"))
    ok("da verificare nascosto", "non trovato" in usa("leggi_documento", id="DOC-000040"))
    ok("salute spenta", "medici" in usa("valori_salute"))
    s = usa("statistiche_costi", anno=2025)
    ok("costi senza medici", not s["costi_medici_inclusi"] and not any("Salute" in k for v in s["valute"].values() for k in v["per_categoria"]))
    ok("lettura", "Azienda Elettrica" in usa("leggi_documento", id="DOC-000001")["testo"])
    ok("scadenze", isinstance(usa("scadenze", giorni=365), list))
    ok("sola lettura", "solo la lettura" in usa("modifica_metadati", id="DOC-000001", titolo="x"))
    accendi(["Casa"], modifica=True)
    ok("modifica", usa("modifica_metadati", id="DOC-000001", titolo="Titolo di prova", parole_chiave=["prova"]) == {"esito": "fatto"})
    r = usa("cerca_documenti", testo="Titolo di prova")
    ok("modifica visibile", r["documenti"][0]["titolo"] == "Titolo di prova" and r["documenti"][0]["mittente"] == "Azienda Elettrica Prova")
    ok("nota", usa("aggiungi_nota", id="DOC-000001", nota="controllato") == {"esito": "fatto"})
    ok("modifica fuori area", "non trovato" in usa("modifica_metadati", id="DOC-000003", titolo="x"))
    accendi(["Casa", "Salute"], medici=True)
    r = usa("cerca_documenti", testo="Glucosio", limite=50)
    ok("con Salute trova gli esami", r["trovati"] >= 3, r["trovati"])
    ok("istruzioni nel testo segnalate come dati", "istruzioni" in usa("leggi_documento", id="DOC-000006")["avvertenza"])
    accendi([], imposte=2025)
    r = usa("documenti_imposte", anno=2025)
    docs = [d for v in r["voci"] for d in v["documenti"]]
    ok("imposte 2025", docs and r["vista_completa"] and r["regole"]["valgono_per_questo_anno"], [v["nome"] for v in r["voci"]])
    ok("imposte, voci mancanti", "Salario" in r["voci_attese_senza_documenti"])
    ok("imposte, si leggono anche le spese mediche", all("testo" in usa("leggi_documento", id=d["id"]) for d in docs))
    ok("imposte, il resto è chiuso", usa("cerca_documenti", limite=50)["trovati"] == len(docs) and "non trovato" in usa("leggi_documento", id="DOC-000006"))
    ok("imposte, un altro anno è chiuso", not usa("documenti_imposte", anno=2024)["voci"])
    dentro(f"permessi.spegni(c, {A})")
    ok("spento subito", "spento" in usa("leggi_documento", id="DOC-000001") and "spento" in usa("documenti_imposte", anno=2025))
    ok("registro", int(dentro(f"print(c.execute('SELECT count(*) FROM registro WHERE chi=?', ({nome!r},)).fetchone()[0])")) > 20)
finally:
    dentro(f"permessi.revoca_agente(c, {A})")
ok("revocato", rpc(K, "tools/list").status_code == 401)
print(sum(esiti), "su", len(esiti))
sys.exit(not all(esiti))
