# PyPO web app

The web app is split into two parts:

- `frontend/` contains the Svelte and TypeScript UI, built with Vite.
- `backend/` contains the Python HTTP/API server and request validation.

Install the Python WebAgg extra with `python3 -m pip install -e ".[web]"`.
Install frontend dependencies with `npm --prefix web/frontend install`.
Run frontend checks and builds with `npm --prefix web/frontend run check` and
`npm --prefix web/frontend run build`. The development server starts with
`npm --prefix web/frontend run dev` on `127.0.0.1:5173`.

The **Add** menu groups elements into **Reflector** (Plane and Quadric surface)
and **Raytrace frame** (Tube and Gaussian). Each form posts its definition to
the server, which adds the element to the live PyPO system. Reflectors and
raytrace frames appear in separate, color-coded lists. Selecting **Plot** from
a reflector's actions menu calls PyPO's `System.plot3D(show=False, ret=True)`;
the frame menu calls `System.plotRTframe(ret=True)`. Both embed interactive
Matplotlib WebAgg plots in the workspace. The plot is sized to the available
workspace and regenerated, with resize requests debounced, when the workspace
or browser window changes size. Selecting a frame's **Plot** action opens axis
projection controls for choosing the abscissa and ordinate; the default is XY.
**Transform** opens a form for relative or
absolute translations and rotations of reflectors, raytrace frames, and groups.
The translation vector and rotation pivot use millimeters; rotation angles use
degrees. Applying a transform updates the unsaved status and refreshes the
active plot. **Snapshot** lets you save the current transformation, revert to a
saved transformation, or delete a saved snapshot for reflectors, frames, and
groups. Reusing a snapshot name replaces that snapshot. **Remove** deletes a reflector or frame from the system after
confirmation and clears or refreshes the active plot. Removing a reflector
that belongs to groups opens a confirmation listing each affected group and
its remaining members. If the removal would empty any groups, choose whether
to keep or delete those groups; keeping them is the default. **Propagations >
Propagate rays**
uses an existing raytrace frame as input and a supported reflector as its target,
then adds the generated raytrace frame to the workspace. Its form follows
PyPO's ray-tracing options for output name, accuracy, thread count, initial
guess, and CPU/GPU selection. **Analysis tools > Focus finder** runs PyPO's
focus finder on a propagated raytrace frame and adds its focal plane and focus
frame to the workspace. Propagate source frames onto a reflector first. The
Python server serves the app on `127.0.0.1:8000` and starts WebAgg on loopback,
normally `127.0.0.1:8001`.
Start `python3 -m web.backend.webserver` from the repository root. For a
production-style local app, run `npm --prefix web/frontend run build` first.

The app toolbar can save and load complete PyPO systems using the existing
`.pyposystem` format. Web-created saves are stored in `save/systems/` under the
repository root. **Plot system** embeds a 3D plot of the system's reflectors
in the workspace, optionally including propagated raytrace frames.

When propagated raytrace frames are present, **Plot system** offers a
reflector-only plot or lets you choose individual propagated frames to include.
Select all frames to show the full propagation path, or select a subset to show
only part of it. The input frames needed to draw the selected segments are
included automatically before passing the path to `System.plotSystem(RTframes=...)`.

On startup, an empty system is populated with the GUI Tutorial 1 starting
elements: the `primary` paraboloid and `start` Tube frame. The frame is
translated to 3000 mm on the z-axis, ready to propagate through the reflector.

The element pane lists saved reflector groups as compact widgets. Selecting a
group highlights its member reflectors; its actions menu can transform the
group or remove it. Removal asks whether to keep the reflectors or remove them
from the system as well, warning when those reflectors also belong to other
groups. **+ Group** enters inline selection mode, where reflectors can be
checked and saved as a new group. PyPO groups contain reflectors, not raytrace
frames.

`backend/webserver.py` owns HTTP handling and live server state;
`backend/web_validation.py` validates browser payloads and converts them to
PyPO parameter dictionaries.
