#!/usr/bin/env python3
"""Lua 5.1 / LuaJIT syntax, balance, require, and contract checker for quickselect.koplugin.

Runs `luajit` or `luac` if installed on PATH, and always executes a Python-based
Lua 5.1/LuaJIT tokenizer, block-balance checker, require validator, and plugin
contract verifier so it works cleanly on Windows without Lua installed.
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import List, Tuple

ROOT = Path(__file__).resolve().parent.parent

KOREADER_MODULES = {
    "datastorage",
    "device",
    "dispatcher",
    "ffi",
    "ffi/blitbuffer",
    "ffi/util",
    "gettext",
    "logger",
    "luasettings",
    "ui/bidi",
    "ui/event",
    "ui/font",
    "ui/geometry",
    "ui/size",
    "ui/uimanager",
    "ui/widget/container/framecontainer",
    "ui/widget/container/inputcontainer",
    "ui/widget/container/widgetcontainer",
    "ui/widget/textwidget",
    "util",
}

LOCAL_PLUGIN_MODULES = {"quickselect_engine", "quickselect_overlay"}


def tokenize_lua(source: str, filename: str) -> Tuple[List[Tuple[str, str, int]], List[str]]:
    """Tokenize Lua 5.1 / LuaJIT source and report lexical errors."""
    tokens: List[Tuple[str, str, int]] = []
    errors: List[str] = []
    i = 0
    n = len(source)
    line = 1

    def match_long_bracket(pos: int) -> int | None:
        if pos >= n or source[pos] != "[":
            return None
        j = pos + 1
        while j < n and source[j] == "=":
            j += 1
        if j < n and source[j] == "[":
            return j - pos - 1
        return None

    while i < n:
        ch = source[i]

        if ch == "\n":
            line += 1
            i += 1
            continue

        if ch in " \t\r\f\v":
            i += 1
            continue

        # Comments
        if ch == "-" and i + 1 < n and source[i + 1] == "-":
            i += 2
            eqs = match_long_bracket(i)
            if eqs is not None:
                start_line = line
                i += eqs + 2
                closing = "]" + ("=" * eqs) + "]"
                end_idx = source.find(closing, i)
                if end_idx == -1:
                    errors.append(f"{filename}:{start_line}: unterminated long comment")
                    break
                line += source[i:end_idx].count("\n")
                i = end_idx + len(closing)
            else:
                end_idx = source.find("\n", i)
                i = n if end_idx == -1 else end_idx
            continue

        # Long string literal
        if ch == "[":
            eqs = match_long_bracket(i)
            if eqs is not None:
                start_line = line
                i += eqs + 2
                closing = "]" + ("=" * eqs) + "]"
                end_idx = source.find(closing, i)
                if end_idx == -1:
                    errors.append(f"{filename}:{start_line}: unterminated long string")
                    break
                content = source[i:end_idx]
                line += content.count("\n")
                tokens.append(("STRING", content, start_line))
                i = end_idx + len(closing)
                continue

        # Short string literal
        if ch in ('"', "'"):
            quote = ch
            start_line = line
            i += 1
            buf = []
            closed = False
            while i < n:
                c = source[i]
                if c == "\\":
                    if i + 1 >= n:
                        errors.append(f"{filename}:{start_line}: unfinished escape sequence")
                        break
                    nxt = source[i + 1]
                    if nxt == "u" and i + 2 < n and source[i + 2] == "{":
                        errors.append(
                            f"{filename}:{line}: Lua 5.3 \\u{{...}} escape is not supported in LuaJIT 2.1"
                        )
                    if nxt == "\n":
                        line += 1
                    buf.append(c)
                    buf.append(nxt)
                    i += 2
                    continue
                if c == "\n":
                    errors.append(f"{filename}:{start_line}: unfinished string literal")
                    line += 1
                    i += 1
                    break
                if c == quote:
                    closed = True
                    i += 1
                    break
                buf.append(c)
                i += 1
            if not closed:
                errors.append(f"{filename}:{start_line}: unterminated string literal")
            tokens.append(("STRING", "".join(buf), start_line))
            continue

        # Identifiers / keywords
        if ch.isalpha() or ch == "_":
            start = i
            while i < n and (source[i].isalnum() or source[i] == "_"):
                i += 1
            tokens.append(("IDENT", source[start:i], line))
            continue

        # Numbers
        if ch.isdigit() or (ch == "." and i + 1 < n and source[i + 1].isdigit()):
            start = i
            if source[i : i + 2].lower() == "0x":
                i += 2
                while i < n and source[i] in "0123456789abcdefABCDEF.pP+-":
                    i += 1
            else:
                while i < n and (source[i].isdigit() or source[i] in ".eE"):
                    if source[i] in "eE" and i + 1 < n and source[i + 1] in "+-":
                        i += 2
                    else:
                        i += 1
            while i < n and source[i] in "uUlL":
                i += 1
            tokens.append(("NUMBER", source[start:i], line))
            continue

        # Lua 5.3 operators unsupported in LuaJIT 2.1
        two = source[i : i + 2]
        if two in ("//", "<<", ">>"):
            errors.append(f"{filename}:{line}: Lua 5.3 operator '{two}' is not supported in LuaJIT 2.1")
            tokens.append(("SYM", two, line))
            i += 2
            continue

        three = source[i : i + 3]
        if three == "...":
            tokens.append(("SYM", "...", line))
            i += 3
        elif two in ("==", "~=", "<=", ">=", "..", "::"):
            tokens.append(("SYM", two, line))
            i += 2
        else:
            if ch in ("&", "|"):
                errors.append(f"{filename}:{line}: Lua 5.3 operator '{ch}' is not supported in LuaJIT 2.1")
            tokens.append(("SYM", ch, line))
            i += 1

    return tokens, errors


def check_balance(tokens: List[Tuple[str, str, int]], filename: str) -> List[str]:
    """Verify delimiter balance ((), [], {}) and Lua block keyword balance."""
    errors: List[str] = []
    delim_stack: List[Tuple[str, int]] = []
    block_stack: List[Tuple[str, int]] = []
    matching = {")": "(", "]": "[", "}": "{"}
    awaiting_loop_do = False

    for idx, (kind, val, line) in enumerate(tokens):
        if kind == "SYM":
            if val in ("(", "[", "{"):
                delim_stack.append((val, line))
            elif val in (")", "]", "}"):
                if not delim_stack or delim_stack[-1][0] != matching[val]:
                    errors.append(f"{filename}:{line}: unmatched closing '{val}'")
                else:
                    delim_stack.pop()
            continue

        if kind != "IDENT":
            continue

        if idx > 0 and tokens[idx - 1][0] == "SYM" and tokens[idx - 1][1] in (".", ":"):
            continue

        if val in ("for", "while"):
            block_stack.append((val, line))
            awaiting_loop_do = True
        elif val == "do":
            if awaiting_loop_do:
                awaiting_loop_do = False
            else:
                block_stack.append(("do", line))
        elif val in ("if", "function"):
            block_stack.append((val, line))
        elif val == "repeat":
            block_stack.append(("repeat", line))
        elif val == "until":
            if not block_stack or block_stack[-1][0] != "repeat":
                errors.append(f"{filename}:{line}: 'until' without matching 'repeat'")
            else:
                block_stack.pop()
        elif val == "end":
            if not block_stack:
                errors.append(f"{filename}:{line}: unexpected 'end'")
            elif block_stack[-1][0] == "repeat":
                errors.append(f"{filename}:{line}: 'end' cannot close 'repeat' (opened at line {block_stack[-1][1]})")
            else:
                block_stack.pop()

    for sym, line in delim_stack:
        errors.append(f"{filename}:{line}: unclosed '{sym}'")
    for kw, line in block_stack:
        errors.append(f"{filename}:{line}: unclosed '{kw}' block")

    return errors


def check_requires(tokens: List[Tuple[str, str, int]], filename: str, strict: bool) -> Tuple[List[str], List[str]]:
    """Extract require(...) calls and validate local plugin module targets."""
    errors: List[str] = []
    warnings: List[str] = []

    i = 0
    n = len(tokens)
    while i < n:
        kind, val, line = tokens[i]
        if kind == "IDENT" and val == "require":
            mod_name = None
            if i + 1 < n and tokens[i + 1][0] == "STRING":
                mod_name = tokens[i + 1][1]
            elif (
                i + 3 < n
                and tokens[i + 1] == ("SYM", "(", tokens[i + 1][2])
                and tokens[i + 2][0] == "STRING"
            ):
                mod_name = tokens[i + 2][1]

            if mod_name:
                if mod_name in LOCAL_PLUGIN_MODULES:
                    target = ROOT / f"{mod_name}.lua"
                    if not target.exists():
                        msg = f"{filename}:{line}: local module '{mod_name}.lua' not found"
                        if strict:
                            errors.append(msg)
                        else:
                            warnings.append(msg)
                elif mod_name not in KOREADER_MODULES and not mod_name.startswith(
                    ("ui/", "ffi/", "apps/", "document/", "libs/")
                ):
                    warnings.append(f"{filename}:{line}: unrecognized require('{mod_name}')")
        i += 1

    return errors, warnings


def check_contracts(root: Path) -> List[str]:
    """Verify plugin contracts across _meta.lua, main.lua, quickselect_overlay.lua, and quickselect_engine.lua."""
    errors: List[str] = []

    meta_path = root / "_meta.lua"
    if meta_path.exists():
        meta_text = meta_path.read_text(encoding="utf-8")
        if not re.search(r'^\s*version\s*=\s*"\d+\.\d+\.\d+"', meta_text, re.MULTILINE):
            errors.append('_meta.lua: missing expected semver metadata field (version = "X.Y.Z")')
        for needle in ("fullname", "description"):
            if needle not in meta_text:
                errors.append(f"_meta.lua: missing expected metadata field ({needle})")
        if re.search(r"^\s*name\s*=", meta_text, re.MULTILINE):
            errors.append("_meta.lua: deprecated 'name' field should be omitted (PluginLoader warns)")
    else:
        errors.append("Missing _meta.lua")

    main_path = root / "main.lua"
    if main_path.exists():
        main_text = main_path.read_text(encoding="utf-8")
        required_main = [
            "WidgetContainer:extend",
            "is_doc_only = true",
            "/quick_select.lua",
            "LuaSettings:open",
            'require("quickselect_engine")',
            'require("quickselect_overlay")',
            'Dispatcher:registerAction("quick_select"',
            'Dispatcher:registerAction("quick_select_toggle_auto_highlight"',
            'Dispatcher:registerAction("quick_select_set_auto_highlight"',
            'event = "QuickSelectStart"',
            'event = "QuickSelectToggleAutoHighlight"',
            'sorting_hint = "tools"',
            "onQuickSelectStart",
            "onQuickSelectToggleAutoHighlight",
            "onCloseDocument",
            "onSuspend",
            "onCloseWidget",
            "onSetDimensions",
            "onRestoreDimensions",
            "two_tap",
            "drag",
            "top_left",
            "top_right",
            "bottom_left",
            "bottom_right",
            "auto_highlight",
            "setAutoHighlight",
        ]
        for snippet in required_main:
            if snippet not in main_text:
                errors.append(f"main.lua: missing required contract element: {snippet}")
    else:
        errors.append("Missing main.lua")

    overlay_path = root / "quickselect_overlay.lua"
    if overlay_path.exists():
        overlay_text = overlay_path.read_text(encoding="utf-8")
        required_overlay = [
            "InputContainer:extend",
            "covers_fullscreen = false",
            "disable_double_tap = true",
            "stop_events_propagation = true",
            'ges = "tap"',
            'ges = "pan"',
            'ges = "pan_release"',
            'ges = "swipe"',
            'ges = "multiswipe"',
            'ges = "hold"',
            'ges = "hold_pan"',
            'ges = "hold_release"',
            "Device.input.group.PgFwd",
            "Device.input.group.PgBack",
            "Device.input.group.Back",
            'Event:new("GotoViewRel"',
            "onGotoViewRel",
            "onGotoPosRel",
            "onPanning",
            "onQuickSelectStart",
            "onQuickSelectToggleAutoHighlight",
            "onKeyPress",
            "onKeyRepeat",
            "forwardKeyToPlugins",
            "isForwardablePlugin",
            "child.path",
            "pager:onSwipe(nil, ges)",
            "pager:onPan(nil, ges)",
            "pager:onPanRelease(",
            "Notification:new",
            "onSuspend",
            "onClose",
            "onSetDimensions",
            "updateTouchZonesOnScreenResize",
            "Device:hasEinkScreen()",
            "UIManager:forceRePaint()",
            "UIManager:waitForVSync()",
            "UIManager:yieldToEPDC()",
        ]
        for snippet in required_overlay:
            if snippet not in overlay_text:
                errors.append(f"quickselect_overlay.lua: missing required contract element: {snippet}")
    else:
        errors.append("Missing quickselect_overlay.lua")

    engine_path = root / "quickselect_engine.lua"
    if engine_path.exists():
        engine_text = engine_path.read_text(encoding="utf-8")
        required_engine = [
            "computeBadgePosition",
            "withHighlightEnabled",
            "withNativePdfCoords",
            "selectWordAtScreenPos",
            "isSameWord",
            "mergeTwoTapSelection",
            "restoreAnchorVisual",
            "startDrag",
            "updateDrag",
            "completeSelection",
            "compareXPointers",
            "comparePositions",
            "getExtendedHighlightPage",
            "getPageBoxesFromPositions",
            "getTextFromXPointers",
            "getScreenBoxesFromPositions",
            "onHoldPan",
            "lookupDictWord",
            "onShowHighlightMenu",
            "showHighlightPrompt",
            "saveHighlight(true)",
            '"nothing"',
            '"select"',
            "pcall(",
        ]
        for snippet in required_engine:
            if snippet not in engine_text:
                errors.append(f"quickselect_engine.lua: missing required contract element: {snippet}")
    else:
        errors.append("Missing quickselect_engine.lua")

    return errors


def run_external_lua_compiler(files: List[Path]) -> Tuple[str | None, List[str]]:
    """Run luajit -bl or luac -p if available on PATH."""
    luajit = shutil.which("luajit")
    luac = shutil.which("luac")
    errors: List[str] = []

    if luajit:
        for f in files:
            proc = subprocess.run([luajit, "-bl", str(f), os.devnull], capture_output=True, text=True)
            if proc.returncode != 0:
                errors.append(f"luajit failed on {f.name}: {proc.stderr.strip() or proc.stdout.strip()}")
        return "luajit", errors

    if luac:
        for f in files:
            proc = subprocess.run([luac, "-p", str(f)], capture_output=True, text=True)
            if proc.returncode != 0:
                errors.append(f"luac failed on {f.name}: {proc.stderr.strip() or proc.stdout.strip()}")
        return "luac", errors

    return None, errors


def main() -> int:
    parser = argparse.ArgumentParser(description="Check Lua files in quickselect.koplugin.")
    parser.add_argument("--strict", action="store_true", help="Fail if local required modules are missing.")
    parser.add_argument("files", nargs="*", help="Optional list of .lua files to check.")
    args = parser.parse_args()

    lua_files = [Path(f).resolve() for f in args.files] if args.files else sorted(ROOT.glob("*.lua"))
    if not lua_files:
        print("No .lua files found to check.", file=sys.stderr)
        return 1

    all_errors: List[str] = []
    all_warnings: List[str] = []

    compiler, comp_errors = run_external_lua_compiler(lua_files)
    if compiler:
        print(f"[compiler] Ran {compiler} on {len(lua_files)} file(s).")
    else:
        print("[compiler] luajit/luac not found on PATH; running Python Lua 5.1/LuaJIT verifier.")
    all_errors.extend(comp_errors)

    for path in lua_files:
        rel = path.relative_to(ROOT) if path.is_relative_to(ROOT) else path
        source = path.read_text(encoding="utf-8")
        tokens, lex_errors = tokenize_lua(source, str(rel))
        bal_errors = check_balance(tokens, str(rel))
        req_errors, req_warnings = check_requires(tokens, str(rel), strict=args.strict)

        all_errors.extend(lex_errors)
        all_errors.extend(bal_errors)
        all_errors.extend(req_errors)
        all_warnings.extend(req_warnings)

        status = "OK" if not (lex_errors or bal_errors or req_errors) else "FAIL"
        print(f"  [{status}] {rel} ({len(tokens)} tokens)")

    all_errors.extend(check_contracts(ROOT))

    for w in all_warnings:
        print(f"  [WARN] {w}")

    if all_errors:
        print("\nErrors found:", file=sys.stderr)
        for err in all_errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    print(f"\nAll {len(lua_files)} Lua file(s) passed syntax, balance, require, and contract checks.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
