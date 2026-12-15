"""
Hairloom 2.0 Override ESP Generator (Lossless + ESL-Flagged ESPFE)
==================================================================

Generates a Skyrim Special Edition override plugin (`Hairloom_DisabledHairs.esp`)
that clears ONLY the `Playable` flag (`0x01`) on marked HDPT records so they
vanish from RaceMenu without affecting NPCs, followers, or existing saves.

Major v2.0 upgrades over v0.7.1:
  1. FULL-RECORD BINARY CLONING (NPC-safe!):
     Clones the entire winning HDPT record from the source plugin (keeping
     FULL, MODL, MODT, PNAM, HNAM Extra Parts, NAM0/NAM1 morphs, TNAM,
     RNAM, CNAM, etc.) and flips ONLY the Playable bit in DATA.
     (v0.7.1 wrote only EDID+DATA, which stripped meshes & balded NPCs!)
  2. TRUE FORMID REMAPPING across all embedded subrecords (HNAM, TNAM, RNAM,
     CNAM) and proper master table (MAST) resolution for both regular and
     ESL/ESPFE masters.
  3. ESL-FLAGGED (ESPFE) BY DEFAULT:
     Sets the TES4 Light flag (0x00000200). Since Hairloom adds 0 new
     records (pure overrides), the generated plugin uses ZERO ESP slots!
  4. ONE-CLICK DEPLOYMENT:
     Optionally installs straight into MO2's `mods/Hairloom Override/`
     (with meta.ini) or Skyrim's `Data/` folder.
"""

import os
import re
import shutil
import struct
from datetime import datetime

from . import esp_reader

SSE_FORM_VERSION = 44
HEDR_VERSION = 1.7
NEXT_OBJECT_ID = 0x800

TES4_FLAG_LIGHT = 0x00000200

FLAG_PLAYABLE = 0x01
FLAG_MALE = 0x02
FLAG_FEMALE = 0x04
FLAG_EXTRA_PART = 0x08

# Subrecords inside HDPT whose payloads are 4-byte FormIDs (or arrays of them)
_HDPT_FORMID_SUBRECORDS = {b'HNAM', b'TNAM', b'RNAM', b'CNAM'}

LOAD_ORDER_TAG = re.compile(r'^\[(?:[0-9A-Fa-f]{2}|FE\s+[0-9A-Fa-f]{3})\]\s*')


# =====================================================================
# Binary packing helpers
# =====================================================================

def pack_record_header(signature, data_size, flags, form_id):
    """24-byte SSE record header."""
    sig = signature.encode('ascii') if isinstance(signature, str) else signature
    return struct.pack(
        '<4sIIIIHH',
        sig,
        data_size,
        flags,
        form_id,
        0,
        SSE_FORM_VERSION,
        0,
    )


def pack_subrecord(signature, data):
    """4-byte sig + 2-byte size + data (with XXXX support if > 65535 bytes)."""
    sig = signature.encode('ascii') if isinstance(signature, str) else signature
    if len(data) > 0xFFFF:
        xxxx = struct.pack('<4sHI', b'XXXX', 4, len(data))
        return xxxx + struct.pack('<4sH', sig, 0) + data
    return struct.pack('<4sH', sig, len(data)) + data


def pack_zstring(s):
    return s.encode('utf-8') + b'\x00'


def clean_plugin_name(name):
    """Strip load-order slot tags like [AB] or [FE 052] while preserving
    real filename brackets like [Dint999]."""
    name = (name or '').strip()
    while True:
        match = LOAD_ORDER_TAG.match(name)
        if not match:
            break
        name = name[match.end():]
    return name


# =====================================================================
# HDPT export TSV loader
# =====================================================================

