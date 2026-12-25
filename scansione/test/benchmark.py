"""Benchmark dalla scansione all'archivio su documenti inventati: velocità per fase e qualità contro le risposte giuste.

Uso:  python test/benchmark.py NOME [quanti documenti]     (risultati in test/uscita/benchmark/NOME.json)"""
import io, json, os, random, re, shutil, sys, time
from pathlib import Path
QUI = Path(__file__).parent; nome = sys.argv[1]; dove = QUI / "uscita" / "benchmark" / nome
shutil.rmtree(dove, ignore_errors=True); (dove / "ingresso").mkdir(parents=True)
os.environ |= {"ARCHIVIO_CARTELLA": str(dove / "archivio"), "SCANSIONI_CARTELLA": str(dove)}
sys.path[:0] = [str(QUI.parent), str(QUI)]; sys.stdout.reconfigure(encoding="utf-8")
import numpy as np, pymupdf
from PIL import Image
import archivia as a
from documenti_benchmark import AMBIGUI, D, FISCALE
a.FAMIGLIA[:] = [{"nome": "Mario", "completo": "Mario Prova", "ruolo": "padre", "riconosci": ["Mario"]}, {"nome": "Anna", "completo": "Anna Prova", "ruolo": "figlia", "riconosci": ["Anna"]}]
caso = random.Random(7); rumore = np.random.default_rng(7)
docs = D[:]; caso.shuffle(docs); docs = docs[:int(sys.argv[2])] if len(sys.argv) > 2 else docs

def scansiona(p, gradi, chiaro):
    im = a.immagine(p, 300).rotate(gradi, fillcolor=255, resample=Image.BICUBIC, expand=abs(gradi) > 90)
    x = np.asarray(im, float); x = 255 - (255 - x) * (.45 if chiaro else .9)
    b = io.BytesIO(); Image.fromarray(np.clip(x - 6 + rumore.normal(0, 7, x.shape), 0, 255).astype("uint8")).save(b, "JPEG", quality=80); return b.getvalue()

# Un lotto fronte-retro: pagine un po' storte, alcune sbiadite, alcune capovolte.
lotto = pymupdf.open(); bianca = pymupdf.open().new_page(width=595, height=842); veri = []
for cartella, tipi, mittente, data, importo, scadenza, pagine in docs:
    v = {"cartella": cartella, "tipi": tipi, "mittente": mittente, "data": data, "importo": importo, "scadenza": scadenza, "fiscale": FISCALE.get((mittente, data)), "pagine": [], "testo": pagine}
    for testo in pagine:
        p = pymupdf.open().new_page(width=595, height=842); testa, _, resto = testo.partition("\n")
        p.insert_textbox(pymupdf.Rect(60, 45, 560, 80), testa, fontsize=17, fontname="hebo")
        p.insert_textbox(pymupdf.Rect(60, 80, 575, 800), resto, fontsize=11, fontname="cour" if "   " in resto else "helv")
        v["pagine"].append(len(lotto) + 1); r = caso.random()
        for img in (scansiona(p, caso.uniform(-1.5, 1.5) + (180 if r < .06 else 0), .06 <= r < .16), scansiona(bianca, 0, False)):
            lotto.new_page(width=595, height=842).insert_image(pymupdf.Rect(0, 0, 595, 842), stream=img)
    veri.append(v)
f = dove / "ingresso" / "lotto.pdf"; lotto.save(f)

tempi = {}
def cronometra(nome_f):
    vera = getattr(a, nome_f)
    def g(*x, **k):
        t = time.time()
        try: return vera(*x, **k)
        finally: tempi.setdefault(nome_f, []).append(time.time() - t)
    setattr(a, nome_f, g)
for n in ("esamina", "ocr", "trova_inizi", "scheda", "colloca", "valuta_fiscale", "chiedi"): cronometra(n)
def ram_libera():
    import ctypes
    class M(ctypes.Structure): _fields_ = [("n", ctypes.c_ulong), ("uso", ctypes.c_ulong)] + [(f"x{i}", ctypes.c_ulonglong) for i in range(7)]
    m = M(); m.n = ctypes.sizeof(M); ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)); return round(m.x1 / 2**30, 1)
