local BD = require("ui/bidi")
local Blitbuffer = require("ffi/blitbuffer")
local Device = require("device")
local Event = require("ui/event")
local Font = require("ui/font")
local FrameContainer = require("ui/widget/container/framecontainer")
local Geom = require("ui/geometry")
local InputContainer = require("ui/widget/container/inputcontainer")
local Notification = require("ui/widget/notification")
local Size = require("ui/size")
local TextWidget = require("ui/widget/textwidget")
local UIManager = require("ui/uimanager")
local _ = require("gettext")

local Screen = Device.screen

local Engine = require("quickselect_engine")

local QuickSelectOverlay = InputContainer:extend{
    name = "quickselect_overlay",
    covers_fullscreen = false,
    disable_double_tap = true,
    stop_events_propagation = true,
    ui = nil,
    view = nil,
    mode = Engine.DEFAULT_MODE,
    badge_corner = Engine.DEFAULT_CORNER,
    on_close_callback = nil,
}

function QuickSelectOverlay:init()
    self.mode = Engine.normalizeMode(self.mode)
    self.badge_corner = Engine.normalizeCorner(self.badge_corner)
    self.anchor = nil
    self._drag_active = false
    self._badge_touch = false
    self._closing = false

    self.dimen = Geom:new{
        x = 0,
        y = 0,
        w = Screen:getWidth(),
        h = Screen:getHeight(),
    }

    self:buildBadge(self:getDefaultBadgeText())
    self:setupTouchZones()
    self:registerKeyEvents()
end

function QuickSelectOverlay:getDefaultBadgeText()
    if self.mode == "drag" then
        return _("Drag text ×")
    end
    if self.anchor then
        return _("Tap end ×")
    end
    return _("Tap start ×")
end

function QuickSelectOverlay:getFooterHeight()
    if self.view and self.view.footer_visible and self.view.footer and self.view.footer.getHeight then
        local fh = self.view.footer:getHeight()
        if fh and fh > 0 then
            return fh
        end
    end
    return 0
end

function QuickSelectOverlay:buildBadge(text)
    self.badge_text = text
    local label = TextWidget:new{
        text = text,
        face = Font:getFace("smallinfofont"),
        bold = true,
        fgcolor = Blitbuffer.COLOR_BLACK,
    }
    self.badge_frame = FrameContainer:new{
        background = Blitbuffer.COLOR_WHITE,
        color = Blitbuffer.COLOR_BLACK,
        bordersize = Size.border.window,
        radius = Size.radius.window,
        padding_top = Size.padding.small,
        padding_bottom = Size.padding.small,
        padding_left = Size.padding.default,
        padding_right = Size.padding.default,
        margin = 0,
        label,
    }
    self:recomputeBadgeRect()
end

function QuickSelectOverlay:recomputeBadgeRect()
    local screen_w = self.dimen and self.dimen.w or Screen:getWidth()
    local screen_h = self.dimen and self.dimen.h or Screen:getHeight()
    local size = self.badge_frame:getSize()
    local margin = Size.padding.large
    local footer_h = self:getFooterHeight()
    local bx, by = Engine.computeBadgePosition(
        self.badge_corner,
        screen_w,
        screen_h,
        size.w,
        size.h,
        margin,
        footer_h
    )
    self.badge_rect = Geom:new{
        x = bx,
        y = by,
        w = size.w,
        h = size.h,
    }
end

function QuickSelectOverlay:getBadgeRefreshRegion()
    if not self.badge_rect then
        return nil
    end
    local pad = Size.border.window
    local screen_w = self.dimen and self.dimen.w or Screen:getWidth()
    local screen_h = self.dimen and self.dimen.h or Screen:getHeight()
    local rx = math.max(0, self.badge_rect.x - pad)
    local ry = math.max(0, self.badge_rect.y - pad)
    local rw = math.min(screen_w - rx, self.badge_rect.w + pad * 2)
    local rh = math.min(screen_h - ry, self.badge_rect.h + pad * 2)
    return Geom:new{ x = rx, y = ry, w = rw, h = rh }
end

function QuickSelectOverlay:updateBadgeText(new_text)
    if new_text == self.badge_text then
        return
    end
    local old_region = self:getBadgeRefreshRegion()
    self:buildBadge(new_text)
    local new_region = self:getBadgeRefreshRegion()
    local dirty_region = (old_region and new_region) and Geom.boundingBox({ old_region, new_region })
        or new_region or old_region
    UIManager:setDirty("all", "ui", dirty_region)
