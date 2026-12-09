# Docker GUI

The Docker image can display its Qt window through the host X server. This is
useful for interactively testing the Linux container; run the application
natively for ordinary desktop development.

From the repository root, launch the application with:

```shell
python docker/run_docker_gui.py
```

The launcher refreshes the image from the current checkout before every run.
Docker reuses unchanged build layers, so it cannot silently launch an older
version of the application. To build the image without launching it, run
`python docker/build_docker_image.py`.

Close the MNE-Nodes window to stop the container. Since the container is
removed after it closes, each launch starts with fresh application settings.
Both Docker and `development/clean_start.py` start the application through
`python -P -m mne_nodes`. The clean-start script also uses an empty temporary
home and settings directory, leaving your normal desktop state untouched.

## Reusing sample data

The Docker launcher uses
`mne.datasets.sample.data_path(download=False, update_path=False)` to locate
the host's existing sample dataset without downloading or changing the configured
path. Run the launcher in a host Python environment with MNE installed, on the
device where the dataset is stored.

When found, the dataset is mounted read-only and copied into the container's
own MNE cache before the application starts. This includes the sample anatomy.
The welcome tour can then prepare its BIDS data without downloading the sample
dataset again. BIDS conversion still runs in each fresh container. Copying a
large sample cache can take a little time; progress messages appear in the
launcher's terminal.

The host dataset is never modified, and neither host application settings nor
projects are imported. The copy is removed with the container. If no host cache
is found, the tour downloads the sample data as usual. This reuse applies to
`run_docker_gui.py`, not to a plain `docker run`.

## Windows

Install [VcXsrv](https://sourceforge.net/projects/vcxsrv/). The launcher
starts it on display `0` in multi-window mode when it is not already running.
Windows Firewall may ask to allow VcXsrv; allow it for private networks. To
configure or start VcXsrv manually, use:

```shell
python docker/run_docker_gui.py --no-start-x-server
```

VcXsrv is started with `-ac` to permit Docker Desktop to connect to the local
X server. Use this only on a trusted local machine.

## Linux

Run the launcher from an active X11 session. It temporarily grants the local
root user access to the X server and mounts `/tmp/.X11-unix` into the
container; that permission is removed when the container exits. Wayland
sessions require an active XWayland compatibility server.

## macOS

Install [XQuartz](https://www.xquartz.org/), then enable **Allow connections
from network clients** in XQuartz Settings > Security and restart XQuartz. The
launcher connects through Docker Desktop at `host.docker.internal:0` and
temporarily grants localhost access. This setup is intended for local use only.

Do not set `START_XVFB=1` for visible windows: Xvfb is an in-container,
invisible display intended for headless testing.
