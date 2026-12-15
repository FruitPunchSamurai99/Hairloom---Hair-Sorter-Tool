"""
Hairloom 2.0 ESP / ESM / ESL Reader
====================================

Reads HDPT (Head Part) records directly from Skyrim SE/AE plugin binaries.
Key v2.0 upgrades over v0.7.1:
  - True Skyrim SE/AE load-order handling:
      * Implicit base masters (Skyrim.esm, Update.esm, DLCs, Skyrim.ccc)
      * Strictly respects `*` enabled prefix in plugins.txt (ignores disabled)
      * True ESL / ESPFE slot allocation (FE 000 - FE FFF) vs regular (00 - FD)
  - MO2 standalone plugin resolution:
      * Locates mod ESPs inside MO2's enabled mods (via modlist.txt priority
        + overwrite/) even when Hairloom is NOT launched through MO2 USVFS
  - Extracts FULL display names (ignoring localized string IDs safely),
    origin plugin + local FormID (stable across load-order changes), and
    provides raw HDPT binary extraction for lossless full-record overrides.
"""

import os
import zlib
import struct

from . import dependencies

# Record flags
COMPRESSED_FLAG = 0x00040000
TES4_LOCALIZED_FLAG = 0x00000080
TES4_LIGHT_FLAG = 0x00000200

# Implicit base masters loaded before plugins.txt in Skyrim SE/AE
IMPLICIT_MASTERS = (
    'Skyrim.esm',
    'Update.esm',
    'Dawnguard.esm',
    'HearthFires.esm',
    'Dragonborn.esm',
)

# Backward-compatible TSV columns + v2.0 extended columns at the end
TSV_HEADER = (
    'plugin\tformid\tedid\tmodl\tdata\tpnam\tparts'
    '\tfull\torigin_plugin\torigin_local_id\tsource_path\ttxst_diffuse'
    '\tis_hairloom_override'
)

# Marker written by esp_generator into every Hairloom Override ESP's TES4
# header (CNAM author = 'Hairloom 2.x', SNAM description contains the word
# 'Hairloom'). Used to recognize our own override plugins on a re-scan so the
# hairs they hide are kept in the gallery instead of vanishing.
HAIRLOOM_MARKER = b'Hairloom'


# =====================================================================
# Plugin discovery & MO2 virtual resolution
# =====================================================================

def find_plugins_txt(cfg=None):
    """Locate plugins.txt for Skyrim SE.

    If MO2 is the active manager, prefer the active MO2 profile's
    plugins.txt FIRST (avoids reading a stale AppData plugins.txt).
    """
    try:
        from . import config as _cfg
        if cfg is None:
            cfg = _cfg.load_config()
        staging, manager = _cfg.active_staging(cfg)
        preferred_prof = cfg.get('mo2_profile')
    except Exception:
        staging, manager, preferred_prof = None, None, None

    mo2_plugins = None
    if staging:
        pdir = dependencies.mo2_profile_dir(staging, preferred=preferred_prof)
        if pdir:
            cand = os.path.join(pdir, 'plugins.txt')
            if os.path.isfile(cand):
                mo2_plugins = cand

    localappdata = os.environ.get('LOCALAPPDATA', '')
    appdata_plugins = None
    if localappdata:
        cand = os.path.join(localappdata, 'Skyrim Special Edition', 'plugins.txt')
        if os.path.isfile(cand):
            appdata_plugins = cand

    if manager == 'mo2':
        return mo2_plugins or appdata_plugins
    return appdata_plugins or mo2_plugins


