"""Che cosa si mostra delle spese della casa. Lo usano il portale e il sito per l'altro appartamento, che riceve solo questi dati.

Qui non si legge nessun archivio: si parte da un dizionario già pronto (casa.condivisi)."""
from . import grafici

M3 = ["gen", "feb", "mar", "apr", "mag", "giu", "lug", "ago", "set", "ott", "nov", "dic"]
MESI = ["gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno", "luglio", "agosto", "settembre", "ottobre", "novembre", "dicembre"]
SEZIONI = [("", "Riepilogo"), ("energia", "Energia"), ("spese", "Spese"), ("regole", "Regole")]


def soldi(cent, valuta=""):
    if cent is None:
        return ""
    a = abs(cent)
    return f"{valuta + ' ' if valuta else ''}{'−' if cent < 0 else ''}{a // 100:,}".replace(",", "’") + f".{a % 100:02d}"


def _auto(conto, i, letture, chi):
    """Quanto costa l'auto dentro la parte di uno: in proporzione ai kWh dei suoi contatori. Zero se quell'anno non ha le letture."""
    casa_, auto = (sum(v or 0 for v in letture.get(k) or []) for k in (chi, "auto_" + chi))
    return conto["parti"][i]["casa"] * auto / (casa_ + auto) if casa_ and auto else 0


def quadro(d, sezione, anno, oggi, base=""):
    """Tutto quello che serve a disegnare una sezione. `base` è l'indirizzo sotto cui stanno le sezioni."""
    io, altro, anni = d.get("io", ""), d.get("altro", ""), d.get("anni", [])
    # Senza una scelta si apre l'anno in corso, o l'ultimo che ha qualcosa da mostrare.
    pieni = [a for a in anni if any(v["mia"] or v["sua"] for v in d["spese"].get(str(a), [])) or str(a) in d["energia"] or (d["corso"].get(str(a)) or {}).get("conto")]
    quale = anno if anno in anni else max(pieni, default=oggi.year)
    k = str(quale)
    via = lambda s: f"{base}/{s}" if s else base or "/"
    voci, letture = d.get("spese", {}).get(k, []), d.get("letture", {}).get(k, {})
    per = {}
    for v in voci:
        if v["mia"] or v["sua"]:
            g = per.setdefault(v["genere"], [0, 0, 0])
            for i, n in enumerate(("importo", "mia", "sua")):
                g[i] += v[n]
    esito = {"io": io, "altro": altro, "quota": d.get("quota", 50), "anni": anni, "quale": quale, "mesi": MESI, "voci": voci, "per_genere": sorted(per.items(), key=lambda x: -x[1][0]),
             "totali": [sum(g[1] for g in per.values()), sum(g[2] for g in per.values())], "e": d.get("energia", {}).get(k), "corso": d.get("corso", {}).get(k),
             "regola_del": d.get("anno_regola"), "regole": d.get("regole", {}), "anni_regole": sorted({a for x in d.get("regole", {}).values() for a in x}),
             "sezione": sezione, "sezioni": [(via(s), n, s) for s, n in SEZIONI], "via": via, "spartita": grafici.spartita, "g_mesi": "", "g_sole": "", "g_anni": "", "tabella": {}}
    if sezione == "energia":
        serie = [(n, c, letture[x]) for n, c, x in ((io, "mia", "mio"), (f"Auto di {io}", "auto-mia", "auto_mio"), (altro, "sua", "altro"), (f"Auto di {altro}", "auto-sua", "auto_altro"), ("Termopompa", "pompa", "pompa")) if any(letture.get(x) or [])]
        esito["g_mesi"] = serie and grafici.pile(M3, serie, "kWh", "Consumi per mese")
        if any(letture.get("sole") or []):
            esito["g_sole"] = grafici.pile(M3, [("Produzione", "sole", letture["sole"])], "kWh", "Produzione solare per mese")
        esito["tabella"] = {n: v for n, _, v in serie} | ({"Produzione solare": letture["sole"]} if esito["g_sole"] else {})
        conti = d.get("energia", {})
        if len(conti) > 1:
            serie = []
            for i, (n, c, x) in enumerate(((io, "mia", "mio"), (altro, "sua", "altro"))):
                auto = [_auto(conti[a], i, d["letture"].get(a, {}), x) for a in sorted(conti)]
                serie += [(n, c, [conti[a]["totali"][i] - y for a, y in zip(sorted(conti), auto)]), (f"Auto di {n}", "auto-" + c, auto)]
            esito["g_anni"] = grafici.pile(sorted(conti), [s for s in serie if any(s[2])], "CHF", "Energia per anno",
                                           lambda a: f"{via('energia')}?anno={a}", k)
    return esito
