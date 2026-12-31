#!/usr/bin/env python3
"""Generate isolated, deterministic Windows Terminal demo screenshots for rvm-windows.

Runs the real bin/rvm.exe against a temporary RVM_HOME/RVM_ROOT, read-only Ruby
version fixtures, and a local HTTP server serving scripts/demo/archives.html.
Never modifies the real user profile, ~/.rvm.json, or C:\\ProgramData\\rvm.
"""

from __future__ import annotations

import argparse
import functools
import http.server
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from typing import Callable

from PIL import Image, ImageDraw, ImageFont

WIDTH = 1440
HEIGHT = 900
TAB_BAR_H = 44
PAD_X = 28
PAD_Y = 20

# Colors matching Windows Terminal Dark + magynhard.com aesthetic
BG_CHROME = (27, 30, 36)       # #1b1e24
BG_VIEWPORT = (12, 14, 18)     # #0c0e12
BORDER_CHROME = (43, 48, 58)   # #2b303a
FG_DEFAULT = (226, 232, 240)   # #e2e8f0
FG_MUTED = (148, 163, 184)     # #94a3b8
FG_PROMPT = (203, 213, 225)    # #cbd5e1
FG_CMD_VERB = (252, 204, 78)   # #fccc4e
FG_CMD_FLAG = (147, 197, 253)  # #93c5fd
FG_CURSOR = (226, 232, 240)    # #e2e8f0
SCROLL_THUMB = (63, 70, 84)    # #3f4654

ANSI_COLORS: dict[int, tuple[int, int, int]] = {
    30: (71, 85, 105),     # black
    31: (248, 113, 113),   # red
    32: (61, 214, 140),    # green
    33: (245, 197, 66),    # yellow
    34: (88, 180, 255),    # blue
    35: (192, 132, 252),   # magenta
    36: (34, 211, 238),    # cyan
    37: (201, 209, 217),   # light_gray
    90: (139, 148, 158),   # dark_gray
    91: (255, 95, 109),    # light_red
    92: (94, 242, 168),    # light_green
    93: (253, 224, 71),    # light_yellow
    94: (88, 180, 255),    # light_blue (primary)
    95: (232, 121, 249),   # light_magenta
    96: (103, 232, 249),   # light_cyan
    97: (248, 250, 252),   # white
}

ANSI_RE = re.compile(r"\x1b\[([0-9;]*)m")

DEMO_RUBIES: dict[str, str] = {
    "ruby-3.4.5": "ruby 3.4.5 (2025-07-16 revision 20cda200d3) +PRISM [x64-mingw-ucrt]",
    "ruby-3.3.9": "ruby 3.3.9 (2025-07-24 revision f5c772fc7c) [x64-mingw-ucrt]",
    "ruby-3.2.6": "ruby 3.2.6 (2024-10-30 revision 63aeb018eb) [x64-mingw-ucrt]",
    "ruby-3.1.5": "ruby 3.1.5 (2024-04-23 revision 1945f8dc00) [x64-mingw-ucrt]",
}

Span = tuple[str, tuple[int, int, int], bool]  # (text, rgb, bold)
Line = list[Span]


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args) -> None:  # noqa: A002
        pass


def is_emoji(ch: str) -> bool:
    cp = ord(ch)
    return (0x1F300 <= cp <= 0x1FAFF) or (0x2600 <= cp <= 0x26FF) or (0x2700 <= cp <= 0x27BF)


def load_mono_font(size: int, bold: bool) -> ImageFont.FreeTypeFont:
    cascadia = Path(r"C:\Windows\Fonts\CascadiaMono.ttf")
    if cascadia.is_file():
        font = ImageFont.truetype(str(cascadia), size)
        try:
            font.set_variation_by_name("Bold" if bold else "Regular")
        except Exception:
            pass
        return font
    fallback = Path(r"C:\Windows\Fonts\consolab.ttf" if bold else r"C:\Windows\Fonts\consola.ttf")
    return ImageFont.truetype(str(fallback), size)


