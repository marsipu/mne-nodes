# Datasets and recordings

mne-nodes reads recordings from a [BIDS](https://bids.neuroimaging.io/) source
dataset. You can use an existing dataset or import original recordings into a
new or existing dataset.

**BIDS > Recordings...** contains everything about the recordings in tabs. The
**Recordings** button at the top of the input node opens it, too. The buttons next to
it open the other entries of the **BIDS** menu for the dataset of this node.

![The recordings dialog with the overview](../_static/screenshots/linux/data-overview.png#only-light)
![The recordings dialog with the overview](../_static/screenshots/linux/data-overview-dark.png#only-dark)

## Import recordings

Open **BIDS > Recordings...** and select the **Import** tab. Select an
empty folder for a new source dataset, or an existing raw BIDS dataset to add
to it. Add one or more original MEG, EEG or intracranial EEG recordings with
**Add recordings...**, or drop files and folders onto the tab or the main window. **Add
folder...** adds a directory-based recording such as CTF `.ds`, or all
recordings in a folder and its subfolders. Files that MNE-Python cannot read
as a recording are skipped and listed. Keep companion files together, for
example the `.vhdr`, `.vmrk` and `.eeg` files of a BrainVision recording.

Review the suggested labels:

* **Participant** identifies the person. The generated numbers are placeholders,
  not information inferred about the person. Recordings from the same person
  should have the same participant label.
* **Task** describes the activity, for example `rest`. The initial `task` label
  is a placeholder.
* **Session** and **Run** distinguish visits and repeated recordings when
  needed. Run is a positive number. Labels use letters and digits only.
* **Line Hz** is the power-line frequency; a value already present in the
  recording is filled in. Leave it empty if unknown.

Expand **Label assistance** to apply a filename pattern such as
`{subject}_{task}_{run}` to the complete filename without its extension.
Python regular expressions with named groups also work. **Infer sessions**
groups recordings of the same participant by digitization, or by recording
date when digitization is absent; review the suggested sessions.

Import copies or converts the recordings using
[MNE-BIDS](https://mne.tools/mne-bids/), selects them for analysis, and leaves
the originals untouched. It preserves existing recordings and participant
metadata, and stops if labels or shared coordinate files conflict. Do not edit
the destination from another application while import is running. Some formats
require loading the recording into memory for conversion.

!!! warning
    Import does **not** anonymize the recordings or their metadata. Review the
    resulting dataset for identifying information before sharing it, and check
    it with a BIDS validator. Annotations are imported as events, but triggers in
    stimulus channels are not automatically extracted.

Processing results are separate from the source recordings; see
[Save results](derivatives.md).

## Relabel or remove recordings

The **Relabel or remove** tab lists the
recordings of the dataset. Edit their participant, task, session or run and
choose **Apply labels**, or select recordings and choose **Remove selected...**.

Relabelling rewrites a recording under its new name with MNE-BIDS and keeps
its sidecars, events and table rows. Its [saved results](derivatives.md) are
renamed with it and stay available, but the next pipeline run recomputes them
because the recording's identity changed. Selections, custom groups, condition sets and
FreeSurfer-subject assignments follow the new name. Relabelling stops if a
recording with the new labels already exists; to swap two recordings' labels,
first give one of them a temporary label.

With a new participant or session label, the row of the session in the sessions table and
its MEG calibration and crosstalk files are copied to the new session. Once the previous
session or participant has no data left, it is removed from the dataset. It is kept if
information would be lost, i.e. if the new session already has different values or files,
or if you removed the session label of a session listed in the sessions table.

Removing deletes the recording's files and its row in the scans table. References to it
in other files of the dataset, e.g. to a removed empty-room recording, are removed too.
The calibration and crosstalk files of a session are removed with its last MEG recording.
Once a session or participant has no data left, its folder and its row in the sessions or
participants table are removed as well. Participants with other data, e.g. an MRI, are
kept. You can delete the saved results of the recording as well. Removal cannot be undone.

## Example datasets

The **Example datasets** tab of **BIDS > Recordings...** offers public datasets to try mne-nodes with. It
writes the dataset you choose to an empty folder in BIDS format and selects it.

| Dataset | Contents | Download |
| --- | --- | --- |
| MNE sample data | MEG and EEG of one participant, an MRI, a FreeSurfer reconstruction and a head-to-MRI transformation | More than 1 GB |
| EEG motor data | EEG of three participants moving their left or right fist, three runs each, from [EEGBCI](https://physionet.org/content/eegmmidb/1.0.0/) | About 25 MB |
| Tiny BIDS data | Seconds of EEG and MEG of two participants, too short for meaningful results | None |

Datasets you prepared before, e.g. for the welcome tour, are marked **Ready to
use** and are selected where they are. Data that MNE-Python already downloaded are
only converted to BIDS.

![The example datasets](../_static/screenshots/linux/example-datasets.png#only-light)
![The example datasets](../_static/screenshots/linux/example-datasets-dark.png#only-dark)

## Use your own dataset

Click **Folders** on the input node or choose **BIDS > Dataset folders...**. Next to
**BIDS dataset**, click **Choose...** and select the folder that contains
`dataset_description.json`.

```text
dataset/
    dataset_description.json        <- needs Name and BIDSVersion
    sub-01/
        ses-01/
            meg/                    <- or eeg/, ieeg/
                sub-01_ses-01_task-rest_meg.fif
                sub-01_ses-01_task-rest_meg.json
                sub-01_ses-01_task-rest_channels.tsv
            anat/                   <- optional
                sub-01_ses-01_T1w.nii.gz
    derivatives/
        freesurfer/                 <- optional reconstructions
        mne-nodes/                  <- results are saved here
```

* Keep all companion files with a recording, for example the `.vmrk` and `.eeg`
  files of a BrainVision `.vhdr` header.
* The dataset folder must be writable, unless you store
  [results](derivatives.md) and FreeSurfer subjects elsewhere. Raw recordings
  are never modified. mne-nodes stores the settings of the dataset, such as
  selections, groups and conditions, in its `code/mne-nodes` folder, see
  [Folders](settings.md#folders).
* Switching to another dataset resets the folder settings after a confirmation.
  Its selections and groups are those stored with it. No files are moved or
  deleted.

To analyze another dataset together with this one, add it as a second input node, see
[Several datasets](pipelines.md#several-datasets).

## Select recordings

Choose the recordings to process in the tab of their datatype. The same list
is used for [condition sets](conditions.md#define-conditions) and custom groups.
The recordings are nested by the entities that tell them apart, e.g. subject
and then run, so each row shows only a short label such as `run-1`. Check a
subject or session to check all of its recordings. **Group by** sets the order
of the levels, and the label button next to it shows the full file names; both
apply to all lists of recordings.

To check recordings by their file names, click the button with the regular
expression, enter one, e.g. `run-0[12]`, and press Enter. This replaces the
recordings checked before.

The number of selected recordings and groups is shown below the list, and highlighted
if you have to select some first. Hover over it to see the names of the groups. Recordings added to the dataset later are not selected
automatically.

![The input node with a checked recording](../_static/screenshots/linux/select-recordings.png#only-light)
![The input node with a checked recording](../_static/screenshots/linux/select-recordings-dark.png#only-dark)

To process recordings together, switch to **Groups** and group them by subject,
session, run, task, or your own custom groups. To fill a custom group, select its
recordings the same way.

The selected groups of all kinds are listed below, with their number of recordings.
Click the **x** of a group to remove it from the selection, or **Clear all** to remove
all of them. The buttons below the list check or uncheck all groups of the shown kind.

![The Groups tab of the input node](../_static/screenshots/linux/groups.png#only-light)
![The Groups tab of the input node](../_static/screenshots/linux/groups-dark.png#only-dark)

## Associated data

Besides the recordings, the input node offers data that belongs to them. You
do not select it separately.

| Port | Provides | Needs |
| --- | --- | --- |
| `info` | Measurement info | The recording |
| `events`, `event_id` | Events and their IDs | Trial types in the recording's `_events.tsv` |
| `anat` | Anatomical image | A matching T1w image |
| `subject` | FreeSurfer subject | A [reconstruction](freesurfer.md) |
| `trans` | Head-to-MRI transformation | A [coregistration](coregistration.md) |
| `raw_er` | Empty-room recording | An associated MEG empty-room recording |

A dimmed port is missing or ambiguous for at least one selected recording.
Hover over it for the reason. Its connections are kept, e.g. when you switch to
another dataset. If none of the selected recordings has the data a node needs,
**Run** names the node and input in a warning instead of starting. If only some
recordings lack it, the run continues with the others, see
[When a node fails](errors.md#when-a-node-fails).

Nodes that run once per group get this data as a list with one entry per
recording, e.g. each recording's own FreeSurfer subject.

Recordings of one dataset can have different events and event IDs. If the
events are not documented in the dataset, find them with a node instead, e.g.
with `mne.find_events`, see [Events and conditions](conditions.md).

## Check what is available

The **Overview** tab of **BIDS > Recordings...** lists what was found for every recording.
Hover over a cell for details, and click **Refresh** after adding files outside
the application.

!!! warning
    A match by file name does not prove that an MRI or a transformation belongs
    to the participant or is correct.
