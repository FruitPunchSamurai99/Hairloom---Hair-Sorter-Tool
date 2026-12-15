<p align="center">
  <img src="assets/hairloom.png" alt="Hairloom Emblem" width="112" height="112" />
</p>

<h1 align="center">Hairloom</h1>

<p align="center">
  <strong>A standalone visual hair curator for Skyrim Special Edition &amp; Anniversary Edition.</strong><br/>
  Browse every playable hair in your load order in 2D &amp; interactive 360° 3D, cut the ones you don't want, and hide them cleanly from RaceMenu via a single reversible Override ESP.
</p>

---

## Source Code & Antivirus / Nexus Verification

Hairloom is **100% open-source Python (`PySide6` only)** — every file in the distributed Windows `.exe` release is compiled directly from this repository with zero hidden binaries:

- **Zero network connections & zero telemetry** — Hairloom never contacts the internet.
- **Zero obfuscation, zero UPX packing** — `upx=False` in [Hairloom.spec](Hairloom.spec) to minimize antivirus false positives.
- **Reproducible CI builds with SHA-256 verification** — [.github/workflows/build.yml](.github/workflows/build.yml) runs `build.bat` on `windows-latest`, runs the automated binary test suite (`tests/test_hairloom_v2.py`), prints the SHA-256 hash of `Hairloom_v2.1.0.zip`, and uploads the exact build artifact so anyone (or Nexus moderators) can compare the distributed zip directly against this source tree.
- See [BUILDING.md](BUILDING.md) to build `Hairloom.exe` locally in one double-click (`build.bat`).

---

## How It Works