# Usa il motore condiviso: due insieme non stanno nella scheda video.
ram = [ram_libera()]; a.avvia_motore(); t0 = time.time(); a.elabora(f); a.scrivi_indice(); totale = time.time() - t0; ram.append(ram_libera())

schede = a.tutte_le_schede(); parole = lambda s: set(re.findall(r"\w{3,}", s.lower())); q = {k: [] for k in ("divisione", "cartella", "tipo", "mittente", "data", "importo", "scadenza", "ocr", "imposte", "imposte_categoria_anno")}; errori = []
for v in veri:
    m = next((m for m in schede if v["pagine"][0] in m["origine"]["pagine"]), None)
    if not m: errori.append(("documento perso", v["mittente"])); [q[k].append(0) for k in q]; continue
    dove_sta = f"{m['area']} / {m['categoria']}"; nuova = v["cartella"].startswith("NUOVA")
    esito = {"divisione": m["origine"]["pagine"] == v["pagine"],
             "cartella": bool(re.search(v["cartella"][7:], dove_sta.lower())) if nuova else dove_sta in v["cartella"].split(" | "),
             "tipo": m["tipo"] in v["tipi"] or m["tipo"] in ("Busta paga", "Estratto conto", "Conteggio prestazioni") and m["tipo"] == v["tipi"],
             "mittente": len(parole(v["mittente"]) & parole(m["mittente"] or "")) >= max(1, len(parole(v["mittente"])) - 1),
             "data": m["data"] == v["data"], "importo": m["importo"] == v["importo"], "scadenza": m["scadenza"] == v["scadenza"]}
    vf = v["fiscale"]
    if (v["mittente"], v["data"]) not in AMBIGUI: esito["imposte"] = m["fiscale"] == bool(vf)
    if vf: esito["imposte_categoria_anno"] = m["voce_fiscale"] in vf[0].split(" | ") and m["anno_fiscale"] == vf[1]
    with pymupdf.open(a.ARCHIVIO / m["percorso"]) as d: letto = parole(" ".join(p.get_text() for p in d))
    attese = parole(" ".join(v["testo"])); q["ocr"].append(len(attese & letto) / len(attese))
    for k, ok in esito.items():
        q[k].append(ok)
        if not ok:
            avuto = {"divisione": m["origine"]["pagine"], "cartella": dove_sta}.get(k, (m["voce_fiscale"], m["anno_fiscale"], m["motivo_fiscale"]) if k.startswith("imposte") else m.get(k)); atteso = v["pagine"] if k == "divisione" else v["fiscale"] if k.startswith("imposte") else v.get(k, v["tipi"])
            errori.append((k, v["mittente"], v["data"], f"atteso {atteso}, avuto {avuto}", "segnalato" if m["da_verificare"] or k.startswith("imposte") and m["fiscale_da_confermare"] else "NON segnalato"))
pag = sum(len(v["pagine"]) for v in veri)
r = {"documenti": len(veri), "pagine_piene": pag, "secondi": round(totale), "secondi_per_documento": round(totale / len(veri), 1), "pagine_piene_al_minuto": round(pag / totale * 60, 1),
     "ram_libera_gb_prima_dopo": ram, "fasi_secondi": {k: round(sum(x)) for k, x in tempi.items()}, "domande_al_modello": len(tempi["chiedi"]),
     "qualita_percento": {k: round(100 * sum(x) / len(x), 1) for k, x in q.items()}, "da_verificare": sum(m["da_verificare"] for m in schede), "errori": errori}
(dove.parent / f"{nome}.json").write_text(json.dumps(r, ensure_ascii=False, indent=1), "utf-8")
print(json.dumps({k: x for k, x in r.items() if k != "errori"}, ensure_ascii=False, indent=1)); [print(*e, sep=" | ") for e in errori]
print("da verificare:", *[f"{m['mittente']}: {'; '.join(m['motivi_verifica'])}" for m in schede if m["da_verificare"]], sep="\n  ")
