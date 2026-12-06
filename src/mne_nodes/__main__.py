import argparse
import multiprocessing
import os
import runpy
import sys
from importlib.metadata import version

import mne_nodes


def _restore_child_streams() -> None:
    """Reconnect PyInstaller's hidden-console streams to the child process pipes."""
    if sys.stdout is not None and sys.stderr is not None:
        return

    if sys.platform == "win32":
        import ctypes
        import msvcrt

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GetStdHandle.argtypes = [ctypes.c_ulong]
        kernel32.GetStdHandle.restype = ctypes.c_void_p
        invalid_handle = ctypes.c_void_p(-1).value
        handles = (
            ("stdout", kernel32.GetStdHandle(ctypes.c_ulong(-11).value)),
            ("stderr", kernel32.GetStdHandle(ctypes.c_ulong(-12).value)),
        )
        for name, handle in handles:
            if getattr(sys, name) is not None:
                continue
            if handle not in (None, 0, invalid_handle):
                descriptor = msvcrt.open_osfhandle(handle, os.O_WRONLY | os.O_TEXT)
                setattr(
                    sys, name, os.fdopen(descriptor, "w", encoding="utf-8", buffering=1)
                )
        return

    for name, handle in (("stdout", 1), ("stderr", 2)):
        if getattr(sys, name) is not None:
            continue
        try:
            descriptor = os.dup(handle)
        except OSError:
            continue
        else:
            setattr(
                sys, name, os.fdopen(descriptor, "w", encoding="utf-8", buffering=1)
            )


def main() -> None:
    multiprocessing.freeze_support()
    parser = argparse.ArgumentParser(
        prog="MNE-Nodes", description="A GUI with Nodes for MNE-Python"
    )
    parser.add_argument(
        "--nogui", "-n", action="store_true", help="Run headless without GUI"
    )
    parser.add_argument(
        "--run-script", metavar="PATH", nargs=argparse.REMAINDER, help=argparse.SUPPRESS
    )
    parser.add_argument(
        "--version", action="version", version=f"MNE-Nodes {version('mne-nodes')}"
    )
    cli_args = parser.parse_args(sys.argv[1:])

    if cli_args.run_script is not None:
        _restore_child_streams()
        if not cli_args.run_script:
            parser.error("--run-script requires a script path")
        from mne_nodes.backend.plugin_runtime import activate_plugin_packages

        activate_plugin_packages()
        script_path, *script_args = cli_args.run_script
        sys.argv = [script_path, *script_args]
        runpy.run_path(script_path, run_name="__main__")
        return

    mne_nodes.gui_mode = not cli_args.nogui

    import qtpy
    from qtpy.QtCore import Qt, QTimer
    from qtpy.QtWidgets import QApplication

    from mne_nodes.backend.controller import Controller
    from mne_nodes.backend.exception_handling import UncaughtHook
    from mne_nodes.backend.plugin_runtime import activate_plugin_packages
    from mne_nodes.backend.streams import init_streams
    from mne_nodes.gui.gui_theme import set_app_font_size, set_app_theme
    from mne_nodes.logger import init_logging, logger

    app_name = "mne-nodes"
    app = QApplication.instance()
    if app is None:
        app = QApplication(sys.argv)
    app.setApplicationName(app_name)
    app.setOrganizationName("marsipu")
    app.setOrganizationDomain("https://github.com/marsipu/mne-nodes")
    app.setQuitOnLastWindowClosed(True)

    if mne_nodes.islin:
        app.setAttribute(Qt.ApplicationAttribute.AA_DontUseNativeDialogs, True)

    activate_plugin_packages()
    init_streams()
    init_logging(mne_nodes.debug_mode())
    logger.info("Starting MNE-Nodes...")
    logger.info(f"Using {qtpy.API_NAME} {qtpy.QT_VERSION}")

    if mne_nodes.debug_mode():
        logger.info("Debug-Mode is activated")
    else:
        qt_exception_hook = UncaughtHook()
        sys.excepthook = qt_exception_hook.exception_hook

    set_app_theme()
    set_app_font_size()
    controller = Controller()

    from mne_nodes.gui.main_window import MainWindow

    main_window = MainWindow(controller)
    if not controller.initialize_welcome_tour():
        controller.ensure_ready()
        main_window.finalize_controller_setup()

    timer = QTimer()
    timer.timeout.connect(lambda: None)
    timer.start(500)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
