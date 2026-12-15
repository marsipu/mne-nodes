# Settings

Click **Settings** in the menu bar. Changes are saved and applied immediately;
only the window size needs a restart.

![The settings dialog](../_static/screenshots/linux/settings.png)

| Tab | Options |
| --- | --- |
| **Appearance** | Theme, style, font, font size, and window size at startup |
| **Node Editor** | Style of the connections between nodes |
| **Console** | Word wrap |
| **Plots** | Keep plot windows open or close them immediately |
| **Pipeline** | Free memory early: delete results after their last use in long pipelines |

The connection style and word wrap are also in the **View** menu.

## Folders

Settings and folders belong to this device, not to the pipeline file.

| Menu entry | Sets |
| --- | --- |
| **BIDS > Set BIDS root...** | The [dataset](data.md) |
| **BIDS > Derivative storage...** | The folder for [results](derivatives.md) |
| **BIDS > FreeSurfer subjects directory...** | The folder with [reconstructions](freesurfer.md) |

When you open another pipeline, you choose whether to keep the current dataset.

If a folder is missing, for example after moving to another device, mne-nodes
asks for its new location. If you choose the same dataset (by its BIDS name),
its selections are kept and results inside the dataset move with it. For another
dataset, you are asked whether to reset them. For a missing separate folder, you
choose between the folder inside the dataset and another folder.

If setup cannot finish, for example at startup or when you open another
pipeline, the window stays open with the error. The node graph is locked until
you have fixed the folders from the **BIDS** menu.
