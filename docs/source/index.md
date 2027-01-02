# mne-nodes

Build MEG and EEG pipelines visually with [MNE-Python](https://mne.tools/stable/).
Connect processing nodes, set their parameters, and run them on your recordings.

<!-- Badges and development notice from the README; edit them there. -->
--8<-- "README.md:status"

[![A pipeline comparing evoked responses with two filter settings](_static/screenshots/linux/overview.gif#only-light)](_static/screenshots/linux/overview.gif)
[![A pipeline comparing evoked responses with two filter settings](_static/screenshots/linux/overview-dark.gif#only-dark)](_static/screenshots/linux/overview-dark.gif)

## Features

- [Build pipelines](user-guide/pipelines.md) by connecting nodes, without writing code.
- [Keep results up to date](user-guide/derivatives.md#when-results-are-overwritten): only
  what a changed parameter affects is computed again.
- [Turn Python functions into nodes](user-guide/function_importer.md) without changing them.
- [Compare analysis routes](user-guide/pipelines.md#compare-analysis-routes) in one pipeline.
- Analyze groups and [several datasets](user-guide/pipelines.md#several-datasets) together.
- [Export the pipeline](user-guide/sharing.md) as a Python script that runs without mne-nodes.

[Install](installation.md){ .md-button .md-button--primary }
[Build your first pipeline](user-guide/pipelines.md){ .md-button }
