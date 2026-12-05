"""Plaques (emléktáblák) of Budapest from the Hungarian Wikipedia district pages: PILOT version.

Run (in the project folder):   py facts_plaques.py I          (the district's roman number; default: I)

What it does:
  1. Downloads the wikitext of 'Emléktáblák Budapest <X>. kerületében' (cached in data/emlektabla/, polite pace).
  2. Reads the gallery lines (file name | caption): section, person/topic, street + house number, sculptor.
  3. Matches the address to OSM buildings (street + house number, the district helps; the same rules as facts_wikipedia_list.py).
  4. Asks Commons for the image's author, licence and size (batches of 50).
Output:  data/emlektabla/<X>_sorok.csv       - every gallery line, parsed
         data/emlektabla/<X>_parositas.csv   - the same with the matched OSM building(s) and the Commons data
         data/emlektabla/<X>_nem_parositott.csv - the lines without a unique building (for checking)
Matching order (the 'parositas' column tells which rule decided; 'bizonyossag' is magas/közepes):
  1. manual decision: forras/emlektabla_kezi.csv (fajl;osm_azonosito;megjegyzes; "nem" = skip)
  2. the exact address, then the house number, in the plaque's district
  3. several candidates: the Commons geotag of the photo, then the largest building (3x), then the only relation
  4. no such address (e.g. a corner house stored under the other street): the Commons geotag (if the building has no conflicting
     number on the same street), or the place interpolated from the neighbouring house numbers (the method of facts_corner.py)
Nothing here touches the live data: this is a pilot for measuring the match rate.
"""
import collections
import csv
import json
import math
import re
import sys
import time
import urllib.parse
from pathlib import Path

from common import http_json
from facts_wikipedia_list import ADDRESSES, BUILDINGS, MIN_AREA, area, numbers_, read_, street_key, tokens

OUT = Path("data/emlektabla")
MANUAL = Path("forras/emlektabla_kezi.csv")
KX = 111320 * math.cos(math.radians(47.5))
KY = 110574
STREET = re.compile(r"\b(utca|u\.?|út|tér|körút|krt\.|sétány|köz|rakpart|sor|park|lépcső|liget|fasor|udvar|dűlő|sikátor|átjáró|híd)\b", re.I)
SECTION_SKIP = re.compile(r"^(Emléktáblák|Galéria)$", re.I)


def api_wikipedia(**p):
    p["format"] = "json"
    return http_json("https://hu.wikipedia.org/w/api.php?" + urllib.parse.urlencode(p))


def download(kerulet):
    OUT.mkdir(parents=True, exist_ok=True)
    cache = OUT / f"{kerulet}_wikitext.txt"
    if cache.exists():
        return cache.read_text(encoding="utf-8")
    d = api_wikipedia(action="parse", page=f"Emléktáblák Budapest {kerulet}. kerületében", prop="wikitext", redirects=1)
    text = d["parse"]["wikitext"]["*"]
    cache.write_text(text, encoding="utf-8")
    return text


def clean(s):
    s = re.sub(r"<!--.*?-->", "", s, flags=re.S)
    s = re.sub(r"<ref[^>]*>.*?</ref>|<ref[^>]*/>|\{\{jegyzet\|.*?\}\}|</?small>", "", s, flags=re.S | re.I)
    s = re.sub(r"</?center>", "", s, flags=re.I)
    s = re.sub(r"\{\{-\}\}|<br\s*/?>", "\x1f", s, flags=re.I)
    s = re.sub(r"\[\[(?:[^\]|]*\|)?([^\]]*)\]\]", r"\1", s)            # [[a|b]] -> b
    s = re.sub(r"'''?", "", s)
    return s


def person_link(s):
    m = re.search(r"\[\[([^\]|#]+)(?:\|[^\]]*)?\]\]", re.sub(r"</?center>", "", s))
    return m.group(1).strip() if m else ""


