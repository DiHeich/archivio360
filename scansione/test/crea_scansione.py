"""Scansione finta con dati inventati: pagine come immagini, storte e rumorose, fronte-retro."""
import io, sys
from pathlib import Path
import numpy as np, pymupdf, zxingcpp
from PIL import Image
sys.path.insert(0, str(Path(__file__).parents[1]))
import archivia as a
rng = np.random.default_rng(1)
QR = "\n".join(["SPC","0200","1","CH4431999123000889012","S","Azienda Elettrica Prova SA","Via Luce 1","","6500","Bellinzona","CH"]+[""]*7+
     ["487.35","CHF","S","Mario Prova","Via Esempio 2","","6999","Valprova","CH","QRR","210000000003139471430009017","","EPD"])
DOC = {
"energia": ["Azienda Elettrica Prova SA\nVia Luce 1, 6500 Bellinzona\n\nMario Prova\nVia Esempio 2\n6999 Valprova\n\nBellinzona, 14.02.2025\n\nFATTURA N. 88123\nConguaglio energia elettrica\nPeriodo 01.10.2024 - 31.12.2024\n\nConsumo tariffa alta 812 kWh      CHF 254.10\nConsumo tariffa bassa 640 kWh     CHF 151.75\nTassa base e utilizzo rete         CHF 81.50\n\nTotale da pagare                  CHF 487.35\nPagabile entro il 16.03.2025"],
"referto": ["Ospedale Regionale Prova\nServizio di ortopedia\n\nLocarno, 3 giugno 2024\n\nReferto della visita ortopedica\nPaziente: Mario Prova, nato il 01.01.1980\n\nIndicazione: dolore al gomito sinistro da alcune settimane.\n\nDescrizione: articolazione stabile, movimento completo.\nEpicondilite laterale sinistra. Nessun gonfiore, forza della\nmano conservata. Eseguita ecografia del gomito.\n\nPagina 1 di 2",
            "Referto della visita ortopedica - Mario Prova\n\nConclusione: epicondilite laterale sinistra, assenza di lesioni dei tendini.\n\nProcedere: tutore per il gomito durante il lavoro per\nsei settimane, controllo clinico dal medico curante.\n\nDr. med. Anna Finta\nCapoclinica\n\nPagina 2 di 2"],
"cassa": ["Muster Krankenversicherung AG\nPostfach, 8081 Zürich\n\nHerr Mario Prova\nVia Esempio 2\n6999 Valprova\n\nZürich, 10. Oktober 2024\n\nVersicherungspolice 2025\nObligatorische Krankenpflegeversicherung KVG\nGültig ab 01.01.2025\n\nVersicherte Person: Mario Prova\nFranchise: CHF 2'500.00\nMonatliche Prämie: CHF 389.40\n\nDie Kündigung ist bis zum 30. November möglich."],
"scontrino": ["ELETTROSHOP PROVA\nVia Commercio 9, Sant'Antonino\n\nData 23.11.2023  ora 16:42\n\nLavatrice Modello WX-900        1'149.00\nConsegna a domicilio               50.00\n\nTOTALE CHF                      1'199.00\nPagato con carta\n\nGaranzia 2 anni con questo scontrino.\nGrazie e arrivederci"],
}
def scansiona(p, gradi=0.0):
    im = a.immagine(p, 300).rotate(gradi, fillcolor=255, resample=Image.BICUBIC)
    x = np.clip(np.asarray(im, float) * .94 + rng.normal(0, 5, (im.height, im.width)), 0, 255).astype("uint8")
    b = io.BytesIO(); Image.fromarray(x).save(b, "JPEG", quality=80); return b.getvalue()
def pagina(d, img): d.new_page(width=595, height=842).insert_image(pymupdf.Rect(0,0,595,842), stream=img)
def crea(uscita, nomi, fogli):
    d = pymupdf.open(); s = pymupdf.open(a.QUI / "foglio-separatore.pdf"); v = pymupdf.open(); v.new_page(width=595, height=842)
    for n, nome in enumerate(nomi):
        if fogli and n: pagina(d, scansiona(s[0], .5)); pagina(d, scansiona(v[0]))
        for testo in DOC[nome]:
            t = pymupdf.open(); p = t.new_page(width=595, height=842)
            p.insert_textbox(pymupdf.Rect(60, 60, 560, 600), testo, fontsize=11.5, fontname="helv")
            if nome == "energia":
                b = io.BytesIO(); Image.fromarray(np.array(zxingcpp.create_barcode(QR, zxingcpp.BarcodeFormat.QRCode, ec_level="M").to_image(scale=6))).save(b, "PNG")
                p.insert_image(pymupdf.Rect(200, 640, 330, 770), stream=b.getvalue())
            pagina(d, scansiona(p, rng.uniform(-1.2, 1.2))); pagina(d, scansiona(v[0]))
    d.save(uscita)
if __name__ == "__main__":
    dove = Path(sys.argv[1]); dove.mkdir(parents=True, exist_ok=True)
    crea(dove / "con-fogli.pdf", ["energia", "referto", "cassa"], True)
    crea(dove / "senza-fogli.pdf", ["scontrino", "referto"], False)
