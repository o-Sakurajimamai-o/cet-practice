"""Reject incomplete mobile packages and unexpected private files before publication."""
from pathlib import Path
import hashlib
import json
import sys
import zipfile

folder = Path(sys.argv[1])
version = sys.argv[2]
for target, prefix in [("Android.apk", "assets/site/"), ("iOS-unsigned.ipa", "Payload/CETPractice.app/site/")]:
    path = folder / f"CET-Practice-v{version}-{target}"
    if not path.exists() and len(sys.argv) > 3 and sys.argv[3] != target:
        continue
    with zipfile.ZipFile(path) as z:
        names = set(z.namelist())
        assert len(names) == len(z.namelist()) and z.testzip() is None
        assert not any(n.lower().endswith((".p12", ".key", ".keystore", ".db", ".m4a", ".mobileprovision", "study.json", "settings.json")) for n in names)
        if target.endswith("apk"):
            assert {"AndroidManifest.xml", "classes.dex"} <= names
        else:
            assert all(n.startswith("Payload/CETPractice.app/") for n in names)
            assert z.getinfo("Payload/CETPractice.app/CETPractice").external_attr >> 16 & 0o111
        index = json.loads(z.read(prefix + "bank/index.json"))
        assert index["count"] == 8341 and index["version"] == version and len(index["audio"]) == 76
        assert {k:len(b["papers"]) for k,b in index["exams"].items()} == {"cet4":46,"cet6":76,"kaoyan":46}
        assert sum(len(json.loads(z.read(prefix+"bank/"+p["paper_key"]+".json"))["questions"])
                   for b in index["exams"].values() for p in b["papers"]) == 8341
        assert len(json.loads(z.read(prefix+"bank/dictionary.json"))) > 24000
        assert prefix + "index.html" in names and prefix + "bank/audio.json" in names
        site = Path("build/mobile-site")
        if site.is_dir():
            for f in site.rglob("*"):
                if f.is_file():
                    assert z.read(prefix + f.relative_to(site).as_posix()) == f.read_bytes(), f
    print("PASS", path.name, hashlib.sha256(path.read_bytes()).hexdigest())
