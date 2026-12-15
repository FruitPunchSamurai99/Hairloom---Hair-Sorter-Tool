"""
Hairloom 2.0 dependency & mod-manager detection.

Finds the Skyrim Data folder, Vortex staging, and Mod Organizer 2 (MO2)
folders — including MO2 active profile detection and modlist.txt priority
parsing so loose files and ESPs resolve in the exact order Skyrim sees them.
"""

import os
import glob
import json
import re


# =====================================================================
# Vortex staging folder
# =====================================================================

def find_vortex_staging():
    """Try to find the Vortex mod staging folder for Skyrim SE."""
    paths = [
        r"D:\Vortex Mods\skyrimse",
        r"C:\Vortex Mods\skyrimse",
        os.path.join(os.environ.get('APPDATA', ''), 'Vortex', 'skyrimse', 'mods'),
    ]
    for p in paths:
        if p and os.path.isdir(p):
            return p

    for base_name in ('SweptVortex', 'Vortex'):
        vconfig = os.path.join(os.environ.get('APPDATA', ''),
                               base_name, 'vortex.json')
        if not os.path.isfile(vconfig):
            continue
        try:
            with open(vconfig, 'r', encoding='utf-8') as f:
                cfg = json.load(f)
        except Exception:
            continue
        for key in ('modStagingFolder', 'modStagingPath'):
            p = _dig_json(cfg, key)
            if p:
                skyrim_p = os.path.join(p, 'skyrimse')
                if os.path.isdir(skyrim_p):
                    return skyrim_p
                if os.path.isdir(p):
                    return p

    return None


def _dig_json(obj, key, depth=4):
    """Find key anywhere in a nested JSON blob."""
    if depth < 0:
        return None
    if isinstance(obj, dict):
        if key in obj and isinstance(obj[key], str):
            return obj[key]
        for v in obj.values():
            found = _dig_json(v, key, depth - 1)
            if found:
                return found
    elif isinstance(obj, list):
        for v in obj:
            found = _dig_json(v, key, depth - 1)
            if found:
                return found
    return None


# =====================================================================
# Mod Organizer 2
# =====================================================================

def _mo2_instances(localappdata):
    """Yield (name, folder) for every registered MO2 instance."""
    mo2_dir = os.path.join(localappdata, 'ModOrganizer')
    if os.path.isdir(mo2_dir):
        for name in os.listdir(mo2_dir):
            folder = os.path.join(mo2_dir, name)
            if os.path.isdir(folder):
                yield name, folder


def _mo2_game_folder(instance_folder):
    """Find the game-specific subfolder of an MO2 instance folder."""
    for cand in ('Skyrim Special Edition', 'SkyrimSE', 'skyrimse'):
        p = os.path.join(instance_folder, cand)
        if os.path.isdir(p):
            return p
    return instance_folder


def _mo2_staging_from_game_folder(game_folder):
    mods = os.path.join(game_folder, 'mods')
    if os.path.isdir(mods):
        return mods
    return None


def _mo2_portable_installations():
    """Find portable MO2 installs (ModOrganizer.exe + mods folder)."""
    patterns = []
    for drive in ('C', 'D', 'E', 'F'):
        patterns += [
            rf"{drive}:\Modding\MO2\*\mods",
            rf"{drive}:\Modding\Mod Organizer 2\*\mods",
            rf"{drive}:\Games\Mod Organizer 2\*\mods",
            rf"{drive}:\Games\MO2\*\mods",
            rf"{drive}:\SteamLibrary\steamapps\common\*Mod Organizer*\mods",
        ]
    seen = set()
    for pat in patterns:
        for m in glob.glob(pat):
            root = os.path.dirname(m)
            if root.lower() in seen:
                continue
            if glob.glob(os.path.join(root, 'ModOrganizer*.exe')) or \
                    glob.glob(os.path.join(root, '*.ini')):
                seen.add(root.lower())
                return m
    return None


def find_mo2_staging():
    """Find the MO2 'mods' folder for Skyrim SE."""
    localappdata = os.environ.get('LOCALAPPDATA', '')
    if localappdata:
        for _name, instance in _mo2_instances(localappdata):
            game = _mo2_game_folder(instance)
            mods = _mo2_staging_from_game_folder(game)
            if mods:
                return mods

    portable = _mo2_portable_installations()
    if portable:
        return portable

    for p in (r"C:\Modding\MO2\mods",
              r"D:\Modding\MO2\mods",
              r"C:\Games\Mod Organizer 2\mods",
              r"D:\Games\Mod Organizer 2\mods"):
        if os.path.isdir(p):
            return p
    return None


def mo2_root_from_staging(staging_path):
    """Return the MO2 root directory (parent of 'mods/'), or None."""
    if not staging_path:
        return None
    root = os.path.dirname(os.path.abspath(staging_path))
    if os.path.isdir(os.path.join(root, 'profiles')):
        return root
    return None


def list_mo2_profiles(staging_path):
    """Return sorted list of MO2 profile directory names."""
    root = mo2_root_from_staging(staging_path)
    if not root:
        return []
    profiles_dir = os.path.join(root, 'profiles')
    if not os.path.isdir(profiles_dir):
        return []
    return sorted(
        n for n in os.listdir(profiles_dir)
        if os.path.isdir(os.path.join(profiles_dir, n))
    )


