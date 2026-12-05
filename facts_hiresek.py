"""People behind the plaques -> terkep3d/hiresek.json (the "Híres emberek" tab).

Run after `py facts_plaques.py json`:   py facts_hiresek.py
Every [name, hu.wikipedia article] pair of terkep3d/emlektablak.json ("tl") is checked on Wikidata: only humans (instance of Q5) are kept,
with birth/death year and the short Hungarian description. Answers are cached in data/emlektabla/hiresek_cache.json (delete it to re-check).
Output: {"<article title>": {"n": display name, "e": [birth, death|null], "l": description}}"""
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

CACHE = Path("data/emlektabla/hiresek_cache.json")
UA = {"User-Agent": "budapest-buildings-research/1.0"}


def api(host, **p):
    p["format"] = "json"
    url = f"https://{host}/w/api.php?" + urllib.parse.urlencode(p)
    for attempt in range(6):
        try:
            time.sleep(1.0)
            return json.load(urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=40))
        except urllib.error.HTTPError as e:
            if e.code != 429:
                raise
            time.sleep(15 * (attempt + 1))
    raise RuntimeError("Wikipedia/Wikidata rate limit")


def year(entity, prop):
    for c in entity.get("claims", {}).get(prop, []):
        v = c.get("mainsnak", {}).get("datavalue", {}).get("value", {})
        m = re.match(r"([+-])(\d+)-", v.get("time", "")) if isinstance(v, dict) else None
        if m:
            return int(m.group(2)) * (-1 if m.group(1) == "-" else 1)
    return None


def main():
    plaques = json.loads(Path("terkep3d/emlektablak.json").read_text(encoding="utf-8"))
    titles = sorted({pr[1] for v in plaques.values() for e in v for pr in e.get("tl", [])})
    cache = json.loads(CACHE.read_text(encoding="utf-8")) if CACHE.exists() else {}
    todo = [t for t in titles if t not in cache]
    print(f"{len(titles)} cikk, ebből {len(todo)} új")
    qid = {}
    for i in range(0, len(todo), 40):
        batch = todo[i:i + 40]
        q = api("hu.wikipedia.org", action="query", titles="|".join(batch), prop="pageprops", ppprop="wikibase_item", redirects=1)["query"]
        norm = {x["from"]: x["to"] for x in q.get("normalized", [])}
        red = {x["from"]: x["to"] for x in q.get("redirects", [])}
        pages = {p["title"]: p for p in q["pages"].values()}
        for t in batch:
            p = pages.get(red.get(norm.get(t, t), norm.get(t, t)))
            qid[t] = p.get("pageprops", {}).get("wikibase_item") if p and "missing" not in p else None
    ids = sorted({v for v in qid.values() if v})
    ent = {}
    for i in range(0, len(ids), 40):
        ent.update(api("www.wikidata.org", action="wbgetentities", ids="|".join(ids[i:i + 40]), props="claims|descriptions", languages="hu")["entities"])
    for t in todo:
        e = ent.get(qid.get(t) or "", {})
        p31 = {c["mainsnak"]["datavalue"]["value"]["id"] for c in e.get("claims", {}).get("P31", []) if "datavalue" in c["mainsnak"]}
        cache[t] = {"ember": "Q5" in p31, "e": [year(e, "P569"), year(e, "P570")], "l": e.get("descriptions", {}).get("hu", {}).get("value", "")}
    CACHE.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
    out = {}
    for t in titles:
        c = cache[t]
        if c["ember"]:
            out[t] = {"n": re.sub(r"\s*\([^)]*\)$", "", t), "e": c["e"], "l": re.sub(r"^\([^)]*\)\s*", "", c["l"])}
    Path("terkep3d/hiresek.json").write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"terkep3d/hiresek.json: {len(out)} ember ({len(titles) - len(out)} cikk nem személy)")


if __name__ == "__main__":
    main()
