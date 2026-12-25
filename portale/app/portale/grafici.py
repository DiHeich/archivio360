"""Grafici SVG disegnati dal server, in due misure: una larga e una per il telefono. La scelta la fa lo stile."""
import math
from datetime import date

from markupsafe import Markup, escape

M3 = ["gen", "feb", "mar", "apr", "mag", "giu", "lug", "ago", "set", "ott", "nov", "dic"]


def tacche(basso, alto, quante=4):
    if alto <= basso:
        alto = basso + 1
    grezzo = (alto - basso) / quante
    base = 10 ** math.floor(math.log10(grezzo))
    passo = next(m * base for m in (1, 2, 2.5, 5, 10) if m * base >= grezzo)
    n, fine = math.floor(basso / passo), math.ceil(alto / passo)
    return [i * passo for i in range(n, fine + 1)]


def _num(v):
    return f"{v:,.0f}".replace(",", "’") if abs(v) >= 100 else f"{v:.6g}"


def _soldi(v):
    return f"{v:,.2f}".replace(",", "’")


def _colonna(cx, w, y, x, classe):
    """Una colonna dallo zero, arrotondata solo in cima."""
    alto, s = abs(y(x) - y(0)), 1 if x >= 0 else -1
    r = min(4, w / 3, alto)
    return f'<path class="{classe}" d="M{cx - w / 2:.1f} {y(0):.1f}v{-s * (alto - r):.1f}q0 {-s * r:.1f} {r:.1f} {-s * r:.1f}h{w - 2 * r:.1f}q{r:.1f} 0 {r:.1f} {s * r:.1f}v{s * (alto - r):.1f}z"/>'


def colonne(mesi, valuta, prima=None, anno=None, fino=12, porta=None, scelto=None, coperti=()):
    """Spese per mese. `coperti` sono i mesi per cui ci sono i movimenti di carte e conti. Con `prima` c'è accanto l'anno precedente; dopo il mese `fino` quest'anno non ha ancora valori.
    `porta(n)` è l'indirizzo delle spese del mese n: tutta la colonna è un collegamento. `scelto` è il mese che si sta guardando."""
    v, p = [m / 100 for m in mesi], [m / 100 for m in prima or [0] * 12]
    if not any(v):
        return ""
    confronto = anno is not None and any(p)
    t = tacche(min(0, *v, *p), max(0, *v, *p))

    def disegno(L, A, sx, w, wp, classe):
        su, giu, largo = 12, 26, (L - sx) / 12
        y = lambda x: su + (t[-1] - x) / (t[-1] - t[0]) * (A - su - giu)
        o = [f'<svg class="grafico {classe}" viewBox="0 0 {L} {A}" role="group" aria-label="Spese per mese in {escape(valuta)}">']
        o += [f'<line class="{"asse" if x == 0 else "griglia"}" x1="{sx}" x2="{L}" y1="{y(x):.1f}" y2="{y(x):.1f}"/><text class="et destra" x="{sx - 6}" y="{y(x) + 4:.1f}">{_num(x)}</text>' for x in t]
        for i, x in enumerate(v):
            if scelto == i + 1:
                o.append(f'<rect class="mese-scelto" x="{sx + largo * i:.1f}" y="{su}" width="{largo:.1f}" height="{A - su}" rx="6"/>')
            cx = sx + largo * i + largo / 2
            if confronto and p[i]:
                o.append(_colonna(cx - (w + 2) / 2, wp, y, p[i], "prima"))
            if x:
                o.append(_colonna(cx + ((wp + 2) / 2 if confronto else 0), w, y, x, "segno"))
            o.append(f'<text class="et centro" x="{cx:.1f}" y="{A - 9}">{M3[i]}</text>')
            if i + 1 in coperti:
                o.append(f'<circle class="coperto" cx="{cx:.1f}" cy="{A - 1.5}" r="2.5"/>')
            nota = f"{M3[i]}: " + (f"{valuta} {_soldi(x)}" if x or i < fino else "ancora niente") + (f", nel {anno - 1} {valuta} {_soldi(p[i])}" if confronto else "") + (", con i movimenti" if i + 1 in coperti else "")
            area = f'x="{sx + largo * i:.1f}" y="{su}" width="{largo:.1f}" height="{A - su}" rx="6"'
            if porta:
                o.append(f'<a href="{escape(porta(i + 1))}" aria-label="{escape(nota)}. Apri le spese del mese"{" aria-current=" + chr(34) + "true" + chr(34) if scelto == i + 1 else ""} data-nota="{escape(nota)}"><rect class="tocco" {area}/></a>')
            else:
                o.append(f'<rect class="tocco" tabindex="0" role="img" aria-label="{escape(nota)}" {area} data-nota="{escape(nota)}"/>')
        return "".join(o) + "</svg>"

    voci = ([("", anno), (" prima", anno - 1)] if confronto else []) + ([(" coperto", "Mesi con i movimenti di carte e conti")] if coperti else [])
    legenda = '<p class="legenda">' + "".join(f'<span><i class="campione{k}"></i>{t_}</span>' for k, t_ in voci) + "</p>" if voci else ""
    return Markup(f'<div class="vista-grafico">{legenda}' + disegno(720, 240, 64, 20 if confronto else 24, 12, "ampio") + disegno(350, 220, 42, 12 if confronto else 14, 7, "stretto") + "</div>")


