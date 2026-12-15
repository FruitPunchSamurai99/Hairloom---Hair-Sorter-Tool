"""
Hairloom 2.1 Scanner (Universal LO Compatibility + Skyrim Data Fallback)
========================================================================

Scans your mod manager's staging folder AND Skyrim's Data folder using
hdpt_export.tsv and produces hairs.json + hairs.js.

Key v2.1 upgrades:
  - Universal asset coverage: resolves loose .nif files from staging
    (respecting MO2 modlist.txt priority if MO2) AND loose files inside
    Skyrim/Data/Meshes (catches manual installs, BodySlide, Wabbajack, etc.),
    plus preserves virtual paths for Skyrim/Data/*.bsa + mod BSAs
  - Recursive HNAM Extra Parts resolution (handles nested multi-part packs)
  - Preserves HDPT TXST (TNAM) diffuse texture overrides for recolored hairs
  - Permanent stable keys (`origin_plugin::origin_local_id`) so saved marks,
    favorites, profiles, and cached thumbnails never shift across LO changes
"""

import os
import sys
import json
import re
import hashlib
from collections import deque
from datetime import datetime


DEFAULT_STAGING_FOLDER = r"D:\Vortex Mods\skyrimse"
PLUGIN_EXTENSIONS = ('.esp', '.esm', '.esl')
MESH_EXTENSION = '.nif'
MAX_PARTS = 40
HAIR_PATH_PATTERN = re.compile(r'(?:^|/)hair(?:/|$)', re.IGNORECASE)
LOAD_ORDER_TAG = re.compile(r'^\s*\[[0-9A-Fa-f]{2}(?: [0-9A-Fa-f]{3})?\]\s*')


def clean_plugin_name(name):
    return LOAD_ORDER_TAG.sub('', name or '').strip()


def make_stable_key(origin_plugin, origin_local_id, plugin, edid, formid):
    op = clean_plugin_name(origin_plugin or plugin).lower()
    ol = (origin_local_id or '').strip().lower()
    if op and ol:
        return f"{op}::{ol}"
    if op and edid:
        return f"{op}::edid:{edid.strip().lower()}"
    return f"fid:{(formid or edid or 'unknown').strip().lower()}"


def thumb_stem_for_key(stable_key):
    return hashlib.sha1(stable_key.encode('utf-8')).hexdigest()[:16]


def is_playable(data_str):
    if not data_str:
        return False
    s = str(data_str).strip().lower()
    if s in ('1', 'true', 'yes', 'playable'):
        return True
    try:
        v = int(s, 0) if s.startswith('0x') else int(s)
        return (v & 1) == 1
    except (ValueError, TypeError):
        return False


def is_hairloom_flag(val):
    """Strictly parse the is_hairloom_override TSV marker.

    The TSV stores the column as TEXT ('0' / '1') — and a non-empty string
    like '0' is truthy in Python, so `if r.get('is_hairloom_override')`
    would pass for EVERY record and pull all non-playable hair-type HDPTs
    (NPC-only replacer hairs, Extra Part records) into the gallery. Only an
    explicit truthy value counts.
    """
    if isinstance(val, bool):
        return val
    s = str(val or '').strip().lower()
    if s in ('1', 'true', 'yes'):
        return True
    try:
        return int(s, 0) == 1 if s.startswith('0x') else False
    except (ValueError, TypeError):
        return False


def gender_from_data(data_str):
    try:
        v = int(str(data_str).strip(), 0)
    except (ValueError, TypeError):
        return None
    male, female = bool(v & 2), bool(v & 4)
    if male and female:
        return 'Unisex'
    if male:
        return 'Male'
    if female:
        return 'Female'
    return None


def is_hair_type(pnam_str):
    if not pnam_str:
        return False
    s = str(pnam_str).strip().lower()
    if s == 'hair':
        return True
    try:
        return int(s) == 3
    except (ValueError, TypeError):
        return False


