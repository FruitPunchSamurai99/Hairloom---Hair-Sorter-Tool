"""
Hairloom pipeline verifier v2
===============================
One run answers EVERY question about why hairs SKIP rendering:

  1. Is hdpt_export.tsv's 'parts' column populated? (the #1 cause of
     ~1000 Tullius hairs having no mesh paths)
  2. Is scan_hairs.py the v0.5.4+ version (BSA virtual-path support)?
  3. Of the hairs in hairs.json: how many resolve to loose files or
     BSA blobs, how many would SKIP, and WHY (sample unresolved paths
     shown with their BSA-internal keys).

ALL output is also written to verify_output.txt next to this script,
and crashes are caught into that file too - so even if the console
window closes immediately, the file still tells the whole story.

Usage (any of these work):
    python verify_pipeline.py
    python verify_pipeline.py D:\\Downloads\\Hairloom
    (double-clicking it also works; output lands in verify_output.txt)

Optional: --staging <path> overrides staging-folder auto-detection.
"""
import os
import sys
import json
import traceback
from collections import Counter

OUT_NAME = "verify_output.txt"


class Tee:
    """Write to the console AND the report file."""

    def __init__(self, fileobj):
        self.file = fileobj
        self.stdout = sys.stdout

    def write(self, s):
        try:
            self.stdout.write(s)
        except Exception:
            pass
        try:
            self.file.write(s)
        except Exception:
            pass

    def flush(self):
        try:
            self.stdout.flush()
        except Exception:
            pass
        try:
            self.file.flush()
        except Exception:
            pass


def console_safe():
    try:
        for s in (sys.stdout, sys.stderr):
            if s is None:
                continue
            if s.isatty():
                s.reconfigure(errors="replace")
            else:
                s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def check_tsv(app_dir, out):
    """Fingerprint hdpt_export.tsv - especially the parts column."""
    tsv = os.path.join(app_dir, "hdpt_export.tsv")
    print("\n" + "=" * 60)
    print("HDPT EXPORT (hdpt_export.tsv)")
    print("=" * 60)
    if not os.path.isfile(tsv):
        print("  NOT FOUND - scan would fall back to .nif heuristics!")
        return
    with open(tsv, "r", encoding="utf-8-sig", errors="replace") as f:
        lines = f.read().splitlines()
    header = lines[0].split("\t") if lines else []
    cols = [h.lower() for h in header]
    print("  columns : %s" % " | ".join(cols))
    if "parts" not in cols:
        print("  VERDICT : NO parts column - re-run Export HDPT with the")
        print("            built-in reader. ~1000 hairs lose meshes.")
        return
    pidx = cols.index("parts")
    n_rec = 0
    n_parts = 0
    sample_parts_line = None
    for ln in lines[1:]:
        parts = ln.split("\t")
        if len(parts) <= pidx:
            continue
        n_rec += 1
        if parts[pidx].strip():
            n_parts += 1
            if sample_parts_line is None:
                sample_parts_line = ln
    print("  records : %d" % n_rec)
    print("  with a non-empty parts column : %d" % n_parts)
    # sample the known Tullius hair
    for probe in ("0000383_OMG_H", "0000001_DW9"):
        hits = [ln for ln in lines[1:] if probe in ln][:1]
        if hits:
            show = hits[0].split("\t")
            edid = show[2] if len(show) > 2 else "?"
            parts_val = show[pidx] if len(show) > pidx else ""
            print("  sample  : edid=%s" % edid)
            print("            modl =%r" % (show[3] if len(show) > 3 else ""))
            print("            parts=%s" % (parts_val or "(EMPTY!)"))
    if n_parts == 0:
        print("  VERDICT : parts column is EMPTY for every record - this is")
        print("            why Tullius hairs have no meshes. Re-run Export")
        print("            HDPT (built-in reader) with the v0.6.0 esp_reader.")
    else:
        print("  VERDICT : parts data present (good).")


