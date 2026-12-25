"""Il resoconto della casa da scaricare: il foglio Excel dell'utente, uguale nella forma e aggiornato nei valori, oppure un PDF.

Il foglio caricato resta com'è: si lavora sempre su una sua copia."""
import io
import re
import zipfile
from copy import copy
from datetime import date, datetime

from openpyxl import load_workbook
from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter as lettera

from . import casa, resoconto
from .archivio import Rifiutato
from .vista_casa import soldi

RIF = re.compile(r"(?<![A-Za-z])(\$?[A-Z]{1,2}\$?)(\d+)\b")


# ---------- Excel ----------
def _inserisci(f, dove, come):
    """Una riga nuova prima di `dove`, con l'aspetto della riga `come`. openpyxl sposta le celle, ma non altezze, celle unite e formule."""
    altezze = {r: d.height for r, d in f.row_dimensions.items() if d.height}
    aspetto = [copy(x._style) for x in f[come]]
    unite = [str(x) for x in f.merged_cells.ranges]
    for x in unite:
        f.unmerge_cells(x)
    f.insert_rows(dove)
    giu = lambda t: RIF.sub(lambda m: m[1] + str(int(m[2]) + (int(m[2]) >= dove)), t)
    for x in unite:
        f.merge_cells(giu(x))
    for r in list(altezze):
        f.row_dimensions[r].height = None
    for r, h in altezze.items():
        f.row_dimensions[r + (r >= dove)].height = h
    f.row_dimensions[dove].height = altezze.get(come)
    _formule(f, giu)
    for x, stile in zip(f[dove], aspetto):
        x._style = stile


def _formule(f, sposta):
    for riga in f.iter_rows():
        for x in riga:
            if x.data_type == "f":
                x.value = sposta(x.value)


def _togli(f, riga):
    """Via una riga: come _inserisci, al contrario."""
    altezze = {r: d.height for r, d in f.row_dimensions.items() if d.height}
    unite = [str(x) for x in f.merged_cells.ranges]
    for x in unite:
        f.unmerge_cells(x)
    f.delete_rows(riga)
    su = lambda t: RIF.sub(lambda m: m[1] + str(int(m[2]) - (int(m[2]) > riga)), t)
    for x in unite:
        f.merge_cells(su(x))
    for r in altezze:
        f.row_dimensions[r].height = None
    for r, h in altezze.items():
        if r != riga:
            f.row_dimensions[r - (r > riga)].height = h
    _formule(f, su)


def _testo(cella, t):
    """Sempre testo: un titolo che comincia con «=» non deve diventare una formula."""
    cella.value = t
    if isinstance(t, str) and t:
        cella.data_type = "s"


def _scrivi(f, riga, k, v):
    """I valori di una spesa nelle colonne del foglio."""
    _testo(f.cell(riga, k["rif"] + 1), v.get("rif") or v.get("documento") or "")
    f.cell(riga, k["data"] + 1).value = datetime.fromisoformat(v["data"]) if v["data"] else None
    _testo(f.cell(riga, k["nome"] + 1), v["nome"])
    _testo(f.cell(riga, k["regola"]), v["detta"])
    for n in ("importo", "pago_io", "pago_altro", "mia", "sua"):
        f.cell(riga, k[n] + 1).value = None if v[n] is None else v[n] / 100


def _titolo(f, dove, come, testo):
    _inserisci(f, dove, come)
    unita = next((str(x) for x in f.merged_cells.ranges if x.min_row == come + (come >= dove)), None)
    if unita:
        f.merge_cells(RIF.sub(lambda m: m[1] + str(dove), unita))
    f.cell(dove, 1).value = testo


