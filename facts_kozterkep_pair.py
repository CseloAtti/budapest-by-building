"""Pairs the Köztérkép plaques of one district (facts_kozterkep.py <X> --items) with the Wikipedia rows and the OSM buildings. Only clear cases are written.

Run (in the project folder):   py facts_kozterkep_pair.py X            (writes)
                               py facts_kozterkep_pair.py X --dry-run  (only prints)

For every Köztérkép item of data/emlektabla/kozterkep/<X>_lista.json (its page in item/<id>.html):
  1. reads the address, the coordinates, the licence, the artist, the uploader and the photo from the page;
  2. PAIR   - if a Wikipedia row of the same district (data/emlektabla/<X>_parositas.csv) is on the same building (within 60 m of the Köztérkép
              coordinates) and the titles share a word: forras/emlektabla_kozterkep_parok.csv gets the pair (the card then links the Köztérkép page);
  3. EXTRA  - otherwise, if the address resolves to exactly one OSM building with high confidence (the same rules as facts_plaques.py) and that
              building is within 60 m of the coordinates: forras/emlektabla_kozterkep.csv gets a new plaque (photo only where the licence allows);
  4. REVIEW - anything else is only printed (and written to data/emlektabla/kozterkep/<X>_ellenorzes.csv) for a human to decide.
Items already in the two forras files are skipped (the script can be run again). Nothing here touches the live data."""
import csv
import html
import json
import re
import sys
from pathlib import Path

from facts_plaques import load_buildings, match, near_buildings
from facts_wikipedia_list import read_

KT = Path("data/emlektabla/kozterkep")
OUT = Path("data/emlektabla")
EXTRA = Path("forras/emlektabla_kozterkep.csv")
PAIRS = Path("forras/emlektabla_kozterkep_parok.csv")
GENERIC = {"emlék", "tábla", "emlékt", "dombo", "emlékm", "a", "az"}
STREET_SIGN = re.compile(r"utcanévtábla|utcatábla|utca-utcatábla|útjelző|házszám", re.I)           # street signs are not plaques


def licence(txt):
    m = re.search(r"Felhasználási jogok (.+?) Kép megnyitása", txt)
    s = m.group(1).strip() if m else ""
    if not s:
        return ""
    if "Nincs engedély" in s:
        return "Nincs engedély"
    if "Nevezd meg" not in s:
        return s
    parts = ["BY"] + (["NC"] if "Ne add el" in s else []) + (["ND"] if "Ne változtasd" in s else []) + (["SA"] if "Így add tovább" in s else [])
    return "CC " + "-".join(parts) + " 4.0"


def parse_item(h):
    raw = (KT / "item" / f"{h['id']}.html").read_text(encoding="utf-8")
    txt = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", raw)))
    m = re.search(r"Budapest , [IVX]+\. kerület, (.+?) Fotólista megnyitása", txt)
    co = re.search(r"(4[67]\.\d{5,}),(19\.\d{5,})", raw)
    photo = re.findall(r"https://s3[^\"' ]+/photos/[^\"' ]+?_1\.jpg", raw)
    artist = re.search(r"Alkotó (.+?) Település", txt)
    up = re.search(r"Feltöltő (.+?) Azonosító", txt)
    return {"id": h["id"], "cim": h["cim"], "cim_": (m.group(1).strip() if m else ""), "lat": float(co.group(1)) if co else None,
            "lon": float(co.group(2)) if co else None, "licenc": licence(txt), "kep": photo[0][:-6] + "_4.jpg" if photo else "",
            "alkoto": artist.group(1).strip() if artist else "", "fotos": up.group(1).strip() if up else ""}


def stems(s):
    return {w[:5] for w in re.findall(r"[^\W\d_]{4,}", s.lower())} - GENERIC


def append(path, line):
    b = path.read_bytes()
    path.write_bytes(b + (b"" if b.endswith(b"\n") else b"\r\n") + (line.replace("\n", " ") + "\r\n").encode("utf-8"))