def read_load_order(plugins_txt_path):
    """Read plugins.txt -> ordered list of ACTIVE plugin filenames.

    In Skyrim SE/AE, enabled plugins are prefixed with `*`. Disabled plugins
    lack `*` and MUST be skipped. If a file has no `*`-prefixed entries at
    all (legacy / synthetic test file), all non-comment lines are returned.
    """
    if not plugins_txt_path or not os.path.isfile(plugins_txt_path):
        return []

    starred = []
    plain = []
    with open(plugins_txt_path, 'r', encoding='utf-8-sig', errors='replace') as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith('#'):
                continue
            if line.startswith('*'):
                name = line[1:].strip()
                if name:
                    starred.append(name)
            else:
                plain.append(line)

    # SSE/AE format uses '*' for active plugins; only fall back to plain
    # lines if the file contains zero '*' markers.
    return starred if starred else plain


def _read_skyrim_ccc(data_folder):
    """Read implicit AE Creation Club master order from Skyrim.ccc if present."""
    if not data_folder:
        return []
    ccc_path = os.path.join(os.path.dirname(os.path.abspath(data_folder)), 'Skyrim.ccc')
    if not os.path.isfile(ccc_path):
        return []
    out = []
    try:
        with open(ccc_path, 'r', encoding='utf-8-sig', errors='replace') as f:
            for line in f:
                name = line.strip()
                if name and not name.startswith('#'):
                    out.append(name)
    except OSError:
        pass
    return out


def build_plugin_resolver(data_folder, staging_folder=None, manager=None,
                          mo2_profile=None):
    """Build {plugin_filename_lower: full_disk_path} respecting manager priority.

    - MO2: Skyrim/Data -> enabled mods in modlist.txt (lowest to highest
      priority) -> MO2 overwrite/ (highest priority).
    - Vortex / other: staging folders (fallback) -> Skyrim/Data (deployed).
    """
    resolved = {}

    def _scan_dir_top(directory):
        if not directory or not os.path.isdir(directory):
            return
        try:
            for name in os.listdir(directory):
                low = name.lower()
                if low.endswith(('.esp', '.esm', '.esl')):
                    full = os.path.join(directory, name)
                    if os.path.isfile(full):
                        resolved[low] = full
        except OSError:
            pass

    if manager == 'mo2' and staging_folder and os.path.isdir(staging_folder):
        # 1. Base game Data folder (lowest priority)
        _scan_dir_top(data_folder)

        # 2. Enabled mods from modlist.txt (bottom -> top so higher wins)
        enabled_mods = dependencies.read_mo2_modlist(
            staging_folder, preferred_profile=mo2_profile
        )
        if enabled_mods is not None:
            for mod_name in reversed(enabled_mods):
                _scan_dir_top(os.path.join(staging_folder, mod_name))
        else:
            # Fallback if modlist.txt is absent
            try:
                for mod_name in sorted(os.listdir(staging_folder)):
                    _scan_dir_top(os.path.join(staging_folder, mod_name))
            except OSError:
                pass

        # 3. MO2 overwrite/ (highest priority)
        ov = dependencies.mo2_overwrite_dir(staging_folder)
        if ov:
            _scan_dir_top(ov)
    else:
        # Vortex: staging as fallback, Data folder as deployed truth
        if staging_folder and os.path.isdir(staging_folder):
            try:
                for mod_name in sorted(os.listdir(staging_folder)):
                    _scan_dir_top(os.path.join(staging_folder, mod_name))
            except OSError:
                pass
        _scan_dir_top(data_folder)

    return resolved


def build_full_load_order(data_folder, plugins_txt_path, plugin_resolver=None):
    """Build complete active load order: implicit base ESMs + Skyrim.ccc +
    active plugins.txt entries, deduplicated case-insensitively."""
    seen = set()
    ordered = []

    def _has_plugin(name):
        low = name.lower()
        if plugin_resolver is not None and low in plugin_resolver:
            return True
        return bool(data_folder and os.path.isfile(os.path.join(data_folder, name)))

    def _add(name):
        low = name.lower()
        if low not in seen:
            seen.add(low)
            ordered.append(name)

    for base in IMPLICIT_MASTERS:
        if _has_plugin(base):
            _add(base)

    for cc in _read_skyrim_ccc(data_folder):
        if _has_plugin(cc):
            _add(cc)

    for plug in read_load_order(plugins_txt_path):
        _add(plug)

    return ordered


