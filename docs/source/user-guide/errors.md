# Errors

## When a node fails

A run continues after an error with everything the error doesn't affect:

* Nodes that need the result of the failed node are skipped. Other branches of the
  pipeline run for the same recording.
* The other recordings are processed.
* Nodes of a group are skipped if they need a missing result of one of its
  recordings. They are not computed with fewer recordings.

The console shows each error where it occurs. As soon as there is one, a button in
the status bar below the output, e.g. **1 error, 2 skipped**, opens the error
overview, which is also part of the
[overview of the run](pipelines.md#see-the-results-of-a-run) when it ended. It lists
all failed and skipped nodes with their recording and the reason.
Select a row to see the full traceback. If you run the pipeline script in a terminal,
the overview is printed at the end and the script ends with exit code 1.

Fix the problem and choose **Run** again: results that were saved are up to date, so
only what is missing runs.

To stop at the first error instead, disable **Continue after errors** in the
**Pipeline** tab of the [settings](settings.md). Notebooks always stop at the cell with
the error.

## Report a problem

When something fails in mne-nodes itself, a dialog shows the error.

![The error dialog with a traceback and the report buttons](../_static/screenshots/linux/error-dialog.png#only-light)
![The error dialog with a traceback and the report buttons](../_static/screenshots/linux/error-dialog-dark.png#only-dark)

| Button | Effect |
| --- | --- |
| **Copy traceback** | Copies the full error text as it is, without redaction |
| **Open GitHub issue...** | Prepares a redacted report that you can review and edit |

Check the box to add anonymized system information, the installation method
(for example the standalone application or a conda environment), loaded
plugins, and a dataset summary to the report. These diagnostics help to
reproduce the error, so without them, you are asked to confirm the report.
**About > About this system** shows your device and the installed packages.

Before choosing **Copy report and open GitHub**, remove private details in the
report preview. The issue title is the error type and message, which you can
edit as well. This copies the report to your clipboard and opens a draft in
your browser, potentially sending the report to GitHub in the URL. The issue
is not published until you submit it.
