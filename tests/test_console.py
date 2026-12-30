import sys
import time
import traceback
from contextlib import suppress
from io import StringIO
from pathlib import Path

import tqdm
from qtpy.QtCore import QProcess, Qt, QTimer
from qtpy.QtWidgets import QApplication
from rich.console import Console
from rich.progress import Progress

from mne_nodes.backend.execution import Process
from mne_nodes.logger import logger
from tests._test_utils import create_console


def test_console_dock_processes(main_window, qtbot, monkeypatch):
    """Starting a process opens the dock and reuses consoles of finished runs."""
    dock = main_window.console_dock

    def test_process(**kwargs):
        return Process(**{**kwargs, "self_destruct": False})

    monkeypatch.setattr("mne_nodes.gui.console.Process", test_process)
    main_window.show()
    dock.hide()
    with qtbot.waitSignal(dock.process_started, timeout=5000):
        dock.start_process(sys.executable, ["-c", "pass"])
    assert dock.isVisible()
    assert dock.tab_widget.count() == 1
    process = dock.processes[0]
    qtbot.waitUntil(
        lambda: process.state() == QProcess.ProcessState.NotRunning, timeout=5000
    )
    assert process.exitCode() == 0

    opened = []
    monkeypatch.setattr(
        "mne_nodes.gui.console.QDesktopServices.openUrl",
        lambda url: opened.append(Path(url.toLocalFile())) or True,
    )
    # A finished run's console is reused, a running one's is not.
    code = (
        "import os; os.environ['MNE_NODES_GUI_CONSOLE'] = '1'\n"
        "from mne_nodes.backend.run_status import RunStatus\n"
        "status = RunStatus(); status.begin('recordings', 3, 1, 2)\n"
        "from mne_nodes.backend.run_status import send_output\n"
        "send_output(1, 'sub-02', 'live output\\n')\n"
        "from mne_nodes.backend.run_status import send_report\n"
        f"send_report({{'path': {__file__!r}, 'open': True}})\n"
        "status.start('sub-00'); status.finish('sub-00', memory=2**30)\n"
        "from mne_nodes.backend.run_errors import RunErrors\n"
        "errors = RunErrors(True)\n"
        "errors.skip('sub-01', 'save', 'save', errors.fail('sub-01', 'filter', "
        "'filter', 'broken', 'Traceback\\nbroken'))\n"
        "status.start('sub-01_eeg.fif', process=1); print('second', flush=True); input()"
    )
    second = dock.start_process(sys.executable, ["-c", code])
    assert dock.processes == [second]
    assert dock.tab_widget.count() == 1
    qtbot.waitUntil(lambda: "second" in second.console.toPlainText(), timeout=20000)
    # The status of a run is shown below its output instead of in it.
    view = dock.tab_widget.widget(0)
    status_bar = view.status_bar
    assert status_bar.label.text().startswith("2 of 3 recordings")
    assert "\x1e" not in second.console.toPlainText()
    # Its report opens in the default browser.
    assert opened == [Path(__file__)]
    # Its errors are listed in an overview, with their traceback.
    assert [entry["step"] for entry in status_bar.errors] == ["filter", "save"]
    status_bar.show_errors()
    dialog = status_bar._errors_dialog
    reasons = list(dialog.errors.table.dataframe["Reason"])
    assert reasons == ["broken", "filter failed"]
    assert dialog.errors.details.toPlainText() == "Traceback\nbroken"
    dialog.close()
    assert "recordings" not in second.console.toPlainText()
    # The output of a parallel process is shown in a window of its own.
    status_bar.output_requested.emit(1)
    output = view._outputs[1]
    qtbot.waitUntil(lambda: "live" in output.console.toPlainText())
    output.close()
    assert "live output" not in second.console.toPlainText()
    third = dock.start_process(sys.executable, ["-c", "pass"])
    assert dock.processes == [second, third]
    assert dock.tab_widget.count() == 2
    qtbot.waitUntil(
        lambda: third.state() == QProcess.ProcessState.NotRunning, timeout=5000
    )
    # Stopping a run, with the processes it started, shows its overview.
    monkeypatch.setattr("mne_nodes.gui.console.ask_user", lambda *_, **__: True)
    assert view.pages.currentWidget() is not view.overview
    status_bar.stop_button.click()
    qtbot.waitUntil(lambda: view.pages.currentWidget() is view.overview, timeout=5000)
    assert view.overview.title.text() == "Stopped after 2 of 3 recordings"
    results = view.overview.table.dataframe
    assert list(results["Recording or group"]) == ["sub-00", "sub-01_eeg.fif"]
    assert list(results["Result"]) == ["Done", "Stopped"]
    assert not view.is_running
    # A run that sent no status keeps its console, which tells what happened.
    other = dock.tab_widget.widget(1)
    assert other.pages.currentWidget() is not other.overview
    dock._close_process(1)
    dock._close_process(0)
    assert dock.tab_widget.count() == 0


