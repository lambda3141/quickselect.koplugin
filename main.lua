local DataStorage = require("datastorage")
local Device = require("device")
local Dispatcher = require("dispatcher")
local LuaSettings = require("luasettings")
local Notification = require("ui/widget/notification")
local UIManager = require("ui/uimanager")
local WidgetContainer = require("ui/widget/container/widgetcontainer")
local _ = require("gettext")

local Engine = require("quickselect_engine")
local QuickSelectOverlay = require("quickselect_overlay")

local MODE_LABELS = {
    two_tap = _("Two-tap"),
    drag = _("Drag"),
}

local CORNER_LABELS = {
    top_left = _("Top left"),
    top_right = _("Top right"),
    bottom_left = _("Bottom left"),
    bottom_right = _("Bottom right"),
}

local QuickSelect = WidgetContainer:extend{
    name = "quickselect",
    is_doc_only = true,
    settings_file = DataStorage:getSettingsDir() .. "/quick_select.lua",
}

function QuickSelect:init()
    self.overlay = nil
    self:loadSettings()
    self:onDispatcherRegisterActions()

    if self.ui and self.ui.menu then
        self.ui.menu:registerToMainMenu(self)
    end
end

function QuickSelect:loadSettings()
    self.settings = LuaSettings:open(self.settings_file)
    self.mode = Engine.normalizeMode(self.settings:readSetting("mode", Engine.DEFAULT_MODE))
    self.badge_corner = Engine.normalizeCorner(self.settings:readSetting("badge_corner", Engine.DEFAULT_CORNER))
    self.auto_highlight = self.settings:isTrue("auto_highlight")
end

function QuickSelect:saveSettings()
    if not self.settings then
        return
    end
    self.settings:saveSetting("mode", self.mode)
    self.settings:saveSetting("badge_corner", self.badge_corner)
    self.settings:saveSetting("auto_highlight", self.auto_highlight)
    self.settings:flush()
end

function QuickSelect:onFlushSettings()
    -- Global settings are flushed immediately on user changes so disabling and
    -- deleting plugin settings will not recreate the settings file on close.
end

function QuickSelect:setMode(mode)
    local normalized = Engine.normalizeMode(mode)
    if self.mode == normalized then
        return
    end
    self.mode = normalized
    self:saveSettings()
end

function QuickSelect:setBadgeCorner(corner)
    local normalized = Engine.normalizeCorner(corner)
    if self.badge_corner == normalized then
        return
    end
    self.badge_corner = normalized
    self:saveSettings()
end

function QuickSelect:setAutoHighlight(enabled)
    local value = enabled == true
    if self.auto_highlight == value then
        return
    end
    self.auto_highlight = value
    if self.overlay then
        self.overlay.auto_highlight = value
    end
    self:saveSettings()
end

function QuickSelect:onDispatcherRegisterActions()
    Dispatcher:registerAction("quick_select", {
        category = "none",
        event = "QuickSelectStart",
        title = _("Quick select"),
        reader = true,
    })
    Dispatcher:registerAction("quick_select_toggle_auto_highlight", {
        category = "none",
        event = "QuickSelectToggleAutoHighlight",
        title = _("Quick select: toggle highlight immediately"),
        reader = true,
    })
    Dispatcher:registerAction("quick_select_set_auto_highlight", {
        category = "string",
        event = "QuickSelectToggleAutoHighlight",
        title = _("Quick select: set highlight immediately"),
        args = { true, false },
        toggle = { _("on"), _("off") },
        reader = true,
    })
end

function QuickSelect:onQuickSelectToggleAutoHighlight(toggle)
    if not Device:isTouchDevice() then
        return false
    end
    local new_value
    if type(toggle) == "boolean" then
        new_value = toggle
    else
        new_value = not self.auto_highlight
    end
    self:setAutoHighlight(new_value)
    Notification:notify(
        self.auto_highlight
            and _("Quick select highlight immediately: on")
            or _("Quick select highlight immediately: off")
    )
    return true
