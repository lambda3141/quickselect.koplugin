local BD = require("ui/bidi")
local Geom = require("ui/geometry")
local UIManager = require("ui/uimanager")
local logger = require("logger")

local Engine = {}

Engine.VALID_MODES = {
    two_tap = true,
    drag = true,
}

Engine.VALID_CORNERS = {
    top_left = true,
    top_right = true,
    bottom_left = true,
    bottom_right = true,
}

Engine.DEFAULT_MODE = "two_tap"
Engine.DEFAULT_CORNER = "top_right"

local function copyPos(pos)
    if type(pos) ~= "table" then
        return pos
    end
    return {
        page = pos.page,
        rotation = pos.rotation,
        x = pos.x,
        y = pos.y,
        zoom = pos.zoom,
    }
end

function Engine.normalizeMode(mode)
    if Engine.VALID_MODES[mode] then
        return mode
    end
    return Engine.DEFAULT_MODE
end

function Engine.normalizeCorner(corner)
    if Engine.VALID_CORNERS[corner] then
        return corner
    end
    return Engine.DEFAULT_CORNER
end

--- Compute relative page turn delta (+1 or -1) for a horizontal swipe,
--- matching KOReader's ReaderRolling:onSwipe and ReaderPaging:onSwipe logic.
function Engine.computeSwipePageDelta(direction, mirrored_ui, inverse_reading_order)
    if direction ~= "west" and direction ~= "east" then
        return nil
    end
    local effective_dir = direction
    if mirrored_ui then
        effective_dir = (direction == "west") and "east" or "west"
    end
    if effective_dir == "west" then
        return inverse_reading_order and -1 or 1
    elseif effective_dir == "east" then
        return inverse_reading_order and 1 or -1
    end
    return nil
end

--- Compute corner badge top-left coordinates within screen bounds,
--- staying clear of the reader footer when placed in a bottom corner.
function Engine.computeBadgePosition(corner, screen_w, screen_h, badge_w, badge_h, margin, footer_h)
    local c = Engine.normalizeCorner(corner)
    local m = margin or 0
    local fh = footer_h or 0
    local x = m
    local y = m

    if c == "top_right" or c == "bottom_right" then
        x = math.max(m, screen_w - badge_w - m)
    end
    if c == "bottom_left" or c == "bottom_right" then
        y = math.max(m, screen_h - fh - badge_h - m)
    end
    return x, y
end

function Engine.isPointInRect(pos, rect, pad)
    if not pos or not rect then
        return false
    end
    local p = pad or 0
    return pos.x >= (rect.x - p)
        and pos.x <= (rect.x + rect.w + p)
        and pos.y >= (rect.y - p)
        and pos.y <= (rect.y + rect.h + p)
end

--- Temporarily ensure ReaderView highlight selection is enabled during Quick Select
--- even if the user set KOReader's default long-press action to "Do nothing".
function Engine.withHighlightEnabled(highlight, fn)
    local hl_cfg = highlight and highlight.view and highlight.view.highlight
    local was_disabled = hl_cfg and hl_cfg.disabled or false
    if was_disabled then
        hl_cfg.disabled = false
    end
    local ok, r1, r2, r3 = pcall(fn)
    if was_disabled then
        hl_cfg.disabled = true
    end
    if not ok then
        logger.err("QuickSelect: selection operation failed:", r1)
        return false, r1
    end
    return true, r1, r2, r3
end

--- Temporarily run a PDF/DjVu native-position helper with text_wrap = 0,
--- restoring the original text_wrap setting even on error.
function Engine.withNativePdfCoords(doc, fn)
    local cfg = doc and doc.configurable
    local prev_wrap = cfg and cfg.text_wrap
    if cfg and prev_wrap ~= nil then
        cfg.text_wrap = 0
    end
    local ok, r1, r2, r3 = pcall(fn)
    if cfg and prev_wrap ~= nil then
        cfg.text_wrap = prev_wrap
    end
    if not ok then
        logger.err("QuickSelect: native PDF coordinate operation failed:", r1)
        return false, r1
    end
    return true, r1, r2, r3
end

