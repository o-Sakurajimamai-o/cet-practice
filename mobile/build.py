"""Build from the local clean seed. Nothing in this script pushes or uploads."""
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"
TOOLS = BUILD / "mobile-tools"
OUT = ROOT / "dist/mobile"
SITE = BUILD / "mobile-site"
ANDROID = ROOT / "mobile/android"


def run(*args, cwd=ROOT):
    subprocess.run([str(v) for v in args], cwd=cwd, check=True)


def prepare():
    run(sys.executable, "-B", ROOT / "mobile/export_bank.py")
    ext = ".cmd" if os.name == "nt" else ""
    front = ROOT / "frontend"
    run(front / ("node_modules/.bin/tsc"+ext), "-b", cwd=front)
    run(front / ("node_modules/.bin/vite"+ext), "build", "--mode", "mobile", "--outDir", SITE,
        "--emptyOutDir", cwd=front)
    page = SITE / "index.html"
    text = page.read_text(encoding="utf8").replace('type="module" crossorigin', 'defer').replace('rel="stylesheet" crossorigin', 'rel="stylesheet"')
    page.write_text(text, encoding="utf8")
    shutil.copytree(BUILD / "mobile-bank", SITE / "bank")
    for filename in ("THIRD_PARTY_NOTICES.md", "LICENSE-NOTICE.md"):
        shutil.copyfile(ROOT / filename, SITE / filename)
    shutil.copytree(ROOT/"third_party_licenses", SITE/"third_party_licenses")


def android():
    jdk = Path(os.environ["JAVA_HOME"]) if "JAVA_HOME" in os.environ else next((TOOLS/"jdk").glob("jdk-*"))
    os.environ["JAVA_HOME"] = str(jdk)
    if "ANDROID_HOME" in os.environ:
        base = Path(os.environ["ANDROID_HOME"])
        tools = base/"build-tools"/"36.0.0"
        jar = base/"platforms"/"android-36"/"android.jar"
    else:
        tools = TOOLS/"bt/android-16"
        jar = TOOLS/"platform/android-36/android.jar"
    bat = ".bat" if os.name == "nt" else ""
    exe = ".exe" if os.name == "nt" else ""
    unsigned = "unsigned" in sys.argv
    # Local testing only. Reuse this machine's key to preserve installed data on upgrade.
    key = Path.home()/".android"/"cet-practice-local.p12"
    key.parent.mkdir(parents=True, exist_ok=True)
    if not unsigned and not key.exists():
        run(jdk/"bin/keytool", "-genkeypair", "-storetype", "PKCS12", "-keystore", key, "-alias", "cetlocal",
            "-storepass", "android", "-keyalg", "RSA", "-keysize", "2048", "-validity", "10000",
            "-dname", "CN=CET Practice Local Testing")
    with tempfile.TemporaryDirectory(dir=BUILD) as temp:
        work = Path(temp)
        (work/"res/drawable-nodpi").mkdir(parents=True)
        shutil.copyfile(ROOT/"desktop/assets/icon.png",work/"res/drawable-nodpi/icon.png")
        (work/"classes").mkdir()
        run(tools/("aapt2"+exe), "compile", "--dir", work/"res","-o",work/"res.zip")
        run(tools/("aapt2"+exe),"link","-I",jar,"--manifest",ANDROID/"AndroidManifest.xml",
            "-o",work/"app.apk",work/"res.zip")
        run(jdk/"bin/javac","--release","11","-encoding","UTF-8","-cp",jar,
            "-d",work/"classes",*sorted(ANDROID.glob("*.java")))
        run(tools/("d8"+bat), "--min-api", "26","--lib",jar,"--output",work,
            *sorted((work/"classes").rglob("*.class")))
        with zipfile.ZipFile(work/"app.apk","a",zipfile.ZIP_DEFLATED,compresslevel=7) as apk:
            apk.write(work/"classes.dex","classes.dex")
            for f in sorted(SITE.rglob("*")):
                if f.is_file():
                    apk.write(f,"assets/site/"+f.relative_to(SITE).as_posix())
        run(tools/("zipalign"+exe),"-f","4",work/"app.apk",work/"aligned.apk")
        if unsigned:
            shutil.copyfile(work/"aligned.apk", OUT/"android-unsigned.apk")
            return
        apk = OUT/"CET-Practice-Android-local.apk"
        run(tools/("apksigner"+bat),"sign","--ks",key,"--ks-pass","pass:android","--ks-key-alias","cetlocal",
            "--v4-signing-enabled","false","--out",apk,work/"aligned.apk")
        run(tools/("apksigner"+bat),"verify","--verbose",apk)
        print(apk, apk.stat().st_size)


def ios():
    # The exported Xcode project is self-contained. Signing stays with its owner.
    source = ROOT / "mobile/ios"
    dest = OUT / "CET-Practice-iOS-Xcode.zip"
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED, compresslevel=7) as archive:
        for name in ("App.swift", "Info.plist", "CETPractice.xcodeproj/project.pbxproj",
                     "CETPractice.xcodeproj/xcshareddata/xcschemes/CETPractice.xcscheme"):
            archive.write(source / name, "CETPractice/" + name)
        for file in sorted((source / "Assets.xcassets").rglob("*")):
            if file.is_file():
                archive.write(file, "CETPractice/" + file.relative_to(source).as_posix())
        for file in sorted(SITE.rglob("*")):
            if file.is_file():
                archive.write(file, "CETPractice/site/" + file.relative_to(SITE).as_posix())
        archive.write(ROOT / "mobile/README.md", "CETPractice/README.md")
    print(dest, dest.stat().st_size)


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True,parents=True)
    prepare()
    if "android" in sys.argv:
        android()
    if "ios" in sys.argv:
        ios()