LINK = re.compile(r"\[\[([^\]|#]+)(?:#[^\]|]*)?(?:\|([^\]]*))?\]\]")
REFS = re.compile(r"<!--.*?-->|<ref[^>]*>.*?</ref>|<ref[^>]*/>|\{\{jegyzet\|.*?\}\}", re.S | re.I)


def wiki_links(raw):
    """'[[Czinder Antal|Czinder]]' -> [('Czinder', 'Czinder Antal')] (shown text, article); namespace/interwiki targets are skipped."""
    return [((m.group(2) or m.group(1)).strip(), m.group(1).strip()) for m in LINK.finditer(raw) if ":" not in m.group(1)]


def join_links(pairs):
    return " ¦ ".join(f"{a}⇒{b}" for a, b in pairs)


def split_links(text):
    return [tuple(x.split("⇒", 1)) for x in text.split(" ¦ ") if "⇒" in x]


def parse(text):
    rows, section = [], ""
    for line in text.splitlines():
        m = re.match(r"^=+\s*(.*?)\s*=+\s*$", line)
        if m:
            section = re.sub(r"\[\[(?:[^\]|]*\|)?([^\]]*)\]\]", r"\1", m.group(1))
            continue
        m = re.match(r"^(?:Fájl|File|Kép):([^|\n]+?)\s*\|(.*)$", line.strip())
        if not m:
            continue
        file_, caption = m.group(1).strip(), m.group(2)
        parts = [p.strip() for p in clean(caption).split("\x1f") if p.strip()]
        creator = next((re.sub(r"\s*alkotása\.?$", "", p) for p in parts if re.search(r"alkotása|alkotásai", p)), "")
        address = ""
        for p in reversed(parts):
            if re.search(r"alkotása", p):
                continue
            if STREET.search(p) and re.search(r"\d", p):
                address = p
                break
            if STREET.search(p) and not address:
                address = p
        rest = [p for p in parts if p != address and "alkotása" not in p]
        tl, kl = [], []
        for raw in re.split(r"\{\{-\}\}|<br\s*/?>", re.sub(r"</?center>", "", REFS.sub("", caption), flags=re.I)):
            c = clean(raw).strip()
            if c and c != address:
                (kl if re.search(r"alkotása|alkotásai", c) else tl).extend(wiki_links(raw))
        kind = "botlatókő" if "otlat" in section or "stolperstein" in file_.lower() else ("múzeum" if "Múzeum" in section else "emléktábla")
        rows.append({"szekcio": section, "fajta": kind, "fajl": file_, "felirat": " | ".join(parts), "tema": " | ".join(rest),
                     "tema_wiki": person_link(caption), "cim": address, "alkoto": creator,
                     "tema_linkek": join_links(tl), "alkoto_linkek": join_links(kl)})
    return rows


def split_address(addr):
    """'Attila út 103.' -> ('attila ut', '103'); without a number -> (street, '')."""
    addr = re.sub(r"\s+", " ", addr).strip().rstrip(".")
    m = re.match(r"^(.*?\b(?:utca|u|út|tér|körút|krt|sétány|köz|rakpart|sor|park|lépcső|fasor|udvar|liget)\.?)\s*(\d.*)?$", addr, re.I)
    if not m:
        return "", ""
    return street_key(m.group(1)), (m.group(2) or "").strip()


def norm_number(h):
    return re.sub(r"[\s./]", "", (h or "").lower())


def ring_m(ring):
    return [(c[0] * KX, c[1] * KY) for c in ring]


def pip(x, y, ring):
    inside = False
    for i in range(len(ring) - 1):
        x1, y1 = ring[i]
        x2, y2 = ring[i + 1]
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            inside = not inside
    return inside


def dist_ring(x, y, ring):
    best = 1e9
    for i in range(len(ring) - 1):
        ax, ay = ring[i]
        bx, by = ring[i + 1]
        dx, dy = bx - ax, by - ay
        L = dx * dx + dy * dy
        t = 0 if L == 0 else max(0, min(1, ((x - ax) * dx + (y - ay) * dy) / L))
        best = min(best, math.hypot(x - ax - t * dx, y - ay - t * dy))
    return best


