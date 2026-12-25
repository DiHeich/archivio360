"""Confronta tutte le schede dell'archivio con il portale. Legge soltanto.

Uso:  python confronta.py [file.json]
"""
import json
import os
import re
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from comune import portale, scheda  # noqa: E402


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    archivio = Path(os.environ.get("ARCHIVIO_CARTELLA") or Path(os.environ["OneDrive"]) / "Archivio360")
    nomi = [p.stem for p in sorted((archivio / "_metadati").glob("DOC-*.json")) if re.fullmatch(r"DOC-\d{6}", p.stem)]
    diversi = portale()("/api/pc/confronto", {"schede": [scheda(archivio, n) for n in nomi]})
    if len(sys.argv) > 1:
        Path(sys.argv[1]).write_text(json.dumps(diversi, ensure_ascii=False, indent=1), "utf-8")
    print(f"{len(nomi)} schede, {len(diversi)} diverse dal portale")
    for genere in ("da_applicare", "corretti_a_mano", "dubbi", "manca"):
        quali = {i: x[genere] for i, x in diversi.items() if x.get(genere)}
        print(f"{genere}: {len(quali)}", dict(Counter(k for x in quali.values() if x is not True for k in x)) or "")
        for i, x in quali.items():
            print("  ", i, "" if x is True else ", ".join(x))


if __name__ == "__main__":
    main()
