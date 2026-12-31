# Changelog

The changes in each version of mne-nodes that matter to users and plugin
authors. Versions up to 0.1.1 are described on the
[releases page](https://github.com/marsipu/mne-nodes/releases).

## Unreleased

### 🔄 Compatibility

* Ports in plugin configurations can have the new keys `types`, `same_as` and
  `list`, and an argument can be both an input and a parameter, see
  [Data types of ports](https://marsipu.github.io/mne-nodes/development/plugin_format.html#data-types-of-ports).
  Existing configurations work as before. The type `any` marks ports for data of any
  type. Older versions of mne-nodes ignore the
  new keys and connect ports by their names only, so plugins using them should
  require this version.
* Connections in existing pipelines are kept if their data types fit. If a newer
  version of a plugin sets data types which exclude a connection, it is removed
  on loading and a message names it.
* mne-nodes requires MNE-Python 1.13 or later.
* Saved results of nodes that use the FreeSurfer subject or the head-to-MRI
  transformation, and of the nodes after them, are computed again once, unless you
  allow mixed parameters. Results of earlier versions don't tell which brain and
  transformation they used. If you open the dataset with an earlier version of mne-nodes,
  it computes these results again too.
* The parameter `overwrite` of nodes only writing files of a FreeSurfer subject,
  e.g. `watershed_bem`, is replaced by the **Overwrite files** button. Pipelines
  with this parameter turned on open with the button turned on. Older versions of
  mne-nodes ignore the button, so turn the parameter on there again if needed.
* The `mne-nodes_freesurfer` plugin is no longer needed: `recon-all` is built in, and a
  current `mne-functions` plugin provides `make_watershed_bem`. Pipelines keep their
  nodes and results. The plugin still works, remove it in **Plugins > Manage Plugins**.
  Older versions of mne-nodes need the plugin for the `recon-all` node.
* Pipelines store which plugins you removed from them. Older versions of mne-nodes
  ignore this and add these plugins again if they are installed.
* Older versions of mne-nodes do not know the report node and the **figures** output of
  plot nodes. Remove report nodes before you open a pipeline there.
* Older versions of mne-nodes do not know the **plot** node and open pipelines without it.
  Saving the pipeline there removes it.
* Older versions of mne-nodes can't run functions with the new targets `"subject"` and
  `"all"`, so plugins using them should require this version.
* Older versions of mne-nodes do not know the **python_code** node and open pipelines
  without it. Saving the pipeline there removes it.
* Older versions of mne-nodes ignore the **Save** and **Show** buttons of plot nodes. The
  pipeline options `save_plots` and `show_plots` had no effect and are removed when a
  pipeline is saved.
* Older versions of mne-nodes open pipelines with several datasets with the first one only
  and use the parameters shared by the datasets. Nodes using them together only get the
  data of the first one. Saving the pipeline there removes the other input nodes.
* Condition sets store the recordings they apply to instead of a rule for BIDS entities
  or file names. Saved rules keep working until you open **BIDS > Events and
  conditions...** and confirm it with **OK**. They then become the recordings they select,
  so check recordings you add to the dataset later in the condition set. Older versions
  of mne-nodes read these condition sets, too.

### ✨ Added

* Rename a node with `F2` or **Rename node...** in its context menu, e.g. to tell
  several nodes of a function apart. Only the title changes: results and the pipeline
  file keep the original name, which is shown when you hover over the title. Older
  versions of mne-nodes show the original names. See
  [Rename a node](https://marsipu.github.io/mne-nodes/user-guide/pipelines.html#rename-a-node).
* The **Groups** tab of the input node lists the selected groups of all kinds with their
  number of recordings. Click the **x** of a group to remove it from the selection
  or **Clear all** to remove all. Buttons check or uncheck all groups of one kind.
* Click **Selection** or **Options** in the input node to hide or show the recordings and
  groups or the options for running. **View > Compact Nodes** hides both.
* Find nodes by typing: double-click the canvas, press `Tab`, right-click a port or drag
  a connection to the empty canvas. The nodes you add often and those used often in the
  documentation of MNE-Python come first (the latter with the next version of
  mne-functions), and colors show which data they return. See
  [Add nodes](https://marsipu.github.io/mne-nodes/user-guide/pipelines.html#2-add-nodes).
* Open the data of an input in the Python console, not only of an output.
* Plugins can set `usage` for a function, so that rarely used ones are only listed on
  request, see
  [Plugin format](https://marsipu.github.io/mne-nodes/development/plugin_format.html).
* Analyze several datasets with one pipeline: right-click the canvas, choose **Add
  dataset...** and connect the new input node to the same nodes. Each dataset has its own
  selection, groups, conditions and results, and runs by itself. **Run all** processes all
  of them in one run, with recordings of all datasets in parallel. A switch on each node sets
  whether it uses the same parameters for a dataset, its own ones, or skips it. Choose at
  the top of the **BIDS** menu which dataset its entries apply to. See
  [Several datasets](https://marsipu.github.io/mne-nodes/user-guide/pipelines.html#several-datasets).
* Use the data of several datasets in one node with **Together** in its switch, e.g. to
  compare the participants of two studies. Groups, participants and matching recordings
  can be joined, and the results are saved in a folder you choose. See
  [Use several datasets in one node](https://marsipu.github.io/mne-nodes/user-guide/pipelines.html#use-several-datasets-in-one-node).
* Split a pipeline into parallel routes and join them again in shared nodes, e.g. epochs
  around stimuli and around responses. Connections with several routes are drawn as
  parallel lines. Routes that start at the same nodes are matched, e.g. evoked data and
  noise covariances of the same epochs, and conditions which only another route has are
  left out. See
  [Compare analysis routes](https://marsipu.github.io/mne-nodes/user-guide/pipelines.html#compare-analysis-routes).
* Inputs that accept several kinds of data, e.g. raw data, epochs or evoked
  responses, know which one is connected. Outputs returning the same kind of data
  take over its color, only connect to nodes accepting it, and are saved and
  loaded as this data.
* Arguments accepting data or a setting, e.g. a transformation or `"auto"`, have
  both a port and a field in the node. The field is disabled while the port is
  connected.
* Write Python code in the new node **Code**, e.g. to create NumPy arrays. When you
  press **Update ports**, each name you assign becomes an output, and each name you use
  without assigning it an input, e.g. to change epochs in between. With the next version
  of mne-functions, connect arrays to `RawArray`, `EpochsArray` or `EvokedArray` to use
  them as data of MNE-Python. See
  [Write code in a node](https://marsipu.github.io/mne-nodes/user-guide/pipelines.html#write-code-in-a-node).
* Functions with `*args` and `**kwargs` work as nodes: connect several outputs to `*args`
  and enter further keyword arguments in a field, e.g. `method_kw` for spectra. See
  [Data types of ports](https://marsipu.github.io/mne-nodes/development/plugin_format.html#data-types-of-ports).
* Choose colormaps from a list of names, or type another one.
* Plot any data with the new node `plot`. It recognizes the type of the connected data,
  offers the views for it and shows their inputs and parameters, so you no longer need to
  find the plot function for each type. Right-click an output and choose a view under
  **Plot**. The views cover the plot functions of MNE-Python and have their names. Point at
  one to see its documentation. The title of the node shows the type of the data, e.g.
  `plot_evoked`. The separate nodes fully
  covered by them are no longer listed and are removed from the next version of
  mne-functions. Existing pipelines with these nodes work until you update it. See
  [Plot data](https://marsipu.github.io/mne-nodes/user-guide/pipelines.html#plot-data).
* Plot NumPy arrays with the `plot` node, with several lines for arrays with two
  dimensions. The x-axis is another array or set by `tmin`, `tmax` and `tstep`. Save the
  configured plot as a custom node with its Matplotlib code. See
  [Plot arrays](https://marsipu.github.io/mne-nodes/user-guide/pipelines.html#plot-arrays).
* Draw several plots into one 3D figure, e.g. dipoles into an alignment, by connecting the
  figure to the `plot` node together with the data. See
  [Combine 3D plots](https://marsipu.github.io/mne-nodes/user-guide/pipelines.html#combine-3d-plots).
* Plugins can add views to the `plot` node with `"plot_for"` in the configuration of a
  function, and leave parameters out of the first ones shown in a node with `"advanced"`. See
  [Views of the plot node](https://marsipu.github.io/mne-nodes/development/plugin_format.html#views-of-the-plot-node).
* Nodes show their first six parameters and those you changed. A button below them shows
  and hides the others. Choose 3, 6 or all in **Settings > Node Editor**. Long lists of
  parameters have a visible scrollbar.
* Plugins can set the address of a package's online documentation with
  `# mne-nodes-api-url:` before the placeholders of its functions. See
  [Online documentation](https://marsipu.github.io/mne-nodes/user-guide/function_importer.html#online-documentation).
* Check recordings by a regular expression for their file names with a button below lists
  of recordings. See
  [Select recordings](https://marsipu.github.io/mne-nodes/user-guide/data.html#select-recordings).
* The input node shows how many recordings are selected and how long the run is expected
  to take, if its nodes were measured on your device before.
* Runs continue after errors. Only nodes that need the result of a failed node are
  skipped, all others run, also for the other recordings and groups. A button below
  the console opens an overview of all errors and skipped nodes. Scripts print it at
  the end and still end with exit code 1. Disable **Continue after errors** in the
  settings to stop at the first error as before. See
  [When a node fails](https://marsipu.github.io/mne-nodes/user-guide/errors.html#when-a-node-fails).
* The plots of a run open next to each other in one window, where you compare them e.g.
  by route, condition, recording, task or subject. This includes Matplotlib figures, 3D
  plots and the Qt data browser of MNE, also of recordings processed in parallel. Lines
  and brains can get the same scale, and brains share one sidebar with their controls and
  the labels you select.
  Disable
  **Compare plots in one window** in the settings to open each plot
  in a window of its own as before. Plot windows follow the theme of mne-nodes. See
  [Compare plots](https://marsipu.github.io/mne-nodes/user-guide/pipelines.html#compare-plots).
* Plots of a run open when it is finished, as they do not respond before. Plots you have
  to close before the run continues still open right away. Disable **Show plots when the
  run is finished** in the settings to open plots during the run as before. See
  [When plots open](https://marsipu.github.io/mne-nodes/user-guide/pipelines.html#when-plots-open).
* Create an HTML report per recording or group with the new node `html_report`.
  Connect results of any type and the new **figures** output of plot nodes. The report
  also lists the parameters used and opens in your browser. Standalone Python scripts
  create reports, too. See
  [Create reports](https://marsipu.github.io/mne-nodes/user-guide/pipelines.html#create-reports).
* Save the plots of a run as images with the new **Save** button of plot nodes, in the
  folder `plots` of the results. Matplotlib figures can be saved as PNG, PDF or SVG, 3D
  plots and the data browser as PNG. Choose the format and resolution in the settings.
  Turn off the new **Show** button of the node to save plots without opening them.
  Functions are plot nodes if they have "plot" in their name or a figure as output.
  Plugins can change this with `"plot"` in their configuration. The function importer no
  longer adds an output for the figure returned by new plot functions. Existing ones are
  hidden behind **+1** in the node until you need them. See
  [Save plots](https://marsipu.github.io/mne-nodes/user-guide/derivatives.html#save-plots).
* Close the plot windows of a run with **Close plots** below its output, or those of
  all runs with **Close all plots** next to the tabs or in the **View** menu. The run
  then ends as if you closed them one by one. See
  [Close plot windows](https://marsipu.github.io/mne-nodes/user-guide/pipelines.html#close-plot-windows).
* Plugins can list the files a FreeSurfer node writes in `subject_files`. If they
  exist, but were not made by mne-nodes, the node is skipped instead of failing. If any
  is missing, or `recon-all` ran later, it runs and replaces them, even if **Overwrite
  files** is off. See
  [Files of a subject](https://marsipu.github.io/mne-nodes/development/freesurfer.html#files-of-a-subject).
* Nodes that only write files of a FreeSurfer subject, e.g. `watershed_bem` or
  `recon-all`, are skipped if their files exist and no parameter of them or a
  previous node changed. See
  [When nodes run again](https://marsipu.github.io/mne-nodes/user-guide/freesurfer.html#when-nodes-run-again).
* Runs can process several recordings at the same time and divide a configurable
  number of CPU cores among them. Steps shared by recordings of a subject, e.g.
  watershed, run only once. Enable **Process recordings in parallel** in the
  settings and leave `n_jobs` of nodes empty. The number of recordings is chosen
  from the time they are expected to take and the memory available. Plugin functions should have an
  `n_jobs` parameter instead of setting it in the code. See
  [Run recordings in parallel](https://marsipu.github.io/mne-nodes/user-guide/pipelines.html#run-recordings-in-parallel).
* When a run ends, its tab shows an overview with the result, time and memory of each
  recording and all errors. **Show console** opens the output again. See
  [See the results of a run](https://marsipu.github.io/mne-nodes/user-guide/pipelines.html#see-the-results-of-a-run).
* A **Stop** button below the output ends a run and shows its overview.
* A dialog explains why a run processes recordings in parallel or one after another,
  with the expected time of each option. Click on e.g. **4 in parallel** in the status
  bar or on **Why?** in the overview.
* The status bar of the main window shows the CPU and memory in use on the device.
* Tracebacks are colored in the console, the overview of a run and error dialogs.
* To follow a recording processed in parallel, open its output with the button next to
  its progress bar.
* A status bar in the console shows the progress of a run, the recordings being
  processed and the estimated time left, based on the time each node took on your
  device before. Scripts run in a terminal show the same with progress bars. See
  [Follow the progress](https://marsipu.github.io/mne-nodes/user-guide/pipelines.html#follow-the-progress)
  and
  [Time and memory of a run](https://marsipu.github.io/mne-nodes/user-guide/pipelines.html#time-and-memory-of-a-run).
* Runs stop or postpone recordings before the memory is used up, which can freeze
  the system. Disable **Watch memory** in the settings to turn this off.
* Trees, e.g. of recordings and groups, have buttons to expand and collapse all
  branches.
* Choose the dataset for the welcome tour: the MNE sample data, a small EEG
  dataset of three participants (about 25 MB) or the tiny BIDS dataset, which
  comes with mne-nodes and needs no download. The dialog shows which datasets
  are already on your computer. See
  [Example datasets](https://marsipu.github.io/mne-nodes/user-guide/data.html#example-datasets).
* Select text in the console with the mouse and copy it with `Ctrl+C`. A button in
  its upper-right corner copies the last lines of the output, 1000 unless you
  change **Lines to copy** in the settings.
* Assign fsaverage or another brain to participants with **Assign template
  brain...** in the **Coregistration** tab, e.g. if they have no MRI, but also instead
  of their own reconstruction. fsaverage is downloaded if necessary. See
  [Participants without an MRI](https://marsipu.github.io/mne-nodes/user-guide/coregistration.html#participants-without-an-mri).
* **Add from events...** in **BIDS > Events and conditions** turns events into
  conditions of the same name, so that you don't have to define each. See
  [Define conditions](https://marsipu.github.io/mne-nodes/user-guide/conditions.html#define-conditions).
* `recon-all` is a built-in node, so FreeSurfer reconstructions need no plugin. It is
  skipped for subjects that already have a finished reconstruction. See
  [Run FreeSurfer](https://marsipu.github.io/mne-nodes/user-guide/freesurfer.html#run-freesurfer-from-mne-nodes).
* **About > About this system** shows your device, the versions of the installed packages
  and the time and memory measured for nodes in earlier runs.
* Delete FreeSurfer subjects with **Delete selected...** in the **Reconstructions**
  tab of **BIDS > FreeSurfer and coregistration...**. See
  [Use existing reconstructions](https://marsipu.github.io/mne-nodes/user-guide/freesurfer.html#use-existing-reconstructions).
* **Open in FreeView** in **BIDS > FreeSurfer and coregistration...** shows the T1
  image and surfaces of a FreeSurfer subject.
* Functions of MNE-Python that need FreeSurfer, e.g. `make_scalp_surfaces`, are
  detected by **Add Package API...** and run in the FreeSurfer environment.
* Plugin functions can ask for the recording and condition they are called for with
  `current_recording()` and `current_condition()` from `mne_nodes`, e.g. to look up
  settings of a recording. See
  [Current recording](https://marsipu.github.io/mne-nodes/development/plugin_format.html#current-recording).
* Functions can run once per participant (`"target": "subject"`), e.g. to average the noise
  covariances of all sessions. Later nodes run per recording again with this result. With
  `"target": "all"`, a function runs once for all selected groups, e.g. to compare them. See
  [Recordings, subjects and groups](https://marsipu.github.io/mne-nodes/development/plugin_format.html#recordings-subjects-and-groups).
* Functions of groups can find out which recording each item of their data belongs to.
  With `average_subjects`, `by_subject` and `current_group`, plugins average repeated
  recordings of a subject first, so that all subjects count equally, see
  [Subjects of a group](https://marsipu.github.io/mne-nodes/development/plugin_format.html#subjects-of-a-group).

### 🔧 Changed

* Reporting an error on GitHub from the error dialog requires a short description of
  what you did. The dialog also suggests attaching an anonymized data sample, see
  [Attach a data sample](https://marsipu.github.io/mne-nodes/user-guide/errors.html#attach-a-data-sample).
* Optional inputs of nodes are recognizable by their label in italics and their dashed
  ring, see
  [Build a pipeline](https://marsipu.github.io/mne-nodes/user-guide/pipelines.html).
* The menus of the canvas and of ports no longer list all functions in nested menus. The
  canvas has a short menu with **Add node...**, **Code**, **Plot**, **Report** and the
  Python console. Ports open the search for nodes, with **Console** instead of
  **Open in console**.
* Opening data in the Python console inserts the code and waits for `Enter` instead of
  loading right away, e.g. as many recordings take long. **Load data** still loads at once.
* Double-click a node of an MNE-Python function to open its online documentation in the
  browser instead of its code. See
  [View and edit the code of a node](https://marsipu.github.io/mne-nodes/user-guide/plugins.html#view-and-edit-the-code-of-a-node).
* Parameters in nodes are narrower. The type of parameters accepting several types is
  chosen with the button behind the value. Arrays are entered in one row, e.g.
  `0.1, 0.2`, and the table for them and the editor for functions open with a button.
* The **Help** menu is now called **About**.
* The buttons at the top of the input node open the entries of the **BIDS** menu for its
  dataset: **Folders**, **Recordings**, **FreeSurfer** and **Conditions**. Choose the
  dataset itself in **Folders**. The **Groups** tab has a color, and the number of
  selected groups is shown with that of the recordings.
* Recordings are selected in the same tree everywhere, also for condition sets and custom
  groups, instead of by BIDS entities in a separate view. Use **Group by** and check a
  branch, e.g. a session. If no recordings are selected, this is highlighted. A new
  condition set applies to no recordings until you check some.
* While the input node checks a changed selection, e.g. of many recordings, its lists are
  grayed out with a spinning wheel.
* The **BIDS** menu is shorter. **Set BIDS root**, **Derivative storage**, **Code
  storage** and **FreeSurfer subjects directory** are now in **BIDS > Dataset
  folders...**, which shows all folders of the dataset. **Import recordings**,
  **Manage recordings**, **Data overview** and the example datasets are tabs of
  **BIDS > Recordings...**. **Import FreeSurfer subjects** and **Coregistration** are
  in **BIDS > FreeSurfer and coregistration...**.
* The FreeSurfer setup is in **Settings > FreeSurfer**, since it belongs to your
  computer and not to a dataset. **Check FreeSurfer** also runs a short FreeSurfer
  command and tells you if the license is missing. The installation instructions can be
  collapsed, and the found FreeSurfer and Python are shown in separate fields. See
  [Run FreeSurfer from mne-nodes](https://marsipu.github.io/mne-nodes/user-guide/freesurfer.html#run-freesurfer-from-mne-nodes).
* A new run reuses the tab of a finished run and replaces its output. Another
  tab opens only while a run is still in progress. The tabs are named **Run 1**,
  **Run 2** and so on instead of **Process 0**.
* The console stays where it is when you scroll up during a run, instead of
  jumping to each new line. Scroll to the end to follow the output again.
* The console has a close button. Show it again with **View > Console** or `C`.
* The **Example datasets** tab replaces **Add Sample BIDS Data** and offers
  the same datasets. It only writes to an empty folder or an earlier copy of the
  dataset, so files of another dataset are not replaced.
* The coregistration view lists the recordings of the selected group next to
  the groups, with a check mark for each that has a transformation, and shows the
  path of the transformation in a field of its own. Both were part of a long text
  before.
* Unavailable outputs of the input node are always shown dimmed, with the reason in
  their tooltip, instead of being hidden or folded behind **+N**. See
  [Associated data](https://marsipu.github.io/mne-nodes/user-guide/data.html#associated-data).
* **Edit...** in the plugin manager shows the code of one function at a time. Choose
  it above the code or type to search for it. Code outside of functions and the files
  of the package, e.g. `pyproject.toml`, are kept, but no longer shown. Edit them with
  another editor and import packages within the functions. See
  [Edit a plugin](https://marsipu.github.io/mne-nodes/user-guide/plugins.html#edit-a-plugin).
* If two plugins provide the same function, you only choose which plugin's version to
  use, for each function or for all at once. Keeping both under another name is no
  longer offered, but pipelines that already do so still work. Rename a function in
  the editor of its plugin instead.
* Buttons keep their size instead of filling the width of dialogs and panels.
* The Python console opens right away and tells what it is waiting for and which data
  it loads.
* Nodes can no longer be dragged onto other nodes. They stop next to them.
* The coregistration view opens faster for datasets with many FIF recordings. It, the
  import of recordings and **Events and conditions** also read several files at the
  same time, which saves time on slow drives, e.g. network drives.
* **About mne-nodes** is now the last entry of the **About** menu.

### 🗑️ Removed

* The standalone application no longer contains the package `snirf`, the parts of Qt
  that are only available under the GPL, e.g. Qt Charts and Qt Quick 3D, and the
  developer tools of Qt. mne-nodes does not use them, and MNE-Python still reads SNIRF
  files. Install mne-nodes into a
  [Python environment](https://marsipu.github.io/mne-nodes/installation.html#python-environment)
  if a plugin needs them.

### 🐛 Fixed

* A new node starts with the default parameters. Before, it took over those of a
  deleted node with the same name.
* `by_subject` and `average_subjects` also work in functions getting the data of all
  routes at once.
* The overview of the recordings opens much faster for MEG datasets, as the empty-room
  recordings are found without opening every file for each recording.
* Opened lists in nodes are no longer covered by the parameters below them.
* Custom groups can have names with `-`, `_` or `/`, e.g. `A_loud`. Before, nodes for such
  groups failed. The names of their files contain a short code instead of these characters.
* mne-nodes no longer crashes when you clear a number or a pair of numbers in a node, e.g.
  to set `vlim` to None.
* Parameters accepting several types are no longer cut off and show all their buttons after
  you choose another type. Values which don't fit the chosen type, e.g. after resetting
  them, no longer cause an error.
* A clicked node no longer jumps to a place far away on the canvas, e.g. after another
  node was dragged at its upper or left edge or with the Alt key pressed. Clicking a node
  with a slightly moving mouse no longer moves it.
* Nodes can also be dragged at the labels of their ports. Before, they didn't follow the
  mouse from there.
* The canvas no longer slowly zooms in when it is resized, e.g. by the status bar.
* Connections routed around nodes no longer run across nodes if some of them are close
  to each other, and are spread apart right after connecting nodes. Nodes that aren't
  in their way no longer change their route.
* Nodes for groups with an unconnected required input no longer prevent a run if no group
  is selected. The message about such inputs names nodes by their shown titles.
* Adding or removing a node without connections no longer checks again which results
  are up to date.
* A node which changes its size, e.g. when a pipeline is opened, no longer re-arranges
  the whole graph. Only nodes which it would cover make room.
* Large pipelines with connections routed around nodes respond faster.
* Dragging a node over a connection no longer selects the connection, so that **Delete**
  removed both.
* Many arguments of package functions had no widget in their nodes or a port that
  nothing could be connected to, e.g. colormaps, channel names and arrays. More
  argument types are now recognized in docstrings when you import functions.
* A function entered as code for a parameter that also accepts text, e.g. `method`
  of `Epochs.average`, is still used as a function after reopening the pipeline.
* Nodes with a parameter of several types, e.g. `n_jobs`, are only as large as the
  selected type needs. Before, they left space for the editors of all types.
* If the folder for results is missing, e.g. after you emptied the dataset, canceling the
  question for a new one neither shows an error nor locks the node graph. You are asked
  again when you run the pipeline. The default folder is created again without asking. See
  [Where results go](https://marsipu.github.io/mne-nodes/user-guide/derivatives.html#where-results-go).
* Removing the last recording of a session or participant also removes it from the
  sessions and participants tables if the dataset has a sessions table. References to
  removed recordings in other files of the dataset, e.g. to an empty-room recording, are
  removed too, and the calibration and crosstalk files of a session with its last MEG
  recording.
* Removing or relabelling recordings no longer stops halfway if a table of the dataset
  can't be updated, e.g. while it is open in Excel. The table is kept and a warning is
  logged.
* Relabelling the participant or session of recordings keeps their row in the sessions
  table and the MEG calibration and crosstalk files, and no longer leaves the previous
  participant in the dataset. See
  [Relabel or remove recordings](https://marsipu.github.io/mne-nodes/user-guide/data.html#relabel-or-remove-recordings).
* Saved results are updated when you assign another FreeSurfer subject or change the
  head-to-MRI transformation. Before, e.g. forward solutions of the previous brain
  still counted as up to date.
* Dialogs for installing, updating or uninstalling packages have a **Close** button
  once they are done, instead of a disabled **Cancel** button.
* mne-nodes no longer crashes in rare cases when work in the background ends, e.g.
  loading a file.
* Runs no longer crash at the end after you closed 3D plots and the Qt data browser,
  and closing the data browser no longer fills the console with "Failed to disconnect".
* Errors of FreeSurfer functions show only the traceback of the function, with the
  error in the last line, instead of a second one with the internals of mne-nodes.
* Nodes no longer show the parameter `subjects_dir`, which had no effect. They use
  the directory set with **BIDS > Dataset folders...**, also for similar names like
  `fs_subjects_dir`.
* Parameters named like a folder, e.g. `output_dir`, ask for a folder instead of a
  file, and canceling the dialog keeps the path.
* A detached console can be dragged back into the main window, to its left, right
  or bottom edge.
* Long texts are wrapped instead of making dialogs wider than the screen, e.g.
  after **Add Package API...** in the function importer, when editing the code of
  a plugin or when loading a plugin from a long path.
* The coregistration view reads the digitization of recordings that are not FIF
  files, e.g. BrainVision. It showed an error for them before.
* Adding a node no longer fails if one of its parameters has no default value,
  e.g. an argument without a default that you turned into a parameter in the
  function importer. The parameter starts with a value matching its widget, such
  as an empty list of labels.
* Starting a pipeline with unconnected required inputs shows a warning that names
  them, instead of an error dialog.
* Connections to data that the current dataset lacks, e.g. `raw_er` after switching to
  a dataset without empty-room recordings, are no longer hidden while still being
  used. If none of the selected recordings has the data, **Run** shows a warning that
  names the inputs instead of starting.
* **Remove** in the plugin manager also works for installed plugins, and the plugin
  stays removed from the pipeline instead of being added again at the next start. Add
  it again with **Add** in the plugin manager. See
  [Manage plugins](https://marsipu.github.io/mne-nodes/user-guide/plugins.html#manage-plugins).
* The derivative updates are planned once when a pipeline opens or several things change
  at once, instead of several times and partly at the same time. Moving nodes no longer
  plans them again, unless it changes the order of routes.
* **About > About mne-nodes > Licenses** no longer shows the license of packages such as
  PySide6 and vtk as "Unknown" if they were installed with Conda. It also shows the
  text of the LGPL for PySide6, which is now included in mne-nodes.

## 0.2.2 (2026-12-23)

### 🔄 Compatibility

* Windows that plugins open without a parent no longer get the stylesheet and
  font of mne-nodes, only its light or dark palette. To style a plugin window
  like mne-nodes, give it a parent, see
  [Styling](https://marsipu.github.io/mne-nodes/development/widgets.html#styling).

### ✨ Added

* **Open in console** in the menu of an output loads its data into a Python
  console, e.g. as `evoked`, where you can inspect, plot and process it. Choose
  the recordings or groups to load in the sidebar of the console, which also
  offers all other data saved for them. See
  [Work with data in the console](https://marsipu.github.io/mne-nodes/user-guide/console.html).
* A splash screen shows the progress while MNE-Nodes starts.

### 🔧 Changed

* MNE-Nodes starts faster, because functions of MNE-Python are only imported
  when a node uses them.
* MNE-Nodes has a new logo: a node with the letters and colors of the
  MNE-Python logo. Its icon, e.g. in the taskbar, shows a brain in a node.
* Compact nodes show their gear button in the upper-right corner instead of in a
  row of its own, so they take less space.
* Dialogs have a **Close** button only on macOS, where they can lack a title bar.
  On Windows and Linux, close them with the title bar or `Esc`.
* mne-nodes comes with its own fonts, Source Sans 3 and, for code and the console,
  Source Code Pro. It looks the same on Windows, macOS and Linux. On macOS,
  text is as large as on the other systems.

### 🗑️ Removed

* The setting for the application font. The font size can still be changed.

### 🐛 Fixed

* Windows of other packages opened from mne-nodes, such as the coregistration of
  MNE-Python, keep their own layout and font size. Their fields and buttons were
  cut off before.
* Changes of the font size in the settings apply to all windows and nodes at once.
  Before, most of them kept the old size until the next start.
* macOS no longer reports the downloaded standalone application as damaged. It
  still has to be allowed once with **Open Anyway**. See
  [Open MNE-Nodes on macOS](https://marsipu.github.io/mne-nodes/installation.html#open-mne-nodes-on-macos).
* On macOS, the coregistration dialog, the function importer and the dialogs to
  configure functions have a **Close** button. They could only be closed with the
  Escape key.
* The settings can be opened on macOS, from the **MNE-Nodes** menu.
* Matplotlib figures stay open after a run on macOS until you close them, if
  this is enabled in the settings.
* Parameters with a label picker (`LabelGui`) can be edited again. The picker
  reads the labels of the dataset's FreeSurfer subjects and is more compact, with
  one list to choose from, a filter and the selected labels next to it. Selected
  labels are no longer doubled or hidden after changing the parcellation. The 3D brain
  shows the name of the label under the mouse and stays open when you change the surface.

## 0.2.1 (2026-12-21)

### 🔧 Changed

* The standalone application is installed with an installer instead of being
  extracted from a zip archive: a setup program on Windows, a disk image on
  macOS and Debian and RPM packages on Linux. Installing a new version replaces
  the previous one and keeps your settings. If you extracted an earlier version,
  delete its folder after installing. See
  [Installation](https://marsipu.github.io/mne-nodes/installation.html#standalone-application),
  also for the warnings Windows and macOS show because the installers are not
  signed.
* **Auto-Layout Nodes** places the nodes closer together.

### 🐛 Fixed

* mne-nodes is on PyPI again. Version 0.2.0 could not be uploaded, so
  its changes, listed below, reach PyPI with this version.
* Auto-layout no longer lets pipes that span several columns pass behind the
  nodes between their ends.
* After switching the theme in the settings, newly opened windows and nodes
  show their icons in the colors of the new theme.
* Exporting a script, notebook or project no longer freezes the window: a
  dialog shows the export while it runs. Standalone scripts are created in
  seconds instead of a long wait.

## 0.2.0 (2026-12-20)

### 🔄 Compatibility

* Pipeline files now have format version 2. Input selections, conditions, the
  conditions each node selects, custom groups and FreeSurfer subject mappings
  are no longer stored in the pipeline file, but with the dataset in
  `code/mne-nodes/dataset.json`, see [Folders](https://marsipu.github.io/mne-nodes/user-guide/settings.html#folders).
  A pipeline file of an earlier version moves these settings there when you open
  it with the dataset it was last used with. Settings already stored with the
  dataset are kept. mne-nodes 0.1.1 and earlier warn about pipeline files of
  version 2 and don't see their selections and conditions.
* Nodes store the conditions they select per condition set, e.g.
  `Auditory::target` in `dataset.json`. Plain condition names of earlier
  pipeline files keep selecting the condition in every set defining it until
  you change the node's selection.
* Saved node outputs are named by their node (`desc-<node>`). Results saved by
  earlier versions are reused and renamed when the pipeline runs again.
* Outputs of the same data type connected to one input are routes, which the
  node runs once each, see [Compare analysis routes](https://marsipu.github.io/mne-nodes/user-guide/pipelines.html#compare-analysis-routes).
  Earlier versions ran transforms of the same source converging on an input
  one after another, in their order on the canvas. Opening a pipeline file of
  an earlier version connects these nodes one after another, so they compute
  the same results. mne-nodes 0.1.1 and earlier run such connected nodes the
  same way, but chain or reject routes.
* A function of groups running per condition gets only the members that have
  the condition. Earlier versions passed `None` for the other members, so
  functions that skipped `None` now get shorter lists of the members' data.

### ✨ Added

* Connect several outputs of the same data type to one input to compare
  analysis routes, e.g. evoked data of different conditions. Nodes after them
  run once per route, or get all routes at once, and show the number of
  routes, see
  [Compare analysis routes](https://marsipu.github.io/mne-nodes/user-guide/pipelines.html#compare-analysis-routes).
  Plugin functions get all routes at once with `"all_routes": true` on an
  input, see the [plugin format](https://marsipu.github.io/mne-nodes/development/plugin_format.html#conditions).
* The recordings of the input node are shown in a tree of their BIDS entities,
  e.g. subject and then run, with short labels such as `run-1`. Checking a
  branch checks all its recordings. **Group by** sets the order of the levels,
  and a button next to it shows full file names, see
  [Select recordings](https://marsipu.github.io/mne-nodes/user-guide/data.html#select-recordings).
* The conditions dialog shows the event IDs of the trial types in the dataset's
  `events.tsv`. You can change them after opting in, which is not recommended:
  the changes apply only to the data mne-nodes loads, the dataset stays
  unchanged. See [Conditions](https://marsipu.github.io/mne-nodes/user-guide/conditions.html).
* The conditions of a node are grouped by condition set, with the number of
  selected recordings each set applies to. A condition checked in a set only
  applies to the recordings of that set, also if other sets define it too.
  Tooltips show the events a condition selects, see
  [Select conditions in a node](https://marsipu.github.io/mne-nodes/user-guide/conditions.html#select-conditions-in-a-node).
* Group members can belong to different condition sets, whose conditions a
  node of groups pairs by name. It lists the conditions with the number of
  members having them, and doesn't run if a member has none of them. Members of
  custom groups without these conditions are marked, see
  [Conditions of groups](https://marsipu.github.io/mne-nodes/user-guide/conditions.html#conditions-of-groups).
* Nodes that **Run** doesn't include have a dashed border, with the reason in their
  tooltip, e.g. a node of groups while no group is checked, see
  [Run](https://marsipu.github.io/mne-nodes/user-guide/pipelines.html#5-run).
* The run summary lists the outputs to update, new and skipped, per recording
  with **Details**.
* Each output of a node has its own Save and Overwrite buttons.
* Compact nodes open their parameters in a dialog.
* Dropped nodes snap to the grid or to straight pipes (**View > Snap Nodes**).
* Groups of data types can have their own colors.
* The standalone application can be downloaded from the
  [installation page](https://marsipu.github.io/mne-nodes/installation.html).
* **Help > About mne-nodes** shows the version, links, acknowledgments and the
  use of AI in development. **Licenses** lists the license of mne-nodes and of
  each package it uses, **About Qt** the license of Qt.
* Export a pipeline as a standalone Python script, which runs with MNE-Python
  and the plugins only, without mne-nodes. Parameters, recordings, event IDs
  and conditions are written into the script, and results are saved to a folder
  set at its top, without provenance. Plugin functions taking a condition get a
  small `Condition` class defined in the script. See
  [Standalone scripts](https://marsipu.github.io/mne-nodes/user-guide/sharing.html#standalone-scripts).

### 🔧 Changed

* The settings of a dataset stay the same for every pipeline you use with it
  and come back when you switch back to it. Switching to another dataset no
  longer clears selections and groups.
* The code mne-nodes generates to run a pipeline is saved in the dataset's
  `code/mne-nodes` folder instead of `~/.mne-nodes`. If the dataset can't be
  written, mne-nodes asks for another folder for the code and the settings of
  the dataset, and for derivatives, see
  [Folders](https://marsipu.github.io/mne-nodes/user-guide/settings.html#folders).
* New visual design that looks the same on every system, with icons from one
  set that grow with the font size.
* Optional parameters show an empty value as "None" with a clear button instead
  of a checkbox. Each number of a pair can be None on its own, e.g.
  `baseline=(None, 0.3)`.
* Condition names of lowercase letters and digits are used unchanged in file
  names.
* Renaming or removing a condition updates the nodes selecting it. A node after
  another node selecting conditions offers only the conditions selected there,
  and runs for all of them without a selection, see
  [Select conditions in a node](https://marsipu.github.io/mne-nodes/user-guide/conditions.html#select-conditions-in-a-node).
* Recordings with identical digitization share one coregistration
  transformation.
* The run summary no longer shows the number of unsaved outputs.
* **File > Export Pipeline...** (`Ctrl+E`) opens one dialog for all exports:
  Python script, Jupyter notebook, standalone Python script and project. It
  replaces the four export entries of the **File** menu. The complete and the
  reproducible project are one project export; **Lock all package versions**
  makes it reproducible. See
  [Share a pipeline](https://marsipu.github.io/mne-nodes/user-guide/sharing.html#share-a-pipeline).
* Generated code starts the code of each node with a comment naming the node
  and the summary line of its function, and notebooks show this summary under
  the node's heading. Turn it off in the export dialog. Node functions are
  called as `nodes.filter_raw(...)` instead of being assigned one by one at the
  top of the script. Scripts exported earlier still run; scripts exported now
  need this version of mne-nodes.

### 🐛 Fixed

* Connections that would form a cycle are rejected with a warning, since such
  a pipeline can't run. Arranging the nodes of an older pipeline with a cycle
  no longer fails, also not when a node's widgets resize.
* Running a pipeline no longer changes the folders of the device or the
  pipeline opened at the next start, and runs also when another pipeline was
  opened last. Running the welcome tour's pipeline again failed, and closing
  mne-nodes during the tour made the next start fail.
* Selecting recordings by BIDS entities offers all entities, also those that
  all recordings share, e.g. the subject of a single recording. Without checked
  values, all recordings are selected, which the count now says.
* A node selecting conditions after another such node no longer gets empty
  data.
* Removed conditions no longer stay checked in a node, e.g. after **Define
  conditions…**, and conditions checked in a node are no longer checked in other
  nodes of the same function.
* Chained nodes of the same data type, e.g. two filters, no longer overwrite
  each other's saved file.
* Pipe arrows point in the direction of the data flow.
* The mouse wheel and touchpad scroll lists and panels inside nodes instead of
  zooming the node graph, which they still zoom elsewhere.
