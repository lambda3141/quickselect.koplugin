#!/usr/bin/env python3
"""Unit tests for quickselect.koplugin logic, edge cases, and KOReader API alignment."""

from __future__ import annotations

import re
import unittest
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
KOREADER_FRONTEND = ROOT.parent / "koreader" / "frontend"


# ---------------------------------------------------------------------------
# Faithful Python mirror of quickselect_engine.lua & quickselect_overlay.lua
# state transitions for behavioral verification without a LuaJIT binary.
# ---------------------------------------------------------------------------

VALID_MODES = {"two_tap", "drag"}
VALID_CORNERS = {"top_left", "top_right", "bottom_left", "bottom_right"}
DEFAULT_MODE = "two_tap"
DEFAULT_CORNER = "top_right"


def normalize_mode(mode: Optional[str]) -> str:
    return mode if mode in VALID_MODES else DEFAULT_MODE


def normalize_corner(corner: Optional[str]) -> str:
    return corner if corner in VALID_CORNERS else DEFAULT_CORNER


def compute_badge_position(
    corner: str,
    screen_w: int,
    screen_h: int,
    badge_w: int,
    badge_h: int,
    margin: int = 0,
    footer_h: int = 0,
) -> Tuple[int, int]:
    c = normalize_corner(corner)
    x = margin
    y = margin
    if c in ("top_right", "bottom_right"):
        x = max(margin, screen_w - badge_w - margin)
    if c in ("bottom_left", "bottom_right"):
        y = max(margin, screen_h - footer_h - badge_h - margin)
    return x, y


def is_point_in_rect(pos: Dict[str, int], rect: Dict[str, int], pad: int = 0) -> bool:
    return (
        rect["x"] - pad <= pos["x"] <= rect["x"] + rect["w"] + pad
        and rect["y"] - pad <= pos["y"] <= rect["y"] + rect["h"] + pad
    )


@dataclass
class MockSettings:
    values: Dict[str, Any] = field(default_factory=dict)

    def read_setting(self, key: str, default: Any = None) -> Any:
        return self.values.get(key, default)

    def is_true(self, key: str) -> bool:
        return bool(self.values.get(key, False))


@dataclass
class MockDoc:
    is_rolling: bool = True
    text_wrap: int = 0
    words_by_coord: Dict[Tuple[int, int, int], Dict[str, Any]] = field(default_factory=dict)
    cleared_count: int = 0
    current_page: int = 1
    pages_without_text: set = field(default_factory=set)

    def get_word(self, page: int, x: int, y: int) -> Optional[Dict[str, Any]]:
        return self.words_by_coord.get((page, x, y))

    def compare_xpointers(self, xp1: Tuple[int, int], xp2: Tuple[int, int]) -> int:
        if xp1 < xp2:
            return 1
        if xp1 > xp2:
            return -1
        return 0

    def compare_positions(self, p1: Dict[str, int], p2: Dict[str, int]) -> int:
        k1 = (p1["page"], p1["y"], p1["x"])
        k2 = (p2["page"], p2["y"], p2["x"])
        if k1 < k2:
            return 1
        if k1 > k2:
            return -1
        return 0


class MockPager:
    """Mirror of ReaderRolling/ReaderPaging onSwipe, onPan and onPanRelease.

    In two-tap mode the overlay hands swipes and pans to these reader methods
    instead of computing page turns itself.
    """

    def __init__(
        self,
        doc: MockDoc,
        settings: MockSettings,
        mirrored_ui: bool = False,
        inverse_reading_order: bool = False,
        scroll_mode: bool = False,
    ):
        self.doc = doc
        self.settings = settings
        self.mirrored_ui = mirrored_ui
        self.inverse_reading_order = inverse_reading_order
        self.scroll_mode = scroll_mode
        self.scroll_offset = 0
        self.pan_started = False
        self.pan_has_scrolled = False

    def on_swipe(self, direction: str) -> bool:
        if self.pan_has_scrolled:
            # A pan that scrolled and ended fast: settle it, no page turn.
            self.on_pan_release()
            return True
        self.pan_started = False
        if self.mirrored_ui and direction in ("west", "east"):
            direction = "east" if direction == "west" else "west"
        if direction not in ("west", "east"):
            return False
        if self.settings.is_true("page_turns_disable_swipe"):
            return False
        delta = 1 if direction == "west" else -1
        if self.inverse_reading_order:
            delta = -delta
        self.doc.current_page += delta
        return True

    def on_pan(self, direction: str, relative_y: int) -> None:
        if direction not in ("north", "south") and not self.pan_started:
            return
        if not self.scroll_mode:
            return  # Page mode ignores vertical pans.
        self.pan_started = True
        if relative_y:
            self.pan_has_scrolled = True
            self.scroll_offset -= relative_y

    def on_pan_release(self) -> None:
        self.pan_started = False
        self.pan_has_scrolled = False


class MockHighlight:
    def __init__(self, doc: MockDoc, disabled: bool = False):
        self.doc = doc
        self.disabled = disabled
        self.hold_pos: Optional[Dict[str, Any]] = None
        self.selected_text: Optional[Dict[str, Any]] = None
        self.is_word_selection: bool = False
        self.temp: Dict[int, List[Any]] = {}
        self.actions_called: List[str] = []
        self.hold_timer_resets: int = 0
        self.hold_pan_calls: List[Tuple[int, int]] = []
        self.reflow_trace: List[int] = []

    def clear(self) -> None:
        self.hold_pos = None
        self.selected_text = None
        self.is_word_selection = False
        self.temp.clear()
        self.doc.cleared_count += 1

    def reset_hold_timer(self, clear: bool = False) -> None:
        self.hold_timer_resets += 1

    def on_hold_pan(self, pos: Dict[str, int]) -> None:
        if self.disabled:
            return
        self.hold_pan_calls.append((pos["x"], pos["y"]))
        self.is_word_selection = False
        if self.hold_pos:
            self.selected_text = {
                "text": f"drag({self.hold_pos['x']},{self.hold_pos['y']}->{pos['x']},{pos['y']})",
                "pos0": (self.doc.current_page, self.hold_pos["x"]),
                "pos1": (self.doc.current_page, pos["x"]),
                "sboxes": [{"x": pos["x"], "y": pos["y"], "w": 50, "h": 20}],
            }

    def complete(self, settings: MockSettings, auto_highlight: bool = False) -> bool:
        self.reset_hold_timer(True)
        if not self.selected_text:
            self.clear()
            return False
        has_content = bool(
            self.selected_text.get("text")
            or self.selected_text.get("sboxes")
            or self.selected_text.get("pboxes")
        )
        if not has_content:
            self.clear()
            return False
        if auto_highlight:
            self.is_word_selection = False
            self.actions_called.extend(["saveHighlight(true)", "clear"])
            self.clear()
            return True
        default_action = settings.read_setting("default_highlight_action", "ask")
        action_on_single = settings.is_true("highlight_action_on_single_word")
        if self.is_word_selection:
            if not action_on_single:
                self.actions_called.append("lookupDictWord")
                return True
            self.is_word_selection = False
        if default_action in ("ask", "nothing"):
            self.actions_called.append("onShowHighlightMenu")
        elif default_action in ("highlight", "select"):
            self.actions_called.append("showHighlightPrompt")
        elif default_action == "note":
            self.actions_called.extend(["addNote", "onClose"])
        elif default_action == "translate":
            self.actions_called.append("translate")
        elif default_action == "wikipedia":
            self.actions_called.extend(["lookupWikipedia", "onClose"])
        elif default_action == "dictionary":
            self.actions_called.extend(["lookupDict", "onClose(keep)"])
        elif default_action == "search":
            self.actions_called.append("onHighlightSearch")
        else:
            self.actions_called.append("onShowHighlightMenu")
        return True