def load_hdpt_export_rich(tsv_path):
    """Load hdpt_export.tsv and return winning metadata keyed by multiple
    lookups so both v2.0 and legacy marked_hairs.json work seamlessly.

    Returns dict:
      by_origin: {(origin_lower, local_int): row_dict}
      by_plugin_formid: {(plugin_lower, formid_int): row_dict}
      by_formid: {formid_int: row_dict}
    """
    by_origin = {}
    by_plugin_formid = {}
    by_formid = {}

    if not tsv_path or not os.path.isfile(tsv_path):
        return {'by_origin': by_origin, 'by_plugin_formid': by_plugin_formid,
                'by_formid': by_formid}

    with open(tsv_path, 'r', encoding='utf-8-sig', errors='replace') as f:
        header = [h.strip().lower() for h in f.readline().rstrip('\r\n').split('\t')]
        for line in f:
            parts = line.rstrip('\r\n').split('\t')
            if len(parts) < 5:
                continue
            row = dict(zip(header, parts))
            plugin = clean_plugin_name(row.get('plugin', ''))
            origin_plugin = clean_plugin_name(row.get('origin_plugin', '')) or plugin
            try:
                formid = int(row.get('formid', '').strip(), 16)
            except ValueError:
                continue
            try:
                data_val = int(row.get('data', '0').strip(), 0)
            except ValueError:
                data_val = 0

            local_hex = (row.get('origin_local_id') or '').strip()
            if local_hex:
                try:
                    origin_local = int(local_hex, 16)
                except ValueError:
                    origin_local = (formid & 0xFFF) if (formid >> 24) == 0xFE else (formid & 0xFFFFFF)
            else:
                origin_local = (formid & 0xFFF) if (formid >> 24) == 0xFE else (formid & 0xFFFFFF)

            entry = {
                'plugin': plugin,
                'formid': formid,
                'edid': row.get('edid', ''),
                'data': data_val,
                'origin_plugin': origin_plugin,
                'origin_local': origin_local,
                'source_path': row.get('source_path', '').strip(),
                # True when THIS row's winning record lives inside a Hairloom
                # Override ESP (Playable already cleared by a previous run).
                'is_hairloom_override': str(
                    row.get('is_hairloom_override', '')).strip() in ('1', 'true', 'yes'),
            }
            # Later line in load order wins — EXCEPT for rows coming from a
            # Hairloom Override ESP: those are clone records of originals that
            # still exist earlier in the TSV, and cloning a clone would bake
            # in the previous session's cleared flags. Keep the original row
            # so the source of truth stays the hair's own plugin.
            if entry['is_hairloom_override'] and (origin_plugin.lower(), origin_local) in by_origin:
                continue
            by_origin[(origin_plugin.lower(), origin_local)] = entry
            by_plugin_formid[(plugin.lower(), formid)] = entry
            by_formid[formid] = entry

    return {
        'by_origin': by_origin,
        'by_plugin_formid': by_plugin_formid,
        'by_formid': by_formid,
    }


def load_hdpt_export(tsv_path):
    """Backward-compatible helper returning {(plugin_lower, formid_int): data_int}."""
    rich = load_hdpt_export_rich(tsv_path)
    return {k: v['data'] for k, v in rich['by_plugin_formid'].items()}


# =====================================================================
# Master table & FormID remapper
# =====================================================================

class _MasterTable:
    """Ordered TES4 MAST list with case-insensitive deduplication."""

    def __init__(self):
        self.masters = []
        self._index = {}
        self.ensure('Skyrim.esm')

    def ensure(self, plugin_name):
        clean = clean_plugin_name(plugin_name)
        if not clean:
            return 0
        low = clean.lower()
        if low not in self._index:
            self._index[low] = len(self.masters)
            self.masters.append(clean)
        return self._index[low]

    def remap_formid(self, raw_fid, src_masters, src_plugin_name):
        """Remap a 32-bit file FormID from `src_plugin_name` into this
        Override ESP's master table."""
        if raw_fid == 0:
            return 0
        upper = raw_fid >> 24
        local = raw_fid & 0x00FFFFFF
        ref_plugin = src_masters[upper] if upper < len(src_masters) else src_plugin_name
        new_idx = self.ensure(ref_plugin)
        return (new_idx << 24) | local