end

function QuickSelectOverlay:isOnBadge(pos)
    return Engine.isPointInRect(pos, self.badge_rect, Size.padding.default)
end

function QuickSelectOverlay:getSize()
    return self.dimen
end

function QuickSelectOverlay:paintTo(bb, x, y)
    if self.badge_frame and self.badge_rect then
        self.badge_frame:paintTo(bb, (x or 0) + self.badge_rect.x, (y or 0) + self.badge_rect.y)
    end
end

function QuickSelectOverlay:setupTouchZones()
    if not Device:isTouchDevice() then
        return
    end
    local pan_rate = G_reader_settings:readSetting("hold_pan_rate")
    if not pan_rate then
        pan_rate = Screen.low_pan_rate and 5.0 or 30.0
    end
    local full_screen = { ratio_x = 0, ratio_y = 0, ratio_w = 1, ratio_h = 1 }

    self:registerTouchZones({
        {
            id = "quickselect_touch",
            ges = "touch",
            screen_zone = full_screen,
            handler = function(ges) return self:onTouch(ges) end,
        },
        {
            id = "quickselect_tap",
            ges = "tap",
            screen_zone = full_screen,
            handler = function(ges) return self:onTap(ges) end,
        },
        {
            id = "quickselect_pan",
            ges = "pan",
            rate = pan_rate,
            screen_zone = full_screen,
            handler = function(ges) return self:onPan(ges) end,
        },
        {
            id = "quickselect_pan_release",
            ges = "pan_release",
            screen_zone = full_screen,
            handler = function(ges) return self:onPanRelease(ges) end,
        },
        {
            id = "quickselect_swipe",
            ges = "swipe",
            screen_zone = full_screen,
            handler = function(ges) return self:onSwipe(ges) end,
        },
        {
            id = "quickselect_multiswipe",
            ges = "multiswipe",
            screen_zone = full_screen,
            handler = function(ges) return self:onMultiswipe(ges) end,
        },
        {
            id = "quickselect_hold",
            ges = "hold",
            screen_zone = full_screen,
            handler = function(ges) return self:onHold(ges) end,
        },
        {
            id = "quickselect_hold_pan",
            ges = "hold_pan",
            rate = pan_rate,
            screen_zone = full_screen,
            handler = function(ges) return self:onHoldPan(ges) end,
        },
        {
            id = "quickselect_hold_release",
            ges = "hold_release",
            screen_zone = full_screen,
            handler = function(ges) return self:onHoldRelease(ges) end,
        },
    })
end

function QuickSelectOverlay:registerKeyEvents()
    self.key_events = {}
    if not Device:hasKeys() then
        return
    end
    self.key_events.Cancel = { { Device.input.group.Back } }

    if self.mode == "two_tap" then
        local prev_key, next_key = "Left", "Right"
        if BD.mirroredUILayout() then
            next_key, prev_key = prev_key, next_key
        end
        self.key_events.PageForward = { { Device.input.group.PgFwd }, event = "TurnPage", args = 1 }
        self.key_events.PageBackward = { { Device.input.group.PgBack }, event = "TurnPage", args = -1 }
        self.key_events.KeyNext = { { next_key }, event = "TurnPage", args = 1 }
        self.key_events.KeyPrev = { { prev_key }, event = "TurnPage", args = -1 }
    end
end

--- The reader module that turns pages and scrolls: ReaderRolling for
--- reflowable documents, ReaderPaging for PDF/DjVu.
function QuickSelectOverlay:getPager()
    if not self.ui then
        return nil
    end
    return self.ui.rolling or self.ui.paging
end

--- Redraw the tap-1 anchor after the view has moved.
function QuickSelectOverlay:restoreAnchor()
    if self.anchor and self.ui and self.ui.highlight then
        Engine.restoreAnchorVisual(self.ui.highlight, self.anchor)
    end
end

function QuickSelectOverlay:onTurnPage(diff)
    if self.mode ~= "two_tap" or not self.ui or not diff then
        return true
    end
    self.ui:handleEvent(Event:new("GotoViewRel", diff))
    self:restoreAnchor()
    return true
