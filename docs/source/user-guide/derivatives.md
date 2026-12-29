# Save results

By default, results are only passed from node to node in memory. Turn on
**Save**, the disk button next to an output, to also write it to disk. Each
output has its own button, so for a node with several outputs you can select which outputs to save and which not.

![A node with Save turned on for its epochs](../_static/screenshots/linux/save-results.png#only-light)
![A node with Save turned on for its epochs](../_static/screenshots/linux/save-results-dark.png#only-dark)

The button appears only for outputs that can be saved. mne-nodes
saves and loads MNE data, such as epochs, evoked data or ICA solutions, with
the matching mne-python functions. A plugin can define its own functions for
other data, see [function importer](function_importer.md).

## When results are overwritten

Each saved file gets a JSON file of the same name, which records the source
files, the node's function and its parameters, following the
[BIDS derivatives](https://bids-specification.readthedocs.io/en/stable/derivatives/introduction.html)
standard. When you run the pipeline again, a saved file is only
overwritten if a parameter of its node or of a previous node changed, or if its
input data changed. For nodes that use the `subject` or `trans` output of the input
node, also another FreeSurfer subject or a changed head-to-MRI transformation counts.
Otherwise, the existing file is kept. To overwrite an
output on every run, also turn on **Overwrite**, the button with the file icon
next to its **Save** button; the input node's smart Run also updates affected downstream outputs.
Its [run preview](pipelines.md#5-run) counts new, updated and skipped saved outputs.
Unchanged saved outputs are reused without computation where possible and are
not rewritten when a dependency has to be computed again.

Sidecars also retain the actual processing history of upstream results, including
parameters from other runs when those results are reused. The input node's
**Conflicts** viewer shows which saved settings differ from the current pipeline
and which nodes they affect. The [parameter policy](pipelines.md#parameter-policy)
determines whether
different saved histories may be reused; the policy does not relabel old results
as if they had been produced with current parameters.

Nodes that only write files of a FreeSurfer subject have
[their own button](freesurfer.md#when-nodes-run-again) for this.

## Where results go

Results are stored in `<BIDS-root>/derivatives/mne-nodes`, which mne-nodes
describes as a BIDS derivative dataset in its `dataset_description.json`. To
use another folder, choose it in **BIDS > Dataset folders...**. Existing results are not
moved. Coregistration transformations are stored in the same folder.

If the default folder is missing, e.g. after you emptied the dataset, it is created
again. If another folder you chose is missing, mne-nodes asks for a new one. You can
cancel this and still edit the pipeline or switch to another dataset. You are asked again
when the folder is needed, e.g. when you run the pipeline.

Each saved output gets its own file, named after its recording and its node with
the BIDS entity `desc-`, e.g. `sub-01_task-rest_desc-filterRaw_raw.fif` for the
node `filter_raw`. A second node of the same function, `filter_raw-1`, saves to
`desc-filterRaw1`, so a later node never overwrites the result of an earlier
one. Of a node with several outputs, the output name is added if their suffixes
do not tell them apart. Results per condition add the condition to the label.

Earlier versions of mne-nodes saved results without `desc-`, e.g. as
`sub-01_task-rest_raw.fif`. If the JSON file of such a result names a node of
the pipeline, it counts as that node's saved result, and the next Run renames
it instead of computing it again. Files of nodes that no longer exist keep
their names.

## Start from saved results

When you run only part of a pipeline with **Start selected nodes**, the results
of the skipped nodes are read from this folder. That requires that they were
saved before and that they can be loaded, as described above.
By default, differing or unknown upstream parameter histories cause those
dependencies to be recomputed instead.

!!! warning
    Pipelines that share a results folder can overwrite each other's files.
    Check the folder before you run. Results are saved in the file format of
    their mne-python function, e.g. `_epo.fif`. For data whose format is not
    known, a saved file keeps the extension of the recording.