def barra(valore, massimo):
    w = max(0, min(100, 100 * valore / massimo)) if massimo > 0 else 0
    return Markup(f'<svg class="barra" viewBox="0 0 100 8" preserveAspectRatio="none" aria-hidden="true"><rect class="segno" width="{w:.1f}" height="8"/></svg>')


SEGNI = {"ok": '<circle class="punto" r="5.5"/>', "entro": '<circle class="punto vuoto" r="5"/>', "senza": '<circle class="punto neutro" r="5"/>',
         "fuori": '<path class="punto fuori" d="M0 -7.5L7.5 0L0 7.5L-7.5 0Z"/>', "oltre": '<path class="oltre" d="M0 -7.5L7.5 5.5H-7.5Z"/>',
         "medio": '<circle class="punto medio" r="2.6"/>', "attesa": '<rect class="punto attesa" x="-5" y="-5" width="10" height="10"/>', "parole": '<path class="parola" d="M-7 -6h14v10h-7l-4 4V4h-3Z"/>'}


def segno(k):
    return Markup(f'<svg class="segno" width="18" height="18" viewBox="-9 -9 18 18" aria-hidden="true">{SEGNI[k]}</svg>')


def asse(primo, ultimo):
    """Gli anni da scrivere sull'asse, con il posto in percentuale."""
    n = ultimo - primo + 1
    return [(a, 100 * (a - primo) / n) for a in range(primo, ultimo + 1, max(1, math.ceil(n / 8)))]