# =====================================================================
# ESP binary parsing
# =====================================================================

def parse_tes4_info(data):
    """Parse TES4 header. Returns (masters, tes4_flags, next_offset)."""
    if len(data) < 24 or data[0:4] != b'TES4':
        return [], 0, len(data)

    data_size = struct.unpack_from('<I', data, 4)[0]
    flags = struct.unpack_from('<I', data, 8)[0]
    tes4_data = data[24:24 + data_size]

    if flags & COMPRESSED_FLAG and len(tes4_data) >= 4:
        try:
            tes4_data = zlib.decompress(tes4_data[4:])
        except Exception:
            pass

    masters = []
    offset = 0
    while offset + 6 <= len(tes4_data):
        sig = tes4_data[offset:offset + 4]
        size = struct.unpack_from('<H', tes4_data, offset + 4)[0]
        if offset + 6 + size > len(tes4_data):
            break
        if sig == b'MAST':
            raw = tes4_data[offset + 6:offset + 6 + size].rstrip(b'\x00')
            masters.append(raw.decode('utf-8', errors='replace'))
        offset += 6 + size

    return masters, flags, 24 + data_size


def is_hairloom_override_plugin(filepath, data=None):
    """True if the plugin is a Hairloom-generated Override ESP.

    Detection: the generator writes CNAM author 'Hairloom 2.x' and an SNAM
    description that names Hairloom. Either marker is sufficient — so ESPs
    generated by older Hairloom versions and renamed output files still
    round-trip. `data` may be passed to avoid re-reading the file.
    """
    try:
        if data is None:
            with open(filepath, 'rb') as f:
                data = f.read()
    except OSError:
        return False
    if len(data) < 24 or data[:4] != b'TES4':
        return False
    data_size = struct.unpack_from('<I', data, 4)[0]
    flags = struct.unpack_from('<I', data, 8)[0]
    tes4_data = data[24:24 + data_size]
    if flags & COMPRESSED_FLAG and len(tes4_data) >= 4:
        try:
            tes4_data = zlib.decompress(tes4_data[4:])
        except Exception:
            return False
    offset = 0
    while offset + 6 <= len(tes4_data):
        sig = tes4_data[offset:offset + 4]
        size = struct.unpack_from('<H', tes4_data, offset + 4)[0]
        if offset + 6 + size > len(tes4_data):
            break
        if sig in (b'CNAM', b'SNAM'):
            sub = tes4_data[offset + 6:offset + 6 + size]
            if HAIRLOOM_MARKER in sub:
                return True
        offset += 6 + size
    return False


def parse_tes4(data):
    """Backward-compatible wrapper returning (masters, next_offset)."""
    masters, _flags, next_offset = parse_tes4_info(data)
    return masters, next_offset


def is_light_plugin(filepath, tes4_flags):
    """True if plugin occupies an ESL/ESPFE slot (0xFE 000..FFF)."""
    return filepath.lower().endswith('.esl') or bool(tes4_flags & TES4_LIGHT_FLAG)


def peek_is_light_plugin(filepath):
    """Quickly read just the 24-byte TES4 header to check the Light flag."""
    if filepath.lower().endswith('.esl'):
        return True
    try:
        with open(filepath, 'rb') as f:
            hdr = f.read(24)
        if len(hdr) >= 12 and hdr[:4] == b'TES4':
            flags = struct.unpack_from('<I', hdr, 8)[0]
            return bool(flags & TES4_LIGHT_FLAG)
    except OSError:
        pass
    return False


def decompress_record(record_data):
    """Decompress a compressed record's data. First 4 bytes = uncompressed size."""
    if len(record_data) < 4:
        return record_data
    try:
        return zlib.decompress(record_data[4:])
    except Exception:
        return record_data


