# Events and conditions

A condition is a selection of trials, e.g. all trials of auditory stimuli.
Conditions are defined once for the whole pipeline, so that all nodes using
them, e.g. for evoked responses and their source estimates, select the same
trials.

## Events and event IDs

The input node offers the `events` and `event_id` of each recording, if its
`_events.tsv` in the dataset has trial types. See
[Datasets and recordings](data.md#associated-data). Recordings of one dataset
can have different events and event IDs.

Without trial types, find the events with a node instead, e.g. with
`mne.find_events`, and give their values names in
**BIDS > Events and conditions**. The `event_id` port then offers these names.

## Define conditions

Choose **BIDS > Events and conditions...**. The events of all recordings are
read first, which can take a moment. Then add a **condition set**, which defines
event IDs and conditions for a selection of recordings:

- **Recordings**: choose how to select recordings. Check them under
  **Recordings**, select them by **BIDS entities**, such as session or task, or
  by a **Regular expression** for the file name. Entities and expressions also
  select recordings added to the dataset later. Without checked entity values,
  all recordings are selected.
- **Event IDs**: **Show events...** lists the events of the selected
  recordings with their values, names and numbers. For recordings without trial
  types, add names and values here, or add the unnamed values from the events
  list and rename them.
- **Conditions**: name a condition and check its events. Event names can be
  nested with `/`, e.g. `auditory/left`. Checking the tag `auditory` then
  selects the trials of `auditory/left` and `auditory/right`. A metadata query,
  e.g. `response == 'left'`, further narrows down trials of epochs with
  metadata.

If a recording belongs to several condition sets, the first one defining a
condition counts. So one condition name can stand for different events in
different recordings.

## Select conditions in a node

A parameter for conditions lists the conditions of the pipeline. Check the
conditions to use, or click **Define conditions…** to edit them. Without a
selection, all trials are used as the condition `all`.

## Conditions in the following nodes

Selecting conditions affects all nodes after that node. The node itself runs
once per selected condition, e.g. computing one evoked response per condition.
Every node using its results runs once per condition as well, e.g. computing a
source estimate and saving a plot for each condition. For groups, a node gets
the data of all members of one condition, e.g. for a grand average.

Some nodes combine all conditions instead, e.g. a plot comparing them. They run
once and get the data of every condition.

Saved results get a collision-resistant condition label in their file name,
e.g. `sub-01_task-audvis_desc-auditory<id>_ave.fif`. When you start from a
later node, only conditions saved by the latest run are read again.

To write functions using conditions, see
[plugin structure](../development/plugin_format.md#conditions).
