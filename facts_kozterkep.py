"""Lists the plaques (emléktáblák) of one Budapest district from Köztérkép (kozterkep.hu), for facts_plaques.py to supplement the Wikipedia data.

Run (in the project folder):   py facts_kozterkep.py X          (the district's roman number)
                               py facts_kozterkep.py X --items  also downloads every item page (address, photographer, licence)

What it does:
  1. Downloads the search result pages  /kereses?kulcsszo=emléktábla&kerulet=<n>  (cached in data/emlektabla/kozterkep/, polite pace).
  2. Parses every hit: id, title, year, artist.            -> data/emlektabla/kozterkep/<X>_lista.json
  3. With --items: downloads the item pages, one per hit.   -> data/emlektabla/kozterkep/item/<id>.html
Nothing here touches the live data. Only facts (title, artist, address, link) are used; photos only where the licence allows it."""
import html
import json
import re
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

OUT = Path("data/emlektabla/kozterkep")
BASE = "https://www.kozterkep.hu"
UA = {"User-Agent": "budapest-by-building-research/1.0 (small, polite, cached lookups)"}
PAUSE = 2.5
KEYWORD = "tábla"          # also finds "emléktábla", "domborműves tábla", "kétnyelvű emléktábla" (the keyword "emléktábla" alone misses the others)
ROMAN = {"I": 1, "II": 2, "III": 3, "IV": 4, "V": 5, "VI": 6, "VII": 7, "VIII": 8, "IX": 9, "X": 10, "XI": 11, "XII": 12, "XIII": 13, "XIV": 14,
         "XV": 15, "XVI": 16, "XVII": 17, "XVIII": 18, "XIX": 19, "XX": 20, "XXI": 21, "XXII": 22, "XXIII": 23}
HIT = re.compile(r'<a href="/(\d+)/([^"]+)"[^>]*><span class="link-text "><img [^>]*></span></a><div class="text-center"><div class="font-weight-bold">'
                 r'<a href="/\d+/[^"]+"[^>]*><span class="link-text ">([^<]*)</span></a></div>(.*?)<div class="row small', re.S)


def get(url):
    url = urllib.parse.quote(url, safe=":/?&=%")                    # accented characters in a keyword
    time.sleep(PAUSE)
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60) as r:
        return r.read().decode("utf-8")


def strip(s):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s))).strip()


def parse_list(text):
    hits = []
    for m in HIT.finditer(text):
        hits.append({"id": m.group(1), "url": f"{BASE}/{m.group(1)}/{m.group(2)}", "cim": html.unescape(m.group(3)).strip(), "info": strip(m.group(4))})
    return hits


def main():
    roman = (sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("--") else "X").upper()
    n = ROMAN[roman]
    OUT.mkdir(parents=True, exist_ok=True)
    all_hits, seen, page = [], set(), 1
    while page <= 30:
        cache = OUT / f"{roman}_oldal{page}.html"
        if cache.exists():
            text = cache.read_text(encoding="utf-8")
        else:
            text = get(f"{BASE}/kereses?r=1&kulcsszo={KEYWORD}&kerulet={n}&kereses=Mehet&oldal={page}")
            cache.write_text(text, encoding="utf-8")
        hits = [h for h in parse_list(text) if h["id"] not in seen]
        if not hits:
            break
        for h in hits:
            seen.add(h["id"])
        all_hits += hits
        print(f"  {page}. oldal: {len(hits)} találat")
        page += 1
    (OUT / f"{roman}_lista.json").write_text(json.dumps(all_hits, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{roman}. kerület: {len(all_hits)} találat -> {OUT / (roman + '_lista.json')}")
    if "--items" in sys.argv:
        (OUT / "item").mkdir(exist_ok=True)
        for h in all_hits:
            f = OUT / "item" / f"{h['id']}.html"
            if not f.exists():
                f.write_text(get(h["url"]), encoding="utf-8")
                print("  letöltve:", h["id"], h["cim"])


if __name__ == "__main__":
    main()