def load_buildings(roman):
    ep = {}
    district = _ROMAN.get(roman)
    for f in json.load(open(BUILDINGS, encoding="utf-8"))["features"]:
        p = f["properties"]
        if p.get("tipus") == "roof":
            continue
        k = (p["osm_tipus"], int(p["id"]))
        g = f["geometry"]
        a = area(g["coordinates"])
        if k not in ep or a > ep[k]["ter"]:
            b = {"ter": a, "ker": p.get("kerulet"), "cim": p.get("cim") or "", "adr": []}
            if str(p.get("kerulet") or district) == str(district):
                rs = [g["coordinates"][0]] if g["type"] == "Polygon" else [q[0] for q in g["coordinates"]] if g["type"] == "MultiPolygon" else []
                if rs:
                    b["rs"] = [ring_m(r) for r in rs]
                    b["c"] = (sum(c[0] for c in b["rs"][0]) / len(b["rs"][0]), sum(c[1] for c in b["rs"][0]) / len(b["rs"][0]))
            ep[k] = b
    index = collections.defaultdict(set)          # (street, number) -> building keys
    exact = collections.defaultdict(set)          # (street, normalized house number text, e.g. '35b') -> building keys
    streets = collections.defaultdict(set)
    known = collections.defaultdict(list)         # street -> [(number, centroid)] in the district (for interpolation)
    for r in read_(ADDRESSES):
        k = (r["osm_tipus"], int(r["id"]))
        if k not in ep:
            continue
        u = street_key(r["utca"])
        ep[k]["adr"].append((u, r["hazszam"]))
        streets[u].add(k)
        exact[(u, norm_number(r["hazszam"]))].add(k)
        for n in numbers_(r["hazszam"]):
            index[(u, n)].add(k)
            if "c" in ep[k]:
                known[u].append((n, ep[k]["c"]))
    index["exact"] = exact
    index["known"] = known
    return ep, index, streets


def near_buildings(ep, lat, lon, maxd=20):
    """[(distance m, key)] of the district's buildings around the point (0 = the point is inside)."""
    x, y = lon * KX, lat * KY
    out = []
    for k, b in ep.items():
        if "rs" not in b or abs(b["c"][0] - x) > 150 or abs(b["c"][1] - y) > 150:
            continue
        d = 0 if any(pip(x, y, r) for r in b["rs"]) else min(dist_ring(x, y, r) for r in b["rs"])
        if d <= maxd:
            out.append((d, k))
    return sorted(out)


def conflicts(ep, k, u, numbers):
    """The building already has an address on this street with other house numbers: it cannot be the plaque's house."""
    mine = [(s, h) for s, h in ep[k]["adr"] if s == u]
    return bool(mine) and not any(numbers_(h) & numbers for _s, h in mine)


def address_text(ep, k):
    return "; ".join(f"{s} {h}" for s, h in ep[k]["adr"][:2]) or "(nincs cím)"


def interpolated(ep, index, u, n):
    """Candidates around the place computed from the neighbouring house numbers of the same parity (facts_corner.py's method)."""
    par = sorted((m, c) for m, c in index["known"].get(u, []) if m % 2 == n % 2)
    lo = [t for t in par if t[0] < n]
    hi = [t for t in par if t[0] > n]
    if lo and hi:
        a, b = lo[-1], hi[0]
        t = (n - a[0]) / (b[0] - a[0])
        est = (a[1][0] + t * (b[1][0] - a[1][0]), a[1][1] + t * (b[1][1] - a[1][1]))
    elif lo or hi:
        est = (lo[-1] if lo else hi[0])[1]
    else:
        return []
    cands = sorted((math.hypot(b["c"][0] - est[0], b["c"][1] - est[1]), k) for k, b in ep.items()
                   if "c" in b and b["ter"] >= MIN_AREA and not any(sa == u for sa, _ in b["adr"])
                   and math.hypot(b["c"][0] - est[0], b["c"][1] - est[1]) < 35)
    return cands


