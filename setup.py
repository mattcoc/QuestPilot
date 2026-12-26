import sys
import platform
import subprocess
import os
import shutil
import glob
import hashlib
import importlib
import urllib.request

# --- LOOP-PROOF BOOTSTRAP ---

def bootstrap():
    if os.environ.get("PYLAAI_BOOTSTRAP") == "1":
        return
    try:
        import jaraco.functools
        import wheel
    except ImportError:
        print("\nDetected missing core tools. Stabilizing environment...")
        os.environ["PYLAAI_BOOTSTRAP"] = "1"
        subprocess.check_call([sys.executable, "-m", "pip", "install", "--upgrade", "pip", "setuptools", "wheel"])
        print("Environment stabilized. Restarting setup...\n")
        subprocess.run([sys.executable] + sys.argv)
        sys.exit(0)

if any(cmd in sys.argv for cmd in ["install", "develop"]):
    bootstrap()

from setuptools import setup, find_packages

def get_requirement_name(req):
    req = req.strip()

    if " @ " in req:
        name = req.split(" @ ", 1)[0].strip()
    else:
        name = req
        for sep in ["~=", ">=", "<=", "==", "!=", ">", "<"]:
            name = name.split(sep, 1)[0]

    name = name.split("[", 1)[0].strip()
    return name.replace("-", "_").lower()

def check_base_requirements(req_list):
    print("\nVerifying base requirements...")
    for req in req_list:
        pkg_name = get_requirement_name(req)
        mapping = {
            "opencv_python": "cv2",
            "discord.py": "discord",
            "pillow": "PIL",
            "pywin32": "win32api",
            "onnxruntime_directml": "onnxruntime",
            "pycryptodome": "Crypto",
            "flask": "flask",
            "pyyaml": "yaml",
        }
        import_name = mapping.get(pkg_name, pkg_name)

        try:
            importlib.import_module(import_name)
            print(f"  [OK] {req}")
        except ImportError:
            print(f"  [INSTALLING] {req}")
            subprocess.check_call([sys.executable, "-m", "pip", "install", req])

def get_gpu_info():
    try:
        output = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=compute_cap", "--format=csv,noheader,nounits"],
            encoding='utf-8'
        )
        cc = float(output.strip().split('\n')[0])
        return "nvidia", cc
    except:
        return "other", 0.0

# The ball detector is published by its author in another repository, so it is downloaded from there.
BALL_MODEL = "models/gamemodeElements.onnx"
BALL_MODEL_URL = ("https://raw.githubusercontent.com/AngelFireLA/BrawlStarsBotMaking/4adcb5f0e043e8376d55e993c620e12820565229/"
                  "models/gamemode%20elements%20detection/.onnx/PylaGamemodeElementsDetectorV1.onnx")
BALL_MODEL_SHA256 = "d527c6ffe751f1d709df1b0afa74155519c1aa0612abf4926fe400327b76ce47"

def download_ball_model():
    if os.path.exists(BALL_MODEL):
        return
    print("\nDownloading the ball detection model...")
    try:
        with urllib.request.urlopen(BALL_MODEL_URL, timeout=60) as response:
            data = response.read()
        if hashlib.sha256(data).hexdigest() != BALL_MODEL_SHA256:
            raise ValueError("the file is not the expected one")
        with open(BALL_MODEL, "wb") as file:
            file.write(data)
    except (OSError, ValueError) as e:
        print(f"Ball model not downloaded ({e}). QuestPilot works without it, but does not play the ball in Brawl Ball.")

def cuda_works():
    """Whether a model really runs on CUDA: onnxruntime-gpu installs fine even without the CUDA libraries it needs."""
    check = ("import onnxruntime as o; s = o.InferenceSession('models/tileDetector.onnx', providers=['CUDAExecutionProvider']); "
             "raise SystemExit(s.get_providers()[0] != 'CUDAExecutionProvider')")
    return subprocess.run([sys.executable, "-c", check], capture_output=True).returncode == 0

def use_directml():
    subprocess.call([sys.executable, "-m", "pip", "uninstall", "-y", "onnxruntime-gpu", "onnxruntime-directml"])
    subprocess.check_call([sys.executable, "-m", "pip", "install", "onnxruntime-directml~=1.24"])

# --- MAIN SETUP ---
install_requires = [
    "aiohttp~=3.13",
    "opencv-python~=4.11",
    "numpy~=2.3",
    "onnxruntime-directml~=1.24",
    "requests~=2.32",
    "toml~=0.10",
    "pillow>=11.2.1",
    "discord.py~=2.7",
    "packaging>=25.0",
    "pywin32>=311",
    "adbutils~=2.12",
    "av~=12.3",
    "Flask~=3.1",
    "pycryptodome~=3.21",
    "pywebview~=6.2.1",
    "pyclipper>=1.3",
    "shapely>=2.0",
    "six>=1.16",
    "pyyaml>=6.0",
    "tqdm>=4.66"
]

setup(
    name="QuestPilot",
    version="1.0.0",
    packages=find_packages(exclude=["api", "cfg", "images", "models"]),
    install_requires=install_requires,
)

if any(cmd in sys.argv for cmd in ["install", "develop"]):
    try:
        check_base_requirements(install_requires)
        subprocess.check_call([sys.executable, "-m", "pip", "install", "--no-deps", "rapidocr-onnxruntime==1.4.4"])

        download_ball_model()

        # --- ONNX ACCELERATOR SETUP ---
        gpu_type, cc = get_gpu_info()
        installed_onnx = "ONNX Runtime (DirectML)"

        if gpu_type == "nvidia":
            try:
                subprocess.check_call([sys.executable, "-m", "pip", "install", "onnxruntime-gpu"])
                if not cuda_works():
                    raise RuntimeError("CUDA is not usable")
                installed_onnx = "ONNX Runtime (GPU)"
            except Exception:
                use_directml()
        else:
            subprocess.check_call([sys.executable, "-m", "pip", "install", "onnxruntime-directml"])
            installed_onnx = "ONNX Runtime (DirectML)"

        # Conflict Resolution
        subprocess.check_call([sys.executable, "-m", "pip", "install", "adbutils==2.12.0", "av==12.3.0"])

        os.system('cls' if os.name == 'nt' else 'clear')
        print("\n" + "="*50 + "\n              SETUP COMPLETED!                \n" + "="*50)
        print(
            f"  - ONNX Engine:      {installed_onnx}\n"
            + "="*50 + "\n"
        )

    except Exception as e:
        print(f"\n[ERROR] {e}")
        sys.exit(1)
