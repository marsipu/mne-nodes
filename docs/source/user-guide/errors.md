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

If the error comes from the code of a [plugin](plugins.md), also when it calls
another package such as MNE-Python, the report goes to the GitHub repository of the
plugin instead. If the plugin names none, only **Copy traceback** is available, to
send the error to the authors of the plugin.

Check the box to add anonymized system information, the installation method
(for example the standalone application or a conda environment), loaded
plugins, and a dataset summary to the report. These diagnostics help to
reproduce the error, so without them, you are asked to confirm the report.
**About > About this system** shows your device and the installed packages.

In the report preview, describe what you did in mne-nodes before the error
appeared, e.g. which node you ran with which kind of data. This is required, as
the error alone often doesn't show how to reproduce it.

Before choosing **Copy report and open GitHub**, remove private details in the
report preview. The issue title is the error type and message, which you can
edit as well. This copies the report to your clipboard and opens a draft in
your browser, potentially sending the report to GitHub in the URL. If the report
is too long for that, paste it from the clipboard into the draft. The issue
is not published until you submit it.

### Attach a data sample

If the error only occurs with your data, a small sample helps to find the cause.
This is optional, and mne-nodes never uploads data itself.

!!! warning

    Files attached to an issue are public as soon as you add them to the draft,
    even if you don't submit it. Only share data that you are allowed to publish,
    e.g. a recording of a phantom or a test. Never attach MRI scans, as they can
    show the face of a participant.

Crop and anonymize the recording with MNE-Python, for example in a script or
notebook:

```python
import mne

raw = mne.io.read_raw("path/to/recording.fif")
raw.crop(tmax=10).load_data()  # the first 10 seconds
raw.anonymize()
raw.set_annotations(None)  # they can contain notes about the participant
raw.save("sample_raw.fif")
```

1. Check that the error still occurs with the sample. If not, crop another part.
2. Check `raw.info` for remaining private details, and that the file name
   contains none.
3. Compress the file as `.zip`, since GitHub doesn't accept `.fif` files. It can
   have up to 25 MB. Leave out channels if it is larger, e.g. with
   `raw.pick(raw.ch_names[:20])`.
4. Drag the file into the description of the issue on GitHub.

If you can't share a sample, describe the data in the report instead, e.g. the
system it was recorded with, the file format and the number of channels.