def build_nif_index(staging_folder, data_folder=None, manager=None,
                    mo2_profile=None, log=print):
    """Index loose .nif files across staging (MO2 priority-ordered if MO2)
    plus Skyrim/Data/Meshes as a universal fallback."""
    index, by_base, plugin_mods, bsa_mods = {}, {}, {}, {}

    walk_list = []

    if staging_folder and os.path.isdir(staging_folder):
        enabled_mods = None
        if manager == 'mo2':
            try:
                from hair_sorter import dependencies
                ov = dependencies.mo2_overwrite_dir(staging_folder)
                if ov:
                    walk_list.append(('Overwrite', ov))
                enabled_mods = dependencies.read_mo2_modlist(
                    staging_folder, preferred_profile=mo2_profile
                )
                if enabled_mods is not None:
                    log(f"MO2 modlist.txt loaded: {len(enabled_mods)} enabled mod(s)")
                    for m in enabled_mods:
                        walk_list.append((m, os.path.join(staging_folder, m)))
            except Exception:
                enabled_mods = None

        if enabled_mods is None:
            mod_folders = [
                d for d in sorted(os.listdir(staging_folder))
                if os.path.isdir(os.path.join(staging_folder, d))
            ]
            for m in mod_folders:
                walk_list.append((m, os.path.join(staging_folder, m)))

    for mod_name, mod_path in walk_list:
        for root, _dirs, files in os.walk(mod_path):
            for f in files:
                fl = f.lower()
                if fl.endswith(MESH_EXTENSION):
                    full = os.path.join(root, f)
                    rel = os.path.relpath(full, mod_path)
                    rel_norm = rel.replace('\\', '/').lower()
                    index.setdefault(rel_norm, []).append((mod_name, full))
                    by_base.setdefault(fl, []).append((mod_name, full))
                elif fl.endswith(PLUGIN_EXTENSIONS):
                    plugin_mods.setdefault(fl, mod_name)
                elif fl.endswith('.bsa'):
                    bsa_mods.setdefault(mod_name, []).append(f)

    # Fallback: loose meshes directly inside Skyrim/Data/Meshes
    if data_folder and os.path.isdir(data_folder):
        data_meshes = os.path.join(data_folder, 'Meshes')
        if not os.path.isdir(data_meshes):
            data_meshes = os.path.join(data_folder, 'meshes')
        if os.path.isdir(data_meshes):
            for root, _dirs, files in os.walk(data_meshes):
                for f in files:
                    fl = f.lower()
                    if not fl.endswith(MESH_EXTENSION):
                        continue
                    full = os.path.join(root, f)
                    rel = os.path.relpath(full, data_folder)
                    rel_norm = rel.replace('\\', '/').lower()
                    index.setdefault(rel_norm, []).append(('Skyrim Data', full))
                    by_base.setdefault(fl, []).append(('Skyrim Data', full))

    return index, by_base, plugin_mods, bsa_mods


# =====================================================================
# MODE 1: HDPT export-based scanning (accurate)
# =====================================================================

def write_unmatched_report(detail, out_dir, log=print):
    by_reason = {}
    for reason, plugin, edid, mesh in detail:
        by_reason.setdefault(reason.split(' (')[0], []).append((plugin, edid, mesh))
    lines = []
    log("\n" + "=" * 60)
    log(f"{len(detail)} hair(s) have no mesh path (no thumbnail possible). Why:")
    log("=" * 60)
    for reason, items in sorted(by_reason.items(), key=lambda x: -len(x[1])):
        log(f"  {len(items):5d}  {reason}")
        lines.append(f"## {reason}  ({len(items)})")
        per_plugin = {}
        for plugin, edid, mesh in items:
            per_plugin.setdefault(plugin, []).append((edid, mesh))
        for plugin, hs in sorted(per_plugin.items(), key=lambda x: -len(x[1])):
            lines.append(f"  {len(hs):5d}  {plugin}   e.g. {hs[0][1] or '(no model path)'}")
        lines.append("")
    path = os.path.join(out_dir, 'unmatched_report.txt')
    try:
        with open(path, 'w', encoding='utf-8') as f:
            f.write("\n".join(lines))
        log(f"\nPer-plugin details: {path}")
    except OSError:
        pass


