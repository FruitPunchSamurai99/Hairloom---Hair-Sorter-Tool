"""
Hairloom 2.0 configuration management.

Stores and loads settings from a JSON file in the user's app data folder.
On Windows (frozen .exe): %APPDATA%\\Hairloom\\config.json
On dev: next to main.py
"""

import os
import sys
import json
from datetime import datetime

APP_VERSION = '2.1.2'


def _config_dir():
    """Where to store the config file."""
    if getattr(sys, 'frozen', False):
        base = os.environ.get('APPDATA', os.path.expanduser('~'))
        return os.path.join(base, 'Hairloom')
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def config_path():
    return os.path.join(_config_dir(), 'config.json')


def default_config():
    """Default settings on first run."""
    return {
        'version': APP_VERSION,
        'created_at': datetime.now().isoformat(),
        'first_run_seen': False,
        # Active mod manager: 'vortex' | 'mo2' | None
        'manager': None,
        # Optional explicit MO2 profile name (None = auto-detect active)
        'mo2_profile': None,
        'paths': {
            'vortex_staging': None,   # Vortex mod staging folder
            'mo2_staging': None,      # MO2 'mods' folder
            'skyrim_data': None,      # Skyrim Special Edition/Data
        },
        'render': {
            'size': 320,              # thumbnail resolution (px)
            'show_head_bust': True,   # draw neutral mannequin head bust
            'render_back_view': True, # also render back-3/4 view for hover
            'msaa_samples': 4,        # MSAA samples (auto-falls back to 0)
        },
        'output': {
            'esl_flag': False,        # plain ESP by default (stays at bottom of LO); opt-in ESL
            'auto_deploy': True,      # auto-copy into MO2 mods/ or Skyrim Data
            'esp_filename': 'Hairloom_DisabledHairs.esp',
        },
        'last_workflow_stage': None,
    }


def load_config():
    """Load config from disk, or return defaults if missing/corrupt.
    Smoothly upgrades 0.7.x configs while preserving user paths."""
    path = config_path()
    if not os.path.isfile(path):
        cfg = default_config()
        save_config(cfg)
        return cfg
    try:
        with open(path, 'r', encoding='utf-8') as f:
            cfg = json.load(f)
    except Exception:
        cfg = default_config()
        save_config(cfg)
        return cfg

    template = default_config()
    out = {}
    for key, dval in template.items():
        if isinstance(dval, dict):
            merged = dict(dval)
            old = cfg.get(key) if isinstance(cfg.get(key), dict) else {}
            for k in merged:
                if k in old and old[k] is not None:
                    merged[k] = old[k]
            out[key] = merged
        else:
            out[key] = cfg[key] if key in cfg else dval

    # Keep current app version stamped on upgrade
    out['version'] = APP_VERSION
    return out


def save_config(cfg):
    """Save config to disk."""
    path = config_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(cfg, f, indent=2)


def update_path(key, value):
    """Update a single path in the config and save."""
    cfg = load_config()
    cfg['paths'][key] = value
    save_config(cfg)
    return cfg


def set_manager(name):
    """Set the active mod manager ('vortex' | 'mo2' | None)."""
    if name not in ('vortex', 'mo2', None):
        raise ValueError(f"unknown manager: {name!r}")
    cfg = load_config()
    cfg['manager'] = name
    save_config(cfg)
    return cfg


def active_staging(cfg=None):
    """Staging folder of the ACTIVE manager (or sensible fallback).

    Returns (path, manager_name) — (None, None) if nothing usable.
    """
    if cfg is None:
        cfg = load_config()
    paths = cfg.get('paths', {}) or {}
    manager = cfg.get('manager')
    if manager == 'vortex':
        p = paths.get('vortex_staging')
        return (p if p and os.path.isdir(p) else None, 'vortex')
    if manager == 'mo2':
        p = paths.get('mo2_staging')
        return (p if p and os.path.isdir(p) else None, 'mo2')
    v = paths.get('vortex_staging')
    m = paths.get('mo2_staging')
    if v and os.path.isdir(v):
        return v, 'vortex'
    if m and os.path.isdir(m):
        return m, 'mo2'
    return None, None