function Engine.buildWordSelection(word, fallback_pos)
    if not word then
        return nil
    end
    local pos = word.pos or fallback_pos
    local pos0 = word.pos0 or copyPos(pos)
    local pos1 = word.pos1 or copyPos(pos)
    if not pos0 or not pos1 then
        return nil
    end
    return {
        text = word.word or "",
        pos0 = pos0,
        pos1 = pos1,
        sboxes = word.sbox and { word.sbox } or nil,
        pboxes = word.pbox and { word.pbox } or nil,
    }
end

function Engine.hasSelectionContent(sel)
    if type(sel) ~= "table" then
        return false
    end
    if sel.text and sel.text ~= "" then
        return true
    end
    if sel.sboxes and #sel.sboxes > 0 then
        return true
    end
    if sel.pboxes and #sel.pboxes > 0 then
        return true
    end
    return false
end

--- Look up the word at a screen coordinate without opening ImageViewer or PanelZoom.
function Engine.selectWordAtScreenPos(highlight, screen_pos, ges)
    if not highlight or not highlight.ui or not highlight.ui.document or not highlight.view then
        return nil, nil, nil
    end
    local page_pos = highlight.view:screenToPageTransform(screen_pos)
    if not page_pos then
        return nil, nil, nil
    end

    local doc = highlight.ui.document
    local ok, word = pcall(doc.getWordFromPosition, doc, page_pos)
    if not ok or not word then
        if highlight.ui.rolling and doc.clearSelection then
            pcall(doc.clearSelection, doc)
        end
        return nil, page_pos, nil
    end

    local sel = Engine.buildWordSelection(word, page_pos)
    if not sel then
        if highlight.ui.rolling and doc.clearSelection then
            pcall(doc.clearSelection, doc)
        end
        return nil, page_pos, nil
    end

    local link = nil
    if ges and highlight.ui.link and highlight.ui.link.getLinkFromGes then
        local ok_link, found_link = pcall(highlight.ui.link.getLinkFromGes, highlight.ui.link, ges)
        if ok_link and found_link then
            link = found_link
        end
    end

    if highlight.ui.languagesupport and highlight.ui.languagesupport:hasActiveLanguagePlugins() then
        local ok_lang, improved = pcall(highlight.ui.languagesupport.improveWordSelection,
            highlight.ui.languagesupport, sel)
        if ok_lang and improved then
            sel = improved
        end
    end

    return sel, page_pos, link
end