def load_manual():
    out = {}
    if MANUAL.exists():
        for r in read_(str(MANUAL)):
            out[r["fajl"].strip()] = r
    else:
        MANUAL.parent.mkdir(exist_ok=True)
        MANUAL.write_text("\ufefffajl;osm_azonosito;megjegyzes\r\n", encoding="utf-8")
    return out


def add_manual_template(rows, manual):
    """The unresolved rows (with a house number) are added to forras/emlektabla_kezi.csv with an empty osm_azonosito, for you to fill in."""
    todo = [r for r in rows if not r["osm"] and r["fajta"] != "múzeum" and r["fajl"] not in manual
            and r["parositas"] in ("több jelölt", "nincs ilyen cím az OSM-ben", "az OSM-cím másik kerületben van")]
    if not todo:
        return
    with open(MANUAL, "a", encoding="utf-8", newline="") as f:
        for r in todo:
            note = f"{r['cim']} ({r['parositas']})" + (f": {r['jelolt']}" if r["jelolt"] else "")
            f.write(f"{r['fajl']};;{note.replace(';', ',')}\r\n")
    print(f"  {len(todo)} sor a kézi táblába került: {MANUAL} (töltsd ki az osm_azonosito oszlopot: pl. way 123 vagy nem)")


def match(row, ep, index, roman, manual=None):
    """-> (keys, reason, confidence)"""
    man = (manual or {}).get(row["fajl"])
    if man and man["osm_azonosito"].strip():
        v = man["osm_azonosito"].strip()
        if v.lower() == "nem":
            return [], "kézi: kihagyva", ""
        m = re.match(r"^(way|relation|node)\s*[ /:]?\s*(\d+)", v, re.I)
        if m and (m.group(1).lower(), int(m.group(2))) in ep:
            return [(m.group(1).lower(), int(m.group(2)))], "kézi döntés", "magas"
    u, h = split_address(row["cim"])
    point = (float(row["lat"]), float(row["lon"])) if row.get("lat") not in (None, "") else None
    if not u:
        return [], "nincs utca a feliratban", ""
    if not h:
        return [], "nincs házszám", ""
    toks = tokens(h)
    if not toks:
        return [], "nincs házszám", ""
    numbers = {n for n, _ in toks}
    geo = near_buildings(ep, *point) if point else []
    cands = set(index["exact"].get((u, norm_number(h)), set()))          # the exact text first ('35/b')
    if not cands:
        for n, _suffix in toks[:1]:                  # then the first house number
            cands |= index.get((u, n), set())
    other_district = False
    if cands:
        cands = {k for k in cands if ep[k]["ter"] >= MIN_AREA} or cands
        same_district = {k for k in cands if str(ep[k]["ker"]) in (roman, str(_ROMAN.get(roman)), f"{roman}.")}
        if same_district:
            cands = same_district
        elif any(str(ep[k]["ker"]) for k in cands):
            other_district, cands = True, set()
    if cands:
        if len(cands) == 1:
            return sorted(cands), "egyértelmű", "magas"
        hit = [k for _d, k in geo if k in cands]
        if len(hit) == 1:
            return hit, "koordináta (több jelölt közül)", "magas"
        big = sorted(cands, key=lambda k: -ep[k]["ter"])
        if ep[big[0]]["ter"] >= 3 * ep[big[1]]["ter"]:
            return [big[0]], "a legnagyobb épület", "közepes"
        only = [k for k in cands if {n for _s, h in ep[k]["adr"] if _s == u for n in numbers_(h)} == numbers]
        if len(only) == 1:
            return only, "a pontosabb cím (a másiknak több házszáma van)", "közepes"
        rel = [k for k in cands if k[0] == "relation"]
        if len(rel) == 1:
            return rel, "az egyetlen relation", "közepes"
        return sorted(cands), "több jelölt", ""
    # no building with this address
    reason = "az OSM-cím másik kerületben van" if other_district else "nincs ilyen cím az OSM-ben"
    near = [(d, k) for d, k in geo if not conflicts(ep, k, u, numbers)]
    inter = interpolated(ep, index, u, min(numbers)) if numbers else []
    inter_ok = inter and (len(inter) == 1 or inter[1][0] - inter[0][0] > 15)
    if near and inter and inter[0][1] == near[0][1]:
        return [near[0][1]], "koordináta + sarokház-számítás", "magas"
    if near and near[0][0] <= 12 and (len(near) == 1 or near[1][0] - near[0][0] > 6):
        return [near[0][1]], "koordináta", "magas" if near[0][0] == 0 else "közepes"
    if inter_ok:
        return [inter[0][1]], "sarokház (a szomszéd házszámokból számolt hely)", "közepes"
    return [], reason, ""