class OverlayHarness:
    def __init__(
        self,
        doc: MockDoc,
        highlight: MockHighlight,
        settings: MockSettings,
        mode: str = "two_tap",
        corner: str = "top_right",
        mirrored_ui: bool = False,
        inverse_reading_order: bool = False,
        scroll_mode: bool = False,
        auto_highlight: bool = False,
        has_keys: bool = False,
        plugins: Optional[List[Any]] = None,
        core_modules: Optional[List[Any]] = None,
    ):
        self.doc = doc
        self.highlight = highlight
        self.settings = settings
        self.mode = normalize_mode(mode)
        self.corner = normalize_corner(corner)
        self.auto_highlight = bool(auto_highlight)
        self.has_keys = has_keys
        # Mirrors ReaderUI's children: built-in modules (no `path`) come first,
        # then plugin instances (PluginLoader sets `path`).
        self.children: List[Tuple[Any, Optional[str]]] = (
            [(m, None) for m in (core_modules or [])]
            + [(p, "/plugins/mock.koplugin") for p in (plugins or [])]
        )
        self.mirrored_ui = mirrored_ui
        self.pager = MockPager(doc, settings, mirrored_ui, inverse_reading_order, scroll_mode)
        self.open = True
        self.notifications: List[str] = []
        self.anchor: Optional[Dict[str, Any]] = None
        self.drag_active = False
        self.badge_touch = False
        self._forwarding_key = False
        self.page_turns: List[int] = []
        self.vertical_steps: List[int] = []
        self.eink_flushed = False
        bx, by = compute_badge_position(self.corner, 1072, 1448, 120, 40, margin=15, footer_h=30)
        self.badge_rect = {"x": bx, "y": by, "w": 120, "h": 40}

    def badge_text(self) -> str:
        if self.mode == "drag":
            return "Drag text ×"
        return "Tap end ×" if self.anchor else "Tap start ×"

    def close(self, should_complete: bool) -> None:
        if not self.open:
            return
        self.open = False
        self.anchor = None
        self.drag_active = False
        self.badge_touch = False
        if should_complete:
            if not self.auto_highlight and self.highlight.selected_text:
                self.eink_flushed = True
            self.highlight.complete(self.settings, self.auto_highlight)
        else:
            self.highlight.clear()

    def tap(self, x: int, y: int) -> None:
        pos = {"x": x, "y": y}
        if is_point_in_rect(pos, self.badge_rect, pad=10):
            self.close(False)
            return
        if self.mode == "drag":
            return
        word = self.doc.get_word(self.doc.current_page, x, y)
        if not word:
            # Empty space: stay in selection mode and preserve anchor
            if self.anchor and not self.doc.is_rolling and self.doc.current_page == self.anchor["pos0"]["page"]:
                self.highlight.temp[self.doc.current_page] = self.anchor["sboxes"]
            return
        if not self.anchor:
            self.anchor = word
            self.highlight.hold_pos = {"page": self.doc.current_page, "x": x, "y": y}
            self.highlight.selected_text = word
            self.highlight.is_word_selection = True
            return
        self._merge_and_finish(word, x, y)

    def _merge_and_finish(self, end_word: Dict[str, Any], x: int, y: int) -> None:
        assert self.anchor is not None
        if self.doc.is_rolling:
            same = (
                self.doc.compare_xpointers(self.anchor["pos0"], end_word["pos0"]) == 0
                and self.doc.compare_xpointers(self.anchor["pos1"], end_word["pos1"]) == 0
            )
            if same:
                self.highlight.selected_text = end_word
                self.highlight.is_word_selection = True
            else:
                p0 = self.anchor["pos0"] if self.doc.compare_xpointers(self.anchor["pos0"], end_word["pos0"]) == 1 else end_word["pos0"]
                p1 = end_word["pos1"] if self.doc.compare_xpointers(self.anchor["pos1"], end_word["pos1"]) == 1 else self.anchor["pos1"]
                self.highlight.selected_text = {"text": f"{self.anchor['text']}..{end_word['text']}", "pos0": p0, "pos1": p1, "sboxes": end_word["sboxes"]}
                self.highlight.is_word_selection = False
        else:
            prev_wrap = self.doc.text_wrap
            self.doc.text_wrap = 0
            self.highlight.reflow_trace.append(self.doc.text_wrap)
            try:
                same = (
                    self.anchor["pos0"]["page"] == end_word["pos0"]["page"]
                    and self.doc.compare_positions(self.anchor["pos0"], end_word["pos0"]) == 0
                    and self.doc.compare_positions(self.anchor["pos1"], end_word["pos1"]) == 0
                )
                if same:
                    self.highlight.selected_text = end_word
                    self.highlight.is_word_selection = True
                else:
                    pts = [self.anchor["pos0"], self.anchor["pos1"], end_word["pos0"], end_word["pos1"]]
                    pts.sort(key=lambda p: (p["page"], p["y"], p["x"]))
                    new_p0, new_p1 = pts[0], pts[-1]
                    if any(pg in self.doc.pages_without_text for pg in range(new_p0["page"], new_p1["page"] + 1)):
                        # getExtendedHighlightPage errors on a page with no text boxes:
                        # keep the anchor, tell the user, stay in selection mode.
                        self.notifications.append("merge_failed")
                        return
                    ext = None
                    if new_p0["page"] != new_p1["page"]:
                        ext = {pg: {"pos0": new_p0, "pos1": new_p1} for pg in range(new_p0["page"], new_p1["page"] + 1)}
                    self.highlight.selected_text = {
                        "text": f"{self.anchor['text']}..{end_word['text']}",
                        "pos0": new_p0,
                        "pos1": new_p1,
                        "ext": ext,
                        "sboxes": end_word["sboxes"],
                    }
                    self.highlight.is_word_selection = False
            finally:
                self.doc.text_wrap = prev_wrap
                self.highlight.reflow_trace.append(self.doc.text_wrap)
        self.highlight.hold_pos = {"page": self.doc.current_page, "x": x, "y": y}
        self.close(True)

    def swipe(self, direction: str, start_pos: Dict[str, int], end_pos: Dict[str, int]) -> None:
        if self.mode == "two_tap":
            page_before = self.doc.current_page
            if self.pager.on_swipe(direction):
                delta = self.doc.current_page - page_before
                if delta:
                    self.page_turns.append(delta)
                self._restore_anchor()
            return
        self._finish_drag(end_pos, start_pos)

    def multiswipe(self, start_pos: Dict[str, int], end_pos: Dict[str, int]) -> None:
        if self.mode == "drag":
            self._finish_drag(end_pos, start_pos)
            return
        self.pager.on_pan_release()

    def pan(self, start_pos: Dict[str, int], cur_pos: Dict[str, int], direction: str = "east") -> None:
        if self.mode != "drag":
            self.pager.on_pan(direction, cur_pos["y"] - start_pos["y"])
            return
        if not self.drag_active:
            if is_point_in_rect(start_pos, self.badge_rect, pad=10):
                self.badge_touch = True
                return
            self.highlight.hold_pos = {"page": self.doc.current_page, **start_pos}
            self.drag_active = True
        was_disabled = self.highlight.disabled
        if was_disabled:
            self.highlight.disabled = False
        try:
            self.highlight.on_hold_pan(cur_pos)
        finally:
            if was_disabled:
                self.highlight.disabled = True

    def pan_release(self, end_pos: Dict[str, int]) -> None:
        if self.mode != "drag":
            self.pager.on_pan_release()
            return
        self._finish_drag(end_pos, None)

    def _finish_drag(self, end_pos: Dict[str, int], start_pos: Optional[Dict[str, int]]) -> None:
        if self.badge_touch:
            self.drag_active = False
            self.badge_touch = False
            return
        if not self.drag_active and start_pos is not None:
            if is_point_in_rect(start_pos, self.badge_rect, pad=10):
                return
            self.highlight.hold_pos = {"page": self.doc.current_page, **start_pos}
            self.drag_active = True
        if self.drag_active:
            was_disabled = self.highlight.disabled
            if was_disabled:
                self.highlight.disabled = False
            try:
                self.highlight.on_hold_pan(end_pos)
            finally:
                if was_disabled:
                    self.highlight.disabled = True
        self.drag_active = False
        if self.highlight.selected_text:
            self.close(True)
        else:
            self.highlight.clear()

    def can_turn_page(self) -> bool:
        return self.mode == "two_tap" or not self.drag_active

    def turn_page(self, delta: int) -> None:
        """Page-turn keys / GotoViewRel."""
        if not self.can_turn_page():
            return
        self.doc.current_page += delta
        self.page_turns.append(delta)
        self._restore_anchor()

    def vertical_step(self, delta: int) -> None:
        """Up/Down keys -> Panning (rolling) or GotoPosRel (paging)."""
        if not self.can_turn_page():
            return
        self.vertical_steps.append(delta)
        if self.pager.scroll_mode:
            self.pager.scroll_offset += delta * 100
        else:
            self.doc.current_page += delta
            self.page_turns.append(delta)
        self._restore_anchor()

    def send_event(self, event_name: str, arg: Any = None) -> bool:
        """Mirror UIManager:sendEvent targeting the topmost overlay."""
        if not self.open:
            return False
        if event_name == "GotoViewRel":
            self.turn_page(arg)
            return True
        if event_name == "GotoPosRel":
            if self.can_turn_page():
                self.vertical_step(arg)
            return True
        if event_name == "Panning":
            if self.can_turn_page() and isinstance(arg, (list, tuple)) and len(arg) >= 2:
                self.vertical_step(arg[1])
            return True
        if event_name in ("QuickSelectStart", "Back"):
            self.close(False)
            return True
        if event_name == "QuickSelectToggleAutoHighlight":
            if isinstance(arg, bool):
                self.auto_highlight = arg
            else:
                self.auto_highlight = not self.auto_highlight
            self.notifications.append(f"auto_highlight:{self.auto_highlight}")
            return True
        if event_name in ("KeyPress", "KeyRepeat"):
            return self.key_event(arg, event_name)
        # All other events (e.g. ShowToc, ShowMenu) are blocked while overlay is active.
        return False

    def key_event(self, key_name: str, event_name: str = "KeyPress") -> bool:
        """Mirror QuickSelectOverlay:onKeyPress / onKeyRepeat."""
        if key_name == "Back":
            self.close(False)
            return True
        next_key, prev_key = ("Left", "Right") if self.mirrored_ui else ("Right", "Left")
        if key_name in ("RPgFwd", "LPgFwd", next_key, " "):
            self.turn_page(1)
            return True
        if key_name in ("RPgBack", "LPgBack", prev_key):
            self.turn_page(-1)
            return True
        if key_name == "Down":
            self.vertical_step(1)
            return True
        if key_name == "Up":
            self.vertical_step(-1)
            return True

        blocked = {"Menu", "Home", "AA", "Press", "F5", "0", "1", "2", "3", "4", "5", "6", "7", "8", "9"}
        if self._forwarding_key or self.drag_active or key_name in blocked:
            return False

        self._forwarding_key = True
        handled = False
        try:
            for child, path in self.children:
                # isForwardablePlugin: only children with a plugin path get keys
                if not path:
                    continue
                if child(event_name, key_name, self):
                    handled = True
                    break
        finally:
            self._forwarding_key = False

        if handled and self.open:
            self._restore_anchor()
        return handled

    def _restore_anchor(self) -> None:
        self.highlight.temp.clear()
        if self.anchor and not self.doc.is_rolling and self.doc.current_page == self.anchor["pos0"]["page"]:
            self.highlight.temp[self.doc.current_page] = self.anchor["sboxes"]