1. **Setup** — Select **Vortex** or **Mod Organizer 2** (auto-detects your Skyrim `Data` folder, staging folder, and active MO2 profile).
2. **One-Click Sync (`⟳ Sync Load Order`)** — Runs Export → Scan → Studio GPU Render in the background while thumbnails stream live into the Gallery:
   - Reads active plugins (`plugins.txt` `*`-enabled plugins, implicit base ESMs, `Skyrim.ccc`, regular + ESL slots) with Hairloom's built-in binary ESP reader.
   - Resolves loose meshes/textures AND `.bsa` archives across both your staging folder and `Skyrim\Data\` (including vanilla `Skyrim - Meshes0.bsa`, DLCs, and Creation Club BSAs).
   - Renders studio-lit Front 3/4 + Back 3/4 thumbnails on your GPU with Skyrim's real `femalehead.nif` / `malehead.nif` reference bust (toggleable in Setup).
3. **Curate in the Gallery** — Hover any card to flip to its back view, click any hair (or press `Space`) to inspect it in the **interactive 360° WebGL 3D Viewer** with live hair color tinting, or triage rapidly with keyboard shortcuts (`←/→` navigate, `X` hide, `F` favorite, `Ctrl+Z` undo).
4. **Apply (`Apply Override ESP`)** — Writes a clean, full-record `Hairloom_DisabledHairs.esp` (clearing *only* the `Playable` flag `0x01` while keeping meshes, Extra Parts, morphs, race lists, and texture sets intact). Optionally auto-deploys into MO2 (`mods/Hairloom Override/`) or `Skyrim\Data\`.

**100% Reversible & Save-Clean:** No mod files are deleted or edited. Disable `Hairloom_DisabledHairs.esp` in Vortex or MO2 and every hair returns immediately.

---

## Mod Manager Support

| Manager | How Hairloom Reads Mods | Deploying the Override ESP |
| :--- | :--- | :--- |
| **Vortex** | Reads deployed plugins & staging meshes/BSAs + `Skyrim\Data` BSAs | Copies `Hairloom_DisabledHairs.esp` to `Skyrim\Data` (or install manually as a mod) — enable it at the bottom of your Plugins list |
| **Mod Organizer 2** | Detects active profile from `ModOrganizer.ini`, respects `modlist.txt` priority & skips disabled mods, finds mod ESPs even when run outside USVFS | Auto-creates `mods\Hairloom Override\Hairloom_DisabledHairs.esp` + `meta.ini` — press **F5** in MO2 and enable the mod & plugin |

---

## Running & Building

### Run from source
```bat
pip install -r requirements.txt
python main.py          :: Launch GUI (or double-click run.bat)
python main.py --sync   :: Headless Export -> Scan -> Render
```

### Build Windows `.exe`
Requires Python 3.10+ (64-bit) with "Add Python to PATH" checked:
```bat
build.bat
```
Outputs `dist\Hairloom\Hairloom.exe` (keep next to `_internal\`) and `Hairloom_v2.1.2.zip`.

---

## Changelog

### v2.1.2 — Round-Trip Memory: Your Hides Are Remembered
- **Fixed "my gallery shrank after enabling the Override ESP":** the scanner previously dropped every hair whose Playable flag was cleared by an *enabled* `Hairloom_DisabledHairs.esp` — so a load order with ~1100 hidden hairs showed only the ~800 still-playable ones. Hairloom now recognizes its own Override ESPs in the load order (via the `Hairloom` author marker in the TES4 header) and keeps those hairs in the gallery.
- **Your previous session is remembered:** hairs found hidden by your Override ESP come back **already marked as hidden** in the gallery (imported into the active profile on load). Upgrading the tool, re-syncing, or moving to a new PC never restarts curation from scratch. Unmarking in the gallery then re-applying the ESP updates it as usual — and the generator always clones the *original* plugin records, never its own override clones, so regeneration stays lossless.
- **Technical notes:** `hdpt_export.tsv` gains an `is_hairloom_override` column (older TSVs still parse); hair objects in `hairs.js` gain an `esp_hidden` field; the sync log reports how many remembered hides were found.
- **Gallery scope is unchanged:** the gallery still lists exactly the hairs RaceMenu can offer — playable HDPTs — plus your Hairloom-hidden ones. Non-playable hair-type records (NPC-only hairs from NPC replacers, Extra Part building blocks) are not hair styles and stay excluded as always. The first 2.1.2 build had a string-parsing slip (`'0'` is truthy in Python) that briefly let those records inflate gallery counts; fixed with strict flag parsing and a regression test with a dedicated NPC-replacer fixture asserting exact gallery membership.

### v2.1.1 — Card Preview Fix & Persistent Batch Controls
- **Fixed "fused" card previews when marking:** Marked cards now always show the plain front view. Previously, the mark filter (`grayscale` + `opacity: 0.38`) re-composited the stacked back-view overlay mid-transition, momentarily showing front and back images blended together.
- **Persistent batch controls:** The bottom action bar now has **✂ Hide All Visible** and **↺ Restore All Visible** buttons in every mode and view — the same batch actions that previously only appeared inside the Quick Mark banner. They operate on exactly the hairs matching your current filters (search, gender, mod, view), respect Undo/Redo, and stay in sync with per-profile marks.

### v2.1.0 — Renderer Precision, Universal LO Compatibility & Atelier UI
- **Fixed 3D & Thumbnail Alignment:** Fixed vertex shader transform (`u_mvp * u_model * vec4(a_pos, 1.0)`) and NIF parent-to-child matrix composition order so multi-node meshes and offset Extra Parts align accurately instead of floating.
- **Real Skyrim Head Bust:** Replaced procedural shapes with Skyrim's actual `femalehead.nif` / `malehead.nif` loaded from `Skyrim - Meshes0.bsa` (or loose overrides), aligned 1:1 in native character skeleton coordinates and toggleable in Setup & the 3D viewer.
- **Proper Hairline Alpha Rendering:** Separated `NiAlphaProperty` pure alpha-blended hairlines (`alpha_blend` without `alpha_test`) from alpha-tested hair cards so translucent hairlines blend cleanly instead of rendering as opaque dark caps.
- **Universal Asset & Load-Order Coverage:**
  - `BsaIndex` now indexes **`Skyrim\Data\*.bsa`** (base game, DLCs, Creation Club) alongside mod staging BSAs with O(1) lookups and Vortex hardlink deduplication.
  - Scanner and texture loader also fall back to loose files in `Skyrim\Data\Meshes` and `Skyrim\Data\Textures`.
  - Added `HDPT.TNAM` → `TXST` (`TX00`) diffuse texture override support for recolored hairs sharing one NIF.
  - Added recursive `HNAM` Extra Parts walking for nested multi-part hair packs.
- **Plain ESP Default:** Override plugin defaults to a standard bottom-of-load-order `.esp` (with ESL / ESPFE 0-slot flagging available as an opt-in checkbox in Setup).
- **Artistic Atelier UI & Custom App Icon:** Redesigned Gallery & Qt chrome in an Obsidian & Spun Gold hair-atelier theme with a bespoke Hairloom emblem (`assets/hairloom.png` & multi-resolution `assets/hairloom.ico` embedded in `Hairloom.exe`). Removed unreliable SMP/Length tags for a cleaner card layout.

### v2.0.0 — Unified Workspace, Interactive 3D Viewer & Lossless ESP Engine
- **Lossless Full-Record Override ESP:** Clones the complete winning `HDPT` record (preserving `FULL`, `MODL`, `HNAM`, `TNAM`, `RNAM`, morphs, and remapping master FormIDs) and clears only the `Playable` bit (`0x01`) for maximum xEdit & save cleanliness.
- **True Skyrim SE/AE Load Order & Standalone MO2 Support:** Handles implicit base masters (`Skyrim.esm`, `Update.esm`, DLCs, `Skyrim.ccc`), skips disabled plugins in `plugins.txt`, allocates true ESL (`FE 000–FE FFF`) slots, detects active MO2 profiles, and resolves MO2 `modlist.txt` priorities + `overwrite/`.
- **Unified Workspace & One-Click Sync:** Consolidated the 6-tab workflow into **Gallery / Sync & Logs / Setup** with a top-bar **Sync Load Order** button, live streaming thumbnails, and a native `QWebChannel` **Apply Override ESP** bridge (replacing the browser download workaround).
- **Interactive 360° WebGL 3D Inspector:** Drag-to-orbit, scroll-to-zoom, hover-to-flip back view, and live hair color tint swatches.
- **Keyboard Triage, Profiles & Stable Keys:** Added `←/→/X/F/Space` triage, `Ctrl+Z`/`Ctrl+Y` Undo/Redo, per-character curation profiles saved to `hairloom_state.json`, and permanent `origin_plugin::origin_local_id` keys so saved marks never shift when mods are added or removed.

### v0.7.1 — Stability & Standalone Packaging
- Fixed worker-thread Qt widget crash on Windows during Scan/Render by routing logs through queued Qt signals.
- Fully removed external xEdit/SSEEdit dependencies in favor of the built-in ESP reader and generator.

### v0.7.0 — Built-in Renderer & MO2 Staging
- Added pure-Python NIF parser, OpenGL 3.3 thumbnail renderer, DDS GPU texture loader, and BSA v104/v105 reader with LZ4 block decompression.
- Added in-process scanning/rendering and PyInstaller single-folder Windows `.exe` packaging.

---

## License

MIT License.
