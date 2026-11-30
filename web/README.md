# PyPO web app

This Svelte and TypeScript frontend uses Vite.

- Install the Python WebAgg extra with `python3 -m pip install -e ".[web]"`.
- `npm install` installs frontend dependencies.
- `npm run dev` starts the Vite development server on `127.0.0.1:5173`.
- `npm run check` runs Svelte and TypeScript checks.
- `npm run build` creates the static app in `dist/`.

The **Add** menu groups elements into **Reflector** (Plane and Quadric surface)
and **Raytrace frame** (Tube and Gaussian). Each form posts its definition to
the server, which adds the element to the live PyPO system. Reflectors and
raytrace frames appear in separate, color-coded lists. Selecting **Plot** from
a reflector's actions menu calls PyPO's `System.plot3D(show=False, ret=True)`;
the frame menu calls `System.plotRTframe(ret=True)`. Both embed interactive
Matplotlib WebAgg plots in the workspace. The plot is sized to the available
workspace and regenerated, with resize requests debounced, when the workspace
or browser window changes size. **Transform** opens a form for relative or
absolute translations and rotations of reflectors and raytrace frames. The
translation vector and rotation pivot use millimeters; rotation angles use
degrees. Applying a transform updates the unsaved status and refreshes the
active plot. **Remove** deletes a reflector or frame from the system after
confirmation and clears or refreshes the active plot. **Propagate rays** uses
an existing raytrace frame as input and a supported reflector as its target,
then adds the generated raytrace frame to the workspace. Its form follows
PyPO's ray-tracing options for output name, accuracy, thread count, initial
guess, and CPU/GPU selection. The Python server serves the app on
`127.0.0.1:8000` and starts WebAgg on loopback, normally `127.0.0.1:8001`.
Start `python3 webserver.py` from the repository root. For a
production-style local app, run `npm run build` first.

The app toolbar can save and load complete PyPO systems using the existing
`.pyposystem` format. Web-created saves are stored in `save/systems/` under the
repository root. **Plot system** embeds the current system's reflector plot in
the workspace.

On startup, an empty system is populated with a demo plane, parabola, Tube
frame, and reproducibly seeded Gaussian frame.

The root-level `webserver.py` owns HTTP handling and live server state;
`web_validation.py` validates browser payloads and converts them to PyPO
parameter dictionaries.
