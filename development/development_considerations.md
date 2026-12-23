#Development Considerations

## Import
- multiple selection in the import list for multiple files
- BIDS-import (are fsmri and meeg already tied then?)

## Loading-Widgets
- Assign-Widget doesn't need the "Assign" button, it should be enough to just click on the desired list item on the right side
- Maybe Assign with RegExp to simplify the process

## Custom Functions
- Automatic reload on file change with [watchdog](https://github.com/gorakhargosh/watchdog) only if this extra thread doesn't limit performance

## Base-Widgets
- Dict-GUI: When adding multiple rows and editing them, the order ist jumping
- Check-List-GUI: Check item by selection (clicking on name)

## Functions
- change parameter cov_method to MultiTypeGUi (also enable lists)
- add detrend-target, detrend-method parameter

## Parameter-Widgets
- Label-Pick-Widget: extra labels in list are not selected when selected, new selection causes list to disappear

## Object Consistence

**Controller**, **Main-Window** and **Project** are reinitialized as new
objects when changed.
Thus to maintain the reference to the new objects, in most child-widgets these
objects should be accessed from the
top-level object (e.g. Main-Window, depending on use-case).

## QSettings

On Unix, values stored into QSettings **don't** maintain type and are converted
to strings.

## Qt Import Order Safety (Windows)

- Avoid importing GUI-heavy mne-nodes modules before `QApplication` exists.
- In launcher scripts, create `QApplication` first and only then import modules
  like `mne_nodes.gui.main_window`, `mne_nodes.gui.function_widgets`,
  `mne_nodes.gui.node.node_viewer`, or `mne_nodes.gui.parameter`.
- Keep GUI startup code in a `main()` function and protect it with
  `if __name__ == "__main__":` to avoid side effects on import.
- Keep Qt backend selection consistent per process (do not mix bindings).

Reason: importing these modules can trigger deep Qt/C-extension initialization
chains (for example via MNE/qt browser widgets) and can cause fatal access
violations on Windows when done before the Qt application is fully initialized.

## MacOS

- MenuBar
    - at first there was a problem with the native menu-bar on MacOS, which
      rendered the menu-items unclickable
    - last time checked (2021-06-11) with MacOS 10.14 & 10.16 and PyQt 5.12.9
      this issue was gone
- **Modal Dialogs don't have a close-button in the window-top on MacOS!!!**
  Thus every dialog without a "Cancel"-Button derives from
  `BaseDialog` or calls `add_close_button` (`gui/gui_utils.py`), which adds a "Close"-Button on MacOS only.

## Multiprocessing

- stdout and stderr are not StdoutStderrStream anymore
- to capture stdout and stderr into the GUI again, there are several
  possibilities with advantages/disadvantages:
    - Pipe: Quick, but stdout and stderr has to be captured by the same
      FileObject to avoid writing on the pipe simultaneously which results in a
      crash (which seems to be the case when an error is raised in the process)
    - Queue: multiprocessing.queue somehow doesn't work when it is passed to
      pool.apply_async-processes. With Manager().queue() this problem is
      solved, but its adds a lot of GUI-blocking time when Manager is first
      initialized.

## Settings vs. QSettings

There are two ways of storing settings and there usecase depends on if the
setting should be device/OS-dependent:

1. A JSON-File, which is stored inside the Home-Path. Settings which should be
   equal for all devices and operating systems should go here (
   e.g. `img_format` or `show_plots`).
2. QSettings(), which is stored by Qt on an OS-depending location and which may
   differ between devices/OS. Settings which dependent on the device/OS should
   go here (e.g. `n_jobs` or `use_cuda`)

## Nodes

Nodes should improve usability and the representation of the pipeline by the following:

- The order of execution is now clearer and renders the function-dependency
  considerations obsolete.
- The user can now see the input and output of each function.
- Parameters will now go to each function directly, overview only optional
- Using multiple File-Lists or Projets side-by-side will be more easy to handle.

## Custom Functions Overhaul

- Instead of using meeg/fsmri in functions the data-type (which then should be reserved
  namespaces like "meg" or "epochs") can be used. Maybe that makes meeg/fsmri obsolete
  in the end but for group analysis group is still handy.
- meg should be the input-datatype instead of raw, since it is given by bids.
- the outputs (what is returned) and the inputs are matched by name (meg->meg))
- use **type-hints** to determine gui-type of parameters!

## Controller and Project

- The Controller stores settings, custom functions and manages projects
- The Project stores the data-paths and the pipeline
- initially there was the idea to merge Controller and Project, but this would make the
  Controller very complex and e.g. project changes where custom functions/configurations
  want to stay the same would have to be reloaded every time.

## Using MNE-BIDS

- For derivatives, "processing" and "description" in BIDSPath will help to implement
  parameter-presets and custom processing steps

## Plot Overview

- Rather use MNE Report than refine the custom plot overview (slow and interactive
  features not as refined as MNE Report)

## Run from Nodes-Layout
- Each node needs an optional run button (depending on if there is a stored input)
- Each node needs a save-toggle to determine if the output is stored (only if save-function is available).

## A better CodeEditor
- Probably a better code-editor could be achieved using QScintilla, but since is currently only available with PyQt6, the project had to be licensed under GPL v3.

## Parameter-Presets(legacy)
- Parameter-Presets are removed, since comparison of different parameters can be achieved by using multiple nodes with different parameters.

## Input Nodes
- One input node should represent a bids-root, where all data-entities like meg, mri etc. are stored and assigned to each other
- in future, multiple input-nodes as of multiple bids-roots is thinkable. at the moment only one input-node is supported (as bids_root and derivatives_root are stored in Controller)
- For group-analysis, groups can either be determined by the bids-entities (like taks etc.) or there should also be the possibility to assign subjects to groups manually (e.g. for clinical data where the group-entities are not stored in the bids-entities)

## Current ToDo Next:
- [x] config-locks on each get/set are too expensive
- [x] execution order from node-viewer
- [x] parameters by function (config and storage so dict[func][param])
- [x] handle multiple functions with same name in viewer (replacement for p_presets)
- [x] remove p_preset in favor of multiple functions
- [x] remove inputs and rewrite as selected(bids)inputs
- [x] Design input node
- [x] resolve execution_order from node_viewer (remove deprecated node.start)
- [x] implement better execution-order for code creation (like data-type/sub-selection as key/list)
- [ ] implement optional inputs for nodes
- [ ] save features (data and plots)