_ROMAN = {"I": 1, "II": 2, "III": 3, "IV": 4, "V": 5, "VI": 6, "VII": 7, "VIII": 8, "IX": 9, "X": 10, "XI": 11, "XII": 12, "XIII": 13, "XIV": 14,
          "XV": 15, "XVI": 16, "XVII": 17, "XVIII": 18, "XIX": 19, "XX": 20, "XXI": 21, "XXII": 22, "XXIII": 23}


def commons_info(files):
    info, files = {}, list(files)
    for i in range(0, len(files), 50):
        chunk = files[i:i + 50]
        d = http_json("https://commons.wikimedia.org/w/api.php?" + urllib.parse.urlencode({
            "action": "query", "format": "json", "titles": "|".join("File:" + f for f in chunk), "prop": "imageinfo|coordinates",
            "iiprop": "extmetadata|size|url", "iiextmetadatafilter": "Artist|LicenseShortName|ImageDescription", "iiurlwidth": 400,
            "colimit": 50}))
        norm = {n["to"]: n["from"] for n in d.get("query", {}).get("normalized", [])}
        for page in d.get("query", {}).get("pages", {}).values():
            title = page.get("title", "")[5:]
            ii = (page.get("imageinfo") or [{}])[0]
            m = ii.get("extmetadata", {})
            strip = lambda v: re.sub(r"<[^>]+>", "", m.get(v, {}).get("value", "")).strip()
            info[norm.get("File:" + title, "File:" + title)[5:]] = {
                "szerzo": strip("Artist"), "licenc": strip("LicenseShortName"), "szeles": ii.get("width", ""), "magas": ii.get("height", ""),
                "bélyegkép": ii.get("thumburl", ""), "commons_leiras": strip("ImageDescription"),
                "lat": (page.get("coordinates") or [{}])[0].get("lat", ""), "lon": (page.get("coordinates") or [{}])[0].get("lon", "")}
        time.sleep(1)
    return info


def write_csv(path, rows, cols):
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, cols, delimiter=";", extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def display_title(tema):
    """'Konkoly Thege Miklós | és intézete' -> 'Konkoly Thege Miklós és intézete'; the 'alkotó: X' parts are the sculptor."""
    names, artist = [], ""
    for part in [x.strip() for x in tema.split(" | ") if x.strip()]:
        m = re.match(r"^alkotó:\s*(.+)$", part, re.I)
        if m:
            artist = m.group(1).strip()
        elif names and (part[:1].islower() or names[-1].endswith(" és")):
            names[-1] += " " + part
        else:
            names.append(part)
    return " – ".join(names), artist


EXISTS = OUT / "wiki_letezik.json"


def wiki_exists(titles):
    """{title: canonical article title or None (missing / disambiguation page)}, cached in data/emlektabla/wiki_letezik.json."""
    cache = json.loads(EXISTS.read_text(encoding="utf-8")) if EXISTS.exists() else {}
    todo = sorted({t for t in titles if t not in cache})
    for i in range(0, len(todo), 40):
        chunk = todo[i:i + 40]
        d = api_wikipedia(action="query", titles="|".join(chunk), redirects=1, prop="pageprops", ppprop="disambiguation")["query"]
        alias = {n["from"]: n["to"] for n in d.get("normalized", [])}
        redir = {r["from"]: r["to"] for r in d.get("redirects", [])}
        pages = {pg["title"]: pg for pg in d["pages"].values()}
        for t in chunk:
            x = alias.get(t, t)
            x = redir.get(x, x)
            pg = pages.get(x)
            cache[t] = None if (not pg or "missing" in pg or "invalid" in pg or "disambiguation" in pg.get("pageprops", {})) else x
        time.sleep(1.5)
    if todo:
        EXISTS.write_text(json.dumps(cache, ensure_ascii=False, indent=0), encoding="utf-8")
    return cache