def check_scan_version(app_dir):
    print("\n" + "=" * 60)
    print("INSTALLED FILES")
    print("=" * 60)
    sp = os.path.join(app_dir, "scan_hairs.py")
    if os.path.isfile(sp):
        src = open(sp, "r", encoding="utf-8", errors="replace").read()
        if "is_collision_helper" in src and "active_staging" in src:
            print("  scan_hairs.py    : v0.7.x (v0.6.0 fixes + Hairloom")
            print("                      manager-aware staging)")
        elif "is_collision_helper" in src:
            print("  scan_hairs.py    : v0.6.0 (objid fallbacks + collision-")
            print("                      folder filter + override merge)")
        elif "lookup_part" in src and "by_objid6" in src:
            print("  scan_hairs.py    : v0.5.9 (BSA virtual paths + TSV checks")
            print("                      + part-ref objid fallbacks)")
            print("                     OLD: re-place v0.6.0 - the 'collision in")
            print("                     path' filter drops SMP hairs' meshes")
        elif "virtual" in src and "bsa_only" in src:
            print("  scan_hairs.py    : v0.5.5 (BSA virtual paths + TSV checks)")
        elif "virtual" in src:
            print("  scan_hairs.py    : v0.5.4 (BSA virtual paths) - OK, but the")
            print("                     v0.5.5 one also warns about empty TSV parts")
        else:
            print("  scan_hairs.py    : OLD (no BSA virtual-path support!)")
            print("                     Replace it with the v0.5.5 file.")
    else:
        print("  scan_hairs.py    : not found?!")
    rb = os.path.join(app_dir, "render_builtin.py")
    if os.path.isfile(rb):
        src = open(rb, "r", encoding="utf-8", errors="replace").read()
        tag = "gather_mesh_sources" in src and "bsa_index" in src
        if "_thread_log" in open(os.path.join(app_dir, "hair_sorter", "main_window.py"),
                                 "r", encoding="utf-8", errors="replace").read():
            print("  render_builtin.py: v0.7.1 (thread-safe run() + BSA probe)")
        elif tag and "internal[7:]" in src:
            print("  render_builtin.py: v0.7.0 (BSA probe incl. prefix fallback)")
        elif tag:
            print("  render_builtin.py: BSA-capable (older)")
        else:
            print("  render_builtin.py: OLD - no BSA support!")
    br = os.path.join(app_dir, "hair_sorter", "bsa_reader.py")
    if os.path.isfile(br):
        print("  bsa_reader.py    : present (%d bytes)" % os.path.getsize(br))
    else:
        print("  bsa_reader.py    : MISSING (hair_sorter/bsa_reader.py)")
    er = os.path.join(app_dir, "hair_sorter", "esp_reader.py")
    if os.path.isfile(er):
        src = open(er, "r", encoding="utf-8", errors="replace").read()
        if "+ refs" in src and "find_plugins_txt" in src and "profiles" in src:
            print("  esp_reader.py    : v0.7.x (v0.6.0 HNAM fixes + MO2")
            print("                      profile plugins.txt fallback)")
        elif "+ refs" in src:
            print("  esp_reader.py    : v0.6.0 (HNAM ACCUMULATES across repeated")
            print("                      subrecords + multiple HDPT groups)")
        elif "HNAM" in src and "records_with_parts" in src:
            print("  esp_reader.py    : v0.5.6 (HNAM Extra Parts + count report)")
            print("                      OLD: repeated HNAM subrecords keep only the")
            print("                      LAST ref - re-export to fix parts columns")
        elif "HNAM" in src:
            print("  esp_reader.py    : HNAM-capable (OK)")
        else:
            print("  esp_reader.py    : OLD - reads NO Extra Parts (HNAM)!")
            print("                      Re-exporting hdpt_export.tsv with this")
            print("                      version empties the parts column and")
            print("                      leaves ~1000 hairs without meshes.")
            print("                      Replace with the v0.5.6 file.")
    else:
        print("  esp_reader.py    : MISSING (hair_sorter/esp_reader.py)")

    # New in v0.7.0: the GUI itself
    mw = os.path.join(app_dir, "hair_sorter", "main_window.py")
    if os.path.isfile(mw):
        src = open(mw, "r", encoding="utf-8", errors="replace").read()
        if "_thread_log" in src and "manager_combo" in src:
            print("  main_window.py   : v0.7.1 (thread-safe worker logs)")
        elif "manager_combo" in src and "active_staging" in src:
            print("  main_window.py   : v0.7.0 (manager selector + in-process")
            print("                      scan/render + WebEngine fallback)")
            print("                     CRASHED ON SCAN? upgrade: worker threads")
            print("                     must not touch widgets directly.")
        else:
            print("  main_window.py   : OLD (subprocess-based scan/render -")
            print("                      broken inside the frozen .exe!)")
    cfg = os.path.join(app_dir, "hair_sorter", "config.py")
    if os.path.isfile(cfg):
        src = open(cfg, "r", encoding="utf-8", errors="replace").read()
        if "active_staging" in src and "'mo2'" in src:
            print("  config.py        : v0.7.x (manager field + mo2_staging)")
        else:
            print("  config.py        : OLD (no manager support)")