def traccia(punti, primo, ultimo, nome, H=40, scala=False):
    """Una riga del grafico nel tempo. Larga quanto lo spazio: gli anni sono in percentuale, l'altezza vale solo dentro la riga."""
    largo = (date(ultimo + 1, 1, 1) - date(primo, 1, 1)).days
    x = lambda r: 1.5 + 97 * (date.fromisoformat(r["data"]) - date(primo, 1, 1)).days / largo
    numeri = [v for r in punti if not isinstance(r["valore"], str) for v in (r["valore"], r["limiti"]["minimo"], r["limiti"]["massimo"]) if v is not None]
    a, b = (min(numeri), max(numeri)) if numeri else (0, 0)
    t = tacche(a, b) if scala and numeri else None
    if t:
        a, b = t[0], t[-1]
    bordo = 20 if scala else 9
    y = lambda v: H / 2 if isinstance(v, str) or a == b else bordo + (H - 2 * bordo) * (b - v) / (b - a)
    o = [f'<line class="griglia" x1="{1.5 + p * .97:.2f}%" x2="{1.5 + p * .97:.2f}%" y1="0" y2="{H}"/>' for _, p in asse(primo, ultimo)]
    for v in t or ():
        o.append(f'<line class="griglia" x1="0" x2="100%" y1="{y(v):.1f}" y2="{y(v):.1f}"/>')
    # La fascia vale attorno alla propria misura, perché ogni laboratorio usa intervalli diversi.
    fasce = []
    for i, r in enumerate(punti):
        sx = 0 if i == 0 else (x(punti[i - 1]) + x(r)) / 2
        dx = 100 if i == len(punti) - 1 else (x(r) + x(punti[i + 1])) / 2
        cosa = r["origine"], r["limiti"].get("minimo"), r["limiti"].get("massimo")
        if fasce and fasce[-1][0] == cosa:
            fasce[-1][2] = dx
        else:
            fasce.append([cosa, sx, dx])
    for (origine, minimo, massimo), sx, dx in fasce:
        if origine == "nessuna":
            continue
        su, giu = 0 if massimo is None else y(massimo), H if minimo is None else y(minimo)
        o.append(f'<rect class="fascia {origine}" x="{sx:.2f}%" width="{max(0, dx - sx):.2f}%" y="{su:.1f}" height="{max(2, giu - su):.1f}"/>')
    numerici = [r for r in punti if not isinstance(r["valore"], str)]
    for r, s in zip(numerici, numerici[1:]):
        if r["data"] != s["data"]:  # due misure dello stesso giorno non sono un andamento
            o.append(f'<line class="tratto" x1="{x(r):.2f}%" x2="{x(s):.2f}%" y1="{y(r["valore"]):.1f}" y2="{y(s["valore"]):.1f}"/>')
    for v in t or ():
        o.append(f'<text class="et" x="2" y="{y(v) - 4:.1f}">{_num(v)}</text>')
    visti = {}
    for r in punti:
        posto = r["data"], round(y(r["valore"]))
        visti[posto] = visti.get(posto, -1) + 1  # lo stesso numero su due fogli dello stesso giorno: uno accanto all'altro
        nota = escape(r["nota"])
        o.append(f'<svg class="posto" x="{x(r):.2f}%" y="{y(r["valore"]):.1f}"><a href="{escape(r.get("porta") or "/documento/" + r["documento"])}" data-nota="{nota}" aria-label="{nota}" transform="translate({visti[posto] * 12})">'
                 f'<rect class="tocco" x="-12" y="-17" width="24" height="34"/>{SEGNI[r["segno"]]}</a></svg>')
    return Markup(f'<svg class="eventi" width="100%" height="{H}" role="group" aria-label="{escape(nome)}">{"".join(o)}</svg>')


