# Events and conditions

A condition is a selection of trials, either by event-id or by combining event-ids (have a look at the official mne-documentation for that [here](https://mne.tools/stable/auto_tutorials/epochs/10_epochs_overview.html#subselecting-epochs))
Conditions are defined once for the whole pipeline, so that all nodes using
them, e.g. for evoked responses and their source estimates, select the same
trials. They depend on the events of the recordings, so they are stored with the
dataset, as are the conditions each node selects (by node name), see
[Folders](settings.md#folders). With another dataset, define its conditions and
select them in the nodes.

## Events and event IDs

The input node offers ports for the `events` and `event_id` of each recording, if its
`_events.tsv` in the dataset has trial types. See
[Datasets and recordings](data.md#associated-data). Recordings of one dataset
can have different events and event IDs.

Without trial types, find the events with a node instead, e.g. with
`mne.find_events`, and give their values names in
**BIDS > Events and conditions**. The `event_id` port then offers these names.
Without such names, the event IDs of the event markers stored in the raw file,
if any, are used when it is loaded.

## Define conditions

Choose **BIDS > Events and conditions...**. The events of all recordings are
read first, which can take a moment. Then add a **condition set**, which defines
event IDs and conditions for a selection of recordings:

- **Recordings**: [Check](data.md#select-recordings) the recordings the set applies to.
  A set without recordings applies to none. Check recordings you add to the dataset
  later here, too.
- **Event IDs**: **Show events...** lists the events of the selected
  recordings with their values, names and numbers. The event IDs of the trial
  types in the dataset are listed first and grayed out. For recordings without
  trial types, add names and values below them, or add the unnamed values from
  the events list and rename them.

  To rename the grayed-out events of the dataset or change their values, check
  **Change event IDs of the dataset**. This isn't recommended: the changes only apply when
  mne-nodes loads the recordings. The dataset stays unchanged, so other tools
  still see the original event IDs. **Restore** removes the changes.
- **Conditions**: name a condition and check its events. Event names can be
  nested with `/`, e.g. `auditory/left`. Checking the tag `auditory` then
  selects the trials of `auditory/left` and `auditory/right`. A metadata query,
  e.g. `response == 'left'`, further narrows down trials of epochs with
  metadata.

  If a condition is just one event, click **Add from events...** instead and check
  the events or tags. Each becomes a condition of the same name.

Each condition set needs its own name. If a recording belongs to several
condition sets, the first one defining a condition counts. So one condition name can stand for different events in
different recordings.

## Select conditions in a node

A speical parameter for conditions lists the conditions of the pipeline that are available. Check the
conditions to use, or click **Define conditions…** to edit them. Without a
selection, all trials are used as the condition `all`. If you rename or remove a
condition, the nodes selecting it follow.

The conditions are grouped by condition set, with the number of selected
recordings each set applies to. Sets applying to none of them are grayed out.
Point at a condition to see the events it selects. A condition checked in a set
only applies to the recordings of that set, so you can check `auditory` in one
set and not in another defining it too. If several checked sets with the same
condition apply to a recording, the first of them counts. Checked conditions
that are no longer defined are listed under **Not available**, so that you can
uncheck them.

A node after another node selecting conditions only offers the conditions
selected there. Check some of them to run only those, or none to run all of them.
Different branches after a node can select different conditions. If you no
longer select a condition in a node, the nodes after it no longer select it
either.

## Conditions in the following nodes

Selecting conditions affects all nodes after that node. The node itself runs
once per selected condition, e.g. computing one evoked response per condition.
Every node using its results runs once per condition as well, e.g. computing a
source estimate and saving a plot for each condition. For groups, a node gets
the data of all members of one condition, e.g. for a grand average.

### Conditions of groups

The members of a group can belong to different condition sets, e.g. if the
trigger codes changed during a study. A node of groups pairs their conditions
by name: each member uses the condition of that name in its own set. To pool
conditions of different names, give them the same name in their sets; the
recordings and their events stay unchanged.

Such a node lists the conditions by name, with the number of members of the
selected groups defining each, e.g. `target (20 of 20 group members)`. A
condition only some members have is averaged over those, with a warning in the
console. Each member needs at least one of the conditions: otherwise
mne-nodes doesn't start the run and names the recordings. Recordings of custom
groups that define none of the conditions of the group nodes are marked in the
**Groups** tab of the input node.

Some nodes combine all conditions instead, e.g. a plot comparing them. They run
once and get the data of every condition.

Saved results get the condition in their file name, after the node's label,
e.g. `sub-01_task-audvis_desc-makeEvokedsAuditory_ave.fif`. A condition name
with other characters than lowercase letters and digits also gets a short ID,
so that no two conditions share a file, e.g. `desc-makeEvokedsLeftVisual3fa2c1`
for `left/visual`. When you start from a
later node, only conditions saved by the latest run are read again.

To write functions using conditions, see
[plugin structure](../development/plugin_format.md#conditions).
