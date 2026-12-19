-- Headless host for the user's installed Path of Building 2.
-- Stubs the SimpleGraphic API so PoB2's own calc modules run without a window,
-- never runs the updater, and never writes settings back into the install.

local callbackTable = { }
local mainObject
function runCallback(name, ...)
	if callbackTable[name] then return callbackTable[name](...)
	elseif mainObject and mainObject[name] then return mainObject[name](mainObject, ...) end
end
function SetCallback(name, func) callbackTable[name] = func end
function GetCallback(name) return callbackTable[name] end
function SetMainObject(obj) mainObject = obj end

local imageHandleClass = { }
imageHandleClass.__index = imageHandleClass
function NewImageHandle() return setmetatable({ }, imageHandleClass) end
function imageHandleClass:Load() self.valid = true end
function imageHandleClass:Unload() self.valid = false end
function imageHandleClass:IsValid() return self.valid end
function imageHandleClass:SetLoadingPriority() end
function imageHandleClass:ImageSize() return 1, 1 end

function RenderInit() end
function GetScreenSize() return 1920, 1080 end
function GetScreenScale() return 1 end
function GetDPIScaleOverridePercent() return 0 end
function SetDPIScaleOverridePercent() end
function SetClearColor() end
function SetDrawLayer() end
function SetViewport() end
function SetDrawColor() end
function DrawImage() end
function DrawImageQuad() end
function DrawString() end
function DrawStringWidth() return 1 end
function DrawStringCursorIndex() return 0 end
function StripEscapes(text) return text:gsub("%^%d", ""):gsub("%^x%x%x%x%x%x%x", "") end
function GetAsyncCount() return 0 end
function NewFileSearch() end
function SetWindowTitle() end
function GetCursorPos() return 0, 0 end
function SetCursorPos() end
function ShowCursor() end
function IsKeyDown() return false end
function Copy() end
function Paste() return "" end
function Deflate() return "" end
function Inflate() return "" end
function GetTime() return math.floor(os.clock() * 1000) end
function GetScriptPath() return "" end
function GetRuntimePath() return "" end
-- A throwaway user path so PoB2 never reads or writes the real Settings.xml
function GetUserPath() return POA_USER_PATH or "" end
function MakeDir() end
function RemoveDir() end
function SetWorkDir() end
function GetWorkDir() return "" end
function LaunchSubScript() end
function AbortSubScript() end
function IsSubScriptRunning() return false end
function GetSubScript() end
function LoadModule(fileName, ...)
	if not fileName:match("%.lua") then fileName = fileName .. ".lua" end
	local func, err = loadfile(fileName)
	if func then return func(...) end
	error("LoadModule() error loading '" .. fileName .. "': " .. err)
end
function PCall(func, ...)
	local ret = { pcall(func, ...) }
	if ret[1] then table.remove(ret, 1) return nil, unpack(ret) end
	return ret[2]
end
function PLoadModule(fileName, ...)
	if not fileName:match("%.lua") then fileName = fileName .. ".lua" end
	local func, err = loadfile(fileName)
	if func then return PCall(func, ...) end
	error("PLoadModule() error loading '" .. fileName .. "': " .. err)
end
function ConPrintf() end
-- stdout is the JSON channel to the Python worker; keep it clean
print = function() end
function ConPrintTable() end
function ConExecute() end
function ConClear() end
function SpawnProcess() end
function OpenURL() end
function SetProfiling() end
function Restart() end
function Exit() end
function TakeScreenshot() end
function GetCloudProvider() return nil end

arg = arg or { }

local l_require = require
function require(name)
	if name == "lcurl.safe" or name == "lcurl" then return nil end
	return l_require(name)
end

dofile("Launch.lua")
-- Skip the update check: never touch the install
launch.CheckForUpdate = function() end
mainObject.continuousIntegrationMode = false
runCallback("OnInit")
runCallback("OnFrame")
if mainObject.promptMsg then error("PoB2 failed to start: " .. tostring(mainObject.promptMsg)) end
POA_BOOTED = true

-- ---------------------------------------------------------------------------
-- Path of Assistant API (called from pob_engine/worker.py)
-- ---------------------------------------------------------------------------
local json = l_require("dkjson")