def main():
    console_safe()
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    app_dir = os.path.abspath(args[0]) if args else \
        os.path.dirname(os.path.abspath(__file__))
    staging_arg = None
    rest = sys.argv[1:]
    for i, a in enumerate(rest):
        if a == "--staging" and i + 1 < len(rest):
            staging_arg = rest[i + 1]

    out_path = os.path.join(app_dir, OUT_NAME)
    out_file = open(out_path, "w", encoding="utf-8", errors="replace")
    sys.stdout = Tee(out_file)
    print("Hairloom pipeline verifier v2")
    print("app dir : %s" % app_dir)
    print("report  : %s" % out_path)

    try:
        check_tsv(app_dir, None)
        check_scan_version(app_dir)
        run_resolution(app_dir, staging_arg)
    except Exception:
        print("\n!!! CRASH in verifier:\n" + traceback.format_exc())
    finally:
        print("\n[full output saved to %s]" % out_path)
        out_file.flush()
        out_file.close()
        sys.stdout = sys.stdout.stdout

    if sys.stdin and sys.stdin.isatty():
        try:
            input("\nPress Enter to close...")
        except Exception:
            pass


def run_resolution(app_dir, staging_arg):
    hairs_json = os.path.join(app_dir, "hairs.json")
    if not os.path.isfile(hairs_json):
        print("\nERROR: hairs.json not found at %s" % hairs_json)
        print("Run the scan first.")
        return
    with open(hairs_json, "r", encoding="utf-8") as f:
        data = json.load(f)
    hairs = data.get("hairs", [])
    if not hairs:
        print("\nERROR: no hairs in hairs.json")
        return
    print("\n" + "=" * 60)
    print("hairs.json (generated %s)" % data.get("generated_at", "?"))
    print("=" * 60)
    print("Loaded %d hairs" % len(hairs))

    staging = staging_arg
    if not staging:
        for h in hairs:
            p = (h.get("full_paths") or [h.get("full_path")] or [None])[0]
            if not p:
                continue
            parts = p.replace("\\", "/").split("/")
            low = [x.lower() for x in parts]
            if "meshes" in low:
                idx = low.index("meshes")
                if idx >= 2:
                    staging = "/".join(parts[:idx - 1])
                    break
    if not staging:
        try:
            sys.path.insert(0, app_dir)
            from hair_sorter import config
            cfg_staging, _mgr = config.active_staging()
            if cfg_staging and os.path.isdir(cfg_staging):
                staging = cfg_staging
        except Exception:
            pass
    if not staging:
        print("ERROR: could not detect staging folder. Pass --staging <path>")
        return
    print("Staging: %s" % staging)

    sys.path.insert(0, app_dir)
    from render_builtin import gather_mesh_sources
    from hair_sorter.bsa_reader import BsaIndex, BsaIndex as _BI

    print("Indexing BSAs...")
    bsa = BsaIndex(staging, quiet=True)
    print("  %d bsa(s), %d failed, %d files total"
          % (bsa.count, bsa.bad_count, sum(len(r.files) for r in bsa.readers)))

    resolved = 0
    skipped = []
    has_full_paths = 0
    has_mesh_path_only = 0
    has_neither = 0
    mod_skip_counter = Counter()

    for h in hairs:
        fp = h.get("full_paths") or ([h.get("full_path")] if h.get("full_path") else [])
        if fp:
            has_full_paths += 1
        elif h.get("mesh_path"):
            has_mesh_path_only += 1
        else:
            has_neither += 1

        loose, blobs = gather_mesh_sources(h, staging, bsa)
        if loose or blobs:
            resolved += 1
        else:
            skipped.append(h)
            mod_skip_counter[h.get("mod", "?")] += 1

    print()
    print("=" * 60)
    print("HAIR PATH SHAPE")
    print("  full_paths populated (post-v0.5.4 scan) : %d" % has_full_paths)
    print("  only mesh_path      (pre-v0.5.4 scan)   : %d" % has_mesh_path_only)
    print("  neither (scan produced nothing)          : %d" % has_neither)
    print()
    print("RESOLUTION")
    print("  resolved (loose or BSA) : %d" % resolved)
    print("  would SKIP              : %d" % len(skipped))
    print("=" * 60)

    if not skipped:
        print("\nAll hairs resolve. If renders still come out bald, the")
        print("problem is downstream: nif_parser vertex decode (likely")
        print("BSDynamicTriShape for SMP meshes).")
        return

    print("\nTop 8 mods by SKIP count:")
    for mod, n in mod_skip_counter.most_common(8):
        print("  %4d  %s" % (n, mod))

    print("\nSample 5 unresolved hairs (path + internal key + BSA has?):")
    for h in skipped[:5]:
        fp = h.get("full_paths") or ([h.get("full_path")] if h.get("full_path") else [])
        mp = h.get("mesh_path")
        mod = h.get("mod", "?")
        print("\n  hair id=%s name=%r mod=%s" % (h.get("id"), h.get("name", "?")[:60], mod))
        if fp:
            for p in fp[:2]:
                internal = _BI.internal_path_for(p)
                has = bsa.has(internal) if internal else False
                print("    full_path : %s" % p)
                print("    internal  : %s" % internal)
                print("    BSA has?  : %s" % has)
        elif mp:
            mp_n = str(mp).replace("\\", "/")
            if not mp_n.lower().startswith("meshes/"):
                mp_n = "Meshes/" + mp_n
            anchor = os.path.join(staging, mod or (h.get("esps") or ["_game"])[0])
            cand = os.path.join(anchor, mp_n)
            internal = _BI.internal_path_for(cand)
            has = bsa.has(internal) if internal else False
            print("    mesh_path : %s" % mp)
            print("    fallback  : %s" % cand)
            print("    internal  : %s" % internal)
            print("    BSA has?  : %s" % has)
            if internal and not has:
                folder = internal.rsplit("\\", 1)[0] if "\\" in internal else ""
                if folder:
                    hits = [k for k in bsa.list_paths()
                            if k.lower().startswith(folder.lower())][:5]
                    if hits:
                        print("    BSA has under that folder:")
                        for k in hits:
                            print("        %s" % k)
                    else:
                        print("    BSA has NOTHING under that folder.")
        else:
            print("    no full_paths and no mesh_path - scan produced nothing")


if __name__ == "__main__":
    main()