def andamento(serie, da, a, passo, nome, scrivi, unita, linea=True, chi=None):
    """Una misura nel tempo: serie = [(giorno, valore, quanti giorni)]. Dove mancano le misure la linea si interrompe, non scende a zero.
    `chi` = {giorno: apparecchio}: la linea si interrompe anche dove cambia, perché due apparecchi misurano in modo diverso."""
    chi = chi or {}
    if not serie:
        return ""
    t = tacche(min(v for _, v, _ in serie), max(v for _, v, _ in serie), 3)
    largo, salto = max(1, (a - da).days), {"giorno": 4, "settimana": 22, "mese": 75}[passo]
    mesi = [date(y, m, 1) for y in range(da.year, a.year + 1) for m in range(1, 13) if da <= date(y, m, 1) <= a]
    anni = [m for m in mesi if m.month == 1]

    def disegno(L, A, sx, quante, classe):
        su, giu = 12, 26
        x = lambda g: sx + 6 + (L - sx - 12) * min(largo, max(0, (g - da).days)) / largo
        y = lambda v: su + (t[-1] - v) / (t[-1] - t[0]) * (A - su - giu)
        o = [f'<svg class="grafico {classe}" viewBox="0 0 {L} {A}" role="group" aria-label="{escape(nome)}">']
        o += [f'<line class="griglia" x1="{sx}" x2="{L}" y1="{y(v):.1f}" y2="{y(v):.1f}"/><text class="et destra" x="{sx - 6}" y="{y(v) + 4:.1f}">{_num(v)}</text>' for v in t]
        scritte = anni if largo > 800 else mesi
        for g in scritte[::max(1, math.ceil(len(scritte) / quante))]:
            o.append(f'<text class="et centro" x="{min(L - 16, max(sx + 12, x(g))):.1f}" y="{A - 6}">{g.year if largo > 800 else M3[g.month - 1]}</text>')
        pezzi = []
        for g, v, _ in serie if linea else ():
            if pezzi and (g - pezzi[-1][-1][0]).days <= salto and chi.get(g) == chi.get(pezzi[-1][-1][0]):
                pezzi[-1].append((g, v))
            else:
                pezzi.append([(g, v)])
        o += ['<path class="tratto" d="M' + "L".join(f"{x(g):.1f} {y(v):.1f}" for g, v in p) + '"/>' for p in pezzi if len(p) > 1]
        soli = {p[0][0] for p in pezzi if len(p) == 1} | {serie[-1][0]}
        for i, (g, v, n) in enumerate(serie):
            if not linea or g in soli:
                o.append(f'<circle class="punto" cx="{x(g):.1f}" cy="{y(v):.1f}" r="4"/>')
            sinistra = (x(serie[i - 1][0]) + x(g)) / 2 if i else sx
            destra = (x(g) + x(serie[i + 1][0])) / 2 if i + 1 < len(serie) else L
            quando = f"{g.day}.{g.month}.{g.year}" if passo == "giorno" or not linea else f"{'settimana del ' + format(g, '%d.%m.%Y') if passo == 'settimana' else M3[g.month - 1] + ' ' + str(g.year)}, media di {n} {'giorno' if n == 1 else 'giorni'}"
            nota = escape(f"{scrivi(v)} {unita}".strip() + f", {quando}" + (f", {chi[g]}" if g in chi else ""))
            o.append(f'<rect class="tocco" tabindex="0" role="img" aria-label="{nota}" x="{sinistra:.1f}" y="0" width="{max(1, destra - sinistra):.1f}" height="{A - giu}" data-nota="{nota}"/>')
        return "".join(o) + "</svg>"

    return Markup('<div class="vista-grafico">' + disegno(480, 200, 44, 8, "ampio") + disegno(350, 190, 44, 6, "stretto") + "</div>")