def retarget_to_parts(out):
    """The map shows the building:part elements instead of an outline they fully cover (the card is found by the part's id).
    A plaque matched to such a parent outline would never show up: its key is moved to the first part of the parent.
    Keys the map does not know at all (deleted from OSM, or not yet in the built data) are listed, not dropped."""
    final, card = Path("data/varos/epuletek_vegleges.geojson"), Path("terkep3d/data_varos/epuletek.json")
    if not final.exists() or not card.exists():
        print(f"  FIGYELEM: {final} vagy {card} hiányzik: a táblák részre irányítása kimaradt (futtasd előbb az assemble.py + build_tiles.py lépéseket)")
        return out
    known, parts = set(), collections.defaultdict(list)
    for f in json.load(open(final, encoding="utf-8"))["features"]:
        p = f["properties"]
        k = f'{p["osm_tipus"]}/{p["id"]}'
        known.add(k)
        if p.get("szulo_id"):
            parts[f'{p.get("szulo_tipus") or "way"}/{p["szulo_id"]}'].append(k)
    card_text = card.read_text(encoding="utf-8")                      # the group lists ("way 123: ...") make a parent id reachable
    moved, unknown = {}, []
    for k in list(out):
        t, _, i = k.partition("/")
        if k in known or re.search(rf"{t} {i}:", card_text):
            continue
        if parts.get(k):
            moved[k] = parts[k][0]
            out.setdefault(parts[k][0], []).extend(out.pop(k))
        else:
            unknown.append(k)
    if moved:
        print(f"  {len(moved)} épület a térképen részekre bontva: a tábla a rész azonosítójára került ({', '.join(f'{a} -> {b}' for a, b in list(moved.items())[:5])})")
    if unknown:
        print(f"  FIGYELEM: {len(unknown)} kulcs nincs a térképen (a tábla nem jelenik meg): {', '.join(unknown[:10])}")
    return out


