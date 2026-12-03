# Changelog

All notable changes to `quickselect.koplugin` are documented in this file.

## [0.1.1] - 2026-12-03

### Fixed
- **E-ink selection highlight visibility on completion**: Flush the merged selection highlight and badge removal to the e-ink display (`UIManager:forceRePaint()`, `UIManager:waitForVSync()`, and `UIManager:yieldToEPDC()`) before opening the highlight dialog or completion action. Fixes Kindle e-ink controllers optimizing out the full selection highlight when the second tap and highlight popup previously ran in the same refresh cycle.

## [0.1.0] - 2026-12-03

### Added
- **Gesture-triggered one-shot selection (`quick_select`)**: Registered a `Quick select` Dispatcher action for KOReader's Gesture Manager (and a `Start quick select` trigger under **Tools → Quick select**). Re-triggering the action while active cancels selection cleanly.
- **Two-tap mode (default)**: Tap the starting word to highlight and store a lightweight temporary anchor, then tap the ending word on the same page or another page (for both reflowable EPUB/CREngine and fixed-layout PDF/DjVu documents, including PDF reflow). Tapping the same word twice (or double-tapping) selects that single word. Horizontal swipes (respecting RTL and inverse reading order) and hardware page-turn keys turn pages anytime while active.
- **Drag mode**: Touch and drag immediately without waiting for KOReader's 500 ms long-press timer. Handles `pan`, `pan_release`, `swipe`, `multiswipe`, and `hold` events so both fast and slow drags complete cleanly without misfiring, while preserving KOReader's built-in EPUB corner auto-scroll.
- **Configurable corner cancel badge**: Minimal e-ink-friendly corner badge (`Tap start ×`, `Tap end ×`, or `Drag text ×`) configurable across `Top left`, `Top right` (default), `Bottom left`, and `Bottom right`, automatically staying clear of the reader footer and using regional `"ui"` refreshes to avoid full-screen flashes.
- **Native KOReader highlight integration**: Follows KOReader's existing `default_highlight_action` and `highlight_action_on_single_word` settings on completion, with safe handling when `default_highlight_action` is set to `"nothing"` (falls back to the highlight popup dialog) or `"select"` (prompts/saves highlight immediately).
- **Safe lifecycle cleanup**: Cancels selection mode and clears temporary highlights on Back key, badge tap, suspend, document close, or widget close, and updates overlay touch zones and badge placement on screen rotation/resize.

### Tests & Tooling
- Added `tests/check_lua.py` (Lua 5.1/LuaJIT syntax, block-balance, `require`, and API contract checker) and `tests/test_quickselect.py` (unit tests covering two-tap, multi-page EPUB/PDF, drag speed variants, RTL/inverse swipes, badge geometry, and highlight completion edge cases).
