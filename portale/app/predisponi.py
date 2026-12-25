"""Prima messa in servizio: gruppi, utenti di servizio e gettoni in Paperless. Si può ripetere senza danni."""
import secrets
import sys
from pathlib import Path

import httpx

from portale import db
from portale.paperless import CAMPI, Paperless

BASE, SEGRETI, DB = sys.argv[1].rstrip("/"), Path(sys.argv[2]), sys.argv[3]
LETTURA = [f"view_{x}" for x in ("document", "tag", "correspondent", "documenttype", "customfield", "customfieldinstance", "note", "storagepath")]
MODIFICA = [f"{v}_{x}" for v in ("add", "change") for x in ("document", "tag", "correspondent", "documenttype", "customfieldinstance", "note")]


def gettone(utente, parola):
    r = httpx.post(f"{BASE}/api/token/", data={"username": utente, "password": parola}, timeout=60)
    r.raise_for_status()
    return r.json()["token"]


adm = Paperless(gettone("amministratore", (SEGRETI / "paperless_admin_password").read_text().strip()), BASE)
c = db.prepara(DB)
gruppi = {}
for nome, diritti in {"proprietari": [*LETTURA, *MODIFICA, "view_uisettings", "change_uisettings", "add_uisettings", "view_savedview", "add_savedview"],
                      "agenti": LETTURA, "agenti_medici": LETTURA}.items():
    gruppi[nome] = adm.id_di("groups", nome, permissions=diritti)
    adm._chiama("PATCH", f"groups/{gruppi[nome]}/", json={"permissions": diritti})
    db.scrivi_impostazione(c, f"gruppo_{nome}", str(gruppi[nome]))
esistenti = {u["username"]: u["id"] for u in adm._tutti("users/")}
for utente, ruoli, capo in (("portale", [], True), ("agente", ["agenti"], False), ("agente_medico", ["agenti", "agenti_medici"], False)):
    f = SEGRETI / f"gettone_{utente}"
    if f.exists() and f.stat().st_size > 5 and utente in esistenti:
        continue
    parola = secrets.token_urlsafe(40)
    corpo = {"username": utente, "password": parola, "is_active": True, "is_superuser": capo, "is_staff": False, "groups": [gruppi[r] for r in ruoli]}
    if utente in esistenti:
        adm._chiama("PATCH", f"users/{esistenti[utente]}/", json=corpo)
    else:
        adm._chiama("POST", "users/", json=corpo)
    f.write_text(gettone(utente, parola))
for nome in CAMPI:
    adm.campo(nome)
for nome in ("sessione", "chiave_pc"):
    if not (SEGRETI / nome).exists() or not (SEGRETI / nome).stat().st_size:
        (SEGRETI / nome).write_text(secrets.token_urlsafe(48))
print("pronto")
