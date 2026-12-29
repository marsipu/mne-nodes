# Coregistration

Coregistration aligns the head position of a recording with the MRI of the
participant. The result is the transformation behind the `trans` port of the
input node.

You need digitized head points with fiducials in the BIDS dataset and a
[FreeSurfer reconstruction](freesurfer.md) of the participant, or a
[template brain](#participants-without-an-mri).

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
   participant, even if it was selected automatically, or the template brain you
   want to use.
3. Click **Automatic coregistration**, or fit by hand with **Manual
   coregistration / inspect**.
4. You can inspect the alignment in the manual window. Usually to enable the GUI, you have to set "Lock Fiducials" to enable the coregistration. Then choose **Save to
   derivatives**.

The transformation is saved for every recording of the group.

!!! warning
    A check mark means that a transformation exists, not that it is correct.

## Participants without an MRI

Without an MRI of a participant, you can use a template brain, usually
[fsaverage](https://mne.tools/stable/documentation/datasets.html#fsaverage), or
another reconstruction of the dataset. You can also use it instead of the
participant's own reconstruction, e.g. to analyze all participants with the same brain.

1. Click **Assign template brain...** in the **Coregistration** tab. The dialog lists
   all participants with the brain they use, marked with *(own)* if it is their own
   reconstruction. Those whose recordings have no brain yet are checked.
2. Choose the brain and click **Assign**. It applies to all recordings of the checked
   participants. If fsaverage is not in the FreeSurfer subjects directory yet, it is
   downloaded with MNE-Python and copied there, which takes about 760 MB.
3. Select each group, click **Automatic coregistration** and inspect the result as
   described [above](#fit-and-inspect). Assigning a brain does not create a
   transformation.

![The dialog to assign a template brain](../_static/screenshots/linux/template-brain.png#only-light)
![The dialog to assign a template brain](../_static/screenshots/linux/template-brain-dark.png#only-dark)

Keep in mind:

* Source locations are less accurate than with the participant's own MRI.
* The fit only rotates and shifts the head, it does not scale the brain to its
  size. If the sizes differ much, create a scaled brain outside mne-nodes, e.g. with
  `mne coreg` or `mne.scale_mri`. Then
  [import](freesurfer.md#use-existing-reconstructions) and assign it like any other
  brain.
* Recordings without digitization can be assigned a brain, but can't be
  coregistered here.
* A transformation belongs to one brain. If you assign another one, fit the
  transformation again. The next run then updates the forward solutions and what
  depends on them, see [Save results](derivatives.md#when-results-are-overwritten).

Assigning a brain never changes the participant's own reconstruction. The assigned
brain stays in use, also if an own reconstruction becomes available later. To use the
own reconstruction again, choose **None (remove the assignment)** as the brain and fit
the transformation again.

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
