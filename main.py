"""
Hairloom 2.0 — Standalone desktop application for curating Skyrim SE/AE hair mods.

Entry point. Run with:
    python main.py             # Launch desktop GUI
    python main.py --sync      # Headless Export -> Scan -> Render
    python main.py --export    # Headless Export HDPT
    python main.py --scan      # Headless Scan staging
    python main.py --render    # Headless Render thumbnails
"""

import sys
import os
import atexit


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


_console_safe()

if getattr(sys, 'frozen', False):
    APP_DIR = os.path.dirname(sys.executable)
else:
    APP_DIR = os.path.dirname(os.path.abspath(__file__))

os.chdir(APP_DIR)
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)


def _deploy_bundled_assets():
    """Copy (and upgrade if newer!) read-only gallery files from PyInstaller's
    _internal bundle into APP_DIR so upgrading Hairloom.exe always ships the
    latest gallery UI without overwriting user data (hairs.js/thumbnails)."""
    if not getattr(sys, 'frozen', False):
        return
    import shutil
    src = getattr(sys, '_MEIPASS', None) or os.path.join(
        os.path.dirname(sys.executable), '_internal')
    for rel in ('index.html', 'app.js', 'styles.css',
                os.path.join('assets', 'hairloom.png'),
                os.path.join('assets', 'hairloom.ico')):
        s = os.path.join(src, rel)
        d = os.path.join(APP_DIR, rel)
        if not os.path.isfile(s):
            continue
        try:
            os.makedirs(os.path.dirname(d), exist_ok=True)
            need_copy = (not os.path.isfile(d)) or (
                os.path.getsize(s) != os.path.getsize(d)
                or os.path.getmtime(s) > os.path.getmtime(d)
            )
            if need_copy:
                shutil.copy2(s, d)
        except OSError:
            pass


_deploy_bundled_assets()


def _cli():
    """Handle headless CLI flags BEFORE starting the GUI event loop."""
    args = [a for a in sys.argv[1:] if a.startswith('--')]
    if not args:
        return None

    _console_safe()
    import io

    class _Tee(io.TextIOBase):
        def __init__(self, *streams):
            self._streams = [s for s in streams if s]
        def write(self, s):
            for st in self._streams:
                try:
                    st.write(s)
                except Exception:
                    pass
            return len(s)
        def flush(self):
            for st in self._streams:
                try:
                    st.flush()
                except Exception:
                    pass

    log_path = os.path.join(APP_DIR, 'hairloom_cli.log')
    log_f = open(log_path, 'w', encoding='utf-8', errors='replace')
    sys.stdout = _Tee(sys.stdout if sys.stdout and sys.stdout.isatty() else None, log_f)
    sys.stderr = _Tee(sys.stderr if sys.stderr and sys.stderr.isatty() else None, log_f)
    atexit.register(lambda: log_f.close())

    from PySide6.QtWidgets import QApplication
    _app = QApplication.instance() or QApplication(sys.argv)

    run_export = '--export' in args or '--sync' in args
    run_scan = '--scan' in args or '--sync' in args
    run_render = '--render' in args or '--sync' in args
    force_render = '--force' in args

    if run_export:
        from hair_sorter import esp_reader, dependencies, config
        cfg = config.load_config()
        staging, manager = config.active_staging(cfg)
        data_folder = cfg['paths'].get('skyrim_data') or dependencies.find_skyrim_data()
        plugins_txt = esp_reader.find_plugins_txt(cfg)
        out = os.path.join(APP_DIR, 'hdpt_export.tsv')
        result = esp_reader.export_hdpt(
            data_folder, plugins_txt, out,
            progress_callback=print,
            staging_folder=staging, manager=manager,
            mo2_profile=cfg.get('mo2_profile'),
        )
        if not result['success']:
            print('export: FAILED:', result['errors'])
            return 1
        print(f"export: OK ({result['total_records']} records, "
              f"{result['total_plugins']} plugins)")

    if run_scan:
        import scan_hairs
        rest = [a for a in sys.argv[1:] if not a.startswith('--')]
        res = scan_hairs.run_scan(
            app_dir=APP_DIR,
            staging_folder=rest[0] if rest else None,
            log=print,
        )
        if not res.get('success'):
            print('scan: FAILED:', res.get('error'))
            return 1

    if run_render:
        import render_builtin
        out = render_builtin.run(APP_DIR, force=force_render)
        if out.get('error') or (out.get('total') and not out.get('ok')):
            print('render: FAILED:', out)
            return 1
        print(f"render: OK ({out.get('ok', 0)} thumbnails)")

    if run_export or run_scan or run_render:
        return 0
    return None


def main():
    cli_code = _cli()
    if cli_code is not None:
        sys.exit(cli_code)

    from PySide6.QtWidgets import QApplication
    from PySide6.QtGui import QPalette, QColor, QIcon
    from hair_sorter.main_window import MainWindow
    from hair_sorter import config

    app = QApplication(sys.argv)
    app.setApplicationName("Hairloom")
    app.setOrganizationName("Hairloom")
    app.setApplicationDisplayName(f"Hairloom {config.APP_VERSION}")

    for icon_rel in (os.path.join('assets', 'hairloom.ico'),
                     os.path.join('assets', 'hairloom.png')):
        ip = os.path.join(APP_DIR, icon_rel)
        if os.path.isfile(ip):
            app.setWindowIcon(QIcon(ip))
            break

    app.setStyle("Fusion")
    palette = QPalette()
    palette.setColor(QPalette.Window, QColor(14, 14, 19))
    palette.setColor(QPalette.WindowText, QColor(241, 237, 228))
    palette.setColor(QPalette.Base, QColor(24, 24, 33))
    palette.setColor(QPalette.AlternateBase, QColor(32, 33, 44))
    palette.setColor(QPalette.Text, QColor(241, 237, 228))
    palette.setColor(QPalette.Button, QColor(30, 31, 41))
    palette.setColor(QPalette.ButtonText, QColor(241, 237, 228))
    palette.setColor(QPalette.Highlight, QColor(229, 164, 69))
    palette.setColor(QPalette.HighlightedText, QColor(18, 14, 8))
    palette.setColor(QPalette.Disabled, QPalette.ButtonText, QColor(115, 112, 126))
    app.setPalette(palette)

    window = MainWindow(APP_DIR)
    window.show()
    sys.exit(app.exec())


if __name__ == '__main__':
    main()