end

function QuickSelect:isActive()
    return self.overlay ~= nil
end

function QuickSelect:cancelSelection()
    if self.overlay then
        local overlay = self.overlay
        self.overlay = nil
        overlay:finishAndClose(false)
    end
end

function QuickSelect:onQuickSelectStart()
    if not Device:isTouchDevice() then
        return false
    end
    if not self.ui or not self.ui.document or not self.ui.highlight then
        return false
    end

    -- A second start while active cancels selection cleanly. (Touch gestures can't
    -- get here: the overlay captures them all. Use the badge or Back to cancel.)
    if self.overlay then
        self:cancelSelection()
        return true
    end

    local overlay = QuickSelectOverlay:new{
        ui = self.ui,
        view = self.view,
        mode = self.mode,
        badge_corner = self.badge_corner,
        auto_highlight = self.auto_highlight,
        on_close_callback = function(closed_overlay)
            if self.overlay == closed_overlay then
                self.overlay = nil
            end
        end,
    }
    self.overlay = overlay
    UIManager:show(overlay, "ui", overlay:getBadgeRefreshRegion())
    return true
end

function QuickSelect:addToMainMenu(menu_items)
    local mode_items = {
        {
            text = MODE_LABELS.two_tap,
            radio = true,
            checked_func = function() return self.mode == "two_tap" end,
            callback = function() self:setMode("two_tap") end,
        },
        {
            text = MODE_LABELS.drag,
            radio = true,
            checked_func = function() return self.mode == "drag" end,
            callback = function() self:setMode("drag") end,
        },
    }

    local corner_items = {
        {
            text = CORNER_LABELS.top_left,
            radio = true,
            checked_func = function() return self.badge_corner == "top_left" end,
            callback = function() self:setBadgeCorner("top_left") end,
        },
        {
            text = CORNER_LABELS.top_right,
            radio = true,
            checked_func = function() return self.badge_corner == "top_right" end,
            callback = function() self:setBadgeCorner("top_right") end,
        },
        {
            text = CORNER_LABELS.bottom_left,
            radio = true,
            checked_func = function() return self.badge_corner == "bottom_left" end,
            callback = function() self:setBadgeCorner("bottom_left") end,
        },
        {
            text = CORNER_LABELS.bottom_right,
            radio = true,
            checked_func = function() return self.badge_corner == "bottom_right" end,
            callback = function() self:setBadgeCorner("bottom_right") end,
        },
    }

    menu_items.quick_select = {
        text = _("Quick select"),
        sorting_hint = "tools",
        enabled_func = function()
            return Device:isTouchDevice()
        end,
        sub_item_table = {
            {
                text = _("Start quick select"),
                callback = function()
                    UIManager:nextTick(function()
                        self:onQuickSelectStart()
                    end)
                end,
                separator = true,
            },
            {
                text = _("Selection mode"),
                sub_item_table = mode_items,
            },
            {
                text = _("Badge corner"),
                sub_item_table = corner_items,
            },
            {
                text = _("Highlight immediately"),
                checked_func = function()
                    return self.auto_highlight
                end,
                callback = function()
                    self:setAutoHighlight(not self.auto_highlight)
                end,
                help_text = _("Save a highlight immediately after Quick Select finishes instead of opening the highlight menu. Normal long-press selection is unchanged."),
            },
        },
    }
end

function QuickSelect:onSetDimensions(dimen)
    if self.overlay then
        self.overlay:onSetDimensions(dimen)
    end
end

function QuickSelect:onRestoreDimensions(dimen)
    if self.overlay then
        self.overlay:onRestoreDimensions(dimen)
    end
end

function QuickSelect:onSuspend()
    self:cancelSelection()
end

function QuickSelect:onCloseDocument()
    self:cancelSelection()
end

function QuickSelect:onCloseWidget()
    self:cancelSelection()
end

return QuickSelect
