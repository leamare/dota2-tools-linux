# Dota 2 Workshop Tools for Linux

Runs the Windows-only Dota 2 Workshop Tools on Linux through Proton, beside a native Dota 2 installation. Only the Windows binaries and Workshop Tools are downloaded; game content is linked from the native installation.

The launcher also includes a map renderer, map metadata exporter, VConsole client and old-build manager.

## Installation

### Requirements

- Native Linux Steam, running and logged in. Flatpak Steam is found, but support is experimental and untested:
  the launcher points Proton at the Flatpak's home (`~/.var/app/com.valvesoftware.Steam`) so it can reach Steam.
  If the tools fail with `Assertion failed ... !status` (`steamclient_main.c`), use a native Steam install.
- Native Dota 2, installed and up to date.
- The free Dota 2 Workshop Tools DLC on your Steam account.
- Proton Experimental. It can be selected or installed later in the launcher.
  Proton 11 cannot create the tools' prefix; Proton 9 lacks a required Steam API.

### AppImage

1. Download `Dota2-Workshop-Tools-x86_64.AppImage` from Releases.
2. Move it somewhere permanent, such as `~/Applications`.
3. Make it executable and run it.

The AppImage includes Python, Qt and the image libraries. Its windows use Qt's Fusion style.

### From source

Install the dependencies below, then run:

```sh
git clone <this repository>
cd dota-workshop-linux
./dota2-tools
```

### Dependencies

