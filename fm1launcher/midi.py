"""The computer's MIDI inputs, named as fm1-live sees them, using only the standard library.

fm1-live (through midir) uses WinMM on Windows, CoreMIDI on macOS and ALSA on Linux; these
functions ask the same system, so a name picked here matches with `--midi NAME`
(fm1-live takes every input whose name contains NAME, ignoring case).
"""

from __future__ import annotations

import ctypes
import os
import re
import subprocess
import sys
from pathlib import Path


def list_inputs() -> list[str] | None:
    """The MIDI inputs' names, or None when this system cannot be asked."""
    try:
        if os.name == "nt":
            return _windows()
        if sys.platform == "darwin":
            return _macos()
        if sys.platform.startswith("linux"):
            return _linux()
    except (OSError, AttributeError, ValueError, TypeError):
        return None
    return None


def _unique(names) -> list[str]:
    out: list[str] = []
    for n in names:
        n = n.strip()
        if n and n not in out:
            out.append(n)
    return out


def _windows() -> list[str]:
    from ctypes import wintypes

    class MIDIINCAPSW(ctypes.Structure):
        _fields_ = [("wMid", wintypes.WORD), ("wPid", wintypes.WORD), ("vDriverVersion", wintypes.UINT),
                    ("szPname", wintypes.WCHAR * 32), ("dwSupport", wintypes.DWORD)]

    winmm = ctypes.WinDLL("winmm")
    winmm.midiInGetNumDevs.restype = ctypes.c_uint
    winmm.midiInGetDevCapsW.argtypes = [ctypes.c_size_t, ctypes.c_void_p, ctypes.c_uint]
    winmm.midiInGetDevCapsW.restype = ctypes.c_uint
    names = []
    for i in range(winmm.midiInGetNumDevs()):
        caps = MIDIINCAPSW()
        if winmm.midiInGetDevCapsW(i, ctypes.byref(caps), ctypes.sizeof(caps)) == 0:
            names.append(caps.szPname)
    return _unique(names)


def _macos() -> list[str]:
    cm = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/CoreMIDI.framework/CoreMIDI")
    cf = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    cm.MIDIGetNumberOfSources.restype = ctypes.c_ulong
    cm.MIDIGetSource.argtypes = [ctypes.c_ulong]
    cm.MIDIGetSource.restype = ctypes.c_uint32
    cm.MIDIObjectGetStringProperty.argtypes = [ctypes.c_uint32, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
    cm.MIDIObjectGetStringProperty.restype = ctypes.c_int32
    cf.CFStringGetCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_long, ctypes.c_uint32]
    cf.CFStringGetCString.restype = ctypes.c_bool
    cf.CFRelease.argtypes = [ctypes.c_void_p]
    utf8 = 0x08000100
    key = ctypes.c_void_p.in_dll(cm, "kMIDIPropertyDisplayName")
    names = []
    for i in range(cm.MIDIGetNumberOfSources()):
        src = cm.MIDIGetSource(i)
        if not src:
            continue
        s = ctypes.c_void_p()
        if cm.MIDIObjectGetStringProperty(src, key, ctypes.byref(s)) == 0 and s.value:
            buf = ctypes.create_string_buffer(512)
            if cf.CFStringGetCString(s, buf, len(buf), utf8):
                names.append(buf.value.decode("utf-8", "replace"))
            cf.CFRelease(s)
    return _unique(names)


def _linux() -> list[str] | None:
    """ALSA sequencer ports another program can read from (as midir lists them)."""
    proc = Path("/proc/asound/seq/clients")
    if proc.exists():
        names, client = [], None
        for line in proc.read_text(errors="replace").splitlines():
            m = re.match(r'Client\s+\d+\s*:\s*"(.*)"', line)
            if m:
                client = m.group(1)
                continue
            m = re.match(r'\s+Port\s+\d+\s*:\s*"(.*)"\s*\((.)', line)
            if m and client not in (None, "System") and m.group(2) == "R":   # readable and subscribable
                names.append(m.group(1))
        return _unique(names)
    try:
        out = subprocess.run(["aconnect", "-i"], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    names, client = [], None
    for line in out.splitlines():
        m = re.match(r"client\s+\d+:\s*'(.*?)'", line)
        if m:
            client = m.group(1)
            continue
        m = re.match(r"\s+\d+\s+'(.*?)'", line)
        if m and client not in (None, "System"):
            names.append(m.group(1))
    return _unique(names)