--- Apply and draw a single-word selection on ReaderHighlight.
function Engine.applyWordVisual(highlight, sel, page_pos, link)
    highlight.hold_pos = page_pos
    highlight.is_word_selection = true
    highlight.selected_text = sel
    highlight.selected_link = link
    highlight.selected_text_start_xpointer = sel.pos0

    if highlight.ui.paging then
        highlight.view.highlight.temp[page_pos.page] = sel.sboxes
        UIManager:setDirty(highlight.dialog, "ui")
    else
        local region = (sel.sboxes and #sel.sboxes > 0) and Geom.boundingBox(sel.sboxes) or nil
        UIManager:setDirty(highlight.dialog, "ui", region)
    end
end

--- Restore visual highlight of the tap-1 anchor (e.g. after tapping empty space
--- or navigating back to the anchor's page).
function Engine.restoreAnchorVisual(highlight, anchor)
    if not highlight or not anchor or not highlight.ui or not highlight.ui.document then
        return
    end
    local doc = highlight.ui.document
    if highlight.ui.rolling then
        if anchor.pos0 and anchor.pos1 and doc.getTextFromXPointers then
            pcall(doc.getTextFromXPointers, doc, anchor.pos0, anchor.pos1, true)
            UIManager:setDirty(highlight.dialog, "ui")
        end
    elseif highlight.ui.paging then
        local anchor_page = anchor.pos0 and anchor.pos0.page
        if anchor_page and highlight.ui.paging.current_page == anchor_page and anchor.sboxes then
            highlight.view.highlight.temp[anchor_page] = anchor.sboxes
            UIManager:setDirty(highlight.dialog, "ui")
        end
    end
end

--- Check whether two word selections represent the same word.
function Engine.isSameWord(highlight, sel1, sel2)
    if not highlight or not sel1 or not sel2 or not sel1.pos0 or not sel2.pos0 then
        return false
    end
    local doc = highlight.ui and highlight.ui.document
    if not doc then
        return false
    end
    if highlight.ui.rolling then
        local c0 = doc:compareXPointers(sel1.pos0, sel2.pos0)
        local c1 = doc:compareXPointers(sel1.pos1, sel2.pos1)
        return c0 == 0 and c1 == 0
    else
        if sel1.pos0.page ~= sel2.pos0.page then
            return false
        end
        local ok, same = Engine.withNativePdfCoords(doc, function()
            local c0 = doc:comparePositions(sel1.pos0, sel2.pos0)
            local c1 = doc:comparePositions(sel1.pos1, sel2.pos1)
            return c0 == 0 and c1 == 0
        end)
        return ok and same == true
    end
end

--- Merge tap-1 anchor and tap-2 word into a complete ReaderHighlight selection.
--- Supports same word, forward/backward spans, and single-page/multi-page spans
--- for both CREngine (EPUB) and KoptInterface (PDF/DjVu).
function Engine.mergeTwoTapSelection(highlight, anchor, end_sel, end_page_pos, end_link)
    if not highlight or not anchor or not end_sel then
        return nil, false
    end
    local doc = highlight.ui and highlight.ui.document
    if not doc then
        return nil, false
    end

    if Engine.isSameWord(highlight, anchor, end_sel) then
        Engine.applyWordVisual(highlight, end_sel, end_page_pos, end_link or anchor.selected_link)
        return highlight.selected_text, true
    end

    if highlight.ui.rolling then
        local cmp0 = doc:compareXPointers(anchor.pos0, end_sel.pos0)
        local cmp1 = doc:compareXPointers(anchor.pos1, end_sel.pos1)
        if cmp0 == nil or cmp1 == nil then
            return nil, false
        end
        local new_pos0 = (cmp0 == 1) and anchor.pos0 or end_sel.pos0
        local new_pos1 = (cmp1 == 1) and end_sel.pos1 or anchor.pos1
        local new_boxes = doc:getScreenBoxesFromPositions(new_pos0, new_pos1, true)
        local new_text = doc:getTextFromXPointers(new_pos0, new_pos1, true)

        highlight.hold_pos = end_page_pos
        highlight.is_word_selection = false
        highlight.selected_link = nil
        highlight.selected_text_start_xpointer = new_pos0
        highlight.selected_text = {
            text = new_text or "",
            pos0 = new_pos0,
            pos1 = new_pos1,
            sboxes = new_boxes,
            pboxes = new_boxes,
        }
        UIManager:setDirty(highlight.dialog, "ui")
        return highlight.selected_text, false
    else
        local cur_page = end_page_pos and end_page_pos.page or (end_sel.pos0 and end_sel.pos0.page)
        local ok, merged = Engine.withNativePdfCoords(doc, function()
            local positions = { anchor.pos0, anchor.pos1, end_sel.pos0, end_sel.pos1 }
            table.sort(positions, function(p1, p2)
                return doc:comparePositions(p1, p2) == 1
            end)
            local new_pos0 = positions[1]
            local new_pos1 = positions[4]
            local new_text = ""
            local new_pboxes = nil
            local ext = nil
            local temp_pos0, temp_pos1

            if new_pos0.page == new_pos1.page then
                local text_boxes = doc:getTextFromPositions(new_pos0, new_pos1)
                if text_boxes then
                    new_text = text_boxes.text or ""
                    new_pboxes = text_boxes.pboxes
                end
                temp_pos0, temp_pos1 = new_pos0, new_pos1
            else
                ext = {}
                for page = new_pos0.page, new_pos1.page do
                    local item = highlight:getExtendedHighlightPage(new_pos0, new_pos1, page)
                    if item then
                        new_text = new_text .. (item.text or "")
                        ext[page] = {
                            pos0 = item.pos0,
                            pos1 = item.pos1,
                            pboxes = item.pboxes,
                        }
                        if page == cur_page then
                            temp_pos0, temp_pos1 = item.pos0, item.pos1
                        end
                    end
                end
            end
            return {
                text = new_text,
                pos0 = new_pos0,
                pos1 = new_pos1,
                pboxes = new_pboxes,
                ext = ext,
                temp_pos0 = temp_pos0,
                temp_pos1 = temp_pos1,
            }
        end)

        if not ok or not merged then
            return nil, false
        end

        local sboxes = nil
        if cur_page and merged.temp_pos0 and merged.temp_pos1 then
            sboxes = doc:getPageBoxesFromPositions(cur_page, merged.temp_pos0, merged.temp_pos1)
            highlight.view.highlight.temp[cur_page] = sboxes
        end

        highlight.hold_pos = end_page_pos
        highlight.is_word_selection = false
        highlight.selected_link = nil
        highlight.selected_text = {
            text = merged.text,
            pos0 = merged.pos0,
            pos1 = merged.pos1,
            sboxes = sboxes,
            pboxes = merged.pboxes,
            ext = merged.ext,
        }
        UIManager:setDirty(highlight.dialog, "ui")
        return highlight.selected_text, false
    end
end

--- Begin a drag selection at a screen coordinate without requiring a long-press timer.
--- Keeps hold_pos even if the drag starts slightly outside a word (e.g. near a line edge)
--- so panning into the line still captures text cleanly.
function Engine.startDrag(highlight, screen_pos, ges, settings)
    if not highlight or not screen_pos or not highlight.view then
        return false
    end
    highlight:clear()
    local page_pos = highlight.view:screenToPageTransform(screen_pos)
    if not page_pos then
        return false
    end

    highlight.hold_pos = page_pos
    highlight.allow_hold_pan_corner_scroll = false
    highlight.was_in_some_corner = nil
    if settings and settings.nilOrTrue then
        highlight.allow_corner_scroll = settings:nilOrTrue("highlight_corner_scroll")
    end

    local sel, resolved_pos, link = Engine.selectWordAtScreenPos(highlight, screen_pos, ges)
    if sel then
        Engine.applyWordVisual(highlight, sel, resolved_pos or page_pos, link)
    else
        highlight.is_word_selection = false
        highlight.selected_text = nil
        highlight.selected_link = nil
        highlight.selected_text_start_xpointer = nil
    end

    if highlight._resetHoldTimer then
        highlight:_resetHoldTimer(true)
    end
    return true
end

--- Update an ongoing drag selection to a new screen coordinate, reusing
--- ReaderHighlight:onHoldPan so EPUB corner auto-scroll continues to work.
function Engine.updateDrag(highlight, screen_pos, settings)
    if not highlight or not screen_pos then
        return false
    end
    if not highlight.hold_pos then
        return Engine.startDrag(highlight, screen_pos, nil, settings)
    end

    local ok = Engine.withHighlightEnabled(highlight, function()
        highlight:onHoldPan(nil, { pos = screen_pos })
    end)
    if highlight._resetHoldTimer then
        highlight:_resetHoldTimer(true)
    end
    return ok
end

--- Dispatch KOReader's configured highlight completion action once selection ends.
--- Respects default_highlight_action and highlight_action_on_single_word, with safe
--- handling for "nothing" (falls back to popup menu) and "select" (highlights immediately).
function Engine.completeSelection(highlight, settings)
    if not highlight then
        return false
    end
    if highlight._resetHoldTimer then
        highlight:_resetHoldTimer(true)
    end
    if not Engine.hasSelectionContent(highlight.selected_text) then
        highlight:clear()
        return false
    end

    local default_action = "ask"
    local action_on_single = false
    if settings then
        default_action = settings:readSetting("default_highlight_action", "ask")
        action_on_single = settings:isTrue("highlight_action_on_single_word")
    end

    if highlight.is_word_selection and not action_on_single then
        if not highlight.selected_text.sboxes then
            highlight.selected_text.sboxes = {}
        end
        highlight:lookupDictWord()
        return true
    end

    if default_action == "ask" or default_action == "nothing" then
        highlight:onShowHighlightMenu()
    elseif default_action == "highlight" or default_action == "select" then
        highlight:showHighlightPrompt()
    elseif default_action == "note" then
        highlight:addNote()
        highlight:onClose()
    elseif default_action == "translate" then
        highlight:translate()
    elseif default_action == "wikipedia" then
        highlight:lookupWikipedia()
        highlight:onClose()
    elseif default_action == "dictionary" then
        highlight:lookupDict()
        highlight:onClose(true)
    elseif default_action == "search" then
        highlight:onHighlightSearch()
    else
        highlight:onShowHighlightMenu()
    end
    return true
end

function Engine.flipDirectionIfMirrored(direction)
    return BD.flipDirectionIfMirroredUILayout(direction)
end

return Engine
