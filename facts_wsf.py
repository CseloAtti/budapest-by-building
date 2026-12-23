"""
facts_wsf.py - WSF Tracker (satellite, ~10 m, half-yearly since July 2016) -> data/varos/wsf.csv

What does it give? For every building: what share of its footprint was first classified as built-up AFTER July 2016,
and the median first-detection index of the built-up pixels (1 = already built-up in 2016-07, n = 2016-07 + (n-1)*6 months).
year_estimate.py uses a strong signal as extra evidence for the "2011-" era of GREY buildings.

Limits (measured on buildings of known year, 2026-12): it notices only about 15-20% of the houses built since 2017
(a new house on an already built-up plot is invisible), and wrongly flags about 0.3-0.7% of older houses.
So a missing signal says nothing, and it never writes the 'ev' field.

Run (needs Python 3.14+, standard library only; run assemble.py varos before it):   py facts_wsf.py
The first run downloads the Budapest window (about 2 MB) into data/wsf; delete those files to download it again.
Outputs:  data/varos/wsf.csv
          data/wsf/wsf_ellentmondasok.csv  - buildings of known year (<= 2010) that the satellite shows as new: worth checking
Licence: CC BY 4.0, World Settlement Footprint Tracker (MindEarth / DLR), doi:10.5281/zenodo.20424537
"""
import csv
import json
import struct
import sys
import urllib.request
import zlib
from pathlib import Path

DATA = Path("data")
FOLDER = DATA / "wsf"
CITY = DATA / "varos"
IMAGE = FOLDER / "wsf_tracker_budapest.bin.zlib"
META = FOLDER / "wsf_tracker_budapest.json"

# The source keeps only the latest release: if this address stops working, look up the new name at https://source.coop/mindearth/wsf
URL = "https://data.source.coop/mindearth/wsf/World_WSF_2607.zarr/0/wsf_tracker"
X0, Y0, PX = -180.00001488697754, 78.0100585990529, 8.983152841195215e-05
SHARD, CHUNK = 16384, 512
N = SHARD // CHUNK
WINDOW = (18.90, 47.33, 19.36, 47.64)    # west, south, east, north: the whole of Budapest


def get(url, byte_range):
    req = urllib.request.Request(url, headers={"Range": "bytes=" + byte_range, "User-Agent": "wsf-client"})
    with urllib.request.urlopen(req, timeout=120) as r:
        if r.status != 206:
            raise RuntimeError("the server did not honour the range request: %s" % r.status)
        return r.read()


