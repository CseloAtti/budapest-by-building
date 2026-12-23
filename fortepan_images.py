"""fortepan_images.py - historical photos from Fortepan for the buildings. LINKS only (the owner has Fortepan's permission
to link; CC BY-SA 3.0), no image is downloaded. For now only District V (test).

    py fortepan_images.py            review sheet with the next 20 buildings
    py fortepan_images.py --db 40    ... with 40 buildings

Input:  fortepan.hu's own search service (all photos of "Budapest V.", cached in data/cache/fortepan_budapest_V.json),
        data/varos/ (buildings, addresses), forras/fortepan_valogatas.csv (the decisions made so far)
Output: fortepan_ellenorzes.html (review sheet with thumbnails; open it through the editor server:
        py editor_server.py, then http://localhost:8000/fortepan_ellenorzes.html). The "Mentés" button writes the
        decisions into forras/fortepan_valogatas.csv; assemble.py adds the approved ("igen") photos to the buildings
        next to the links entered by hand (merge_approved below).
"""
import csv
import html
import json
import re
import sys
import time
import urllib.request
from pathlib import Path

from common import building_key

API = "https://fortepan.hu/api/elastic/media/_search"
TOWN, DISTRICT = "Budapest V.", "5"
CACHE = Path("data/cache/fortepan_budapest_V.json")
REVIEW = Path("forras/fortepan_valogatas.csv")
SHEET = Path("fortepan_ellenorzes.html")
COLUMNS = ["mid", "kell", "osm_tipus", "id", "ev", "szerzo"]
IMAGE = "https://fortepan.download/file/fortepan-eu/{}/fortepan_{}.jpg"
SKIP_TAGS = {"hátlap", "portré", "műterem", "enteriőr", "légi felvétel", "látkép", "igazolványkép",
             # learned from the first review: events, people, shop windows and interiors, not the building
             "kettős portré", "csoportkép", "esküvő", "menyasszony", "vőlegény", "szertartás", "liturgia", "templombelső",
             "bírósági tárgyalás", "tanú", "üzletbelső", "kirakat", "próbababa", "üzletportál", "neon felirat", "neonreklám",
             "belső udvar", "körfolyosó", "konyha", "könyvespolc", "asztal", "karosszék", "szőnyeg", "bútor", "hidegkonyha",
             "munkahely", "mikrofon"}
BUILDING_TAGS = re.compile(r"-terv$|-stílus$|építészet|^(középület|palota|épület|bérház|sarokház|templom|szálloda)$")
RELATION = re.compile(r"szemben|hatter|jobbra|balra|mogott|fele|felol|elott|nezve")     # the building is only a landmark here
SERIES = 2                  # at most this many candidates with the same description and year (photo series)
SKIP_TEXT = re.compile(r"műterem|műterm|fényképész|látkép|belseje|helyiség|kilátás|tornyából|tetejéről|lépcsőház|udvara\b|udvarán|udvaron")
PER_BUILDING = 4            # at most this many approved photos are added to a building
CANDIDATES = 12             # at most this many candidates of a building are shown at once
MAX_LINES = 12              # the editor does not accept more image lines on one building


# ---------- the approved photos -> building data (used by assemble.py) ----------
def read_review():
    if not REVIEW.exists():
        return []
    with open(REVIEW, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f, delimiter=";"))


def photo_line(row):
    who = (row.get("szerzo") or "").strip()
    who = f"Fortepan / {who}" if who and who != "Fortepan" else "Fortepan"
    year = (row.get("ev") or "").strip()
    caption = f"{year} – {who}" if year else who
    return f"{caption}|{IMAGE.format(1600, int(row['mid']))}"


