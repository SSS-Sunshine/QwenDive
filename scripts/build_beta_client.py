#!/usr/bin/env python3
"""Build self-contained, zero-install Windows Beta Client packages for QwenDive (EXE installer + portable ZIP).

Testers receive either a single-file Windows Setup Installer (`QwenDive-Beta-Setup-Win64.exe`,
double-click -> Next -> Desktop shortcut + Start Menu + Uninstaller, ZERO Admin/UAC prompt!)
or a portable ZIP (`QwenDive-Beta-Win64.zip`, unzip & double-click `QwenDive.exe`):
  - Shared Beta Package (default): pre-configured with your hosted server URL (`wss://...`),
    prompts each tester once to paste their personal invite code, live-verifies it, and starts!
  - Personalized VIP Package (`--invite-code qd-beta-...`): bakes a specific tester's code
    into `.env` so they install and run with zero typing.

Examples:
    # 1) Build BOTH Windows Setup .exe installer AND portable .zip (recommended):
    python scripts/build_beta_client.py --server wss://YOUR_HOST:8151/ws/skydive-native --format both

    # 2) Build only the single-file Windows Setup .exe installer:
    python scripts/build_beta_client.py --server wss://YOUR_HOST:8151/ws/skydive-native --format exe

    # 3) Build a personalized zero-input VIP Setup .exe for one tester:
    python scripts/build_beta_client.py --server wss://YOUR_HOST:8151/ws/skydive-native \\
        --invite-code qd-beta-alice-xxxx --label alice --format exe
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


def _find_csc() -> Path | None:
    if sys.platform != "win32":
        return None
    fw_root = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Microsoft.NET" / "Framework64"
    if fw_root.is_dir():
        for cand in sorted(fw_root.glob("v4*/csc.exe"), reverse=True):
            if cand.is_file():
                return cand
    found = shutil.which("csc")
    return Path(found) if found else None


def _find_inno_setup(explicit: str = "") -> Path | None:
    if explicit:
        p = Path(explicit).expanduser()
        return p if p.is_file() else None
    found = shutil.which("ISCC") or shutil.which("iscc")
    if found:
        return Path(found)
    local_app = os.environ.get("LOCALAPPDATA", "")
    cands = [
        Path(local_app) / "Programs" / "Inno Setup 6" / "ISCC.exe" if local_app else Path(),
        Path(r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe"),
        Path(r"C:\Program Files\Inno Setup 6\ISCC.exe"),
        Path(local_app) / "Programs" / "Inno Setup 7" / "ISCC.exe" if local_app else Path(),
        Path(r"C:\Program Files (x86)\Inno Setup 7\ISCC.exe"),
        Path(r"C:\Program Files\Inno Setup 7\ISCC.exe"),
    ]
    for c in cands:
        if c and c.is_file():
            return c
    return None


def _compile_win_launchers(stage_dir: Path, icon_path: Path | None) -> bool:
    """Compile tiny native Win64 GUI `.exe` shims (`QwenDive.exe`, `QwenDive配置中心.exe`) via built-in csc.exe."""
    csc = _find_csc()
    if csc is None:
        return False

    cs_template = r"""
using System;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Windows.Forms;

internal static class Launcher {
    private static string QuoteArg(string a) {
        if (string.IsNullOrEmpty(a)) return "\"\"";
        if (a.IndexOfAny(new char[] { ' ', '\t', '"' }) < 0) return a;
        return "\"" + a.Replace("\\", "\\\\").Replace("\"", "\\\"") + "\"";
    }

