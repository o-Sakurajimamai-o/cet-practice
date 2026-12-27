"""Build the device IPA and verify the same project in two iOS simulators."""
import json
from pathlib import Path
import plistlib
import subprocess
import sys
import time
import zipfile

root = Path(__file__).resolve().parents[1]
work = root / "build/ios"
work.mkdir(parents=True, exist_ok=True)
with zipfile.ZipFile(root / "dist/mobile/CET-Practice-iOS-Xcode.zip") as project:
    project.extractall(work)
source = work / "CETPractice"
bundle = "io.github.cetpractice.mobile"
version = sys.argv[1]
output = root / "release-assets"
output.mkdir(exist_ok=True)


def run(*args):
    subprocess.run(args, cwd=source, check=True)


def sim(*args):
    return subprocess.check_output(["xcrun", "simctl", *args], text=True).strip()


def build(platform, sdk):
    dest = work / sdk
    signing = (["CODE_SIGNING_ALLOWED=NO", "CODE_SIGNING_REQUIRED=NO"] if sdk == "iphoneos"
               else ["CODE_SIGNING_ALLOWED=YES", "CODE_SIGN_IDENTITY=-", "CODE_SIGNING_REQUIRED=YES"])
    run("xcodebuild", "-project", "CETPractice.xcodeproj", "-scheme", "CETPractice",
        "-configuration", "Release", "-destination", "generic/platform=" + platform,
        "-derivedDataPath", str(dest), *signing,
        "ARCHS=arm64", "ONLY_ACTIVE_ARCH=NO", "build")
    return dest / f"Build/Products/Release-{sdk}/CETPractice.app"


app = build("iOS", "iphoneos")
info = plistlib.loads((app / "Info.plist").read_bytes())
assert info["CFBundleIdentifier"] == bundle and info["CFBundleShortVersionString"] == version
assert sorted(info["UIDeviceFamily"]) == [1, 2] and info["DTPlatformName"] == "iphoneos"
assert not (app / "embedded.mobileprovision").exists()
architectures = subprocess.check_output(["xcrun", "lipo", "-archs", str(app / "CETPractice")], text=True)
assert architectures.split() == ["arm64"], architectures
ipa = output / f"CET-Practice-v{version}-iOS-unsigned.ipa"
with zipfile.ZipFile(ipa, "w", zipfile.ZIP_DEFLATED, compresslevel=7) as z:
    for file in sorted(app.rglob("*")):
        if file.is_file():
            z.write(file, "Payload/CETPractice.app/" + file.relative_to(app).as_posix())

sim_app = build("iOS Simulator", "iphonesimulator")
run("codesign", "--verify", "--strict", str(sim_app))
devices = json.loads(sim("list", "devices", "available", "--json"))["devices"]
for family in ("iPhone", "iPad"):
    # Prefer the runtime shipped with Xcode; avoid incompatible newer device profiles.
    runtime = subprocess.check_output(["xcrun", "--sdk", "iphonesimulator", "--show-sdk-version"], text=True).strip()
    preferred = ".iOS-" + runtime.replace(".", "-")
    ids = [d["udid"] for os_name, group in sorted(devices.items(), key=lambda row: preferred not in row[0]) if ".iOS-" in os_name
           for d in group if d["name"].startswith(family)]
    assert ids, (family, devices.keys())
    udid = ids[0]
    print("Testing", family, udid, flush=True)
    try:
        sim("bootstatus", udid, "-b")
        # SpringBoard and WebKit are still initializing after a fresh runtime boot.
        time.sleep(12)
        sim("install", udid, str(sim_app))
        print("Installed", family, flush=True)
        launch = ["xcrun", "simctl", "launch", "--terminate-running-process",
                  "--stderr=" + str(work / f"{family}.stderr"), udid, bundle, "--verify-cet"]
        result = subprocess.run(launch)
        if result.returncode == 3:
            # A cold-start watchdog can interrupt the very first launch on a new simulator.
            # Allow one local relaunch, never a rebuild or an Actions rerun.
            time.sleep(10)
            subprocess.run(launch, check=True)
        else:
            result.check_returncode()
        data = Path(sim("get_app_container", udid, bundle, "data")) / "Library/Application Support"
        marker = data / "smoke.txt"
        for _ in range(120):
            if marker.exists() and marker.read_text() == "ready":
                state = json.loads((data / "study.json").read_text())
                assert state["s:1"]["scope"]
                print(f"PASS {family} WKWebView, offline paper, persisted session")
                break
            time.sleep(1)
        else:
            raise RuntimeError(marker.read_text() if marker.exists() else "No launch marker")
    except Exception:
        stderr = work / f"{family}.stderr"
        if stderr.exists():
            print(stderr.read_text(errors="replace")[-2400:])
        subprocess.run(["xcrun", "simctl", "spawn", udid, "log", "show", "--last", "3m",
                        "--style", "compact", "--predicate",
                        'process == "CETPractice" AND (messageType == error OR messageType == fault)'])
        raise
    finally:
        subprocess.run(["xcrun", "simctl", "io", udid, "screenshot", str(work / f"{family}.png")])
        subprocess.run(["xcrun", "simctl", "shutdown", udid])
