# Changelog

All notable changes to `quickselect.koplugin` are documented in this file.

## [0.1.5] - 2026-12-19

### Added
- **Dispatcher actions for "Highlight immediately"**: Registered `Quick select: toggle highlight immediately` (`quick_select_toggle_auto_highlight`) and `Quick select: set highlight immediately` (`quick_select_set_auto_highlight`, on/off) with KOReader's `Dispatcher` so they appear in Bluetooth Configurator, Gesture Manager, QuickMenu's System actions, and Profiles. Shows an on/off notification when triggered and updates an active Quick Select session live if toggled mid-selection.

## [0.1.4] - 2026-12-18

### Fixed
- **Keys no longer leak into KOReader's own reader modules while Quick Select is active**: Unhandled keys are now forwarded only to plugins (such as Bluetooth remote plugins), not to built-in reader modules. Previously keys such as `A`, `S`, `D` or `Shift+PgFwd` on keyboard devices (including Bluetooth keyboards) could change PDF zoom in the middle of a selection.

## [0.1.3] - 2026-12-18

### Added
- **Bluetooth and remote page turner support while Quick Select is active**: Page-turner buttons now turn pages during two-tap selection (preserving and restoring the tap-1 anchor) and in drag mode before a drag begins. Works with Bluetooth Configurator (Android), Kobo/Kindle Bluetooth plugins, standard Bluetooth HID remotes and companion apps (such as Bookmote and Emote, including on touch-only devices without built-in hardware keys), and direct `GotoViewRel` network remotes. Pressing a remote button bound to Quick Select or Back while active cancels selection cleanly.
- **Highlight immediately toggle (Tools → Quick select)**: Optional setting (off by default) that saves a highlight immediately when Quick Select completes (for both multi-word and single-word selections, with no popup or color/style prompt), while leaving KOReader's normal long-press text selection menu unchanged.

## [0.1.2] - 2026-12-14

### Fixed
- **Scrolling between taps in scroll mode**: In two-tap mode, vertical pans and swipes are now handed to KOReader's reader, so EPUB scroll mode and PDF continuous mode can scroll between tap 1 and tap 2. Before, pans were swallowed and only page-turn keys could move the view.
- **Swipe page turns follow every reader setting**: Two-tap swipes now go through `ReaderRolling`/`ReaderPaging:onSwipe` instead of a re-implemented direction calculation, so "disable swipe page turns" and the reader's pan/swipe bookkeeping are respected.
- **Silent failure on tap 2**: When the end word can't be merged (for example a PDF page in between has no text layer), a notice now explains it instead of nothing happening.
- **Single-word highlight action**: With "highlight action on single word" enabled, the selection is no longer flagged as a single word when the highlight action runs, matching `ReaderHighlight:onHoldRelease`.

### Changed
- README no longer claims that repeating the trigger gesture cancels: the overlay captures all touches, so cancel with the badge or Back.
- Release workflow fails if the pushed tag doesn't match the version in `_meta.lua`.

### Removed
- Unreachable `double_tap` handler (double tap is disabled while the overlay is shown; a quick double tap arrives as two taps), `Engine.computeSwipePageDelta` and the unused `Engine.flipDirectionIfMirrored`.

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
