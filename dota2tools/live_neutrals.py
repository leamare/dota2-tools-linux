"""Observe neutral camps in the selected Source 2 addon.

A temporary shadow addon links the selected addon's files, wraps its real
addon_game_mode.lua, and records units as that addon spawns them. VConsole
returns JSONL records; the game is then closed. The selected addon is never
modified.
"""
import os
import re
import shutil
import signal
import subprocess
import threading
import time

from . import core, vconsole


CAPTURE_ADDON = "dota2tools_neutral_capture"
ORIGINAL = "_dota2tools_original_game_mode.lua"
MARKER = "DOTA2TOOLS_NEUTRAL_CAPTURE "


SCRIPT = r'''if not IsServer() then return end
local MARKER = "''' + MARKER + r'''"
local spawners = {}
local camps = {}
local positions = {}
local counts = {}
local seen = {}
local original_done = false
local original_error = nil
local capture_started = 0
local settled_at = nil

local function emit(kind, body)
	print(MARKER .. kind .. " " .. tostring(body or ""))
end

local function quote(value)
	return string.format("%q", tostring(value or ""))
end

local function key(x, y)
	return string.format("%.0f,%.0f", x, y)
end

local function near_spawner(unit)
	local p = unit:GetAbsOrigin()
	local best, distance = nil, 1500.0
	for _, camp in ipairs(camps) do
		local d = (p - camp.position):Length2D()
		if d < distance then
			best, distance = camp, d
		end
	end
	return best
end

local function observe(unit)
	if not unit or unit:IsNull() or seen[unit:entindex()] then return end
	if not unit.GetUnitName or not unit.GetTeamNumber then return end
	if unit:GetTeamNumber() ~= DOTA_TEAM_NEUTRALS then return end
	if unit:GetClassname() ~= "npc_dota_creep_neutral" then return end
	local name = unit:GetUnitName() or ""
	local camp = near_spawner(unit)
	if not camp then return end
	seen[unit:entindex()] = true
	local k = key(camp.position.x, camp.position.y)
	positions[k] = camp.position
	counts[k] = counts[k] or {}
	counts[k][name] = (counts[k][name] or 0) + 1
end

local function observe_existing()
	for _, unit in ipairs(Entities:FindAllByClassname("npc_dota_creature")) do
		observe(unit)
	end
	emit("clock", string.format("game=%.3f real=%.3f", GameRules:GetGameTime(), Time()))
end

ListenToGameEvent("npc_spawned", function(event)
	observe(EntIndexToHScript(event.entindex or -1))
end, nil)

local function discover_spawners()
	if #spawners > 0 then return end
	local spawner = Entities:FindByClassname(nil, "npc_dota_neutral_spawner")
	while spawner do
		local p = spawner:GetAbsOrigin()
		local camp = { entity = spawner, position = p }
		table.insert(spawners, spawner)
		table.insert(camps, camp)
		spawner = Entities:FindByClassname(spawner, "npc_dota_neutral_spawner")
	end
	emit("spawners", #spawners)
	observe_existing()
end

local function finish_alpha_pick()
	if not GameRules.AlphaPick or not GameRules.AlphaPick.Random then return end
	for pid = 0, DOTA_MAX_TEAM_PLAYERS - 1 do
		if PlayerResource:IsValidPlayerID(pid) then
			GameRules.AlphaPick:Random(pid, true)
		end
	end
	emit("custom_pick", "alpha_pick finishing")
	GameRules.AlphaPick:Finish()
end

ListenToGameEvent("game_rules_state_change", function()
	emit("state", GameRules:State_Get())
end, nil)

local capture_tick
capture_tick = function()
	if not original_done then
		if original_error then
			emit("error", "original activation failed; capture aborted")
			SendToServerConsole("quit")
			return nil
		end
		return 0.25
	end
	if capture_started == 0 then
		capture_started = Time()
		discover_spawners()
	end
	if GameRules:State_Get() < DOTA_GAMERULES_STATE_GAME_IN_PROGRESS then
		if GameRules:State_Get() == DOTA_GAMERULES_STATE_CUSTOM_GAME_SETUP then
			for pid = 0, DOTA_MAX_TEAM_PLAYERS - 1 do
				if PlayerResource:IsValidPlayerID(pid) then
					PlayerResource:SetCustomTeamAssignment(pid, DOTA_TEAM_GOODGUYS)
				end
			end
			emit("custom_setup", "finishing local setup")
			GameRules:FinishCustomGameSetup()
			return 1.0
		end
		return 0.5
	end
	if settled_at == nil then
		settled_at = GameRules:GetGameTime()
		observe_existing()
		emit("observing", string.format("camps=%d", #camps))
		return 0.1
	end
	if GameRules:GetGameTime() - settled_at < 0.5 then return 0.1 end
	observe_existing()
	if next(counts) == nil then
		emit("error", "no neutral creatures observed")
		SendToServerConsole("quit")
		return nil
	end
	for k, composition in pairs(counts) do
		local p = positions[k]
		local units = {}
		for name, count in pairs(composition) do
			table.insert(units, quote(name) .. "=" .. count)
		end
		table.sort(units)
		emit("camp", string.format("x=%.2f y=%.2f %s", p.x, p.y, table.concat(units, ",")))
	end
	emit("done", string.format("spawners=%d camps=%d", #spawners, #camps))
	SendToServerConsole("quit")
	return nil
end

function Activate()
	emit("activate", GameRules:State_Get())
	local thinker = Entities:FindByClassname(nil, "worldent") or Entities:First()
	if not thinker then
		emit("error", "no entity available for activation think")
		SendToServerConsole("quit")
		return
	end
	thinker:SetContextThink("dota2tools_neutral_activate", function()
		local mode = GameRules:GetGameModeEntity()
		if not mode then return 0.1 end
		emit("original_started", mode:GetClassname())
		local ok, err = pcall(DOTA2TOOLS_ORIGINAL_ACTIVATE)
		if not ok then
			original_error = tostring(err)
			emit("original_error", original_error)
		else
			original_done = true
			emit("original_done", GameRules:State_Get())
		end
		GameRules:SetCustomGameSetupTimeout(1.0)
		GameRules:SetPreGameTime(1.0)
		discover_spawners()
		ListenToGameEvent("game_rules_state_change", function()
			if GameRules:State_Get() == DOTA_GAMERULES_STATE_PRE_GAME then
				finish_alpha_pick()
			end
		end, nil)
		mode:SetContextThink("dota2tools_neutral_capture", capture_tick, 0.0)
		return nil
	end, 0.0)
end
'''


