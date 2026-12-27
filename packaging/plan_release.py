"""Select verified artifacts to reuse after a platform-only release fix."""
import json
import os
import re
import subprocess

desktop = [
    dict(platform=p, runner=r, arch=a, edition=e)
    for p, r, a in [
        ("Windows-x64", "windows-2025", "x64"),
        ("macOS-arm64", "macos-15", "arm64"),
        ("macOS-x86_64", "macos-15-intel", "x86_64"),
    ] for e in ("NoAudio", "WithAudio")
]
mobile = [
    dict(name="Android", runner="ubuntu-24.04", file="Android.apk"),
    dict(name="iOS", runner="macos-15", file="iOS-unsigned.ipa"),
]


def name(item):
    return ("Mobile-" + item["name"] if "name" in item
            else item["platform"] + "-" + item["edition"])


def compatible(job, changes):
    for path in changes:
        if path in (".github/workflows/release.yml", "packaging/plan_release.py", "tests/test_listening.py"):
            continue
        if path.startswith("mobile/ios") and job != "Mobile-iOS":
            continue
        if path.startswith("mobile/android/") and job != "Mobile-Android":
            continue
        if path.startswith("packaging/build_macos.py") and not job.startswith("macOS-"):
            continue
        return False
    return True


def plan(get, base, source_sha, previous):
    runs = previous.split()
    assert len(runs) <= 4
    reuse = {}
    names = {name(item) for item in desktop + mobile}
    for number in runs:
        assert re.fullmatch(r"[0-9]+", number)
        path = f"{base}/actions/runs/{number}"
        run = get(path)
        assert run["path"] == ".github/workflows/release.yml" and run["event"] == "workflow_dispatch"
        assert run["status"] == "completed" and run["head_repository"]["full_name"] == os.environ["GH_REPO"]
        old = run["head_sha"]
        subprocess.run(["git", "merge-base", "--is-ancestor", old, source_sha], check=True)
        changed = subprocess.check_output(["git", "diff", "--name-only", old, source_sha], text=True).splitlines()
        jobs = get(path + "/jobs?per_page=50")["jobs"]
        passed = {j["name"] for j in jobs if j["conclusion"] == "success"}
        artifacts = {a["name"] for a in get(path + "/artifacts?per_page=50")["artifacts"] if not a["expired"]}
        for job in names & passed & artifacts:
            if compatible(job, changed):
                reuse[job] = number
    if runs and not reuse:
        raise RuntimeError("No compatible artifacts. Refusing an unintended full rebuild.")
    result = {"reuse": reuse}
    for kind, matrix in [("desktop", desktop), ("mobile", mobile)]:
        result[kind] = [item for item in matrix if name(item) not in reuse]
    print("Release plan:", result)
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf8") as out:
        for key, rows in result.items():
            print(key + "=" + json.dumps(rows, separators=(",", ":")), file=out)
