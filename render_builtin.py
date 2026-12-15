"""
Hairloom 2.1 Built-in Renderer Driver
======================================

Renders front & back studio thumbnails using Hairloom's OpenGL 3.3 renderer
with real Skyrim head busts (`femalehead.nif`/`malehead.nif`), multi-root
BSAs (staging + Skyrim Data), TXST diffuse overrides, and live progress.
"""

import os
import sys
import json
import time
from datetime import datetime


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


def parse_ids(spec):
    ids = set()
    for part in spec.split(','):
        part = part.strip()
        if not part:
            continue
        if '-' in part:
            lo, hi = part.split('-', 1)
            ids.update(range(int(lo), int(hi) + 1))
        else:
            ids.add(int(part))
    return ids


def gather_mesh_sources(hair, staging, bsa_index):
    """Resolve a hair's meshes into (loose_paths, bsa_blobs)."""
    paths = hair.get('full_paths') or ([hair.get('full_path')]
                                       if hair.get('full_path') else [])
    if not paths and staging and hair.get('mesh_path'):
        mp = str(hair['mesh_path']).replace('\\', '/')
        if mp and not mp.lower().startswith('meshes/'):
            mp = 'Meshes/' + mp
        anchor = os.path.join(staging, hair.get('mod') or
                              (hair.get('esps') or ['_game'])[0])
        cand = os.path.join(anchor, mp)
        if 'meshes' in cand.lower():
            paths = [cand]
    loose = [p for p in paths if p and os.path.isfile(p)]

    blobs = []
    if bsa_index is not None:
        from hair_sorter.bsa_reader import BsaIndex as _BI
        mod_hint = hair.get('mod', '')
        for p in paths:
            if not p or os.path.isfile(p):
                continue
            internal = _BI.internal_path_for(p)
            if not internal:
                continue
            try:
                blob = bsa_index.read(internal, mod_hint)
            except Exception:
                blob = None
            if not blob and internal.startswith('meshes\\'):
                try:
                    blob = bsa_index.read(internal[7:], mod_hint)
                except Exception:
                    blob = None
            if blob:
                head = blob[:96].lower()
                if (b'file format' in head or b'netimmerse' in head
                        or b'gamebryo' in head):
                    blobs.append((os.path.basename(p), blob))
    return loose, blobs


def _thumb_stem(hair):
    return hair.get('thumb_stem') or str(hair['id'])


