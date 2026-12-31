"""Windows native WinRT OCR screen-text grounding (zero extra pip/model dependencies).

Provides:
  - Persistent background PowerShell/WinRT OcrEngine worker (zh-Hans-CN + en-US built into Windows 10/11).
  - Gap-aware horizontal token grouping so navigation bars split into distinct clickable button anchors.
  - Exact / substring word-span bounding-box matching for `click_text(...)`, returning exact pixel center.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import threading
import time
import unicodedata
from pathlib import Path
from typing import Any

# Persistent WinRT OCR stdin/stdout server script (PowerShell 5.1 compatible).
# Reads an image file path per stdin line, outputs one UTF-8 JSON line:
#   {"ok":true,"w":1920,"h":1080,"lines":[{"text":"...","words":[{"t":"...","x":0,"y":0,"w":10,"h":10},...]}]}
_PS_OCR_WORKER = r"""
$ErrorActionPreference = 'Stop'
[Console]::InputEncoding = [System.Text.Encoding]::UTF8
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Add-Type -AssemblyName System.Runtime.WindowsRuntime
[Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime] | Out-Null
[Windows.Graphics.Imaging.BitmapDecoder, Windows.Foundation, ContentType=WindowsRuntime] | Out-Null
[Windows.Storage.StorageFile, Windows.Foundation, ContentType=WindowsRuntime] | Out-Null
[Windows.Storage.FileAccessMode, Windows.Foundation, ContentType=WindowsRuntime] | Out-Null
$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
})[0]
function Await-Op($op, $resultType) {
    $t = $asTaskGeneric.MakeGenericMethod($resultType).Invoke($null, @($op))
    $t.Wait()
    return $t.Result
}
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
if ($null -eq $engine) {
    $langs = @([Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages)
    if ($langs.Count -gt 0) {
        $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($langs[0])
    }
}
[Console]::Out.WriteLine('{"ready":true}')
[Console]::Out.Flush()

while ($true) {
    $path = [Console]::In.ReadLine()
    if ($null -eq $path) { break }
    $path = $path.Trim()
    if (-not $path) { continue }
    if ($path -eq '__EXIT__') { break }
    try {
        $rawBytes = [System.IO.File]::ReadAllBytes($path)
        $ms = New-Object System.IO.MemoryStream(,$rawBytes)
        $stream = [System.IO.WindowsRuntimeStreamExtensions]::AsRandomAccessStream($ms)
        $dec = Await-Op ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
        $sbmp = Await-Op ($dec.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
        $res = Await-Op ($engine.RecognizeAsync($sbmp)) ([Windows.Media.Ocr.OcrResult])
        $wPx = [int]$sbmp.PixelWidth
        $hPx = [int]$sbmp.PixelHeight
        $sbmp.Dispose()
        $stream.Dispose()
        $ms.Dispose()
        $sb = New-Object System.Text.StringBuilder
        [void]$sb.Append('OK|').Append($wPx).Append('|').Append($hPx)
        foreach ($line in @($res.Lines)) {
            if ($null -eq $line) { continue }
            $first = $true
            foreach ($w in @($line.Words)) {
                if ($null -eq $w) { continue }
                $r = $w.BoundingRect
                $txt = ([string]$w.Text) -replace '[\r\n\t|]', ' '
                if ($first) { [void]$sb.Append("`nL"); $first = $false }
                [void]$sb.Append("`t").Append([int][Math]::Round($r.X)).Append(',').Append([int][Math]::Round($r.Y)).Append(',').Append([int][Math]::Round($r.Width)).Append(',').Append([int][Math]::Round($r.Height)).Append(',').Append($txt)
            }
        }
        [void]$sb.Append("`nEND")
        [Console]::Out.WriteLine($sb.ToString())
        [Console]::Out.Flush()
    } catch {
        [Console]::Out.WriteLine("ERR|$($_.Exception.Message -replace '[\r\n]', ' ')")
        [Console]::Out.WriteLine("END")
        [Console]::Out.Flush()
    }
}
"""

_CJK_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf]")


def _norm_ocr_text(text: str) -> str:
    """Normalize OCR text for matching: NFKC, lowercase, strip spaces and punctuation noise."""
    s = unicodedata.normalize("NFKC", text or "").strip().lower()
    s = re.sub(r"[\s·•\-_|:：,，。！!？?\"'“”‘’\[\]()（）【】<>《》]+", "", s)
    return s


def _join_words_readable(words: list[dict[str, Any]]) -> str:
    """Join WinRT OCR words cleanly (no spurious spaces between Chinese characters)."""
    out = ""
    for item in words:
        tok = str(item.get("t", "")).strip()
        if not tok:
            continue
        if not out:
            out = tok
        elif _CJK_RE.search(out[-1]) or _CJK_RE.search(tok[0]):
            out += tok
        else:
            out += " " + tok
    return out


def group_ocr_tokens(
    raw_lines: list[dict[str, Any]],
    img_w: int,
    img_h: int,
    max_tokens: int = 45,
) -> list[dict[str, Any]]:
    """Split OCR lines by visual horizontal gaps into distinct clickable button/label anchors.

    Returns compact dicts in 0..1000 normalized coords:
      {"id": "o1", "t": "Ocr", "n": "自定义游戏", "x": 182, "y": 315, "w": 84, "h": 22}
    """
    if not raw_lines or img_w <= 0 or img_h <= 0:
        return []
    anchors: list[dict[str, Any]] = []
    idx = 0
    for line in raw_lines:
        words = [w for w in (line.get("words") or []) if str(w.get("t", "")).strip()]
        if not words:
            continue
        words.sort(key=lambda w: int(w.get("x", 0)))
        groups: list[list[dict[str, Any]]] = [[words[0]]]
        for w in words[1:]:
            prev = groups[-1][-1]
            prev_right = int(prev.get("x", 0)) + max(1, int(prev.get("w", 1)))
            gap = int(w.get("x", 0)) - prev_right
            avg_h = max(12.0, (int(prev.get("h", 14)) + int(w.get("h", 14))) / 2.0)
            # Split distinct buttons/tabs on the same horizontal row when separated by a clear visual gap.
            if gap > avg_h * 1.45:
                groups.append([w])
            else:
                groups[-1].append(w)

        for grp in groups:
            label = _join_words_readable(grp).strip()
            if not label or len(label) > 36:
                continue
            min_x = min(int(w.get("x", 0)) for w in grp)
            min_y = min(int(w.get("y", 0)) for w in grp)
            max_x = max(int(w.get("x", 0)) + max(1, int(w.get("w", 1))) for w in grp)
            max_y = max(int(w.get("y", 0)) + max(1, int(w.get("h", 1))) for w in grp)
            bw = max_x - min_x
            bh = max_y - min_y
            if bw < 6 or bh < 6:
                continue
            cx = (min_x + max_x) / 2.0
            cy = (min_y + max_y) / 2.0
            idx += 1
            anchors.append({
                "id": f"o{idx}",
                "t": "Ocr",
                "n": label[:32],
                "x": max(0, min(1000, round(cx * 1000 / img_w))),
                "y": max(0, min(1000, round(cy * 1000 / img_h))),
                "w": max(1, round(bw * 1000 / img_w)),
                "h": max(1, round(bh * 1000 / img_h)),
            })
            if len(anchors) >= max_tokens:
                return anchors
    return anchors


def find_text_center(
    raw_lines: list[dict[str, Any]],
    query: str,
    img_w: int,
    img_h: int,
    *,
    occurrence: int = 1,
    fg_rect: tuple[int, int, int, int] | None = None,
    hint_xy: tuple[int, int] | None = None,
) -> tuple[int, int, str] | None:
    """Locate exact pixel center (px, py, matched_label) of `query` across WinRT OCR word spans.

    Matches exact grouped token first, then contiguous word-span substring inside a line
    so clicking '自定义游戏' inside '首页 自定义游戏 天梯' hits ONLY the '自定义游戏' box!
    When `fg_rect` (active window bounds) and/or `hint_xy` (visual target hint) are provided,
    strictly prefers hits inside the active window and closest to `hint_xy`, avoiding accidental
    hits on the Windows taskbar (e.g. taskbar '搜索') when targeting an in-app button/search box.
    """
    q_norm = _norm_ocr_text(query)
    if not q_norm or not raw_lines or img_w <= 0 or img_h <= 0:
        return None
    target_occ = max(1, int(occurrence or 1))
    exact_hits: list[tuple[int, int, str]] = []
    sub_hits: list[tuple[int, int, str]] = []

    for line in raw_lines:
        words = [w for w in (line.get("words") or []) if str(w.get("t", "")).strip()]
        if not words:
            continue
        words.sort(key=lambda w: int(w.get("x", 0)))

        # Build char->word index map over normalized concatenated line words
        norm_chars: list[tuple[str, int]] = []
        for wi, w in enumerate(words):
            wn = _norm_ocr_text(str(w.get("t", "")))
            for ch in wn:
                norm_chars.append((ch, wi))
        line_norm = "".join(c for c, _ in norm_chars)
        if not line_norm:
            continue

        start = 0
        while True:
            pos = line_norm.find(q_norm, start)
            if pos < 0:
                break
            end = pos + len(q_norm) - 1
            w_start = norm_chars[pos][1]
            w_end = norm_chars[end][1]
            span = words[w_start : w_end + 1]
            min_x = min(int(w.get("x", 0)) for w in span)
            min_y = min(int(w.get("y", 0)) for w in span)
            max_x = max(int(w.get("x", 0)) + max(1, int(w.get("w", 1))) for w in span)
            max_y = max(int(w.get("y", 0)) + max(1, int(w.get("h", 1))) for w in span)
            px = max(0, min(img_w - 1, (min_x + max_x) // 2))
            py = max(0, min(img_h - 1, (min_y + max_y) // 2))
            matched = _join_words_readable(span)
            # Exact word-boundary match beats partial word match
            is_exact_span = (_norm_ocr_text(matched) == q_norm)
            if is_exact_span:
                exact_hits.append((px, py, matched))
            else:
                sub_hits.append((px, py, matched))
            start = pos + len(q_norm)

    def _in_rect(pt: tuple[int, int, str], rect: tuple[int, int, int, int]) -> bool:
        l, t, r, b = rect
        return l <= pt[0] <= r and t <= pt[1] <= b

    def _rank(pool: list[tuple[int, int, str]]) -> list[tuple[int, int, str]]:
        if not pool:
            return pool
        if fg_rect is not None:
            inside = [p for p in pool if _in_rect(p, fg_rect)]
            outside = [p for p in pool if not _in_rect(p, fg_rect)]
            # Never hijack bottom OS taskbar when all matches lie in the taskbar strip outside an active app window
            if not inside and hint_xy is not None and _in_rect((hint_xy[0], hint_xy[1], ""), fg_rect):
                outside = [p for p in outside if p[1] < img_h - 64]
            if hint_xy is not None and target_occ == 1:
                hx, hy = hint_xy
                inside.sort(key=lambda p: (p[0] - hx) ** 2 + (p[1] - hy) ** 2)
                outside.sort(key=lambda p: (p[0] - hx) ** 2 + (p[1] - hy) ** 2)
            return inside + outside
        if hint_xy is not None and target_occ == 1:
            hx, hy = hint_xy
            return sorted(pool, key=lambda p: (p[0] - hx) ** 2 + (p[1] - hy) ** 2)
        return pool

    exact_ranked = _rank(exact_hits)
    sub_ranked = _rank(sub_hits)
    candidates = exact_ranked if len(exact_ranked) >= target_occ else (exact_ranked + sub_ranked)
    if not candidates:
        return None
    pick_idx = min(len(candidates) - 1, target_occ - 1)
    return candidates[pick_idx]


class WinScreenOCR:
    """Thread-safe persistent Windows WinRT OCR worker with short frame cache."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._proc: subprocess.Popen[str] | None = None
        self._ready = False
        self._tmp_idx = 0
        self._tmp_bmps = [
            Path(tempfile.gettempdir()) / f"qwendive_ocr_{os.getpid()}_0.bmp",
            Path(tempfile.gettempdir()) / f"qwendive_ocr_{os.getpid()}_1.bmp",
        ]
        self._cache_ts = 0.0
        self._cache_lines: list[dict[str, Any]] = []
        self._cache_size: tuple[int, int] = (0, 0)

    def _ensure_started(self) -> bool:
        if os.name != "nt":
            return False
        if self._proc is not None and self._proc.poll() is None and self._ready:
            return True
        self.close()
        try:
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            self._proc = subprocess.Popen(
                ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", _PS_OCR_WORKER],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=flags,
            )
            # Wait briefly for ready handshake
            deadline = time.monotonic() + 4.0
            while time.monotonic() < deadline:
                line = self._proc.stdout.readline() if self._proc.stdout else ""
                if not line:
                    break
                if '"ready":true' in line:
                    self._ready = True
                    return True
        except Exception:
            self.close()
        return False

    def scan_image(self, pil_im: Any, *, max_age_s: float = 0.8) -> tuple[list[dict[str, Any]], int, int]:
        """Run WinRT OCR on a PIL Image (returns raw lines + width + height)."""
        if os.name != "nt" or pil_im is None:
            return [], 0, 0
        with self._lock:
            now = time.monotonic()
            if max_age_s > 0 and self._cache_lines and (now - self._cache_ts) <= max_age_s:
                return self._cache_lines, self._cache_size[0], self._cache_size[1]
            if not self._ensure_started() or self._proc is None or not self._proc.stdin or not self._proc.stdout:
                return [], 0, 0
            try:
                w, h = pil_im.size
                # Downscale ultra-high-DPI (>1920px) frames to 1920px wide for fast ~150-220ms WinRT OCR,
                # then map coordinates back cleanly to original (w, h).
                ocr_im = pil_im
                if w > 1920:
                    from PIL import Image as _PILImage

                    new_h = max(1, round(h * 1920 / w))
                    ocr_im = pil_im.resize((1920, new_h), _PILImage.Resampling.BILINEAR)
                tmp_path = self._tmp_bmps[self._tmp_idx % 2]
                self._tmp_idx += 1
                ocr_im.save(tmp_path, format="BMP")
                self._proc.stdin.write(str(tmp_path) + "\n")
                self._proc.stdin.flush()
                header = self._proc.stdout.readline()
                if not header:
                    self.close()
                    return [], 0, 0
                header = header.strip()
                lines: list[dict[str, Any]] = []
                ow, oh = ocr_im.size
                ok = header.startswith("OK|")
                if ok:
                    parts = header.split("|")
                    if len(parts) >= 3:
                        ow, oh = int(parts[1]), int(parts[2])
                while True:
                    row = self._proc.stdout.readline()
                    if not row or row.strip() == "END":
                        break
                    if ok and row.startswith("L\t"):
                        words = []
                        for cell in row[2:].rstrip("\r\n").split("\t"):
                            bits = cell.split(",", 4)
                            if len(bits) == 5 and bits[4].strip():
                                words.append({
                                    "x": int(bits[0]), "y": int(bits[1]),
                                    "w": int(bits[2]), "h": int(bits[3]),
                                    "t": bits[4],
                                })
                        if words:
                            lines.append({"text": _join_words_readable(words), "words": words})
                if not ok:
                    return [], w, h
                if ow != w or oh != h:
                    sx, sy = w / max(1, ow), h / max(1, oh)
                    for ln in lines:
                        for wd in ln.get("words") or []:
                            wd["x"] = round(int(wd.get("x", 0)) * sx)
                            wd["y"] = round(int(wd.get("y", 0)) * sy)
                            wd["w"] = max(1, round(int(wd.get("w", 1)) * sx))
                            wd["h"] = max(1, round(int(wd.get("h", 1)) * sy))
                self._cache_ts = time.monotonic()
                self._cache_lines = lines
                self._cache_size = (w, h)
                return lines, w, h
            except Exception:
                self.close()
                return [], 0, 0

    def scan_anchors(self, pil_im: Any, *, max_tokens: int = 40, max_age_s: float = 1.2) -> list[dict[str, Any]]:
        lines, w, h = self.scan_image(pil_im, max_age_s=max_age_s)
        return group_ocr_tokens(lines, w, h, max_tokens=max_tokens)

    def find_text(
        self,
        pil_im: Any,
        query: str,
        *,
        occurrence: int = 1,
        max_age_s: float = 0.4,
        fg_rect: tuple[int, int, int, int] | None = None,
        hint_xy: tuple[int, int] | None = None,
    ) -> tuple[int, int, str] | None:
        lines, w, h = self.scan_image(pil_im, max_age_s=max_age_s)
        return find_text_center(lines, query, w, h, occurrence=occurrence, fg_rect=fg_rect, hint_xy=hint_xy)

    def close(self) -> None:
        if self._proc is not None:
            try:
                if self._proc.stdin:
                    self._proc.stdin.write("__EXIT__\n")
                    self._proc.stdin.flush()
            except Exception:
                pass
            try:
                self._proc.terminate()
            except Exception:
                pass
            self._proc = None
        self._ready = False


WIN_OCR = WinScreenOCR()