def merge_approved(features, rows=None):
    """Adds the approved photos to kepek_linkek. The links already there stay as they are; the same Fortepan photo
    is not added twice. A part of a building gets the photos of its parent. Returns the number of features changed."""
    approved = {}
    for r in read_review() if rows is None else rows:
        if (r.get("kell") or "").strip().lower() == "igen":
            approved.setdefault((r["osm_tipus"], int(r["id"])), []).append(r)
    changed = 0
    for ft in features:
        p = ft["properties"]
        key = (p.get("szulo_tipus") or "way", int(p["szulo_id"])) if p.get("resz") and p.get("szulo_id") else building_key(p)
        if key not in approved:
            continue
        lines = [x for x in str(p.get("kepek_linkek") or "").split("\n") if x.strip()]
        have = {int(m) for x in lines for m in re.findall(r"fortepan_(\d+)", x)}
        added = 0
        for r in sorted(approved[key], key=lambda r: (r.get("ev") or "", int(r["mid"]))):
            if int(r["mid"]) in have or added >= PER_BUILDING or len(lines) >= MAX_LINES:
                continue
            lines.append(photo_line(r))
            have.add(int(r["mid"]))
            added += 1
        if added:
            p["kepek_linkek"] = "\n".join(lines)
            changed += 1
    return changed


def save_decisions(data_):
    """The "Mentés" button of the review sheet (through editor_server.py). Returns (number of rows, error message)."""
    items = data_.get("tetelek")
    if not isinstance(items, list) or not items:
        return 0, "Nincs menthető döntés."
    new = {}
    for t in items:
        try:
            row = {"mid": str(int(t["mid"])), "kell": t["kell"], "osm_tipus": t["osm_tipus"], "id": str(int(t["id"])),
                   "ev": str(t.get("ev") or ""), "szerzo": str(t.get("szerzo") or "")}
        except (KeyError, TypeError, ValueError):
            return 0, "Hibás adat."
        if (row["kell"] not in ("igen", "nem") or row["osm_tipus"] not in ("way", "relation") or not re.fullmatch(r"\d{0,4}", row["ev"])
                or len(row["szerzo"]) > 60 or re.search(r"[<>\"|;\x00-\x1f]", row["szerzo"])):
            return 0, "Hibás adat."
        new[(row["mid"], row["osm_tipus"], row["id"])] = row
    rows = {(r["mid"], r["osm_tipus"], r["id"]): r for r in read_review()}
    rows.update(new)
    REVIEW.parent.mkdir(exist_ok=True)
    temp = REVIEW.with_suffix(".tmp")
    with open(temp, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, COLUMNS, delimiter=";", lineterminator="\r\n", extrasaction="ignore")
        w.writeheader()
        w.writerows(rows.values())
    temp.replace(REVIEW)
    return len(new), None


