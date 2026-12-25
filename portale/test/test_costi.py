"""Il mese aperto dal grafico conta le stesse spese della sua colonna."""
from datetime import date

import pytest

from portale import costi


@pytest.mark.parametrize("rif", [False, True])
def test_il_mese_vale_quanto_la_sua_colonna(c, metti, rif):
    for i, k in enumerate([dict(data="2026-03-02", importo=10), dict(data="2026-03-30", importo=5, anno_riferimento=2025), dict(data="2025-03-01", importo=7, anno_riferimento=2026),
                           dict(data=None, importo=9, anno_riferimento=2026), dict(data="2026-04-01", importo=3)], 1):
        metti(i, tipo="Fattura", mittente=f"Ditta{i}", **k)
    docs = costi.righe(c)
    anno = costi.totali(docs, 2026, rif, date(2026, 12, 1))["CHF"]
    for n in range(1, 13):
        t = costi.totali(costi.del_mese(docs, n, rif), 2026, rif, date(2026, 12, 1)).get("CHF") or costi.vuoto()
        assert (t["totale"], t["precedente"]) == (anno["mesi"][n - 1], anno["mesi_prima"][n - 1])