local STAT_KEYS = {
	"FullDPS", "CombinedDPS", "TotalDPS", "AverageDamage",
	"Life", "EnergyShield", "Mana", "Spirit", "Armour", "Evasion",
	"FireResist", "ColdResist", "LightningResist", "ChaosResist",
	"FireResistTotal", "ColdResistTotal", "LightningResistTotal", "ChaosResistTotal",
	"TotalEHP",
}

local function pickStats(output)
	local stats = { }
	if not output then return stats end
	for _, key in ipairs(STAT_KEYS) do
		local v = output[key]
		if type(v) == "number" and v == v and v ~= math.huge and v ~= -math.huge then
			stats[key] = v
		end
	end
	return stats
end

local function currentBuild()
	return mainObject.main.modes["BUILD"]
end

function poa_load_build(xmlText)
	-- PoB2 keeps the previous build's tabs when it cannot read the new XML: drop them first, so a
	-- failed load is an error and never the last character's items and stats
	local previous = currentBuild()
	if previous then
		previous.itemsTab, previous.calcsTab = nil, nil
	end
	mainObject.main:SetMode("BUILD", false, "Path of Assistant", xmlText)
	runCallback("OnFrame")
	local build = currentBuild()
	if not build or not build.calcsTab or not build.calcsTab.mainOutput then
		return json.encode({ ok = false, error = "PoB2 could not calculate this build." })
	end
	return json.encode({ ok = true, stats = pickStats(build.calcsTab.mainOutput) })
end

-- True when the item may go in this slot of the active item set / weapon set (shared by compare and equip)
local function slotAccepts(build, item, slotName, slot)
	local itemsTab = build.itemsTab
	local weaponSet = build.calcsTab.mainEnv and build.calcsTab.mainEnv.weaponSet or itemsTab.activeItemSet.weaponSet
	return itemsTab:IsItemValidForSlot(item, slotName) and not slot.inactive
		and (not slot.weaponSet or slot.weaponSet == weaponSet)
		and (slot.weaponSet or slot.shown()) and true or false
end

-- Stats the way poa_compare reports them (FullDPS when the build uses it)
local function buildStats(build)
	local calcFunc, calcBase = build.calcsTab:GetMiscCalculator()
	local useFullDPS = (calcBase and (calcBase.FullDPS or 0) > 0) or false
	local stats = useFullDPS and calcFunc({ }, true) or calcBase
	return pickStats(stats), useFullDPS and "FullDPS" or "CombinedDPS"
end

-- Equip an item in one slot of the loaded build and return the new build XML.
-- argText is JSON: { item = "<item text>", slot = "<PoB2 slot name>" }.
-- Nothing is written to disk: SaveDB only composes the XML text. The build is then loaded again
-- from that XML, so the stats returned (and every later compare) come from exactly what was saved.
function poa_equip(argText)
	local args = json.decode(argText)
	if type(args) ~= "table" or type(args.item) ~= "string" or type(args.slot) ~= "string" then
		return json.encode({ ok = false, error = "Bad equip request." })
	end
	local build = currentBuild()
	if not build or not build.itemsTab then
		return json.encode({ ok = false, error = "No build loaded." })
	end
	local itemsTab = build.itemsTab
	local slotName = args.slot
	local slot = itemsTab.slots[slotName]
	if not slot or slot.nodeId then
		return json.encode({ ok = false, error = "PoB2 has no equipment slot named '" .. slotName .. "' in this build." })
	end
	local item = new("Item"):Item((args.item:gsub("\r\n", "\n")))
	if not item.base then
		return json.encode({ ok = false, error = "PoB2 could not read this item." })
	end
	if not slotAccepts(build, item, slotName, slot) then
		return json.encode({ ok = false, error = "PoB2 says this item cannot go in " .. slotName .. " in this build." })
	end

	local replaced = itemsTab.items[slot.selItemId]
	local replacedName = replaced and replaced.name or nil
	-- From here on the loaded build is changed: any failure must make the caller reload it
	itemsTab:AddItem(item, true)
	slot:SetSelItemId(item.id)
	itemsTab:PopulateSlots()
	build.buildFlag = true
	runCallback("OnFrame")
	if not build.calcsTab or not build.calcsTab.mainOutput then
		return json.encode({ ok = false, dirty = true, error = "PoB2 could not calculate the build with this item." })
	end
	if slot.selItemId ~= item.id then
		return json.encode({ ok = false, dirty = true, error = "PoB2 did not keep the item in " .. slotName .. "." })
	end
	local xmlText = build:SaveDB("Path of Assistant")
	if type(xmlText) ~= "string" or xmlText == "" then
		return json.encode({ ok = false, dirty = true, error = "PoB2 could not save the build." })
	end

	local reloaded = json.decode(poa_load_build(xmlText))
	if not reloaded or not reloaded.ok then
		return json.encode({ ok = false, dirty = true, error = "PoB2 could not load the build it just saved." })
	end
	local stats, dpsStat = buildStats(currentBuild())
	return json.encode({
		ok = true,
		item = item.name,
		slot = slotName,
		replaced = replacedName,
		dps_stat = dpsStat,
		stats = stats,
		xml = xmlText,
	})
