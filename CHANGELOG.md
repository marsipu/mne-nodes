# Changelog

The changes in each version of mne-nodes that matter to users and plugin
authors. Versions up to 0.1.1 are described on the
[releases page](https://github.com/marsipu/mne-nodes/releases).

## Unreleased

### 🔄 Compatibility

* mne-nodes supports only PySide6 and ignores the environment variable `QT_API`
  ([#221](https://github.com/marsipu/mne-nodes/pull/221)).
* The plugins `mne-functions` and `simple_functions` are now called `mne` and `simple`.
  Uninstall the old packages and install `mne-nodes_mne` and `mne-nodes_simple`
  ([#239](https://github.com/marsipu/mne-nodes/pull/239)).

* Plugins from PyPI and public GitHub repositories are only added if their names start with
  `mne-nodes_` and, on GitHub, if they passed the standard test
  ([#241](https://github.com/marsipu/mne-nodes/pull/241)).

### ✨ Added

* The standalone application includes autoreject, hedtools, MNE-ICALabel and MNE-NIRS
  ([#221](https://github.com/marsipu/mne-nodes/pull/221)).
* Plugins created with **Make Package...** contain a GitHub workflow that publishes
  releases on GitHub and PyPI. Names of published plugins start with `mne-nodes_`
  ([#230](https://github.com/marsipu/mne-nodes/pull/230)).
* Test plugins with `python -m mne_nodes.plugin_check --all-nodes`, which runs their nodes
  with public data and saves the plots. In new plugin packages, a GitHub workflow runs it,
  also before public releases ([#233](https://github.com/marsipu/mne-nodes/pull/233),
  [#241](https://github.com/marsipu/mne-nodes/pull/241)).
* Plugins can provide their own widgets for parameters and use those of mne-nodes from
  the new module `mne_nodes.widgets`
  ([#228](https://github.com/marsipu/mne-nodes/pull/228),
  [#235](https://github.com/marsipu/mne-nodes/pull/235)).
* **View > Pipeline Parameters...** shows the parameters of all nodes in one window, and
  parameters of the same type can be linked to change together
  ([#237](https://github.com/marsipu/mne-nodes/pull/237)).

### 🔧 Changed

* The parameter window of a node shows descriptions and resets single parameters
  ([#235](https://github.com/marsipu/mne-nodes/pull/235)).
* Dialogs open at the size of their contents, no matter how large the screen is
  ([#238](https://github.com/marsipu/mne-nodes/pull/238)).
* The main window opens at the size and position where it was closed, which replaces the
  setting **Window size** ([#238](https://github.com/marsipu/mne-nodes/pull/238)).

### 🐛 Fixed

* Time-frequency data, spectra and other `.h5` results can be saved without installing
  further packages ([#221](https://github.com/marsipu/mne-nodes/pull/221)).
* Closed plots no longer stay in memory during long runs, and results that can't be copied
  don't stop a run ([#240](https://github.com/marsipu/mne-nodes/pull/240)).
* Nodes with a function as parameter, e.g. `Raw.apply_function`, run and can be exported
  ([#243](https://github.com/marsipu/mne-nodes/pull/243)).

## 0.3.0 (2026-12-31)

### 🔄 Compatibility

* mne-nodes requires MNE-Python 1.13 or later
  ([#190](https://github.com/marsipu/mne-nodes/pull/190)).
* Older versions of mne-nodes don't support all nodes and settings of pipelines saved
  with this version ([#190](https://github.com/marsipu/mne-nodes/pull/190),
  [#192](https://github.com/marsipu/mne-nodes/pull/192),
  [#200](https://github.com/marsipu/mne-nodes/pull/200)).
* Results that depend on the FreeSurfer subject or the head-to-MRI transformation are
  computed again once ([#189](https://github.com/marsipu/mne-nodes/pull/189)).
* The `mne-nodes_freesurfer` plugin is no longer needed
  ([#187](https://github.com/marsipu/mne-nodes/pull/187)).

### ✨ Added

* Analyze several datasets with one pipeline, separately or together in one node
  ([#200](https://github.com/marsipu/mne-nodes/pull/200),
  [#205](https://github.com/marsipu/mne-nodes/pull/205)).
* Plot any data, including NumPy arrays, with the new node **plot**, and combine 3D
  plots ([#190](https://github.com/marsipu/mne-nodes/pull/190)).
* Compare the plots of a run in one window. They open when the run is finished
  ([#190](https://github.com/marsipu/mne-nodes/pull/190)).
* Save plots as images with the **Save** button of plot nodes
  ([#190](https://github.com/marsipu/mne-nodes/pull/190)).
* Close all plot windows of a run at once with **Close plots**
  ([#190](https://github.com/marsipu/mne-nodes/pull/190)).
* Create HTML reports with the new node `html_report`
  ([#190](https://github.com/marsipu/mne-nodes/pull/190)).
* Write Python code in the new node **Code**
  ([#192](https://github.com/marsipu/mne-nodes/pull/192)).
* Join parallel routes of a pipeline again in shared nodes
  ([#206](https://github.com/marsipu/mne-nodes/pull/206)).
* Process several recordings in parallel
  ([#187](https://github.com/marsipu/mne-nodes/pull/187)).
* Runs continue after errors and skip only the nodes that need a failed result
  ([#187](https://github.com/marsipu/mne-nodes/pull/187)).
* Runs show their progress and estimated time left, can be stopped with **Stop** and end
  with an overview of results, time, memory and errors
  ([#187](https://github.com/marsipu/mne-nodes/pull/187)).
* Runs stop or postpone recordings before the memory is used up
  ([#187](https://github.com/marsipu/mne-nodes/pull/187)).
* The status bar shows the CPU and memory in use, and **About > About this system** your
  device and package versions ([#187](https://github.com/marsipu/mne-nodes/pull/187),
  [#195](https://github.com/marsipu/mne-nodes/pull/195)).
* Find nodes by typing: double-click the canvas, press `Tab` or drag a connection to the
  empty canvas ([#202](https://github.com/marsipu/mne-nodes/pull/202)).
* Rename nodes with `F2` ([#206](https://github.com/marsipu/mne-nodes/pull/206)).
* Ports know the type of the connected data and only connect to nodes accepting it
  ([#192](https://github.com/marsipu/mne-nodes/pull/192)).
* Arguments accepting data or a setting, e.g. `"auto"`, have both a port and a field
  ([#192](https://github.com/marsipu/mne-nodes/pull/192)).
* Functions with `*args` and `**kwargs` work as nodes
  ([#192](https://github.com/marsipu/mne-nodes/pull/192)).
* Nodes show their first six parameters and those you changed, the others on request
  ([#201](https://github.com/marsipu/mne-nodes/pull/201)).
* Choose colormaps from a list ([#192](https://github.com/marsipu/mne-nodes/pull/192)).
* The input node lists the selected groups, shows the expected duration of a run and can
  hide its selection and options ([#189](https://github.com/marsipu/mne-nodes/pull/189),
  [#206](https://github.com/marsipu/mne-nodes/pull/206)).
* Select recordings by a regular expression for their file names, and expand or collapse
  all branches of trees ([#189](https://github.com/marsipu/mne-nodes/pull/189)).
* Open the data of inputs in the Python console, not only of outputs
  ([#202](https://github.com/marsipu/mne-nodes/pull/202)).
* Copy text from the console with `Ctrl+C` or a button for the last lines
  ([#191](https://github.com/marsipu/mne-nodes/pull/191)).
* Tracebacks are colored ([#187](https://github.com/marsipu/mne-nodes/pull/187)).
* `recon-all` is a built-in node. FreeSurfer nodes are skipped if their files are up to
  date ([#187](https://github.com/marsipu/mne-nodes/pull/187)).
* Delete FreeSurfer subjects or open them in FreeView
  ([#189](https://github.com/marsipu/mne-nodes/pull/189)).
* **Add Package API...** detects functions of MNE-Python that need FreeSurfer
  ([#187](https://github.com/marsipu/mne-nodes/pull/187)).
* Assign fsaverage or another brain to participants
  ([#189](https://github.com/marsipu/mne-nodes/pull/189)).
* Turn events into conditions of the same name with **Add from events...**
  ([#187](https://github.com/marsipu/mne-nodes/pull/187)).
* Choose between three datasets for the welcome tour, one of them without a download
  ([#184](https://github.com/marsipu/mne-nodes/pull/184)).
* The label picker can remove all selected labels at once, and its 3D brain shows a
  waiting message while opening and label borders in the colors of the parcellation
  ([#216](https://github.com/marsipu/mne-nodes/pull/216)).
* Plugins: functions can run once per participant or for all groups, and access the
  current recording, condition and group
  ([#192](https://github.com/marsipu/mne-nodes/pull/192),
  [#200](https://github.com/marsipu/mne-nodes/pull/200)).
* Plugins: new configuration keys `usage`, `plot`, `plot_for`, `advanced` and
  `subject_files`, and `# mne-nodes-api-url:` for online documentation
  ([#187](https://github.com/marsipu/mne-nodes/pull/187),
  [#190](https://github.com/marsipu/mne-nodes/pull/190),
  [#201](https://github.com/marsipu/mne-nodes/pull/201),
  [#202](https://github.com/marsipu/mne-nodes/pull/202)).

### 🔧 Changed

* The **BIDS** menu is shorter: its entries are now tabs of **Dataset folders...**,
  **Recordings...** and **FreeSurfer and coregistration...**, which the input node opens
  too ([#189](https://github.com/marsipu/mne-nodes/pull/189),
  [#200](https://github.com/marsipu/mne-nodes/pull/200)).
* The FreeSurfer setup is in **Settings > FreeSurfer**, with a more thorough check
  ([#189](https://github.com/marsipu/mne-nodes/pull/189)).
* The **Help** menu is now called **About**
  ([#195](https://github.com/marsipu/mne-nodes/pull/195)).
* The menus of the canvas and of ports are short and open the search for nodes
  ([#202](https://github.com/marsipu/mne-nodes/pull/202)).
* Double-click a node of an MNE-Python function to open its online documentation
  ([#201](https://github.com/marsipu/mne-nodes/pull/201)).
* Recordings are selected in the same tree everywhere, also for condition sets, which
  start without recordings, and custom groups
  ([#189](https://github.com/marsipu/mne-nodes/pull/189)).
* Nodes are more compact, mark optional inputs with italics and a dashed ring, and no
  longer overlap when dragged ([#197](https://github.com/marsipu/mne-nodes/pull/197),
  [#201](https://github.com/marsipu/mne-nodes/pull/201),
  [#206](https://github.com/marsipu/mne-nodes/pull/206)).
* Unavailable outputs of the input node are dimmed instead of hidden
  ([#187](https://github.com/marsipu/mne-nodes/pull/187)).
* The Python console opens right away and waits for `Enter` before loading data
  ([#187](https://github.com/marsipu/mne-nodes/pull/187),
  [#202](https://github.com/marsipu/mne-nodes/pull/202)).
* A new run reuses the tab of a finished one
  ([#187](https://github.com/marsipu/mne-nodes/pull/187)).
* The console keeps its position when you scroll up, and can be closed
  ([#187](https://github.com/marsipu/mne-nodes/pull/187),
  [#191](https://github.com/marsipu/mne-nodes/pull/191)).
* Example datasets are only written to an empty folder or an earlier copy
  ([#189](https://github.com/marsipu/mne-nodes/pull/189)).
* The coregistration view lists the recordings of a group, and opens faster
  ([#186](https://github.com/marsipu/mne-nodes/pull/186),
  [#189](https://github.com/marsipu/mne-nodes/pull/189)).
* The plugin manager edits one function at a time
  ([#187](https://github.com/marsipu/mne-nodes/pull/187)).
* If two plugins provide the same function, you choose one instead of keeping both
  ([#187](https://github.com/marsipu/mne-nodes/pull/187)).
* Error reports for GitHub require a short description of what you did and suggest
  attaching a data sample ([#215](https://github.com/marsipu/mne-nodes/pull/215)).
* Errors from the code of a plugin are reported to the GitHub repository of the plugin
  ([#215](https://github.com/marsipu/mne-nodes/pull/215)).

### 🗑️ Removed

* The standalone application no longer contains `snirf`, the GPL-only parts of Qt, e.g.
  Qt Charts, and the developer tools of Qt. Install mne-nodes into a Python environment
  if a plugin needs them ([#208](https://github.com/marsipu/mne-nodes/pull/208)).

### 🐛 Fixed

* Results are updated when you change the FreeSurfer subject or the head-to-MRI
  transformation ([#189](https://github.com/marsipu/mne-nodes/pull/189)).
* Removing or relabelling recordings updates all tables and related files of the dataset
  and no longer stops halfway if a table can't be written
  ([#189](https://github.com/marsipu/mne-nodes/pull/189)).
* Fixed crashes when clearing numbers in a node, after closing 3D plots and the data
  browser, and when background work ends
  ([#187](https://github.com/marsipu/mne-nodes/pull/187),
  [#190](https://github.com/marsipu/mne-nodes/pull/190),
  [#201](https://github.com/marsipu/mne-nodes/pull/201)).
* Unconnected required inputs and data missing in the dataset cause a warning that names
  them instead of an error ([#187](https://github.com/marsipu/mne-nodes/pull/187),
  [#188](https://github.com/marsipu/mne-nodes/pull/188)).
* Custom groups can have names with `-`, `_` or `/`
  ([#200](https://github.com/marsipu/mne-nodes/pull/200)).
* New nodes start with the default parameters instead of those of a deleted node
  ([#206](https://github.com/marsipu/mne-nodes/pull/206)).
* Many arguments of package functions that lacked a widget or a usable port have one now
  ([#192](https://github.com/marsipu/mne-nodes/pull/192)).
* Functions entered as code for a parameter are kept after reopening the pipeline
  ([#192](https://github.com/marsipu/mne-nodes/pull/192)).
* Nodes with parameters without a default value can be added
  ([#186](https://github.com/marsipu/mne-nodes/pull/186)).
* Parameters named like a folder ask for a folder, and `subjects_dir` is no longer shown
  ([#187](https://github.com/marsipu/mne-nodes/pull/187)).
* Parameters accepting several types are no longer cut off or larger than needed
  ([#190](https://github.com/marsipu/mne-nodes/pull/190),
  [#201](https://github.com/marsipu/mne-nodes/pull/201)).
* Nodes no longer jump when clicked, and can be dragged at the labels of their ports
  ([#197](https://github.com/marsipu/mne-nodes/pull/197)).
* Connections no longer run across nodes, and are not deleted with a node dragged over
  them ([#197](https://github.com/marsipu/mne-nodes/pull/197),
  [#206](https://github.com/marsipu/mne-nodes/pull/206)).
* Large pipelines and MEG datasets respond faster
  ([#197](https://github.com/marsipu/mne-nodes/pull/197),
  [#200](https://github.com/marsipu/mne-nodes/pull/200)).
* A missing folder for results no longer locks the node graph
  ([#190](https://github.com/marsipu/mne-nodes/pull/190)).
* **Remove** in the plugin manager also works for installed plugins, permanently
  ([#196](https://github.com/marsipu/mne-nodes/pull/196)).
* The coregistration view reads the digitization of recordings that are not FIF files
  ([#186](https://github.com/marsipu/mne-nodes/pull/186)).
* Errors of FreeSurfer functions show only the traceback of the function
  ([#187](https://github.com/marsipu/mne-nodes/pull/187)).
* Dialogs no longer get wider than the screen, and package dialogs can be closed when
  done ([#186](https://github.com/marsipu/mne-nodes/pull/186),
  [#187](https://github.com/marsipu/mne-nodes/pull/187)).
* A detached console can be docked again
  ([#187](https://github.com/marsipu/mne-nodes/pull/187)).
* **Licenses** shows the licenses of packages installed with Conda
  ([#207](https://github.com/marsipu/mne-nodes/pull/207)).
* **Pick in 3D brain** in the label picker works with MNE-Python 1.14 and shows the
  chosen parcellation after changing it
  ([#216](https://github.com/marsipu/mne-nodes/pull/216)).

## 0.2.2 (2026-12-23)

### 🔄 Compatibility

* Plugin windows without a parent no longer get the styling of mne-nodes
  ([#176](https://github.com/marsipu/mne-nodes/pull/176)).

### ✨ Added

* Load the data of an output into a Python console with **Open in console**
  ([#183](https://github.com/marsipu/mne-nodes/pull/183)).
* A splash screen shows the progress while mne-nodes starts
  ([#181](https://github.com/marsipu/mne-nodes/pull/181)).

### 🔧 Changed

* mne-nodes starts faster ([#181](https://github.com/marsipu/mne-nodes/pull/181)).
* New logo and icon ([#181](https://github.com/marsipu/mne-nodes/pull/181)).
* mne-nodes comes with its own fonts and looks the same on all systems
  ([#176](https://github.com/marsipu/mne-nodes/pull/176)).
* Compact nodes take less space ([#180](https://github.com/marsipu/mne-nodes/pull/180)).
* Dialogs have a **Close** button only on macOS
  ([#180](https://github.com/marsipu/mne-nodes/pull/180)).

### 🗑️ Removed

* The setting for the application font. The font size can still be changed
  ([#176](https://github.com/marsipu/mne-nodes/pull/176)).

### 🐛 Fixed

* Windows of other packages, e.g. the coregistration of MNE-Python, are no longer cut
  off ([#176](https://github.com/marsipu/mne-nodes/pull/176)).
* Changes of the font size apply to all windows at once
  ([#176](https://github.com/marsipu/mne-nodes/pull/176)).
* macOS no longer reports the standalone application as damaged
  ([#179](https://github.com/marsipu/mne-nodes/pull/179)).
* On macOS, the settings can be opened, all dialogs can be closed and Matplotlib figures
  stay open after a run ([#179](https://github.com/marsipu/mne-nodes/pull/179),
  [#180](https://github.com/marsipu/mne-nodes/pull/180)).
* Parameters with a label picker (`LabelGui`) can be edited again
  ([#180](https://github.com/marsipu/mne-nodes/pull/180)).

## 0.2.1 (2026-12-21)

### 🔧 Changed

* The standalone application comes with an installer. Delete the folder of an extracted
  earlier version ([#169](https://github.com/marsipu/mne-nodes/pull/169)).
* **Auto-Layout Nodes** places the nodes closer together
  ([#170](https://github.com/marsipu/mne-nodes/pull/170)).

### 🐛 Fixed

* mne-nodes is on PyPI again, including the changes of 0.2.0, which could not be
  uploaded ([#168](https://github.com/marsipu/mne-nodes/pull/168)).
* Auto-layout no longer lets pipes pass behind nodes
  ([#170](https://github.com/marsipu/mne-nodes/pull/170)).
* Icons follow a changed theme in newly opened windows and nodes
  ([#170](https://github.com/marsipu/mne-nodes/pull/170)).
* Exports no longer freeze the window, and standalone scripts are created in seconds
  ([#173](https://github.com/marsipu/mne-nodes/pull/173)).

## 0.2.0 (2026-12-20)

### 🔄 Compatibility

* Pipeline files have a new format, which version 0.1.1 and earlier can't fully read.
  Older files are converted on opening
  ([#163](https://github.com/marsipu/mne-nodes/pull/163)).
* Functions of groups running per condition only get the members that have the condition
  ([#163](https://github.com/marsipu/mne-nodes/pull/163)).

### ✨ Added

* Connect several outputs to one input to compare analysis routes
  ([#163](https://github.com/marsipu/mne-nodes/pull/163)).
* Select recordings in a tree of their BIDS entities
  ([#163](https://github.com/marsipu/mne-nodes/pull/163)).
* Export a pipeline as a Python script that runs without mne-nodes
  ([#163](https://github.com/marsipu/mne-nodes/pull/163)).
* Download mne-nodes as a standalone application
  ([#163](https://github.com/marsipu/mne-nodes/pull/163)).
* See and change the event IDs of trial types in the conditions dialog
  ([#163](https://github.com/marsipu/mne-nodes/pull/163)).
* Conditions of a node are grouped by condition set, and groups can combine members of
  different sets ([#163](https://github.com/marsipu/mne-nodes/pull/163)).
* Nodes that **Run** doesn't include have a dashed border, and the run summary shows
  **Details** per recording ([#163](https://github.com/marsipu/mne-nodes/pull/163)).
* Each output of a node has its own Save and Overwrite buttons
  ([#163](https://github.com/marsipu/mne-nodes/pull/163)).
* Compact nodes open their parameters in a dialog, and dropped nodes snap to the grid
  ([#163](https://github.com/marsipu/mne-nodes/pull/163)).
* Groups of data types can have their own colors
  ([#163](https://github.com/marsipu/mne-nodes/pull/163)).
* **Help > About mne-nodes** shows the version, acknowledgments and licenses
  ([#163](https://github.com/marsipu/mne-nodes/pull/163)).

### 🔧 Changed

* The settings of a dataset are shared by all pipelines used with it
  ([#163](https://github.com/marsipu/mne-nodes/pull/163)).
* Generated code is saved in `code/mne-nodes` of the dataset instead of `~/.mne-nodes`
  ([#163](https://github.com/marsipu/mne-nodes/pull/163)).
* New visual design that looks the same on every system
  ([#163](https://github.com/marsipu/mne-nodes/pull/163)).
* Optional parameters show an empty value as "None", also for each number of a pair
  ([#163](https://github.com/marsipu/mne-nodes/pull/163)).
* Renaming or removing a condition updates the nodes selecting it, and later nodes only
  offer the conditions selected before them
  ([#163](https://github.com/marsipu/mne-nodes/pull/163)).
* Recordings with identical digitization share one coregistration transformation
  ([#163](https://github.com/marsipu/mne-nodes/pull/163)).
* **File > Export Pipeline...** (`Ctrl+E`) opens one dialog for all exports
  ([#163](https://github.com/marsipu/mne-nodes/pull/163)).
* Generated code describes each node in a comment. Scripts exported now need this
  version ([#163](https://github.com/marsipu/mne-nodes/pull/163)).

### 🐛 Fixed

* Connections that would form a cycle are rejected
  ([#163](https://github.com/marsipu/mne-nodes/pull/163)).
* Running a pipeline no longer changes the folders or the pipeline opened at the next
  start ([#163](https://github.com/marsipu/mne-nodes/pull/163)).
* Selecting recordings by BIDS entities offers all entities
  ([#163](https://github.com/marsipu/mne-nodes/pull/163)).
* Nodes selecting conditions after another such node no longer get empty data, and
  removed conditions no longer stay checked
  ([#163](https://github.com/marsipu/mne-nodes/pull/163)).
* Chained nodes of the same data type no longer overwrite each other's saved file
  ([#163](https://github.com/marsipu/mne-nodes/pull/163)).
* Pipe arrows point in the direction of the data flow
  ([#163](https://github.com/marsipu/mne-nodes/pull/163)).
* The mouse wheel scrolls lists inside nodes instead of zooming
  ([#163](https://github.com/marsipu/mne-nodes/pull/163)).
