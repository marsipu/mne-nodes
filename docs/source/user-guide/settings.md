# Settings

Click **Settings** in the menu bar, or on macOS in the **MNE-Nodes** menu
(Cmd+,). Changes are saved and applied immediately;
only the window size needs a restart.

![The settings dialog](../_static/screenshots/linux/settings.png#only-light)
![The settings dialog](../_static/screenshots/linux/settings-dark.png#only-dark)

| Tab | Options |
| --- | --- |
| **Appearance** | Theme, font size, colors of the kinds of data, and window size at startup |
| **Node Editor** | Style of the connections between nodes, compact nodes, snapping of dropped nodes and the number of parameters nodes show at first |
| **Console** | Word wrap, number of lines to copy |
| **Plots** | Keep plot windows open or close them immediately. [Compare plots](pipelines.md#compare-plots) in one window. Show plots [when the run is finished](pipelines.md#when-plots-open). Format and resolution of [saved plots](derivatives.md#save-plots) |
| **Pipeline** | Free memory early: delete results after their last use in long pipelines. [Continue after errors](errors.md#when-a-node-fails). CPU cores and [process recordings in parallel](pipelines.md#run-recordings-in-parallel). [Watch memory](pipelines.md#time-and-memory-of-a-run) |
| **FreeSurfer** | [Installation instructions and a check](freesurfer.md#run-freesurfer-from-mne-nodes) of FreeSurfer |

The connection style, compact nodes, snapping and word wrap are also in the
**View** menu.

mne-nodes looks the same on Windows, macOS and Linux. To change single colors of
the theme, for example the accent color, add them to `theme_colors` in
`settings.json`, e.g. `"theme_colors": {"accent": "#8a63d2"}`. This file is in
`%APPDATA%\mne-nodes` on Windows, `~/Library/Application Support/mne-nodes` on
macOS and `~/.config/mne-nodes` on Linux. The names of all colors are in
`mne_nodes/gui/gui_theme.py`. They apply after a restart or after choosing a
theme.

## Folders

Settings and folders belong to this device, not to the pipeline file.

**BIDS > Dataset folders...** shows and changes all of them. Changes apply
immediately, and existing files are not moved.

![The dataset folders](../_static/screenshots/linux/dataset-folders.png#only-light)
![The dataset folders](../_static/screenshots/linux/dataset-folders-dark.png#only-dark)

| Folder | Contains | Default in the dataset |
| --- | --- | --- |
| **BIDS dataset** | The [dataset](data.md) | |
| **Results (derivatives)** | The [results](derivatives.md) | `derivatives/mne-nodes` |
| **Settings and code** | The settings of the dataset and the pipeline code | `code/mne-nodes` |
| **FreeSurfer subjects** | The [reconstructions](freesurfer.md) | `derivatives/freesurfer` |

When you open another pipeline, you choose whether to keep the current dataset.

The settings of a dataset are stored with it in `code/mne-nodes/dataset.json`:
its input selections, conditions, the conditions each node selects, custom
groups and FreeSurfer subject mappings. BIDS leaves the `code` folder to tools,
and the recordings stay unchanged. So the settings travel with the dataset, are
the same for every pipeline you use with it and are used again when you switch
back to it. The code mne-nodes generates to run a pipeline is saved in this
folder too.

mne-nodes needs to write to the `code/mne-nodes` and derivatives folders. If
the dataset is read-only, for example on a shared drive, it asks for other
folders when you open a pipeline or run it. The settings of the dataset are
then saved in the folder you choose, and a pipeline runs only with saved
settings.

If a folder is missing, for example after moving to another device, mne-nodes
asks for its new location. If you choose the same dataset (by its BIDS name),
results inside the dataset move with it. For another dataset, you are asked
whether to reset the output folders. For a missing separate folder, you
choose between the folder inside the dataset and another folder.

If setup cannot finish, for example at startup or when you open another
pipeline, the window stays open with the error. The node graph is locked until
you have fixed the folders with **BIDS > Dataset folders...**.