def iter_subrecords(record_data):
    """Yield (sig_bytes, payload_bytes) handling XXXX extended sizes cleanly."""
    offset = 0
    n = len(record_data)
    pending_size = None
    while offset + 6 <= n:
        sig = record_data[offset:offset + 4]
        size = struct.unpack_from('<H', record_data, offset + 4)[0]
        if sig == b'XXXX' and size == 4 and offset + 10 <= n:
            pending_size = struct.unpack_from('<I', record_data, offset + 6)[0]
            offset += 10
            continue
        if pending_size is not None:
            size = pending_size
            pending_size = None
        if offset + 6 + size > n:
            break
        yield sig, record_data[offset + 6:offset + 6 + size]
        offset += 6 + size


_SIG_FIELD = {
    b'EDID': 'edid',
    b'MODL': 'modl',
    b'DATA': 'data',
    b'PNAM': 'pnam',
    b'HNAM': 'hnam',
    b'FULL': 'full',
    b'TNAM': 'tnam',
}


def _apply_sub(result, sig, sub, localized=False):
    if sig == b'EDID':
        result['edid'] = sub.rstrip(b'\x00').decode('utf-8', errors='replace')
    elif sig == b'FULL':
        # Localized plugins store a 4-byte string-table ID instead of inline text
        if localized and len(sub) == 4:
            return
        text = sub.rstrip(b'\x00').decode('utf-8', errors='replace').strip()
        # Sanity check: ignore binary garbage
        if text and all(ch.isprintable() for ch in text):
            result['full'] = text
    elif sig == b'MODL':
        result['modl'] = sub.rstrip(b'\x00').decode('utf-8', errors='replace')
    elif sig == b'DATA':
        result['data'] = sub[0] if len(sub) > 0 else 0
    elif sig == b'PNAM':
        if len(sub) >= 4:
            result['pnam'] = str(struct.unpack_from('<I', sub, 0)[0])
        elif len(sub) > 0:
            result['pnam'] = str(sub[0])
        else:
            result['pnam'] = '0'
    elif sig == b'HNAM':
        refs = [struct.unpack_from('<I', sub, k)[0]
                for k in range(0, len(sub) - 3, 4)]
        result['hnam'] = list(result.get('hnam') or []) + refs
    elif sig == b'TNAM' and len(sub) >= 4:
        result['tnam'] = struct.unpack_from('<I', sub, 0)[0]


def parse_hdpt_record(record_data, localized=False):
    """Parse HDPT subrecords -> dict with edid, full, data, pnam, modl, hnam, tnam.

    Two passes: sequential subrecord walk (with XXXX support), followed by a
    scan-fill fallback if a malformed subrecord desynced pass 1.
    """
    result = {'edid': '', 'full': '', 'data': 0, 'pnam': '', 'modl': '', 'hnam': [], 'tnam': 0}

    offset = 0
    n = len(record_data)
    pending_size = None
    desynced = False
    while offset + 6 <= n:
        sig = record_data[offset:offset + 4]
        size = struct.unpack_from('<H', record_data, offset + 4)[0]
        if sig == b'XXXX' and size == 4 and offset + 10 <= n:
            pending_size = struct.unpack_from('<I', record_data, offset + 6)[0]
            offset += 10
            continue
        if pending_size is not None:
            size = pending_size
            pending_size = None
        if offset + 6 + size > n:
            desynced = True
            break
        sub = record_data[offset + 6:offset + 6 + size]
        _apply_sub(result, sig, sub, localized=localized)
        offset += 6 + size

    if desynced:
        missing = [sig for sig in (b'EDID', b'MODL', b'PNAM', b'DATA', b'HNAM')
                   if not result.get(_SIG_FIELD[sig])]
        for sig in missing:
            field = _SIG_FIELD[sig]
            k = record_data.find(sig)
            while k >= 0:
                if k + 6 <= n:
                    size = struct.unpack_from('<H', record_data, k + 4)[0]
                    if size > 0 and k + 6 + size <= n:
                        sub = record_data[k + 6:k + 6 + size]
                        _apply_sub(result, sig, sub, localized=localized)
                        if result.get(field):
                            break
                    if sig in (b'MODL', b'EDID'):
                        end = record_data.find(b'\x00', k + 6)
                        if 0 < end - (k + 6) <= 512:
                            _apply_sub(result, sig, record_data[k + 6:end],
                                       localized=localized)
                            if result.get(field):
                                break
                k = record_data.find(sig, k + 4)

    return result


