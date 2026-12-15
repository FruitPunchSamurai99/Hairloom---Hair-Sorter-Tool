"""
Hairloom 2.0 — Main Desktop Window
===================================

Unified, streamlined workspace:
  - Gallery      : Main visual browser + keyboard triage + 360° WebGL 3D viewer
                   + one-click Apply Override ESP (via QWebChannel)
  - Sync & Logs  : One-click "Sync Load Order" (Export -> Scan -> Render) with
                   live progress + streaming thumbnails, plus individual steps
  - Setup        : Mod manager, MO2 profile selector, paths, render & ESP options

All heavy operations run on background QThreads with thread-safe Qt signals.
"""

import os
import sys
import json
import subprocess

from PySide6.QtWidgets import (
    QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QPushButton,
    QLabel, QStackedWidget, QSplitter, QFileDialog, QGroupBox,
    QFormLayout, QLineEdit, QMessageBox, QProgressBar, QTextEdit,
    QComboBox, QCheckBox, QScrollArea
)
from PySide6.QtCore import Qt, Signal, Slot, QThread, QObject, QUrl
from PySide6.QtGui import QDesktopServices, QPixmap, QIcon

from . import config
from . import dependencies
from . import esp_reader
from . import esp_generator


STAGES = [
    ('gallery', 'Gallery',     'Browse, triage, preview in 3D, and apply Override ESP'),
    ('sync',    'Sync & Logs', 'One-click Export → Scan → Render with live progress'),
    ('setup',   'Setup',       'Mod manager, MO2 profile, render & ESP preferences'),
]


# =====================================================================
# Background Pipeline Worker (Export / Scan / Render / Full Sync)
# =====================================================================

class _PipelineWorker(QThread):
    log_line = Signal(str)
    stage_changed = Signal(str)
    progress_changed = Signal(int, int, str)  # current, total, label
    hair_rendered = Signal(str)               # JSON dict of newly rendered hair
    scan_completed = Signal()                 # triggers gallery reload
    finished_result = Signal(dict)

    def __init__(self, app_dir, mode='sync', force_render=False):
        super().__init__()
        self.app_dir = app_dir
        self.mode = mode  # 'sync' | 'export' | 'scan' | 'render'
        self.force_render = force_render
        self._cancelled = False

    def cancel(self):
        self._cancelled = True

    def _keep_going(self):
        return not self._cancelled

    def _emit_log(self, msg):
        self.log_line.emit(str(msg))

    def run(self):
        cfg = config.load_config()
        staging, manager = config.active_staging(cfg)
        mo2_profile = cfg.get('mo2_profile')
        data_folder = cfg['paths'].get('skyrim_data') or dependencies.find_skyrim_data()

        summary = {'success': True, 'mode': self.mode, 'steps': {}}

        # --- Step 1: Export HDPT ---
        if self.mode in ('sync', 'export'):
            self.stage_changed.emit('Exporting HDPT records from plugins...')
            if not data_folder or not os.path.isdir(data_folder):
                summary['success'] = False
                summary['error'] = 'Skyrim Data folder not found. Set it in Setup.'
                self._emit_log(f"ERROR: {summary['error']}")
                self.finished_result.emit(summary)
                return

            plugins_txt = esp_reader.find_plugins_txt(cfg)
            if not plugins_txt:
                summary['success'] = False
                summary['error'] = 'Could not locate plugins.txt (check Setup / MO2 profile).'
                self._emit_log(f"ERROR: {summary['error']}")
                self.finished_result.emit(summary)
                return

            self._emit_log(f"Data folder : {data_folder}")
            self._emit_log(f"plugins.txt : {plugins_txt}")
            if manager == 'mo2':
                prof = dependencies.detect_mo2_active_profile(staging, preferred=mo2_profile)
                self._emit_log(f"MO2 profile : {prof or '(auto)'}")
            self._emit_log("")

            tsv_out = os.path.join(self.app_dir, 'hdpt_export.tsv')
            res = esp_reader.export_hdpt(
                data_folder, plugins_txt, tsv_out,
                progress_callback=self._emit_log,
                staging_folder=staging,
                manager=manager,
                mo2_profile=mo2_profile,
                keep_going=self._keep_going,
            )
            summary['steps']['export'] = res
            if not res.get('success'):
                summary['success'] = False
                summary['error'] = '; '.join(res.get('errors') or ['Export failed'])
                self.finished_result.emit(summary)
                return

        if not self._keep_going():
            summary['success'] = False
            summary['error'] = 'Cancelled by user'
            self.finished_result.emit(summary)
            return

        # --- Step 2: Scan Staging ---
        if self.mode in ('sync', 'scan'):
            self.stage_changed.emit('Scanning staging folder & resolving meshes...')
            if not staging or not os.path.isdir(staging):
                summary['success'] = False
                summary['error'] = 'Mod manager staging folder not set. Configure it in Setup.'
                self._emit_log(f"ERROR: {summary['error']}")
                self.finished_result.emit(summary)
                return

            sys.path.insert(0, self.app_dir)
            import scan_hairs
            res = scan_hairs.run_scan(
                app_dir=self.app_dir,
                staging_folder=staging,
                data_folder=data_folder,
                manager=manager,
                mo2_profile=mo2_profile,
                log=self._emit_log,
            )
            summary['steps']['scan'] = {
                k: v for k, v in res.items() if k != 'hairs'
            }
            if not res.get('success'):
                summary['success'] = False
                summary['error'] = res.get('error') or 'Scan failed'
                self.finished_result.emit(summary)
                return
            self.scan_completed.emit()

        if not self._keep_going():
            summary['success'] = False
            summary['error'] = 'Cancelled by user'
            self.finished_result.emit(summary)
            return

        # --- Step 3: Render Thumbnails ---
        if self.mode in ('sync', 'render'):
            self.stage_changed.emit('Rendering studio thumbnails on GPU...')
            sys.path.insert(0, self.app_dir)
            import render_builtin
            res = render_builtin.run(
                app_dir=self.app_dir,
                log=self._emit_log,
                keep_going=self._keep_going,
                force=self.force_render,
                on_progress=lambda cur, tot, nm: self.progress_changed.emit(cur, tot, nm),
                on_hair_done=lambda info: self.hair_rendered.emit(json.dumps(info)),
            )
            summary['steps']['render'] = res
            if res.get('error'):
                summary['success'] = False
                summary['error'] = res['error']
            self.scan_completed.emit()

        self.finished_result.emit(summary)


