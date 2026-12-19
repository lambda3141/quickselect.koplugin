# Quick Select (`quickselect.koplugin`)

Version 0.1.5

Selecting a long paragraph or a passage that crosses a page break in KOReader is clunky. You either have to long-press and drag across sluggish e-ink refreshes, or sit through two separate long-press timers in Select mode.

Quick Select gets rid of the long-press. Trigger it with a gesture (a corner tap, a swipe or whatever you bind in Gesture Manager), then tap the first word and tap the last word. You can still swipe or use page-turn keys to flip pages in between, and once you're done it drops you right back into normal reading.

If you'd rather drag, there's a drag mode in the plugin settings that lets you highlight immediately without holding down first.

## Features

- **Gesture Manager integration:** Registers **Quick select** (`quick_select`), **Quick select: toggle highlight immediately** (`quick_select_toggle_auto_highlight`), and **Quick select: set highlight immediately** (`quick_select_set_auto_highlight`) via KOReader's `Dispatcher`, so you can bind them to gestures, QuickMenu system actions, Profiles, or Bluetooth remote buttons (for example via Bluetooth Configurator). While Quick Select is active it captures all touches, so cancel with the badge or the Back key rather than by repeating a touch gesture.
- **Two selection modes (either/or setting under Tools → Quick select):**
  - **Two-tap (default):** Tap the first word to highlight and anchor it, then tap the last word (forward or backward, on the same page or across pages for both EPUB and PDF). Tapping the same word twice (or double-tapping) selects that single word. Between taps, swipes and pans go to KOReader's own reader, so you can turn pages exactly as you normally would (respecting RTL, inverse reading order and "disable swipe page turns"), scroll in EPUB scroll mode or PDF continuous mode, or use hardware page-turn keys, Bluetooth page turners (including remotes mapped via Bluetooth Configurator, Kobo/Kindle Bluetooth plugins, or standard HID apps like Bookmote/Emote), and network page-turner companions. If the end word can't be reached (for example a PDF page in between has no text layer), a short notice tells you so and your start word is kept.
  - **Drag:** Touch and drag immediately without holding for 500 ms. Handles `pan`, `pan_release`, `swipe`, `multiswipe`, and `hold` events so fast single-line flicks and slow multi-line drags both finish reliably, while keeping KOReader's built-in EPUB corner auto-scroll. Before a drag begins, hardware and Bluetooth page-turn buttons can also turn pages.
- **One-shot exit:** Automatically exits selection mode and restores normal page-turn touches as soon as a selection finishes.
- **Configurable corner cancel badge:** Displays a compact status badge (`Tap start ×`, `Tap end ×`, or `Drag text ×`) in your chosen corner (`Top left`, `Top right`, `Bottom left`, or `Bottom right`, defaulting to `Top right`). Automatically avoids the bottom status bar and refreshes only the badge region on e-ink. Tapping the badge (or pressing the Back key) cancels selection mode and clears any partial highlight.
- **Forgiving empty-space taps:** Tapping blank margins or whitespace keeps selection mode active (preserving your tap-1 anchor if already set) instead of cancelling unexpectedly.
- **Optional instant highlighting (or use your existing KOReader highlight setting):** By default, Quick Select respects `default_highlight_action` and `highlight_action_on_single_word` (opening the highlight popup, dictionary lookup, immediate highlight, note, translate, Wikipedia, or search; if `Long-press on text` is set to **Do nothing**, Quick Select opens the standard highlight popup). Enabling **Highlight immediately** under **Tools → Quick select** makes Quick Select save a highlight directly on completion (for both multi-word and single-word selections, with no popup) while leaving KOReader's normal long-press menu unchanged.

## Supported Devices & Formats