def _resolve_formid_full(file_formid, masters, plugin_name, slot_map):
    """Resolve a file-internal FormID to (runtime_formid, origin_plugin, local_id).

    Supports both regular (00-FD, 24-bit local ID) and light/ESL
    (FE 000-FE FFF, 12-bit local ID) plugins!
    """
    upper = file_formid >> 24
    raw_local = file_formid & 0x00FFFFFF

    if upper < len(masters):
        origin_plugin = masters[upper]
    else:
        origin_plugin = plugin_name

    slot = slot_map.get(origin_plugin.lower())
    if slot is None:
        return None, origin_plugin, raw_local

    kind, idx = slot
    if kind == 'esl':
        local12 = raw_local & 0x00000FFF
        runtime = (0xFE << 24) | ((idx & 0xFFF) << 12) | local12
        return runtime, origin_plugin, local12
    else:
        runtime = ((idx & 0xFF) << 24) | raw_local
        return runtime, origin_plugin, raw_local


def parse_esp_hdpt(filepath, slot_map, plugin_name=None, txst_out=None):
    """Parse an ESP/ESM/ESL file and return HDPT records with true runtime FormIDs.
    If `txst_out` (a dict) is supplied, also populates {runtime_fid_hex: tx00_diffuse}
    from any TXST (TextureSet) group in this plugin."""
    try:
        with open(filepath, 'rb') as f:
            data = f.read()
    except OSError:
        return []

    if len(data) < 24:
        return []

    if plugin_name is None:
        plugin_name = os.path.basename(filepath)

    masters, tes4_flags, offset = parse_tes4_info(data)
    if offset >= len(data):
        return []
    localized = bool(tes4_flags & TES4_LOCALIZED_FLAG)

    records = []
    n = len(data)
    while offset + 24 <= n:
        sig = data[offset:offset + 4]
        if sig != b'GRUP':
            rec_size = struct.unpack_from('<I', data, offset + 4)[0]
            offset += 24 + rec_size
            continue

        group_size = struct.unpack_from('<I', data, offset + 4)[0]
        if group_size < 24:
            break
        group_label = data[offset + 8:offset + 12]

        if group_label == b'HDPT':
            group_data = data[offset + 24:offset + group_size]
            records.extend(_parse_hdpt_group(
                group_data, masters, plugin_name, slot_map,
                filepath, localized=localized,
            ))
        elif group_label == b'TXST' and txst_out is not None:
            group_data = data[offset + 24:offset + group_size]
            _parse_txst_group(group_data, masters, plugin_name, slot_map, txst_out)

        offset += group_size

    return records


def _parse_txst_group(group_data, masters, plugin_name, slot_map, txst_out):
    """Parse TXST records -> extract TX00 (diffuse texture path)."""
    offset = 0
    n = len(group_data)
    while offset + 24 <= n:
        sig = group_data[offset:offset + 4]
        data_size = struct.unpack_from('<I', group_data, offset + 4)[0]
        if sig != b'TXST':
            step = data_size if sig == b'GRUP' else (24 + data_size)
            if step <= 0:
                break
            offset += step
            continue
        flags = struct.unpack_from('<I', group_data, offset + 8)[0]
        file_formid = struct.unpack_from('<I', group_data, offset + 12)[0]
        rec_data = group_data[offset + 24:offset + 24 + data_size]
        if flags & COMPRESSED_FLAG:
            rec_data = decompress_record(rec_data)
        diffuse = ''
        for ssig, sub in iter_subrecords(rec_data):
            if ssig == b'TX00':
                diffuse = sub.rstrip(b'\x00').decode('utf-8', errors='replace').strip()
                break
        if diffuse:
            rfid, _op, _ol = _resolve_formid_full(file_formid, masters, plugin_name, slot_map)
            if rfid is not None:
                txst_out[f'{rfid:08X}'] = diffuse
        offset += 24 + data_size