# =====================================================================
# QWebChannel Bridge (Gallery JS <-> Python Backend)
# =====================================================================

class HairloomBridge(QObject):
    """Direct two-way JS<->Python bridge for the embedded Gallery."""

    # Pushed from Python -> JS
    thumbUpdated = Signal(str)    # JSON {key, id, thumbnail, thumbnail_back, length, ...}
    syncStatus = Signal(str)      # JSON {running, stage, current, total, label}
    dataReloaded = Signal()       # tells JS to reload / refresh

    def __init__(self, app_dir, main_window):
        super().__init__()
        self.app_dir = app_dir
        self._win = main_window
        self._bsa_index = None
        self._tex_index = None
        self._head_busts = None
        self._mesh_cache_key = None

    def _state_path(self):
        return os.path.join(self.app_dir, 'hairloom_state.json')

    @Slot(result=str)
    def getAppInfo(self):
        cfg = config.load_config()
        staging, mgr = config.active_staging(cfg)
        return json.dumps({
            'version': config.APP_VERSION,
            'manager': mgr,
            'staging_ok': bool(staging),
            'esl_flag': bool(cfg.get('output', {}).get('esl_flag', False)),
            'auto_deploy': bool(cfg.get('output', {}).get('auto_deploy', True)),
            'esp_filename': cfg.get('output', {}).get('esp_filename', 'Hairloom_DisabledHairs.esp'),
        })

    @Slot(result=str)
    def loadUserState(self):
        """Load persisted marks, favorites, and curation profiles from disk."""
        p = self._state_path()
        if os.path.isfile(p):
            try:
                with open(p, 'r', encoding='utf-8') as f:
                    return f.read()
            except OSError:
                pass
        return ''

    @Slot(str, result=bool)
    def saveUserState(self, state_json):
        """Persist marks, favorites, and curation profiles safely on disk."""
        try:
            with open(self._state_path(), 'w', encoding='utf-8') as f:
                f.write(state_json)
            return True
        except OSError:
            return False

    @Slot(str, result=str)
    def applyOverrideEsp(self, marked_json):
        """One-click Apply: build lossless NPC-safe ESL Override ESP and
        optionally deploy directly to MO2 / Skyrim Data."""
        try:
            marked_hairs = json.loads(marked_json)
        except Exception as e:
            return json.dumps({'success': False, 'errors': [f'Invalid payload: {e}']})

        if not marked_hairs:
            return json.dumps({'success': False, 'errors': ['No hairs marked to hide.']})

        # Save marked_hairs.json as a transparent audit trail
        marked_path = os.path.join(self.app_dir, 'marked_hairs.json')
        try:
            with open(marked_path, 'w', encoding='utf-8') as f:
                json.dump(marked_hairs, f, indent=2)
        except OSError:
            pass

        cfg = config.load_config()
        out_cfg = cfg.get('output', {})
        esl_flag = bool(out_cfg.get('esl_flag', False))
        auto_deploy = bool(out_cfg.get('auto_deploy', True))
        esp_name = out_cfg.get('esp_filename') or 'Hairloom_DisabledHairs.esp'
        if not esp_name.lower().endswith('.esp'):
            esp_name += '.esp'

        staging, manager = config.active_staging(cfg)
        data_folder = cfg['paths'].get('skyrim_data') or dependencies.find_skyrim_data()
        tsv_path = os.path.join(self.app_dir, 'hdpt_export.tsv')
        output_path = os.path.join(self.app_dir, esp_name)

        logs = []
        res = esp_generator.generate_override_esp(
            marked_hairs, tsv_path, output_path,
            progress_callback=logs.append,
            esl_flag=esl_flag,
            data_folder=data_folder,
            staging_folder=staging,
            manager=manager,
            mo2_profile=cfg.get('mo2_profile'),
        )

        deployed_path = None
        deploy_note = ''
        if res.get('success') and auto_deploy:
            ok_dep, deployed_path, deploy_note = esp_generator.deploy_override_esp(
                output_path, cfg
            )
            res['deployed'] = ok_dep
            res['deployed_path'] = deployed_path
            res['deploy_note'] = deploy_note
        else:
            res['deployed'] = False
            res['deployed_path'] = None
            res['deploy_note'] = (
                f"Saved to {output_path}. Copy to Skyrim Data or install as a mod."
            )

        res['logs'] = logs
        # Also mirror the log to the Sync & Logs panel
        for ln in logs:
            self._win.sync_panel.append_log(ln)
        if deploy_note:
            self._win.sync_panel.append_log(deploy_note)
        return json.dumps(res)

    @Slot(str, result=str)
    def getHairMesh(self, hair_json):
        """Extract 3D NIF geometry + diffuse texture + real Skyrim head bust
        for the Gallery's real-time 360° WebGL Inspector."""
        try:
            hair = json.loads(hair_json)
        except Exception as e:
            return json.dumps({'ok': False, 'error': str(e)})

        cfg = config.load_config()
        staging, manager = config.active_staging(cfg)
        mo2_profile = cfg.get('mo2_profile')
        data_folder = cfg['paths'].get('skyrim_data') or dependencies.find_skyrim_data()
        cache_key = (staging, data_folder, manager, mo2_profile)

        if cache_key != self._mesh_cache_key:
            from .bsa_reader import BsaIndex
            from .nif_renderer import TextureIndex
            from .head_bust import HeadBustCache
            extra_roots = [data_folder] if (data_folder and os.path.isdir(data_folder)) else []
            self._bsa_index = BsaIndex(staging or [], extra_roots=extra_roots, quiet=True)
            self._tex_index = TextureIndex(
                staging, self._bsa_index, data_folder=data_folder,
                manager=manager, mo2_profile=mo2_profile,
            )
            self._head_busts = HeadBustCache(
                staging_root=staging,
                data_folder=data_folder,
                bsa_index=self._bsa_index,
            )
            self._mesh_cache_key = cache_key

        try:
            from . import mesh_bridge
            payload = mesh_bridge.extract_hair_mesh_payload(
                hair, staging, self._bsa_index, self._tex_index,
                head_busts=self._head_busts,
            )
            return json.dumps(payload)
        except Exception as e:
            return json.dumps({'ok': False, 'error': f'{type(e).__name__}: {e}'})

    @Slot(bool)
    def startSync(self, force_render=False):
        self._win.start_pipeline('sync', force_render=force_render)

    @Slot()
    def stopSync(self):
        self._win.stop_pipeline()

    @Slot()
    def openSetup(self):
        self._win.switch_stage('setup')

    @Slot(str)
    def openFolder(self, path):
        target = path if (path and os.path.isdir(path)) else (
            os.path.dirname(path) if path and os.path.isfile(path) else self.app_dir
        )
        if os.path.isdir(target):
            QDesktopServices.openUrl(QUrl.fromLocalFile(target))