| Dependency | Needed for | Arch | Debian / Ubuntu | Fedora |
|---|---|---|---|---|
| Python 3.10+ | Everything | `python` | `python3` | `python3` |
| PySide6 or PyQt6 | Launcher | `pyside6` | `python3-pyside6.qtwidgets` | `python3-pyside6` |
| Pillow, NumPy | Renderer and metadata | `python-pillow python-numpy` | `python3-pil python3-numpy` | `python3-pillow python3-numpy` |
| OpenCV | Renderer and metadata | `python-opencv` | `python3-opencv` | `python3-opencv` |
| `source2viewer-cli` | Reading compiled maps | AUR | [ValveResourceFormat releases](https://github.com/ValveResourceFormat/ValveResourceFormat/releases) | Same |
| Gamescope, xdotool | Automated rendering | `gamescope xdotool` | `gamescope xdotool` | `gamescope xdotool` |
| `notify-send` | Optional notifications | `libnotify` | `libnotify-bin` | `libnotify` |

The AppImage already contains Python, Qt, Pillow, NumPy and OpenCV. Installing, updating and launching the tools need only Python and Qt; `dota2-tools --help` needs only Python.

### First start

The installer finds Steam and Dota automatically (native `~/.local/share/Steam`, `~/.steam/steam`, and Flatpak). If detection fails, set the Steam folder in the installer, in Settings, or with `--steam`. Check the paths, select Proton and choose how to download the Workshop Tools DLC:

- **Steam account:** enter your password and Steam Guard once. The login is remembered for updates.
- **QR code:** approve the login in the Steam mobile app.
- **No login:** paste the provided `download_depot` command into Steam's console. Repeat it when the Workshop Tools update.

Press **Install**. About 2 GB is downloaded; the remaining game files are linked from native Dota.

You can also install from a terminal:

```sh
./dota2-tools install --username NAME
./dota2-tools install --username NAME --qr
./dota2-tools install --client  # Use the running Steam client for downloads
```

To add the launcher to Steam, close Steam and use **Tools → Add to Steam**.

## How it works

- Steam's appinfo cache is read from `appcache/appinfo.vdf`, or from the newer sharded files under `appcache/appinfo/` when Steam has converted it.
- [DepotDownloader](https://github.com/SteamRE/DepotDownloader) downloads Windows binaries, shaders and the Workshop Tools at the same build as native Dota.
- Shared game content is linked or copied from the native installation. Steam's files are not modified.
- `game/dota_addons` and `content/dota_addons` are shared, so native Dota and Proton see the same addons.
- Updates download only changed files and refresh the links.
- Games and tools run through Proton inside the Steam Linux Runtime, in a separate Wine prefix. Steam must be running.

Steam credentials are used only for depot downloads. They are not sent anywhere else.

## Launcher

| Tab | Purpose |
|---|---|
| **Addons** | Select an addon and map, launch the tools, create addons and open VConsole. |
| **Map renderer** | Render top-down map images through an automated SFM session. |
| **Map Metadata** | Export navigation, entities, camps, routes and grid images. |
| **Proton** | Select or install Proton versions. |
| **Builds** | Download and switch between old Dota builds. |
| **Tools** | Relink files, open folders, add the launcher to Steam; the version and repository link. |

**Settings** contains paths, Proton, Steam login, runtime selection, automatic updates and the console terminal.

## Command line

```sh
# Installation and updates
dota2-tools --version
dota2-tools status
dota2-tools update [--if-needed]
dota2-tools link
dota2-tools add-to-steam

# Launching
dota2-tools launch [--addon NAME] [--map MAP] [--cfg]
dota2-tools launch [--addon NAME] [--map MAP] -- [game arguments]
dota2-tools new-addon FOLDER [--title NAME] [--map MAP]
dota2-tools vconsole [--port 29000] [--terminal]

# Proton and old builds
dota2-tools proton [list | use NAME | install [NAME|APPID]]
dota2-tools proton [install-ge [TAG] | remove NAME | runtime]
dota2-tools builds [list | refresh | import FILE | download BUILD]
dota2-tools builds [commands BUILD | use BUILD | reset | delete BUILD]

# Map tools
dota2-tools metadata --map MAP [--addon NAME] [--out DIR] [--grid UNITS]
                     [--neutrals auto|off|binary|inject]
dota2-tools render maps | prepare | auto | stitch | tiles ...
```

Run `dota2-tools COMMAND --help` for command-specific options.

## VConsole

```sh
dota2-tools vconsole
```

The terminal client waits for the game, prints console output and sends each entered line as a command. When the game closes, it waits for the next session.

It has been tested with Dota 2 under Proton and Artifact, both native and under Proton.

## Old builds

The **Builds** tab lists Dota 2 (app 570) and Source 1 Dota (app 316570) builds. It uses saved SteamDB pages and [D2-LRG-Metadata](https://github.com/leamare/D2-LRG-Metadata) for build and patch information.

- **Make active** launches the selected build. Source 1 builds run `dota.exe -console`.
- **Reset to latest** returns to the current native-linked installation.

## Map metadata

Export a base-game or addon map directly from its compiled resources:

```sh
dota2-tools metadata --map dota
dota2-tools metadata --addon my_addon --map my_map
```

By default, output goes to `~/Pictures/dota2-map-metadata/<addon-or-dota>/<map>`.

The export contains:

- `data/`: navigation, elevation, entities, camps, routes and river flow.
- `mapdata_converted.json`: converted map data.
- `metadata.json`: export information and neutral compositions.
- `img/`: individual grid images and the stitched `map_data.png`.

Use `--grid 16|32|64|128|256` to change the navigation cell size. Omitting it preserves the map's native grid. Dota terrain variants such as `dota_ti10` and `dota_journey` use base Dota gameplay geometry.

Neutral composition modes:

| Mode | Behavior |
|---|---|
| `auto` | The default: `inject`, for base maps and addons. |
| `off` | Do not export compositions. |
| `binary` | Read native compositions from the active Windows `server.dll`. |
| `inject` | Spawn every group/difficulty combination in a temporary addon and capture exact compositions through VConsole. A base map runs itself in that addon; an addon's map is replaced by stock Dota's. |

Every enabled mode exports `aggroTypes`, `neutralTypes`, `pullTypes` and `spawnTypes` alongside `compositions`. Spawn-group names and null entries mirror the composition matrix; other labels describe engine enums.

See [Map metadata details](docs/MAP_METADATA.md) for output structure, neutral extraction, elevation and compatibility behavior.

## Map renderer

The renderer creates an orthographic top-down image through an automated SFM session on a hidden display:

1. Prepare a temporary render addon and camera grid.
2. Render the camera cells in SFM.
3. Stitch the cells with tone correction.
4. Export full, cropped and web-sized images, with optional interactive-map tiles.

Run the complete pipeline or invoke its steps separately through `dota2-tools render`. Lighting and scale can be adjusted in the launcher.

Pre-run fixes handle tools materials, edge trees, lava, fountains, riverbeds and known terrain seams. See [Map renderer details](docs/MAP_RENDERER.md) for the full list and cache behavior.

## Build the AppImage

```sh
pip install python-appimage
packaging/appimage/build.sh
```

The resulting `Dota2-Workshop-Tools-x86_64.AppImage` is written to the current directory.

The version shown in the launcher's title, its Tools tab and `--version` is `git describe` of the checkout. The installed copy and the AppImage have no git, so `install_app` and the AppImage build write it into `dota2tools/_version.txt` (the AppImage build takes `VERSION` when set).
