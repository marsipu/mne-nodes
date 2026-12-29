# MNE-Nodes Development Instructions

MNE-Nodes is a Qt GUI application for MEG/EEG data-processing pipelines based on
MNE-Python.

## Environment and Validation

- Run tests, application commands, scripts, and other executable validation in
  the existing `mnedev` Conda environment when it is available. For example:
  `conda run -n mnedev pytest tests/test_controller.py`. In GitHub Actions the
  workflow installs mne-nodes with its test dependencies into the runner's
  Python; run `python -m pytest` there directly.
- Do not install dependencies or create a new environment unless required to
  complete the task.
- Run the narrowest relevant test after a change. GUI tests use `pytest-qt` and
  render offscreen by default (see `tests/conftest.py`). Tests marked
  `native_window` still require a native display or headless-display setup.
- Tests use the small `tests/tiny_bids` dataset and its derivatives in
  `tests/tiny_bids/derivatives/test-data` (see its README), not the MNE
  testing or sample datasets, so that they stay fast, also in CI.
- Pre-commit handles formatting and linting. Do not run Ruff separately unless
  the task specifically requires it.
- Only if necessary (e.g. for significant GUI changes), use computer-use to check on a running mne-nodes application
  instance that changes have the desired effect and do not break existing
  functionality. Keep in mind that dialogs may open from the mne-nodes window.
- Keep backwards compatibility for what users and plugins depend on: pipeline
  files, plugin configurations, the plugin interface (entry points, how plugin
  functions are called, `Condition`) and the names of saved derivatives. Read
  older files by filling in defaults or migrating them on load instead of
  rejecting them, and never write over a file that could not be read. If a
  break is unavoidable, ask the maintainer first and note it in the changelog
  (see Changelog). Internal modules, classes and signals may change freely.

## Safety

- Do not run dangerous commands that could harm the git history.
- Do not make uncoordinated changes to the code or the development environment.
- Other sessions may be working in this checkout. Never stash, reset, check out
  or restore changes you did not make. To compare with the committed state, use
  `git show HEAD:<path>` or a separate `git worktree`.

## Commits

The user reviews changes first, then asks the assistant to commit them (e.g.
"please commit your changes"). Never commit before being asked.

Exception: when you run unattended in GitHub Actions on an issue or pull request
(e.g. triggered by an `@claude` comment), that request covers the whole task.
Commit, push and open a pull request (or push to the pull request you were
triggered on) without asking. The maintainer reviews the pull request instead.

- Do not commit on `main`; create a branch first.
- Stage only the changes made for the task; split unrelated changes into
  separate commits.
- `git commit` usually runs the pre-commit hooks automatically (if not, install with 'pre-commit install' first). If they fail or modify
  files, the commit is not created: fix the reported issues, stage the changed
  files and commit again until all checks pass. Never bypass hooks (e.g.
  `--no-verify`). Ask the user if an issue cannot be fixed without changing the
  reviewed behavior.
- Write a short, imperative subject line, matching the existing history.
- End the message with a co-author trailer naming the assistant, e.g.
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>` or
  `Co-authored-by: Copilot <175728472+Copilot@users.noreply.github.com>`.
- Do not push or open a pull request unless asked.
- If you open a pull request, add a short "AI assistance disclosure" to the description, indicating which parts of the changes were generated or assisted by AI.
- When asked to address review comments on a pull request, list its unresolved
  review threads first (e.g. with `gh api graphql`). After pushing the fixes,
  reply to each thread with the fixing commit and resolve it. Leave threads you
  did not fix unresolved and say why in the reply.

## Changelog

- Record each change that users or plugin authors notice in
  `CHANGELOG.md` under "Unreleased", in the commit that makes it.
  Internal refactoring, tests, CI and documentation fixes need no entry.
- Write for users: what changed and what they need to do, not how it was
  implemented. Use one bullet per change, under Compatibility, Added, Changed,
  Fixed or Removed, and link to the documentation where it helps. Link to the
  website (`https://marsipu.github.io/mne-nodes/...html`), since the file is
  also read on GitHub.