def _run_impl(app_dir, result, keep_going=None, force=False, limit=None,
              only_ids=None, on_progress=None, on_hair_done=None):
    hairs_json = os.path.join(app_dir, 'hairs.json')
    if not os.path.isfile(hairs_json):
        print("ERROR: hairs.json not found. Run Sync / Scan first.")
        raise SystemExit(1)

    with open(hairs_json, 'r', encoding='utf-8') as f:
        root_data = json.load(f)
    hairs = root_data.get('hairs', [])
    if only_ids is not None:
        hairs = [h for h in hairs if h['id'] in only_ids]
    if limit:
        hairs = hairs[:limit]
    if not hairs:
        print("ERROR: no hairs to render.")
        raise SystemExit(1)

    sys.path.insert(0, app_dir)
    from hair_sorter import config as _cfg_mod, dependencies as _deps
    cfg = _cfg_mod.load_config()
    rcfg = cfg.get('render', {})
    thumb_size = int(rcfg.get('size', 320))
    show_bust = bool(rcfg.get('show_head_bust', True))
    render_back = bool(rcfg.get('render_back_view', True))
    msaa = int(rcfg.get('msaa_samples', 4))

    staging, manager = _cfg_mod.active_staging(cfg)
    mo2_profile = cfg.get('mo2_profile')
    data_folder = cfg['paths'].get('skyrim_data') or _deps.find_skyrim_data()

    if not staging:
        for h in hairs:
            p = (h.get('full_paths') or [h.get('full_path')] or [None])[0]
            if not p:
                continue
            parts = p.replace('\\', '/').split('/')
            low = [x.lower() for x in parts]
            if 'meshes' in low:
                idx = low.index('meshes')
                if idx >= 2:
                    staging = '/'.join(parts[:idx - 1])
                    break

    if staging:
        print(f"Staging folder: {staging} ({manager or 'auto'})")
    if data_folder:
        print(f"Skyrim Data   : {data_folder}")

    from PySide6.QtGui import QGuiApplication
    _app = QGuiApplication.instance() or QGuiApplication(sys.argv)

    from hair_sorter import nif_renderer
    from hair_sorter.bsa_reader import BsaIndex

    # Index BOTH staging mod BSAs AND Skyrim/Data/*.bsa (vanilla, DLC, CC)!
    extra_roots = [data_folder] if (data_folder and os.path.isdir(data_folder)) else []
    print("Indexing BSA archives (staging + Skyrim Data)...")
    bsa_index = BsaIndex(staging or [], extra_roots=extra_roots)
    extra = f", {bsa_index.bad_count} unreadable" if bsa_index.bad_count else ""
    print(f"  {bsa_index.count} BSA(s) indexed ({bsa_index.file_count:,} files){extra}")

    print(f"Initializing studio renderer ({thumb_size}px, Skyrim head bust={'ON' if show_bust else 'OFF'}, "
          f"dual-angle={'ON' if render_back else 'OFF'})...")
    try:
        renderer = nif_renderer.NifThumbnailRenderer(
            size=thumb_size,
            staging_root=staging,
            data_folder=data_folder,
            bsa_index=bsa_index,
            manager=manager,
            mo2_profile=mo2_profile,
            show_head_bust=show_bust,
            msaa_samples=msaa,
        )
    except Exception as e:
        print(f"ERROR: could not create OpenGL context: {e}")
        raise SystemExit(1)

    try:
        print(f"  OpenGL: {renderer._gl.glGetString(7938)} | "
              f"{renderer._gl.glGetString(7937)}")
    except Exception:
        pass

    out_dir = os.path.join(app_dir, 'thumbnails')
    if force and only_ids is None and not limit:
        import shutil
        shutil.rmtree(out_dir, ignore_errors=True)
    os.makedirs(out_dir, exist_ok=True)

    ok = 0
    failed = []
    meta_by_key = {}
    t0 = time.time()
    total = len(hairs)
    print()

    for i, hair in enumerate(hairs, 1):
        if keep_going is not None and not keep_going():
            print(f"[{i}/{total}] cancelled by user")
            break
        stem = _thumb_stem(hair)
        out_path = os.path.join(out_dir, f"{stem}.png")
        back_path = os.path.join(out_dir, f"{stem}_back.png") if render_back else None
        name = hair.get('display_name') or hair.get('name', '?')

        already_front = os.path.isfile(out_path)
        already_back = (not render_back) or os.path.isfile(back_path)
        if already_front and already_back and not force:
            ok += 1
            if on_progress:
                on_progress(i, total, name)
            continue

        loose, blobs = gather_mesh_sources(hair, staging, bsa_index)
        if not loose and not blobs:
            failed.append({'id': hair['id'], 'name': name, 'mod': hair.get('mod', '?'),
                           'why': 'no nif on disk or in BSA'})
            if on_progress:
                on_progress(i, total, name)
            continue

        t = time.time()
        try:
            success, info = renderer.render_nifs(
                loose + blobs, out_path,
                back_png_path=back_path,
                gender=hair.get('gender'),
                diffuse_override=hair.get('diffuse_override'),
            )
        except Exception as e:
            print(f"[{i}/{total}] {name}: ERROR {e}")
            success, info = False, str(e)

        if success:
            ok += 1
            if isinstance(info, dict):
                meta_by_key[hair.get('key') or hair['id']] = info
                if on_hair_done:
                    on_hair_done({
                        'key': hair.get('key'),
                        'id': hair['id'],
                        'thumbnail': f"thumbnails/{stem}.png",
                        'thumbnail_back': f"thumbnails/{stem}_back.png" if render_back else None,
                        'vert_count': info.get('vert_count'),
                    })
            dt = time.time() - t
            if i % 25 == 0 or dt > 1.0:
                print(f"[{i}/{total}] {name}: {dt:.2f}s  "
                      f"({(time.time() - t0) / i:.2f}s/hair avg)")
        else:
            print(f"[{i}/{total}] {name}: FAILED ({info})")
            failed.append({'id': hair['id'], 'name': name, 'mod': hair.get('mod', '?'),
                           'why': str(info)[:200]})

        if on_progress:
            on_progress(i, total, name)

    renderer.release()

    with open(os.path.join(app_dir, 'render_failures_builtin.json'), 'w',
              encoding='utf-8') as f:
        json.dump({'failed_hairs': failed}, f, indent=2)

    result['ok'] = ok
    result['failed'] = len(failed)
    result['total'] = total

    with open(hairs_json, 'r', encoding='utf-8') as f:
        data = json.load(f)
    rendered = 0
    for hair in data.get('hairs', []):
        stem = _thumb_stem(hair)
        f_png = os.path.join(out_dir, f"{stem}.png")
        b_png = os.path.join(out_dir, f"{stem}_back.png")
        if os.path.isfile(f_png):
            hair['thumbnail'] = f"thumbnails/{stem}.png"
            rendered += 1
        else:
            hair['thumbnail'] = None
        hair['thumbnail_back'] = f"thumbnails/{stem}_back.png" if os.path.isfile(b_png) else None
        m = meta_by_key.get(hair.get('key') or hair['id'])
        if m and m.get('vert_count'):
            hair['vert_count'] = m['vert_count']

    data['thumbnails_generated_at'] = datetime.now().isoformat()
    with open(hairs_json, 'w', encoding='utf-8') as f:
        json.dump(data, f, indent=2)

    js_path = os.path.join(app_dir, 'hairs.js')
    with open(js_path, 'w', encoding='utf-8') as f:
        f.write('// Auto-generated by Hairloom 2.1\n')
        f.write(f'// Last updated: {datetime.now().isoformat()}\n')
        f.write(f'// Total hairs: {len(data.get("hairs", []))}\n')
        f.write(f'// With thumbnails: {rendered}\n\n')
        f.write('const HAIRS = ')
        json.dump(data.get('hairs', []), f, indent=2)
        f.write(';\n')

    mins = (time.time() - t0) / 60
    print()
    print("=" * 60)
    print(f"RENDER COMPLETE  ok={ok}  failed={len(failed)}  "
          f"total={total}  ({mins:.1f} min)")
    print("=" * 60)