class TestQuickSelectLogic(unittest.TestCase):
    def test_normalization_defaults(self):
        self.assertEqual(normalize_mode(None), "two_tap")
        self.assertEqual(normalize_mode("invalid"), "two_tap")
        self.assertEqual(normalize_mode("drag"), "drag")
        self.assertEqual(normalize_corner(None), "top_right")
        self.assertEqual(normalize_corner("center"), "top_right")
        self.assertEqual(normalize_corner("bottom_left"), "bottom_left")

    def _swipe_page_delta(self, direction: str, mirrored: bool, inverse: bool, settings=None) -> int:
        doc = MockDoc(current_page=5)
        ov = OverlayHarness(doc, MockHighlight(doc), settings or MockSettings(), mode="two_tap",
                            mirrored_ui=mirrored, inverse_reading_order=inverse)
        ov.swipe(direction, {"x": 500, "y": 500}, {"x": 100, "y": 500})
        self.assertTrue(ov.open)  # Swiping never ends selection mode
        return doc.current_page - 5

    def test_two_tap_swipes_delegate_to_reader(self):
        # Standard LTR
        self.assertEqual(self._swipe_page_delta("west", False, False), 1)
        self.assertEqual(self._swipe_page_delta("east", False, False), -1)
        self.assertEqual(self._swipe_page_delta("north", False, False), 0)
        self.assertEqual(self._swipe_page_delta("south", False, False), 0)
        # Inverse reading order (manga / RTL book in LTR UI)
        self.assertEqual(self._swipe_page_delta("west", False, True), -1)
        self.assertEqual(self._swipe_page_delta("east", False, True), 1)
        # Mirrored RTL UI with standard book
        self.assertEqual(self._swipe_page_delta("west", True, False), -1)
        self.assertEqual(self._swipe_page_delta("east", True, False), 1)
        # Mirrored RTL UI + inverse reading order (double flip restores west->+1)
        self.assertEqual(self._swipe_page_delta("west", True, True), 1)
        self.assertEqual(self._swipe_page_delta("east", True, True), -1)
        # "Disable swipe page turns" is honoured because the reader handles the swipe
        no_swipe = MockSettings({"page_turns_disable_swipe": True})
        self.assertEqual(self._swipe_page_delta("west", False, False, no_swipe), 0)

    def test_two_tap_vertical_pan_scrolls_only_in_scroll_mode(self):
        for scroll_mode, expect_scrolled in ((True, True), (False, False)):
            doc = MockDoc(is_rolling=True, words_by_coord={
                (1, 100, 200): {"text": "Alpha", "pos0": (1, 10), "pos1": (1, 15), "sboxes": [{"x": 100, "y": 200}]},
            })
            ov = OverlayHarness(doc, MockHighlight(doc), MockSettings(), mode="two_tap", scroll_mode=scroll_mode)
            ov.tap(100, 200)  # Tap 1
            ov.pan({"x": 500, "y": 900}, {"x": 500, "y": 300}, direction="north")
            self.assertEqual(ov.pager.scroll_offset != 0, expect_scrolled)
            ov.pan_release({"x": 500, "y": 300})
            self.assertFalse(ov.pager.pan_started)
            # Still waiting for tap 2, anchor kept
            self.assertTrue(ov.open)
            self.assertIsNotNone(ov.anchor)

    def test_two_tap_pan_ending_as_multiswipe_settles_scroll(self):
        doc = MockDoc(is_rolling=True)
        ov = OverlayHarness(doc, MockHighlight(doc), MockSettings(), mode="two_tap", scroll_mode=True)
        ov.pan({"x": 500, "y": 900}, {"x": 500, "y": 600}, direction="north")
        self.assertTrue(ov.pager.pan_started)
        ov.multiswipe({"x": 500, "y": 900}, {"x": 800, "y": 600})
        self.assertFalse(ov.pager.pan_started)
        self.assertFalse(ov.pager.pan_has_scrolled)
        self.assertTrue(ov.open)

    def test_badge_positions_and_footer_clearance(self):
        self.assertEqual(compute_badge_position("top_left", 1000, 1400, 120, 40, 15, 36), (15, 15))
        self.assertEqual(compute_badge_position("top_right", 1000, 1400, 120, 40, 15, 36), (865, 15))
        self.assertEqual(compute_badge_position("bottom_left", 1000, 1400, 120, 40, 15, 36), (15, 1309))
        self.assertEqual(compute_badge_position("bottom_right", 1000, 1400, 120, 40, 15, 36), (865, 1309))
        # Clamping on tiny screens
        self.assertEqual(compute_badge_position("bottom_right", 100, 80, 120, 40, 15, 36), (15, 15))

    def test_two_tap_epub_forward_and_backward(self):
        doc = MockDoc(is_rolling=True, words_by_coord={
            (1, 100, 200): {"text": "Alpha", "pos0": (1, 10), "pos1": (1, 15), "sboxes": [{"x": 100, "y": 200}]},
            (1, 300, 400): {"text": "Omega", "pos0": (1, 50), "pos1": (1, 55), "sboxes": [{"x": 300, "y": 400}]},
        })
        hl = MockHighlight(doc)
        settings = MockSettings({"default_highlight_action": "ask"})
        ov = OverlayHarness(doc, hl, settings, mode="two_tap")

        self.assertEqual(ov.badge_text(), "Tap start ×")
        ov.tap(50, 50)  # Empty space stays active
        self.assertTrue(ov.open)
        self.assertIsNone(ov.anchor)

        ov.tap(300, 400)  # Backward selection: start at Omega
        self.assertTrue(ov.open)
        self.assertEqual(ov.badge_text(), "Tap end ×")

        ov.tap(50, 50)  # Empty space after tap 1 keeps anchor and stays active
        self.assertTrue(ov.open)
        self.assertIsNotNone(ov.anchor)

        ov.tap(100, 200)  # End at Alpha (before Omega)
        self.assertFalse(ov.open)  # One-shot exit
        self.assertEqual(hl.selected_text["pos0"], (1, 10))
        self.assertEqual(hl.selected_text["pos1"], (1, 55))
        self.assertEqual(hl.actions_called, ["onShowHighlightMenu"])

    def test_two_tap_same_word_dictionary(self):
        # A quick double tap arrives as two taps (double_tap is disabled while the overlay is shown).
        doc = MockDoc(is_rolling=True, words_by_coord={
            (1, 100, 200): {"text": "Ephemeral", "pos0": (1, 10), "pos1": (1, 19), "sboxes": [{"x": 100, "y": 200}]},
        })
        hl = MockHighlight(doc)
        settings = MockSettings({"default_highlight_action": "ask", "highlight_action_on_single_word": False})
        ov = OverlayHarness(doc, hl, settings, mode="two_tap")

        ov.tap(100, 200)
        ov.tap(100, 200)
        self.assertFalse(ov.open)
        self.assertTrue(hl.is_word_selection)
        self.assertEqual(hl.actions_called, ["lookupDictWord"])

    def test_single_word_with_highlight_action_clears_word_flag(self):
        # Mirrors ReaderHighlight:onHoldRelease, which drops is_word_selection before
        # running default_highlight_action on a single word.
        doc = MockDoc(is_rolling=True, words_by_coord={
            (1, 100, 200): {"text": "Ephemeral", "pos0": (1, 10), "pos1": (1, 19), "sboxes": [{"x": 100, "y": 200}]},
        })
        hl = MockHighlight(doc)
        settings = MockSettings({"default_highlight_action": "ask", "highlight_action_on_single_word": True})
        ov = OverlayHarness(doc, hl, settings, mode="two_tap")
        ov.tap(100, 200)
        ov.tap(100, 200)
        self.assertFalse(ov.open)
        self.assertFalse(hl.is_word_selection)
        self.assertEqual(hl.actions_called, ["onShowHighlightMenu"])

    def test_two_tap_pdf_across_page_without_text_notifies_and_keeps_anchor(self):
        doc = MockDoc(is_rolling=False, text_wrap=1, pages_without_text={2}, words_by_coord={
            (1, 100, 200): {"text": "Start", "pos0": {"page": 1, "x": 100, "y": 200}, "pos1": {"page": 1, "x": 140, "y": 200}, "sboxes": [{"x": 100, "y": 200}]},
            (3, 120, 150): {"text": "End", "pos0": {"page": 3, "x": 120, "y": 150}, "pos1": {"page": 3, "x": 160, "y": 150}, "sboxes": [{"x": 120, "y": 150}]},
        })
        hl = MockHighlight(doc)
        ov = OverlayHarness(doc, hl, MockSettings(), mode="two_tap")
        ov.tap(100, 200)
        ov.turn_page(1)
        ov.turn_page(1)
        ov.tap(120, 150)
        self.assertTrue(ov.open)  # Still waiting for a usable tap 2
        self.assertIsNotNone(ov.anchor)
        self.assertEqual(ov.notifications, ["merge_failed"])
        self.assertEqual(doc.text_wrap, 1)  # Reflow restored even on failure
        self.assertEqual(hl.actions_called, [])

    def test_two_tap_multipage_pdf_and_reflow_restore(self):
        doc = MockDoc(is_rolling=False, text_wrap=1, words_by_coord={
            (1, 100, 200): {"text": "Start", "pos0": {"page": 1, "x": 100, "y": 200}, "pos1": {"page": 1, "x": 140, "y": 200}, "sboxes": [{"x": 100, "y": 200}]},
            (2, 120, 150): {"text": "End", "pos0": {"page": 2, "x": 120, "y": 150}, "pos1": {"page": 2, "x": 160, "y": 150}, "sboxes": [{"x": 120, "y": 150}]},
        })
        hl = MockHighlight(doc)
        settings = MockSettings({"default_highlight_action": "highlight"})
        ov = OverlayHarness(doc, hl, settings, mode="two_tap")

        ov.tap(100, 200)  # Tap 1 on page 1
        ov.swipe("west", {"x": 800, "y": 500}, {"x": 200, "y": 500})  # Turn to page 2
        self.assertEqual(doc.current_page, 2)
        self.assertEqual(ov.page_turns, [1])

        # Turning back to page 1 restores tap-1 visual, then forward to page 2 again
        ov.turn_page(-1)
        self.assertEqual(doc.current_page, 1)
        self.assertIn(1, hl.temp)
        ov.turn_page(1)
        self.assertEqual(doc.current_page, 2)

        ov.tap(120, 150)  # Tap 2 on page 2
        self.assertFalse(ov.open)
        self.assertEqual(doc.text_wrap, 1)  # Reflow restored!
        self.assertEqual(hl.reflow_trace, [0, 1])
        self.assertIn(1, hl.selected_text["ext"])
        self.assertIn(2, hl.selected_text["ext"])
        self.assertEqual(hl.actions_called, ["showHighlightPrompt"])

    def test_drag_mode_fast_swipe_slow_pan_and_multiswipe(self):
        doc = MockDoc(is_rolling=True)
        # Fast drag emits swipe directly, even with default_highlight_action == "nothing" (disabled=True)
        hl_fast = MockHighlight(doc, disabled=True)
        settings_nothing = MockSettings({"default_highlight_action": "nothing"})
        ov_fast = OverlayHarness(doc, hl_fast, settings_nothing, mode="drag")
        ov_fast.swipe("east", {"x": 100, "y": 300}, {"x": 450, "y": 300})
        self.assertFalse(ov_fast.open)
        self.assertTrue(hl_fast.disabled)  # Restored after drag!
        self.assertEqual(hl_fast.actions_called, ["onShowHighlightMenu"])

        # Slow drag emits pan + pan_release
        hl_slow = MockHighlight(doc)
        settings_select = MockSettings({"default_highlight_action": "select"})
        ov_slow = OverlayHarness(doc, hl_slow, settings_select, mode="drag")
        ov_slow.pan({"x": 100, "y": 300}, {"x": 250, "y": 300})
        ov_slow.pan({"x": 100, "y": 300}, {"x": 400, "y": 340})
        ov_slow.pan_release({"x": 420, "y": 340})
        self.assertFalse(ov_slow.open)
        self.assertEqual(hl_slow.hold_pan_calls[-1], (420, 340))
        self.assertEqual(hl_slow.actions_called, ["showHighlightPrompt"])

        # Multi-direction fast drag emits multiswipe
        hl_ms = MockHighlight(doc)
        ov_ms = OverlayHarness(doc, hl_ms, MockSettings({"default_highlight_action": "translate"}), mode="drag")
        ov_ms.multiswipe({"x": 120, "y": 250}, {"x": 500, "y": 420})
        self.assertFalse(ov_ms.open)
        self.assertEqual(hl_ms.actions_called, ["translate"])

    def test_badge_cancel_clears_anchor_and_exits(self):
        doc = MockDoc(is_rolling=True, words_by_coord={
            (1, 100, 200): {"text": "Word", "pos0": (1, 1), "pos1": (1, 5), "sboxes": [{"x": 100, "y": 200}]},
        })
        hl = MockHighlight(doc)
        ov = OverlayHarness(doc, hl, MockSettings(), mode="two_tap", corner="top_right")
        ov.tap(100, 200)
        self.assertIsNotNone(ov.anchor)
        # Tap inside corner badge
        ov.tap(ov.badge_rect["x"] + 20, ov.badge_rect["y"] + 20)
        self.assertFalse(ov.open)
        self.assertIsNone(ov.anchor)
        self.assertIsNone(hl.selected_text)
        self.assertEqual(hl.actions_called, [])
        self.assertGreaterEqual(doc.cleared_count, 1)

    def test_all_highlight_action_mappings(self):
        expected = {
            "ask": ["onShowHighlightMenu"],
            "nothing": ["onShowHighlightMenu"],
            "highlight": ["showHighlightPrompt"],
            "select": ["showHighlightPrompt"],
            "note": ["addNote", "onClose"],
            "translate": ["translate"],
            "wikipedia": ["lookupWikipedia", "onClose"],
            "dictionary": ["lookupDict", "onClose(keep)"],
            "search": ["onHighlightSearch"],
        }
        doc = MockDoc(is_rolling=True)
        for action, calls in expected.items():
            hl = MockHighlight(doc)
            hl.selected_text = {"text": "multi word", "sboxes": [{"x": 1, "y": 1}]}
            hl.is_word_selection = False
            self.assertTrue(hl.complete(MockSettings({"default_highlight_action": action})))
            self.assertEqual(hl.actions_called, calls, f"Mismatch for action={action}")

    def test_koreader_api_alignment(self):
        """Verify referenced KOReader methods exist in the local koreader checkout when present."""
        if not KOREADER_FRONTEND.exists():
            self.skipTest("Local koreader frontend checkout not found")

        rh_text = (KOREADER_FRONTEND / "apps/reader/modules/readerhighlight.lua").read_text(encoding="utf-8")
        for method in (
            "function ReaderHighlight:clear(",
            "function ReaderHighlight:onHoldPan(",
            "function ReaderHighlight:_resetHoldTimer(",
            "function ReaderHighlight:onShowHighlightMenu(",
            "function ReaderHighlight:showHighlightPrompt(",
            "function ReaderHighlight:saveHighlight(",
            "function ReaderHighlight:lookupDictWord(",
            "function ReaderHighlight:lookupDict(",
            "function ReaderHighlight:lookupWikipedia(",
            "function ReaderHighlight:translate(",
            "function ReaderHighlight:addNote(",
            "function ReaderHighlight:onHighlightSearch(",
            "function ReaderHighlight:getExtendedHighlightPage(",
        ):
            self.assertIn(method, rh_text, f"Expected KOReader API missing: {method}")

        cre_text = (KOREADER_FRONTEND / "document/credocument.lua").read_text(encoding="utf-8")
        for method in (
            "function CreDocument:getWordFromPosition(",
            "function CreDocument:getScreenBoxesFromPositions(",
            "function CreDocument:getTextFromXPointers(",
            "function CreDocument:compareXPointers(",
        ):
            self.assertIn(method, cre_text, f"Expected CreDocument API missing: {method}")

        # Two-tap mode hands swipes and pans to the reader's own handlers.
        for module_file, cls in (("readerrolling.lua", "ReaderRolling"), ("readerpaging.lua", "ReaderPaging")):
            module_text = (KOREADER_FRONTEND / "apps/reader/modules" / module_file).read_text(encoding="utf-8")
            for method in ("onSwipe(_, ges)", "onPan(_, ges)", "onPanRelease(_, ges)"):
                self.assertIn(f"function {cls}:{method}", module_text,
                              f"Expected {cls} API missing: {method}")

        kopt_text = (KOREADER_FRONTEND / "document/koptinterface.lua").read_text(encoding="utf-8")
        for method in (
            "function KoptInterface:getWordFromPosition(",
            "function KoptInterface:getTextFromPositions(",
            "function KoptInterface:getPageBoxesFromPositions(",
            "function KoptInterface:comparePositions(",
        ):
            self.assertIn(method, kopt_text, f"Expected KoptInterface API missing: {method}")

        # Ensure plugin Lua files have no Lua 5.3 escapes or deprecated _meta.name
        for lua_file in sorted(ROOT.glob("*.lua")):
            src = lua_file.read_text(encoding="utf-8")
            self.assertNotRegex(src, r"\\u\{", f"LuaJIT-incompatible \\u escape in {lua_file.name}")

    def test_bluetooth_configurator_and_kobo_bt_plugins_turn_page_and_preserve_anchor(self):
        """Bluetooth plugins mapping custom key names to GotoViewRel work in two-tap mode."""
        doc = MockDoc(is_rolling=False, words_by_coord={
            (1, 100, 200): {"text": "First", "pos0": {"page": 1, "x": 100, "y": 200}, "pos1": {"page": 1, "x": 140, "y": 200}, "sboxes": [{"x": 100, "y": 200}]},
            (2, 120, 150): {"text": "Second", "pos0": {"page": 2, "x": 120, "y": 150}, "pos1": {"page": 2, "x": 170, "y": 150}, "sboxes": [{"x": 120, "y": 150}]},
        })
        hl = MockHighlight(doc)
        dispatched_blocked: List[str] = []

        def bluetooth_configurator(ev_name, key_name, overlay):
            # Mirrors titandrive/bluetoothconfigurator.koplugin: BTurner_N -> Dispatcher -> UIManager:sendEvent
            if key_name == "BTurner_1":
                overlay.send_event("GotoViewRel", 1)
                return True
            if key_name == "BTurner_2":
                overlay.send_event("GotoViewRel", -1)
                return True
            if key_name == "BTurner_3":
                # Disruptive action (ShowToc) is dropped at the overlay
                if not overlay.send_event("ShowToc"):
                    dispatched_blocked.append("ShowToc")
                return True
            if key_name == "BTurner_4":
                overlay.send_event("QuickSelectStart")
                return True
            return False

        def kobo_bluetooth(ev_name, key_name, overlay):
            if key_name == "BTRight":
                overlay.send_event("GotoViewRel", 1)
                return True
            return False

        ov = OverlayHarness(
            doc, hl, MockSettings({"default_highlight_action": "ask"}),
            mode="two_tap", has_keys=False, plugins=[bluetooth_configurator, kobo_bluetooth],
        )

        ov.tap(100, 200)  # Tap 1 on page 1
        self.assertTrue(ov.key_event("BTurner_1"))
        self.assertEqual(doc.current_page, 2)
        self.assertTrue(ov.open)

        # Back to page 1 via KeyRepeat restores tap-1 anchor
        self.assertTrue(ov.key_event("BTurner_2", "KeyRepeat"))
        self.assertEqual(doc.current_page, 1)
        self.assertIn(1, hl.temp)

        # Disruptive BT action does not close overlay or escape sandbox
        self.assertTrue(ov.key_event("BTurner_3"))
        self.assertEqual(dispatched_blocked, ["ShowToc"])
        self.assertTrue(ov.open)

        # Kobo BTRight turns to page 2, then tap 2 finishes selection
        self.assertTrue(ov.key_event("BTRight"))
        self.assertEqual(doc.current_page, 2)
        ov.tap(120, 150)
        self.assertFalse(ov.open)
        self.assertEqual(hl.actions_called, ["onShowHighlightMenu"])

    def test_standard_hid_keys_and_direct_events_work_even_when_device_has_no_keys(self):
        """Touch-only devices (has_keys=False) still respond to HID keys and direct GotoViewRel."""
        doc = MockDoc(is_rolling=True, current_page=3)
        hl = MockHighlight(doc)
        ov = OverlayHarness(doc, hl, MockSettings(), mode="two_tap", has_keys=False)

        self.assertTrue(ov.key_event("LPgFwd"))
        self.assertEqual(doc.current_page, 4)
        self.assertTrue(ov.key_event(" "))
        self.assertEqual(doc.current_page, 5)
        self.assertTrue(ov.key_event("Down"))
        self.assertEqual(doc.current_page, 6)
        self.assertTrue(ov.key_event("Up"))
        self.assertEqual(doc.current_page, 5)
        # Direct network/Kindle plugin event
        self.assertTrue(ov.send_event("GotoViewRel", -1))
        self.assertEqual(doc.current_page, 4)
        # Built-in UI keys are blocked from forwarding
        self.assertFalse(ov.key_event("Menu"))
        self.assertFalse(ov.key_event("Home"))
        self.assertTrue(ov.open)
        # Direct Back or QuickSelectStart cancels cleanly
        self.assertTrue(ov.send_event("QuickSelectStart"))
        self.assertFalse(ov.open)

    def test_drag_mode_allows_page_turn_before_drag_and_blocks_during_drag(self):
        doc = MockDoc(is_rolling=True, current_page=1)
        hl = MockHighlight(doc)

        def bt_plugin(ev_name, key_name, overlay):
            if key_name == "BTurner_1":
                overlay.send_event("GotoViewRel", 1)
                return True
            return False

        ov = OverlayHarness(doc, hl, MockSettings(), mode="drag", plugins=[bt_plugin])
        # Before dragging, BT page turner and standard keys turn pages
        self.assertTrue(ov.key_event("BTurner_1"))
        self.assertEqual(doc.current_page, 2)
        self.assertTrue(ov.key_event("LPgFwd"))
        self.assertEqual(doc.current_page, 3)

        # Once a drag starts, page turns are ignored
        ov.pan({"x": 100, "y": 300}, {"x": 220, "y": 300})
        self.assertTrue(ov.drag_active)
        self.assertFalse(ov.key_event("BTurner_1"))
        ov.key_event("LPgFwd")
        ov.send_event("GotoViewRel", 1)
        self.assertEqual(doc.current_page, 3)

        ov.pan_release({"x": 300, "y": 300})
        self.assertFalse(ov.open)

    def test_builtin_reader_modules_never_receive_forwarded_keys(self):
        """Keys bound by built-in modules (e.g. ReaderZooming's A / Shift+PgFwd on
        keyboard devices) must not leak through while Quick Select is active."""
        doc = MockDoc(is_rolling=False, current_page=1)
        hl = MockHighlight(doc)
        zoom_calls: List[str] = []
        plugin_calls: List[str] = []

        def reader_zooming(ev_name, key_name, overlay):
            if key_name in ("A", "S", "D", "Shift+RPgFwd"):
                zoom_calls.append(key_name)
                return True
            return False

        def bt_plugin(ev_name, key_name, overlay):
            plugin_calls.append(key_name)
            return key_name == "A"

        ov = OverlayHarness(
            doc, hl, MockSettings(), mode="two_tap",
            core_modules=[reader_zooming], plugins=[bt_plugin],
        )
        for key in ("A", "S", "D", "Shift+RPgFwd"):
            ov.key_event(key)
        self.assertEqual(zoom_calls, [])
        self.assertEqual(plugin_calls, ["A", "S", "D", "Shift+RPgFwd"])
        self.assertTrue(ov.open)

        # With only built-in modules present, unknown keys are simply dropped.
        ov_core_only = OverlayHarness(
            doc, hl, MockSettings(), mode="two_tap", core_modules=[reader_zooming],
        )
        self.assertFalse(ov_core_only.key_event("A"))
        self.assertEqual(zoom_calls, [])

    def test_recursive_plugin_key_forwarding_cannot_loop(self):
        doc = MockDoc(is_rolling=True, current_page=1)
        hl = MockHighlight(doc)
        calls = 0

        def looping_plugin(ev_name, key_name, overlay):
            nonlocal calls
            calls += 1
            overlay.send_event("KeyPress", "UnknownCustomKey")
            return True

        ov = OverlayHarness(doc, hl, MockSettings(), mode="two_tap", plugins=[looping_plugin])
        self.assertTrue(ov.key_event("UnknownCustomKey"))
        self.assertEqual(calls, 1)

    def test_auto_highlight_saves_directly_without_touching_koreader_settings(self):
        doc = MockDoc(is_rolling=True, words_by_coord={
            (1, 100, 200): {"text": "Alpha", "pos0": (1, 10), "pos1": (1, 15), "sboxes": [{"x": 100, "y": 200}]},
            (1, 300, 400): {"text": "Omega", "pos0": (1, 50), "pos1": (1, 55), "sboxes": [{"x": 300, "y": 400}]},
        })
        settings = MockSettings({
            "default_highlight_action": "ask",
            "highlight_action_on_single_word": False,
        })

        # Multi-word selection with auto_highlight=True saves directly & skips pre-dialog e-ink flush
        hl_multi = MockHighlight(doc)
        ov_multi = OverlayHarness(doc, hl_multi, settings, mode="two_tap", auto_highlight=True)
        ov_multi.tap(100, 200)
        ov_multi.tap(300, 400)
        self.assertFalse(ov_multi.open)
        self.assertFalse(ov_multi.eink_flushed)
        self.assertEqual(hl_multi.actions_called, ["saveHighlight(true)", "clear"])

        # Single-word selection with auto_highlight=True also saves directly (bypasses dictionary)
        hl_single = MockHighlight(doc)
        ov_single = OverlayHarness(doc, hl_single, settings, mode="two_tap", auto_highlight=True)
        ov_single.tap(100, 200)
        ov_single.tap(100, 200)
        self.assertFalse(ov_single.open)
        self.assertFalse(hl_single.is_word_selection)
        self.assertEqual(hl_single.actions_called, ["saveHighlight(true)", "clear"])

        # Drag mode with auto_highlight=True also saves directly
        hl_drag = MockHighlight(doc)
        ov_drag = OverlayHarness(doc, hl_drag, settings, mode="drag", auto_highlight=True)
        ov_drag.swipe("east", {"x": 100, "y": 300}, {"x": 450, "y": 300})
        self.assertFalse(ov_drag.open)
        self.assertEqual(hl_drag.actions_called, ["saveHighlight(true)", "clear"])

        # Global KOReader settings untouched; turning auto_highlight off restores normal popup/dictionary
        self.assertEqual(settings.read_setting("default_highlight_action"), "ask")
        self.assertFalse(settings.is_true("highlight_action_on_single_word"))
        hl_normal = MockHighlight(doc)
        ov_normal = OverlayHarness(doc, hl_normal, settings, mode="two_tap", auto_highlight=False)
        ov_normal.tap(100, 200)
        ov_normal.tap(300, 400)
        self.assertTrue(ov_normal.eink_flushed)
        self.assertEqual(hl_normal.actions_called, ["onShowHighlightMenu"])

    def test_toggle_auto_highlight_dispatcher_action_works_while_overlay_active(self):
        doc = MockDoc(is_rolling=True, words_by_coord={
            (1, 100, 200): {"text": "Alpha", "pos0": (1, 10), "pos1": (1, 15), "sboxes": [{"x": 100, "y": 200}]},
            (1, 300, 400): {"text": "Omega", "pos0": (1, 50), "pos1": (1, 55), "sboxes": [{"x": 300, "y": 400}]},
        })
        hl = MockHighlight(doc)

        def bt_plugin(ev_name, key_name, overlay):
            if key_name == "BTurner_toggle":
                overlay.send_event("QuickSelectToggleAutoHighlight")
                return True
            if key_name == "BTurner_off":
                overlay.send_event("QuickSelectToggleAutoHighlight", False)
                return True
            return False

        ov = OverlayHarness(
            doc, hl, MockSettings({"default_highlight_action": "ask"}),
            mode="two_tap", auto_highlight=False, plugins=[bt_plugin],
        )
        ov.tap(100, 200)
        # Toggle on mid-selection via Bluetooth Configurator Dispatcher action
        self.assertTrue(ov.key_event("BTurner_toggle"))
        self.assertTrue(ov.auto_highlight)
        self.assertTrue(ov.open)
        # Explicit setter (false) switches back off, then toggle switches on again
        self.assertTrue(ov.key_event("BTurner_off"))
        self.assertFalse(ov.auto_highlight)
        self.assertTrue(ov.key_event("BTurner_toggle"))
        self.assertTrue(ov.auto_highlight)
        # Completing selection now saves highlight directly
        ov.tap(300, 400)
        self.assertFalse(ov.open)
        self.assertEqual(hl.actions_called, ["saveHighlight(true)", "clear"])
        self.assertEqual(
            ov.notifications,
            ["auto_highlight:True", "auto_highlight:False", "auto_highlight:True"],
        )

    def test_dispatcher_auto_highlight_registration_and_notification(self):
        main_src = (ROOT / "main.lua").read_text(encoding="utf-8")
        self.assertIn('Dispatcher:registerAction("quick_select_toggle_auto_highlight"', main_src)
        self.assertIn('Dispatcher:registerAction("quick_select_set_auto_highlight"', main_src)
        self.assertIn('event = "QuickSelectToggleAutoHighlight"', main_src)
        self.assertIn("args = { true, false }", main_src)
        self.assertIn("Notification:notify(", main_src)
        self.assertIn("self.overlay.auto_highlight = value", main_src)

    def test_eink_flush_precedes_complete_selection(self):
        """Verify overlay flushes selection to e-ink EPDC before opening highlight dialog."""
        overlay_src = (ROOT / "quickselect_overlay.lua").read_text(encoding="utf-8")
        close_idx = overlay_src.index('UIManager:close(self, "ui", close_region)')
        repaint_idx = overlay_src.index("UIManager:forceRePaint()")
        vsync_idx = overlay_src.index("UIManager:waitForVSync()")
        yield_idx = overlay_src.index("UIManager:yieldToEPDC()")
        complete_idx = overlay_src.index("Engine.completeSelection(highlight, G_reader_settings, self.auto_highlight)")
        self.assertLess(close_idx, repaint_idx)
        self.assertLess(repaint_idx, vsync_idx)
        self.assertLess(vsync_idx, yield_idx)
        self.assertLess(yield_idx, complete_idx)


if __name__ == "__main__":
    unittest.main(verbosity=2)
