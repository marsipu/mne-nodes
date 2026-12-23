import argparse
import multiprocessing
import os
import re
import runpy
import sys
import traceback
from importlib.metadata import version

import mne_nodes

# Interpreter flags that libraries pass before "-c" or "-m", such as "-B -S -I".
_INTERPRETER_FLAG = re.compile(r"-[bBdEIOqsSuv]+|-W.+")


def _open_missing_streams() -> None:
    """Prepare the output streams of scripts and helper processes.

    Without a console, output goes to the null device, because some libraries
    need output streams (e.g. faulthandler in joblib's workers). The executable
    ignores ``PYTHONIOENCODING``, which MNE-Nodes sets for pipeline runs, so it
    is applied here.
    """
    encoding, _, errors = os.environ.get("PYTHONIOENCODING", "").partition(":")
    for name in ("stdout", "stderr"):
        stream = getattr(sys, name)
        if stream is None:
            setattr(sys, name, open(os.devnull, "w", encoding="utf-8"))  # noqa: SIM115
        elif (encoding or errors) and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding=encoding or None, errors=errors or None)


def run_python_command(argv: list[str]) -> None:
    """Run ``-c`` and ``-m`` commands like the Python interpreter.

    Libraries such as joblib start helper processes with ``sys.executable``,
    which is the application itself in the standalone build. Returns if
    ``argv`` is no such command, otherwise runs it and exits.
    """
    if len(argv) == 3 and argv[1] == "--multiprocessing-fork" and "=" not in argv[2]:
        # Worker of joblib's process pool on Windows. joblib omits the parent's
        # process ID in executables, but the worker needs it to open its pipe.
        from joblib.externals.loky.backend.popen_loky_win32 import main

        _open_missing_streams()
        main(int(argv[2]), parent_pid=os.getppid())

    args = argv[1:]
    while args and (_INTERPRETER_FLAG.fullmatch(args[0]) or args[0] == "-X"):
        args = args[2:] if args[0] == "-X" else args[1:]
    if len(args) < 2 or args[0] not in ("-c", "-m"):
        return
    option, target, *rest = args
    _open_missing_streams()
    if option == "-c":
        sys.argv = ["-c", *rest]
        # Same as "python -c"; the application already runs scripts it is given.
        exec(compile(target, "<string>", "exec"), {"__name__": "__main__"})  # noqa: S102
    else:
        sys.argv = [target, *rest]
        runpy.run_module(target, run_name="__main__", alter_sys=True)
    sys.exit()


def main() -> None:
    if getattr(sys, "frozen", False):
        try:
            run_python_command(sys.argv)
        except Exception:  # noqa: BLE001
            # Unhandled, the windowed executable would open a blocking dialog.
            # Helper processes may have no console to print to.
            if sys.stderr is not None:
                traceback.print_exc()
            sys.exit(1)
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
        _open_missing_streams()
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

    # Import only what the splash screen needs. The rest is imported while it shows.
    from mne_nodes.backend.streams import init_streams
    from mne_nodes.gui.gui_theme import set_app_font_size, set_app_theme
    from mne_nodes.gui.splash_screen import SplashScreen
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

    set_app_theme()
    set_app_font_size()
    # The progress of each step reflects how long the steps before it take.
    splash = SplashScreen(version("mne-nodes"))
    splash.show()
    splash.show_step("Loading pandas...", 0.02)
    import pandas  # noqa: F401

    splash.show_step("Loading MNE-Python...", 0.3)
    import mne  # noqa: F401

    from mne_nodes.backend.exception_handling import UncaughtHook, get_exception_tuple
    from mne_nodes.gui.dialogs import ErrorDialog

    if mne_nodes.debug_mode():
        logger.info("Debug-Mode is activated")
    else:
        qt_exception_hook = UncaughtHook()
        sys.excepthook = qt_exception_hook.exception_hook

    splash.show_step("Loading the pipeline engine...", 0.36)
    from mne_nodes.backend.controller import Controller

    splash.show_step("Loading the user interface...", 0.42)
    from mne_nodes.gui.main_window import MainWindow

    splash.show_step("Loading plugins and the pipeline...", 0.5)
    controller = Controller()
    splash.show_step("Opening the main window...", 0.85)
    main_window = MainWindow(controller)
    splash.close()
    splash.deleteLater()
    # Shows its own errors, which would otherwise close the application here.
    main_window.initialize_welcome_tour()
    try:
        controller.ensure_ready()
        main_window.finalize_controller_setup()
    except Exception:  # noqa: BLE001
        # Missing paths can be fixed from the menus instead.
        ErrorDialog(get_exception_tuple(), main_window, "Setup is incomplete").exec()

    timer = QTimer()
    timer.timeout.connect(lambda: None)
    timer.start(500)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