def detect_mo2_active_profile(staging_path, preferred=None):
    """Detect the active MO2 profile name.

    Resolution order:
      1. Explicitly configured `preferred` profile (if it exists)
      2. `selected_profile` from ModOrganizer.ini (handles @ByteArray(...))
      3. Profile with the most recently modified plugins.txt
      4. First profile alphabetically
    """
    profiles = list_mo2_profiles(staging_path)
    if not profiles:
        return None
    if preferred and preferred in profiles:
        return preferred

    root = mo2_root_from_staging(staging_path)
    ini_path = os.path.join(root, 'ModOrganizer.ini')
    if os.path.isfile(ini_path):
        try:
            with open(ini_path, 'r', encoding='utf-8-sig', errors='replace') as f:
                for line in f:
                    stripped = line.strip()
                    if stripped.lower().startswith('selected_profile'):
                        _, _, val = stripped.partition('=')
                        val = val.strip()
                        m = re.match(r'^@ByteArray\((.*)\)$', val)
                        if m:
                            val = m.group(1)
                        val = val.strip('"').strip("'")
                        if val in profiles:
                            return val
        except OSError:
            pass

    # Fallback: newest plugins.txt
    candidates = []
    for name in profiles:
        p = os.path.join(root, 'profiles', name, 'plugins.txt')
        if os.path.isfile(p):
            try:
                candidates.append((os.path.getmtime(p), name))
            except OSError:
                pass
    if candidates:
        return sorted(candidates)[-1][1]
    return profiles[0]


def mo2_profile_dir(staging_path, preferred=None):
    """Return the full path to the active MO2 profile folder, or None."""
    root = mo2_root_from_staging(staging_path)
    if not root:
        return None
    prof = detect_mo2_active_profile(staging_path, preferred=preferred)
    if not prof:
        return None
    return os.path.join(root, 'profiles', prof)


def read_mo2_modlist(staging_path, preferred_profile=None):
    """Read MO2's modlist.txt and return enabled mod folder names in
    HIGHEST-PRIORITY-FIRST order (the winning mod is index 0).

    MO2 stores modlist.txt top = highest priority, bottom = lowest priority:
      +ModName  -> enabled
      -ModName  -> disabled (skipped)
      *ModName  -> unmanaged / DLC (skipped from staging mods)
    Returns None if modlist.txt is not available (e.g. Vortex or custom layout).
    """
    pdir = mo2_profile_dir(staging_path, preferred=preferred_profile)
    if not pdir:
        return None
    modlist_path = os.path.join(pdir, 'modlist.txt')
    if not os.path.isfile(modlist_path):
        return None

    enabled = []
    try:
        with open(modlist_path, 'r', encoding='utf-8-sig', errors='replace') as f:
            for line in f:
                line = line.rstrip('\r\n')
                if not line or line.startswith('#'):
                    continue
                if line.startswith('+'):
                    mod_name = line[1:]
                    if mod_name and os.path.isdir(os.path.join(staging_path, mod_name)):
                        enabled.append(mod_name)
    except OSError:
        return None
    return enabled


def mo2_overwrite_dir(staging_path):
    """Return MO2's overwrite/ folder path if it exists (highest priority)."""
    root = mo2_root_from_staging(staging_path)
    if not root:
        return None
    ov = os.path.join(root, 'overwrite')
    return ov if os.path.isdir(ov) else None


def mo2_profiles_info(staging_path, preferred=None):
    """Human-readable summary of detected MO2 profiles."""
    names = list_mo2_profiles(staging_path)
    if not names:
        return ''
    active = detect_mo2_active_profile(staging_path, preferred=preferred)
    preview = ', '.join(names[:4])
    if len(names) > 4:
        preview += f', +{len(names) - 4} more'
    return f"Active: {active}  ({len(names)} profile(s): {preview})"


# =====================================================================
# Skyrim Data folder
# =====================================================================

def find_skyrim_data():
    """Find the Skyrim Special Edition Data folder."""
    paths = [
        r"C:\Program Files (x86)\Steam\steamapps\common\Skyrim Special Edition\Data",
        r"D:\SteamLibrary\steamapps\common\Skyrim Special Edition\Data",
        r"E:\SteamLibrary\steamapps\common\Skyrim Special Edition\Data",
        r"D:\Steam\steamapps\common\Skyrim Special Edition\Data",
        r"E:\Steam\steamapps\common\Skyrim Special Edition\Data",
    ]
    for p in paths:
        if os.path.isdir(p):
            return p

    for drive in ('C', 'D', 'E', 'F'):
        for pat in (
            rf"{drive}:\SteamLibrary\steamapps\common\Skyrim Special Edition\Data",
            rf"{drive}:\Program Files (x86)\Steam\steamapps\common\Skyrim Special Edition\Data",
        ):
            matches = glob.glob(pat)
            if matches:
                return matches[0]

    return None


# =====================================================================
# Full dependency check
# =====================================================================

def check_all(preferred_mo2_profile=None):
    """Run all dependency checks. Returns a dict of results."""
    vortex_staging = find_vortex_staging()
    mo2_staging = find_mo2_staging()
    skyrim_data = find_skyrim_data()

    return {
        'vortex_staging': {
            'path': vortex_staging,
            'found': vortex_staging is not None,
        },
        'mo2_staging': {
            'path': mo2_staging,
            'found': mo2_staging is not None,
            'profiles': mo2_profiles_info(mo2_staging, preferred=preferred_mo2_profile)
                        if mo2_staging else '',
            'profile_list': list_mo2_profiles(mo2_staging) if mo2_staging else [],
            'active_profile': detect_mo2_active_profile(mo2_staging, preferred=preferred_mo2_profile)
                              if mo2_staging else None,
        },
        'skyrim_data': {
            'path': skyrim_data,
            'found': skyrim_data is not None,
        },
    }
