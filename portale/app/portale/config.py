"""Impostazioni. I segreti si leggono solo da file."""
import os
from pathlib import Path

DATI = Path(os.environ.get("PORTALE_DATI", "/dati"))
SEGRETI = Path(os.environ.get("PORTALE_SEGRETI", "/run/secrets"))
PAPERLESS = os.environ.get("PAPERLESS_INTERNO", "http://paperless:8000")
PAPERLESS_PUBBLICO = os.environ.get("PAPERLESS_PUBBLICO", "http://localhost:8410")
PUBBLICO = os.environ.get("PORTALE_PUBBLICO", "http://localhost:8411").rstrip("/")
OIDC = os.environ.get("OIDC_INDIRIZZO", "http://localhost:8412").rstrip("/")
OIDC_INTERNO = os.environ.get("OIDC_INTERNO", OIDC).rstrip("/")
SOGGETTO = os.environ.get("OIDC_UTENTE", "proprietario")
# Il sito delle spese della casa per l'altro appartamento. Senza queste cartelle la parte resta spenta.
CASA_VETRINA = os.environ.get("CASA_VETRINA", "")
CASA_OSPITE = os.environ.get("CASA_OSPITE", "")
CASA_PUBBLICO = os.environ.get("CASA_PUBBLICO", "http://casa.localhost:8413").rstrip("/")
MAX_FILE = 100 * 1024 * 1024


def segreto(nome: str) -> str:
    return (SEGRETI / nome).read_text("utf-8").strip()
