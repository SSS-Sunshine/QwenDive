#!/usr/bin/env python3
"""Build a self-contained, zero-install portable Windows Beta Client ZIP for QwenDive.

Testers receive a single portable ZIP (no Python, pip, Conda, or FFmpeg install needed):
  - Shared Beta Package (default): pre-configured with your hosted server URL (`wss://...`),
    prompts each tester once to paste their personal invite code, live-verifies it, and starts!
  - Personalized VIP Package (`--invite-code qd-beta-...`): bakes a specific tester's code
    into `.env` so they unzip and double-click `启动QwenDive体验版.bat` with zero typing.

Examples:
    # 1) Build one shared ZIP for a wave of testers (each pastes their own invite code):
    python scripts/build_beta_client.py --server wss://YOUR_HOST:8151/ws/skydive-native

    # 2) Build a personalized zero-input ZIP for one tester:
    python scripts/build_beta_client.py --server wss://YOUR_HOST:8151/ws/skydive-native \\
        --invite-code qd-beta-alice-xxxx --label alice
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PY_VER = "3.11.9"
EMBED_URLS = (
    "https://www.python.org/ftp/python/{ver}/python-{ver}-embed-amd64.zip",
    "https://mirrors.huaweicloud.com/python/{ver}/python-{ver}-embed-amd64.zip",
    "https://npmmirror.com/mirrors/python/{ver}/python-{ver}-embed-amd64.zip",
)

# Lean Windows client packages (NO server/torch/vllm bloat)
PORTABLE_PIP_PACKAGES = (
    "PyQt5>=5.15.7",
    "websockets>=12.0",
    "sounddevice>=0.4.6",
    "numpy>=1.24.0,<2.3",
    "Pillow>=10.0.0",
    "sherpa-onnx>=1.10.0",
    "comtypes>=1.4.0",
    "pywin32>=306",
)

# Client Python modules to bundle (excluding Linux/macOS-only adapters & __pycache__)
CLIENT_SKIP_NAMES = {
    "__pycache__",
    "models",
    "mac_desktop.py",
    "linux_x11.py",
    "start_qwendive_ubuntu.sh",
}

MODEL_REQUIRED_FILES = (
    "silero_vad.onnx",
    "3dspeaker_campplus.onnx",
    "sense-voice-int8/model.int8.onnx",
    "sense-voice-int8/tokens.txt",
)


def _download_with_fallback(urls: tuple[str, ...], dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    last_err: Exception | None = None
    for url in urls:
        print(f"[Download] {url}", flush=True)
        try:
            tmp = dest.with_suffix(dest.suffix + ".part")
            urllib.request.urlretrieve(url, str(tmp))
            tmp.replace(dest)
            return
        except Exception as exc:
            last_err = exc
            print(f"[Warn] Download failed from {url}: {exc}", flush=True)
    raise RuntimeError(f"Failed to download {dest.name}: {last_err}")


def _find_local_ffmpeg(explicit: str = "") -> Path | None:
    if explicit:
        p = Path(explicit).expanduser()
        return p if p.is_file() else None
    found = shutil.which("ffmpeg")
    if found:
        return Path(found)
    local_app = os.environ.get("LOCALAPPDATA", "")
    if local_app:
        winget_base = Path(local_app) / "Microsoft" / "WinGet" / "Packages"
        if winget_base.is_dir():
            for cand in sorted(winget_base.glob("Gyan.FFmpeg*/ffmpeg-*/bin/ffmpeg.exe"), reverse=True):
                if cand.is_file():
                    return cand
    return None


def _resolve_source_models_dir(explicit: str = "") -> Path | None:
    cands: list[Path] = []
    if explicit:
        cands.append(Path(explicit).expanduser())
    if os.environ.get("QWENDIVE_MODELS_DIR"):
        p = Path(os.environ["QWENDIVE_MODELS_DIR"]).expanduser()
        cands.append(p if p.is_absolute() else (ROOT / p))
    cands.append(ROOT / "client" / "models")
    for c in cands:
        if c.is_dir() and all((c / rel).is_file() for rel in MODEL_REQUIRED_FILES):
            return c
    return None


def _prepare_embed_runtime(
    stage_dir: Path,
    *,
    py_ver: str,
    cache_dir: Path,
    pip_index_url: str = "",
) -> Path:
    runtime_dir = stage_dir / "runtime"
    runtime_dir.mkdir(parents=True, exist_ok=True)
    embed_zip = cache_dir / f"python-{py_ver}-embed-amd64.zip"
    if not embed_zip.is_file():
        urls = tuple(u.format(ver=py_ver) for u in EMBED_URLS)
        _download_with_fallback(urls, embed_zip)

    print(f"[Runtime] Extracting {embed_zip.name} -> {runtime_dir}", flush=True)
    with zipfile.ZipFile(embed_zip, "r") as zf:
        zf.extractall(runtime_dir)

    # Configure `python311._pth` for clean isolated portable imports
    major_minor = "".join(py_ver.split(".")[:2])
    pth_file = runtime_dir / f"python{major_minor}._pth"
    pth_file.write_text(
        f"python{major_minor}.zip\n"
        ".\n"
        "Lib\\site-packages\n"
        "..\n"
        "..\\client\n"
        "import site\n",
        encoding="utf-8",
        newline="\n",
    )

    site_packages = runtime_dir / "Lib" / "site-packages"
    site_packages.mkdir(parents=True, exist_ok=True)

    # Install lean Windows client wheels directly into runtime\Lib\site-packages using host pip
    wheel_cache = cache_dir / "wheels"
    wheel_cache.mkdir(parents=True, exist_ok=True)
    cmd = [
        sys.executable,
        "-m",
        "pip",
        "install",
        "--only-binary=:all:",
        "--platform",
        "win_amd64",
        "--python-version",
        ".".join(py_ver.split(".")[:2]),
        "--implementation",
        "cp",
        "--target",
        str(site_packages),
        "--cache-dir",
        str(wheel_cache),
        "--upgrade",
        "--no-warn-script-location",
    ]
    if pip_index_url:
        cmd += ["-i", pip_index_url]
    cmd.extend(PORTABLE_PIP_PACKAGES)
    print(f"[Runtime] Installing {len(PORTABLE_PIP_PACKAGES)} portable wheels...", flush=True)
    subprocess.run(cmd, check=True)

    # Copy pywin32 runtime DLLs next to python.exe so win32clipboard / win32api always load cleanly
    pywin32_sys = site_packages / "pywin32_system32"
    if pywin32_sys.is_dir():
        for dll in pywin32_sys.glob("*.dll"):
            shutil.copy2(dll, runtime_dir / dll.name)

    # Trim unnecessary pip dist-info/tests bloat while keeping PyQt5 & sherpa-onnx DLLs intact
    for sub in ("PyQt5/Qt5/translations", "PyQt5/Qt5/qml"):
        p = site_packages / sub
        if p.is_dir():
            shutil.rmtree(p, ignore_errors=True)

    # Add sitecustomize.py so DLL search dirs, pywin32, Qt plugins & user-site isolation work from any Unicode path
    sitecustomize = site_packages / "sitecustomize.py"
    sitecustomize.write_text(
        "import os\n"
        "import site\n"
        "import sys\n"
        "from pathlib import Path\n"
        "site.ENABLE_USER_SITE = False\n"
        "try:\n"
        "    _us = os.path.normcase(os.path.abspath(site.getusersitepackages()))\n"
        "    sys.path[:] = [_p for _p in sys.path if os.path.normcase(os.path.abspath(_p or '.')) != _us]\n"
        "except Exception:\n"
        "    pass\n"
        "_sp = Path(__file__).resolve().parent\n"
        "_rt = _sp.parent.parent\n"
        "for _extra in (_sp / 'win32', _sp / 'win32' / 'lib', _sp / 'Pythonwin'):\n"
        "    if _extra.is_dir() and str(_extra) not in sys.path:\n"
        "        sys.path.append(str(_extra))\n"
        "for _d in (_rt, _sp / 'pywin32_system32', _sp / 'sherpa_onnx' / 'lib', _sp / 'PyQt5' / 'Qt5' / 'bin'):\n"
        "    if _d.is_dir() and hasattr(os, 'add_dll_directory'):\n"
        "        try:\n"
        "            os.add_dll_directory(str(_d))\n"
        "        except OSError:\n"
        "            pass\n"
        "_qt_plugins = _sp / 'PyQt5' / 'Qt5' / 'plugins'\n"
        "if _qt_plugins.is_dir():\n"
        "    os.environ.setdefault('QT_QPA_PLATFORM_PLUGIN_PATH', str(_qt_plugins))\n",
        encoding="utf-8",
        newline="\n",
    )
    return runtime_dir


def _copy_client_tree(stage_dir: Path, models_src: Path | None, ffmpeg_src: Path | None) -> None:
    dst_client = stage_dir / "client"
    dst_client.mkdir(parents=True, exist_ok=True)
    src_client = ROOT / "client"
    for item in src_client.iterdir():
        if item.name in CLIENT_SKIP_NAMES or item.name.endswith(".pyc"):
            continue
        if item.is_file():
            shutil.copy2(item, dst_client / item.name)
        elif item.is_dir():
            shutil.copytree(
                item,
                dst_client / item.name,
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"),
                dirs_exist_ok=True,
            )

    if models_src is not None:
        dst_models = dst_client / "models"
        print(f"[Models] Copying edge ONNX models from {models_src} -> {dst_models}", flush=True)
        for rel in MODEL_REQUIRED_FILES:
            src_f = models_src / rel
            dst_f = dst_models / rel
            dst_f.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_f, dst_f)

    if ffmpeg_src is not None and ffmpeg_src.is_file():
        dst_bin = stage_dir / "bin"
        dst_bin.mkdir(parents=True, exist_ok=True)
        print(f"[FFmpeg] Bundling {ffmpeg_src} -> {dst_bin / 'ffmpeg.exe'}", flush=True)
        shutil.copy2(ffmpeg_src, dst_bin / "ffmpeg.exe")

    # Copy `.env.example` and `LICENSE` for clean reference
    for fname in (".env.example", "LICENSE"):
        sf = ROOT / fname
        if sf.is_file():
            shutil.copy2(sf, stage_dir / fname)


def _write_launchers_and_config(
    stage_dir: Path,
    *,
    server_url: str,
    invite_code: str,
    max_lanes: int,
) -> None:
    tok = (invite_code or "").strip() or "ENTER_YOUR_INVITE_CODE"
    env_content = (
        "# QwenDive Beta Portable Client Configuration\n"
        "# Tip: Double-click `修改配置或更换体验码.bat` to edit visually without touching this file.\n"
        f"QWENDIVE_SERVER={server_url.strip()}\n"
        f"QWENDIVE_TOKEN={tok}\n"
        f"QWENDIVE_MAX_LANES={max(1, min(8, int(max_lanes)))}\n"
        "QWENDIVE_MODELS_DIR=./client/models\n"
        "QWENDIVE_ASR_BACKEND=sherpa\n"
        "QWENDIVE_VAD_BACKEND=silero\n"
    )
    (stage_dir / ".env").write_text(env_content, encoding="utf-8", newline="\n")

    # Pure-ASCII batch body (CRLF) so Windows cmd.exe never garbles under GBK/CP936!
    start_bat = (
        "@echo off\r\n"
        "setlocal\r\n"
        "set \"PYTHONUTF8=1\"\r\n"
        "set \"PYTHONNOUSERSITE=1\"\r\n"
        "set \"BASE_DIR=%~dp0\"\r\n"
        "powershell -NoProfile -WindowStyle Hidden -Command \"Get-CimInstance Win32_Process | Where-Object { $_.Name -like 'python*' -and $_.CommandLine -like '*qwendive_app.py*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }\" >nul 2>&1\r\n"
        "if exist \"%BASE_DIR%runtime\\pythonw.exe\" (\r\n"
        "    start \"\" /D \"%BASE_DIR%\" \"%BASE_DIR%runtime\\pythonw.exe\" -s \"%BASE_DIR%client\\qwendive_app.py\" %*\r\n"
        ") else (\r\n"
        "    start \"\" /D \"%BASE_DIR%\" \"%BASE_DIR%runtime\\python.exe\" -s \"%BASE_DIR%client\\qwendive_app.py\" %*\r\n"
        ")\r\n"
    )
    (stage_dir / "启动QwenDive体验版.bat").write_bytes(start_bat.encode("ascii"))

    settings_bat = (
        "@echo off\r\n"
        "setlocal\r\n"
        "set \"PYTHONUTF8=1\"\r\n"
        "set \"PYTHONNOUSERSITE=1\"\r\n"
        "set \"BASE_DIR=%~dp0\"\r\n"
        "if exist \"%BASE_DIR%runtime\\pythonw.exe\" (\r\n"
        "    start \"\" /D \"%BASE_DIR%\" \"%BASE_DIR%runtime\\pythonw.exe\" -s \"%BASE_DIR%client\\settings_ui.py\" %*\r\n"
        ") else (\r\n"
        "    start \"\" /D \"%BASE_DIR%\" \"%BASE_DIR%runtime\\python.exe\" -s \"%BASE_DIR%client\\settings_ui.py\" %*\r\n"
        ")\r\n"
    )
    (stage_dir / "修改配置或更换体验码.bat").write_bytes(settings_bat.encode("ascii"))

    readme_txt = (
        "============================================================\n"
        "  QwenDive (千跃) Windows 尝鲜体验版 · 快速上手指南\n"
        "============================================================\n\n"
        "【免安装说明】\n"
        "  本压缩包已内置全部运行环境（Python / PyQt5 / 端侧语音识别模型 / FFmpeg），\n"
        "  解压到任意文件夹后即可直接运行，无需安装任何额外软件。\n\n"
        "【三步开始体验】\n"
        "  1. 完整解压本 ZIP（请勿直接在压缩包预览界面双击运行）。\n"
        "  2. 双击「启动QwenDive体验版.bat」：\n"
        + (
            "     - 本包已为你预置专属体验码，启动后会直接常驻在右下角系统托盘。\n"
            if invite_code
            else "     - 首次启动会弹出激活窗口，粘贴管理员发给你的「专属体验码」点「验证并开始体验」。\n"
        )
        + "  3. 左键单击右下角云朵托盘图标唤醒，直接对电脑说出你想做的操作即可！\n\n"
        "【常用快捷键与安全保障】\n"
        "  - 左键单击托盘云朵图标：唤醒 / 休眠（休眠时彻底关闭麦克风与屏幕采集，零隐私占用）\n"
        "  - Alt + D：开启屏幕红笔圈选，在屏幕上圈出任何内容并开口提问\n"
        "  - Esc 或 鼠标甩到屏幕左上角：立即急停所有操作\n"
        "  - 默认「智能安全确认」+「默认静音回复」，涉及删除/高危操作会先弹窗征求你同意\n"
        "  - 需要更换体验码或改为自己的阿里百炼 API Key，请双击「修改配置或更换体验码.bat」\n"
    )
    (stage_dir / "使用说明.txt").write_text(readme_txt, encoding="utf-8-sig", newline="\r\n")


def _zip_directory(src_dir: Path, zip_path: Path, root_folder_name: str) -> None:
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_zip = zip_path.with_suffix(".zip.tmp")
    print(f"[Zip] Compressing -> {zip_path} ...", flush=True)
    with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for file_path in sorted(src_dir.rglob("*")):
            if file_path.is_file():
                arc = Path(root_folder_name) / file_path.relative_to(src_dir)
                zf.write(file_path, arc.as_posix())
    os.replace(tmp_zip, zip_path)


def build_beta_package(
    *,
    server_url: str,
    invite_code: str = "",
    label: str = "",
    models_dir: str = "",
    ffmpeg_path: str = "",
    include_models: bool = True,
    include_ffmpeg: bool = True,
    max_lanes: int = 4,
    py_ver: str = DEFAULT_PY_VER,
    pip_index_url: str = "",
    output_zip: Path | None = None,
    cache_dir: Path | None = None,
    keep_dir: bool = False,
) -> Path:
    if not server_url.strip().lower().startswith(("ws://", "wss://")):
        raise ValueError("--server 必须以 ws:// 或 wss:// 开头")

    cache = cache_dir or (ROOT / "build" / "beta_cache")
    cache.mkdir(parents=True, exist_ok=True)

    models_src = _resolve_source_models_dir(models_dir) if include_models else None
    if include_models and models_src is None:
        raise FileNotFoundError(
            "未找到端侧 ONNX 模型（silero_vad.onnx / 3dspeaker_campplus.onnx / sense-voice-int8）。"
            "请先运行 `python scripts/download_models.py` 或通过 `--models-dir` 指定路径。"
        )
    ffmpeg_src = _find_local_ffmpeg(ffmpeg_path) if include_ffmpeg else None
    if include_ffmpeg and ffmpeg_src is None:
        print("[Warn] 未在本机找到 ffmpeg.exe，将构建不含 ffmpeg 的精简包（体验者首次可安装 Gyan.FFmpeg）。", flush=True)

    suffix = f"-{label}" if label else ""
    folder_name = f"QwenDive-Beta-Win64{suffix}"
    out_zip = output_zip or (ROOT / "dist" / f"{folder_name}.zip")

    work_parent = (ROOT / "build") if keep_dir else Path(tempfile.mkdtemp(prefix="qd-beta-build-"))
    stage_dir = work_parent / folder_name
    if stage_dir.exists():
        shutil.rmtree(stage_dir)
    stage_dir.mkdir(parents=True, exist_ok=True)

    try:
        _prepare_embed_runtime(stage_dir, py_ver=py_ver, cache_dir=cache, pip_index_url=pip_index_url)
        _copy_client_tree(stage_dir, models_src, ffmpeg_src)
        _write_launchers_and_config(stage_dir, server_url=server_url, invite_code=invite_code, max_lanes=max_lanes)
        _zip_directory(stage_dir, out_zip, folder_name)
    finally:
        if not keep_dir:
            shutil.rmtree(work_parent, ignore_errors=True)

    size_mb = out_zip.stat().st_size / (1024 * 1024)
    print(f"[DONE] Portable Beta ZIP ready: {out_zip} ({size_mb:.1f} MB)", flush=True)
    return out_zip


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Build a zero-install portable Windows Beta ZIP for QwenDive")
    ap.add_argument("--server", required=True, help="Hosted gateway URL, e.g. wss://YOUR_HOST:8151/ws/skydive-native")
    ap.add_argument("--invite-code", default="", help="Optional per-tester invite code to pre-bake into .env")
    ap.add_argument("--label", default="", help="Optional suffix label for personalized ZIP (e.g. alice)")
    ap.add_argument("--models-dir", default="", help="Directory containing pre-downloaded ONNX edge models")
    ap.add_argument("--ffmpeg-path", default="", help="Explicit path to ffmpeg.exe to bundle")
    ap.add_argument("--no-models", action="store_true", help="Skip bundling ONNX edge models")
    ap.add_argument("--no-ffmpeg", action="store_true", help="Skip bundling ffmpeg.exe")
    ap.add_argument("--max-lanes", type=int, default=4, help="Default max parallel lanes in packaged .env (default 4)")
    ap.add_argument("--python-version", default=DEFAULT_PY_VER, help=f"Embeddable Python version (default {DEFAULT_PY_VER})")
    ap.add_argument("--pip-index-url", default="", help="Optional PyPI mirror URL (e.g. Tsinghua/Aliyun)")
    ap.add_argument("--output", default="", help="Explicit output ZIP path")
    ap.add_argument("--keep-dir", action="store_true", help="Keep unpacked staging folder under build/")
    args = ap.parse_args(argv)

    build_beta_package(
        server_url=args.server,
        invite_code=args.invite_code,
        label=args.label,
        models_dir=args.models_dir,
        ffmpeg_path=args.ffmpeg_path,
        include_models=not args.no_models,
        include_ffmpeg=not args.no_ffmpeg,
        max_lanes=args.max_lanes,
        py_ver=args.python_version,
        pip_index_url=args.pip_index_url,
        output_zip=Path(args.output) if args.output else None,
        keep_dir=args.keep_dir,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