    [STAThread]
    private static int Main(string[] args) {
        try {
            string baseDir = AppDomain.CurrentDomain.BaseDirectory;
            string pyw = Path.Combine(baseDir, "runtime", "pythonw.exe");
            string py = File.Exists(pyw) ? pyw : Path.Combine(baseDir, "runtime", "python.exe");
            string targetScript = Path.Combine(baseDir, "client", "__TARGET_SCRIPT__");
            if (!File.Exists(py) || !File.Exists(targetScript)) {
                MessageBox.Show(
                    "未找到 QwenDive 运行环境，请确认安装包已完整解压或重新运行安装程序。\n\n缺少文件: " + py,
                    "QwenDive 启动失败",
                    MessageBoxButtons.OK,
                    MessageBoxIcon.Error
                );
                return 1;
            }

            bool singleInstance = __SINGLE_INSTANCE__;
            string pidFile = Path.Combine(Path.GetTempPath(), "qwendive_beta_client.pid");
            if (singleInstance && File.Exists(pidFile)) {
                try {
                    int oldPid;
                    if (int.TryParse(File.ReadAllText(pidFile).Trim(), out oldPid)) {
                        Process oldProc = Process.GetProcessById(oldPid);
                        string pname = (oldProc.ProcessName ?? "").ToLowerInvariant();
                        if (pname.StartsWith("python")) {
                            oldProc.Kill();
                            oldProc.WaitForExit(1500);
                        }
                    }
                } catch { }
            }

            StringBuilder sb = new StringBuilder();
            sb.Append("-s ");
            sb.Append(QuoteArg(targetScript));
            for (int i = 0; i < args.Length; i++) {
                sb.Append(' ');
                sb.Append(QuoteArg(args[i]));
            }

            ProcessStartInfo psi = new ProcessStartInfo();
            psi.FileName = py;
            psi.Arguments = sb.ToString();
            psi.WorkingDirectory = baseDir;
            psi.UseShellExecute = false;
            psi.CreateNoWindow = true;
            psi.EnvironmentVariables["PYTHONUTF8"] = "1";
            psi.EnvironmentVariables["PYTHONNOUSERSITE"] = "1";
            psi.EnvironmentVariables.Remove("PYTHONPATH");
            psi.EnvironmentVariables.Remove("PYTHONHOME");
            psi.EnvironmentVariables.Remove("CONDA_PREFIX");
            psi.EnvironmentVariables.Remove("CONDA_DEFAULT_ENV");

            Process proc = Process.Start(psi);
            if (singleInstance && proc != null) {
                try { File.WriteAllText(pidFile, proc.Id.ToString()); } catch { }
            }
            return 0;
        } catch (Exception ex) {
            MessageBox.Show("启动 QwenDive 时发生错误：\n" + ex.Message, "QwenDive", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
    }
}
"""
    specs = (
        ("QwenDive.exe", "qwendive_app.py", "true"),
        ("QwenDive配置中心.exe", "settings_ui.py", "false"),
    )
    tmp_cs_dir = Path(tempfile.mkdtemp(prefix="qd-csc-"))
    try:
        for exe_name, script_name, single_flag in specs:
            src_file = tmp_cs_dir / f"{Path(script_name).stem}.cs"
            src_file.write_text(
                cs_template.replace("__TARGET_SCRIPT__", script_name).replace("__SINGLE_INSTANCE__", single_flag),
                encoding="utf-8",
            )
            out_exe = stage_dir / exe_name
            cmd = [
                str(csc),
                "/nologo",
                "/target:winexe",
                "/platform:x64",
                "/optimize+",
                "/r:System.Windows.Forms.dll",
                f"/out:{out_exe}",
            ]
            if icon_path is not None and icon_path.is_file():
                cmd.append(f"/win32icon:{icon_path}")
            cmd.append(str(src_file))
            subprocess.run(cmd, check=True)
        print("[Launcher] Compiled native Win64 GUI launchers: QwenDive.exe + QwenDive配置中心.exe", flush=True)
        return True
    except Exception as exc:
        print(f"[Warn] Native .exe launcher compilation failed ({exc}); keeping .bat launchers.", flush=True)
        return False
    finally:
        shutil.rmtree(tmp_cs_dir, ignore_errors=True)


def _compile_parallel_unpacker(out_exe: Path) -> bool:
    """Compile a native 64-bit 8-thread parallel ZIP extractor (`QwenDiveUnpack.exe`) using built-in csc.exe."""
    csc = _find_csc()
    if csc is None:
        return False

    cs_code = r"""
using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.IO;
using System.IO.Compression;
using System.Threading;
using System.Threading.Tasks;

internal static class ParallelUnpacker {
    private sealed class Job {
        public int Index;
        public string DestPath;
        public long Length;
        public bool ImmutableAsset;
    }

    private static bool IsImmutableLargeAsset(string relLower, long length) {
        if (length < 1048576) return false;
        return relLower.EndsWith(".onnx") || relLower.EndsWith("/ffmpeg.exe") || relLower == "ffmpeg.exe";
    }

    private static int Main(string[] args) {
        if (args.Length < 2) {
            Console.Error.WriteLine("Usage: QwenDiveUnpack.exe <payload.zip> <dest_dir> [threads]");
            return 2;
        }
        string zipPath = Path.GetFullPath(args[0]);
        string destRoot = Path.GetFullPath(args[1]).TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar)
            + Path.DirectorySeparatorChar;
        int threads = 16;
        int parsed;
        if (args.Length >= 3 && int.TryParse(args[2], out parsed) && parsed >= 1 && parsed <= 32) {
            threads = parsed;
        }
        if (!File.Exists(zipPath)) {
            Console.Error.WriteLine("Missing payload archive: " + zipPath);
            return 3;
        }

        try {
            Directory.CreateDirectory(destRoot);
            var jobs = new List<Job>(4096);
            var dirs = new HashSet<string>(StringComparer.OrdinalIgnoreCase);

            using (var fs = new FileStream(zipPath, FileMode.Open, FileAccess.Read, FileShare.Read, 131072))
            using (var za = new ZipArchive(fs, ZipArchiveMode.Read, false)) {
                for (int i = 0; i < za.Entries.Count; i++) {
                    var e = za.Entries[i];
                    string rel = e.FullName.Replace('/', Path.DirectorySeparatorChar).TrimStart(Path.DirectorySeparatorChar);
                    if (string.IsNullOrEmpty(rel)) continue;
                    string full = Path.GetFullPath(Path.Combine(destRoot, rel));
                    if (!full.StartsWith(destRoot, StringComparison.OrdinalIgnoreCase)) continue;
                    if (e.FullName.EndsWith("/") || string.IsNullOrEmpty(e.Name)) {
                        dirs.Add(full);
                        continue;
                    }
                    string parent = Path.GetDirectoryName(full);
                    if (!string.IsNullOrEmpty(parent)) dirs.Add(parent);
                    jobs.Add(new Job {
                        Index = i,
                        DestPath = full,
                        Length = e.Length,
                        ImmutableAsset = IsImmutableLargeAsset(e.FullName.ToLowerInvariant(), e.Length),
                    });
                }
            }

            foreach (var d in dirs) {
                Directory.CreateDirectory(d);
            }

            // Longest-Processing-Time-First scheduling: start largest files (ONNX/FFmpeg) immediately on dedicated cores!
            jobs.Sort((a, b) => b.Length.CompareTo(a.Length));

            var errors = new ConcurrentBag<string>();
            var pool = new ThreadLocal<Tuple<FileStream, ZipArchive, byte[]>>(
                () => {
                    var s = new FileStream(zipPath, FileMode.Open, FileAccess.Read, FileShare.Read, 131072);
                    var a = new ZipArchive(s, ZipArchiveMode.Read, false);
                    return Tuple.Create(s, a, new byte[131072]);
                },
                trackAllValues: true
            );

            try {
                // Dynamic work-stealing queue across dedicated OS threads (avoids .NET ThreadPool 500ms/thread ramp-up!)
                var queue = new ConcurrentQueue<Job>(jobs);
                int workerCount = Math.Min(threads, Math.Max(1, jobs.Count));
                var workers = new Thread[workerCount];
                for (int w = 0; w < workerCount; w++) {
                    workers[w] = new Thread(() => {
                        var res = pool.Value;
                        var archive = res.Item2;
                        var buf = res.Item3;
                        Job job;
                        while (queue.TryDequeue(out job)) {
                            try {
                                if (job.ImmutableAsset && File.Exists(job.DestPath)) {
                                    var fi = new FileInfo(job.DestPath);
                                    if (fi.Length == job.Length) continue;
                                }
                                var entry = archive.Entries[job.Index];
                                for (int attempt = 0; attempt < 3; attempt++) {
                                    try {
                                        using (var src = entry.Open())
                                        using (var dst = new FileStream(job.DestPath, FileMode.Create, FileAccess.Write, FileShare.None, 131072)) {
                                            int read;
                                            while ((read = src.Read(buf, 0, buf.Length)) > 0) {
                                                dst.Write(buf, 0, read);
                                            }
                                        }
                                        break;
                                    } catch (IOException) {
                                        if (attempt >= 2) throw;
                                        Thread.Sleep(80);
                                    }
                                }
                            } catch (Exception ex) {
                                errors.Add(job.DestPath + ": " + ex.Message);
                            }
                        }
                    });
                    workers[w].IsBackground = true;
                    workers[w].Start();
                }
                for (int w = 0; w < workerCount; w++) {
                    workers[w].Join();
                }
            } finally {
                foreach (var item in pool.Values) {
                    try { item.Item2.Dispose(); } catch { }
                    try { item.Item1.Dispose(); } catch { }
                }
                pool.Dispose();
            }

            if (!errors.IsEmpty) {
                int shown = 0;
                foreach (var err in errors) {
                    Console.Error.WriteLine(err);
                    if (++shown >= 8) break;
                }
                return 4;
            }
            try { File.Delete(zipPath); } catch { }
            return 0;
        } catch (Exception ex) {
            Console.Error.WriteLine("Fatal unpack error: " + ex);
            return 1;
        }
    }
}
"""
    tmp_dir = Path(tempfile.mkdtemp(prefix="qd-unpack-csc-"))
    try:
        src_file = tmp_dir / "ParallelUnpacker.cs"
        src_file.write_text(cs_code, encoding="utf-8")
        out_exe.parent.mkdir(parents=True, exist_ok=True)
        cmd = [
            str(csc),
            "/nologo",
            "/target:exe",
            "/platform:x64",
            "/optimize+",
            "/r:System.IO.Compression.dll",
            "/r:System.IO.Compression.FileSystem.dll",
            f"/out:{out_exe}",
            str(src_file),
        ]
        subprocess.run(cmd, check=True)
        print(f"[Unpacker] Compiled 16-thread native Win64 extractor: {out_exe.name}", flush=True)
        return out_exe.is_file()
    except Exception as exc:
        print(f"[Warn] Parallel unpacker compilation failed ({exc}); falling back to Inno Setup extractor.", flush=True)
        return False
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def _zip_payload_for_parallel_install(stage_dir: Path, payload_zip: Path, exclude_top: set[str]) -> None:
    """Create a Deflate ZIP payload optimized for 8-thread concurrent decompression."""
    payload_zip.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(payload_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=5) as zf:
        for file_path in sorted(stage_dir.rglob("*")):
            if not file_path.is_file():
                continue
            rel = file_path.relative_to(stage_dir)
            if len(rel.parts) == 1 and rel.name in exclude_top:
                continue
            zf.write(file_path, rel.as_posix())


def _build_inno_setup_exe(
    stage_dir: Path,
    out_exe: Path,
    *,
    iscc_path: Path,
    app_version: str,
    icon_path: Path | None,
    has_native_exe: bool,
    bake_invite_code: bool,
    install_threads: int = 16,
) -> Path:
    """Package stage_dir into a single-file Windows Setup Wizard `.exe` with 16-thread parallel installation."""
    out_exe.parent.mkdir(parents=True, exist_ok=True)
    main_entry = "QwenDive.exe" if has_native_exe else "启动QwenDive体验版.bat"
    cfg_entry = "QwenDive配置中心.exe" if has_native_exe else "修改配置或更换体验码.bat"
    env_flags = "ignoreversion" if bake_invite_code else "ignoreversion onlyifdoesntexist"

    icon_line = f'SetupIconFile={icon_path}\n' if (icon_path is not None and icon_path.is_file()) else ""
    uninst_icon = f'UninstallDisplayIcon={{app}}\\{main_entry}\n' if has_native_exe else ""

    tmp_iss_dir = Path(tempfile.mkdtemp(prefix="qd-inno-"))
    try:
        unpacker_exe = tmp_iss_dir / "QwenDiveUnpack.exe"
        use_parallel = install_threads >= 2 and _compile_parallel_unpacker(unpacker_exe)

        if use_parallel:
            # Keep tiny launchers + .env directly in [Files] so shortcuts resolve icons immediately,
            # and stream payload.zip uncompressed into {tmp} then extract all 4,500+ files across 8 threads!
            direct_top = {".env", main_entry, cfg_entry}
            payload_zip = tmp_iss_dir / "payload.zip"
            print(f"[Payload] Building parallel-extractable Deflate archive ({install_threads} threads)...", flush=True)
            _zip_payload_for_parallel_install(stage_dir, payload_zip, exclude_top=direct_top)

            files_section = (
                f'Source: "{stage_dir}\\.env"; DestDir: "{{app}}"; Flags: {env_flags}\n'
                f'Source: "{stage_dir}\\{main_entry}"; DestDir: "{{app}}"; Flags: ignoreversion\n'
                f'Source: "{stage_dir}\\{cfg_entry}"; DestDir: "{{app}}"; Flags: ignoreversion\n'
                f'Source: "{unpacker_exe}"; DestDir: "{{tmp}}"; Flags: ignoreversion deleteafterinstall\n'
                f'Source: "{payload_zip}"; DestDir: "{{tmp}}"; Flags: ignoreversion deleteafterinstall nocompression; AfterInstall: RunParallelUnpack\n'
            )
            compression_lines = "Compression=none\nSolidCompression=no\n"
            uninstall_section = (
                "[UninstallDelete]\n"
                'Type: filesandordirs; Name: "{app}\\runtime"\n'
                'Type: filesandordirs; Name: "{app}\\client"\n'
                'Type: filesandordirs; Name: "{app}\\assets"\n'
                'Type: filesandordirs; Name: "{app}\\bin"\n'
                'Type: files; Name: "{app}\\使用说明.txt"\n'
                'Type: files; Name: "{app}\\LICENSE"\n'
                'Type: files; Name: "{app}\\.env.example"\n\n'
            )
            code_section = (
                "[Code]\n"
                "procedure CurPageChanged(CurPageID: Integer);\n"
                "begin\n"
                "  if CurPageID = wpInstalling then\n"
                "    WizardForm.CancelButton.Enabled := False;\n"
                "end;\n\n"
                "procedure RunParallelUnpack;\n"
                "var\n"
                "  ResultCode: Integer;\n"
                "  Params: String;\n"
                "begin\n"
                "  WizardForm.CancelButton.Enabled := False;\n"
                f"  WizardForm.StatusLabel.Caption := 'Installing QwenDive ({install_threads}-thread parallel unpack)...';\n"
                f"  WizardForm.FilenameLabel.Caption := 'Extracting edge speech models & Python runtime ({install_threads} threads; unchanged models auto-skipped on upgrade)';\n"
                f"  Params := '\"' + ExpandConstant('{{tmp}}\\payload.zip') + '\" \"' + ExpandConstant('{{app}}') + '\" {install_threads}';\n"
                "  if (not Exec(ExpandConstant('{tmp}\\QwenDiveUnpack.exe'), Params, '', SW_HIDE, ewWaitUntilTerminated, ResultCode)) or (ResultCode <> 0) then\n"
                "  begin\n"
                "    RaiseException('Parallel installation failed (exit code ' + IntToStr(ResultCode) + '). Please close running QwenDive instances and retry.');\n"
                "  end;\n"
                "end;\n"
            )
        else:
            files_section = (
                f'Source: "{stage_dir}\\.env"; DestDir: "{{app}}"; Flags: {env_flags}\n'
                f'Source: "{stage_dir}\\*"; DestDir: "{{app}}"; Excludes: "\\.env"; Flags: ignoreversion recursesubdirs createallsubdirs\n'
            )
            compression_lines = "Compression=zip/5\nSolidCompression=no\n"
            uninstall_section = ""
            code_section = (
                "[Code]\n"
                "procedure CurPageChanged(CurPageID: Integer);\n"
                "begin\n"
                "  if CurPageID = wpInstalling then\n"
                "    WizardForm.CancelButton.Enabled := False;\n"
                "end;\n"
            )

        iss_text = (
            "; Auto-generated by scripts/build_beta_client.py\n"
            "[Setup]\n"
            "AppId={{B48C591A-6E12-4F4A-9B0C-71D8E8C75A20}}\n"
            "AppName=QwenDive\n"
            f"AppVersion={app_version}\n"
            "AppPublisher=QwenDive\n"
            "AppPublisherURL=https://github.com/SSS-Sunshine/QwenDive\n"
            "DefaultDirName={localappdata}\\Programs\\QwenDive\n"
            "DefaultGroupName=QwenDive\n"
            "DisableProgramGroupPage=yes\n"
            "AllowCancelDuringInstall=no\n"
            "PrivilegesRequired=lowest\n"
            "ArchitecturesAllowed=x64compatible\n"
            "ArchitecturesInstallIn64BitMode=x64compatible\n"
            f"{compression_lines}"
            "WizardStyle=modern\n"
            "CloseApplications=force\n"
            f"OutputDir={out_exe.parent}\n"
            f"OutputBaseFilename={out_exe.stem}\n"
            f"{icon_line}"
            f"{uninst_icon}\n"
            "[Languages]\n"
            'Name: "english"; MessagesFile: "compiler:Default.isl"\n\n'
            "[Tasks]\n"
            'Name: "desktopicon"; Description: "Create Desktop Shortcut"; GroupDescription: "Additional icons:"\n\n'
            "[Files]\n"
            f"{files_section}\n"
            "[Icons]\n"
            f'Name: "{{autodesktop}}\\QwenDive"; Filename: "{{app}}\\{main_entry}"; WorkingDir: "{{app}}"; Tasks: desktopicon\n'
            f'Name: "{{group}}\\QwenDive"; Filename: "{{app}}\\{main_entry}"; WorkingDir: "{{app}}"\n'
            f'Name: "{{group}}\\QwenDive Settings"; Filename: "{{app}}\\{cfg_entry}"; WorkingDir: "{{app}}"\n'
            'Name: "{group}\\Uninstall QwenDive"; Filename: "{uninstallexe}"\n\n'
            f"{uninstall_section}"
            "[Run]\n"
            f'Filename: "{{app}}\\{main_entry}"; Description: "Launch QwenDive now"; WorkingDir: "{{app}}"; Flags: nowait postinstall\n\n'
            f"{code_section}"
        )
        iss_file = tmp_iss_dir / "qwendive_beta.iss"
        iss_file.write_text(iss_text, encoding="utf-8-sig", newline="\r\n")
        print(f"[InnoSetup] Compiling {install_threads}-thread turbo Windows installer -> {out_exe} ...", flush=True)
        subprocess.run([str(iscc_path), "/Q", str(iss_file)], check=True)
        if not out_exe.is_file():
            raise RuntimeError(f"Inno Setup finished but did not create {out_exe}")
        return out_exe
    finally:
        shutil.rmtree(tmp_iss_dir, ignore_errors=True)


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

    # Copy official logo assets for runtime window/tray icons
    dst_assets = stage_dir / "assets"
    dst_assets.mkdir(parents=True, exist_ok=True)
    for asset_name in ("qwendive_logo.png", "qwendive.ico", "qwendive.svg"):
        af = ROOT / "assets" / asset_name
        if af.is_file():
            shutil.copy2(af, dst_assets / asset_name)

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
    cert_sha256: str = "",
    has_native_exe: bool = False,
) -> None:
    tok = (invite_code or "").strip() or "ENTER_YOUR_INVITE_CODE"
    pin = (cert_sha256 or "").strip()
    pin_line = f"QWENDIVE_CERT_SHA256={pin}\n" if pin else ""
    env_content = (
        "# QwenDive Beta Portable Client Configuration\n"
        "# Tip: Run `QwenDive配置中心.exe` (or `修改配置或更换体验码.bat`) to edit visually.\n"
        f"QWENDIVE_SERVER={server_url.strip()}\n"
        f"QWENDIVE_TOKEN={tok}\n"
        f"{pin_line}"
        f"QWENDIVE_MAX_LANES={max(1, min(8, int(max_lanes)))}\n"
        "QWENDIVE_MODELS_DIR=./client/models\n"
        "QWENDIVE_ASR_BACKEND=sherpa\n"
        "QWENDIVE_VAD_BACKEND=silero\n"
        "QWENDIVE_DEV_MODE=1\n"
        "QWENDIVE_DEV_CAPTURE_MEDIA=0\n"
        "QWENDIVE_SHOW_SCREEN_INTRO=0\n"
        "QWENDIVE_AUTO_UPDATE=1\n"
        "QWENDIVE_LANG=en\n"
    )
    (stage_dir / ".env").write_text(env_content, encoding="utf-8", newline="\n")

    # Keep pure-ASCII `.bat` fallback launchers when native `.exe` shims were not compiled.
    if not has_native_exe:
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

    main_launcher = "QwenDive.exe" if has_native_exe else "启动QwenDive体验版.bat"
    cfg_launcher = "QwenDive配置中心.exe" if has_native_exe else "修改配置或更换体验码.bat"
    readme_txt = (
        "============================================================\n"
        "  QwenDive (千跃) Windows 尝鲜体验版 · 快速上手指南\n"
        "============================================================\n\n"
        "【免配置说明】\n"
        "  本客户端已内置全部运行环境（Python / PyQt5 / 端侧语音识别模型 / FFmpeg），\n"
        "  无需安装 Python、Conda 或任何额外依赖。\n\n"
        "【三步开始体验】\n"
        "  1. 安装版：双击安装向导 .exe 一路「Next -> Install -> Finish」即可（无需管理员权限）。\n"
        "     便携版：完整解压 ZIP 到任意文件夹（请勿直接在压缩包预览界面双击运行）。\n"
        f"  2. 双击桌面「QwenDive 体验版」图标或目录内的「{main_launcher}」：\n"
        + (
            "     - 本包已为你预置专属体验码，启动后会直接常驻在右下角系统托盘。\n"
            if invite_code
            else "     - 首次启动会弹出激活窗口，粘贴管理员发给你的「专属体验码」点「验证并开始体验」。\n"
        )
        + "  3. 左键单击右下角云朵托盘图标唤醒，直接对电脑说出你想做的操作即可！\n\n"
        "【常用快捷键】\n"
        "  - 左键单击托盘云朵图标：唤醒 / 休眠（休眠时彻底关闭麦克风与屏幕采集）\n"
        "  - Alt + D：开启屏幕红笔圈选，在屏幕上圈出任何内容并开口提问\n"
        "  - Esc 或 鼠标甩到屏幕左上角：立即急停所有操作\n"
        "  - 默认直接操控电脑 + 默认静音回复\n"
        f"  - 需要更换体验码或改为自己的阿里百炼 API Key，请运行「{cfg_launcher}」\n"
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
    max_lanes: int = 8,
    py_ver: str = DEFAULT_PY_VER,
    pip_index_url: str = "",
    fmt: str = "exe",
    app_version: str = "0.6.4",
    install_threads: int = 16,
    iscc_path: str = "",
    output_zip: Path | None = None,
    output_exe: Path | None = None,
    cache_dir: Path | None = None,
    cert_sha256: str = "",
    keep_dir: bool = False,
) -> list[Path]:
    if not server_url.strip().lower().startswith(("ws://", "wss://")):
        raise ValueError("--server 必须以 ws:// 或 wss:// 开头")
    if fmt not in ("zip", "exe", "both"):
        raise ValueError("--format 必须是 zip / exe / both 之一")

    iscc = _find_inno_setup(iscc_path) if fmt in ("exe", "both") else None
    if fmt == "exe" and iscc is None:
        raise FileNotFoundError(
            "未找到 Inno Setup 编译器 (ISCC.exe)。请先安装：`winget install --id JRSoftware.InnoSetup --scope user`"
        )
    if fmt == "both" and iscc is None:
        print("[Warn] 未检测到 Inno Setup (ISCC.exe)，本次仅输出便携 ZIP；安装 Inno Setup 6 后可一键生成单文件 .exe 安装包。", flush=True)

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
    ver_tag = f"v{app_version.lstrip('vV')}" if app_version else ""
    ver_part = f"-{ver_tag}" if ver_tag else ""
    folder_name = f"QwenDive-Beta{ver_part}-Win64{suffix}"
    out_zip = output_zip or (ROOT / "dist" / f"{folder_name}.zip")
    out_exe = output_exe or (ROOT / "dist" / f"QwenDive-Beta-Setup{ver_part}-Win64{suffix}.exe")
    icon_path = ROOT / "assets" / "qwendive.ico"
    if not icon_path.is_file():
        icon_path = None

    work_parent = (ROOT / "build") if keep_dir else Path(tempfile.mkdtemp(prefix="qd-beta-build-"))
    stage_dir = work_parent / folder_name
    if stage_dir.exists():
        shutil.rmtree(stage_dir)
    stage_dir.mkdir(parents=True, exist_ok=True)

    outputs: list[Path] = []
    try:
        _prepare_embed_runtime(stage_dir, py_ver=py_ver, cache_dir=cache, pip_index_url=pip_index_url)
        _copy_client_tree(stage_dir, models_src, ffmpeg_src)
        has_native_exe = _compile_win_launchers(stage_dir, icon_path)
        _write_launchers_and_config(
            stage_dir,
            server_url=server_url,
            invite_code=invite_code,
            max_lanes=max_lanes,
            cert_sha256=cert_sha256,
            has_native_exe=has_native_exe,
        )
        if fmt in ("zip", "both"):
            _zip_directory(stage_dir, out_zip, folder_name)
            outputs.append(out_zip)
            print(f"[DONE] Portable Beta ZIP ready: {out_zip} ({out_zip.stat().st_size / (1024 * 1024):.1f} MB)", flush=True)
        if fmt in ("exe", "both") and iscc is not None:
            _build_inno_setup_exe(
                stage_dir,
                out_exe,
                iscc_path=iscc,
                app_version=app_version,
                icon_path=icon_path,
                has_native_exe=has_native_exe,
                bake_invite_code=bool((invite_code or "").strip()),
                install_threads=install_threads,
            )
            outputs.append(out_exe)
            print(f"[DONE] Windows Setup EXE ready: {out_exe} ({out_exe.stat().st_size / (1024 * 1024):.1f} MB)", flush=True)
    finally:
        if not keep_dir:
            shutil.rmtree(work_parent, ignore_errors=True)

    return outputs


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Build Windows Beta Setup EXE and/or Portable ZIP for QwenDive")
    ap.add_argument("--server", required=True, help="Hosted gateway URL, e.g. wss://YOUR_HOST:8151/ws/skydive-native")
    ap.add_argument("--invite-code", default="", help="Optional per-tester invite code to pre-bake into .env")
    ap.add_argument("--label", default="", help="Optional suffix label for personalized package (e.g. alice)")
    ap.add_argument("--format", choices=("zip", "exe", "both"), default="exe", help="Output format: exe / zip / both (default exe)")
    ap.add_argument("--version", default="0.8.5", help="Installer display version (default 0.8.5)")
    ap.add_argument("--cert-sha256", default="", help="Optional server TLS certificate SHA-256 pin (64 hex chars)")
    ap.add_argument("--install-threads", type=int, default=16, help="Parallel decompression threads in Windows Setup EXE (default 16)")
    ap.add_argument("--iscc-path", default="", help="Explicit path to Inno Setup ISCC.exe")
    ap.add_argument("--models-dir", default="", help="Directory containing pre-downloaded ONNX edge models")
    ap.add_argument("--ffmpeg-path", default="", help="Explicit path to ffmpeg.exe to bundle")
    ap.add_argument("--no-models", action="store_true", help="Skip bundling ONNX edge models")
    ap.add_argument("--no-ffmpeg", action="store_true", help="Skip bundling ffmpeg.exe")
    ap.add_argument("--max-lanes", type=int, default=8, help="Default max parallel lanes in packaged .env (default 8)")
    ap.add_argument("--python-version", default=DEFAULT_PY_VER, help=f"Embeddable Python version (default {DEFAULT_PY_VER})")
    ap.add_argument("--pip-index-url", default="", help="Optional PyPI mirror URL (e.g. Tsinghua/Aliyun)")
    ap.add_argument("--output", default="", help="Explicit output ZIP path")
    ap.add_argument("--output-exe", default="", help="Explicit output Setup EXE path")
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
        fmt=args.format,
        app_version=args.version,
        install_threads=args.install_threads,
        iscc_path=args.iscc_path,
        output_zip=Path(args.output) if args.output else None,
        output_exe=Path(args.output_exe) if args.output_exe else None,
        cert_sha256=args.cert_sha256,
        keep_dir=args.keep_dir,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
