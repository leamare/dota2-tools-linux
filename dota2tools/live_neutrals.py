"""Enumerate native neutral compositions in a temporary stock addon.

One controlled spawner per group and difficulty; VConsole returns the exact
unit batch. No selected map or addon is loaded or modified.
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
MARKER = "DOTA2TOOLS_NEUTRAL_CAPTURE "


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
			for difficulty = 0, DOTA2TOOLS_DIFFICULTY_COUNT - 1 do table.insert(combinations, {group, difficulty}) end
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


def capture_compositions(tools, dimensions, log=print, timeout=900, map_name="dota"):
    """Every map-declared group and difficulty, in a stock shadow addon that
    runs the base game's map `map_name` (its package linked in)."""
    groups, difficulties = dimensions
    package = tools.root / "game" / "dota" / "maps" / f"{map_name}.vpk"
    if not package.exists():
        raise ValueError(f"no base-game map {map_name} to capture on ({package})")
    source = tools.root / "game" / "dota_addons" / "dota2tools_controlled_capture_source"
    if source.exists():
        raise ValueError(f"temporary addon already exists: {source}")
    (source / "scripts/vscripts").mkdir(parents=True)
    (source / "maps").mkdir()
    (source / "maps" / package.name).symlink_to(package)
    (source / "addoninfo.txt").write_text(f'"AddonInfo"\n{{\n "IsPlayable" "1"\n "maps" "{map_name}"\n}}\n')
    (source / "scripts/vscripts/addon_game_mode.lua").write_text("function Activate()\nend\n")
    script = (f"DOTA2TOOLS_GROUP_COUNT = {groups}\n"
              f"DOTA2TOOLS_DIFFICULTY_COUNT = {difficulties}\n" + PROBE_SCRIPT)
    try:
        records = capture(tools, source.name, map_name, log, timeout, script)
        compositions = [None] + [[None] * difficulties for _ in range(groups)]
        received = set()
        for record in records:
            group, difficulty = record["group"], record["difficulty"]
            if not 1 <= group <= groups or not 0 <= difficulty < difficulties:
                raise ValueError(f"unexpected controlled composition: {record}")
            if (group, difficulty) in received:
                raise ValueError(f"duplicate controlled composition: {record}")
            received.add((group, difficulty))
            compositions[group][difficulty] = record["units"]
        expected = {(group, difficulty) for group in range(1, groups + 1)
                    for difficulty in range(difficulties)}
        if received != expected:
            raise ValueError(f"controlled capture missing combinations: {sorted(expected - received)}")
        return compositions
    finally:
        shutil.rmtree(source)


def parse_compositions(text):
    if not text:
        return {}
    units = {}
    for item in text.split(","):
        match = re.fullmatch(r'"((?:[^"\\]|\\.)*)"=(\d+)', item)
        if not match:
            raise ValueError(f"malformed controlled unit record: {item!r}")
        name = bytes(match.group(1), "utf-8").decode("unicode_escape")
        if not name.startswith("npc_dota_neutral_"):
            raise ValueError(f"unexpected controlled unit classname: {name!r}")
        units[name] = int(match.group(2))
    return units


def parse(lines):
    camps = []
    for line in lines:
        if MARKER not in line:
            continue
        text = line.split(MARKER, 1)[1].strip()
        if text.startswith("composition "):
            m = re.fullmatch(r"composition group=(\d+) difficulty=(\d+)\s*(.*)", text)
            if not m:
                raise ValueError(f"malformed controlled composition: {text!r}")
            camps.append({"group": int(m.group(1)), "difficulty": int(m.group(2)),
                          "units": parse_compositions(m.group(3))})
        elif text.startswith("done "):
            return camps
    raise ValueError("capture ended without its completion record")


def cleanup(tools):
    target = tools.root / "game/dota_addons" / CAPTURE_ADDON
    if target.is_symlink():
        target.unlink()
    elif target.exists():
        shutil.rmtree(target)


def prepare(tools, addon, script):
    source = tools.root / "game/dota_addons" / addon
    target = tools.root / "game/dota_addons" / CAPTURE_ADDON
    if target.exists():
        raise ValueError(f"temporary addon already exists: {target}")
    target.mkdir()
    for entry in source.iterdir():
        if entry.name != "scripts":
            (target / entry.name).symlink_to(entry)
    (target / "scripts/vscripts").mkdir(parents=True)
    (target / "scripts/vscripts/addon_game_mode.lua").write_text(script)


def capture(tools, addon, map_name, log=print, timeout=900, script=""):
    deadline = time.monotonic() + timeout
    prepare(tools, addon, script)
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
            raise RuntimeError("neutral capture completed without compositions")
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