def scan_from_hdpt(hdpt_path, staging_folder, out_dir, data_folder=None,
                   manager=None, mo2_profile=None, log=print, existing_meta=None):
    log("Mode: HDPT EXPORT (accurate)")
    log(f"Reading: {hdpt_path}")
    log(f"Staging: {staging_folder or '(none — using Skyrim Data)'}\n")

    records = []
    with open(hdpt_path, 'r', encoding='utf-8-sig', errors='replace') as f:
        header_line = f.readline().strip()
        header = [h.lower() for h in header_line.split('\t')]
        if 'edid' not in header:
            raise ValueError(f"hdpt_export.tsv header invalid: {header_line!r}")
        for line in f:
            parts = line.rstrip('\n\r').split('\t')
            if len(parts) >= 6:
                rec = dict(zip(header, parts))
                records.append(rec)

    total_hdpt = len(records)
    log(f"Parsed {total_hdpt} HDPT records from "
        f"{len(set(r.get('plugin', '') for r in records))} plugins")

    # Merge winning overrides across ALL records first
    all_merged = {}
    for r in records:
        op = clean_plugin_name(r.get('origin_plugin') or r.get('plugin', '')).lower()
        ol = (r.get('origin_local_id') or '').strip().lower()
        fid = (r.get('formid') or '').strip().lower()
        key = (op, ol) if (op and ol) else (fid or (r.get('plugin', ''), r.get('edid', '')))
        prev = all_merged.get(key)
        if prev is None:
            all_merged[key] = dict(r)
        else:
            merged = dict(prev)
            for k, v in r.items():
                if k in ('plugin', 'data', 'source_path', 'formid'):
                    if v not in (None, ''):
                        merged[k] = v
                elif v not in (None, '', [], '0') or k not in merged:
                    merged[k] = v
            all_merged[key] = merged

    deduped = []
    hairloom_hidden_keys = set()
    for r in all_merged.values():
        if not is_hair_type(r.get('pnam', '')):
            continue
        if is_playable(r.get('data', '')):
            deduped.append(r)
            continue
        # Hair records whose Playable flag was cleared by a Hairloom Override
        # ESP (record sourced from that ESP): keep them in the gallery so the
        # previous session's hides are remembered and the user can restore
        # them. The ESP wins in load order, so `r` is the winning record —
        # only the origin plugin + local id (the stable key) is used below.
        if is_hairloom_flag(r.get('is_hairloom_override')):
            deduped.append(r)
            hairloom_hidden_keys.add(
                make_stable_key(
                    r.get('origin_plugin'), r.get('origin_local_id'),
                    r.get('plugin'), r.get('edid'), r.get('formid')))
    n_remembered = len(hairloom_hidden_keys)
    log(f"Playable hair records (winning overrides): {len(deduped)}")
    if n_remembered:
        log(f"Remembered {n_remembered} hair(s) hidden by a Hairloom Override ESP "
            f"from a previous session — they are kept in the gallery as hidden.")

    log("\nIndexing loose .nif files...")
    nif_index, by_base, plugin_mods, bsa_mods = build_nif_index(
        staging_folder, data_folder=data_folder,
        manager=manager, mo2_profile=mo2_profile, log=log,
    )
    log(f"Indexed {len(nif_index)} unique loose mesh paths")

    # Lookup tables across ALL records (merged winning versions first)
    all_by_formid = {}
    by_objid6 = {}
    by_objid3 = {}
    for r in all_merged.values():
        fid = (r.get('formid') or '').strip().lower()
        if fid:
            all_by_formid[fid] = r
            if len(fid) >= 6:
                by_objid6.setdefault(fid[-6:], []).append(r)
                by_objid3.setdefault(fid[-3:], []).append(r)

    part_hit_count = 0
    part_miss_count = 0

    def lookup_part(pid, hair_plugin_lower):
        pr = all_by_formid.get(pid)
        if pr is not None:
            return pr
        for tail, idx in ((pid[-6:], by_objid6), (pid[-3:], by_objid3)):
            cands = idx.get(tail, [])
            same = [c for c in cands
                    if clean_plugin_name(c.get('plugin', '')).lower() == hair_plugin_lower]
            if len(same) == 1:
                return same[0]
            if len(same) > 1:
                continue
            if len(cands) == 1:
                return cands[0]
        return None

    def locate(mesh_raw, plugin_mod):
        p = (mesh_raw or '').replace('\\', '/').lstrip('/').lower()
        if not p:
            return None
        if not p.startswith('meshes/'):
            p = 'meshes/' + p
        if p in nif_index:
            hits = nif_index[p]
            # In MO2 mode, hits[0] is already the modlist.txt priority winner;
            # in Vortex mode (alphabetical staging), prefer the plugin's own mod.
            if plugin_mod and manager != 'mo2':
                for h in hits:
                    if h[0] == plugin_mod:
                        return h
            return hits[0]
        for c in by_base.get(os.path.basename(p), []):
            if c[0] == plugin_mod:
                return c
        return None

    def is_collision_helper(mesh_raw):
        p = (mesh_raw or '').replace('\\', '/').strip().lstrip('/')
        if not p:
            return False
        parts = [c for c in p.split('/') if c]
        if parts and parts[0].lower() == 'virtualhaircollision':
            return True
        base = os.path.splitext(os.path.basename(p).lower())[0]
        return base in ('bodycollision', 'collision head', 'collision body')

    def norm_mesh(mesh_raw):
        p = (mesh_raw or '').replace('\\', '/').lstrip('/').strip()
        if p and not p.lower().startswith('meshes/'):
            p = 'Meshes/' + p
        return p

    thumb_dir = os.path.join(out_dir, 'thumbnails')
    existing_meta = existing_meta or {}
    anchor_root = staging_folder or data_folder or out_dir

    hairs = []
    unmatched = []
    unmatched_detail = []
    hair_id = 1
    via_parts = 0
    bsa_only = 0

    for r in deduped:
        mesh_path = norm_mesh(r.get('modl', ''))
        edid = r.get('edid') or f'hair_{hair_id}'
        full_name = (r.get('full') or '').strip()
        plugin = clean_plugin_name(r.get('plugin', ''))
        origin_plugin = clean_plugin_name(r.get('origin_plugin') or plugin)
        origin_local_id = (r.get('origin_local_id') or '').strip().upper()
        formid = (r.get('formid') or '').strip().upper()
        txst_diffuse = (r.get('txst_diffuse') or '').strip()
        if not origin_local_id and formid:
            try:
                fv = int(formid, 16)
                origin_local_id = f"{(fv & 0xFFF if (fv >> 24) == 0xFE else fv & 0xFFFFFF):06X}"
            except ValueError:
                pass
        plugin_mod = plugin_mods.get(plugin.lower())

        found = []
        virtual = []
        seen_norms = set()
        found_paths = set()

        def add_candidate(mesh_raw, cand_mod):
            norm = norm_mesh(mesh_raw)
            if not norm or norm.lower() in seen_norms:
                return
            seen_norms.add(norm.lower())
            loc = locate(mesh_raw, cand_mod)
            if loc:
                if loc[1] not in found_paths:
                    found_paths.add(loc[1])
                    found.append(loc)
            else:
                anchor = cand_mod or plugin_mod or plugin or '_game'
                virtual.append(os.path.join(anchor_root, anchor, norm))

        add_candidate(r.get('modl', ''), plugin_mod)

        # Recursive BFS walk over HNAM Extra Parts (with cycle guard)
        seed_parts = [x.strip().lower() for x in r.get('parts', '').split(';') if x.strip()]
        queue = deque(seed_parts)
        visited_parts = set()
        if formid:
            visited_parts.add(formid.lower())

        while queue and len(seen_norms) < MAX_PARTS:
            pid = queue.popleft()
            if pid in visited_parts:
                continue
            visited_parts.add(pid)
            pr = lookup_part(pid, plugin.lower())
            if not pr:
                part_miss_count += 1
                continue
            part_hit_count += 1
            pm = pr.get('modl', '')
            if pm and not is_collision_helper(pm):
                pr_mod = plugin_mods.get(clean_plugin_name(pr.get('plugin', '')).lower())
                add_candidate(pm, pr_mod)
            if not txst_diffuse and pr.get('txst_diffuse'):
                txst_diffuse = pr['txst_diffuse'].strip()
            for sub_pid in (pr.get('parts') or '').split(';'):
                sub_pid = sub_pid.strip().lower()
                if sub_pid and sub_pid not in visited_parts:
                    queue.append(sub_pid)

        found = found[:MAX_PARTS]
        if len(virtual) > MAX_PARTS - len(found):
            virtual = virtual[:max(0, MAX_PARTS - len(found))]
        if (found or virtual) and seed_parts:
            via_parts += 1

        full_paths = ([f[1] for f in found] + virtual)[:MAX_PARTS]
        if found:
            mod_name = plugin_mod or found[0][0]
        elif virtual:
            mod_name = plugin_mod or plugin
            bsa_only += 1
        else:
            mod_name = plugin_mod or plugin
            mesh_norm = mesh_path.lower()
            if not mesh_norm and seed_parts:
                reason = 'no model path and none of its Extra Parts resolved'
            elif not mesh_norm:
                reason = 'record has no model path and no Extra Parts'
            elif plugin_mod is None:
                reason = 'plugin not in staging (base game / CC / manual install)'
            elif bsa_mods.get(plugin_mod):
                reason = 'mesh not loose; mod ships a BSA (' + bsa_mods[plugin_mod][0] + ')'
            else:
                reason = 'mesh not found in staging or Skyrim Data'
            unmatched.append(edid)
            unmatched_detail.append((reason, plugin, edid, mesh_path))

        stable_key = make_stable_key(origin_plugin, origin_local_id, plugin, edid, formid)
        stem = thumb_stem_for_key(stable_key)
        thumb_rel = f"thumbnails/{stem}.png" if os.path.isfile(os.path.join(thumb_dir, f"{stem}.png")) else None
        back_rel = f"thumbnails/{stem}_back.png" if os.path.isfile(os.path.join(thumb_dir, f"{stem}_back.png")) else None
        prev_m = existing_meta.get(stable_key, {})
        mesh_sig = '|'.join(sorted(seen_norms)) if seen_norms else ''

        hairs.append({
            'id': hair_id,
            'key': stable_key,
            'thumb_stem': stem,
            'name': edid,
            'display_name': full_name or edid,
            'mesh_path': mesh_path,
            'full_path': full_paths[0] if full_paths else None,
            'full_paths': full_paths,
            'diffuse_override': txst_diffuse or None,
            'mod': mod_name,
            'esps': [plugin] if plugin else [],
            'origin_plugin': origin_plugin,
            'origin_local_id': origin_local_id,
            'formid': formid,
            'gender': gender_from_data(r.get('data', '')),
            'vert_count': prev_m.get('vert_count') or None,
            'thumbnail': thumb_rel,
            'thumbnail_back': back_rel,
            # True when a Hairloom Override ESP currently hides this hair in
            # the load order (Playable cleared) — the gallery shows it as
            # already-marked so the previous session's work is remembered.
            'esp_hidden': stable_key in hairloom_hidden_keys,
            '_mesh_sig': mesh_sig,
        })
        hair_id += 1

    # Detect exact shared-mesh duplicate groups
    sig_groups = {}
    for h in hairs:
        sig = h.pop('_mesh_sig', '')
        if sig:
            sig_groups.setdefault(sig, []).append(h)
    dup_group_id = 1
    for _sig, group in sig_groups.items():
        if len(group) > 1:
            for h in group:
                h['dup_group'] = f"mesh-{dup_group_id}"
            dup_group_id += 1

    if via_parts:
        log(f"{via_parts} hairs are built from Extra Parts (recursive HNAM)")
    log(f"Part references: {part_hit_count} matched, {part_miss_count} unmatched")
    if bsa_only:
        log(f"{bsa_only} hairs will read their meshes from BSA archives (staging + Skyrim Data)")
    if unmatched_detail:
        write_unmatched_report(unmatched_detail, out_dir, log=log)

    return hairs, len(unmatched), total_hdpt, len(deduped)


