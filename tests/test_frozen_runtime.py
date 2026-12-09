import json
import subprocess
import sys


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