end

function QuickSelectOverlay:finishAndClose(should_complete)
    if self._closing then
        return
    end
    self._closing = true
    local highlight = self.ui and self.ui.highlight
    local close_region = self:getBadgeRefreshRegion()

    self.anchor = nil
    self._drag_active = false
    self._badge_touch = false

    if self.on_close_callback then
        self.on_close_callback(self)
    end
    UIManager:close(self, "ui", close_region)

    if should_complete and highlight then
        if Device:hasEinkScreen() and Engine.hasSelectionContent(highlight.selected_text) then
            -- Flush the merged selection highlight and badge removal to the e-ink
            -- controller before opening the highlight popup or action so the EPDC
            -- does not merge or optimize out the selection highlight behind the dialog.
            UIManager:setDirty(highlight.dialog, "ui")
            UIManager:forceRePaint()
            UIManager:waitForVSync()
            UIManager:yieldToEPDC()
        end
        Engine.completeSelection(highlight, G_reader_settings)
    elseif highlight then
        highlight:clear()
    end
end

function QuickSelectOverlay:onCancel()
    self:finishAndClose(false)
    return true
end

function QuickSelectOverlay:onClose()
    self:finishAndClose(false)
    return true
end

function QuickSelectOverlay:onSuspend()
    self:finishAndClose(false)
    -- Return false so KOReader continues normal suspend handling.
    return false
end

function QuickSelectOverlay:onSetDimensions(dimen)
    if not dimen then
        return
    end
    self.dimen = Geom:new{ x = 0, y = 0, w = dimen.w, h = dimen.h }
    self:recomputeBadgeRect()
    self:updateTouchZonesOnScreenResize(self.dimen)
end

QuickSelectOverlay.onRestoreDimensions = QuickSelectOverlay.onSetDimensions

function QuickSelectOverlay:onTouch(ges)
    self._badge_touch = ges and ges.pos and self:isOnBadge(ges.pos) or false
    return true
end

function QuickSelectOverlay:onTap(ges)
    if not ges or not ges.pos then
        return true
    end
    if self:isOnBadge(ges.pos) then
        return self:onCancel()
    end

    if self.mode == "drag" then
        -- Stay in selection mode on accidental taps in drag mode.
        self._drag_active = false
        self._badge_touch = false
        return true
    end

    -- Two-tap mode
    local highlight = self.ui and self.ui.highlight
    if not highlight then
        return self:onCancel()
    end

    local sel, page_pos, link = Engine.selectWordAtScreenPos(highlight, ges.pos, ges)
    if not sel then
        -- Tapped empty space: stay in selection mode and preserve tap-1 visual if present.
        if self.anchor then
            Engine.restoreAnchorVisual(highlight, self.anchor)
        end
        return true
    end

    if not self.anchor then
        -- First tap: highlight start word and store lightweight temporary anchor.
        Engine.applyWordVisual(highlight, sel, page_pos, link)
        self.anchor = {
            pos0 = sel.pos0,
            pos1 = sel.pos1,
            text = sel.text,
            sboxes = sel.sboxes,
            pboxes = sel.pboxes,
            page_pos = page_pos,
            selected_link = link,
        }
        self:updateBadgeText(self:getDefaultBadgeText())
        return true
    end

    -- Second tap: merge span between anchor and end word (or single word if same word).
    -- (A quick double tap arrives here as two taps on the same word: disable_double_tap
    -- means KOReader never emits double_tap while the overlay is shown.)
    local merged = Engine.mergeTwoTapSelection(highlight, self.anchor, sel, page_pos, link)
    if not merged then
        Engine.restoreAnchorVisual(highlight, self.anchor)
        self:notifyMergeFailed()
        return true
    end
    self:finishAndClose(true)
    return true
end

--- Tell the user why tap 2 did nothing, instead of silently staying on "Tap end".
function QuickSelectOverlay:notifyMergeFailed()
    local text
    if self.ui and self.ui.paging then
        text = _("Couldn't select up to this word. A page in between may have no text layer.")
    else
        text = _("Couldn't select up to this word.")
    end
    UIManager:show(Notification:new{ text = text })
end

