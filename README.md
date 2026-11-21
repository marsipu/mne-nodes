[![CIs](https://github.com/marsipu/mne-nodes/actions/workflows/run_tests.yml/badge.svg)](https://github.com/marsipu/mne-nodes/actions/workflows/run_tests.yml)
[![pre-commit.ci status](https://results.pre-commit.ci/badge/github/marsipu/mne-nodes/main.svg)](https://results.pre-commit.ci/latest/github/marsipu/mne-nodes/main)

# mne-nodes
> **Important notice:** This application is still in early
> development and is **NOT** production-ready for analysis.

![Overview](https://marsipu.github.io/mne-nodes/_static/screenshots/linux/pipeline.png "Generated example workflow in mne-nodes")

## Documentation

The [documentation](https://marsipu.github.io/mne-nodes/) shows every step
with screenshots:

- [User guide](https://marsipu.github.io/mne-nodes/user-guide/pipelines.html)
  for pipelines, data, plugins, your own nodes, and sharing
- [Developer guide](https://marsipu.github.io/mne-nodes/development/contributing.html)
  for architecture and contributor standards

The screenshot above is generated from the application whenever the
documentation is deployed.

## A Node-GUI for [mne-python](https://mne.tools/stable/index.html)
This is a GUI to facilitate offline neurophysiological data processing with mne-python by visualizing the data-flow with nodes.
The goal is to make mne-python accessible for users with little to no programming experience, but also to provide a tool for more experienced users to quickly set up and test processing pipelines for their data.
It is designed to be easily extendable and subsequently all processing functionality should be moved out of this app to be developed and curated separately in the end.
This package is supposed to be the successor of [mne_pipeline_hd](https://github.com/marsipu/mne_pipeline_hd) and takes some core ideas from it.

## Installation
1. Install MNE-python as instructed in the [documentation](https://mne.tools/stable/install/index.html)
2. Open the command prompt and activate the conda-environment where you installed mne-python (or just open the command prompt when you installed mne-python with an [installer](https://mne.tools/stable/install/installers.html#installers))
3. Install **mne-nodes**:
    - Install the latest release with `pip install mne-nodes`

   or

    - Install the latest pre-release (alpha, beta or release candidate) with `pip install --upgrade --pre mne-nodes`

   or

    - Install the development version with `pip install git+https://github.com/marsipu/mne-nodes.git@main`


## Update
Run `pip install --upgrade --no-deps --force-reinstall git+https://github.com/marsipu/mne-nodes.git@main`
for an update to the development version
or `pip install --upgrade mne-nodes` for the latest release.
To opt into pre-releases, use `pip install --upgrade --pre mne-nodes`.

## Start
Run `mne_nodes` in the terminal of your conda-environment where you installed mne-python and mne-nodes

**or**

run `python -m mne_nodes` from the terminal or configure your IDE to launch
the `mne_nodes` module. Install the package first, including for a source checkout.


## Bug-Report/Feature-Request
Please report bugs on GitHub as an [issue](https://github.com/marsipu/mne-nodes/issues/new?template=bug_report.yml).
And if you got ideas on how to improve the pipeline or some feature-requests,
you are welcome to open an [issue](https://github.com/marsipu/mne-nodes/issues/new?template=feature_request.yml) as well.

## Contribute
Contributions on bug fixes and implementation of new features are very welcome.
Have a look at the [contributing guidelines](CONTRIBUTING.md) for more information on how to contribute.

## Acknowledgments
- This application serves as a GUI for [mne-python](https://mne.tools/stable/index.html).
- [mne-bids](https://mne.tools/mne-bids/) is used to read and write data in BIDS format and the tiny-bids-dataset is used for testing.
- [mne-bids-pipeline](https://mne.tools/mne-bids-pipeline/) served as inspiration for the processing steps and their implementation of bids-derivatives.
- Code from [NodeGraphQt](https://github.com/jchanvfx/NodeGraphQt) was used to implement the node-gui.
- The colorpalettes for light and dark theme are inspired from [PyQtDarkTheme](https://github.com/5yutan5/PyQtDarkTheme).

## Usage of AI
For the development of the predecessor [mne_pipeline_hd](https://github.com/marsipu/mne_pipeline_hd) and during early development of mne-nodes, AI coding assistants where not available.
So most concepts where conceived and implemented without AI assistance.
During the later stage in this repository, AI coding assistants were more and more extensivelyused to help develop features, fix bugs, write documentation, and review or create pull requests.
All code written with the assistance of AI is reviewed and verified by the developers to ensure correctness and adherence to project standards.

## License
The `mne-nodes` project is licensed under the [BSD\-3\-Clause license](LICENSE). It uses PySide6, which is licensed under the LGPL. When using [`qtpy`](https://github.com/spyder-ide/qtpy) with alternative Qt backends (e.g. PyQt6), the applicable licensing obligations are determined by the chosen backend.
