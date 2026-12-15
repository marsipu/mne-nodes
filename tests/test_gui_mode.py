"""Test-mode isolation and explicit GUI routing opt-in."""

from unittest.mock import Mock

import pytest

import mne_nodes
from mne_nodes.backend.io import load_json
from mne_nodes.gui.dialogs import user_interaction


@pytest.mark.parametrize(
    "expected", [False, pytest.param(True, marks=pytest.mark.gui_mode)]
)
def test_marker_controls_json_and_notification_routing(expected, tmp_path, monkeypatch):
    """The marker applies before setup and both consumers use the current mode."""
    assert mne_nodes.gui_mode is expected
    path = tmp_path / "data.json"
    path.write_text('{"value": 1}', encoding="utf-8")
    ui_loader = Mock(return_value={"value": 1})
    warning = Mock()
    monkeypatch.setattr("mne_nodes.backend.io.load_json_ui", ui_loader)
    monkeypatch.setattr(user_interaction, "warning_message", warning)
    assert load_json(path) == {"value": 1}
    user_interaction.raise_user_attention("Mode routing check")
    assert ui_loader.call_count == int(expected)
    assert warning.call_count == int(expected)
    load_json(path, no_gui=True)
    assert ui_loader.call_count == int(expected)


def test_terminal_question_keeps_options_when_asking_again(monkeypatch):
    prompts, answers = [], ["cancel", " Yes "]

    def answer(prompt):
        prompts.append(prompt)
        return answers.pop(0)

    monkeypatch.setattr("builtins.input", answer)
    assert user_interaction.ask_user("Proceed?", cancel_allowed=False) is True
    assert prompts == ["Proceed? (yes/no): "] * 2