def _calcola(f, formula):
    """Il valore delle poche formule del foglio (somme e differenze): Excel le ricalcola, ma un'anteprima mostra quello scritto qui."""
    def cella(m):
        x = f[m[0].replace("$", "")]
        return repr(_calcola(f, x.value) if x.data_type == "f" else x.value if isinstance(x.value, (int, float)) else 0)

    def somma(m):
        return repr(sum(x.value for r in f[m[1].replace("$", "")] for x in r if isinstance(x.value, (int, float))))
    t = RIF.sub(cella, re.sub(r"SUM\(([$A-Z\d]+:[$A-Z\d]+)\)", somma, formula[1:]))
    if not re.fullmatch(r"[\d.e+\- ]+", t):
        return None
    return round(sum(float(x.replace(" ", "")) for x in re.findall(r"[+-]?\s*[+-]?\s*\d+(?:\.\d+)?(?:e[+-]?\d+)?", t.replace("+-", "-").replace("--", "+"))), 6)


def _con_valori(dati, w):
    """Accanto a ogni formula il suo risultato, che openpyxl non scrive."""
    esiti = {f"xl/worksheets/sheet{i}.xml": {x.coordinate: getattr(f, "esiti", {}).get(x.coordinate) or _calcola(f, x.value) for r in f.iter_rows() for x in r if x.data_type == "f"} for i, f in enumerate(w.worksheets, 1)}
    fuori = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(dati)) as z, zipfile.ZipFile(fuori, "w", zipfile.ZIP_DEFLATED) as y:
        for n in z.namelist():
            t = z.read(n)
            for a, v in esiti.get(n, {}).items():
                if v is not None:
                    t = re.sub(rf'(<c r="{a}"[^>]*><f>[^<]*</f>)<v\s*/>'.encode(), rf"\g<1><v>{v}</v>".encode(), t)
                    t = re.sub(rf'(<c r="{a}"[^>]*><f>[^<]*</f>)<v></v>'.encode(), rf"\g<1><v>{v}</v>".encode(), t)
            y.writestr(n, t)
    return fuori.getvalue()