def pile(etichette, serie, unita, titolo, porta=None, scelta=None, colonne_larghe=56, ogni=1, riga=None):
    """Colonne impilate: serie = [(nome, classe, [valori])], sempre nello stesso ordine e colore. Tra un pezzo e l'altro restano 2 punti di sfondo.
    `ogni` scrive un'etichetta ogni tante; `riga` = (nome, [valori]) è una linea sopra le colonne, nella stessa misura."""
    tot = [sum(v[i] or 0 for _, _, v in serie) for i in range(len(etichette))]
    if not any(tot):
        return ""
    t = tacche(0, max(tot + (riga[1] if riga else [])))

    def disegno(L, A, sx, classe):
        su, giu, largo = 12, 26, (L - sx) / len(etichette)
        w = min(colonne_larghe, largo * .62)
        y = lambda x: su + (t[-1] - x) / t[-1] * (A - su - giu)
        o = [f'<svg class="grafico {classe}" viewBox="0 0 {L} {A}" role="group" aria-label="{escape(titolo)}, in {escape(unita)}">']
        o += [f'<line class="{"asse" if x == 0 else "griglia"}" x1="{sx}" x2="{L}" y1="{y(x):.1f}" y2="{y(x):.1f}"/><text class="et destra" x="{sx - 6}" y="{y(x) + 4:.1f}">{_num(x)}</text>' for x in t]
        for i, e in enumerate(etichette):
            cx, base = sx + largo * i + largo / 2, 0
            if scelta == e:
                o.append(f'<rect class="mese-scelto" x="{sx + largo * i:.1f}" y="{su}" width="{largo:.1f}" height="{A - su}" rx="6"/>')
            pezzi = [(c, v[i]) for _, c, v in serie if v[i]]
            for k, (c, v) in enumerate(pezzi):
                basso, alto = y(base) - (2 if k else 0), y(base + v)
                h = max(.5, basso - alto)
                r = min(4, w / 3, h) if k == len(pezzi) - 1 else 0
                o.append(f'<path class="{c}" d="M{cx - w / 2:.1f} {basso:.1f}v{-(h - r):.1f}q0 {-r:.1f} {r:.1f} {-r:.1f}h{w - 2 * r:.1f}q{r:.1f} 0 {r:.1f} {r:.1f}v{h - r:.1f}z"/>')
                base += v
            if i % ogni == 0:
                o.append(f'<text class="et centro" x="{cx:.1f}" y="{A - 6}">{escape(e)}</text>')
            nota = f"{e}: " + (", ".join(f"{n} {_num(round(v[i]))} {unita}" for n, _, v in [*serie, *([(riga[0], "", riga[1])] if riga else [])] if v[i]) or "ancora niente")
            area = f'x="{sx + largo * i:.1f}" y="{su}" width="{largo:.1f}" height="{A - su}" rx="6"'
            if porta:
                o.append(f'<a href="{escape(porta(e))}" aria-label="{escape(nota)}. Apri"{" aria-current=" + chr(34) + "true" + chr(34) if scelta == e else ""} data-nota="{escape(nota)}"><rect class="tocco" {area}/></a>')
            else:
                o.append(f'<rect class="tocco" tabindex="0" role="img" aria-label="{escape(nota)}" {area} data-nota="{escape(nota)}"/>')
        if riga:
            o.insert(-len(etichette), '<path class="riga-sopra" d="M' + "L".join(f"{sx + largo * (i + .5):.1f} {y(x):.1f}" for i, x in enumerate(riga[1])) + '"/>')
        return "".join(o) + "</svg>"

    legenda = '<p class="legenda">' + "".join(f'<span><i class="campione {c}"></i>{escape(n)}</span>' for n, c, _ in [*serie, *([(riga[0], "linea", 0)] if riga else [])]) + "</p>" if len(serie) > 1 else ""
    return Markup(f'<div class="vista-grafico">{legenda}' + disegno(720, 240, 52, "ampio") + disegno(350, 220, 44, "stretto") + "</div>")


def anticipo(dentro, fuori, massimo):
    """Una barra che parte dal centro: a sinistra ha anticipato l'uno, a destra l'altro. `fuori` è la parte non ancora nel saldo, più chiara."""
    scala, o, da = 96 / (massimo or 1), [], 0
    for v, classe in ((dentro, ""), (fuori, " aperta")):
        if v:
            a, b = sorted((da, da + v))
            o.append(f'<rect class="{"sua" if v > 0 else "mia"}{classe}" x="{100 + a * scala:.1f}" width="{max(.6, (b - a) * scala):.1f}" y="1" height="14"/>')
            da = da + v if (dentro or 0) * v >= 0 else 0
    return Markup('<svg viewBox="0 0 200 16" preserveAspectRatio="none" aria-hidden="true">' + "".join(o) + '<rect class="zero" x="99.8" width=".4" height="16"/></svg>')


def parti(valori, massimo, classi=("mia", "sua")):
    """Una barra lunga quanto il totale, divisa tra due persone."""
    a, b = (100 * max(0, v) / (massimo or 1) for v in valori)
    return Markup(f'<svg viewBox="0 0 100 16" preserveAspectRatio="none" aria-hidden="true"><rect class="{classi[0]}" width="{a:.2f}" y="1" height="14"/><rect class="{classi[1]}" x="{a + (.6 if a and b else 0):.2f}" width="{b:.2f}" y="1" height="14"/></svg>')


