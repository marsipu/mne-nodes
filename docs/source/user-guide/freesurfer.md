# FreeSurfer

MRI-based steps such as BEM models and
[coregistration](coregistration.md) need a FreeSurfer reconstruction of the
participant, called a subject.

## Use existing reconstructions

mne-nodes looks for subjects in `<BIDS-root>/derivatives/freesurfer`, or in
its `subjects` folder if there is one.

| Your reconstructions are | Do this |
| --- | --- |
| In another folder you want to keep using | **BIDS > FreeSurfer subjects directory...** |
| To be copied into the dataset | **BIDS > Import FreeSurfer subjects...** |

Nodes always use this directory. Functions with a parameter for it, e.g.
`subjects_dir`, get it from mne-nodes, so their nodes don't show the parameter.

The import copies the checked subjects. It never overwrites existing subjects
and never changes the originals.

![The import dialog with two checked subjects](../_static/screenshots/linux/freesurfer-import.png#only-light)
![The import dialog with two checked subjects](../_static/screenshots/linux/freesurfer-import-dark.png#only-dark)

## Run FreeSurfer from mne-nodes

You need FreeSurfer with a license. On Windows, install it inside
[WSL](https://learn.microsoft.com/windows/wsl/install), together with MNE.

The `recon-all` node is part of mne-nodes. The `mne-functions`
[plugin](plugins.md) adds the functions of MNE that use FreeSurfer, such as
`make_watershed_bem` and `make_scalp_surfaces`. They run in the FreeSurfer
environment without further settings. The former `mne-nodes_freesurfer` plugin is no
longer needed.

**BIDS > FreeSurfer setup...** lists the installation steps, and **Discover**
checks whether FreeSurfer and Python are found. It never installs anything.

![The FreeSurfer setup dialog](../_static/screenshots/linux/freesurfer-setup.png#only-light)
![The FreeSurfer setup dialog](../_static/screenshots/linux/freesurfer-setup-dark.png#only-dark)

On Linux and macOS, Python functions run in the Python environment of mne-nodes.
On Windows, they need a Python environment with MNE inside WSL:

```console
conda create -n mne --override-channels -c conda-forge mne-base nibabel
conda run -n mne python -c "import mne; print(mne.__version__)"
```

A full MNE installation with its graphical packages is not required for the
watershed BEM.

If something is not found:

* **Discover** loads your interactive login shell first, including `.bashrc`, the
  Conda setup and `FS_LICENSE`. It then checks `FREESURFER_HOME`, `recon-all` on
  the `PATH` and the standard FreeSurfer locations.
* Inside WSL, it searches for Python on the `PATH`, in the environments of Conda
  and in the standard Miniconda and Miniforge folders.
* To prefer an installation, set `FREESURFER_HOME` and activate the Python
  environment in the startup file of your shell.

Then connect the input node to the FreeSurfer nodes:

| To | Connect |
| --- | --- |
| Use an existing reconstruction | The `subject` output to the node |
| Create a reconstruction | The `anat` output to `recon-all`, whose `subject` output feeds nodes such as `make_watershed_bem` |

!!! warning
    `recon-all` can take hours and needs a lot of disk space. Check the inputs
    before you start it. It is skipped for subjects that already have a finished
    reconstruction.

### Look at a subject in FreeView

**BIDS > Open subject in FreeView...** opens a subject of the dataset in FreeView, the
viewer of FreeSurfer. It shows the T1 image with the white, pial and BEM surfaces, so
you can check `recon-all` and `make_watershed_bem`. You can keep working in mne-nodes
while it is open. On Windows, this needs WSL 2 with support for
[Linux GUI apps](https://learn.microsoft.com/windows/wsl/tutorials/gui-apps).

### When nodes run again

Nodes such as `make_watershed_bem` or `recon-all` have no output that can be saved.
They write files into the folder of the subject instead. mne-nodes records the
settings in `mne-nodes/<node>.json` in this folder and skips the node in later runs,
until a parameter of it or of a previous node changes, or one of its files is missing.

To run the node every time, turn on **Overwrite files**, the button with the file
icon in the upper-right corner of the node. This also updates the saved results of
the following nodes.

Surfaces that were not created by a run of this version, e.g. by FreeSurfer or MNE
directly, are used as they are: the watershed node is skipped if all its files exist.
mne-nodes doesn't know their parameters, so changing a parameter has no effect on them.
Turn on **Overwrite files** for one run to replace them. If only some of the files
exist, or `recon-all` ran again after they were made, the node fails instead of
replacing them unasked.

For your own functions that need FreeSurfer, enable **Run in FreeSurfer
environment** in the [function importer](function_importer.md). It is enabled
automatically for functions of MNE-Python added with **Add Package API...**.