def excel(c):
    r = c.execute("SELECT nome, dati FROM casa_foglio WHERE id=1").fetchone()
    if not r:
        raise Rifiutato("Per l'Excel mi serve il foglio di partenza: caricalo ancora una volta in Dati, le tue modifiche restano")
    _, x = casa.leggi_foglio(c, r["dati"])
    voci, nuove, _, tolte = resoconto.righe(c)
    nomi = resoconto.nomi_regole(c)
    for v in voci + nuove:
        v["detta"] = _regola(v, nomi)
    w = load_workbook(io.BytesIO(r["dati"]))
    f, k, adesso = w[x["foglio"]], x["colonne"], {v["chiave"]: v for v in voci}
    casa.metti_chiavi(x["voci"])
    colori = {}  # nel foglio ogni riga ha il colore di chi ha pagato
    for v in x["voci"]:
        chi = resoconto.paganti(v)
        if chi in ("io", "altro"):
            colori.setdefault(chi, [copy(y.fill) for y in f[v["riga"]]])
    k["regola"] = max(k["sua"] + 6, (k["nota"] or 0) + 3)  # dopo le due colonne delle note, che restano dove sono
    f.cell(1, k["regola"])._style = copy(f.cell(1, (k["nota"] or k["sua"]) + 1)._style)
    f.cell(1, k["regola"]).value = "Regola"
    f.column_dimensions[lettera(k["regola"])].width = 30
    spostate = [v for v in voci if not v["fissa"] and v["anno"] != v["inizio"]["anno"]]
    via = [v for v in x["voci"] if v["chiave"] in {t["chiave"] for t in tolte + spostate}]
    for v in x["voci"]:
        n = adesso.get(v["chiave"])
        if not n:
            continue
        _testo(f.cell(v["riga"], k["regola"]), n["detta"])
        for campo in ("data", "nome", "importo", "pago_io", "pago_altro", "mia", "sua"):
            if n[campo] == v[campo]:
                continue
            y = f.cell(v["riga"], k[campo] + 1)
            vecchio = y.value
            if campo == "nome":
                _testo(y, n[campo])
            else:
                y.value = (datetime.fromisoformat(n[campo]) if n[campo] else None) if campo == "data" else n[campo] / 100
            vecchio = f"{vecchio:%d.%m.%Y}" if isinstance(vecchio, datetime) else f"{vecchio:.2f}" if isinstance(vecchio, (int, float)) else vecchio or "vuoto"
            y.comment = Comment(f"Nel foglio di partenza: {vecchio}", "Portale")
        if (chi := resoconto.paganti(n)) != resoconto.paganti(v) and chi in colori:
            for y, colore in zip(f[v["riga"]], colori[chi]):
                y.fill = copy(colore)
    aspetti = {"titolo": None}  # presi adesso: più sotto le righe si spostano
    for v in x["voci"]:
        aspetti.setdefault(resoconto.paganti(v), _prendi(f, v["riga"]))
    for v in sorted(via, key=lambda v: -v["riga"]):  # le voci tolte dal resoconto, e quelle spostate che tornano sotto nel loro anno
        _togli(f, v["riga"])
        x["voci"].remove(v)
        for y in x["voci"]:
            y["riga"] -= y["riga"] > v["riga"]
    totale = next(i for i in range(2, f.max_row + 1) if str(f.cell(i, 1).value or "").strip().upper() == "TOTALE")
    sezione = max((i for i in range(2, totale) if re.match(r"SPESE\b", str(f.cell(i, 1).value or ""))), default=None)
    entrata = next((v["riga"] for v in reversed(x["voci"]) if resoconto.paganti(v) == "entrata"), None)
    aspetti["titolo"] = _prendi(f, sezione or totale)
    posto = {}
    for v in x["voci"]:
        posto[v["anno"]] = max(posto.get(v["anno"], 0), v["riga"])
    nota = (k["nota"] or k["sua"] + 4) + 1
    # Dal basso in alto, così le righe sopra non si spostano. Le spese spostate e il credito solare che il foglio non ha ancora vanno in fondo al loro anno.
    for v in sorted(spostate + [v for v in voci if v["fissa"]], key=lambda v: -v["anno"]):
        ultimo = max(posto.values(), default=totale - 1)
        dove = posto[v["anno"]] + 1 if v["anno"] in posto else totale
        come = entrata if entrata and v["chi"] == "entrata" else ultimo
        if v["anno"] not in posto and sezione:
            _titolo(f, dove, sezione, f"SPESE {v['anno']}")
            totale, dove, come = totale + 1, dove + 1, come + (come >= dove)
        _inserisci(f, dove, come)
        posto[v["anno"]] = dove
        if v["fissa"]:
            _scrivi(f, dove, k, v | {"rif": casa.compratore(c).title()})
            f.cell(dove, nota).value = f"Quota di proprietà: {casa.quota(c)}%"
        else:
            if aspetto := aspetti.get(v["chi"]):
                _metti(f, dove, aspetto)
            _scrivi(f, dove, k, v)
            _testo(f.cell(dove, nota), v["nota"])
            f.cell(dove, k["nome"] + 1).comment = Comment(f"Nel foglio di partenza: anno {v['inizio']['anno'] or 'vuoto'}", "Portale")
        totale += 1
    for y in f[totale]:
        if isinstance(y.value, (int, float)) or y.data_type == "f" and y.value.startswith("=SUM("):
            y.value = f"=SUM({lettera(y.column)}2:{lettera(y.column)}{totale - 1})"
    io_, altro = x["io"].split()[0], x["altro"].split()[0]
    if nuove:
        fine = f.max_row + 2
        _metti(f, fine, aspetti["titolo"])
        f.cell(fine, 1).value = "NON ANCORA NEL SALDO"
        for i, v in enumerate(nuove, fine + 1):
            chi = "altro" if v["pago_altro"] else "io"
            _metti(f, i, aspetti.get(chi) or _prendi(f, x["voci"][0]["riga"]))
            senza = v["sua"] is None
            _scrivi(f, i, k, v | ({"pago_io": None, "pago_altro": None} if senza else {}))
            f.cell(i, nota).value = f"Pagata da {'tutti e due' if v['chi'] == 'insieme' else altro if chi == 'altro' else io_}. " + ("Quota da decidere" if senza and not v["niente"] else "Nessuna quota da dividere" if senza else "Quota stimata" if v["stima"] else "")
            f.cell(i, nota).value = f.cell(i, nota).value.strip()
        ultima, riga = fine + len(nuove), fine + len(nuove) + 2
        debito = next((i for i in range(totale + 1, fine) if str(f.cell(i, 1).value or "").lower().startswith("totale debito")), None)
        if debito:
            _metti(f, riga, _prendi(f, debito))
            a, b = lettera(k["pago_altro"] + 1), lettera(k["sua"] + 1)
            f.cell(riga, 1).value = "Con queste fatture"
            f.cell(riga, 2).value = f"=B{debito}+SUM({a}{fine + 1}:{a}{ultima})-SUM({b}{fine + 1}:{b}{ultima})"
    for altra in w.worksheets:
        if altra is not f:
            w.remove(altra)
    if termopompa := casa.termopompa(c):
        _boiler(w.create_sheet("Acqua calda"), termopompa, io_, altro)
    w.calculation.fullCalcOnLoad = True
    b = io.BytesIO()
    w.save(b)
    return _con_valori(b.getvalue(), w)