- List each migration or break of pipeline files, plugin configurations, the
  plugin interface or derivative names under Compatibility, with what older
  versions of mne-nodes do with the new files.
- Update an existing entry instead of adding a second one when a later change
  revises an unreleased change.
- On a final release, rename "Unreleased" to the version and date, e.g.
  `## 0.2.0 (2027-01-15)`, and start a new, empty "Unreleased" section. A
  workflow copies the section into the GitHub release notes (see
  CONTRIBUTING.md).

## GitHub Labels

- When creating or updating an issue or pull request, check the repository's
  existing labels and apply the most relevant ones to the issue or pull request.
  Prefer specific labels such as `bug`, `enhancement`, `documentation`,
  `maintenance`, `gui`, or `backend` when they fit.
- Do not create new labels unless asked, and do not add labels that do not
  describe the work.
- Keep commit subjects clean: do not prefix them with issue or pull-request
  labels (for example, `bug:` or `enhancement:`).

## Code Review

- When reviewing, report only problems the change introduces or makes
  reachable. Mention problems in older code at most in one line of the summary.
  Do not report style, wording or hypothetical issues without a concrete
  failure scenario.
- Suggest a fix only when it is small. If fixing a problem needs new state, a
  new mechanism or a design change, raise it as a question for the maintainer.
- When addressing review findings, make the smallest change that fixes each
  one and add a regression test for it (see Testing). Do not build new
  mechanisms or change behavior beyond the finding without the maintainer's
  approval; describe the proposal in your reply instead.

## Project Layout

- `src/mne_nodes/gui/`: Qt GUI components, including node and parameter widgets.
- `src/mne_nodes/backend/`: pipeline execution, I/O, code generation, and control.
- `tests/`: pytest and pytest-qt tests.
- `docs/source/`: Markdown documentation built with Zensical.
- `pyproject.toml`: package metadata, dependencies, and tool configuration.

## Code Conventions

- Write short and readable code.
- Use double-quoted strings, type hints, f-strings, and `pathlib` for paths.
- Keep lines within 88 characters and avoid wildcard imports.
- Do not use `except Exception` without re-raising, except when displaying a
  captured exception to the user.
- Do not raise exceptions for expected situations, such as invalid user input,
  the environment or missing optional files. Check beforehand and tell the user
  with a warning (e.g. `raise_user_attention`). Keep exceptions and error
  dialogs for application bugs.
- Add docstrings for public functions and classes.
- Do not add author, license or repository headers to files. Authorship is
  tracked in git history, the license in `LICENSE`. Module docstrings describe
  the module.
- Give new files unique names, also across folders (e.g. not
  `backend/recording_selection.py` and `gui/widgets/recording_selection.py`).
- Preserve existing UI patterns.
- Build lists, tables and trees from the shared model/view widgets in
  `gui/widgets/` (e.g. `CheckList`, `EditDict`, `EditPandasTable`) instead of
  `QListWidget`, `QTableWidget`, `QTreeWidget` or new one-off models. If a
  widget lacks a feature, add it there as a reusable option, so behavior and
  bugs stay in one place.
- Keep the GUI responsive for large datasets and bulk selections. Avoid repeated
  scans and redundant computation; move potentially slow analysis or I/O to a
  worker with visible progress. Workers must not access Qt widgets; apply their
  results on the GUI thread.
- Keep `backend/` independent of widgets. The controller emits `ct.signals`
  (`backend/controller_signals.py`) and the GUI subscribes. Do not call widgets
  or `get_widget` from the backend. See
  `docs/source/development/architecture.md` for who owns which state.
- Run GUI background work through `BackgroundTask`. Report brief, frequent
  UI-response work (selection checks, planning) in the right-hand status-bar
  area (the default). Use its dialog options (`dialog`, `console`, `cancelable`,
  `keep_open`) for work the user starts and waits for. Keep this separate from
  code generation, pipeline subprocesses and their console progress.