def prepare(tools, addon):
    """A shadow addon sharing every file of addon, except its wrapped script."""
    if not addon:
        raise ValueError("live neutral capture needs an addon map")
    source = tools.root / "game" / "dota_addons" / addon
    target = tools.root / "game" / "dota_addons" / CAPTURE_ADDON
    script = source / "scripts/vscripts/addon_game_mode.lua"
    if not script.exists():
        raise ValueError(f"{addon}: no scripts/vscripts/addon_game_mode.lua")
    if target.exists() or target.is_symlink():
        raise ValueError(f"temporary addon already exists: {target}")
    target.mkdir()
    for entry in source.iterdir():
        if entry.name != "scripts":
            (target / entry.name).symlink_to(entry)
    (target / "scripts").mkdir()
    for entry in (source / "scripts").iterdir():
        if entry.name != "vscripts":
            (target / "scripts" / entry.name).symlink_to(entry)
    (target / "scripts/vscripts").mkdir()
    for entry in script.parent.iterdir():
        if entry.name != "addon_game_mode.lua":
            (target / "scripts/vscripts" / entry.name).symlink_to(entry)
    (target / "scripts/vscripts" / ORIGINAL).symlink_to(script)
    original = script.read_text(errors="replace")
    replacement = re.sub(r"function\s+Activate\s*\(\s*\)", "function DOTA2TOOLS_ORIGINAL_ACTIVATE()", original, count=1)
    if replacement == original:
        shutil.rmtree(target)
        raise ValueError(f"{script}: no Activate function to wrap")
    (target / "scripts/vscripts/addon_game_mode.lua").write_text(replacement + "\n" + SCRIPT + "\n")
    info = target / "addoninfo.txt"
    if info.is_symlink():
        text = info.read_text(errors="replace")
        info.unlink()
        info.write_text(text)
    return target


def cleanup(tools):
    target = tools.root / "game" / "dota_addons" / CAPTURE_ADDON
    if target.is_symlink():
        target.unlink()
    elif target.exists():
        shutil.rmtree(target)


def parse_compositions(text):
    units = {}
    for item in text.split(","):
        match = re.match(r'"((?:[^"\\]|\\.)*)"=(\d+)$', item)
        if match:
            name = bytes(match.group(1), "utf-8").decode("unicode_escape")
            units[name] = int(match.group(2))
    return units


def parse(lines):
    camps = []
    for line in lines:
        if MARKER not in line:
            continue
        text = line.split(MARKER, 1)[1].strip()
        if text.startswith("camp "):
            m = re.match(r"camp x=(-?[\d.]+) y=(-?[\d.]+)\s*(.*)$", text)
            if not m:
                continue
            camps.append({"x": float(m.group(1)), "y": float(m.group(2)),
                          "units": parse_compositions(m.group(3))})
        elif text.startswith("composition "):
            m = re.match(r"composition group=(\d+) difficulty=(\d+)\s*(.*)$", text)
            if not m:
                continue
            units = {}
            for item in m.group(3).split(","):
                match = re.match(r'"((?:[^"\\]|\\.)*)"=(\d+)$', item)
                if match:
                    name = bytes(match.group(1), "utf-8").decode("unicode_escape")
                    units[name] = int(match.group(2))
            camps.append({"group": int(m.group(1)), "difficulty": int(m.group(2)), "units": units})
        elif text.startswith("done "):
            return camps
    raise ValueError("capture ended without its completion record")


