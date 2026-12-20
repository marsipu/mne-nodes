# mne-nodes

Build MEG and EEG pipelines visually with [MNE-Python](https://mne.tools/stable/).
Connect processing nodes, set their parameters, and run them on your recordings.

!!! note "In development"
    mne-nodes is still in active development. Analyses should generally work,
    but some features may still change, so please look over your results before
    relying on them. Your
    [bug reports](https://github.com/marsipu/mne-nodes/issues/new?template=bug_report.yml)
    and [feature requests](https://github.com/marsipu/mne-nodes/issues/new?template=feature_request.yml)
    are very welcome and help make mne-nodes better.

[![An EEG pipeline ending in a source estimate, with the console open](_static/screenshots/linux/pipeline.png)](_static/screenshots/linux/pipeline.png)

## Features

- a graphical representation of your processing pipeline.
- simple addition of processing nodes by processing python functions directly.
- run everything from within the application or
- export the pipeline as code

[Install](installation.md){ .md-button .md-button--primary }
[Build your first pipeline](user-guide/pipelines.md){ .md-button }
