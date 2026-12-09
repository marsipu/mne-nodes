import argparse
import multiprocessing
import runpy
import sys
import traceback
from importlib.metadata import version

import mne_nodes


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
        if not cli_args.run_script:
            parser.error("--run-script requires a script path")
        script_path, *script_args = cli_args.run_script
        sys.argv = [script_path, *script_args]
        try:
            runpy.run_path(script_path, run_name="__main__")
        except Exception:  # noqa: BLE001
            # Show the error in the console. Unhandled, the windowed executable
            # would open a blocking error dialog instead of exiting.
            traceback.print_exc()
            sys.exit(1)
        return

    mne_nodes.gui_mode = not cli_args.nogui

    import qtpy
    from qtpy.QtCore import Qt, QTimer
    from qtpy.QtWidgets import QApplication

    from mne_nodes.backend.controller import Controller
    from mne_nodes.backend.exception_handling import UncaughtHook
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