def main():
    roman = (sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("--") else "X").upper()
    dry = "--dry-run" in sys.argv
    hits = json.loads((KT / f"{roman}_lista.json").read_text(encoding="utf-8"))
    have = {r["id"] for r in read_(str(EXTRA))} | {r["kozterkep_id"] for r in read_(str(PAIRS))}
    if "--retest" in sys.argv:                  # also runs the items already written (never writes): to check the rules
        have, dry = set(), True
    ep, index, _streets = load_buildings(roman)
    wiki = []
    if (OUT / f"{roman}_parositas.csv").exists():
        wiki = [r for r in read_(str(OUT / f"{roman}_parositas.csv")) if r["osm"]]
    paired_files = {r["fajl"] for r in read_(str(PAIRS))}
    review, counts = [], {"PAIR": 0, "EXTRA": 0, "REVIEW": 0, "skip": 0}
    for h in hits:
        if h["id"] in have:
            counts["skip"] += 1
            continue
        if not (KT / "item" / f"{h['id']}.html").exists():
            continue
        if STREET_SIGN.search(h["cim"]) and "emlék" not in h["cim"].lower():
            counts["skip"] += 1
            continue
        it = parse_item(h)
        near = near_buildings(ep, it["lat"], it["lon"], maxd=60) if it["lat"] else []
        near_keys = {f"{k[0]} {k[1]}": d for d, k in near}
        same = [w for w in wiki if w["osm"] in near_keys and stems(it["cim"]) & stems(w["tema"] + " " + w["fajl"])
                and (near_keys[w["osm"]] <= 30 or len(stems(it["cim"]) & stems(w["tema"] + " " + w["fajl"])) >= 2)]      # close by, or two shared words      # the Wikipedia row of this plaque
        pair = [w for w in same if w["fajl"] not in paired_files]
        if same and not pair:
            print(f"SKIP   {roman} #{it['id']} {it['cim']}: a Wikipedia-sora már párosítva van ({same[0]['fajl']})")
            counts["skip"] += 1
            continue
        if len(pair) == 1:
            w = pair[0]
            print(f"PAIR   {roman} #{it['id']} {it['cim']}  <->  {w['fajl']}  ({w['osm']}, {near_keys[w['osm']]:.0f} m)")
            if not dry:
                append(PAIRS, f"{it['id']};{w['fajl'].replace(';', ',')};automatikus: ugyanaz az épület ({near_keys[w['osm']]:.0f} m) és közös szó a címben")
                paired_files.add(w["fajl"])
            counts["PAIR"] += 1
            continue
        keys, why, sure = ([], "nincs cím vagy koordináta", "")
        if it["cim_"] and it["lat"]:
            keys, why, sure = match({"fajl": "", "cim": it["cim_"], "lat": it["lat"], "lon": it["lon"]}, ep, index, roman)
        if len(keys) == 1 and sure == "magas" and f"{keys[0][0]} {keys[0][1]}" in near_keys and "tábla" in it["cim"].lower():
            osm = f"{keys[0][0]} {keys[0][1]}"
            note = f"automatikus: {why} {sure}" + ("" if it["licenc"] != "Nincs engedély" else " | kép nélkül: a Köztérképen nincs felhasználási engedély")
            print(f"EXTRA  {roman} #{it['id']} {it['cim']} | {it['cim_']} -> {osm} ({why}) {it['licenc']}")
            if not dry:
                kep = "" if it["licenc"] in ("Nincs engedély", "") else it["kep"]
                row = [it["id"], it["cim_"], it["cim"], it["alkoto"], kep, it["fotos"], it["licenc"], osm, note]
                append(EXTRA, ";".join(c.replace(";", ",") for c in row))
            counts["EXTRA"] += 1
            continue
        cands = "; ".join(f"{k[0]} {k[1]} ({d:.0f} m)" for d, k in near[:3])
        print(f"REVIEW {roman} #{it['id']} {it['cim']} | {it['cim_'] or '(nincs cím)'} | {why} | {cands or 'nincs épület 60 m-en belül'} | {it['licenc']}")
        review.append({"id": it["id"], "cim": it["cim"], "cím": it["cim_"], "ok": why, "jelöltek": cands, "licenc": it["licenc"], "link": h["url"]})
        counts["REVIEW"] += 1
    if review and not dry:
        with open(KT / f"{roman}_ellenorzes.csv", "w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, list(review[0].keys()), delimiter=";")
            w.writeheader()
            w.writerows(review)
    print(f"{roman}. kerület Köztérkép: {counts}")


if __name__ == "__main__":
    main()