def load_ui_font(size: int, semibold: bool = False) -> ImageFont.FreeTypeFont:
    candidates = [
        r"C:\Windows\Fonts\seguisb.ttf" if semibold else r"C:\Windows\Fonts\segoeui.ttf",
        r"C:\Windows\Fonts\segoeui.ttf",
    ]
    for path in candidates:
        if Path(path).is_file():
            return ImageFont.truetype(path, size)
    return load_mono_font(size, bold=semibold)


def load_emoji_font(size: int) -> ImageFont.FreeTypeFont | None:
    emj = Path(r"C:\Windows\Fonts\seguiemj.ttf")
    if emj.is_file():
        return ImageFont.truetype(str(emj), size)
    return None


def parse_ansi_lines(text: str) -> list[Line]:
    text = text.replace("\r\n", "\n").replace("\r", "")
    lines: list[Line] = []
    cur_line: Line = []
    fg = FG_DEFAULT
    bold = False
    pos = 0

    def push_text(chunk: str) -> None:
        nonlocal cur_line
        parts = chunk.split("\n")
        for idx, part in enumerate(parts):
            if part:
                cur_line.append((part, fg, bold))
            if idx < len(parts) - 1:
                lines.append(cur_line)
                cur_line = []

    for match in ANSI_RE.finditer(text):
        if match.start() > pos:
            push_text(text[pos : match.start()])
        codes_raw = match.group(1)
        codes = [int(c) if c else 0 for c in codes_raw.split(";")] if codes_raw else [0]
        for code in codes:
            if code == 0:
                fg = FG_DEFAULT
                bold = False
            elif code == 1:
                bold = True
            elif code == 22:
                bold = False
            elif code == 39:
                fg = FG_DEFAULT
            elif code in ANSI_COLORS:
                fg = ANSI_COLORS[code]
        pos = match.end()

    if pos < len(text):
        push_text(text[pos:])
    if cur_line or (text and not text.endswith("\n")):
        lines.append(cur_line)
    return lines


def prompt_line(cwd_label: str, command: str = "") -> Line:
    spans: Line = [(f"PS {cwd_label}> ", FG_PROMPT, False)]
    if not command:
        return spans
    tokens = command.split(" ")
    for i, tok in enumerate(tokens):
        prefix = " " if i > 0 else ""
        if i == 0:
            spans.append((prefix + tok, FG_CMD_VERB, False))
        elif tok.startswith("-"):
            spans.append((prefix + tok, FG_CMD_FLAG, False))
        else:
            spans.append((prefix + tok, FG_DEFAULT, False))
    return spans


def sanitize_output(text: str, mapping: list[tuple[Path, str]]) -> str:
    # Replace longest prefixes first across \, JSON-escaped \\, and / forms, keeping separator style.
    result = text
    for src_path, dst in sorted(mapping, key=lambda item: len(str(item[0])), reverse=True):
        raw = str(src_path)
        variants = [
            (raw, dst),
            (raw.replace("\\", "\\\\"), dst.replace("\\", "\\\\")),
            (raw.replace("\\", "/"), dst.replace("\\", "/")),
        ]
        seen: set[str] = set()
        for variant, target in variants:
            if variant in seen:
                continue
            seen.add(variant)
            result = re.sub(re.escape(variant), lambda _m, t=target: t, result, flags=re.IGNORECASE)
    return result