# =====================================================================
# MODE 2: .nif file-based scanning (fallback)
# =====================================================================

def is_hair_nif(rel_path_normalised, mod_name):
    if HAIR_PATH_PATTERN.search(rel_path_normalised):
        return 'path-component'
    if 'hair' in mod_name.lower():
        return 'mod-name'
    if (rel_path_normalised.startswith('meshes/actors/character/')
            and 'hair' in rel_path_normalised):
        return 'character-folder'
    return None


def scan_from_nifs(staging_folder, log=print):
    log("Mode: .NIF SCAN (fallback — run Export HDPT for exact RaceMenu list)\n")
    hairs = []
    hair_id = 1
    rule_counts = {}

    if not os.path.isdir(staging_folder):
        raise FileNotFoundError(f"Staging folder not found: {staging_folder}")

    mod_folders = [
        d for d in sorted(os.listdir(staging_folder))
        if os.path.isdir(os.path.join(staging_folder, d))
    ]
    for mod_name in mod_folders:
        mod_path = os.path.join(staging_folder, mod_name)
        esps_in_mod = sorted({
            f for _r, _d, files in os.walk(mod_path)
            for f in files if f.lower().endswith(PLUGIN_EXTENSIONS)
        })
        for root, _dirs, files in os.walk(mod_path):
            for f in files:
                if not f.lower().endswith(MESH_EXTENSION):
                    continue
                rel_path = os.path.relpath(os.path.join(root, f), mod_path)
                rel_norm = rel_path.replace('\\', '/').lower()
                matched_rule = is_hair_nif(rel_norm, mod_name)
                if not matched_rule:
                    continue
                name = os.path.splitext(f)[0]
                stable_key = f"nif::{mod_name.lower()}::{rel_norm}"
                hairs.append({
                    'id': hair_id,
                    'key': stable_key,
                    'thumb_stem': thumb_stem_for_key(stable_key),
                    'name': name,
                    'display_name': name,
                    'mesh_path': rel_path.replace('\\', '/'),
                    'full_path': os.path.join(root, f),
                    'full_paths': [os.path.join(root, f)],
                    'diffuse_override': None,
                    'mod': mod_name,
                    'esps': esps_in_mod,
                    'origin_plugin': esps_in_mod[0] if esps_in_mod else '',
                    'origin_local_id': '',
                    'formid': None,
                    'gender': None,
                    'matched_by': matched_rule,
                })
                hair_id += 1
                rule_counts[matched_rule] = rule_counts.get(matched_rule, 0) + 1

    return hairs, rule_counts