# =====================================================================
# Setup Panel
# =====================================================================

class SetupPanel(QWidget):
    """Configures mod manager, MO2 profile, paths, render & ESP options."""

    paths_changed = Signal()

    def __init__(self, app_dir):
        super().__init__()
        self.app_dir = app_dir
        self.cfg = config.load_config()
        self._build_ui()
        self._refresh()

    def _build_ui(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        inner = QWidget()
        layout = QVBoxLayout(inner)
        layout.setContentsMargins(24, 20, 24, 24)
        layout.setSpacing(14)

        title = QLabel(f"Setup — Hairloom v{config.APP_VERSION}")
        title.setStyleSheet("font-size: 20px; font-weight: bold;")
        layout.addWidget(title)

        info = QLabel(
            "Hairloom reads your Skyrim SE/AE plugins, BSAs, NIF meshes, and DDS "
            "textures natively. Pick your mod manager below, verify paths, then "
            "click 'Sync Load Order' in the top bar."
        )
        info.setWordWrap(True)
        info.setStyleSheet("color: #aaa;")
        layout.addWidget(info)

        # --- Mod Manager & MO2 Profile ---
        mgr_group = QGroupBox("Mod Manager")
        mgr_layout = QFormLayout(mgr_group)

        self.manager_combo = QComboBox()
        self.manager_combo.addItem("Auto-detect / Not chosen", None)
        self.manager_combo.addItem("Vortex", 'vortex')
        self.manager_combo.addItem("Mod Organizer 2 (MO2)", 'mo2')
        idx = self.manager_combo.findData(self.cfg.get('manager'))
        self.manager_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.manager_combo.currentIndexChanged.connect(self._manager_changed)
        mgr_layout.addRow("Active manager:", self.manager_combo)

        self.profile_combo = QComboBox()
        self.profile_combo.currentIndexChanged.connect(self._profile_changed)
        mgr_layout.addRow("MO2 profile:", self.profile_combo)

        self.mgr_note = QLabel()
        self.mgr_note.setWordWrap(True)
        self.mgr_note.setStyleSheet("color: #888; font-size: 11px;")
        mgr_layout.addRow(self.mgr_note)
        layout.addWidget(mgr_group)

        # --- Paths ---
        paths_group = QGroupBox("Folders (auto-detected — override if needed)")
        paths_form = QFormLayout(paths_group)
        self.path_inputs = {}
        for key, label in (
            ('vortex_staging', 'Vortex Staging:'),
            ('mo2_staging', 'MO2 mods folder:'),
            ('skyrim_data', 'Skyrim Data:'),
        ):
            row = QHBoxLayout()
            inp = QLineEdit(self.cfg['paths'].get(key) or '')
            inp.editingFinished.connect(self._save_paths)
            btn = QPushButton("Browse...")
            btn.clicked.connect(lambda _c, k=key, i=inp: self._browse(k, i))
            row.addWidget(inp, 1)
            row.addWidget(btn)
            paths_form.addRow(label, row)
            self.path_inputs[key] = inp
        layout.addWidget(paths_group)

        # --- Render Quality ---
        ren_group = QGroupBox("Studio Renderer Settings")
        ren_form = QFormLayout(ren_group)
        rcfg = self.cfg.get('render', {})

        self.chk_bust = QCheckBox(
            "Show Skyrim head bust (loads real femalehead.nif / malehead.nif from Skyrim)"
        )
        self.chk_bust.setChecked(bool(rcfg.get('show_head_bust', True)))
        self.chk_bust.toggled.connect(self._save_options)
        ren_form.addRow(self.chk_bust)

        self.chk_back = QCheckBox("Render back-3/4 view too (flip on hover in Gallery)")
        self.chk_back.setChecked(bool(rcfg.get('render_back_view', True)))
        self.chk_back.toggled.connect(self._save_options)
        ren_form.addRow(self.chk_back)

        self.size_combo = QComboBox()
        for sz in (256, 320, 384):
            self.size_combo.addItem(f"{sz} × {sz} px", sz)
        sidx = self.size_combo.findData(int(rcfg.get('size', 320)))
        self.size_combo.setCurrentIndex(sidx if sidx >= 0 else 1)
        self.size_combo.currentIndexChanged.connect(self._save_options)
        ren_form.addRow("Thumbnail size:", self.size_combo)
        layout.addWidget(ren_group)

        # --- Override ESP Output ---
        esp_group = QGroupBox("Override ESP Output")
        esp_form = QFormLayout(esp_group)
        ocfg = self.cfg.get('output', {})

        self.chk_esl = QCheckBox(
            "Optional: flag Override ESP as ESL / ESPFE (0 slots; leave unchecked for a standard bottom-of-LO ESP)"
        )
        self.chk_esl.setChecked(bool(ocfg.get('esl_flag', False)))
        self.chk_esl.toggled.connect(self._save_options)
        esp_form.addRow(self.chk_esl)

        self.chk_deploy = QCheckBox(
            "Auto-deploy directly to MO2 ('Hairloom Override' mod) or Skyrim Data"
        )
        self.chk_deploy.setChecked(bool(ocfg.get('auto_deploy', True)))
        self.chk_deploy.toggled.connect(self._save_options)
        esp_form.addRow(self.chk_deploy)

        self.esp_name_input = QLineEdit(
            ocfg.get('esp_filename') or 'Hairloom_DisabledHairs.esp'
        )
        self.esp_name_input.editingFinished.connect(self._save_options)
        esp_form.addRow("Plugin filename:", self.esp_name_input)
        layout.addWidget(esp_group)

        # --- Detected status ---
        self.dep_group = QGroupBox("Detected Status")
        self.dep_layout = QVBoxLayout(self.dep_group)
        layout.addWidget(self.dep_group)

        refresh_btn = QPushButton("Re-detect Folders & Profiles")
        refresh_btn.clicked.connect(self._refresh)
        layout.addWidget(refresh_btn)
        layout.addStretch()

        scroll.setWidget(inner)
        outer.addWidget(scroll)

    def _manager_changed(self):
        self.cfg['manager'] = self.manager_combo.currentData()
        config.save_config(self.cfg)
        self._refresh()
        self.paths_changed.emit()

    def _profile_changed(self):
        if self.profile_combo.signalsBlocked():
            return
        self.cfg['mo2_profile'] = self.profile_combo.currentData()
        config.save_config(self.cfg)
        self.paths_changed.emit()

    def _save_options(self):
        self.cfg['render'] = {
            'size': int(self.size_combo.currentData() or 320),
            'show_head_bust': self.chk_bust.isChecked(),
            'render_back_view': self.chk_back.isChecked(),
            'msaa_samples': 4,
        }
        name = self.esp_name_input.text().strip() or 'Hairloom_DisabledHairs.esp'
        if not name.lower().endswith('.esp'):
            name += '.esp'
        self.cfg['output'] = {
            'esl_flag': self.chk_esl.isChecked(),
            'auto_deploy': self.chk_deploy.isChecked(),
            'esp_filename': name,
        }
        config.save_config(self.cfg)

    def _browse(self, key, inp):
        path = QFileDialog.getExistingDirectory(
            self, f"Select {key} folder", inp.text() or "C:\\"
        )
        if path:
            inp.setText(path)
            self._save_paths()

    def _save_paths(self):
        for key, inp in self.path_inputs.items():
            self.cfg['paths'][key] = inp.text().strip() or None
        config.save_config(self.cfg)
        self._refresh()
        self.paths_changed.emit()

    def _refresh(self):
        while self.dep_layout.count():
            item = self.dep_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        results = dependencies.check_all(preferred_mo2_profile=self.cfg.get('mo2_profile'))
        # Auto-fill empty inputs when detected
        changed = False
        for key in ('vortex_staging', 'mo2_staging', 'skyrim_data'):
            user_path = self.cfg['paths'].get(key)
            if user_path:
                results[key]['path'] = user_path
                results[key]['found'] = os.path.isdir(user_path)
            elif results[key].get('found'):
                self.cfg['paths'][key] = results[key]['path']
                self.path_inputs[key].setText(results[key]['path'])
                changed = True
        if changed:
            config.save_config(self.cfg)

        # Populate MO2 profiles dropdown
        mo2_path = results['mo2_staging'].get('path')
        profiles = dependencies.list_mo2_profiles(mo2_path) if mo2_path else []
        active_prof = dependencies.detect_mo2_active_profile(
            mo2_path, preferred=self.cfg.get('mo2_profile')
        ) if mo2_path else None
        self.profile_combo.blockSignals(True)
        self.profile_combo.clear()
        self.profile_combo.addItem(
            f"Auto ({active_prof})" if active_prof else "Auto-detect", None
        )
        for p in profiles:
            self.profile_combo.addItem(p, p)
        pidx = self.profile_combo.findData(self.cfg.get('mo2_profile'))
        self.profile_combo.setCurrentIndex(pidx if pidx >= 0 else 0)
        self.profile_combo.setEnabled(bool(profiles))
        self.profile_combo.blockSignals(False)

        labels = {
            'vortex_staging': 'Vortex Staging Folder',
            'mo2_staging': 'MO2 mods folder',
            'skyrim_data': 'Skyrim Special Edition Data',
        }
        for key, text in labels.items():
            r = results[key]
            found = r.get('found', False)
            row = QLabel(
                f"<b style='color:{'#34d399' if found else '#f87171'}'>"
                f"{'✓' if found else '✗'}</b> &nbsp;<b>{text}</b><br>"
                f"<span style='color:#888; font-size:11px;'>"
                f"{r.get('path') or 'Not found'}</span>"
            )
            row.setWordWrap(True)
            self.dep_layout.addWidget(row)

        staging, mgr = config.active_staging(self.cfg)
        if staging:
            self.mgr_note.setText(f"Active staging ({(mgr or '').upper()}): {staging}")
            self.mgr_note.setStyleSheet("color: #34d399; font-size: 11px;")
        else:
            self.mgr_note.setText("Select Vortex or MO2 and verify its staging folder below.")
            self.mgr_note.setStyleSheet("color: #f87171; font-size: 11px;")


# =====================================================================
# Sync & Logs Panel
# =====================================================================

class SyncPanel(QWidget):
    """Unified Sync & diagnostic log console (Export -> Scan -> Render)."""

    def __init__(self, main_window):
        super().__init__()
        self._win = main_window
        self._build_ui()

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(12)

        title = QLabel("Sync & Activity Log")
        title.setStyleSheet("font-size: 20px; font-weight: bold;")
        layout.addWidget(title)

        desc = QLabel(
            "One click runs Export HDPT → Scan Staging (MO2 priority-aware) → "
            "Studio GPU Render. Existing thumbnails are automatically skipped so "
            "re-syncing after installing a new hair pack only renders the new hairs!"
        )
        desc.setWordWrap(True)
        desc.setStyleSheet("color: #aaa;")
        layout.addWidget(desc)

        btn_row = QHBoxLayout()
        self.sync_btn = QPushButton("▶  Sync Load Order (All Steps)")
        self.sync_btn.setMinimumHeight(40)
        self.sync_btn.setStyleSheet(
            "QPushButton { background: qlineargradient(x1:0, y1:0, x2:1, y2:1, "
            "stop:0 #ebb04d, stop:1 #c97f21); color: #141008; font-weight: bold; "
            "padding: 0 18px; border-radius: 6px; border: 1px solid #f4c878; }"
            "QPushButton:hover { background: qlineargradient(x1:0, y1:0, x2:1, y2:1, "
            "stop:0 #f6c66d, stop:1 #da8e2b); }"
            "QPushButton:disabled { background: #2c2d3a; color: #777; border-color: #3a3b4a; }"
        )
        self.sync_btn.clicked.connect(lambda: self._win.start_pipeline('sync', False))

        self.rerender_btn = QPushButton("Re-render All Thumbnails")
        self.rerender_btn.setMinimumHeight(40)
        self.rerender_btn.clicked.connect(lambda: self._win.start_pipeline('render', True))

        self.export_only_btn = QPushButton("Export Only")
        self.export_only_btn.setMinimumHeight(40)
        self.export_only_btn.clicked.connect(lambda: self._win.start_pipeline('export', False))

        self.scan_only_btn = QPushButton("Scan Only")
        self.scan_only_btn.setMinimumHeight(40)
        self.scan_only_btn.clicked.connect(lambda: self._win.start_pipeline('scan', False))

        self.stop_btn = QPushButton("Stop")
        self.stop_btn.setMinimumHeight(40)
        self.stop_btn.setEnabled(False)
        self.stop_btn.clicked.connect(self._win.stop_pipeline)

        btn_row.addWidget(self.sync_btn, 2)
        btn_row.addWidget(self.rerender_btn)
        btn_row.addWidget(self.export_only_btn)
        btn_row.addWidget(self.scan_only_btn)
        btn_row.addWidget(self.stop_btn)
        layout.addLayout(btn_row)

        self.progress = QProgressBar()
        self.progress.setVisible(False)
        layout.addWidget(self.progress)

        self.status_lbl = QLabel("Ready")
        self.status_lbl.setStyleSheet("color: #888;")
        layout.addWidget(self.status_lbl)

        self.log = QTextEdit()
        self.log.setReadOnly(True)
        self.log.setStyleSheet(
            "QTextEdit { background: #141518; color: #d1d5db; "
            "font-family: Consolas, Menlo, monospace; font-size: 11px; "
            "border: 1px solid #2e3038; border-radius: 5px; padding: 8px; }"
        )
        layout.addWidget(self.log, 1)

    def set_running(self, running):
        for b in (self.sync_btn, self.rerender_btn, self.export_only_btn, self.scan_only_btn):
            b.setEnabled(not running)
        self.stop_btn.setEnabled(running)
        self.progress.setVisible(running)
        if running:
            self.progress.setRange(0, 0)

    def append_log(self, text):
        self.log.append(text)


# =====================================================================
# Gallery Panel (QtWebEngine + QWebChannel)
# =====================================================================

class GalleryPanel(QWidget):
    """Embeds the modern web gallery with live QWebChannel integration."""

    def __init__(self, app_dir, bridge):
        super().__init__()
        self.app_dir = app_dir
        self.bridge = bridge
        self._hairs_js_mtime = 0.0
        self._channel = None
        self._build_ui()

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        try:
            from PySide6.QtWebEngineWidgets import QWebEngineView
            from PySide6.QtWebChannel import QWebChannel
            self.webview = QWebEngineView()
            self._channel = QWebChannel(self.webview.page())
            self._channel.registerObject('hairloom', self.bridge)
            self.webview.page().setWebChannel(self._channel)
            layout.addWidget(self.webview, 1)

            try:
                self.webview.page().profile().downloadRequested.connect(
                    self._handle_download
                )
            except Exception:
                pass
        except ImportError:
            self.webview = None
            fb = QWidget()
            fl = QVBoxLayout(fb)
            fl.setContentsMargins(24, 24, 24, 24)
            msg = QLabel(
                "<h3>Gallery requires QtWebEngine</h3>"
                "<p>Open <code>index.html</code> in your browser instead.</p>"
            )
            msg.setWordWrap(True)
            btn = QPushButton("Open Gallery in Browser")
            btn.clicked.connect(self._open_in_browser)
            fl.addWidget(msg)
            fl.addWidget(btn)
            fl.addStretch()
            layout.addWidget(fb, 1)

        self._load()

    def _open_in_browser(self):
        index_path = os.path.join(self.app_dir, 'index.html')
        if os.path.isfile(index_path):
            QDesktopServices.openUrl(QUrl.fromLocalFile(index_path))

    def _load(self):
        if self.webview is None:
            return
        index_path = os.path.join(self.app_dir, 'index.html')
        if os.path.isfile(index_path):
            self.webview.setUrl(QUrl.fromLocalFile(index_path))
        else:
            self.webview.setHtml(
                "<h2>Gallery not found</h2>"
                "<p>index.html should be in the Hairloom folder.</p>"
            )
        self._hairs_js_mtime = self._data_mtime()

    def _data_mtime(self):
        latest = 0.0
        for name in ('hairs.js', 'hairs.json'):
            p = os.path.join(self.app_dir, name)
            try:
                if os.path.isfile(p):
                    latest = max(latest, os.path.getmtime(p))
            except OSError:
                pass
        return latest

    def force_reload(self):
        if self.webview is None:
            return
        try:
            from PySide6.QtWebEngineCore import QWebEnginePage
            act = self.webview.page().action(
                QWebEnginePage.WebAction.ReloadAndBypassCache
            )
            if act and act.isEnabled():
                act.trigger()
                self._hairs_js_mtime = self._data_mtime()
                return
        except Exception:
            pass
        self._load()

    def refresh_if_stale(self):
        if self._data_mtime() > self._hairs_js_mtime:
            self.force_reload()

    def _handle_download(self, download):
        try:
            download.setDownloadDirectory(self.app_dir)
            download.accept()
        except Exception:
            try:
                download.accept()
            except Exception:
                pass


# =====================================================================
# Main Window
# =====================================================================

class MainWindow(QMainWindow):
    """Unified Hairloom 2.0 desktop window."""

    def __init__(self, app_dir):
        super().__init__()
        self.app_dir = app_dir
        self.worker = None
        self.setWindowTitle(f"Hairloom {config.APP_VERSION}")
        self.resize(1380, 860)
        self.setMinimumSize(1024, 640)

        self.bridge = HairloomBridge(self.app_dir, self)
        self._build_ui()
        self._check_first_run()

    def _build_ui(self):
        root = QWidget()
        root_layout = QVBoxLayout(root)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        # --- Top Global Action Bar (Obsidian & Spun Gold Atelier Chrome) ---
        topbar = QWidget()
        topbar.setFixedHeight(52)
        topbar.setStyleSheet(
            "background: #121218; border-bottom: 1px solid #2b2c39;"
        )
        tb = QHBoxLayout(topbar)
        tb.setContentsMargins(16, 6, 16, 6)
        tb.setSpacing(10)

        icon_png = os.path.join(self.app_dir, 'assets', 'hairloom.png')
        if os.path.isfile(icon_png):
            logo_img = QLabel()
            logo_img.setPixmap(QPixmap(icon_png).scaled(
                30, 30, Qt.KeepAspectRatio, Qt.SmoothTransformation
            ))
            logo_img.setStyleSheet("border: none; background: transparent;")
            tb.addWidget(logo_img)

        brand = QLabel(
            f"<span style='font-family: Palatino Linotype, Georgia, serif; "
            f"font-size: 16px; font-weight: bold; letter-spacing: 1.5px; "
            f"color: #f4c878;'>HAIRLOOM</span>"
            f"&nbsp;&nbsp;<span style='color:#9690a0; font-size:11px;'>v{config.APP_VERSION}</span>"
        )
        brand.setStyleSheet("border: none; background: transparent;")
        tb.addWidget(brand)
        tb.addSpacing(12)

        self.top_sync_btn = QPushButton("⟳  Sync Load Order")
        self.top_sync_btn.setStyleSheet(
            "QPushButton { background: qlineargradient(x1:0, y1:0, x2:1, y2:1, "
            "stop:0 #ebb04d, stop:1 #c97f21); color: #141008; font-weight: 700; "
            "padding: 6px 15px; border-radius: 6px; border: 1px solid #f4c878; }"
            "QPushButton:hover { background: qlineargradient(x1:0, y1:0, x2:1, y2:1, "
            "stop:0 #f6c66d, stop:1 #da8e2b); }"
            "QPushButton:disabled { background: #2c2d3a; color: #777; border: 1px solid #3a3b4a; }"
        )
        self.top_sync_btn.clicked.connect(lambda: self.start_pipeline('sync', False))
        tb.addWidget(self.top_sync_btn)

        self.top_stop_btn = QPushButton("Stop")
        self.top_stop_btn.setVisible(False)
        self.top_stop_btn.setStyleSheet(
            "QPushButton { background: #e05263; color: white; font-weight: 600; "
            "padding: 6px 13px; border-radius: 6px; border: none; }"
        )
        self.top_stop_btn.clicked.connect(self.stop_pipeline)
        tb.addWidget(self.top_stop_btn)

        self.top_progress = QProgressBar()
        self.top_progress.setFixedWidth(185)
        self.top_progress.setFixedHeight(14)
        self.top_progress.setStyleSheet(
            "QProgressBar { background: #1d1e28; border: 1px solid #2e3040; "
            "border-radius: 7px; text-align: center; color: #f1ede4; font-size: 10px; }"
            "QProgressBar::chunk { background: qlineargradient(x1:0, y1:0, x2:1, y2:0, "
            "stop:0 #c97f21, stop:1 #f4c878); border-radius: 6px; }"
        )
        self.top_progress.setVisible(False)
        tb.addWidget(self.top_progress)

        self.top_status = QLabel("Ready")
        self.top_status.setStyleSheet("color: #9690a0; font-size: 12px; border: none; background: transparent;")
        tb.addWidget(self.top_status, 1)

        root_layout.addWidget(topbar)

        # --- Body: Compact Atelier Sidebar + Stacked Panels ---
        splitter = QSplitter(Qt.Horizontal)

        sidebar = QWidget()
        sidebar.setFixedWidth(172)
        sidebar.setStyleSheet(
            "QWidget { background: #14141b; }"
            "QPushButton { text-align: left; padding: 13px 18px; "
            "border: none; border-radius: 0; color: #9690a0; font-size: 13px; }"
            "QPushButton:checked { background: #1e1f2a; color: #f4c878; "
            "font-weight: 600; border-left: 3px solid #e5a445; }"
            "QPushButton:hover:!checked { background: #1a1b24; color: #f1ede4; }"
        )
        sb = QVBoxLayout(sidebar)
        sb.setContentsMargins(0, 8, 0, 8)
        sb.setSpacing(2)

        self.sidebar_buttons = {}
        for sid, label, desc in STAGES:
            btn = QPushButton(label)
            btn.setCheckable(True)
            btn.setToolTip(desc)
            btn.clicked.connect(lambda _c, s=sid: self.switch_stage(s))
            self.sidebar_buttons[sid] = btn
            sb.addWidget(btn)
        sb.addStretch()
        splitter.addWidget(sidebar)

        self.stack = QStackedWidget()
        self.gallery_panel = GalleryPanel(self.app_dir, self.bridge)
        self.sync_panel = SyncPanel(self)
        self.setup_panel = SetupPanel(self.app_dir)

        self.panels = {
            'gallery': self.gallery_panel,
            'sync':    self.sync_panel,
            'setup':   self.setup_panel,
        }
        for sid, _, _ in STAGES:
            self.stack.addWidget(self.panels[sid])

        splitter.addWidget(self.stack)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        root_layout.addWidget(splitter, 1)

        self.setCentralWidget(root)

        # Start in Gallery if we already have data or staging configured
        cfg = config.load_config()
        staging, _ = config.active_staging(cfg)
        if os.path.isfile(os.path.join(self.app_dir, 'hairs.js')) or staging:
            self.switch_stage('gallery')
        else:
            self.switch_stage('setup')

    def switch_stage(self, stage_id):
        for sid, btn in self.sidebar_buttons.items():
            btn.setChecked(sid == stage_id)
        self.stack.setCurrentWidget(self.panels[stage_id])
        if stage_id == 'gallery':
            self.gallery_panel.refresh_if_stale()

    def start_pipeline(self, mode='sync', force_render=False):
        if self.worker and self.worker.isRunning():
            return
        self.sync_panel.log.clear()
        self.sync_panel.set_running(True)
        self.top_sync_btn.setEnabled(False)
        self.top_stop_btn.setVisible(True)
        self.top_progress.setVisible(True)
        self.top_progress.setRange(0, 0)
        self.top_status.setText("Starting sync...")
        self.top_status.setStyleSheet("color: #f59e0b; font-size: 12px; border: none;")

        self.worker = _PipelineWorker(self.app_dir, mode=mode, force_render=force_render)
        self.worker.log_line.connect(self.sync_panel.append_log)
        self.worker.stage_changed.connect(self._on_stage_changed)
        self.worker.progress_changed.connect(self._on_progress)
        self.worker.hair_rendered.connect(self.bridge.thumbUpdated.emit)
        self.worker.scan_completed.connect(self.gallery_panel.force_reload)
        self.worker.finished_result.connect(self._on_pipeline_finished)
        self.worker.start()

    def stop_pipeline(self):
        if self.worker and self.worker.isRunning():
            self.worker.cancel()
            self.top_status.setText("Stopping after current hair...")
            self.sync_panel.append_log("\n[Stop requested...]")

    def _on_stage_changed(self, text):
        self.top_status.setText(text)
        self.sync_panel.status_lbl.setText(text)
        self.bridge.syncStatus.emit(json.dumps({
            'running': True, 'stage': text, 'current': 0, 'total': 0
        }))

    def _on_progress(self, cur, total, label):
        if total > 0:
            self.top_progress.setRange(0, total)
            self.top_progress.setValue(cur)
            self.sync_panel.progress.setRange(0, total)
            self.sync_panel.progress.setValue(cur)
            pct = int((cur / total) * 100)
            msg = f"Rendering {cur}/{total} ({pct}%) — {label}"
            self.top_status.setText(msg)
            self.sync_panel.status_lbl.setText(msg)
            self.bridge.syncStatus.emit(json.dumps({
                'running': True, 'stage': 'Rendering',
                'current': cur, 'total': total, 'label': label,
            }))

    def _on_pipeline_finished(self, summary):
        self.sync_panel.set_running(False)
        self.top_sync_btn.setEnabled(True)
        self.top_stop_btn.setVisible(False)
        self.top_progress.setVisible(False)

        if summary.get('success'):
            steps = summary.get('steps', {})
            ren = steps.get('render', {})
            sc = steps.get('scan', {})
            msg = "Sync complete"
            if ren.get('ok'):
                msg = f"Sync complete — {ren['ok']} thumbnails ready"
            elif sc.get('total_hairs'):
                msg = f"Scan complete — {sc['total_hairs']} hairs indexed"
            self.top_status.setText(msg)
            self.top_status.setStyleSheet("color: #34d399; font-size: 12px; border: none;")
            self.sync_panel.status_lbl.setText(msg)
            self.sync_panel.status_lbl.setStyleSheet("color: #34d399;")
        else:
            err = summary.get('error', 'Failed')
            self.top_status.setText(f"Error: {err}")
            self.top_status.setStyleSheet("color: #f87171; font-size: 12px; border: none;")
            self.sync_panel.status_lbl.setText(f"Error: {err}")
            self.sync_panel.status_lbl.setStyleSheet("color: #f87171;")

        self.bridge.syncStatus.emit(json.dumps({
            'running': False, 'success': bool(summary.get('success')),
            'error': summary.get('error'),
        }))

    def _check_first_run(self):
        cfg = config.load_config()
        if not cfg.get('first_run_seen'):
            cfg['first_run_seen'] = True
            config.save_config(cfg)
            staging, _ = config.active_staging(cfg)
            if not staging:
                QMessageBox.information(
                    self, f"Welcome to Hairloom {config.APP_VERSION}",
                    "Pick your mod manager (Vortex or MO2) in Setup, verify your "
                    "Skyrim Data folder, then click 'Sync Load Order' in the top bar.\n\n"
                    "When you're done marking hairs in the Gallery, click "
                    "'Apply Override ESP' — Hairloom writes a clean, full-record "
                    "override plugin (clearing only the Playable flag) and can "
                    "auto-deploy it for you."
                )
