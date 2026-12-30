# FreeSurfer plugin execution

## Python functions

Set `uses_freesurfer` to `true` for a plugin function that must run in a
FreeSurfer environment. The importer exposes this as **Run in FreeSurfer
environment**. It is set automatically for functions of MNE-Python that check for
FreeSurfer whatever their arguments, see `api_metadata.needs_freesurfer`. Use importable module-level callables, not closures or instance
methods. Arguments and results cross a subprocess boundary through temporary
pickle files: do not pass Qt objects or rely on in-place input mutation.

On Windows, execution uses WSL; otherwise it runs natively. Path values are
translated for the receiving system. MNE-Nodes sets `SUBJECTS_DIR` for its
own process and children to the active dataset's configured subjects directory;
it does not change the parent shell or MNE's saved configuration.

If a function fails, the console shows its traceback from the FreeSurfer
environment, not that of the pipeline script which started it. If its Python
crashes, or a command node fails, it shows the exit code below the output.

## Files of a subject

A node that only writes files of the subject is skipped if a record of an earlier run
shows that they are up to date. To also skip it if the files were made without
mne-nodes, list them in `subject_files`, relative to the folder of the subject:

```json
"subject_files": ["bem/{subject}-inner.surf", "bem/outer_skin.surf"]
```

`{subject}` is replaced by the name of the subject. The node is skipped if all of them
exist. If any is missing or older than the last run of a node before it, e.g.
`recon-all`, the node runs, with `overwrite=True` if the function has this parameter.
List only files later nodes need, including the one written last. Leave `subject_files`
out for functions that are meant to change existing files.

## Command nodes

Define `command` as an argument list and `command_args` as a mapping from
input/parameter names to flags. `true` adds a flag, `false` and `null`
omit it, lists repeat the flag, and a null flag passes positional arguments.
Arguments remain separate tokens; shell substitutions and redirections are not
evaluated. Command outputs pass through matching supplied arguments.

`bids_subject_from` names the anatomical image argument from which a
`sub-<label>` subject is derived. Use it instead of an explicit subject.
See the built-in `recon-all` node in `resources/freesurfer_nodes.json` for a complete
example. A plugin with a node of the same name replaces it.

## Tests

The regular suite uses synthetic subprocesses and does not require FreeSurfer.
`MNENODES_TEST_FREESURFER=1` enables optional integration tests on a machine
with FreeSurfer and a license; these test watershed on a temporary MRI copy.