- Do not open dialogs with a parent inside the node graph, where they would be
  drawn into the canvas. Use `dialog_parent(widget)`, `SimpleDialog` or the
  helpers in `gui/dialogs/user_interaction.py`, which choose a suitable parent.
- Open dialogs with `open()` if they must be finished before continuing, e.g.
  settings, imports and errors, and with `show()` if the main window stays
  usable next to them, e.g. the parameters of a compact node. Use `exec()` only
  if the code needs the answer right away.
- Derive new dialogs from `BaseDialog` (`gui/base_dialog.py`) or
  `SimpleDialog`, not from `QDialog`. It adds a **Close** button on macOS, where
  dialogs opened with `open()` have no title bar, and none elsewhere. Set
  `close_button = False` only if the dialog has a **Cancel** button. Never create
  Close buttons in another way than with `add_close_button`. Only dialogs of running
  work (`run_dialogs.py`) turn their **Cancel** button into **Close** on all platforms.
- Do not stretch buttons over the width of a widget. Keep their natural size with an
  alignment or a stretch in their row: actions of a dialog at the right, buttons
  belonging to a field or list at the left.
- Set each thing in one place. Other dialogs that need it link there with
  `LinkLabel` (`gui/widgets/misc_widgets.py`) instead of repeating its widgets.
  Open the linked dialog with the linking dialog as its parent: on macOS, a second
  dialog of the main window would wait until the first is closed. Refresh the
  linking dialog when the linked one is closed.
- Size docks and dialogs to their contents with `fit_to_window` from
  `gui/gui_utils.py`. It caps them, so on small displays they never open, or
  have a minimum, larger than their share of the main window or screen. Declare
  preferred sizes through `sizeHint` instead of fixed or screen-based minimums.
- Keep Qt object lifetimes explicit; mistakes crash with a segmentation fault,
  often much later and in an unrelated test:
  - Give each widget a Qt parent, or keep a Python reference for as long as Qt
    uses it. Never let a parent be referenced only by a Python attribute of its
    own child: deleting the child then deletes the parent, which deletes the
    child again.
  - Delete Qt objects with `deleteLater()`, not from within their own signal
    handlers or destructors.
  - Stop threads and workers before their signal objects are deleted, and
    timers that start work when their window closes; they must not emit or
    start work afterwards.

## Testing

Keep the test suite small and easy to overview. Write fewer tests, not more.

- Before adding a test, check whether an existing test can be extended with an
  extra assert or `pytest.mark.parametrize` case. Prefer that over a new test
  function; group related checks into one test per feature.
- Only test essential, package-specific behavior: pipeline execution, code
  generation, I/O and persistence, data-processing correctness, plugin loading,
  and safety of user data (no silent overwrites or corruption).
- Do not test visual details (colors, palettes, fonts, icons, sizes, layout,
  painting, tooltips, exact message wording). The user checks these in the app.
- Do not test widget interaction (clicking, typing, dialog/menu/button states,
  focus) unless it guards essential behavior that cannot be tested directly.
  Node-graph interaction tests (nodes, ports, connections) are the exception.
- Do not test trivial getters/setters, standard Python behavior, or behavior of
  dependencies such as PySide or MNE.
- A bug fix needs at most one regression test, ideally added to an existing
  test. Small or cosmetic changes need no new test.
- Register the top-level widget of a test with `qtbot.addWidget`. Its children
  are deleted with it; registering only a child can leave the parent alive
  until a later test, where its deletion may crash.
- To execute generated pipelines in-process in Qt tests with visible fixture
  windows, use `monkeypatch.setattr(ct, "wait_for_plots", lambda: None)` when
  plot waiting is outside the test's scope.


## Documentation

- Keep documentation up to date with code changes.
- Use Markdown and follow the existing style and structure.
- Include screenshots where helpful, using the `development/screenshots.py` utility.
- Link to relevant sections of the documentation for context.
- Avoid duplicating information that is already covered elsewhere.
- Keep in mind, that changes in gui-architecture might have an impact on generated screenshots and related documentation, and update them accordingly.
