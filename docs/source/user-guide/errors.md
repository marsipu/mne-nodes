# Report a problem

When something fails, a dialog shows the error. Errors of a running pipeline
appear in the console.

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

Before choosing **Copy report and open GitHub**, remove private details in the
report preview. The issue title is the error type and message, which you can
edit as well. This copies the report to your clipboard and opens a draft in
your browser, potentially sending the report to GitHub in the URL. The issue
is not published until you submit it.