- **Devices:** Any touch-capable device running KOReader (Kindle, Kobo, PocketBook, Boox/Android, Linux, macOS, etc.), including grayscale e-ink and color RGB screens.
- **Formats:** Both reflowable CREngine documents (EPUB, FB2, MOBI, AZW3, TXT, HTML, etc.) and fixed-layout documents (PDF, DjVu, including PDF reflow mode).

## Installation

1. Download `quickselect.koplugin.zip` from the [Releases](../../releases) page (or clone this repository) and extract `quickselect.koplugin` into your KOReader `plugins/` directory:
   - **Kindle:** `/mnt/us/koreader/plugins/quickselect.koplugin/`
   - **Kobo:** `.adds/koreader/plugins/quickselect.koplugin/`
   - **Android:** `/sdcard/koreader/plugins/quickselect.koplugin/`
   - **Desktop / Linux:** `~/.config/koreader/plugins/quickselect.koplugin/`
2. Restart KOReader and open any book.
3. Bind **Quick select** to a gesture in **Settings → Taps and gestures → Gesture manager** (for example, a corner tap or diagonal swipe).

## Usage & Settings

Open the top menu while reading a book and go to **Tools → Quick select**:

- **Start quick select:** Enter one-shot selection mode directly from the menu.
- **Selection mode:** Choose `Two-tap` (default) or `Drag`.
- **Badge corner:** Choose `Top left`, `Top right` (default), `Bottom left`, or `Bottom right`.
- **Highlight immediately:** Toggle (off by default). When enabled, completing Quick Select immediately saves a highlight without opening the highlight popup or color/style prompt, while normal long-press selection outside Quick Select still behaves as configured in KOReader.

Settings are saved globally in `<KOReader settings dir>/quick_select.lua`.

## How It Works

1. `main.lua` subclasses `WidgetContainer` (`is_doc_only = true`), persists settings via `LuaSettings`, registers the `quick_select` Dispatcher action and **Tools → Quick select** menu, and hooks document/power/resize lifecycle events (`onCloseDocument`, `onSuspend`, `onCloseWidget`, `onSetDimensions`, `onRestoreDimensions`).
2. `quickselect_overlay.lua` pushes a non-fullscreen (`covers_fullscreen = false`, `disable_double_tap = true`, `stop_events_propagation = true`) `InputContainer` overlay onto `UIManager`. Disabling double-tap while the overlay is shown removes KOReader's 300 ms double-tap wait so every tap lands immediately, and `UIManager:close` automatically restores `ReaderUI`'s previous double-tap setting.
3. `quickselect_engine.lua` handles word lookup, lightweight temporary anchoring (avoiding dummy PDF annotation writes on tap 1), single-page and cross-page span merging via CREngine XPointers and KoptInterface native PDF coordinates, drag delegation through `ReaderHighlight:onHoldPan`, and `default_highlight_action` dispatch. In two-tap mode the overlay hands swipes and pans to `ReaderRolling`/`ReaderPaging` (`onSwipe`, `onPan`, `onPanRelease`) so page turning and scrolling behave exactly like the reader.

## Development & Tests

Run the local verification scripts from the plugin root (requires Python 3.10+):

```bash
python tests/check_lua.py --strict
python tests/test_quickselect.py
```

- `tests/check_lua.py` — Runs `luajit`/`luac` when available on `PATH` and performs a Python-based Lua 5.1/LuaJIT tokenizer, block-balance checker, `require` validator, and API contract verifier.
- `tests/test_quickselect.py` — Unit tests verifying selection mode state transitions, two-tap same-word/same-page/cross-page EPUB & PDF merging, drag speed variants (`pan`, `pan_release`, `swipe`, `multiswipe`, `hold`), swipe/pan delegation to the reader (RTL, inverse reading order, disabled swipes, scroll mode), PDF merge failure notice, corner badge geometry + footer avoidance, `default_highlight_action` edge cases (`nothing`, `select`, single-word dictionary), and cleanup guarantees.

## License

MIT License — Copyright (c) 2026 lambda3141. See [LICENSE](LICENSE).