def _clone_and_unflag_payload(raw_record, master_table):
    """Rewrite a full uncompressed HDPT payload:
      - Keeps EVERY subrecord (FULL, MODL, MODT, PNAM, HNAM, NAM0/1, TNAM, RNAM, ...)
      - Remaps all embedded FormIDs (HNAM, TNAM, RNAM, CNAM) to `master_table`
      - Clears ONLY bit 0x01 (Playable) in DATA
    """
    src_masters = raw_record['masters']
    src_plugin = raw_record['plugin_name']
    out_subs = []
    saw_data = False

    for sig, sub in esp_reader.iter_subrecords(raw_record['payload']):
        if sig == b'DATA' and len(sub) >= 1:
            saw_data = True
            new_byte = sub[0] & ~FLAG_PLAYABLE
            sub = bytes([new_byte]) + sub[1:]
        elif sig in _HDPT_FORMID_SUBRECORDS and len(sub) >= 4 and len(sub) % 4 == 0:
            remapped = bytearray()
            for off in range(0, len(sub), 4):
                fid = struct.unpack_from('<I', sub, off)[0]
                new_fid = master_table.remap_formid(fid, src_masters, src_plugin)
                remapped += struct.pack('<I', new_fid)
            sub = bytes(remapped)
        out_subs.append(pack_subrecord(sig, sub))

    if not saw_data:
        out_subs.append(pack_subrecord(b'DATA', struct.pack('B', 0)))

    return b''.join(out_subs)


# =====================================================================
# Main ESP generator
# =====================================================================