# ---------- download and matching ----------
def fetch():
    if CACHE.exists():
        return json.loads(CACHE.read_text(encoding="utf-8"))
    out, after = [], None
    while True:     # search_after: from+size paging stops at 10 000
        body = {"query": {"match_phrase": {"varos_name": TOWN}}, "size": 1000, "sort": [{"mid": "asc"}]}
        if after:
            body["search_after"] = after
        req = urllib.request.Request(API, data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json", "User-Agent": "budapest-by-building/0.1"})
        with urllib.request.urlopen(req, timeout=60) as r:
            hits = json.load(r)["hits"]["hits"]
        if not hits:
            break
        for h in hits:
            s = h["_source"]
            one = lambda k: (s.get(k) or [""])[0]
            out.append({"mid": one("mid"), "ev": one("year"), "leiras": one("description"), "lat": one("gps_lat"), "lon": one("gps_lng"),
                        "cimkek": s.get("cimke_name") or [], "adomanyozo": one("adomanyozo_name"), "szerzo": one("szerzo_name")})
        after = hits[-1]["sort"]
        print(f"  {len(out)} kép adata letöltve...")
        time.sleep(2)
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    CACHE.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    return out


def candidates(photos):
    """group key "type:id" -> (building info, [(mode, photo)] best first)."""
    import commons_images as ci
    ci.CITY = True                                   # read the city files
    buildings = ci.read_buildings()
    ci.CITY = False                                  # no matching by location alone
    ci.ADDRESS_DISTANCE, ci.NAME_DISTANCE = 450.0, 250.0
    real_distance = ci.distance                      # a photo without coordinates: the district already narrows the street
    ci.distance = lambda a, b, c, d: 0.0 if a is None else real_distance(a, b, c, d)
    with open("data/varos/epuletek_vegleges.geojson", encoding="utf-8") as f:
        props = {"{}:{}".format(*building_key(ft["properties"])): ft["properties"] for ft in json.load(f)["features"]}
    in_district = {e["kulcs"] for e in buildings.values() if str(props.get(e["kulcs"], {}).get("kerulet")) == DISTRICT}
    buildings = {k: e for k, e in buildings.items() if e["kulcs"] in in_district}

    streets = {" ".join(ci.street_filter(s)) for e in buildings.values() for s, _n in e["cimek"]}
    for e in buildings.values():                     # a street name as a building name ("Március 15. tér") would match every photo of the street
        e["nevek"] = {n for n in e["nevek"] if n not in streets}

    files, by_title = [], {}
    for p in photos:
        text = str(p["leiras"] or "")
        if not text or SKIP_TAGS & set(p["cimkek"]) or SKIP_TEXT.search(text.lower()):
            continue
        title = f"x:{text.replace(':', ' ')} ~{p['mid']}.jpg"
        by_title[title] = p
        files.append({"title": title, "lat": float(p["lat"]) if p["lat"] else None, "lon": float(p["lon"]) if p["lon"] else None})
    found = {}
    while files:                                     # even() keeps the best 3 per building: repeat on the rest
        used = set()
        for group, lst in ci.even(files, buildings).items():
            for _point, mode, title, _key in lst:
                found.setdefault(group, []).append((mode, by_title[title]))
                used.add(title)
        if not used:
            break
        files = [f for f in files if f["title"] not in used]

    out = {}
    for e in buildings.values():
        group = e["kulcs"]
        if group not in found or group in out:
            continue
        p = props[group]
        words = [ci.street_filter(s)[0] for s, _n in e["cimek"]] + list(e["nevek"])

        def rank(item):
            """Best first: the description is about the named building; then photos tagged as architecture;
            then a description that starts with the building."""
            photo = item[1]
            t = ci.norm(photo["leiras"])
            text = re.split(r"A kép forrását|[Aa] felvétel|Levéltári jelzet", str(photo["leiras"]))[0]
            subject = any(n in part and len(part.split()) <= len(n.split()) + 3 and not RELATION.search(part)
                          for part in map(ci.norm, re.split(r"[,.;()]", text)) for n in e["nevek"])
            tagged = any(BUILDING_TAGS.search(x) for x in photo["cimkek"])
            return (not subject, not tagged, min([t.find(w) for w in words if w and w in t] or [999]), len(t))

        have = {int(m) for m in re.findall(r"fortepan_(\d+)", str(p.get("kepek_linkek") or ""))}
        have -= {int(r["mid"]) for r in read_review()}          # the approved ones are handled by the review file
        lst, series = [], {}
        for x in sorted((x for x in found[group] if x[1]["mid"] not in have), key=rank):
            same = (ci.norm(x[1]["leiras"]), x[1]["ev"])
            series[same] = series.get(same, 0) + 1
            if series[same] <= SERIES:
                lst.append(x)
        turn, order = {}, []                                    # variety: the decades take turns in the list
        for n, x in enumerate(lst):
            decade = (rank(x)[0], int(x[1]["ev"] or 0) // 10)
            turn[decade] = turn.get(decade, 0) + 1
            order.append(((decade[0], turn[decade], n), x))
        lst = [x for _key, x in sorted(order, key=lambda o: o[0])]
        out[group] = ({"nev": p.get("nev") or "", "cim": p.get("cim") or "", "kiemelt": bool(p.get("nev") or p.get("muemlek_torzsszam")),
                       "van": len(have)}, lst)
    return out


# ---------- the review sheet ----------
PAGE = """<!doctype html><html lang="hu"><meta charset="utf-8"><title>Fortepan válogatás</title>
<style>
body{font:13px sans-serif;margin:0 12px 70px}h2{font-size:15px;margin:22px 0 6px;border-top:2px solid #333;padding-top:8px}
.sor{display:grid;grid-template-columns:repeat(auto-fill,minmax(230px,1fr));gap:8px}
figure{margin:0;border:4px solid #ddd;padding:4px;cursor:pointer}figure.igen{border-color:#1a8f3c;background:#e3f5e8}
img{width:100%;height:170px;object-fit:contain;background:#eee}
#also{position:fixed;left:0;right:0;bottom:0;background:#222;color:#fff;padding:10px 14px}button{font-size:15px;padding:6px 22px}
</style>
<p><b>Kattints a jó képekre</b> (zöld keret), majd lent a <b>Mentés</b> gombra. A be nem jelölt képek „nem” jelölést kapnak.
Egy épülethez legfeljebb 4 kép kerül a térképre.</p>
__BODY__
<div id="also"><button id="ment">Mentés</button> <span id="allapot"></span></div>
<script>
const kartyak=[...document.querySelectorAll('figure')], allapot=document.getElementById('allapot');
const szamol=()=>{allapot.textContent=document.querySelectorAll('figure.igen').length+' kép kijelölve a(z) '+kartyak.length+' közül';};
kartyak.forEach(k=>k.addEventListener('click',e=>{if(e.target.tagName==='A')return;k.classList.toggle('igen');szamol();}));
document.getElementById('ment').addEventListener('click',async()=>{
  const tetelek=kartyak.map(k=>({mid:k.dataset.mid,osm_tipus:k.dataset.t,id:k.dataset.id,ev:k.dataset.ev,szerzo:k.dataset.sz,kell:k.classList.contains('igen')?'igen':'nem'}));
  try{
    const v=await (await fetch('/api/fortepan_dontes',{method:'POST',headers:{'Content-Type':'application/json','X-Szerkeszto':'1'},body:JSON.stringify({tetelek})})).json();
    allapot.textContent=v.ok?'Elmentve: '+v.db+' döntés (forras/fortepan_valogatas.csv).':'Hiba: '+v.hiba;
  }catch(e){allapot.textContent='Nem sikerült menteni. Ezt az oldalt a http://localhost:8000/fortepan_ellenorzes.html címen nyisd meg (py editor_server.py).';}
});
szamol();
</script></html>"""


def sheet(found, count):
    done = {(r["mid"], r["osm_tipus"], r["id"]) for r in read_review()}
    reviewed = {(t, i) for _m, t, i in done}            # a building already reviewed is not shown again
    todo = []
    for group, (info, lst) in found.items():
        kind, ident = group.split(":")
        if (kind, ident) in reviewed:
            continue
        open_ = [(m, p) for m, p in lst if (str(p["mid"]), kind, ident) not in done]
        if open_:
            todo.append((not info["kiemelt"], -len(open_), group, info, open_))
    todo.sort(key=lambda x: x[:3])
    e = lambda s: html.escape(str(s), quote=True)
    body = []
    for n, (_a, _b, group, info, open_) in enumerate(todo[:count], 1):
        kind, ident = group.split(":")
        body.append(f'<h2>{n}. {e(info["nev"] or info["cim"] or group)} — {e(info["cim"])}'
                    + (f' <small>(már van {info["van"]} Fortepan-kép)</small>' if info["van"] else "") + '</h2><div class="sor">')
        for _mode, p in open_[:CANDIDATES]:
            who = re.sub(r"[<>\"|;\x00-\x1f]", " ", str(p["szerzo"] or p["adomanyozo"])).strip()[:60]
            body.append(f'<figure data-mid="{int(p["mid"])}" data-t="{kind}" data-id="{ident}" data-ev="{e(p["ev"])}" data-sz="{e(who)}">'
                        f'<img src="{IMAGE.format(240, p["mid"])}" referrerpolicy="no-referrer"><figcaption>'
                        f'<a href="https://fortepan.hu/hu/photos/?id={int(p["mid"])}" target="_blank">#{int(p["mid"])}</a> · {e(p["ev"])}<br>'
                        f'{e(str(p["leiras"])[:220])}</figcaption></figure>')
        body.append("</div>")
    SHEET.write_text(PAGE.replace("__BODY__", "\n".join(body)), encoding="utf-8")
    return len(todo), min(count, len(todo))


def run():
    count = int(sys.argv[sys.argv.index("--db") + 1]) if "--db" in sys.argv else 20
    photos = fetch()
    found = candidates(photos)
    left, shown = sheet(found, count)
    print(f"V. kerület: {len(photos)} kép, {len(found)} épülethez van jelölt; még elbírálatlan: {left} épület, ebből az oldalon: {shown}.")
    print("Most: py editor_server.py, majd http://localhost:8000/fortepan_ellenorzes.html")


if __name__ == "__main__":
    run()
