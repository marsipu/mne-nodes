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

## Reading Files and Command Output

- Everything you read stays in the context and is sent again with each request. Search
  first (e.g. `grep -n`), then read only the relevant section of a file. Read a whole
  file only if it is short or the task needs all of it.
- Limit long command output, e.g. `git diff --stat` before the diff of single files,
  `pytest -q --tb=short`, or `gh run view --log-failed`. Write longer output to a
  temporary file outside the repository and search it there. Never hide failures or
  the exit code of a command, e.g. by piping it into `tail`.

## Session Size and Models

- Keep one task per session (thread). If the user asks for something unrelated, or a
  request contains several independent tasks, suggest a separate session for each
  before starting. Small follow-ups and steps that build on each other stay together.
- Warn the user once the context exceeds about 150k tokens, and again at about 250k.
  Check the size at natural breaks if a tool reports it (e.g. `get_usage` in the Claude
  desktop app). Otherwise go by signs such as many long outputs, a finished subtask or
  an earlier compaction, and say that it is an estimate.
- With the warning, recommend to continue in a new session and offer a short handoff
  prompt: goal, branch, what is done, what is left, relevant files and decisions. Finish
  the current step first and do not stop in the middle of an edit.
- Splitting is meant to keep contexts small, not to run more work in parallel. Ask the
  user before starting a new session. Subagents on a smaller model than your own need no
  approval if the task is well-defined and only its result is needed here.
- When handing off work to a subagent or new session, choose the smallest model that can
  do it reliably, e.g. for Claude: Haiku for searches and simple lookups, Sonnet for
  well-defined edits, tests, CI fixes and docs. Keep Opus for planning, architecture,
  hard debugging and the final review. Set the model explicitly, as subagents may
  otherwise inherit yours.
- If a whole session only needs a smaller model, say so at the start, before much
  context has built up.
- When you run unattended in GitHub Actions, nobody can answer: do the whole task in the
  current session, without suggesting a split, a new session or another model for it.

## Safety

- Do not run commands that could harm the git history: never force-push, rebase
  or amend pushed commits, or delete branches, unless the user asks for it.
- Do not make uncoordinated changes to the code or the development environment.
- Other sessions may be working in this checkout. Never stash, reset, check out
  or restore changes you did not make. To compare with the committed state, use
  `git show HEAD:<path>` or a separate `git worktree`.
- In a VS Code session, work directly in the local checkout instead of a worktree, so
  that the user can look at the changes and try them. Claude Code runs in the VS Code
  extension if `CLAUDE_CODE_ENTRYPOINT` is `claude-vscode`; `TERM_PROGRAM=vscode` only
  means that a program was started from its terminal. This does not apply to threads of a
  Claude project, to sessions that already run in a worktree, or if the user asks for a
  worktree. Temporary worktrees, e.g. to compare versions, are fine.
  - On `main`, create a branch with `git switch -c <branch>` before the first edit. It
    starts from the current commit and keeps uncommitted changes. Otherwise stay on
    the current branch if it fits the task.
  - Uncommitted changes you did not make stay as they are and out of your commits. Ask
    the user before switching to another existing branch or base while there are any, or
    if your task has to change the same lines.
  - Ask the user how to proceed if another session is working in the checkout.
- Take care of the git worktrees you create and remove them once they are not
  needed anymore. Before removing one, make sure it holds no uncommitted or
  unpushed work, and keep its branch.
- A session cannot remove the worktree it runs in. At the start of a new session,
  look for stale worktrees of earlier ones with `git worktree list`, e.g. those
  whose pull request is merged, and remove them with `git worktree remove`, without
  `--force`. Keep any with uncommitted changes, with commits that are neither pushed
  nor part of the merged pull request, or that another session may be using. After a
  squash merge, commits are missing on `main`, so check the pull request instead,
  e.g. with `gh pr list --state merged --head <branch>`.

## Commits

The user reviews changes first, then asks the assistant to commit them (e.g.
"please commit your changes"). Never commit before being asked. A request to open
or update a pull request also covers committing and pushing the changes for it.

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
  `Co-Authored-By: Claude <model> <noreply@anthropic.com>` or
  `Co-authored-by: Copilot <175728472+Copilot@users.noreply.github.com>`.
- Do not push or open a pull request unless asked (see above).
- If you open a pull request, add a short "AI assistance disclosure" to the description, indicating which parts of the changes were generated or assisted by AI.
- Base independent pull requests on `main`. If a pull request builds on another open
  one, base it on that one's branch and link both as a
  [stack](https://docs.github.com/en/pull-requests/how-tos/create-pull-requests/creating-stacked-pull-requests),
  so that GitHub shows the merge order. Use `gh stack link <lower PR> <upper PR>` if
  the `gh-stack` extension is installed, otherwise ask the user to confirm the stack
  on the pull request page. Name the pull request it builds on in the description.
  Rebasing a stack force-pushes its branches, so leave that to the user (see Safety).
- When asked to address review comments on a pull request, list its unresolved
  review threads first (e.g. with `gh api graphql`). After pushing the fixes,
  reply to each thread with the fixing commit and resolve it. Leave threads you
  did not fix unresolved and say why in the reply.

## Changelog

- Record each change that users or plugin authors notice in a file of its own,
  `changes/<pull request>.<type>.md` with the type `compatibility`, `added`,
  `changed`, `fixed` or `removed` (see `changes/README.md`). Do not edit
  `CHANGELOG.md`, which `towncrier` builds at a release. Internal refactoring,
  tests, CI and documentation fixes need no entry, nor do fixes of changes that are
  not released yet.
- Keep entries as short as possible: one file per change with one sentence, at
  most two lines. Say what changed for users, not how it works,
  why, what it was like before or how to use it. Do not link to the documentation.
- Write neither bullet nor link, both come from the file name. Add the file once the
  pull request is open and its number is known.
- Before adding an entry, check whether one in `changes/` covers the change or can
  be extended by a few words. To add your pull request to it, copy the file under
  your number, as files with the same text become one entry. Combine small related
  changes and fixes in one entry and leave out those hardly anyone notices.
- Until version 1.0.0, keep Compatibility to a minimum: only list breaks that users
  or plugin authors have to act on or would be surprised by, not each migration or
  what older versions of mne-nodes do with new files.
- For a final release, run `towncrier build --version 0.4.0`, which moves the entries
  into `CHANGELOG.md`. The release workflow uses that section as release notes (see
  `development/releasing.md`).
- Do not create or push version tags. The maintainer does this, as it starts the
  release.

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
  captured exception to the user or for a deliberate fallback. Give the reason
  for a fallback in a comment.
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
- Before changing dialogs, buttons, docks, or code that creates or deletes Qt
  objects, threads or timers, read and follow
  `docs/source/development/gui_rules.md`. Mistakes with the lifetime of Qt objects
  crash with a segmentation fault, often much later and in an unrelated test.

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