def blosc_unpack(buf):
    """The only Blosc variant used by the store: zstd inside, 1-byte items."""
    from compression import zstd      # Python 3.14+
    flags, type_size = buf[2], buf[3]
    n_bytes, block_size, _ = struct.unpack("<III", buf[4:16])
    if flags & 0x2:                    # stored without compression
        return buf[16:16 + n_bytes]
    if flags >> 5 != 4 or type_size != 1 or flags & 0x4:
        raise RuntimeError("unexpected Blosc format %#x" % flags)
    out = bytearray()
    for b in range((n_bytes + block_size - 1) // block_size):
        pos = struct.unpack_from("<i", buf, 16 + 4 * b)[0]
        size = min(block_size, n_bytes - len(out))
        packed = struct.unpack_from("<i", buf, pos)[0]
        data = buf[pos + 4:pos + 4 + packed]
        out += data if packed == size else zstd.decompress(data)
    if len(out) != n_bytes:
        raise RuntimeError("damaged Blosc block")
    return bytes(out)


def download():
    west, south, east, north = WINDOW
    c0, c1 = int((west - X0) / PX), int((east - X0) / PX) + 1
    r0, r1 = int((Y0 - north) / PX), int((Y0 - south) / PX) + 1
    w, h = c1 - c0, r1 - r0
    image = bytearray(w * h)
    indexes = {}
    for cy in range(r0 // CHUNK, (r1 - 1) // CHUNK + 1):
        for cx in range(c0 // CHUNK, (c1 - 1) // CHUNK + 1):
            shard = (cy // N, cx // N)
            url = "%s/c/%d/%d" % (URL, *shard)
            if shard not in indexes:       # the shard index is at the end of the file: (offset, length) per chunk + crc
                raw = get(url, "-%d" % (N * N * 16 + 4))
                indexes[shard] = struct.unpack("<%dQ" % (N * N * 2), raw[:-4])
            i = ((cy % N) * N + cx % N) * 2
            offset, length = indexes[shard][i], indexes[shard][i + 1]
            if offset == 2 ** 64 - 1:      # empty chunk
                continue
            data = blosc_unpack(get(url, "%d-%d" % (offset, offset + length - 1)))
            top, left = cy * CHUNK, cx * CHUNK
            a, b = max(c0, left), min(c1, left + CHUNK)
            for y in range(max(r0, top), min(r1, top + CHUNK)):
                s = (y - top) * CHUNK + a - left
                d = (y - r0) * w + a - c0
                image[d:d + b - a] = data[s:s + b - a]
    FOLDER.mkdir(parents=True, exist_ok=True)
    IMAGE.write_bytes(zlib.compress(bytes(image), 9))
    META.write_text(json.dumps({"source": URL, "license": "CC BY 4.0, WSF Tracker (MindEarth / DLR)", "width": w, "height": h,
                                "west": X0 + c0 * PX, "north": Y0 - r0 * PX, "pixel_deg": PX}, indent=1), encoding="utf-8")


def inside(x, y, ring):
    result = False
    for (x0, y0), (x1, y1) in zip(ring, ring[1:]):
        if (y0 > y) != (y1 > y) and x < (x1 - x0) * (y - y0) / (y1 - y0) + x0:
            result = not result
    return result


def sample_points(ring, step):
    """Grid points (one pixel apart) inside the outline; the average vertex if the building is smaller than that."""
    xs, ys = [p[0] for p in ring], [p[1] for p in ring]
    out = []
    y = min(ys) + step / 2
    while y < max(ys):
        x = min(xs) + step / 2
        while x < max(xs):
            if inside(x, y, ring):
                out.append((x, y))
            x += step
        y += step
    return out or [(sum(xs) / len(xs), sum(ys) / len(ys))]


def main():
    if not IMAGE.exists() or not META.exists():
        if sys.version_info < (3, 14):
            sys.exit("A letöltéshez Python 3.14 vagy újabb kell.")
        print("Letöltés:", URL)
        download()
    meta = json.loads(META.read_text(encoding="utf-8"))
    image = zlib.decompress(IMAGE.read_bytes())
    w, h, west, north, px = (meta[k] for k in ("width", "height", "west", "north", "pixel_deg"))
    buildings = json.load(open(CITY / "epuletek_vegleges.geojson", encoding="utf-8"))["features"]
    rows, conflicts = [], []
    for f in buildings:
        p, g = f["properties"], f["geometry"]
        if p.get("resz") or g["type"] not in ("Polygon", "MultiPolygon"):
            continue
        ring = g["coordinates"][0] if g["type"] == "Polygon" else g["coordinates"][0][0]
        values = []
        for x, y in sample_points(ring, px):
            c, r = int((x - west) / px), int((north - y) / px)
            if 0 <= c < w and 0 <= r < h:
                values.append(image[r * w + c])
        if not values:
            continue
        built = sorted(v for v in values if v)
        new_share = sum(v >= 2 for v in values) / len(values)
        first = built[len(built) // 2] if built else 0
        kind = p.get("osm_tipus") or "way"
        rows.append((kind, p["id"], "%.2f" % new_share, first))
        try:
            year = int(p.get("ev"))
        except (TypeError, ValueError):
            continue
        if year <= 2010 and new_share >= 0.8 and first >= 3:
            x, y = ring[0]
            conflicts.append((kind, p["id"], p.get("nev") or "", year, p.get("ev_forras") or "", first,
                              "https://www.google.com/maps/place/%.6f,%.6f/@%.6f,%.6f,120m/data=!3m1!1e3" % (y, x, y, x)))
    if not rows:
        sys.exit("Egyetlen épület sem esik a letöltött képbe: nem írom meg a wsf.csv-t.")
    CITY.mkdir(parents=True, exist_ok=True)
    for path_, head, data in ((CITY / "wsf.csv", ["osm_tipus", "id", "uj_arany", "elso_idx"], rows),
                              (FOLDER / "wsf_ellentmondasok.csv", ["osm_tipus", "id", "nev", "ev", "ev_forras", "elso_idx", "terkep_link"], conflicts)):
        with open(path_, "w", encoding="utf-8-sig", newline="") as f:
            out = csv.writer(f, delimiter=";")
            out.writerow(head)
            out.writerows(data)
    print(f"-> {CITY / 'wsf.csv'}: {len(rows)} épület; ellentmondás ismert évű házaknál: {len(conflicts)}")


if __name__ == "__main__":
    main()