def test_console_stream(qtbot):
    """Bytes and text reach the console; massive output does not crash it."""

    with create_console(qtbot, main_std=False) as console:
        console.push_stdout(b"Hello from bytes\n")
        console.push_stdout("and text\n")
        console.push_stderr(b"and Error from bytes\n")
        console.push_stderr("and Error text!\n")
        qtbot.waitUntil(lambda: "and Error text!" in console.toPlainText())
        text = console.toPlainText()
        assert "Hello from bytes" in text
        assert "and text" in text
        assert "and Error from bytes" in text
        assert "and Error text!" in text

        output = StringIO()
        rich_console = Console(file=output, force_terminal=True)
        rich_console.print("[bold green]Rich output[/bold green]")
        console.push_stdout(output.getvalue())
        console.push_stdout(b"\x1b[3")
        console.push_stdout(b"2mSplit \xc3")
        console.push_stderr("Independent stream\n")
        console.push_stdout(b"\xa9 ANSI\x1b[0m\n")
        console.push_stdout("\x1b]8;id=1;https://example.com")
        console.push_stdout("\x1b")
        console.push_stdout("\\Link\x1b]8;;\x1b\\\n")
        console.push_stdout("\rCRLF progress 100%\r")
        console.push_stdout("\n")
        console.push_stdout("<b>literal &lt; & text</b>\n  indented\n")
        qtbot.waitUntil(lambda: "indented" in console.toPlainText())
        text = console.toPlainText()
        assert "Rich output" in text
        assert "Split Independent stream\né ANSI" in text
        assert "<b>literal &lt; & text</b>" in text
        assert "Link\n" in text
        assert "https://example.com" not in text
        assert "CRLF progress 100%\n" in text
        assert "\x1b" not in text

        console.push_stdout("\x1b[31mPrior red\n\r\x1b[0m10%\r100% reset-state\n")
        qtbot.waitUntil(lambda: "100% reset-state" in console.toPlainText())
        assert console.stream_worker._ansi_decoders["stdout"].style.color is None

        console.push_stdout("Initial 0%")
        qtbot.waitUntil(lambda: "Initial 0%" in console.toPlainText())
        console.push_stdout("\rFinal 100%\n")
        qtbot.waitUntil(lambda: "Final 100%" in console.toPlainText())
        text = console.toPlainText()
        assert "Initial 0%" not in text
        assert text.count("Final 100%") == 1

        ticks = []
        timer = QTimer(console)
        timer.timeout.connect(lambda: ticks.append(True))
        timer.start(10)
        large_chunk = "\x1b[32m" + "X" * 10000 + "\x1b[0m"
        for _ in range(50):
            console.push_stdout(large_chunk + "\n")
        console.push_stdout("Burst complete\n")
        qtbot.waitUntil(
            lambda: "Burst complete" in console.toPlainText(), timeout=10000
        )
        timer.stop()
        assert ticks
        assert console.toPlainText().count("X") == 500000
        assert console.stream_worker._dropped_count == 0

        # A closed worker ends and never emits again, so its signals can go.
        worker = console.stream_worker
        worker.close(timeout=1)
        assert worker._done.is_set()
        console.push_stdout("After close\n")
        qtbot.wait(100)
        assert "After close" not in console.toPlainText()