def gruppi(etichette, serie, unita, titolo, massimo):
    """Colonne affiancate, una per serie = [(nome, classe, [valori])]: None è un dato che manca e si segna con un trattino, non con uno zero.
    `massimo` è lo stesso per tutti i grafici da confrontare: a colonna uguale corrisponde valore uguale. La legenda la scrive la pagina, una volta sola."""
    if not massimo:
        return ""
    t, pile_, note = tacche(0, massimo), [], serie
    for s in serie:  # l'auto sta sopra la colonna di chi la usa, non accanto
        pile_.append([s]) if not s[1].startswith("auto-") else pile_[-1].append(s)

    def disegno(L, A, sx, vuoto, classe):
        su, giu, largo = 12, 26, (L - sx) / len(etichette)
        w = largo * .84 / len(pile_)
        y = lambda x: su + (t[-1] - x) / t[-1] * (A - su - giu)
        o = [f'<svg class="grafico {classe}" viewBox="0 0 {L} {A}" role="group" aria-label="{escape(titolo)}, in {escape(unita)}">']
        o += [f'<line class="{"asse" if x == 0 else "griglia"}" x1="{sx}" x2="{L}" y1="{y(x):.1f}" y2="{y(x):.1f}"/><text class="et destra" x="{sx - 6}" y="{y(x) + 4:.1f}">{_num(x)}</text>' for x in t]
        for i, e in enumerate(etichette):
            x0 = sx + largo * i
            for k, ((_, c, v), *sopra) in enumerate(pile_):
                cx = x0 + largo * .08 + w * (k + .5)
                auto = sopra[0][2][i] or 0 if sopra else 0
                if v[i] is None:
                    o.append(f'<rect class="manca" x="{cx - w * .3:.1f}" y="{y(0) - 4:.1f}" width="{w * .6:.1f}" height="1.5"/>')
                elif v[i] > 0 and auto:
                    o.append(f'<rect class="{c}" x="{cx - (w - vuoto) / 2:.1f}" y="{y(v[i]):.1f}" width="{w - vuoto:.1f}" height="{y(0) - y(v[i]):.1f}"/><rect class="{sopra[0][1]}" x="{cx - (w - vuoto) / 2:.1f}" y="{y(v[i] + auto):.1f}" width="{w - vuoto:.1f}" height="{max(.5, y(0) - y(auto) - 1.5):.1f}" rx="1.5"/>')
                elif v[i] > 0:
                    o.append(_colonna(cx, w - vuoto, y, v[i], c))
            o.append(f'<text class="et centro" x="{x0 + largo / 2:.1f}" y="{A - 6}">{escape(e)}</text>')
            nota = f"{titolo}, {e}: " + ", ".join(f"{n} {'manca' if v[i] is None else _num(round(v[i])) + ' ' + unita}" for n, _, v in note)
            o.append(f'<rect class="tocco" tabindex="0" role="img" aria-label="{escape(nota)}" x="{x0:.1f}" y="{su}" width="{largo:.1f}" height="{A - su}" rx="6" data-nota="{escape(nota)}"/>')
        return "".join(o) + "</svg>"

    return Markup('<div class="vista-grafico">' + disegno(720, 200, 52, 2, "ampio") + disegno(350, 190, 44, 1, "stretto") + "</div>")


def spartita(valori, classi=("mia", "sua")):
    """Una sola barra intera divisa tra due persone."""
    tot = sum(valori)
    a = 100 * valori[0] / tot if tot else 0
    return Markup(f'<svg class="spartita" viewBox="0 0 100 8" preserveAspectRatio="none" aria-hidden="true"><rect class="{classi[0]}" width="{max(0, a - .3):.1f}" height="8"/><rect class="{classi[1]}" x="{a + .3:.1f}" width="{max(0, 99.7 - a):.1f}" height="8"/></svg>')