def _parse_hdpt_group(group_data, masters, plugin_name, slot_map,
                      source_path, localized=False):
    """Parse HDPT records inside a top-level HDPT group."""
    records = []
    offset = 0
    n = len(group_data)

    while offset + 24 <= n:
        sig = group_data[offset:offset + 4]
        data_size = struct.unpack_from('<I', group_data, offset + 4)[0]

        if sig != b'HDPT':
            # Nested GRUP or unexpected record
            step = data_size if sig == b'GRUP' else (24 + data_size)
            if step <= 0:
                break
            offset += step
            continue

        flags = struct.unpack_from('<I', group_data, offset + 8)[0]
        file_formid = struct.unpack_from('<I', group_data, offset + 12)[0]
        record_data = group_data[offset + 24:offset + 24 + data_size]

        if flags & COMPRESSED_FLAG:
            record_data = decompress_record(record_data)

        sub = parse_hdpt_record(record_data, localized=localized)
        runtime_fid, origin_plugin, origin_local = _resolve_formid_full(
            file_formid, masters, plugin_name, slot_map
        )

        parts = []
        for ref in sub.get('hnam', ()):
            fid, _op, _ol = _resolve_formid_full(ref, masters, plugin_name, slot_map)
            if fid is not None:
                parts.append(f'{fid:08X}')

        tnam_fid = ''
        if sub.get('tnam'):
            tfid, _top, _tol = _resolve_formid_full(sub['tnam'], masters, plugin_name, slot_map)
            if tfid is not None:
                tnam_fid = f'{tfid:08X}'

        records.append({
            'plugin': plugin_name,
            'formid': f'{runtime_fid:08X}' if runtime_fid is not None else '',
            'edid': sub['edid'],
            'full': sub['full'],
            'modl': sub['modl'],
            'data': sub['data'],
            'pnam': sub['pnam'],
            'parts': ';'.join(parts),
            'tnam_fid': tnam_fid,
            'origin_plugin': origin_plugin,
            'origin_local_id': f'{origin_local:06X}',
            'source_path': source_path,
        })

        offset += 24 + data_size

    return records