PROBE_SCRIPT = r'''if not IsServer() then return end
local MARKER = "''' + MARKER + r'''"
local units = {}
local combinations = {}
local index = 0
local spawner = nil
local tick = 0

local function emit(kind, body)
	print(MARKER .. kind .. " " .. tostring(body or ""))
end

local function composition(group, difficulty)
	local out = {}
	for _, unit in ipairs(units) do
		if not unit:IsNull() then
			local name = unit:GetUnitName()
			out[name] = (out[name] or 0) + 1
		end
	end
	local fields = {}
	for name, count in pairs(out) do
		table.insert(fields, string.format("%q", name) .. "=" .. count)
	end
	table.sort(fields)
	emit("composition", string.format("group=%d difficulty=%d %s", group, difficulty, table.concat(fields, ",")))
end

local function clear()
	for _, unit in ipairs(units) do
		if not unit:IsNull() then UTIL_Remove(unit) end
	end
	units = {}
	if spawner and not spawner:IsNull() then UTIL_Remove(spawner) end
	spawner = nil
end

ListenToGameEvent("npc_spawned", function(event)
	local unit = EntIndexToHScript(event.entindex or -1)
	if spawner and unit and not unit:IsNull() and unit.GetUnitName
			and unit:GetClassname() == "npc_dota_creep_neutral"
			and unit:GetTeamNumber() == DOTA_TEAM_NEUTRALS
			and (unit:GetAbsOrigin() - spawner:GetAbsOrigin()):Length2D() < 1000 then
		table.insert(units, unit)
	end
end, nil)

local function run()
	if GameRules:State_Get() < DOTA_GAMERULES_STATE_GAME_IN_PROGRESS then return 0.1 end
	if spawner then
		if tick == 0 then
			tick = 1
			return 0.01
		end
		local group, difficulty = combinations[index][1], combinations[index][2]
		composition(group, difficulty)
		clear()
	end
	index = index + 1
	if index > #combinations then
		emit("done", "controlled=1")
		SendToServerConsole("quit")
		return nil
	end
	local group, difficulty = combinations[index][1], combinations[index][2]
	tick = 0
	spawner = SpawnEntityFromTableSynchronous("npc_dota_neutral_spawner", {
		origin = Vector(0, 0, 256), NeutralType = difficulty,
		MinSpawnType = group, MaxSpawnType = group, ForcedSubType = -1,
		BatchLimit = 0, MaxUpgradeCount = 0, PullType = 0, AggroType = 0,
	})
	if not spawner then
		emit("error", string.format("could not create group=%d difficulty=%d", group, difficulty))
		SendToServerConsole("quit")
		return nil
	end
	return 0.01
end

function Activate()
	local thinker = Entities:FindByClassname(nil, "worldent") or Entities:First()
	thinker:SetContextThink("dota2tools_controlled_init", function()
		if not GameRules:GetGameModeEntity() then return 0.1 end
		for group = 1, DOTA2TOOLS_GROUP_COUNT do
			for difficulty = 0, 3 do table.insert(combinations, {group, difficulty}) end
		end
		GameRules:SetCustomGameSetupTimeout(1.0)
		GameRules:SetPreGameTime(1.0)
		GameRules:SetCreepSpawningEnabled(false)
		for _, entity in ipairs(Entities:FindAllByClassname("npc_dota_neutral_spawner")) do
			UTIL_Remove(entity)
		end
		GameRules:GetGameModeEntity():SetContextThink("dota2tools_controlled_spawns", run, 0)
		return nil
	end, 0)
end
'''


