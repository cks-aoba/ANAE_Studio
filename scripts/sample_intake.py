"""Build a local-only catalog from reviewed Commons records. Network is opt-in."""
import csv
import hashlib
import io
import json
from pathlib import Path
import re
import time
from urllib.request import HTTPRedirectHandler, Request, build_opener

LICENSES = {"CC0 1.0", "Public domain (PD-self)",
            "Public domain (PDSounds dedication; PD-author)"}
LIMIT = 10 * 1024**2


def eligible(row):
    if row.get("license") not in LICENSES:
        return "license"
    if not all(row.get(k, "").startswith("允许（") for k in
               ("use_project_embed", "use_distribution", "use_commercial_product")):
        return "usage"
    if not all(row.get(k, "").startswith("https://") for k in
               ("origin_page_url", "license_evidence_url", "license_url")):
        return "missing evidence"
    if not re.fullmatch(r"https://upload\.wikimedia\.org/wikipedia/commons/[a-f0-9]/[a-f0-9]{2}/[^/?#]+\.(ogg|flac|wav)", row.get("download_url", ""), re.I):
        return "unsupported origin"
    if not row.get("bytes", "").isdigit() or not 0 < int(row["bytes"]) <= LIMIT:
        return "size"
    return None


class DirectOnly(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def digests(folder):
    result = {}
    for path in sorted(folder.glob("*.json")):
        obj = json.loads(path.read_text("utf-8-sig"))
        if not isinstance(obj, dict):
            continue
        pages = obj.get("query", {}).get("pages", [])
        for page in pages.values() if isinstance(pages, dict) else pages:
            for info in page.get("imageinfo", []):
                if info.get("sha1"):
                    result[info["url"].split("?")[0]] = info["sha1"]
    return result


def collect(table, root, cache, fetch=False):
    cache.mkdir(parents=True, exist_ok=True)
    refs = digests(root/"recordings/evidence/api")
    seen, report, files = set(), [], []
    opener = build_opener(DirectOnly)
    budget = 32*1024**2
    with table.open(encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            key, url = row["candidate_id"], row["download_url"]
            entry = {"id": key, "reason": eligible(row)}
            report.append(entry)
            if entry["reason"]:
                continue
            try:
                sha = row["sha256"]
                known = re.fullmatch("[a-f0-9]{64}", sha)
                if not known and url not in refs:
                    raise ValueError("missing digest")
                path = cache/hashlib.sha256(url.encode()).hexdigest()
                if known:
                    local = (root/row["local_file"]).resolve()
                    if local.parent != (root/"samples").resolve():
                        raise ValueError("invalid path")
                    if local.is_file():
                        path = local
                size = int(row["bytes"])
                if path.is_symlink():
                    raise ValueError("symlink")
                cached = path.is_file()
                if cached:
                    if path.stat().st_size != size:
                        raise ValueError("size mismatch")
                    data = path.read_bytes()
                elif fetch and budget >= size:
                    budget -= size
                    time.sleep(.6)
                    req = Request(url, headers={"User-Agent":"ANAE-Studio/0.1 (https://github.com/cks-aoba/ANAE_Studio; audio research)"})
                    with opener.open(req,timeout=12) as response:
                        data = response.read(size+1)
                else:
                    raise ValueError("offline or budget")
                digest = hashlib.sha256(data).hexdigest()
                if len(data) != size or (digest != sha if known else hashlib.sha1(data).hexdigest() != refs[url]):
                    raise ValueError("digest mismatch")
                if digest in seen:
                    raise ValueError("duplicate")
                if not cached:
                    with path.open("xb") as output:
                        output.write(data)
                seen.add(digest)
                row["sha256"] = digest
                entry.update(sha256=digest, cached=cached)
                files.append((row,path,entry))
            except (ValueError,OSError) as exc:
                entry["reason"] = str(exc)
    return files, report


if __name__ == "__main__":
    import sys
    from collections import Counter
    base = Path("work/m3-05s")
    files, report = collect(Path("docs/research/m3-05s/recordings.csv"),base/"research",
                            base/"sample-cache","--fetch" in sys.argv)
    (base/"sample-cache/intake.json").write_text(json.dumps(report,indent=2),encoding="utf8")
    print(len(files),Counter(e["reason"] for e in report))