# =====================================================================
# Output writers
# =====================================================================

def write_json(hairs, path, extra=None, log=print):
    data = {
        'version': '2.1.0',
        'generated_at': datetime.now().isoformat(),
        'total_hairs': len(hairs),
        'total_mods': len(set(h['mod'] for h in hairs)),
        'hairs': hairs,
    }
    if extra:
        data.update(extra)
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(data, f, indent=2)
    log(f"\nWrote {path} ({len(hairs)} hairs)")


def write_js(hairs, path, log=print):
    with open(path, 'w', encoding='utf-8') as f:
        f.write('// Auto-generated by Hairloom 2.1 — do not edit by hand\n')
        f.write(f'// Generated: {datetime.now().isoformat()}\n')
        f.write(f'// Total hairs: {len(hairs)}\n\n')
        f.write('const HAIRS = ')
        json.dump(hairs, f, indent=2)
        f.write(';\n')
    log(f"Wrote {path}")


def _load_existing_render_meta(json_path):
    out = {}
    if not os.path.isfile(json_path):
        return out
    try:
        with open(json_path, 'r', encoding='utf-8') as f:
            data = json.load(f)
        for h in data.get('hairs', []):
            k = h.get('key')
            if k:
                out[k] = {'vert_count': h.get('vert_count')}
    except Exception:
        pass
    return out