def test_console_copy(qtbot, settings):
    """Text can be selected and copied, but not edited, while output arrives."""
    clipboard = QApplication.clipboard()
    with create_console(qtbot, main_std=False) as console:
        console.resize(400, 200)
        console.show()
        console.push_stdout("".join(f"line {i}\n" for i in range(50)) + "last")
        qtbot.waitUntil(lambda: "last" in console.toPlainText())
        scroll_bar = console.verticalScrollBar()
        assert scroll_bar.value() == scroll_bar.maximum() > 0

        # New output neither extends, clears nor scrolls away the selection.
        point = console.cursorRect(console._end_cursor()).center()
        qtbot.mouseDClick(console.viewport(), Qt.MouseButton.LeftButton, pos=point)
        assert console.textCursor().selectedText() == "last"
        position = scroll_bar.value()
        console.push_stdout(" one\nmore\n10%\r20%")
        qtbot.waitUntil(lambda: "20%" in console.toPlainText())
        assert scroll_bar.value() == position
        qtbot.keyClick(console, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
        assert clipboard.text() == "last"
        # Nor does it scroll back to a selection at the end.
        console.selectAll()
        scroll_bar.triggerAction(scroll_bar.SliderAction.SliderToMinimum)
        console.push_stdout("\nabove")
        qtbot.waitUntil(lambda: "above" in console.toPlainText())
        assert scroll_bar.value() == 0
        scroll_bar.triggerAction(scroll_bar.SliderAction.SliderToMaximum)
        text = console.toPlainText()
        qtbot.keyClicks(console, "typed")
        qtbot.keyClick(console, Qt.Key.Key_Delete)
        assert console.toPlainText() == text

        # Without a selection, the output is followed unless scrolled up.
        qtbot.mouseClick(console.viewport(), Qt.MouseButton.LeftButton)
        console.push_stdout("\nfollowed\n")
        qtbot.waitUntil(lambda: "followed" in console.toPlainText())
        assert scroll_bar.value() == scroll_bar.maximum()
        scroll_bar.triggerAction(scroll_bar.SliderAction.SliderToMinimum)
        console.push_stdout("end\n")
        qtbot.waitUntil(lambda: "end" in console.toPlainText())
        assert scroll_bar.value() == 0

        settings.set("console_copy_lines", 2)
        console.copy_button.click()
        assert clipboard.text() == "followed\nend"


def test_formatting(qtbot, monkeypatch, settings):
    # Simplified expected test to account for platform differences
    expected_text = [
        "Test1",
        "20/20",
        "Traceback (most recent call last):",
        "in test_formatting",
        "raise RuntimeError",
        "RuntimeError: Test-Error",
        "Test2",
    ]
    with create_console(qtbot) as console:
        print("Test1")
        for i in tqdm.tqdm(range(20), desc="Progress"):
            time.sleep(0.1)
        try:
            raise RuntimeError("Test-Error")
        except RuntimeError:
            traceback.print_exc()
        print("Test2")
        # Check console content
        qtbot.wait(100)
        text = console.toPlainText()
        for actual, expected in zip(text.splitlines(), expected_text):
            assert expected in actual, f"Expected '{expected}', got '{actual}'"
        logger.warning("Pipeline progress: [literal markup] <file> & data")
        qtbot.waitUntil(lambda: "Pipeline progress:" in console.toPlainText())
        assert "[literal markup] <file> & data" in console.toPlainText()
        log_text = settings.get("log_file_path").read_text(encoding="utf-8")
        assert "[WARNING] Pipeline progress:" in log_text
        assert "\x1b" not in log_text

        monkeypatch.setenv("TERM", "xterm-256color")
        output = StringIO()
        with Progress(
            console=Console(file=output, force_terminal=True, width=80),
            auto_refresh=False,
            redirect_stdout=False,
            redirect_stderr=False,
        ) as progress:
            task = progress.add_task("Rich pipeline", total=2)
            progress.update(task, advance=1, refresh=True)
            progress.update(task, advance=1, refresh=True)
        ansi = output.getvalue()
        for start in range(0, len(ansi), 23):
            console.push_stdout(ansi[start : start + 23])
        console.push_stdout("After Rich progress\n")
        qtbot.waitUntil(lambda: "After Rich progress" in console.toPlainText())
        text = console.toPlainText()
        assert text.count("Rich pipeline") == 1
        assert "100%" in text
        assert "\x1b" not in text


def test_process_formatting(qtbot):
    """Progress bars and tracebacks of a real process reach the console."""

    with create_console(qtbot, main_std=False) as console:
        test_file = Path(__file__).parent / "_test_process.py"
        expected_text = [
            "Test1",
            "10/10",
            "Traceback (most recent call last):",
            "raise RuntimeError",
            "RuntimeError: Test-Error",
            "Test2",
        ]
        process = Process(console=console, self_destruct=False)
        with qtbot.waitSignal(process.allFinished, timeout=30000):
            process.start(sys.executable, [str(test_file)])
        # Output is converted in a worker; give it time to reach the widget.
        with suppress(qtbot.TimeoutError):
            qtbot.waitUntil(
                lambda: all(e in console.toPlainText() for e in expected_text),
                timeout=5000,
            )
        actual = console.toPlainText()
        for expected in expected_text:
            assert expected in actual, f"Expected '{expected}' not in '{actual}'"