def read_raw_hdpt_records(filepath, target_origins):
    """Extract raw uncompressed HDPT payloads for specific (origin_lower, local_int)
    keys from `filepath`.

    Returns:
      { (origin_lower, local_int): {
          'flags': int,
          'payload': bytes (uncompressed subrecords),
          'masters': [str],
          'plugin_name': str,
          'origin_plugin': str,
          'origin_local_id': int,
        } }
    Used by esp_generator.py for 100% lossless full-record binary overrides!
    """
    if not target_origins or not filepath or not os.path.isfile(filepath):
        return {}
    try:
        with open(filepath, 'rb') as f:
            data = f.read()
    except OSError:
        return {}
    if len(data) < 24:
        return {}

    plugin_name = os.path.basename(filepath)
    masters, tes4_flags, offset = parse_tes4_info(data)
    is_light_self = is_light_plugin(filepath, tes4_flags)
    found = {}
    n = len(data)

    while offset + 24 <= n:
        sig = data[offset:offset + 4]
        if sig != b'GRUP':
            rec_size = struct.unpack_from('<I', data, offset + 4)[0]
            offset += 24 + rec_size
            continue

        group_size = struct.unpack_from('<I', data, offset + 4)[0]
        if group_size < 24:
            break
        if data[offset + 8:offset + 12] == b'HDPT':
            g = data[offset + 24:offset + group_size]
            goff = 0
            gn = len(g)
            while goff + 24 <= gn:
                rsig = g[goff:goff + 4]
                rsize = struct.unpack_from('<I', g, goff + 4)[0]
                if rsig != b'HDPT':
                    step = rsize if rsig == b'GRUP' else (24 + rsize)
                    if step <= 0:
                        break
                    goff += step
                    continue
                rflags = struct.unpack_from('<I', g, goff + 8)[0]
                rfid = struct.unpack_from('<I', g, goff + 12)[0]
                upper = rfid >> 24
                raw_local = rfid & 0x00FFFFFF
                origin_plugin = masters[upper] if upper < len(masters) else plugin_name

                # Match either full 24-bit local ID or 12-bit ESL local ID
                key24 = (origin_plugin.lower(), raw_local)
                key12 = (origin_plugin.lower(), raw_local & 0x00000FFF)
                matched_key = None
                if key24 in target_origins:
                    matched_key = key24
                elif key12 in target_origins:
                    matched_key = key12
                elif is_light_self and upper >= len(masters) and key12 in target_origins:
                    matched_key = key12

                if matched_key is not None:
                    payload = g[goff + 24:goff + 24 + rsize]
                    if rflags & COMPRESSED_FLAG:
                        payload = decompress_record(payload)
                    found[matched_key] = {
                        'flags': rflags & ~COMPRESSED_FLAG,
                        'payload': payload,
                        'masters': masters,
                        'plugin_name': plugin_name,
                        'origin_plugin': origin_plugin,
                        'origin_local_id': raw_local,
                    }

                goff += 24 + rsize
        offset += group_size

    return found


# =====================================================================
# Main export function
# =====================================================================

