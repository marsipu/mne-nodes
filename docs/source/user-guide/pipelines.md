# Build and run a pipeline

A pipeline is a graph. Recordings enter at the input node on the left and flow
through the function nodes you connect to it.

## 1. Select recordings

Create a pipeline file with **File > New Pipeline**. On the input node, click
**Set BIDS Root**, choose your BIDS dataset, and check the recordings to process.

![The input node with the dataset button and the list of recordings](../_static/screenshots/linux/select-recordings.png)

No data at hand? **BIDS > Add Sample BIDS Data** downloads an example.
See [Datasets and recordings](data.md) for details.

## 2. Add nodes

Right-click the canvas and pick a function. The functions come from
[plugins](plugins.md).

![The canvas menu listing the functions of each plugin](../_static/screenshots/linux/add-node.png)

## 3. Connect nodes

Drag from an output port to an input port. Compatible ports are highlighted
while you drag.

![A connection being dragged between two ports](../_static/screenshots/linux/connect-ports.png)

Faster: right-click a port to add a compatible function that is connected
right away.

![The menu of an output port listing compatible functions](../_static/screenshots/linux/port-menu.png)

## 4. Set parameters

Edit parameters directly in the node. A changed parameter gets an orange frame,
and the node and everything after it are outlined until they have run again.

![A changed parameter with an orange frame](../_static/screenshots/linux/parameters.png)

## 5. Run

Use the **Run pipeline** area at the bottom of the input node:

- **Run everything** runs the entire connected pipeline for the selected inputs.
- **Update changed** runs nodes affected by parameter changes and their downstream
  steps. It reuses saved, readable upstream results where possible and reruns
  dependencies whose results cannot be loaded. Unrelated branches are left alone.
  The button is outlined in orange and shows the number of affected nodes when
  an update is needed. It is disabled when there are no pending changes.

Both buttons require selected inputs. The console shows progress and errors;
press `C` to show or hide it. Update indicators clear only after a successful run;
changes made during a run remain pending.

![The input node's run controls, a pending update and the console](../_static/screenshots/linux/run-pipeline.png)

To run only a part, select nodes, right-click the canvas, and choose
**Start selected nodes**. These nodes and everything after them run. Results
they need from earlier nodes must have been [saved](derivatives.md).

![The canvas menu with Start selected nodes](../_static/screenshots/linux/start-selected.png)

## 6. Save

**File > Save Pipeline** (`Ctrl+S`) stores the graph and its parameters. It
does not store data: results are written only for nodes with **Save** checked,
see [Save results](derivatives.md).

!!! tip
    **View > Auto-Layout Nodes** (`Ctrl+L`) arranges the graph for you.

Next: [create your own nodes](function_importer.md) or
[share the pipeline](sharing.md).