def _regola(v, nomi):
    p = v["percento"]
    return nomi[v["regola"]][0] + (f", {p} / {100 - p}" if p is not None and v["regola"] not in ("io", "altro") else "")


def _boiler(f, anni, io, altro):
    """La termopompa divisa come nei fogli dei consumi, con le formule: una colonna per anno."""
    grassetto, grigio = Font(bold=True), PatternFill("solid", fgColor="FFD9D9D9")
    righe = [("Passaggio", None, None), ("Consumo della termopompa, kWh", lambda x: x["kwh"], "#,##0"), ("Prezzo al kWh, CHF", lambda x: x["prezzo"], "0.0000"), (None, None, None),
             ("Acqua calda del boiler, kWh", lambda x: x["kwh_acqua"], "#,##0"), ("Costo dell'acqua calda", "={c}5*{c}3", "#,##0.00"), (f"Persone di {io}", lambda x: x["abitanti"][0], "0.##"), (f"Persone di {altro}", lambda x: x["abitanti"][1], "0.##"),
             (f"Acqua calda di {io}", "={c}6*{c}7/({c}7+{c}8)", "#,##0.00"), (f"Acqua calda di {altro}", "={c}6*{c}8/({c}7+{c}8)", "#,##0.00"), (None, None, None),
             ("Riscaldamento, kWh", "={c}2-{c}5", "#,##0"), ("Costo del riscaldamento", "={c}12*{c}3", "#,##0.00"), (f"Metri quadri di {io}", lambda x: x["mq"][0], "0.00"), (f"Metri quadri di {altro}", lambda x: x["mq"][1], "0.00"),
             (f"Riscaldamento di {io}", "={c}13*{c}14/({c}14+{c}15)", "#,##0.00"), (f"Riscaldamento di {altro}", "={c}13*{c}15/({c}14+{c}15)", "#,##0.00")]
    valori = [("={c}5*{c}3", lambda x: sum(x["acqua"])), ("={c}6*{c}7/({c}7+{c}8)", lambda x: x["acqua"][0]), ("={c}6*{c}8/({c}7+{c}8)", lambda x: x["acqua"][1]), ("={c}2-{c}5", lambda x: x["kwh_caldo"]),
              ("={c}12*{c}3", lambda x: sum(x["caldo"])), ("={c}13*{c}14/({c}14+{c}15)", lambda x: x["caldo"][0]), ("={c}13*{c}15/({c}14+{c}15)", lambda x: x["caldo"][1])]
    f.esiti = {}  # i risultati già noti, per le anteprime che non calcolano
    for i, (nome, che, formato) in enumerate(righe, 1):
        _testo(f.cell(i, 1), nome)
        for j, x in enumerate(anni, 2):
            y = f.cell(i, j)
            if i == 1:
                y.value = f"{x['anno']} finora" if x["provvisorio"] else x["anno"]
            elif callable(che):
                y.value = che(x)
            elif che:
                y.value = che.format(c=lettera(j))
                f.esiti[y.coordinate] = dict(valori)[che](x)
            if formato:
                y.number_format = formato
            if i in (9, 10, 16, 17):
                y.font = f.cell(i, 1).font = grassetto
    for y in f[1]:
        y.font, y.fill, y.alignment = grassetto, grigio, Alignment(horizontal="left" if y.column == 1 else "right")
    f.column_dimensions["A"].width = 34
    for j in range(2, len(anni) + 2):
        f.column_dimensions[lettera(j)].width = 14
    f.freeze_panes = "B2"
    _testo(f.cell(19, 1), "Un terzo della termopompa è acqua calda e si divide per persone, due terzi sono riscaldamento e si dividono per metri quadri. Gli importi, in CHF, sono già dentro le fatture dell'energia.")


