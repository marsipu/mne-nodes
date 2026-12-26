# Coregistration

Coregistration aligns the head position of a recording with the MRI of the
participant. The result is the transformation behind the `trans` port of the
input node.

You need digitized head points with fiducials in the BIDS dataset and a
[FreeSurfer reconstruction](freesurfer.md) of the participant.

## Fit and inspect

Open **BIDS > FreeSurfer and coregistration...** and select the **Coregistration**
tab.

![The Coregistration tab with a digitization group](../_static/screenshots/linux/coregistration.png#only-light)
![The Coregistration tab with a digitization group](../_static/screenshots/linux/coregistration-dark.png#only-dark)

1. Select a group. Recordings of one subject and session share a group only
   if their digitization is identical in every point, so one transformation
   applies to all of them. **Recordings of the group** lists them and marks
   those with a transformation. The path of the transformation is shown below.
2. Choose the **FreeSurfer subject**. Check that it really is this
   participant, even if it was selected automatically.
3. Click **Automatic coregistration**, or fit by hand with **Manual
   coregistration / inspect**.
4. You can inspect the alignment in the manual window. Usually to enable the GUI, you have to set "Lock Fiducials" to enable the coregistration. Then choose **Save to
   derivatives**.

The transformation is saved for every recording of the group.

!!! warning
    A check mark means that a transformation exists, not that it is correct.

## Shared transformations

If only some recordings of a group have a transformation, for example one
from earlier software, mne-nodes saves it for the others when you open the tab. If
the recordings already have different transformations, nothing is saved and
the dialog asks you to inspect the group and save one transformation for all
of it.

Transformations are saved per recording in the
[results folder](derivatives.md). You are asked before a file is replaced.

The transformation between the MEG device and the head, measured with the
head position coils, is part of each recording and differs between them. The
forward solution takes it from the recording's own measurement info.
