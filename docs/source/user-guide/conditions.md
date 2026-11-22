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

- **Recordings**: choose an entity, such as session or task, and check the
  values of the recordings to select. A regular expression for the file name
  narrows down the selection further. Without a restriction, all recordings are
  selected.
- **Event IDs**: the event IDs found in the dataset for these recordings. For
  recordings without trial types, add names and values here.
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
selection, all trials are used.

Plugin functions get such a parameter with the `ConditionGui` widget, see
[plugin structure](../development/plugin_format.md).