def generate_override_esp(marked_hairs, tsv_path, output_path,
                          progress_callback=None, esl_flag=False,
                          data_folder=None, staging_folder=None,
                          manager=None, mo2_profile=None):
    """Generate a lossless, ESL-flagged Override ESP for marked hairs.

    Args:
        marked_hairs: list of hair dicts ({name, plugin, formid, origin_plugin?,
                      origin_local_id?, gender?})
        tsv_path: path to hdpt_export.tsv
        output_path: destination .esp file path
        progress_callback: optional callable(str)
        esl_flag: True (default) flags TES4 as ESL/ESPFE (0 load-order slots)
    """
    def log(msg):
        if progress_callback:
            progress_callback(msg)

    log("Loading HDPT export metadata...")
    rich = load_hdpt_export_rich(tsv_path)

    # Resolve plugin files on disk so we can extract full binary HDPT records
    plugin_resolver = {}
    if data_folder or staging_folder:
        plugin_resolver = esp_reader.build_plugin_resolver(
            data_folder, staging_folder=staging_folder,
            manager=manager, mo2_profile=mo2_profile,
        )

    # Step 1: Resolve each marked hair to its winning record metadata
    resolved_targets = []
    errors = []
    skipped = 0

    for hair in marked_hairs:
        name = hair.get('name', '')
        plugin = clean_plugin_name(hair.get('plugin', ''))
        formid_str = (hair.get('formid') or '').strip()
        origin_plugin = clean_plugin_name(hair.get('origin_plugin', ''))
        origin_local_str = (hair.get('origin_local_id') or '').strip()

        row = None
        if origin_plugin and origin_local_str:
            try:
                ol_int = int(origin_local_str, 16)
                row = rich['by_origin'].get((origin_plugin.lower(), ol_int))
            except ValueError:
                pass

        formid_int = None
        if formid_str:
            try:
                formid_int = int(formid_str, 16)
            except ValueError:
                errors.append(f"Bad formid '{formid_str}' for '{name}'")
                skipped += 1
                continue

        if row is None and formid_int is not None:
            row = rich['by_plugin_formid'].get((plugin.lower(), formid_int)) \
                or rich['by_formid'].get(formid_int)

        if row is not None:
            win_origin = row['origin_plugin']
            win_local = row['origin_local']
            win_plugin = row['plugin']
            src_path = row.get('source_path') or plugin_resolver.get(win_plugin.lower(), '')
            orig_data = row['data']
            edid = row.get('edid') or name
        elif origin_plugin and origin_local_str:
            try:
                win_local = int(origin_local_str, 16)
            except ValueError:
                skipped += 1
                continue
            win_origin = origin_plugin
            win_plugin = plugin or origin_plugin
            src_path = plugin_resolver.get(win_plugin.lower(), '')
            orig_data = _fallback_data_from_gender(hair.get('gender'))
            edid = name
        elif formid_int is not None and plugin:
            win_origin = plugin
            win_local = (formid_int & 0xFFF) if (formid_int >> 24) == 0xFE else (formid_int & 0xFFFFFF)
            win_plugin = plugin
            src_path = plugin_resolver.get(win_plugin.lower(), '')
            orig_data = _fallback_data_from_gender(hair.get('gender'))
            edid = name
        else:
            skipped += 1
            continue

        resolved_targets.append({
            'edid': edid,
            'origin_plugin': win_origin,
            'origin_local': win_local,
            'winning_plugin': win_plugin,
            'source_path': src_path,
            'orig_data': orig_data,
        })

    if not resolved_targets:
        return {
            'success': False,
            'output_path': None,
            'record_count': 0,
            'master_count': 0,
            'masters': [],
            'errors': errors + ['No valid hair records to override.'],
            'skipped': skipped,
            'esl_flagged': esl_flag,
            'full_clones': 0,
            'fallback_clones': 0,
        }

    # Deduplicate targets by (origin_plugin_lower, origin_local)
    dedup_targets = {}
    for t in resolved_targets:
        key = (t['origin_plugin'].lower(), t['origin_local'])
        dedup_targets[key] = t
    targets = list(dedup_targets.values())

    # Step 2: Batch-read raw winning HDPT payloads grouped by source plugin path
    by_source = {}
    for t in targets:
        sp = t['source_path']
        if sp and os.path.isfile(sp):
            by_source.setdefault(sp, set()).add((t['origin_plugin'].lower(), t['origin_local']))

    raw_records = {}
    for sp, keys in by_source.items():
        raw_records.update(esp_reader.read_raw_hdpt_records(sp, keys))

    # Step 3: Build full-record binary overrides with master remapping
    master_table = _MasterTable()
    records_bytes = []
    full_clones = 0
    fallback_clones = 0

    for t in targets:
        key = (t['origin_plugin'].lower(), t['origin_local'])
        raw = raw_records.get(key)
        origin_idx = master_table.ensure(t['origin_plugin'])

        if raw is not None:
            file_formid = (origin_idx << 24) | (raw['origin_local_id'] & 0x00FFFFFF)
            subs = _clone_and_unflag_payload(raw, master_table)
            rec_flags = raw['flags']
            full_clones += 1
        else:
            file_formid = (origin_idx << 24) | (t['origin_local'] & 0x00FFFFFF)
            override_data = t['orig_data'] & ~FLAG_PLAYABLE
            subs = pack_subrecord(b'EDID', pack_zstring(t['edid']))
            subs += pack_subrecord(b'DATA', struct.pack('B', override_data))
            rec_flags = 0
            fallback_clones += 1

        records_bytes.append(
            pack_record_header(b'HDPT', len(subs), rec_flags, file_formid) + subs
        )

    if fallback_clones:
        errors.append(
            f"{fallback_clones} hair(s) could not read their source plugin file "
            f"and used minimal overrides (re-run Sync to enable full cloning)."
        )

    if len(master_table.masters) > 254:
        errors.append(
            f"Warning: {len(master_table.masters)} masters exceeds Skyrim's "
            f"254-master limit for a single ESP."
        )

    log(f"Built {len(records_bytes)} override record(s): "
        f"{full_clones} full NPC-safe clones, {fallback_clones} fallback | "
        f"{len(master_table.masters)} master(s)")

    # Step 4: Pack TES4 header (with ESL flag 0x200 so it takes 0 ESP slots!)
    tes4_flags = TES4_FLAG_LIGHT if esl_flag else 0
    # HEDR numRecords includes top-level GRUP + child records
    hedr_num_records = 1 + len(records_bytes)

    tes4_subs = b''
    tes4_subs += pack_subrecord(
        b'HEDR', struct.pack('<fII', HEDR_VERSION, hedr_num_records, NEXT_OBJECT_ID)
    )
    tes4_subs += pack_subrecord(b'CNAM', pack_zstring('Hairloom 2.1'))
    flag_note = 'ESL-flagged (0 slots)' if esl_flag else 'standard ESP'
    desc = (
        f"Hairloom 2.1 Override ({flag_note}) - hides {len(records_bytes)} "
        f"hair(s) from RaceMenu (Playable flag cleared on full-cloned records). "
        f"Disable to restore. Generated {datetime.now().strftime('%Y-%m-%d %H:%M')}."
    )
    tes4_subs += pack_subrecord(b'SNAM', pack_zstring(desc))

    for master_name in master_table.masters:
        tes4_subs += pack_subrecord(b'MAST', pack_zstring(master_name))
        tes4_subs += pack_subrecord(b'DATA', struct.pack('<Q', 0))

    tes4 = pack_record_header(b'TES4', len(tes4_subs), tes4_flags, 0) + tes4_subs

    group_data = b''.join(records_bytes)
    group_size = 24 + len(group_data)
    grup = struct.pack('<4sI4sIII', b'GRUP', group_size, b'HDPT', 0, 0, 0)

    esp_content = tes4 + grup + group_data

    try:
        out_dir = os.path.dirname(os.path.abspath(output_path))
        if out_dir:
            os.makedirs(out_dir, exist_ok=True)
        with open(output_path, 'wb') as f:
            f.write(esp_content)
    except OSError as e:
        return {
            'success': False,
            'output_path': None,
            'record_count': 0,
            'master_count': len(master_table.masters),
            'masters': master_table.masters,
            'errors': errors + [f'Write failed: {e}'],
            'skipped': skipped,
            'esl_flagged': esl_flag,
            'full_clones': full_clones,
            'fallback_clones': fallback_clones,
        }

    log(f"Wrote {output_path} ({len(esp_content):,} bytes, "
        f"{'ESL/ESPFE' if esl_flag else 'ESP'})")

    return {
        'success': True,
        'output_path': output_path,
        'record_count': len(records_bytes),
        'master_count': len(master_table.masters),
        'masters': master_table.masters,
        'errors': errors,
        'skipped': skipped,
        'esl_flagged': esl_flag,
        'full_clones': full_clones,
        'fallback_clones': fallback_clones,
    }


