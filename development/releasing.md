# Releasing mne-nodes

Notes for the maintainer. Replace `v0.3.0` with the version in all commands.

## Make a release

Pushing a version tag starts the release and sets the package version.

1. Run the workflow **Release prep** on `main` (**Actions > Release prep > Run workflow**) and
   choose which part of the version to increase. It opens a pull request that moves the
   entries of `changes/` into `CHANGELOG.md`. Check the text, and close and reopen the pull
   request to start the tests. Skip this for pre-releases, whose release notes are built from
   `changes/`.
2. Merge the pull request, wait for the tests and smoke-test the GUI.
3. Tag the commit on `main`. Pre-releases have tags like `v0.3.0b1` or `v0.3.0rc1`.

   ```console
   git switch main
   git pull
   git tag v0.3.0
   git push origin v0.3.0
   ```

4. Once the tests and the package build pass, approve the upload to PyPI on the page of the
   **Release** workflow run. Check that you pushed the tag yourself.
5. The workflow then builds the installers and creates the GitHub release with the changelog
   section and the list of merged pull requests. Do not create the release by hand.
6. Install the version from PyPI in a clean environment and smoke-test it.

## If the release fails

The workflow opens an issue. What to do depends on whether the version is on
[PyPI](https://pypi.org/project/mne-nodes/#history):

- **Temporary error**, e.g. a failed download: use **Re-run failed jobs**. If the upload to
  PyPI failed, check first whether some files are there already.
- **Not on PyPI yet:** merge a fix and move the tag, see below.
- **Already on PyPI:** merge a fix and release a new version, e.g. `v0.3.1`. Files on PyPI
  cannot be replaced, not even after deleting them.

### Move a tag

Only do this if the version is not on PyPI. Cancel the workflow run first if it is still
running. **Re-run** would use the old commit again.

```console
git switch main
git pull
git push origin --delete v0.3.0
git tag -d v0.3.0
git tag v0.3.0
git push origin v0.3.0
```

## Update a release

- **Release notes:** correct `CHANGELOG.md` on `main`, then edit the notes on the
  [releases page](https://github.com/marsipu/mne-nodes/releases).
- **Installers:** build them again from the tag, then replace the files of the release.

  ```console
  gh workflow run build_executable.yml --ref v0.3.0
  gh run list --workflow build_executable.yml
  gh run download <run id> --dir installers
  gh release upload v0.3.0 installers/*/* --clobber
  ```

- **Code:** release a new version.

## Revoke a release

1. **Yank it on PyPI:** open **Manage project > Releases**, then **Options > Yank** and give a
   reason. pip then no longer installs the version unless it is requested exactly
   (`==0.3.0`). This can be undone. Do not delete the release, which cannot be undone.
2. **Offer the previous version on GitHub**, so that the download links in the documentation
   point to its installers:

   ```console
   gh release edit v0.3.0 --prerelease
   gh release edit v0.2.2 --latest
   ```

   To remove the broken installers as well, delete them from the release on GitHub. Keep the
   release and its tag.
3. Release a fixed version and mention the problem in its changelog.

## Standalone application and installers

Build both on the operating system where they will run:

```console
python development/build_standalone.py
python development/build_installer.py
```

The first script needs uv. It builds the application with PyInstaller in a separate
environment, writes it to `dist` and runs a smoke test. In `pyproject.toml`, the
dependency group `bundle` lists the packages shipped in addition to mne-nodes and its
dependencies, and `freeze` adds PyInstaller. After changing them, run the workflow
**Build standalone applications**, which builds and checks the installers on all platforms.

| Platform | Installer | Tool |
| --- | --- | --- |
| Windows | `mne-nodes-windows-setup.exe` | [Inno Setup 6](https://jrsoftware.org/isinfo.php) |
| macOS | `mne-nodes-macos-arm64.dmg` | `hdiutil`, part of macOS |
| Linux | `mne-nodes-linux-amd64.deb`, `mne-nodes-linux-x86_64.rpm` | [nfpm](https://nfpm.goreleaser.com/install/) |

- Keep the names of the installers, since the download links in the documentation use them.
- Never change the `AppId` in `development/installers`, which identifies installed versions
  on Windows.
- `--check` installs, updates, runs and uninstalls the application. It replaces an installed
  mne-nodes on Windows and Linux, so it is meant for CI.
- The installers are not signed with a certificate, so
  [systems warn about them](https://marsipu.github.io/mne-nodes/installation.html#standalone-application).
  The build for macOS fails if its ad-hoc signature is invalid, because macOS would report
  the application as damaged.

## Settings to keep

- **PyPI** trusts the workflow by its file name `pypi_release.yml`. Before renaming the file,
  change the trusted publisher on PyPI.
- **Environment `pypi`** (**Settings > Environments**): the required reviewer is what makes
  the upload wait for your approval.
- **Tag ruleset** (**Settings > Rules**): restricts creating, updating and deleting `v*` tags
  to repository admins.
- **Branch ruleset** for `main`: requires the tests by the names of their jobs. Update it when
  a job in `run_tests.yml` is renamed.