def _prendi(f, riga):
    return [copy(y._style) for y in f[riga]], f.row_dimensions[riga].height


def _metti(f, riga, aspetto):
    for i, stile in enumerate(aspetto[0], 1):
        f.cell(riga, i)._style = copy(stile)
    f.row_dimensions[riga].height = aspetto[1]


# ---------- PDF ----------
MIA, SUA, GRIGIO, RIGA, CAMPO = (42, 120, 214), (244, 114, 48), (98, 98, 98), (215, 215, 215), (243, 243, 243)
COLONNE = [("Spesa", 60, "L"), ("Data", 19, "L"), ("Tipo", 34, "L"), ("Importo", 21, "R"), ("Pagata da", 38, "L"), ("Regola", 38, "L"), (None, 23, "R"), (None, 23, "R"), ("Sul saldo", 21, "R")]


def _chiaro(t):
    """I caratteri compresi nel PDF sono quelli europei: gli altri si scrivono in modo semplice."""
    for a, b in (("’", "'"), ("−", "-"), ("–", "-"), ("—", "-"), ("“", '"'), ("”", '"'), ("€", "EUR"), ("…", "...")):
        t = t.replace(a, b)
    return t.encode("latin-1", "replace").decode("latin-1")


def pdf(c, anno=None, chiavi=None):
    """Tutto, un anno, oppure le righe che si stanno guardando, nello stesso ordine."""
    from fpdf import FPDF
    r = resoconto.leggi(c, anno)
    parti = resoconto._parti(c)
    if not parti or not r["anni"]:
        raise Rifiutato("Non c'è ancora niente da esportare")
    io_, altro, oggi = parti["io"], parti["altro"], f"{date.today():%d.%m.%Y}"
    segnato = lambda n: ("+" if n > 0 else "") + soldi(n)

    class Foglio(FPDF):
        def footer(self):
            self.set_y(-11)
            self.set_font("Helvetica", size=8)
            self.set_text_color(*GRIGIO)
            self.cell(0, 5, _chiaro(f"Spese della casa, {oggi}. Importi in CHF."))
            self.cell(0, 5, f"{self.page_no()} / {{nb}}", align="R")
    p = Foglio(orientation="landscape", format="A4")
    p.set_title("Resoconto delle spese della casa")
    p.set_lang("it")
    p.set_margins(10, 12)
    p.c_margin = 0
    p.set_auto_page_break(False)
    p.add_page()

    def testo(t, misura=10, grassetto=False, colore=(15, 15, 15), largo=0, alto=5, verso="L", a_capo=True):
        p.set_font("Helvetica", "B" if grassetto else "", misura)
        p.set_text_color(*colore)
        p.cell(largo, alto, _chiaro(t), align=verso, new_x="LMARGIN" if a_capo else "RIGHT", new_y="NEXT" if a_capo else "TOP")

    def deve(n, verbo="deve"):
        return f"{io_} {verbo} a {altro}" if n > 0 else f"{altro} {verbo} a {io_}" if n < 0 else f"{io_} e {altro} sono in pari"
    testo("Spese della casa", 18, True, alto=9)
    testo(f"Resoconto al {oggi}" + (f", solo le spese del {anno}" if anno and any(a["anno"] == anno for a in r["anni"]) else "") + (", solo le righe scelte" if chiavi is not None else ""), 10, colore=GRIGIO)
    p.ln(4)
    alto = p.get_y()
    testo(deve(r["saldo"]), 12, True, alto=6)
    testo(f"CHF {soldi(abs(r['saldo']))}", 26, True, alto=12)
    if r["aperte"]:
        testo(f"Con le {r['aperte']} fatture non ancora nel saldo: CHF {soldi(abs(r['saldo'] + r['aperto']))}", 9, colore=GRIGIO)
        testo(deve(r["saldo"] + r["aperto"], "dovrebbe"), 9, colore=GRIGIO)
    p.set_xy(170, alto)
    conto = [(f"{altro} ha pagato", soldi(r["pagato"])), (f"Più la parte di {altro} delle entrate solari", "+" + soldi(r["entrate"])), (f"Meno la quota di {altro}", soldi(-r["tocca"])), (deve(r["saldo"]), soldi(abs(r["saldo"])))]
    for i, (n, x) in enumerate(conto):
        p.set_x(170)
        testo(n, 10, i == 3, largo=82, alto=6.5, a_capo=False)
        testo(x, 10, i == 3, largo=35, alto=6.5, verso="R")
        p.set_draw_color(*RIGA)
        if i < 3:
            p.line(170, p.get_y(), 287, p.get_y())
    alto = max(p.get_y(), alto + 30) + 6

    def barra(x, y, largo, colore):
        p.set_fill_color(*colore)
        if largo > 0:
            p.rect(x, y, max(largo, .3), 3.6, style="F")

    def legenda(x, y, voci):
        for colore, t in voci:
            barra(x, y + .7, 3.6, colore)
            p.set_xy(x + 5, y)
            testo(t, 8, colore=GRIGIO, a_capo=False, largo=p.get_string_width(_chiaro(t)) + 8)
            x = p.get_x()
    p.set_xy(10, alto)
    testo("Chi ha anticipato, anno per anno", 11, True)
    legenda(10, alto + 6, [(MIA, f"{io_} ha pagato più della sua parte"), (SUA, f"{altro} ha pagato più della sua parte")])
    tetto, y = max([abs(a["effetto"]) for a in r["anni"]] + [1]), alto + 13
    for a in [a for a in reversed(r["anni"]) if len(a["righe"]) > a["aperte"]]:
        p.set_xy(10, y - .7)
        testo(str(a["anno"] or "Senza anno"), 9, largo=20, a_capo=False)
        n = 42 * abs(a["effetto"]) / tetto
        barra(73 - (n if a["effetto"] < 0 else 0), y, n, SUA if a["effetto"] > 0 else MIA)
        p.set_xy(116, y - .7)
        testo(soldi(abs(a["effetto"])), 9, largo=23, verso="R")
        y += 5.6
    basso = y
    p.set_xy(155, alto)
    testo("Per che cosa" + (f", {anno}" if anno and len(r["scelte"]) == 1 else ""), 11, True)
    legenda(155, alto + 6, [(MIA, f"Parte di {io_}"), (SUA, f"Parte di {altro}")])
    tetto, y = max([sum(x) for _, x in r["generi"]] + [1]), alto + 13
    for g, x in r["generi"]:
        p.set_xy(155, y - .7)
        testo(g, 9, largo=40, a_capo=False)
        n = 65 * max(0, x[0]) / tetto
        barra(196, y, n, MIA)
        barra(196 + n + .4, y, 65 * max(0, x[1]) / tetto, SUA)
        p.set_xy(262, y - .7)
        testo(soldi(sum(x)), 9, largo=25, verso="R")
        y += 5.6

    nomi = [n or f"Quota {io_ if i == 6 else altro}" for i, (n, _, _) in enumerate(COLONNE)]

    def riga(celle, grassetto=False, fondo=None, misura=8.5):
        """Una riga della tabella: il nome va a capo, il resto sta in una riga o due già divise."""
        p.set_font("Helvetica", "B" if grassetto else "", misura)
        pezzi = [p.multi_cell(l - 2, 4, _chiaro(str(t)), dry_run=True, output="LINES") if t else [""] for t, (_, l, _) in zip(celle, COLONNE)]
        h = max(len(x) for x in pezzi) * 4 + 2
        if p.get_y() + h > 194:
            p.add_page()
            capo()
            p.set_font("Helvetica", "B" if grassetto else "", misura)
        x, y = 10, p.get_y()
        if fondo:
            p.set_fill_color(*fondo)
            p.rect(10, y, 277, h, style="F")
        p.set_text_color(15, 15, 15)
        for (_, l, verso), x_ in zip(COLONNE, pezzi):
            for i, t in enumerate(x_):
                p.set_xy(x + 1, y + 1 + 4 * i)
                p.cell(l - 2, 4, t, align=verso)
            x += l
        p.set_draw_color(*RIGA)
        p.line(10, y + h, 287, y + h)
        p.set_xy(10, y + h)

    def capo():
        riga(nomi, True, CAMPO)

    def paga(v):
        if v["chi"] == "entrata":
            return "Entrata"
        if v["chi"] == "insieme":
            return f"{io_} {soldi(v['pago_io'])}\n{altro} {soldi(v['pago_altro'])}"
        nome = altro if v["pago_altro"] > v["pago_io"] else io_
        return f"{nome}, solo {soldi(v['pago_io'] + v['pago_altro'])}" if v["chi"] == "incompleta" else nome

    def spesa(v):
        entrata, senza = v["chi"] == "entrata", "Nessuna" if v["niente"] else "Da dividere"
        mia, sua = (v["importo"] - v["pago_altro"], v["pago_altro"]) if entrata else (v["mia"], v["sua"])
        stima = " *" if v.get("stima") else ""
        riga([v["nome"], f"{date.fromisoformat(v['data']):%d.%m.%Y}" if v["data"] else "", v["genere"], soldi(v["importo"]), paga(v), _regola(v, r["regole"]), senza if mia is None else soldi(mia) + stima, senza if sua is None else soldi(sua) + stima,
              "" if v["effetto"] is None else f"({segnato(v['effetto'])})" if v.get("documento") else segnato(v["effetto"])])

    def tabella_boiler(anni):
        anni = anni[-8:]
        p.add_page()
        testo("Acqua calda del boiler e riscaldamento", 14, True, alto=8)
        testo("Un terzo della termopompa è acqua calda e si divide per persone, due terzi sono riscaldamento e si dividono per metri quadri.", 9, colore=GRIGIO)
        testo("Sono importi già dentro le fatture dell'energia elettrica: non si aggiungono al saldo.", 9, colore=GRIGIO)
        p.ln(4)
        chf = lambda n: soldi(round(n * 100))
        righe = [("CHF, dove non c'è scritto altro", [f"{x['anno']} finora" if x["provvisorio"] else str(x["anno"]) for x in anni], "capo"),
                 ("Consumo della termopompa, kWh", [f"{x['kwh']:,.0f}".replace(",", "'") for x in anni], ""), ("Prezzo, centesimi al kWh", [f"{x['prezzo'] * 100:.1f}" for x in anni], "")]
        for titolo, k, base, unita in (("Acqua calda del boiler", "acqua", "abitanti", "Persone"), ("Riscaldamento", "caldo", "mq", "Metri quadri")):
            righe += [(titolo, [""] * len(anni), "titolo"), ("Consumo, kWh", [f"{x['kwh_' + k]:,.0f}".replace(",", "'") for x in anni], ""), ("Costo", [chf(sum(x[k])) for x in anni], "")]
            righe += [(f"{unita} di {n}", [f"{x[base][i]:g}" for x in anni], "") for i, n in enumerate((io_, altro))]
            righe += [(f"Tocca a {n}", [chf(x[k][i]) for x in anni], "forte") for i, n in enumerate((io_, altro))]
        for nome, valori, come in righe:
            if come == "titolo":
                p.ln(3)
            y = p.get_y()
            if come == "capo":
                p.set_fill_color(*CAMPO)
                p.rect(10, y, 72 + 25 * len(anni), 6.5, style="F")
            p.set_x(11)
            testo(nome, 9, bool(come), largo=70, alto=6.5, a_capo=False)
            for x in valori:
                testo(x, 9, bool(come), largo=25, alto=6.5, verso="R", a_capo=False)
            p.set_draw_color(*RIGA)
            p.line(10, y + 6.5, 82 + 25 * len(anni), y + 6.5)
            p.set_xy(10, y + 6.5)

    def somma(titolo, righe):
        spese, t = [v for v in righe if v["chi"] != "entrata"], lambda k: sum(v[k] or 0 for v in spese)
        parte = sum(v["effetto"] or 0 for v in righe if v.get("documento"))
        riga([titolo, "", "", soldi(t("importo")), f"{io_} {soldi(t('pago_io'))}\n{altro} {soldi(t('pago_altro'))}", "", soldi(t("mia")), soldi(t("sua")), segnato(sum(v["effetto"] for v in righe if not v.get("documento"))) + (f"\n({segnato(parte)})" if parte else "")], True, CAMPO)
    if chiavi is None:
        gruppi = [(str(a["anno"] or "Senza anno"), a["righe"]) for a in r["scelte"]]
    else:
        tutte = {v["chiave"]: v for a in r["anni"] for v in a["righe"]}
        gruppi = [("Righe scelte", [tutte[k] for k in dict.fromkeys(chiavi) if k in tutte])]
        if not gruppi[0][1]:
            raise Rifiutato("Con questi filtri non c'è nessuna riga da esportare")
    p.set_y(max(basso, y) + 7)
    if p.get_y() > 165:
        p.add_page()
    capo()
    for titolo, righe in gruppi:
        if p.get_y() > 180:
            p.add_page()
            capo()
        p.ln(1.5)
        testo(titolo, 11, True, alto=6)
        for v in righe:
            spesa(v)
        somma(f"Totale {titolo.lower() if chiavi is not None else titolo}", righe)
    if len(gruppi) > 1:
        p.ln(3)
        somma("Totale", [v for _, righe in gruppi for v in righe])
    p.ln(3)
    if p.get_y() > 184:
        p.add_page()
    p.set_font("Helvetica", size=8)
    p.set_text_color(*GRIGIO)
    p.multi_cell(277, 4, _chiaro(f"Sul saldo: quello che ha pagato {altro}, meno la sua quota. Il più vuol dire che {io_} deve soldi a {altro}. Tra parentesi le fatture non ancora nel saldo; l'asterisco segna una quota stimata. Nei totali l'importo e le quote non contano le entrate."))
    if chiavi is None and r["termopompa"]:
        tabella_boiler(r["termopompa"])
    return bytes(p.output())
