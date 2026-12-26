# FreeSurfer

MRI-based steps such as BEM models and
[coregistration](coregistration.md) need a FreeSurfer reconstruction of the
participant, called a subject. For participants without an MRI, you can
[assign a template brain](coregistration.md#participants-without-an-mri) such as
fsaverage.

Reconstructions are in **BIDS > FreeSurfer and coregistration...**. The setup of
FreeSurfer itself belongs to your computer and is in **Settings > FreeSurfer**.

## Use existing reconstructions

mne-nodes looks for subjects in `<BIDS-root>/derivatives/freesurfer`, or in
its `subjects` folder if there is one. The **Reconstructions** tab lists them.

| Your reconstructions are | Do this |
| --- | --- |
| In another folder you want to keep using | Choose it as **FreeSurfer subjects** in **BIDS > Dataset folders...**, which the **Reconstructions** tab links to |
| To be copied into the dataset | Click **Import FreeSurfer subjects...** |

The import copies the checked subjects. It never overwrites existing subjects
and never changes the originals.

The fsaverage of MNE-Python already includes BEM surfaces, a BEM solution and source
spaces. An fsaverage from a FreeSurfer installation can lack them. mne-nodes uses an
existing fsaverage as it is. On Windows, a
link to fsaverage that `recon-all` created inside WSL can't be read. Replace it with a
copy of the folder.

![The import dialog with two checked subjects](../_static/screenshots/linux/freesurfer-import.png#only-light)
![The import dialog with two checked subjects](../_static/screenshots/linux/freesurfer-import-dark.png#only-dark)

## Run FreeSurfer from mne-nodes

You need:

* FreeSurfer with a license. On Windows, install it inside
  [WSL](https://learn.microsoft.com/windows/wsl/install), together with MNE.
* The `mne-nodes_freesurfer` [plugin](plugins.md).

Open **Settings > FreeSurfer**, or click **Set up FreeSurfer in the settings** in
**BIDS > FreeSurfer and coregistration...**. Expand **Installation instructions** for
the steps. **Check FreeSurfer** searches for FreeSurfer and Python and runs a short
FreeSurfer command, which fails if something is missing, e.g. the license. It never
installs anything.

![The FreeSurfer settings](../_static/screenshots/linux/freesurfer-setup.png#only-light)
![The FreeSurfer settings](../_static/screenshots/linux/freesurfer-setup-dark.png#only-dark)

On Linux and macOS, Python functions run in the Python environment of mne-nodes.
On Windows, they need a Python environment with MNE inside WSL:

```console
conda create -n mne --override-channels -c conda-forge mne-base nibabel
conda run -n mne python -c "import mne; print(mne.__version__)"
```

A full MNE installation with its graphical packages is not required for the
watershed BEM.

If something is not found:

* A missing license: get a
  [free license](https://surfer.nmr.mgh.harvard.edu/registration.html) and save it as
  `license.txt` in the FreeSurfer folder, or set `FS_LICENSE` to its path in the
  startup file of your shell.
* **Check FreeSurfer** loads your interactive login shell first, including `.bashrc`, the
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
    before you start it.

For your own functions that need FreeSurfer, enable **Run in FreeSurfer
environment** in the [function importer](function_importer.md).
