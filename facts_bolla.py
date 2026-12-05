"""
facts_bolla.py - Bolla Zoltán: Újlipótváros építészete 1861-1945 (2019): the catalogue pages (address, design year, architect) -> data/tenyek/bolla.csv

Input:   data/ujlipotvaros/konyv/teljes.pdf   (the book; its text layer is exact)
Output:  data/tenyek/bolla.csv                 (ev, tervezo facts; source: 'bolla'; ONLY the buildings found by an exact address match)
         data/ujlipotvaros/konyv/attekintes.csv (every record with the decision: for the owner to review)
The year is the book's DESIGN year ('tervezési év'; for a range the later year, for 'A / B' (original / extension) the first one).
Run:     py facts_bolla.py        Afterwards: py assemble.py varos  (the priority of 'bolla' is in forras/prioritas.json)
"""
import csv
import difflib
import json
import math
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

import facts_plaques as fp
from common import write_facts

PDF = Path("data/ujlipotvaros/konyv/teljes.pdf")
TEXTS = Path("data/ujlipotvaros/konyv")
OUTPUT = "data/tenyek/bolla.csv"
OVERVIEW = TEXTS / "attekintes.csv"
FIRST_PAGE, LAST_PAGE = 56, 300                 # PDF pages of the catalogue
SOURCE = "Bolla Zoltán: Újlipótváros építészete 1861–1945 (2019)"
LABELS = ["cím", "helyrajzi szám", "funkció", "építtető", "építész(ek)", "tervezési év", "építészeti stílus", "irányzat", "megjegyzés(ek)",
          "forrás(ok)", "archív fénykép", "építés éve", "építési év"]
CORNER_MAX = 120                                # Web Mercator metres (~80 m): the parts of one corner house
GOOD_MATCH = {"egyértelmű"}                     # only these address matches are written as facts, the rest go to the review list


def fold(s):
    return re.sub(r"[^a-z0-9]", "", unicodedata.normalize("NFD", s.lower()).encode("ascii", "ignore").decode())


def page_texts():
    """PDF page texts: cached in data/ujlipotvaros/konyv/t###.txt."""
    if not list(TEXTS.glob("t???.txt")):
        import pypdfium2 as pdfium
        pdf = pdfium.PdfDocument(str(PDF))
        for n in range(1, len(pdf) + 1):
            (TEXTS / f"t{n:03d}.txt").write_text(pdf[n - 1].get_textpage().get_text_range().replace("\r\n", "\n"), encoding="utf-8")
    for f in sorted(TEXTS.glob("t???.txt")):
        n = int(f.stem[1:])
        if FIRST_PAGE <= n <= LAST_PAGE:
            yield n, f.read_text(encoding="utf-8").splitlines()


def parse():
    recs, cur, field = [], None, None
    label_rx = re.compile(r"^(" + "|".join(re.escape(x) for x in LABELS) + r")\s*:\s*(.*)$", re.I)
    for page, lines in page_texts():
        for t in (x.strip() for x in lines):
            m = label_rx.match(t)
            if m:
                lab = m.group(1).lower()
                if lab == "cím":
                    cur = {"oldal": page}
                    recs.append(cur)
                if cur is not None:
                    field = lab
                    cur[field] = m.group(2).strip()
            elif cur is not None and field and t and re.fullmatch(r"[A-ZÁÉÍÓÖŐÚÜŰ .\-–/]{4,}", t):
                field = None                                    # a street heading ('BALZAC UTCA') ends the record
            elif cur is not None and field and t and not re.fullmatch(r"\d{1,3}|Ill\.?.*", t):
                cur[field] = (cur[field] + " " + t).strip()
    return recs


def year_of(s):
    s = (s or "").strip()
    m = re.fullmatch(r"(\d{4})\s*[-–]\s*(\d{4})", s)
    if m:
        return int(m.group(2))
    m = re.match(r"^(\d{4})\s*(?:/|\(|$)", s)
    return int(m.group(1)) if m else None


def known_names():
    names = {}
    for ft in json.load(open("data/varos/epuletek_vegleges.geojson", encoding="utf-8"))["features"]:
        for n in re.split(r"\s*[;,]\s*", ft["properties"].get("tervezo") or ""):
            n = re.sub(r"\s*\(.*?\)\s*$", "", n).strip()
            if n:
                names.setdefault(fold(n), n)
    return names


def canonical(name, known):
    """The form used in our data: exact match ignoring accents/spaces (the book's text has 'Ern ő', 'Rezsó'), else a close match (a lost letter), else as is."""
    k = fold(name)
    if k in known:
        return known[k]
    near = [x for x in known if x[:1] == k[:1] and abs(len(x) - len(k)) <= 2]
    m = difflib.get_close_matches(k, near, n=1, cutoff=0.92)
    return known[m[0]] if m else name


ROLE = re.compile(r"\s+(?:építész és építőmester|építőmesterek|építőmester|okl\.? mérnök és építőmester|okl\.? mérnök|építész|mérnök)\.?$", re.I)