def wrap_line(line: Line, max_cols: int) -> list[Line]:
    # Flatten to styled characters while stripping variation selector 0xFE0F.
    chars: list[tuple[str, tuple[int, int, int], bool]] = []
    for text, color, bold in line:
        for ch in text:
            if ord(ch) == 0xFE0F:
                continue
            chars.append((ch, color, bold))

    if len(chars) <= max_cols or max_cols <= 8:
        return [line]

    # Measure leading indentation for soft-wrapped continuation.
    wrapped: list[Line] = []
    idx = 0
    while idx < len(chars):
        end = min(idx + max_cols, len(chars))
        if end < len(chars):
            # Prefer breaking on a space in the second half of the line.
            split = -1
            for j in range(end, idx + max_cols // 2, -1):
                if chars[j - 1][0] == " ":
                    split = j
                    break
            if split != -1:
                end = split
        segment = chars[idx:end]
        if end < len(chars):
            while segment and segment[-1][0] == " ":
                segment = segment[:-1]
        wrapped.append(collapse_chars(segment))
        idx = end
        while idx < len(chars) and chars[idx][0] == " " and end < len(chars):
            idx += 1
    return wrapped


def collapse_chars(chars: list[tuple[str, tuple[int, int, int], bool]]) -> Line:
    if not chars:
        return []
    spans: Line = []
    buf = [chars[0][0]]
    cur_color = chars[0][1]
    cur_bold = chars[0][2]
    for ch, color, bold in chars[1:]:
        if color == cur_color and bold == cur_bold:
            buf.append(ch)
        else:
            spans.append(("".join(buf), cur_color, cur_bold))
            buf = [ch]
            cur_color = color
            cur_bold = bold
    spans.append(("".join(buf), cur_color, cur_bold))
    return spans


def draw_chrome(img: Image.Image, tab_title: str) -> None:
    draw = ImageDraw.Draw(img)
    # Tab bar background
    draw.rectangle((0, 0, WIDTH, TAB_BAR_H - 1), fill=BG_CHROME)
    draw.line((0, TAB_BAR_H - 1, WIDTH, TAB_BAR_H - 1), fill=BORDER_CHROME, width=1)

    # Active tab (rounded top merging cleanly into viewport)
    tab_x0, tab_y0, tab_x1, tab_y1 = 10, 8, 360, TAB_BAR_H
    draw.rounded_rectangle(
        (tab_x0, tab_y0, tab_x1, tab_y1 + 10),
        radius=8,
        fill=BG_VIEWPORT,
        outline=BORDER_CHROME,
        width=1,
    )
    # Erase bottom edge of tab outline so it opens into viewport
    draw.rectangle((tab_x0 + 1, TAB_BAR_H - 1, tab_x1 - 1, TAB_BAR_H + 10), fill=BG_VIEWPORT)

    # Small crisp PowerShell badge inside tab
    icon_x, icon_y, icon_w, icon_h = tab_x0 + 14, tab_y0 + 10, 20, 16
    draw.rounded_rectangle((icon_x, icon_y, icon_x + icon_w, icon_y + icon_h), radius=3, fill=(37, 99, 235))
    # White >_ glyph
    draw.line((icon_x + 4, icon_y + 4, icon_x + 8, icon_y + 8), fill=(248, 250, 252), width=2)
    draw.line((icon_x + 8, icon_y + 8, icon_x + 4, icon_y + 12), fill=(248, 250, 252), width=2)
    draw.line((icon_x + 11, icon_y + 11, icon_x + 16, icon_y + 11), fill=(248, 250, 252), width=2)

    # Tab title
    ui_font = load_ui_font(14, semibold=True)
    draw.text((icon_x + icon_w + 10, tab_y0 + 9), tab_title, font=ui_font, fill=(241, 245, 249))

    # Tab close x
    cx, cy = tab_x1 - 20, tab_y0 + 18
    draw.line((cx - 4, cy - 4, cx + 4, cy + 4), fill=FG_MUTED, width=1)
    draw.line((cx + 4, cy - 4, cx - 4, cy + 4), fill=FG_MUTED, width=1)

    # '+' new tab button
    px, py = tab_x1 + 22, tab_y0 + 18
    draw.line((px - 5, py, px + 5, py), fill=FG_MUTED, width=2)
    draw.line((px, py - 5, px, py + 5), fill=FG_MUTED, width=2)

    # Subtle separator + chevron dropdown
    draw.line((tab_x1 + 42, tab_y0 + 10, tab_x1 + 42, tab_y0 + 26), fill=BORDER_CHROME, width=1)
    chx, chy = tab_x1 + 60, tab_y0 + 18
    draw.line((chx - 4, chy - 2, chx, chy + 2), fill=FG_MUTED, width=2)
    draw.line((chx, chy + 2, chx + 4, chy - 2), fill=FG_MUTED, width=2)

    # Windows caption buttons (Minimize, Maximize, Close)
    btn_w = 46
    mid_y = TAB_BAR_H // 2

    # Minimize
    min_x = WIDTH - btn_w * 3 + btn_w // 2
    draw.line((min_x - 5, mid_y, min_x + 5, mid_y), fill=(203, 213, 225), width=1)

    # Maximize
    max_x = WIDTH - btn_w * 2 + btn_w // 2
    draw.rectangle((max_x - 5, mid_y - 5, max_x + 5, mid_y + 5), outline=(203, 213, 225), width=1)

    # Close
    cls_x = WIDTH - btn_w + btn_w // 2
    draw.line((cls_x - 5, mid_y - 5, cls_x + 5, mid_y + 5), fill=(203, 213, 225), width=1)
    draw.line((cls_x + 5, mid_y - 5, cls_x - 5, mid_y + 5), fill=(203, 213, 225), width=1)


def render_terminal_png(
    lines: list[Line],
    tab_title: str,
    output_path: Path,
    font_size: int = 20,
    line_factor: float = 1.32,
    trailing_cursor: bool = True,
) -> None:
    img = Image.new("RGBA", (WIDTH, HEIGHT), (*BG_VIEWPORT, 255))
    draw = ImageDraw.Draw(img)

    mono_reg = load_mono_font(font_size, bold=False)
    mono_bold = load_mono_font(font_size, bold=True)
    emoji_font = load_emoji_font(font_size)

    char_w = mono_reg.getlength("M")
    line_h = round(font_size * line_factor)
    ascent, _descent = mono_reg.getmetrics()
    text_offset_y = max(0, (line_h - int(font_size * 1.15)) // 2)

    usable_w = WIDTH - PAD_X * 2 - 14
    max_cols = int(usable_w // char_w)
    usable_h = HEIGHT - TAB_BAR_H - PAD_Y * 2
    max_rows = usable_h // line_h

    # Wrap lines while preserving ANSI styles.
    wrapped_lines: list[Line] = []
    for line in lines:
        wrapped_lines.extend(wrap_line(line, max_cols))

    has_overflow = len(wrapped_lines) > max_rows
    visible_lines = wrapped_lines[:max_rows] if has_overflow else wrapped_lines

    draw_chrome(img, tab_title)

    y = TAB_BAR_H + PAD_Y
    for row_idx, line in enumerate(visible_lines):
        x = float(PAD_X)
        for text, color, bold in line:
            font = mono_bold if bold else mono_reg
            # Split into contiguous emoji vs non-emoji runs.
            idx = 0
            while idx < len(text):
                ch = text[idx]
                if ord(ch) == 0xFE0F:
                    idx += 1
                    continue
                emj = is_emoji(ch) and emoji_font is not None
                j = idx + 1
                while j < len(text):
                    cj = text[j]
                    if ord(cj) == 0xFE0F:
                        break
                    if (is_emoji(cj) and emoji_font is not None) != emj:
                        break
                    j += 1
                run = text[idx:j]
                if emj and emoji_font is not None:
                    emj_y = y + text_offset_y + max(0, (ascent - font_size) // 2)
                    draw.text((int(round(x)), emj_y), run, font=emoji_font, embedded_color=True)
                    x += char_w * 2 * len(run)
                else:
                    draw.text((x, y + text_offset_y), run, font=font, fill=(*color, 255))
                    x += char_w * len(run)
                idx = j
        if trailing_cursor and not has_overflow and row_idx == len(visible_lines) - 1:
            cursor_x = int(round(x))
            cursor_y = y + max(2, (line_h - int(font_size * 1.05)) // 2)
            draw.rectangle(
                (cursor_x, cursor_y, cursor_x + max(2, int(round(char_w))), cursor_y + int(font_size * 1.05)),
                fill=(*FG_CURSOR, 255),
            )
        y += line_h

    if has_overflow:
        track_top = TAB_BAR_H + 8
        track_bottom = HEIGHT - 8
        track_h = track_bottom - track_top
        thumb_h = max(36, int(track_h * (max_rows / len(wrapped_lines))))
        thumb_x0 = WIDTH - 10
        thumb_x1 = WIDTH - 4
        draw.rounded_rectangle(
            (thumb_x0, track_top, thumb_x1, track_top + thumb_h),
            radius=3,
            fill=(*SCROLL_THUMB, 255),
        )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    img.convert("RGB").save(output_path, format="PNG", optimize=True)


class DemoSandbox:
    def __init__(self, repo_root: Path, rvm_exe: Path, tmp_root: Path, archives_url: str) -> None:
        self.repo_root = repo_root
        self.tmp_root = tmp_root
        self.archives_url = archives_url

        self.home_dir = tmp_root / "home"
        self.data_dir = tmp_root / "rvm"
        self.app_dir = tmp_root / "app"
        self.dev_dir = tmp_root / "dev"
        self.storefront_dir = self.dev_dir / "storefront-api"
        self.legacy_dir = self.dev_dir / "legacy-billing"
        self.session_name = "demo-session"
        self.app_exe = self.app_dir / "bin" / "rvm.exe"

        self.path_map = [
            (self.app_dir, r"C:\Users\dev\AppData\Local\Programs\rvm-windows"),
            (self.home_dir, r"C:\Users\dev"),
            (self.data_dir, r"C:\ProgramData\rvm"),
            (self.dev_dir, r"C:\dev"),
        ]
        # Also register resolved/long paths in case tempfile used an 8.3 short name (e.g. MATTHU~1).
        for src_path, dst in list(self.path_map):
            resolved = src_path.resolve()
            if str(resolved).lower() != str(src_path).lower():
                self.path_map.append((resolved, dst))

        self._setup(rvm_exe)

    def _setup(self, rvm_exe: Path) -> None:
        self.home_dir.mkdir(parents=True, exist_ok=True)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        (self.app_dir / "bin").mkdir(parents=True, exist_ok=True)
        self.storefront_dir.mkdir(parents=True, exist_ok=True)
        self.legacy_dir.mkdir(parents=True, exist_ok=True)

        # Copy rvm.exe, launchers, templates, and tools into isolated RVM_ROOT.
        shutil.copy2(rvm_exe, self.app_exe)
        for name in ("rvm.cmd", "rvm.ps1"):
            src = self.repo_root / name
            if src.is_file():
                shutil.copy2(src, self.app_dir / name)
        shutil.copytree(self.repo_root / "src" / "templates", self.app_dir / "src" / "templates")
        shutil.copytree(self.repo_root / "src" / "tools", self.app_dir / "src" / "tools")

        # Compile read-only Ruby version stand-in fixture statically once (so stripped PATH needs no runtime DLLs).
        fixture_src = self.repo_root / "scripts" / "demo" / "ruby_demo_fixture.cr"
        fixture_exe = self.tmp_root / "ruby-demo.exe"
        proc = subprocess.run(
            ["crystal", "build", str(fixture_src), "--static", "--no-debug", "-o", str(fixture_exe)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if proc.returncode != 0:
            raise RuntimeError(f"Failed to compile ruby_demo_fixture.cr:\n{proc.stderr or proc.stdout}")

        envs: dict[str, str] = {}
        for ver, banner in DEMO_RUBIES.items():
            ver_bin = self.data_dir / ver / "bin"
            ver_bin.mkdir(parents=True, exist_ok=True)
            shutil.copy2(fixture_exe, ver_bin / "ruby.exe")
            (ver_bin / "ruby-version.txt").write_text(banner + "\n", encoding="utf-8")
            envs[ver] = str(self.data_dir / ver).replace("\\", "/")

        config = {
            "default": "ruby-3.4.5",
            "rvm_data_dir": str(self.data_dir).replace("\\", "/"),
            "proxy": {
                "hostname": "",
                "enabled": False,
            },
            "envs": envs,
        }
        (self.home_dir / ".rvm.json").write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")

        # Seed demo project directories for automatic switching.
        (self.storefront_dir / ".ruby-version").write_text("3.3.9\n", encoding="utf-8")
        (self.legacy_dir / "Gemfile").write_text(
            'source "https://rubygems.org"\n'
            'ruby "3.2.6"\n'
            'gem "rails", "~> 7.1"\n',
            encoding="utf-8",
        )

        # Warm up clean_sessions (writes last_run_boot_time) and generate real wrappers.
        self.run_rvm(["version"])
        self.run_rvm(["use", "3.4.5"])

    def _env(self) -> dict[str, str]:
        env = os.environ.copy()
        wrapper_dir = self.data_dir / "wrapper"
        system_root = env.get("SystemRoot", r"C:\Windows")
        env["RVM_HOME"] = str(self.home_dir)
        env["RVM_ROOT"] = str(self.app_dir)
        env["RVM_SESSION"] = self.session_name
        env["RVM_ARCHIVES_URL"] = self.archives_url
        env["FORCE_COLOR"] = "1"
        env.pop("NO_COLOR", None)
        env.pop("MSYS2_PATH", None)
        env["PATH"] = ";".join([
            str(wrapper_dir),
            str(self.app_dir),
            str(Path(system_root) / "System32"),
            system_root,
        ])
        return env

    def reset_state(self, version: str = "ruby-3.4.5") -> None:
        session_file = self.home_dir / ".rvm" / "sessions" / self.session_name
        session_file.parent.mkdir(parents=True, exist_ok=True)
        session_file.write_text(version, encoding="utf-8")

        cfg_path = self.home_dir / ".rvm.json"
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        cfg["default"] = "ruby-3.4.5"
        cfg["proxy"] = {"hostname": "", "enabled": False}
        cfg_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")

    def run_rvm(self, args: list[str], cwd: Path | None = None) -> str:
        proc = subprocess.run(
            [str(self.app_exe), *args],
            cwd=str(cwd or self.dev_dir),
            env=self._env(),
            capture_output=True,
            encoding="utf-8",
            errors="replace",
        )
        if proc.returncode != 0:
            raise RuntimeError(f"rvm {' '.join(args)} failed ({proc.returncode}):\n{proc.stdout}\n{proc.stderr}")
        return sanitize_output(proc.stdout, self.path_map)

    def run_wrapped_ruby_version(self, cwd: Path) -> str:
        proc = subprocess.run(
            [str(self.app_exe), "--internal-wrapper", "runner", str(cwd), "ruby"],
            cwd=str(cwd),
            env=self._env(),
            capture_output=True,
            encoding="utf-8",
            errors="replace",
        )
        if proc.returncode != 0:
            raise RuntimeError(f"wrapper runner failed ({proc.returncode}):\n{proc.stdout}\n{proc.stderr}")
        ruby_path = proc.stdout.strip().strip('"')
        ver_proc = subprocess.run(
            [ruby_path, "--version"],
            cwd=str(cwd),
            env=self._env(),
            capture_output=True,
            encoding="utf-8",
            errors="replace",
        )
        if ver_proc.returncode != 0:
            raise RuntimeError(f"{ruby_path} --version failed ({ver_proc.returncode}):\n{ver_proc.stderr}")
        return sanitize_output(ver_proc.stdout, self.path_map)


def build_scenes(sb: DemoSandbox) -> list[tuple[str, Callable[[], tuple[str, list[Line], int, float, bool]]]]:
    def scene_01() -> tuple[str, list[Line], int, float, bool]:
        sb.reset_state("ruby-3.4.5")
        lines: list[Line] = []
        lines.append(prompt_line(r"C:\dev", "rvm list"))
        lines.extend(parse_ansi_lines(sb.run_rvm(["list"])))
        lines.append([])
        lines.append(prompt_line(r"C:\dev", "rvm use 3.3"))
        lines.extend(parse_ansi_lines(sb.run_rvm(["use", "3.3"])))
        lines.append([])
        lines.append(prompt_line(r"C:\dev", "ruby -v"))
        lines.extend(parse_ansi_lines(sb.run_wrapped_ruby_version(sb.dev_dir)))
        lines.append([])
        lines.append(prompt_line(r"C:\dev", "rvm list"))
        lines.extend(parse_ansi_lines(sb.run_rvm(["list"])))
        lines.append([])
        lines.append(prompt_line(r"C:\dev"))
        return ("Windows PowerShell — rvm-windows", lines, 21, 1.32, True)

    def scene_02() -> tuple[str, list[Line], int, float, bool]:
        sb.reset_state("ruby-3.4.5")
        lines: list[Line] = []
        lines.append(prompt_line(r"C:\dev", "ruby -v"))
        lines.extend(parse_ansi_lines(sb.run_wrapped_ruby_version(sb.dev_dir)))
        lines.append([])
        lines.append(prompt_line(r"C:\dev", r"cd .\storefront-api"))
        lines.append(prompt_line(r"C:\dev\storefront-api", r"Get-Content .\.ruby-version"))
        lines.extend(parse_ansi_lines((sb.storefront_dir / ".ruby-version").read_text(encoding="utf-8")))
        lines.append(prompt_line(r"C:\dev\storefront-api", "ruby -v"))
        lines.extend(parse_ansi_lines(sb.run_wrapped_ruby_version(sb.storefront_dir)))
        lines.append([])
        lines.append(prompt_line(r"C:\dev\storefront-api", r"cd ..\legacy-billing"))
        lines.append(prompt_line(r"C:\dev\legacy-billing", r"Get-Content .\Gemfile"))
        lines.extend(parse_ansi_lines((sb.legacy_dir / "Gemfile").read_text(encoding="utf-8")))
        lines.append(prompt_line(r"C:\dev\legacy-billing", "ruby -v"))
        lines.extend(parse_ansi_lines(sb.run_wrapped_ruby_version(sb.legacy_dir)))
        lines.append([])
        lines.append(prompt_line(r"C:\dev\legacy-billing", "cd .."))
        lines.append(prompt_line(r"C:\dev", "ruby -v"))
        lines.extend(parse_ansi_lines(sb.run_wrapped_ruby_version(sb.dev_dir)))
        lines.append([])
        lines.append(prompt_line(r"C:\dev"))
        return (r"Windows PowerShell — C:\dev", lines, 20, 1.38, True)

    def scene_03() -> tuple[str, list[Line], int, float, bool]:
        sb.reset_state("ruby-3.4.5")
        lines: list[Line] = []
        lines.append(prompt_line(r"C:\dev", "rvm list known"))
        lines.extend(parse_ansi_lines(sb.run_rvm(["list", "known"]).lstrip("\n")))
        lines.append([])
        lines.append(prompt_line(r"C:\dev", "rvm list upgrades"))
        lines.extend(parse_ansi_lines(sb.run_rvm(["list", "upgrades"])))
        lines.append([])
        lines.append(prompt_line(r"C:\dev"))
        return ("Windows PowerShell — rvm list", lines, 20, 1.32, True)

    def scene_04() -> tuple[str, list[Line], int, float, bool]:
        sb.reset_state("ruby-3.4.5")
        lines: list[Line] = []
        lines.append(prompt_line(r"C:\dev", "rvm list verbose"))
        lines.extend(parse_ansi_lines(sb.run_rvm(["list", "verbose"])))
        lines.append([])
        lines.append(prompt_line(r"C:\dev", "rvm info"))
        lines.extend(parse_ansi_lines(sb.run_rvm(["info"]).lstrip("\n")))
        lines.append([])
        lines.append(prompt_line(r"C:\dev"))
        return ("Windows PowerShell — rvm info", lines, 16, 1.25, True)

    def scene_05() -> tuple[str, list[Line], int, float, bool]:
        sb.reset_state("ruby-3.4.5")
        lines: list[Line] = []
        lines.append(prompt_line(r"C:\dev", "rvm config"))
        lines.extend(parse_ansi_lines(sb.run_rvm(["config"])))
        lines.append([])
        lines.append(prompt_line(r"C:\dev", "rvm config proxy http://proxy.corp.local:8080"))
        lines.extend(parse_ansi_lines(sb.run_rvm(["config", "proxy", "http://proxy.corp.local:8080"])))
        lines.append([])
        lines.append(prompt_line(r"C:\dev", "rvm config proxy disable"))
        lines.extend(parse_ansi_lines(sb.run_rvm(["config", "proxy", "disable"])))
        lines.append([])
        lines.append(prompt_line(r"C:\dev"))
        return ("Windows PowerShell — rvm config", lines, 19, 1.30, True)

    def scene_06() -> tuple[str, list[Line], int, float, bool]:
        sb.reset_state("ruby-3.4.5")
        lines: list[Line] = []
        lines.append(prompt_line(r"C:\dev", "rvm help"))
        lines.extend(parse_ansi_lines(sb.run_rvm(["help"]).lstrip("\n")))
        return ("Windows PowerShell — rvm help", lines, 15, 1.22, False)

    return [
        ("01-list-and-use", scene_01),
        ("02-autoswitch-projects", scene_02),
        ("03-known-and-upgrades", scene_03),
        ("04-verbose-and-info", scene_04),
        ("05-config-and-proxy", scene_05),
        ("06-help-and-logo", scene_06),
    ]


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate isolated demo screenshots for rvm-windows.")
    repo_root = Path(__file__).resolve().parent.parent
    parser.add_argument("--output", type=Path, default=repo_root / "tmp" / "screenshots")
    parser.add_argument("--executable", type=Path, default=repo_root / "bin" / "rvm.exe")
    parser.add_argument("--scenes", type=str, default="", help="Comma-separated scene ids to generate.")
    parser.add_argument("--build", action="store_true", help="Rebuild bin/rvm.exe via scripts/build.cr first.")
    args = parser.parse_args()

    if args.build:
        subprocess.run(["crystal", "run", "scripts/build.cr"], cwd=str(repo_root), check=True)

    rvm_exe = args.executable.resolve()
    if not rvm_exe.is_file():
        print(f"ERROR: rvm executable not found at {rvm_exe}. Run with --build or crystal run scripts/build.cr.", file=sys.stderr)
        return 1

    demo_dir = repo_root / "scripts" / "demo"
    handler = functools.partial(QuietHandler, directory=str(demo_dir))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    archives_url = f"http://127.0.0.1:{port}/archives.html"

    selected = {item.strip() for item in args.scenes.split(",") if item.strip()}
    try:
        with tempfile.TemporaryDirectory(prefix="rvm-demo-") as tmp:
            sb = DemoSandbox(repo_root, rvm_exe, Path(tmp), archives_url)
            out_dir = args.output.resolve()
            out_dir.mkdir(parents=True, exist_ok=True)
            generated = 0
            for scene_id, builder in build_scenes(sb):
                if selected and scene_id not in selected:
                    continue
                tab_title, lines, font_size, line_factor, cursor = builder()
                out_path = out_dir / f"{scene_id}.png"
                render_terminal_png(lines, tab_title, out_path, font_size=font_size, line_factor=line_factor, trailing_cursor=cursor)
                print(f"Generated {out_path} ({out_path.stat().st_size} bytes)")
                generated += 1
            if generated == 0:
                print(f"ERROR: No scenes matched filter: {args.scenes}", file=sys.stderr)
                return 1
    finally:
        server.shutdown()
        server.server_close()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