def write_json():
    """Every data/emlektabla/*_parositas.csv -> terkep3d/emlektablak.json: {"way/123": [{f, t, k, s, l}]} (the card's Emléktábla section)."""
    out = {}
    links = {}                                                         # file -> (title links, sculptor links), re-read from the cached wikitext
    for wt in sorted(OUT.glob("*_wikitext.txt")):
        for r in parse(wt.read_text(encoding="utf-8")):
            links[r["fajl"]] = (split_links(r["tema_linkek"]), split_links(r["alkoto_linkek"]))
    pairs = {r["fajl"]: r["kozterkep_id"] for r in read_("forras/emlektabla_kozterkep_parok.csv")}      # Wikipedia row -> Köztérkép page
    matched = [r for path in sorted(OUT.glob("*_parositas.csv")) for r in read_(str(path)) if r["osm"]]
    exists = wiki_exists({b for r in matched for pr in links.get(r["fajl"], ([], [])) for _a, b in pr})
    for r in matched:
        if True:
            title, artist = display_title(r["tema"])
            artist = r["alkoto"] or artist
            kind, _, oid = r["osm"].partition(" ")
            author = re.sub(r"\s+", " ", r["szerzo"]).strip()
            m_up = re.match(r"The original uploader was (.+?) at .*Wikipedia\.?$", author)
            if m_up:
                author = m_up.group(1)                                 # the Commons boilerplate -> just the uploader's name
            entry = {"f": r["fajl"], "t": title or r["fajta"].capitalize(), "k": artist, "s": author[:70], "l": r["licenc"], "x": r["fajta"]}
            tl, kl = links.get(r["fajl"], ([], []))
            if [[a, exists[b]] for a, b in tl if exists.get(b)]:
                entry["tl"] = [[a, exists[b]] for a, b in tl if exists.get(b)]
            if [[a, exists[b]] for a, b in kl if exists.get(b)]:
                entry["kl"] = [[a, exists[b]] for a, b in kl if exists.get(b)]
            if r["fajl"] in pairs:
                entry["kt"] = f"https://www.kozterkep.hu/{pairs[r['fajl']]}"
            out.setdefault(f"{kind}/{oid}", []).append(entry)
    names = {r["id"]: [r["nev"], r["cikk"]] for r in read_("forras/emlektabla_kozterkep_nevek.csv")}   # Köztérkép id -> [person, hu.wikipedia article]
    for r in read_("forras/emlektabla_kozterkep.csv"):                  # extra plaques from Köztérkép (own source file; image only where the licence allows)
        if not r["osm_azonosito"]:
            continue
        kind, _, oid = r["osm_azonosito"].partition(" ")
        kind = {"w": "way", "r": "relation", "n": "node"}.get(kind, kind)
        out.setdefault(f"{kind}/{oid}", []).append({
            "q": f"https://www.kozterkep.hu/{r['id']}", "u": r["kep_url"], "t": r["tema"], "k": r["alkoto"], "s": r["fotos"], "l": r["licenc"], "x": "köztérkép", **({"tl": [names[r["id"]]]} if r["id"] in names else {})})
    out = retarget_to_parts(out)
    Path("terkep3d/emlektablak.json").write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"terkep3d/emlektablak.json: {len(out)} épület, {sum(len(v) for v in out.values())} tábla")


def main():
    if "json" in [a.lower() for a in sys.argv[1:]]:
        return write_json()
    roman = (sys.argv[1] if len(sys.argv) > 1 else "I").upper()
    rows = parse(download(roman))
    print(f"{roman}. kerület: {len(rows)} galériasor")
    info = commons_info(r["fajl"] for r in rows)
    for r in rows:
        r.update(info.get(r["fajl"], {}))
    ep, index, _streets = load_buildings(roman)
    manual = load_manual()
    stats = collections.Counter()
    for r in rows:
        if r["fajta"] == "múzeum":
            r["cim"] = r["cim"] or "Tóth Árpád sétány 40."          # the plaques of the Hadtörténeti Múzeum wall
        keys, why, sure = match(r, ep, index, roman, manual)
        r["osm"] = " | ".join(f"{t} {i}" for t, i in keys) if keys and len(keys) == 1 else ""
        r["jelolt"] = " | ".join(f"{t} {i}" + (f" ({address_text(ep, (t, i))})" if (t, i) in ep else "") for t, i in keys) if len(keys) > 1 else ""
        r["parositas"] = why
        r["bizonyossag"] = sure
        r["osm_cim"] = address_text(ep, keys[0]) if len(keys) == 1 and keys[0] in ep else ""
        stats[(r["fajta"], r["osm"] != "")] += 1
    add_manual_template(rows, manual)
    cols = ["szekcio", "fajta", "fajl", "felirat", "tema", "tema_wiki", "cim", "alkoto", "osm", "osm_cim", "jelolt", "parositas", "bizonyossag", "lat", "lon", "szerzo", "licenc", "szeles", "magas", "bélyegkép", "commons_leiras", "tema_linkek", "alkoto_linkek"]
    write_csv(OUT / f"{roman}_sorok.csv", rows, cols)
    write_csv(OUT / f"{roman}_parositas.csv", [r for r in rows if r["osm"]], cols)
    write_csv(OUT / f"{roman}_nem_parositott.csv", [r for r in rows if not r["osm"]], cols)
    for k, v in sorted(stats.items()):
        print(f"  {k[0]:10s} {'párosítva' if k[1] else 'nincs':10s} {v}")
    print("  okok:", dict(collections.Counter(r["parositas"] for r in rows if not r["osm"])))


if __name__ == "__main__":
    main()