def run(app_dir, log=None, keep_going=None, force=False, limit=None,
        only_ids=None, on_progress=None, on_hair_done=None):
    result = {'ok': 0, 'failed': 0, 'total': 0, 'error': None}
    if log is None:
        _run_impl(app_dir, result, keep_going, force, limit, only_ids,
                  on_progress=on_progress, on_hair_done=on_hair_done)
        return result

    import contextlib
    import io

    class _Tee(io.TextIOBase):
        def __init__(self, log_fn):
            self._log = log_fn
        def write(self, s):
            if s:
                self._log(s.rstrip('\n'))
            return len(s)
        def flush(self):
            pass

    out_err = _Tee(log)
    with contextlib.redirect_stdout(out_err), contextlib.redirect_stderr(out_err):
        try:
            _run_impl(app_dir, result, keep_going, force, limit, only_ids,
                      on_progress=on_progress, on_hair_done=on_hair_done)
        except SystemExit as e:
            if e.code not in (0, None):
                result['error'] = str(e.code)
        except Exception as e:
            result['error'] = f'{type(e).__name__}: {e}'
            log(f"FATAL: {result['error']}")
    return result


def main():
    _console_safe()
    args = sys.argv[1:]
    app_dir = os.path.abspath(args[0]) if args and not args[0].startswith('--') \
        else os.path.dirname(os.path.abspath(__file__))

    limit = None
    only_ids = None
    force = '--force' in args
    i = 0
    rest = [a for a in args if a.startswith('--')]
    while i < len(rest):
        if rest[i] == '--limit' and i + 1 < len(rest):
            limit = int(rest[i + 1]); i += 2
        elif rest[i] == '--ids' and i + 1 < len(rest):
            only_ids = parse_ids(rest[i + 1]); i += 2
        else:
            i += 1

    from PySide6.QtGui import QGuiApplication
    _app = QGuiApplication.instance() or QGuiApplication(sys.argv)

    out = run(app_dir, keep_going=None, force=force, limit=limit, only_ids=only_ids)
    if out['error'] or (out['failed'] and not out['ok'] and out['total']):
        sys.exit(1)


if __name__ == '__main__':
    main()