function QuickSelectOverlay:onPan(ges)
    if self.mode ~= "drag" then
        -- Two-tap mode: let the reader handle vertical pans, so scroll mode (EPUB)
        -- and continuous mode (PDF) can still scroll between tap 1 and tap 2.
        -- In page mode, the reader ignores these pans.
        local pager = self:getPager()
        if ges and pager and pager.onPan then
            pager:onPan(nil, ges)
        end
        return true
    end
    if not ges or not ges.pos then
        return true
    end
    if self._badge_touch then
        return true
    end
    local highlight = self.ui and self.ui.highlight
    if not highlight then
        return true
    end

    if not self._drag_active then
        local start_pos = ges.start_pos or ges.pos
        if self:isOnBadge(start_pos) then
            self._badge_touch = true
            return true
        end
        if Engine.startDrag(highlight, start_pos, ges, G_reader_settings) then
            self._drag_active = true
        else
            return true
        end
    end

    Engine.updateDrag(highlight, ges.pos, G_reader_settings)
    return true
end

function QuickSelectOverlay:finishDrag(end_pos, start_pos, ges)
    local highlight = self.ui and self.ui.highlight
    if not highlight then
        self._drag_active = false
        self._badge_touch = false
        return true
    end

    if self._badge_touch then
        self._drag_active = false
        self._badge_touch = false
        return true
    end

    if not self._drag_active and start_pos then
        if self:isOnBadge(start_pos) then
            self._badge_touch = false
            return true
        end
        if Engine.startDrag(highlight, start_pos, ges, G_reader_settings) then
            self._drag_active = true
        end
    end

    if self._drag_active and end_pos then
        Engine.updateDrag(highlight, end_pos, G_reader_settings)
    end

    self._drag_active = false
    self._badge_touch = false

    if Engine.hasSelectionContent(highlight.selected_text) then
        self:finishAndClose(true)
    else
        -- Dragged purely over blank space: stay in selection mode.
        highlight:clear()
    end
    return true
end

function QuickSelectOverlay:onPanRelease(ges)
    if self.mode ~= "drag" then
        -- Two-tap mode: let the reader finish (and apply) any scroll the pans started.
        local pager = self:getPager()
        if pager and pager.onPanRelease then
            pager:onPanRelease(nil, ges)
        end
        return true
    end
    return self:finishDrag(ges and ges.pos or nil, nil, ges)
end

function QuickSelectOverlay:onSwipe(ges)
    if not ges then
        return true
    end
    if self.mode == "two_tap" then
        -- Hand the swipe to the reader, so page turns follow every KOReader setting
        -- (RTL UI, inverse reading order, "disable swipe page turns") and a swipe
        -- that ends a scroll-mode pan is settled the way the reader expects.
        local pager = self:getPager()
        if pager and pager.onSwipe and pager:onSwipe(nil, ges) then
            self:restoreAnchor()
        end
        return true
    end

    -- In drag mode, fast drags emit swipe instead of pan_release.
    return self:finishDrag(ges.end_pos or ges.pos, ges.pos, ges)
end

function QuickSelectOverlay:onMultiswipe(ges)
    if not ges then
        return true
    end
    if self.mode == "drag" then
        -- Fast multi-direction drags (e.g. right then down across lines) emit multiswipe.
        return self:finishDrag(ges.end_pos or ges.pos, ges.pos, ges)
    end
    -- Two-tap mode: a pan that turned into a multiswipe gets no pan_release,
    -- so settle any scroll the reader had started (as ReaderRolling:onSwipe does).
    local pager = self:getPager()
    if pager and pager.onPanRelease then
        pager:onPanRelease()
    end
    return true
end

function QuickSelectOverlay:onHold(ges)
    if self.mode ~= "drag" or not ges or not ges.pos then
        return true
    end
    if self:isOnBadge(ges.pos) then
        self._badge_touch = true
        return true
    end
    local highlight = self.ui and self.ui.highlight
    if highlight and Engine.startDrag(highlight, ges.pos, ges, G_reader_settings) then
        self._drag_active = true
    end
    return true
end

function QuickSelectOverlay:onHoldPan(ges)
    if self.mode ~= "drag" then
        return true
    end
    return self:onPan(ges)
end

function QuickSelectOverlay:onHoldRelease(ges)
    if self.mode ~= "drag" then
        return true
    end
    return self:finishDrag(ges and ges.pos or nil, nil, ges)
end

return QuickSelectOverlay