def _data_dir():
    if getattr(sys, 'frozen', False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


def run_scan(app_dir=None, staging_folder=None, data_folder=None, manager=None,
             mo2_profile=None, log=print):
    app_dir = app_dir or _data_dir()

    if staging_folder is None or manager is None or data_folder is None:
        try:
            from hair_sorter import config as _cfg, dependencies as _deps
            cfg = _cfg.load_config()
            if staging_folder is None:
                staging_folder, auto_mgr = _cfg.active_staging(cfg)
                if manager is None:
                    manager = auto_mgr
            if data_folder is None:
                data_folder = cfg['paths'].get('skyrim_data') or _deps.find_skyrim_data()
            if mo2_profile is None:
                mo2_profile = cfg.get('mo2_profile')
        except Exception:
            pass

    if not staging_folder and not data_folder:
        staging_folder = DEFAULT_STAGING_FOLDER

    log("=" * 60)
    log("Hairloom 2.1 Scanner")
    log("=" * 60)

    if staging_folder and not os.path.isdir(staging_folder) and not (data_folder and os.path.isdir(data_folder)):
        msg = f"Staging folder does not exist: {staging_folder}"
        log(f"\nERROR: {msg}")
        return {'success': False, 'total_hairs': 0, 'error': msg}

    if manager:
        log(f"Mod manager: {manager.upper()}")
    if staging_folder:
        log(f"Staging folder: {staging_folder}")
    if data_folder:
        log(f"Skyrim Data: {data_folder}")

    json_path = os.path.join(app_dir, 'hairs.json')
    js_path = os.path.join(app_dir, 'hairs.js')
    existing_meta = _load_existing_render_meta(json_path)

    hdpt_path = os.path.join(app_dir, 'hdpt_export.tsv')
    if os.path.isfile(hdpt_path):
        hairs, unmatched, total_hdpt, playable = scan_from_hdpt(
            hdpt_path, staging_folder, out_dir=app_dir,
            data_folder=data_folder, manager=manager,
            mo2_profile=mo2_profile, log=log, existing_meta=existing_meta,
        )
        mode = 'hdpt'
    else:
        hairs, _rules = scan_from_nifs(staging_folder, log=log)
        unmatched = 0
        total_hdpt = 0
        playable = len(hairs)
        mode = 'nif'

    write_json(hairs, json_path, log=log)
    write_js(hairs, js_path, log=log)

    mods_count = {}
    for h in hairs:
        mods_count[h['mod']] = mods_count.get(h['mod'], 0) + 1
    log(f"\nSCAN COMPLETE — {len(hairs)} hair(s) across {len(mods_count)} mod(s)")
    for mod, count in sorted(mods_count.items(), key=lambda x: -x[1])[:12]:
        log(f"  {count:5d}  {mod}")
    if len(mods_count) > 12:
        log(f"  ... and {len(mods_count) - 12} more mod(s)")

    return {
        'success': True,
        'mode': mode,
        'total_hairs': len(hairs),
        'total_mods': len(mods_count),
        'unmatched': unmatched,
        'total_hdpt': total_hdpt,
        'playable': playable,
        'hairs': hairs,
    }


def _console_safe():
    try:
        for s in (sys.stdout, sys.stderr):
            if s is None:
                continue
            if s.isatty():
                s.reconfigure(errors='replace')
            else:
                s.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass


def main():
    _console_safe()
    staging = sys.argv[1] if len(sys.argv) > 1 else None
    res = run_scan(app_dir=_data_dir(), staging_folder=staging, log=print)
    if not res.get('success'):
        sys.exit(1)


if __name__ == '__main__':
    main()