def export_hdpt(data_folder, plugins_txt_path=None, output_path='hdpt_export.tsv',
                progress_callback=None, staging_folder=None, manager=None,
                mo2_profile=None, keep_going=None):
    """Read all active plugins and export HDPT records to TSV.

    Supports both Vortex (deployed in Data) and MO2 (resolved directly from
    enabled mods in modlist.txt + overwrite/ + Skyrim Data).
    """
    def log(msg):
        if progress_callback:
            progress_callback(msg)

    # Auto-pull config if caller omitted manager/staging
    if staging_folder is None or manager is None:
        try:
            from . import config as _cfg
            cfg = _cfg.load_config()
            if staging_folder is None:
                staging_folder, auto_mgr = _cfg.active_staging(cfg)
                if manager is None:
                    manager = auto_mgr
            if mo2_profile is None:
                mo2_profile = cfg.get('mo2_profile')
        except Exception:
            pass

    if not plugins_txt_path:
        plugins_txt_path = find_plugins_txt()

    if not plugins_txt_path:
        return {
            'success': False,
            'total_records': 0,
            'total_plugins': 0,
            'output_path': output_path,
            'errors': ['Could not find plugins.txt. Set paths in Setup.'],
        }

    plugin_resolver = build_plugin_resolver(
        data_folder, staging_folder=staging_folder,
        manager=manager, mo2_profile=mo2_profile,
    )

    load_order = build_full_load_order(
        data_folder, plugins_txt_path, plugin_resolver=plugin_resolver
    )
    if not load_order:
        return {
            'success': False,
            'total_records': 0,
            'total_plugins': 0,
            'output_path': output_path,
            'errors': [f'plugins.txt is empty or unreadable: {plugins_txt_path}'],
        }

    # Allocate true regular (00..FD) and ESL (FE 000..FE FFF) slots
    slot_map = {}
    reg_idx = 0
    esl_idx = 0
    resolved_order = []
    errors = []

    for plugin_name in load_order:
        path = plugin_resolver.get(plugin_name.lower())
        if not path and data_folder:
            cand = os.path.join(data_folder, plugin_name)
            if os.path.isfile(cand):
                path = cand
        if not path:
            errors.append(f"Plugin not found: {plugin_name}")
            continue
        if peek_is_light_plugin(path):
            slot_map[plugin_name.lower()] = ('esl', esl_idx)
            esl_idx += 1
        else:
            slot_map[plugin_name.lower()] = ('reg', reg_idx)
            reg_idx += 1
        resolved_order.append((plugin_name, path))

    log(f"Load order: {len(resolved_order)} active plugins "
        f"({reg_idx} regular, {esl_idx} light/ESL)")

    all_records = []
    txst_map = {}
    parsed_count = 0

    for i, (plugin_name, plugin_path) in enumerate(resolved_order):
        if keep_going is not None and not keep_going():
            log("Export cancelled by user.")
            return {
                'success': False,
                'total_records': len(all_records),
                'total_plugins': parsed_count,
                'output_path': output_path,
                'errors': errors + ['Cancelled by user'],
            }

        if i % 15 == 0 or i == len(resolved_order) - 1:
            log(f"  [{i + 1}/{len(resolved_order)}] Reading {plugin_name}...")

        records = parse_esp_hdpt(
            plugin_path, slot_map, plugin_name=plugin_name, txst_out=txst_map
        )
        if is_hairloom_override_plugin(plugin_path):
            for r in records:
                r['is_hairloom_override'] = True
        all_records.extend(records)
        parsed_count += 1

    # Resolve HDPT.TNAM -> winning TXST diffuse texture path
    n_txst_linked = 0
    for r in all_records:
        tfid = r.get('tnam_fid', '')
        diff = txst_map.get(tfid, '') if tfid else ''
        r['txst_diffuse'] = diff
        if diff:
            n_txst_linked += 1

    log(f"Parsed {parsed_count} plugins, found {len(all_records)} HDPT records "
        f"({n_txst_linked} with TXST texture overrides)")

    # Write TSV
    try:
        with open(output_path, 'w', encoding='utf-8') as f:
            f.write(TSV_HEADER + '\n')
            for r in all_records:
                def _clean(val):
                    return str(val or '').replace('\t', ' ').replace('\r', '').replace('\n', '')
                f.write(
                    f"{_clean(r['plugin'])}\t{_clean(r['formid'])}\t"
                    f"{_clean(r['edid'])}\t{_clean(r['modl'])}\t"
                    f"{r['data']}\t{_clean(r['pnam'])}\t{_clean(r['parts'])}\t"
                    f"{_clean(r.get('full', ''))}\t"
                    f"{_clean(r.get('origin_plugin', ''))}\t"
                    f"{_clean(r.get('origin_local_id', ''))}\t"
                    f"{_clean(r.get('source_path', ''))}\t"
                    f"{_clean(r.get('txst_diffuse', ''))}\t"
                    f"{'1' if r.get('is_hairloom_override') else '0'}\n"
                )
    except OSError as e:
        return {
            'success': False,
            'total_records': 0,
            'total_plugins': parsed_count,
            'output_path': output_path,
            'errors': errors + [f'Failed to write TSV: {e}'],
        }

    n_with_parts = sum(1 for r in all_records if r.get('parts'))
    hairloom_plugins = sorted({
        r['plugin'] for r in all_records if r.get('is_hairloom_override')
    })
    if hairloom_plugins:
        n_hl = sum(1 for r in all_records if r.get('is_hairloom_override'))
        log(f"Hairloom override plugin detected in load order: "
            f"{', '.join(hairloom_plugins)} ({n_hl} records)")
    log(f"Wrote {output_path} ({n_with_parts} records with Extra Parts)")

    return {
        'success': True,
        'total_records': len(all_records),
        'total_plugins': parsed_count,
        'regular_plugins': reg_idx,
        'esl_plugins': esl_idx,
        'records_with_parts': n_with_parts,
        'hairloom_override_plugins': hairloom_plugins,
        'output_path': output_path,
        'errors': errors,
    }
