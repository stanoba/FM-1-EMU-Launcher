# FM-1 EMU Launcher

A small cross-platform launcher for [fm1-emu](https://github.com/joakimeriksson/fm1-emu), Joakim
Eriksson's emulator of the M-VAVE FM-1. Pick a firmware from The Firmware Hub's list. The launcher
downloads it from its maker's own release, checks it against the list's sha256 and plays it in
`fm1-live` with your settings. Once a firmware is downloaded, it also works offline.

![The Play page: the firmware list with The Firmware Hub's statistics, favourites on top, the selected firmware's details, its own settings and the command it runs](docs/screenshots/launcher-play.png)

<sub>Firmware names, versions, authors and statistics in the screenshots: The Firmware Hub's list
([CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)). The description shown is from the
fm1-emu project's list (MIT).</sub>

## Features

- **Play page**
  - Find firmwares by searching, by type, or by downloaded, beta or favourite.
  - Sort by name, most installed, trending (installs in the last 7 days), GitHub stars, recently
    updated or recently added, or click a column's heading. The statistics are The Firmware Hub's.
  - Each firmware shows its maker and licence, links to its repository, its release page, its page on
    The Firmware Hub (`thefirmwarehub.com/firmware/<id>/`) and its cheat sheet, its picture, and
    notes from the fm1-emu project (the minimum clock, known problems).
  - Each firmware can have its own settings: CPU clock, MIDI channel, DX7 bank, whether its flash
    is kept, and extra arguments.
  - While a firmware plays, the status bar shows the MIDI inputs the emulator connected.
  - The page shows the exact command it will run.
- **Updates**
  - The launcher notices when a firmware in `FW/` is an older version of one in the list.
  - **Update to …** replaces one firmware, and **Update all** replaces every one that has a newer
    version. The new file is checked against the list's sha256, and the old one is moved to
    `FW/old/`, not deleted.
  - Each firmware keeps its saved flash across versions.
- **Pictures**
  - With a firmware, the launcher also saves its picture next to the package, under the same name
    (`FW/etch-1.88.fwsc` gets `FW/etch-1.88.png`). It is the one the firmware's card on The Firmware
    Hub shows, taken from the maker's own repository.
  - A firmware already in `FW/` gets its picture when it is selected.
  - PNG and GIF pictures show as they are. JPEG and WebP need [Pillow](https://python-pillow.org/),
    which is optional (`pip install pillow`). **Picture** always opens the file in the system's
    viewer.
- **Delete…** (or the Delete key in the list) deletes a firmware's package and its saved flash
  (`saves/`).
  - It asks first and lists every file it deletes and every file it keeps.
  - The firmware's picture stays in `FW/` and is still shown.
  - A saved flash that another version in `FW/` still uses is kept.
  - It cannot be used while the emulator runs.
- **Refresh** (F5) looks at `FW/` again, for a firmware saved there by hand. The launcher also does
  it by itself when its window gets the focus back and `FW/` has changed. It does not use the
  network.
- **Download shown** downloads every firmware the list currently shows that is not in `FW/` yet, so
  filter first (favourites, a type, a search). The launcher asks first, with the count and size, and
  the download can be stopped.
- **Settings page**: paths, network (offline mode, refreshing the lists), audio, MIDI, text size,
  emulation, advanced emulator options, and About. The MIDI section lists the MIDI inputs found on
  this computer (WinMM on Windows, CoreMIDI on macOS, ALSA on Linux).
- **Text size**: 12 points by default (14 on macOS). Change it in Settings, or anywhere with
  Ctrl + and Ctrl − (Cmd on macOS); Ctrl 0 resets it.
- **Offline**
  - The lists are kept in `cache/`, and the launcher never needs the internet to start.
  - Without a connection, or in offline mode, it plays what is in `FW/`, even with no list at all.
- **Saves**: each firmware keeps its own flash chip (presets, samples) in `saves/`.
- **One emulator at a time.** The launcher never kills the emulator, because the emulator writes the
  flash back when its window closes.
- **Command line**: `--list`, `--refresh`, and playing a firmware by name without the window.

## Requirements

- **Python 3.9 or newer with Tkinter.** The launcher uses only the standard library, so there is
  nothing to `pip install`.
  - Windows and macOS: the installer from [python.org](https://www.python.org/downloads/) includes Tk.
  - Debian / Ubuntu: `sudo apt install python3-tk`
  - Fedora: `sudo dnf install python3-tkinter`
  - Optional: [Pillow](https://python-pillow.org/) (`pip install pillow`), to show JPEG and WebP
    pictures too, and to scale every picture smoothly.
- **fm1-emu for your system**, from its [releases](https://github.com/joakimeriksson/fm1-emu/releases).
  Builds exist for Windows x86-64, macOS arm64, and Linux x86-64 and arm64.

## Setup

```sh
git clone https://github.com/stanoba/FM-1-EMU-Launcher.git
cd FM-1-EMU-Launcher
```

1. Download fm1-emu for your system and unpack it into `emulator/`. The launcher looks for
   `fm1-live` (`fm1-live.exe` on Windows) there and up to four folders below it.
2. The emulator is not signed. Windows SmartScreen may stop it the first time ("More info", then
   "Run anyway"). On macOS, allow it in System Settings, Privacy & Security.
3. Optional: put `.fwsc` packages you already have into `FW/`, and DX7 banks into `syx/`.

## Use

- Windows: double-click `launcher.pyw`.
- macOS / Linux: run `python3 launcher.pyw`.

On the Play page, pick a firmware and press **Play** (or double-click it). If the firmware is not
downloaded yet, the launcher downloads it first.

The list marks each firmware's state:

| Mark | Meaning |
|---|---|
| ✓ | downloaded |
| ↑ | an older version in `FW/`: a newer one is listed (**Update to …**, **Update all**) |
| ↓ | can be downloaded from the maker's release |
| ↗ | the maker publishes it only on their own page; **Open maker's page** opens it, you save the file into `FW/`, and it shows up after **Refresh** |
| ⛔ | not for the selected flash chip |
| ⚠ | the fm1-emu project lists a known problem |

The command line:

```sh
python3 launcher.pyw --list            # downloaded firmwares (--all: every one)
python3 launcher.pyw felucca           # play one (by id, file name or name), downloading it if needed
python3 launcher.pyw --refresh         # read the lists that are due (at most once a day)
python3 launcher.pyw --update          # replace older versions in FW (old files go to FW/old)
python3 launcher.pyw --offline ...     # do not connect this time
```

## Folders

```
FM-1-EMU-Launcher/
├─ launcher.pyw       start it
├─ fm1launcher/       the code (standard library only)
├─ config.json        your settings, written by the Settings page (not in git)
├─ emulator/          fm1-emu, downloaded by you (not in git)
├─ FW/                firmware packages and their pictures (not in git)
│  └─ old/            older versions replaced by updates
├─ syx/               DX7 banks (not in git)
├─ saves/             each firmware's flash (not in git)
└─ cache/             the lists, file hashes, the last run's log (not in git; safe to delete)
```

## Settings

![The Settings page: paths, network, audio, MIDI, text size, emulation, advanced options and About](docs/screenshots/launcher-settings.png)

`config.json` is created on the first change. A blank value or `null` means the emulator's own
default: the flag is not passed at all.

| Setting | Emulator |
|---|---|
| CPU clock (MHz) | `--mhz` |
| Flash chip | `--flash-chip p25q80` (stock Puya) or `uc25hq80` (units sold since autumn 2026) |
| Keep each firmware's flash | `--flash saves/<firmware>.bin` |
| Latency, buffer, exclusive | `--latency MS`, `--buffer FRAMES`, `--exclusive` (Windows) |
| MIDI input | `--midi all\|none\|NAME`: every input whose name contains NAME (ignoring case) |
| Send to channel | `--midi-ch N`: rewrites the channel of every note and controller; blank: as sent. M-VAVE's own firmware listens on 2 and always gets 2, unless its own MIDI channel says otherwise |
| USB cable | `--usb`: the firmware's USB-MIDI port shows up on this computer as "<name> (emu)" (macOS and Linux; on Windows no device appears) |
| Controller profile, MIDI log | `--map`, `--midi-log`: only with an fm1-emu version that has them (0.5.1 does not). The launcher reads `fm1-live --help` and never passes an option the emulator does not list |
| Strict, timed LCD, interpreter only | `FM1_STRICT=1`, `FM1_LCD_TIMED=1`, `FM1_NO_JIT=1` |
| Flaky core 1, core 1 survives | `--flaky-core1 RATE --seed N`, `--cpu1-survives` |
| Per firmware | `--mhz`, `--midi-ch`, `--syx BANK.syx`, `--flash` on or off, extra arguments |
| Text size | the launcher's own (`appearance.fontSize`), not passed to the emulator |

The launcher does not use the emulator's batch and headless modes (`fm1-emu`, `--bench`, `--shot`,
`--record`) or `--bin` / `--fw`.

## Where the lists and packages come from

**The firmware list** is The Firmware Hub's
[catalog.json](https://thefirmwarehub.com/kb/#catalog).

> Firmware list: The Firmware Hub – [thefirmwarehub.com](https://thefirmwarehub.com), licensed
> [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Changes: merged with the fm1-emu
> project's list (minimum clocks, emulator notes, a few firmwares the Hub does not list) and
> limited to FM-1 packages.

The launcher keeps the Hub's [rules for apps](https://thefirmwarehub.com/kb/#catalog):

- It names the Hub, with a working link, on the Play page and in About.
- It names each firmware's maker and links its repository.
- It reads `catalog.json` at most once a day, with the User-Agent
  `FM-1-EMU-Launcher/<version> (+https://github.com/stanoba/FM-1-EMU-Launcher)`. It does not read
  the Hub's pages.
- It never downloads packages from the Hub. A package comes from its maker's own release, either a
  GitHub release asset or the maker's own address in the list. Where a maker publishes only on
  their own page, the launcher opens that page, and you save the file into `FW/`.
- For a GitHub release, it first tries the file's direct address (the release's tag and the
  package's name). Only when the release names the file differently does it ask GitHub's API,
  which allows 60 requests an hour without an account.
- A Hub firmware is only used when its sha256 matches the list. A file that does not match is
  listed as a local file.
- With the UC25HQ80 flash chip selected, firmwares marked `"chip": "old"` are neither downloaded
  nor played.
- A firmware that drops out of the list is no longer offered. A copy already in `FW/` is shown as
  a local file.
- The installs, 7-day installs and stars columns are the Hub's own statistics, from the same list.
- Pictures and cheat sheets belong to the makers.
  - A picture is the image the maker's `fmhub.json` names, as the Hub's list carries it. The
    launcher downloads it from the maker's own repository, not from the Hub.
  - It is shown with the maker's name and a link to their repository, and kept only in `FW/`,
    which is not in git.
  - A cheat sheet is only linked, never downloaded.

**Older versions** are recognised in two ways:
- The launcher remembers, in `cache/library.json`, the sha256 of every file it has seen match the
  list. When the list moves on to a newer version, it still knows what that file is.
- Failing that, a file whose name is a listed package's name with another version (for example
  `felucca-1.8.3.fwsc` for `felucca-1.8.4.fwsc`) is taken as probably an older version, and is
  marked that way.

**The fm1-emu list** is [web/firmwares.json](https://github.com/joakimeriksson/fm1-emu/blob/master/web/firmwares.json)
(MIT). It supplies the minimum clock, the known emulator problems, and a few firmwares the Hub
does not list. Its packages are downloaded from their makers' own addresses. Where it has no
checksum, the launcher asks before downloading.

**M-VAVE's firmwares**:
- V15 comes from M-VAVE's own [fm1_open](https://github.com/m-vave/fm1_open) repository
  (Apache-2.0), checked against the Hub's sha256.
- The current version (V16) is M-VAVE's own. The launcher does not download it: get `FM-1.fwsc`
  from M-VAVE and put it into `FW/`.

**Ownership**: firmware descriptions belong to their makers, and every firmware belongs to its
authors under its own licence. This repository contains no third-party files: no emulator
binaries, firmware packages, downloaded lists, DX7 banks or saves (see `.gitignore`).

## License

The launcher's code is under the [MIT License](LICENSE).

The MIT License covers only this repository's code. Everything the launcher downloads or runs
keeps its own terms:

- The firmware list is The Firmware Hub's, licensed CC BY 4.0. Each user's copy is downloaded at
  run time and is not part of this repository.
- The emulator is fm1-emu, under the MIT License, by Joakim Eriksson.
- Each firmware belongs to its authors and is under its own licence.
