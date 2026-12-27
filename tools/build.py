"""Builds the Windows program: dist/QuestPilot-<version>-windows.zip.

Run it with Python 3.11 from an environment with requirements.txt, PyInstaller and
"pip install --no-deps rapidocr-onnxruntime==1.4.4". Only files committed to git enter the package.
"""
import hashlib
import json
import shutil
import subprocess
import sys
import zipfile
from importlib import metadata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from questpilot import __version__

FOLDERS = ("cfg", "images", "models", "playstyles", "docs/playstyle_reference.py", "README.md", "LICENSE")
BUILD, DIST = ROOT / "build", ROOT / "dist"


def git(*args):
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, check=True, text=True, encoding="utf-8").stdout


def freeze():
    web, scrcpy = "questpilot/webui", "questpilot/device/scrcpy"
    data = [(f"{web}/static", f"{web}/static"), (f"{web}/templates", f"{web}/templates"), (f"{scrcpy}/*.jar", scrcpy), (f"{scrcpy}/*.apk", scrcpy)]
    subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--log-level", "WARN", "--windowed", "--name", "QuestPilot",
                    "--icon", str(ROOT / "images/questpilot.ico"), "--paths", str(ROOT), "--workpath", str(BUILD), "--specpath", str(BUILD), "--distpath", str(DIST),
                    *(f"--add-data={ROOT / source}:{target}" for source, target in data),
                    "--collect-data", "rapidocr_onnxruntime", "--collect-data", "adbutils", "--collect-binaries", "adbutils",
                    "--collect-submodules", "questpilot", "--exclude-module", "tkinter", str(ROOT / "main.py")], check=True)


def add_licenses(folder):
    for package in metadata.distributions():
        for file in package.files or ():
            if ".dist-info" in str(file) and any(word in file.name.upper() for word in ("LICENSE", "LICENCE", "COPYING", "NOTICE")):
                target = folder / package.metadata["Name"] / file.name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(package.locate_file(file), target)
    shutil.copyfile(Path(sys.base_prefix) / "LICENSE.txt", folder / "Python-LICENSE.txt")


def main():
    if git("status", "--porcelain"):
        sys.exit("Commit the changes first.")
    shutil.rmtree(DIST, ignore_errors=True)
    freeze()
    program = DIST / "QuestPilot"
    for name in git("ls-files", "-z", *FOLDERS).split("\0")[:-1]:
        (program / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, program / name)
    add_licenses(program / "_internal" / "licenses")
    files = {file.relative_to(program).as_posix(): hashlib.sha256(file.read_bytes()).hexdigest() for file in sorted(program.rglob("*")) if file.is_file()}
    (program / "_internal" / "files.json").write_text(json.dumps(files, indent=0), encoding="utf-8")
    package = DIST / f"QuestPilot-{__version__}-windows.zip"
    with zipfile.ZipFile(package, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for name in [*files, "_internal/files.json"]:
            archive.write(program / name, f"QuestPilot/{name}")
    print(package, f"{package.stat().st_size / 1e6:.0f} MB, {len(files)} files")


if __name__ == "__main__":
    main()