end

function poa_compare(itemText)
	local build = currentBuild()
	if not build or not build.itemsTab then
		return json.encode({ ok = false, error = "No build loaded." })
	end
	local itemsTab = build.itemsTab
	local item = new("Item"):Item((itemText:gsub("\r\n", "\n")))
	if not item.base then
		return json.encode({ ok = false, error = "PoB2 could not read this item." })
	end

	local calcFunc, calcBase = build.calcsTab:GetMiscCalculator()
	local useFullDPS = (calcBase and (calcBase.FullDPS or 0) > 0) or false
	local base = useFullDPS and calcFunc({ }, true) or calcBase

	local slots = { }
	for slotName, slot in pairs(itemsTab.slots) do
		if slotAccepts(build, item, slotName, slot) then
			local selItem = itemsTab.items[slot.selItemId]
			local output = calcFunc({ repSlotName = slotName, repItem = item }, useFullDPS)
			slots[#slots + 1] = {
				slot = slotName,
				equipped = selItem and selItem.name or nil,
				stats = pickStats(output),
			}
		end
	end
	table.sort(slots, function(a, b) return a.slot < b.slot end)
	-- Mod lines PoB2 could not parse (shown red in PoB2): lets callers reject a bad translation
	local unsupported = { }
	for _, list in ipairs({ item.runeModLines, item.enchantModLines, item.implicitModLines, item.explicitModLines }) do
		for _, modLine in ipairs(list or { }) do
			if modLine.extra then
				unsupported[#unsupported + 1] = modLine.line
			end
		end
	end
	return json.encode({
		ok = true,
		item = item.name,
		unsupported = unsupported,
		dps_stat = useFullDPS and "FullDPS" or "CombinedDPS",
		base = pickStats(base),
		slots = slots,
	})
end

-- ---------------------------------------------------------------------------
-- Item ratings: what each equipped item gives, and the mods its base can roll
-- ---------------------------------------------------------------------------
local AUDIT_STAT_KEYS = { "ManaRegen", "LifeRegen", "MovementSpeedMod" }

local function auditStats(output)
	local stats = pickStats(output)
	for _, key in ipairs(AUDIT_STAT_KEYS) do
		local v = output and output[key]
		if type(v) == "number" and v == v and v ~= math.huge and v ~= -math.huge then
			stats[key] = v
		end
	end
	return stats
end

-- Explicit mod lines as shown to the player: rolls resolved, no PoB2 markup
local function explicitLines(item)
	local lines = { }
	for _, modLine in ipairs(item.explicitModLines or { }) do
		if item:CheckModLineVariant(modLine) then
			local line = modLine.range and itemLib.applyRange(modLine.line, modLine.range, modLine.valueScalar) or modLine.line
			for part in line:gmatch("[^\n]+") do
				lines[#lines + 1] = part
			end
		end
	end
	return lines
end

-- Prefixes and suffixes PoB2 says can spawn on this item's base
local function rollableMods(item)
	local mods = { }
	for modId, mod in pairs(item.affixes or { }) do
		if (mod.type == "Prefix" or mod.type == "Suffix") and item:GetModSpawnWeight(mod) > 0 then
			local lines = { }
			for _, line in ipairs(mod) do lines[#lines + 1] = line end
			mods[#mods + 1] = { id = modId, type = mod.type, affix = mod.affix, level = mod.level, group = mod.group, lines = lines }
		end
	end
	return mods
end

function poa_audit()
	local build = currentBuild()
	if not build or not build.itemsTab then
		return json.encode({ ok = false, error = "No build loaded." })
	end
	local itemsTab = build.itemsTab
	local calcFunc, calcBase = build.calcsTab:GetMiscCalculator()
	local useFullDPS = (calcBase and (calcBase.FullDPS or 0) > 0) or false
	local base = useFullDPS and calcFunc({ }, true) or calcBase
	local weaponSet = build.calcsTab.mainEnv and build.calcsTab.mainEnv.weaponSet or itemsTab.activeItemSet.weaponSet

	local slots = { }
	for slotName, slot in pairs(itemsTab.slots) do
		local item = itemsTab.items[slot.selItemId]
		-- Equipment of the active weapon set only: no jewel sockets, no swap weapons
		if item and item.base and not slot.nodeId and not slot.inactive
			and (not slot.weaponSet or slot.weaponSet == weaponSet) then
			local entry = {
				slot = slotName,
				name = item.name,
				rarity = item.rarity,
				type = item.type,
				item_level = item.itemLevel,
				explicits = explicitLines(item),
				mods = rollableMods(item),
			}
			local ok, output = pcall(calcFunc, { repSlotName = slotName, repItem = nil }, useFullDPS)
			if ok and type(output) == "table" then
				entry.without = auditStats(output)
			end
			slots[#slots + 1] = entry
		end
	end
	table.sort(slots, function(a, b) return a.slot < b.slot end)
	return json.encode({
		ok = true,
		level = build.characterLevel,
		dps_stat = useFullDPS and "FullDPS" or "CombinedDPS",
		base = auditStats(base),
		slots = slots,
	})
end

-- The equipped item as a rare without explicit mods: same base, quality, runes and implicits
local function bareItemText(item)
	local out = { "Rarity: RARE", "Target", item.baseName }
	local keep = { ["Base Type Id"] = true, ["Quality"] = true, ["Sockets"] = true, ["Rune"] = true,
		["Item Level"] = true, ["Catalyst"] = true, ["CatalystQuality"] = true }
	local implicitsLeft
	for line in item:BuildRaw():gmatch("[^\n]+") do
		if implicitsLeft then
			if implicitsLeft <= 0 then break end
			implicitsLeft = implicitsLeft - 1
			out[#out + 1] = line
		else
			local count = line:match("^Implicits: (%d+)$")
			if count then
				implicitsLeft = tonumber(count)
				out[#out + 1] = line
			elseif keep[line:match("^([%a ]+): ") or ""] then
				out[#out + 1] = line
			end
		end
	end
	return table.concat(out, "\n")
end

-- Stats of the build with the item in one slot rebuilt from other explicit mods.
-- argText is JSON: { slot = "<PoB2 slot name>", variants = { { "<mod line>", ... }, ... } }.
-- Mod lines may hold ranges; "{range:0.5}" in front picks the roll. The loaded build is not changed.
function poa_try_mods(argText)
	local args = json.decode(argText)
	local build = currentBuild()
	if not build or not build.itemsTab then
		return json.encode({ ok = false, error = "No build loaded." })
	end
	local slot = type(args) == "table" and build.itemsTab.slots[args.slot or ""]
	local item = slot and build.itemsTab.items[slot.selItemId]
	if not item or not item.base or type(args.variants) ~= "table" then
		return json.encode({ ok = false, error = "There is no item to try mods on in this slot." })
	end
	local bare = bareItemText(item)
	local calcFunc, calcBase = build.calcsTab:GetMiscCalculator()
	local useFullDPS = (calcBase and (calcBase.FullDPS or 0) > 0) or false
	local results = { }
	for i, lines in ipairs(args.variants) do
		results[i] = false
		local ok, output = pcall(function()
			local candidate = new("Item"):Item(bare .. (#lines > 0 and "\n" or "") .. table.concat(lines, "\n"))
			if not candidate.base then return nil end
			return calcFunc({ repSlotName = args.slot, repItem = candidate }, useFullDPS)
		end)
		if ok and type(output) == "table" then
			results[i] = auditStats(output)
		end
	end
	return json.encode({ ok = true, results = results })
end
