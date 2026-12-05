"""Second pass for the still unmatched plaques: corner houses (the address is stored under the cross street) and plaques with a geotag.

Run (in the project folder):   py facts_plaques_sarok.py            (dry run: only writes data/emlektabla/sarok_javaslat.csv)
                               py facts_plaques_sarok.py --apply    (also writes the sure cases to forras/emlektabla_kezi.csv)

For every open Wikipedia row (data/emlektabla/<X>_nem_parositott.csv) it collects the streets named in the address, the inscription and the
Commons description ("X utca sarok", "corner of X and Y"), then
  - with a geotag: looks at the buildings within 40 m that have an address on one of those streets;
  - without a geotag: looks for buildings that have addresses on two of those streets (a corner house).
Exactly one such building = JAVASOL (sure case); several = JELÖLT (a human decides); none = NINCS. Only JAVASOL rows are applied."""
import csv
import glob
import re
import sys
from pathlib import Path

from facts_plaques import MANUAL, MIN_AREA, conflicts, load_buildings, near_buildings, split_address, tokens
from facts_wikipedia_list import numbers_, read_

OUT = Path("data/emlektabla")
TYPES = {"u": r"utca|u\.?|u\b", "ut": r"út|ut\b|u\.", "krt": r"körút|krt\.?", "tér": r"tér|tere|square", "köz": r"köz", "sétány": r"sétány", "rakpart": r"rakpart",
         "park": r"park", "lépcső": r"lépcső", "fasor": r"fasor", "sor": r"sor", "udvar": r"udvar", "liget": r"liget"}
W = r"\wáéíóöőúüű"


def mentioned(text, streets):
    """Street keys of the district named in the text."""
    t = text.lower()
    found = set()
    for key in streets:
        base, _, typ = key.rpartition(" ")
        if typ not in TYPES or len(base) < 3:
            continue
        if re.search(rf"(?<![{W}]){re.escape(base)}(?![{W}])\s*(?:{TYPES[typ]}|és\b|and\b|[-–,])", t):
            found.add(key)
    return found


def main():
    apply_ = "--apply" in sys.argv
    result, counts = [], {"JAVASOL": 0, "JELÖLT": 0, "NINCS": 0}
    manual = {r["fajl"].strip(): r for r in read_(str(MANUAL))}
    for path in sorted(glob.glob(str(OUT / "*_nem_parositott.csv"))):
        roman = Path(path).name.split("_")[0]
        rows = [r for r in read_(path) if r["fajta"] != "múzeum" and r["parositas"] != "kézi: kihagyva"]
        if not rows:
            continue
        ep, index, streets = load_buildings(roman)
        for r in rows:
            text = " ".join([r["cim"], r["felirat"], r["commons_leiras"]])
            ms = mentioned(text, streets)
            u, h = split_address(r["cim"])
            numbers = {n for n, _ in tokens(h)} if h else set()
            if u in streets:
                ms.add(u)
            cands, how = [], ""
            if r["lat"]:
                near = [(d, k) for d, k in near_buildings(ep, float(r["lat"]), float(r["lon"]), 40) if ep[k]["ter"] >= MIN_AREA]
                if u and numbers:
                    near = [(d, k) for d, k in near if not conflicts(ep, k, u, numbers)]
                on = [(d, k) for d, k in near if any(s in ms for s, _h in ep[k]["adr"])]
                cands, how = on, "geotag + utca"
                if not on:
                    cands, how = near[:3], "csak közelség"
                    kind = "JELÖLT" if near else "NINCS"
                else:
                    kind = "JAVASOL" if len(on) == 1 else "JELÖLT"
            else:
                two = [k for k, b in ep.items() if "rs" in b and b["ter"] >= MIN_AREA and len({s for s, _h in b["adr"] if s in ms}) >= 2
                       and not (u and numbers and conflicts(ep, k, u, numbers))]
                cands, how = [(0, k) for k in two], "két utca címe"
                kind = "JAVASOL" if len(two) == 1 else ("JELÖLT" if two else "NINCS")
            counts[kind] += 1
            result.append({"kerulet": roman, "fajl": r["fajl"], "cim": r["cim"], "utcak": ", ".join(sorted(ms)), "dontes": kind, "mod": how,
                           "jeloltek": "; ".join(f"{k[0]} {k[1]} ({d:.0f} m; {', '.join(f'{s} {hh}' for s, hh in ep[k]['adr'][:2]) or 'nincs cím'})" for d, k in cands[:4])})
    with open(OUT / "sarok_javaslat.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, list(result[0].keys()), delimiter=";")
        w.writeheader()
        w.writerows(result)
    print(counts, "->", OUT / "sarok_javaslat.csv")
    if apply_:
        b = MANUAL.read_bytes().decode("utf-8")
        lines = b.splitlines()
        done = 0
        for x in result:
            if x["dontes"] != "JAVASOL":
                continue
            key = re.match(r"(way|relation|node) \d+", x["jeloltek"]).group(0)
            note = "sarokház-keresés: " + x["mod"]
            hit = [i for i, ln in enumerate(lines) if ln.split(";")[0] == x["fajl"]]
            if hit:
                parts = lines[hit[0]].split(";")
                if parts[1].strip():
                    continue
                lines[hit[0]] = f"{parts[0]};{key};{note} | {';'.join(parts[2:])}".replace(";", ",", 0)
            else:
                lines.append(f"{x['fajl']};{key};{note}")
            done += 1
        MANUAL.write_bytes(("\r\n".join(lines) + "\r\n").encode("utf-8"))
        print(f"{done} sor kitöltve: {MANUAL}")


if __name__ == "__main__":
    main()