def clean_architects(raw, known):
    """-> (names list, year from the glued 'tervezésiév: ...' text, doubtful?)"""
    s = re.sub(r"\s+", " ", raw or "").strip()
    year_text = ""
    m = re.search(r"\s*tervez[ée]si\s*év\s*:\s*(.*)$", s, re.I)
    if m:
        year_text, s = m.group(1), s[:m.start()]
    if not s or re.fullmatch(r"ismeretlen|nem ismert", s, re.I):
        return [], year_text, False
    doubtful = bool(re.match(r"^\((?:\?|7)\)", s)) or " v. " in s or "?" in s
    s = re.sub(r"alaprajz ismeretlen,?\s*homlokzat\s*:", "", s, flags=re.I)
    names = []
    for part in re.split(r"\s+és\s+|\s*/\s*|\s*;\s*|\s+v\.\s+", s):
        part = re.sub(r"\([^)]*\)", " ", part)                   # '(Adler)', '(alaprajz)', '(beczkói)', '(?)'
        part = ROLE.sub("", re.sub(r"\s+", " ", part).strip())
        part = re.sub(r"^(?:\(\?\)|\(7\))\s*", "", part).strip(" ,.")
        if len(part) < 4 or re.search(r"\bRt\b|Kft|Bt\b", part):
            continue
        names.append(canonical(part, known))
    return names, year_text, doubtful


def main():
    known = known_names()
    ep, index, _streets = fp.load_buildings("XIII")
    cur = {}
    for ft in json.load(open("data/varos/epuletek_vegleges.geojson", encoding="utf-8"))["features"]:
        p = ft["properties"]
        cur[(p["osm_tipus"], p["id"])] = (p.get("ev"), p.get("ev_forras"), p.get("tervezo"))
    recs = parse()
    rows, by_building = [], defaultdict(list)
    for r in recs:
        cim = re.sub(r"\s+", " ", r.get("cím", "")).strip()
        addrs = [a.strip() for a in re.split(r"\s+[–-]\s+", cim) if a.strip()]
        keys, whys, good_keys = [], [], []
        for a in addrs:
            k, why, _sure = fp.match({"cim": a, "fajl": "k", "lat": None}, ep, index, "XIII", {})
            whys.append(why)
            keys += [x for x in k if x not in keys]
            if why in GOOD_MATCH:
                good_keys += [x for x in k if x not in good_keys]
        names, year_text, doubtful = clean_architects(r.get("építész(ek)", ""), known)
        built = year_of(r.get("építés éve") or r.get("építési év") or "")
        design = year_of(r.get("tervezési év") or year_text)
        year = built or design
        row = {"oldal": r["oldal"], "cim": cim, "osm": " | ".join(f"{t} {i}" for t, i in keys), "parositas": "; ".join(whys),
               "epitesz_nyers": r.get("építész(ek)", ""), "epitesz": ", ".join(names), "bizonytalan": "igen" if doubtful else "",
               "ev_nyers": r.get("tervezési év", "") or year_text, "ev": year or "", "ev_fajta": "építés éve" if built else ("tervezési év" if design else ""),
               "stilus": r.get("építészeti stílus", ""), "dontes": ""}
        # exact address match(es): one building, or several parts of a corner house that lie close to each other
        near = all(math.dist(ep[a]["c"], ep[b]["c"]) <= CORNER_MAX for a in good_keys for b in good_keys)
        ok = bool(good_keys) and near and not any(w in ("több jelölt", "a legnagyobb épület") for w in whys)
        row["dontes"] = "" if ok else ("több épület" if len(good_keys) > 1 else "nincs/bizonytalan cím-párosítás")
        if ok:
            for k in good_keys:
                by_building[k].append(row)
        rows.append(row)
    facts = []
    stat = Counter()
    for key, items in by_building.items():
        items = list({id(i): i for i in items}.values())
        years = {i["ev"] for i in items if i["ev"]}
        archs = {i["epitesz"] for i in items if i["epitesz"] and not i["bizonytalan"]}
        if len(items) > 1 and (len(years) > 1 or len(archs) > 1):
            for i in items:
                i["dontes"] = "ugyanarra az épületre több, eltérő rekord"
            stat["ütköző rekordok"] += 1
            continue
        i = items[0]
        remark = f"{SOURCE}, {i['oldal']}. PDF-oldal: {i['cim']}" + (f" ({i['ev_fajta']})" if i["ev_fajta"] else "")
        e0, evf, tv0 = cur.get(key, (None, None, None))
        if i["ev"]:
            facts.append((key[0], key[1], "ev", i["ev"], "bolla", remark))
            stat["ev: új" if not e0 else ("ev: egyezik" if abs(int(i["ev"]) - int(str(e0)[:4])) <= 2 else "ev: eltér >2 év")] += 1
            i["dontes"] = "ev" + (" (új)" if not e0 else (" (megvan, " + str(e0) + " " + str(evf) + ")"))
        if i["epitesz"] and not i["bizonytalan"]:
            facts.append((key[0], key[1], "tervezo", i["epitesz"], "bolla", remark))
            stat["tervező: új" if not tv0 else "tervező: van már"] += 1
            i["dontes"] = (i["dontes"] + " + " if i["dontes"] else "") + "tervező" + (" (új)" if not tv0 else f" (megvan: {tv0})")
        if not i["dontes"]:
            i["dontes"] = "nincs év és nincs tervező a rekordban"
    write_facts(OUTPUT, facts)
    with open(OVERVIEW, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]), delimiter=";", lineterminator="\r\n")
        w.writeheader()
        w.writerows(rows)
    print(f"{len(rows)} rekord, {len(facts)} tény -> {OUTPUT}")
    for k, v in sorted(stat.items()):
        print(f"  {k}: {v}")
    print("  döntések:", dict(Counter(r["dontes"].split(" (")[0] for r in rows)))


if __name__ == "__main__":
    sys.exit(main())
