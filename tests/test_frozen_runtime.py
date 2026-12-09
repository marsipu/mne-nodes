import json
import subprocess
import sys

import pytest

from mne_nodes.__main__ import run_python_command


def test_python_commands_run_like_interpreter(monkeypatch, capsys):
    """Helper processes of libraries start the executable as Python."""
    monkeypatch.setattr(sys, "argv", list(sys.argv))
    with pytest.raises(SystemExit):
        run_python_command(
            ["exe", "-B", "-S", "-I", "-c", "import sys; print(sys.argv)", "x"]
        )
    assert capsys.readouterr().out.strip() == str(["-c", "x"])
    with pytest.raises(SystemExit):
        run_python_command(["exe", "-m", "json.tool", "--help"])
    assert "json.tool" in capsys.readouterr().out
    # Arguments of the application are left to its own parser.
    run_python_command(["exe", "--run-script", "pipeline.py", "-c", "x"])


def test_generated_script_dispatch_preserves_arguments(tmp_path):
    script = tmp_path / "pipeline.py"
    script.write_text(
        "import json, sys\nprint(json.dumps(sys.argv[1:]))\n", encoding="utf-8"
    )
    arguments = ["--subject", "01"]
    result = subprocess.run(
        [sys.executable, "-m", "mne_nodes", "--run-script", str(script), *arguments],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.strip() == json.dumps(arguments)

    # Errors exit with a traceback instead of the executable's blocking dialog.
    script.write_text("raise RuntimeError('pipeline failed')\n", encoding="utf-8")
    result = subprocess.run(
        [sys.executable, "-m", "mne_nodes", "--run-script", str(script)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1
    assert "RuntimeError: pipeline failed" in result.stderr
