"""Prima messa in servizio di Pocket ID: utente, applicazioni e collegamento per registrare la prima YubiKey.
Si ripete senza danni. Serve la chiave amministrativa, attiva solo con deploy/avvio.yml."""
import json
import os
import sys
from pathlib import Path

import httpx

DA, SEGRETI, PORTALE, PAPERLESS, OIDC = sys.argv[1].rstrip("/"), Path(sys.argv[2]), *(x.rstrip("/") for x in sys.argv[3:6])
UTENTE = os.environ.get("OIDC_UTENTE") or "proprietario"
h = httpx.Client(base_url=DA + "/api/admin/", headers={"X-API-Key": (SEGRETI / "pocketid_api").read_text().strip()}, timeout=30)


def chiama(metodo, via, **k):
    r = h.request(metodo, via, **k)
    if r.status_code >= 400:
        sys.exit(f"{metodo} {via}: {r.status_code} {r.text[:300]}")
    return r.json() if r.content else {}


utenti = chiama("GET", "users")["data"]
u = next((x for x in utenti if x["username"] == UTENTE), None) or chiama(
    "POST", "users", json={"username": UTENTE, "firstName": "Proprietario", "displayName": "Proprietario", "email": "proprietario@archivio.invalid", "isAdmin": True})
clienti = {x["name"]: x for x in chiama("GET", "clients")["data"]}
for nome, rientro in (("Portale", f"{PORTALE}/rientro"), ("Paperless", f"{PAPERLESS}/accounts/oidc/pocketid/login/callback/")):
    f = SEGRETI / ("oidc_portale_id" if nome == "Portale" else "paperless_oidc")
    if nome in clienti and f.stat().st_size > 5:
        continue
    if nome in clienti:
        chiama("DELETE", f"clients/{clienti[nome]['id']}")
    x = chiama("POST", "clients", json={"name": nome, "callbackURLs": [rientro], "isPublic": False, "pkceEnabled": True, "skipConsent": True, "launchURL": PORTALE if nome == "Portale" else PAPERLESS})
    segreto = x["createdSecret"]["secret"]
    if nome == "Portale":
        f.write_text(x["id"])
        (SEGRETI / "oidc_portale_segreto").write_text(segreto)
    else:
        f.write_text(json.dumps({"openid_connect": {"SCOPE": ["openid", "profile", "email"], "APPS": [
            {"provider_id": "pocketid", "name": "Pocket ID", "client_id": x["id"], "secret": segreto, "settings": {"server_url": OIDC, "oauth_pkce_enabled": True}}]}}))
if "--invito" in sys.argv:
    for via in (f"users/{u['id']}/one-time-access-token", f"users/{u['id']}/login-code"):
        r = h.post(via, json={"ttl": "1h"})
        if r.status_code < 300:
            print(f"{OIDC}/lc/{r.json().get('token') or r.json().get('code')}")
            break
    else:
        sys.exit(f"invito non riuscito: {r.status_code} {r.text[:300]}")
else:
    print("pronto")