def _fallback_data_from_gender(gender):
    if gender == 'Male':
        return FLAG_PLAYABLE | FLAG_MALE
    if gender == 'Female':
        return FLAG_PLAYABLE | FLAG_FEMALE
    if gender == 'Unisex':
        return FLAG_PLAYABLE | FLAG_MALE | FLAG_FEMALE
    return FLAG_PLAYABLE


# =====================================================================
# One-click deployment helper (MO2 mod folder or Skyrim Data)
# =====================================================================

def deploy_override_esp(esp_path, cfg):
    """Deploy the generated Override ESP directly to the active mod manager.

    - MO2: installs into `<MO2>/mods/Hairloom Override/<esp>` + `meta.ini`
    - Vortex / fallback: copies into `<Skyrim Data>/<esp>`

    Returns (ok: bool, deployed_path_or_none: str | None, note: str).
    """
    if not esp_path or not os.path.isfile(esp_path):
        return False, None, 'Override ESP does not exist.'

    filename = os.path.basename(esp_path)
    manager = cfg.get('manager')
    paths = cfg.get('paths', {}) or {}

    if manager == 'mo2':
        mo2_mods = paths.get('mo2_staging')
        if mo2_mods and os.path.isdir(mo2_mods):
            mod_dir = os.path.join(mo2_mods, 'Hairloom Override')
            os.makedirs(mod_dir, exist_ok=True)
            dest = os.path.join(mod_dir, filename)
            shutil.copy2(esp_path, dest)
            meta_ini = os.path.join(mod_dir, 'meta.ini')
            if not os.path.isfile(meta_ini):
                with open(meta_ini, 'w', encoding='utf-8') as f:
                    f.write(
                        "[General]\n"
                        "modid=0\n"
                        "version=2.1.0\n"
                        "newestVersion=2.1.0\n"
                        "notes=Generated automatically by Hairloom 2.1 (ESL-flagged)\n"
                    )
            return True, dest, (
                "Deployed to MO2 mod 'Hairloom Override'. "
                "Refresh MO2 (F5) and enable the mod & plugin at the bottom of your load order."
            )

    skyrim_data = paths.get('skyrim_data')
    if skyrim_data and os.path.isdir(skyrim_data):
        dest = os.path.join(skyrim_data, filename)
        shutil.copy2(esp_path, dest)
        return True, dest, (
            "Deployed directly to Skyrim Data folder. "
            "Enable Hairloom_DisabledHairs.esp in Vortex / your load order."
        )

    return False, None, (
        "Auto-deploy skipped (set MO2 mods folder or Skyrim Data in Setup). "
        f"Manual copy from: {esp_path}"
    )