def capture_compositions(tools, addon="", map_name="", log=print, timeout=900):
    """Every native spawn group at every camp difficulty, in a stock shadow addon."""
    source = tools.root / "game" / "dota_addons" / "dota2tools_controlled_capture_source"
    if source.exists():
        raise ValueError(f"temporary addon already exists: {source}")
    (source / "scripts/vscripts").mkdir(parents=True)
    (source / "maps").mkdir()
    (source / "maps/dota.vpk").symlink_to(tools.root / "game/dota/maps/dota.vpk")
    (source / "addoninfo.txt").write_text('"AddonInfo"\n{\n "IsPlayable" "1"\n "maps" "dota"\n}\n')
    (source / "scripts/vscripts/addon_game_mode.lua").write_text("function Activate()\nend\n")
    groups = 7
    server = tools.game_root / "game" / "dota" / "bin" / "win64" / "server.dll"
    if server.exists():
        from . import neutral_camps
        groups = len(neutral_camps.extract(server)) - 1
    try:
        original = SCRIPT
        try:
            globals()["SCRIPT"] = "DOTA2TOOLS_GROUP_COUNT = " + str(groups) + "\n" + PROBE_SCRIPT
            records = capture(tools, source.name, "dota", log, timeout)
            compositions = [None] + [[None] * 4 for _ in range(groups)]
            for record in records:
                group, difficulty = record["group"], record["difficulty"]
                if not 1 <= group <= groups or not 0 <= difficulty < 4:
                    raise ValueError(f"unexpected controlled composition: {record}")
                compositions[group][difficulty] = record["units"] or None
            if any(row[difficulty] is None for row in compositions[1:] for difficulty in range(4)):
                raise ValueError("controlled capture has incomplete group/difficulty combinations")
            return compositions
        finally:
            globals()["SCRIPT"] = original
    finally:
        shutil.rmtree(source)


def capture(tools, addon, map_name, log=print, timeout=900):
    deadline = time.monotonic() + timeout
    prepare(tools, addon)
    proc = None
    vc = vconsole.VConsole()
    logfile = tools.meta / "neutral_capture.log"
    try:
        args = core.game_args(CAPTURE_ADDON, map_name, True,
                              "-novid -nosound +dota_neutral_initial_spawn_delay 0 +host_timescale 10")
        cmd, env, cwd = core.launch_command(tools, "dota2.exe", args)
        wrap = ["sh", "-c", 'env | grep -E "^(DISPLAY|GAMESCOPE_WAYLAND_DISPLAY)=" > "$0"; exec "$@"',
                str(tools.meta / "gamescope.env")] + cmd
        cmd = ["gamescope", "--backend", "headless", "-W", "1280", "-H", "720",
               "-w", "1280", "-h", "720", "--"] + wrap
        log(f"metadata: launching temporary addon {CAPTURE_ADDON} on {map_name} in a hidden display")
        proc = subprocess.Popen(cmd, env=env, cwd=cwd, stdout=logfile.open("w"),
                                stderr=subprocess.STDOUT, start_new_session=True)
        alive = lambda: proc.poll() is None
        if not vc.connect(timeout=max(1, deadline - time.monotonic()), alive=alive):
            raise RuntimeError("game did not open VConsole")
        mark = vc.mark()
        picked = threading.Event()
        loaded = threading.Event()
        done = threading.Event()
        failure = []

        def monitor():
            seen = mark
            while not done.is_set() and alive():
                with vc.lock:
                    lines = vc.lines[seen:]
                    seen = len(vc.lines)
                for line in lines:
                    if MARKER in line:
                        message = line.split(MARKER, 1)[1].strip()
                        log("metadata: " + message)
                        if message.startswith("command "):
                            vc.send(message[8:])
                        if message.startswith(("error ", "original_error ")):
                            failure.append(message)
                            vc.send("quit")
                            done.set()
                            return
                    if "Script Runtime Error" in line or "Error running script" in line:
                        log("metadata: " + line)
                        failure.append(line)
                        vc.send("quit")
                        done.set()
                        return
                    lower = line.lower()
                    if "pr:onfullyjoinedserver" in lower or ("signon state" in lower and "signonstate_full" in lower):
                        loaded.set()
                    if loaded.is_set() and not picked.is_set() and "dota_gamerules_state_hero_selection" in lower:
                        vc.send("dota_select_hero npc_dota_hero_wisp")
                        log("metadata: selected capture hero through VConsole")
                        picked.set()
                    if "pr:setselectedhero" in line:
                        log("metadata: " + line)
                    if "DOTA2TOOLS_NEUTRAL_CAPTURE done " in line:
                        done.set()
                        return
                done.wait(0.1)

        watcher = threading.Thread(target=monitor, daemon=True)
        watcher.start()
        if not done.wait(max(0, deadline - time.monotonic())):
            (tools.meta / "neutral_capture_console.log").write_text("\n".join(vc.lines))
            raise RuntimeError(f"no completed neutral capture; game log: {logfile}")
        if failure:
            (tools.meta / "neutral_capture_console.log").write_text("\n".join(vc.lines))
            raise RuntimeError(f"neutral capture failed: {failure[0]}")
        camps = parse(vc.lines[mark:])
        if not camps:
            raise RuntimeError("neutral capture completed without any observed camps")
        return camps
    finally:
        vc.close()
        if proc is not None and proc.poll() is None:
            os.killpg(proc.pid, signal.SIGTERM)
            try:
                proc.wait(30)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
        cleanup(tools)


def merge(groups, observed):
    """Observed per-camp compositions, alongside the global binary table."""
    out = dict(groups or {})
    out["observedCamps"] = observed
    return out
