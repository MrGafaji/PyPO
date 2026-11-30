"""Serve the local Svelte workspace and expose PyPO operations over JSON.

The browser UI is static build output under ``web/frontend/dist``. This module
owns the live PyPO ``System`` and translates form requests into calls on that
object; Matplotlib's separate WebAgg server hosts interactive figures.
"""

import json
from http.server import HTTPServer, SimpleHTTPRequestHandler
from pathlib import Path
from threading import Event, Lock, Thread
from time import time_ns
from urllib.parse import urlsplit

import matplotlib

# Select WebAgg before importing pyplot so figures use the browser-backed canvas.
matplotlib.use("WebAgg")
# Both servers bind to loopback: this app is intended for local use only.
matplotlib.rcParams["webagg.address"] = "127.0.0.1"
matplotlib.rcParams["webagg.port"] = 8001

import matplotlib.pyplot as plt
import numpy as np
import PyPO as pypo
from matplotlib.backends.backend_webagg import WebAggApplication
from PyPO.Enums import Objects
from PyPO.System import System
from tornado.ioloop import IOLoop
if __package__:
    from .web_validation import (
        ELEMENT_TYPES,
        InvalidElementData,
        make_focus_finder_dict,
        make_frame_plot_dict,
        make_frame_dict,
        make_group_dict,
        make_group_removal_dict,
        make_plane_dict,
        make_raytrace_dict,
        make_reflector_dict,
        make_removal_dict,
        make_snapshot_dict,
        make_transformation_dict,
        parse_scalar,
        validate_system_name,
    )
else:
    from web_validation import (
        ELEMENT_TYPES,
        InvalidElementData,
        make_focus_finder_dict,
        make_frame_plot_dict,
        make_frame_dict,
        make_group_dict,
        make_group_removal_dict,
        make_plane_dict,
        make_raytrace_dict,
        make_reflector_dict,
        make_removal_dict,
        make_snapshot_dict,
        make_transformation_dict,
        parse_scalar,
        validate_system_name,
    )


ROOT_DIR = Path(__file__).resolve().parents[2]
BUILD_DIR = ROOT_DIR / "web" / "frontend" / "dist"
SYSTEMS_DIR = ROOT_DIR / "save" / "systems"
# The API mutates one live system; the WebAgg instance displays one active figure.
SYSTEM = System(verbose=False, override=False)
# Serialize HTTP operations that read or mutate shared system/figure state.
PLOT_LOCK = Lock()
CURRENT_FIGURE = None
CURRENT_SYSTEM_NAME = ""
# Put practical caps on user-controlled input and generated arrays/figures.
MAX_REQUEST_SIZE = 64 * 1024
MAX_PLOT_SIZE = 1_600
# Set after WebAgg binds its port; startup waits on WEBAGG_READY before serving.
WEBAGG_PORT = None
WEBAGG_READY = Event()
WEBAGG_STARTUP_ERROR = None
WEBAGG_THREAD = None
# PyPO frames do not retain their UI label, so keep it alongside the System.
FRAME_TYPES = {}
# Retain each propagated frame's input so system plots can draw complete ray paths.
FRAME_SOURCES = {}


def _run_webagg_server():
    """Run Tornado's WebAgg event loop on its own thread.

    WebAgg owns a Tornado loop that must keep running to serve figures. A
    dedicated daemon thread lets the regular HTTP server continue handling API
    calls while Matplotlib services the plot iframe.
    """
    global WEBAGG_STARTUP_ERROR

    loop = IOLoop()
    loop.make_current()
    try:
        # Matplotlib registers its routes and binds the configured loopback port.
        WebAggApplication.initialize(address="127.0.0.1", port=8001)
    except BaseException as error:
        # Wake the caller even on startup failure so it can report the cause.
        WEBAGG_STARTUP_ERROR = error
        WEBAGG_READY.set()
        loop.close(all_fds=True)
        return

    # Signal readiness from the loop thread before beginning to accept requests.
    loop.add_callback(WEBAGG_READY.set)
    loop.start()


def start_webagg_server():
    """Start WebAgg once, wait for readiness, and return its bound port.

    Waiting here ensures a plot request cannot be made before Matplotlib is
    ready to serve the figure URL.
    """
    global WEBAGG_THREAD

    if WEBAGG_THREAD is None:
        # Keep the thread daemonized so it exits when the main server stops.
        WEBAGG_THREAD = Thread(
            target=_run_webagg_server,
            name="PyPO-WebAgg",
            daemon=True,
        )
        WEBAGG_THREAD.start()
    # Reuse the same startup event for subsequent calls; startup is one-shot.
    if not WEBAGG_READY.wait(timeout=10):
        raise RuntimeError("Matplotlib WebAgg did not start within 10 seconds.")
    if WEBAGG_STARTUP_ERROR is not None:
        raise RuntimeError(
            "Could not start the Matplotlib WebAgg server."
        ) from WEBAGG_STARTUP_ERROR
    if not WEBAGG_THREAD.is_alive():
        raise RuntimeError("The Matplotlib WebAgg server stopped during startup.")
    return WebAggApplication.port


def _saved_system_names():
    """List saved systems by their public filename, without the extension.

    The UI sends these extension-free names back to the API; PyPO's file
    methods add the ``.pyposystem`` suffix themselves.
    """
    if not SYSTEMS_DIR.is_dir():
        return []
    return sorted(path.stem for path in SYSTEMS_DIR.glob("*.pyposystem"))


def get_elements():
    """Return the reflector and frame summaries displayed by the frontend.

    PyPO stores reflectors and frames in separate containers. The frontend
    receives one list with a category field so it can render separate groups.
    """
    type_names = {value: key for key, (_, value) in ELEMENT_TYPES.items()}
    reflectors = [
        {
            "name": name,
            "type": type_names.get(item.get("type"), "Reflector"),
            "category": "reflector",
            "raytrace_target": item.get("gmode") != 2,
            "snapshots": list(item.get("snapshots", {})),
        }
        for name, item in SYSTEM.system.items()
    ]
    frames = [
        {
            "name": name,
            "type": FRAME_TYPES.get(name, "Frame"),
            "category": "frame",
            "snapshots": list(frame.snapshots),
        }
        for name, frame in SYSTEM.frames.items()
    ]
    return reflectors + frames


def resolve_raytrace_plot_frames(selected_frames):
    source_frames = [
        name
        for name in SYSTEM.frames
        if FRAME_TYPES.get(name) in ("Tube", "Gaussian")
    ]
    plot_frames = set()
    for selected_name in selected_frames:
        plot_frames.add(selected_name)
        parent_name = FRAME_SOURCES.get(selected_name)
        if parent_name in SYSTEM.frames:
            plot_frames.add(parent_name)
        elif len(source_frames) == 1:
            # Older saved systems have no source metadata; use their sole source.
            plot_frames.add(source_frames[0])
        elif len(source_frames) > 1 or len(selected_frames) == 1:
            return None
    return [name for name in SYSTEM.frames if name in plot_frames]


def get_groups():
    """Return saved group names and the reflectors in each group."""
    return [
        {
            "name": name,
            "members": list(group["members"]),
            "snapshots": list(group.get("snapshots", {})),
        }
        for name, group in SYSTEM.groups.items()
    ]


def initialize_demo_elements():
    """Seed an empty system for the standalone app; imports stay side-effect-free.

    The tutorial reflector and raytrace frame provide a ready-to-run starting
    point for GUI Tutorial 1. The main guard calls this function, while
    tests/importers can start with an empty system.
    """
    if SYSTEM.system or SYSTEM.frames:
        return

    FRAME_SOURCES.clear()
    _, parabola = make_reflector_dict(
        {
            "type": "Parabola",
            "name": "primary",
            "pmode": "focus",
            "focus_1": [0.0, 0.0, 3500.0],
            "vertex": [0.0, 0.0, 0.0],
            "gmode": "uv",
            "gridsize": [801, 801],
            "lims_u": [0.0, 5000.0],
            "lims_v": [0.0, 360.0],
            "gcenter": [0.0, 0.0],
            "ecc_uv": 0.0,
            "rot_uv": 0.0,
        }
    )
    SYSTEM.addParabola(parabola)

    tube = make_frame_dict(
        {
            "name": "start",
            "nRays": 10,
            "nRing": 10,
            "angx0": 0.0,
            "angy0": 0.0,
            "x0": 4000.0,
            "y0": 4000.0,
        },
        "tube",
    )
    SYSTEM.createTubeFrame(tube)
    SYSTEM.translateGrids("start", np.array([0.0, 0.0, 3000.0]), obj=Objects.FRAME)
    FRAME_TYPES["start"] = "Tube"


class PyPOWebHandler(SimpleHTTPRequestHandler):
    """Serve the Vite build and the JSON API used by the workspace.

    API endpoints are handled here; all other GET paths fall through to
    ``SimpleHTTPRequestHandler`` using the compiled frontend directory.
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(BUILD_DIR), **kwargs)

    def do_GET(self):
        """Handle API reads directly and send all other paths to the built app."""
        path = urlsplit(self.path).path
        if path == "/api/pypo-version":
            # This endpoint is independent of the current in-memory system.
            content = json.dumps({"version": pypo.__version__}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)
            return

        if path == "/api/elements":
            # Take a consistent snapshot while no request can change the system.
            with PLOT_LOCK:
                content = json.dumps({"elements": get_elements()}).encode("utf-8")
            self._send_json(200, content)
            return

        if path == "/api/groups":
            with PLOT_LOCK:
                content = json.dumps({"groups": get_groups()}).encode("utf-8")
            self._send_json(200, content)
            return

        if path == "/api/systems":
            # The save-file list and active name are also shared server state.
            with PLOT_LOCK:
                content = json.dumps(
                    {
                        "systems": _saved_system_names(),
                        "current": CURRENT_SYSTEM_NAME,
                    }
                ).encode("utf-8")
            self._send_json(200, content)
            return

        if not (BUILD_DIR / "index.html").is_file():
            # Report a missing frontend build clearly instead of serving a 404.
            self.send_error(
                503,
                "Svelte app not built. Run `npm --prefix web/frontend run build` first.",
            )
            return

        super().do_GET()

    def do_POST(self):
        """Validate and dispatch JSON requests to PyPO.

        Each endpoint validates browser input before calling PyPO. Operations
        that touch the shared system or active figure run under ``PLOT_LOCK``;
        this avoids reading partially updated state while plotting or saving.
        """
        global CURRENT_FIGURE, CURRENT_SYSTEM_NAME, FRAME_SOURCES, FRAME_TYPES, SYSTEM

        path = urlsplit(self.path).path
        # Reject unsupported endpoints before reading or parsing their bodies.
        if path not in (
            "/api/elements",
            "/api/groups",
            "/api/groups/remove",
            "/api/snapshots",
            "/api/elements/plot",
            "/api/elements/remove",
            "/api/elements/transform",
            "/api/analysis/focus",
            "/api/raytrace",
            "/api/frames/plot",
            "/api/system/plot",
            "/api/system/save",
            "/api/system/load",
        ):
            self.send_error(404)
            return

        # Reject unexpected content types and oversized bodies before parsing JSON.
        # This prevents reading arbitrary-sized request bodies into memory.
        if self.headers.get_content_type() != "application/json":
            self._send_json_error(415, "Content-Type must be application/json.")
            return

        try:
            # Missing or nonnumeric lengths are rejected before attempting a read.
            content_length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            self._send_json_error(400, "A valid Content-Length header is required.")
            return

        if content_length <= 0 or content_length > MAX_REQUEST_SIZE:
            self._send_json_error(413, "Request body must be between 1 byte and 64 KB.")
            return

        try:
            # Every supported POST endpoint consumes a JSON object; each branch
            # below validates the specific fields required by its operation.
            payload = json.loads(self.rfile.read(content_length))

            if path == "/api/groups":
                group_request = make_group_dict(payload)
                name = group_request["name"]
                members = group_request["members"]
                with PLOT_LOCK:
                    unknown_members = [
                        member for member in members if member not in SYSTEM.system
                    ]
                    if unknown_members:
                        self._send_json_error(
                            404,
                            f"Unknown reflector: {unknown_members[0]}",
                        )
                        return
                    far_field_members = [
                        member
                        for member in members
                        if SYSTEM.system[member].get("gmode") == 2
                    ]
                    if far_field_members:
                        self._send_json_error(
                            400,
                            "Far-field reflectors cannot be added to a group.",
                        )
                        return

                    previous_groups = set(SYSTEM.groups)
                    try:
                        SYSTEM.groupElements(name, *members)
                    except Exception as error:
                        for added_name in set(SYSTEM.groups) - previous_groups:
                            del SYSTEM.groups[added_name]
                        self.log_error("PyPO failed to create group %s: %s", name, error)
                        self._send_json_error(
                            400,
                            str(error) or "PyPO could not create the group.",
                        )
                        return

                    created_groups = set(SYSTEM.groups) - previous_groups
                    if not created_groups:
                        self._send_json_error(500, "PyPO did not create the requested group.")
                        return
                    created_name = next(iter(created_groups))
                    content = json.dumps(
                        {"groups": get_groups(), "created": created_name}
                    ).encode("utf-8")
                self._send_json(201, content)
                return

            if path == "/api/groups/remove":
                group_removal = make_group_removal_dict(payload)
                name = group_removal["name"]
                remove_members = group_removal["remove_members"]
                with PLOT_LOCK:
                    if name not in SYSTEM.groups:
                        self._send_json_error(404, f"Unknown group: {name}")
                        return

                    members = list(SYSTEM.groups[name]["members"])
                    unknown_members = [
                        member for member in members if member not in SYSTEM.system
                    ]
                    if unknown_members:
                        self._send_json_error(
                            400,
                            f"Group {name} contains an unknown reflector: "
                            f"{unknown_members[0]}",
                        )
                        return

                    try:
                        SYSTEM.removeGroup(name)
                        if remove_members:
                            for member in members:
                                SYSTEM.removeElement(member)
                    except Exception as error:
                        self.log_error("PyPO failed to remove group %s: %s", name, error)
                        self._send_json_error(
                            400,
                            str(error) or "Could not remove the group.",
                        )
                        return

                    if CURRENT_FIGURE is not None:
                        plt.close(CURRENT_FIGURE)
                        CURRENT_FIGURE = None
                    content = json.dumps(
                        {
                            "elements": get_elements(),
                            "groups": get_groups(),
                            "removed_members": members if remove_members else [],
                        }
                    ).encode("utf-8")
                self._send_json(200, content)
                return

            if path == "/api/snapshots":
                snapshot_request = make_snapshot_dict(payload)
                name = snapshot_request["name"]
                category = snapshot_request["category"]
                action = snapshot_request["action"]
                snapshot_name = snapshot_request["snapshot_name"]
                with PLOT_LOCK:
                    object_dict = {
                        "reflector": SYSTEM.system,
                        "frame": SYSTEM.frames,
                        "group": SYSTEM.groups,
                    }[category]
                    if name not in object_dict:
                        self._send_json_error(404, f"Unknown {category}: {name}")
                        return
                    snapshots = (
                        object_dict[name].get("snapshots", {})
                        if category != "frame"
                        else object_dict[name].snapshots
                    )
                    if action != "take" and snapshot_name not in snapshots:
                        self._send_json_error(
                            404,
                            f"Unknown snapshot {snapshot_name} for {category} {name}.",
                        )
                        return
                    try:
                        object_type = {
                            "reflector": Objects.ELEMENT,
                            "frame": Objects.FRAME,
                            "group": Objects.GROUP,
                        }[category]
                        if action == "take":
                            SYSTEM.snapObj(name, snapshot_name, obj=object_type)
                        elif action == "revert":
                            SYSTEM.revertToSnap(name, snapshot_name, obj=object_type)
                        else:
                            SYSTEM.deleteSnap(name, snapshot_name, obj=object_type)
                    except Exception as error:
                        self.log_error(
                            "PyPO failed to %s snapshot %s for %s %s: %s",
                            action,
                            snapshot_name,
                            category,
                            name,
                            error,
                        )
                        self._send_json_error(
                            400,
                            str(error) or f"Could not {action} the snapshot.",
                        )
                        return

                    if action == "revert" and CURRENT_FIGURE is not None:
                        # Reverted geometry no longer matches an existing plot.
                        plt.close(CURRENT_FIGURE)
                        CURRENT_FIGURE = None
                    content = json.dumps(
                        {"elements": get_elements(), "groups": get_groups()}
                    ).encode("utf-8")
                self._send_json(200, content)
                return

            # Plot requests replace the one active figure and return its WebAgg URL.
            if path in ("/api/elements/plot", "/api/frames/plot", "/api/system/plot"):
                if not isinstance(payload, dict):
                    raise InvalidElementData("Expected a JSON object.")
                is_system_plot = path == "/api/system/plot"
                is_frame_plot = path == "/api/frames/plot"
                include_rays = payload.get("include_rays", False) if is_system_plot else False
                if not isinstance(include_rays, bool):
                    raise InvalidElementData("include_rays must be a boolean.")
                has_ray_frame_selection = is_system_plot and "ray_frames" in payload
                requested_ray_frames = (
                    payload.get("ray_frames") if has_ray_frame_selection else None
                )
                if has_ray_frame_selection:
                    if not isinstance(requested_ray_frames, list) or any(
                        not isinstance(frame_name, str) or not frame_name
                        for frame_name in requested_ray_frames
                    ):
                        raise InvalidElementData(
                            "ray_frames must be a list of non-empty frame names."
                        )
                    if len(set(requested_ray_frames)) != len(requested_ray_frames):
                        raise InvalidElementData("ray_frames cannot contain duplicates.")
                frame_plot = make_frame_plot_dict(payload) if is_frame_plot else None
                name = (
                    "the system"
                    if is_system_plot
                    else frame_plot["name"]
                    if frame_plot is not None
                    else payload.get("name")
                )
                if not isinstance(name, str) or not name:
                    object_name = "frame" if is_frame_plot else "reflector"
                    raise InvalidElementData(f"Provide a {object_name} name.")
                plot_size = (
                    parse_scalar(payload, "size", integer=True)
                    if isinstance(payload, dict) and "size" in payload
                    # Keep compatibility with clients that omit the optional size.
                    else 600
                )
                # Bound the requested square plot before allocating a figure.
                if not 100 <= plot_size <= MAX_PLOT_SIZE:
                    raise InvalidElementData(
                        f"Plot size must be between 100 and {MAX_PLOT_SIZE} pixels."
                    )
                with PLOT_LOCK:
                    # A whole-system plot requires at least one reflector.
                    if is_system_plot and not SYSTEM.system:
                        self._send_json_error(
                            400,
                            "Add at least one reflector before plotting the system.",
                        )
                        return
                    available_raytrace_frames = [
                        frame_name
                        for frame_name in SYSTEM.frames
                        if FRAME_TYPES.get(frame_name) == "Raytrace"
                    ]
                    if has_ray_frame_selection:
                        raytrace_frames = requested_ray_frames
                    elif is_system_plot and include_rays:
                        raytrace_frames = available_raytrace_frames
                    else:
                        raytrace_frames = []
                    unknown_ray_frames = [
                        frame_name
                        for frame_name in raytrace_frames
                        if frame_name not in available_raytrace_frames
                    ]
                    if unknown_ray_frames:
                        self._send_json_error(
                            400,
                            "Only propagated raytrace frames can be included in the system plot.",
                        )
                        return
                    plot_ray_frames = (
                        resolve_raytrace_plot_frames(raytrace_frames)
                        if raytrace_frames
                        else []
                    )
                    if plot_ray_frames is None:
                        self._send_json_error(
                            400,
                            "Could not determine the input frame for the selected propagation.",
                        )
                        return
                    if include_rays and not raytrace_frames and not has_ray_frame_selection:
                        self._send_json_error(
                            400,
                            "There are no propagated raytrace frames to include.",
                        )
                        return
                    if not is_system_plot and name not in (
                        SYSTEM.frames if is_frame_plot else SYSTEM.system
                    ):
                        object_name = "frame" if is_frame_plot else "reflector"
                        self._send_json_error(404, f"Unknown {object_name}: {name}")
                        return
                    try:
                        if CURRENT_FIGURE is not None:
                            plt.close(CURRENT_FIGURE)
                        # The reflector/system helpers return (figure, axes), but
                        # the raytrace-frame helper returns only its figure.
                        if is_system_plot:
                            if plot_ray_frames:
                                CURRENT_FIGURE, _ = SYSTEM.plotSystem(
                                    show=False,
                                    ret=True,
                                    RTframes=plot_ray_frames,
                                )
                            else:
                                CURRENT_FIGURE, _ = SYSTEM.plotSystem(show=False, ret=True)
                        elif is_frame_plot:
                            CURRENT_FIGURE = SYSTEM.plotRTframe(
                                name,
                                project=frame_plot["project"],
                                ret=True,
                            )
                        else:
                            CURRENT_FIGURE, _ = SYSTEM.plot3D(name, show=False, ret=True)
                        figure_size = plot_size / CURRENT_FIGURE.dpi
                        CURRENT_FIGURE.set_size_inches(
                            figure_size,
                            figure_size,
                            forward=False,
                        )
                    except Exception as error:
                        self.log_error("PyPO plot failed for %s: %s", name, error)
                        self._send_json_error(500, str(error) or "Could not create the plot.")
                        return
                    figure_number = CURRENT_FIGURE.canvas.manager.num
                    # The unique query value makes a refreshed iframe connect to
                    # this figure rather than reusing a browser-cached URL.
                    plot_url = (
                        f"http://127.0.0.1:{WEBAGG_PORT}/{figure_number}"
                        f"?refresh={time_ns()}"
                    )
                self._send_json(200, json.dumps({"url": plot_url}).encode("utf-8"))
                return

            # Apply transforms while holding the same lock used by plotting and edits.
            if path == "/api/elements/transform":
                transformation = make_transformation_dict(payload)
                name = transformation["name"]
                category = transformation["category"]
                with PLOT_LOCK:
                    # A category decides both the storage dictionary and PyPO enum.
                    object_dict = {
                        "reflector": SYSTEM.system,
                        "frame": SYSTEM.frames,
                        "group": SYSTEM.groups,
                    }[category]
                    if name not in object_dict:
                        self._send_json_error(
                            404,
                            f"Unknown {category}: {name}",
                        )
                        return
                    try:
                        object_type = {
                            "reflector": Objects.ELEMENT,
                            "frame": Objects.FRAME,
                            "group": Objects.GROUP,
                        }[category]
                        if transformation["operation"] == "translation":
                            # Translation has no pivot; rotation uses the form's pivot.
                            SYSTEM.translateGrids(
                                name,
                                transformation["vector"],
                                obj=object_type,
                                mode=transformation["mode"],
                            )
                        else:
                            SYSTEM.rotateGrids(
                                name,
                                transformation["vector"],
                                obj=object_type,
                                mode=transformation["mode"],
                                pivot=transformation["pivot"],
                            )
                    except Exception as error:
                        self.log_error("PyPO failed to transform %s %s: %s", category, name, error)
                        self._send_json_error(
                            400,
                            str(error) or f"Could not transform {category}.",
                        )
                        return

                    if CURRENT_FIGURE is not None:
                        # The currently displayed figure predates this transform.
                        plt.close(CURRENT_FIGURE)
                        CURRENT_FIGURE = None
                    content = json.dumps({"elements": get_elements()}).encode("utf-8")
                self._send_json(200, content)
                return

            if path == "/api/analysis/focus":
                focus_request = make_focus_finder_dict(payload)
                frame_name = focus_request["frame"]
                focus_plane_name = f"focal_plane_{frame_name}"
                focus_frame_name = f"focus_{frame_name}"
                with PLOT_LOCK:
                    if frame_name not in SYSTEM.frames:
                        self._send_json_error(404, f"Unknown raytrace frame: {frame_name}")
                        return
                    if FRAME_TYPES.get(frame_name) in ("Tube", "Gaussian", "Focus"):
                        self._send_json_error(
                            400,
                            "Focus finding requires a propagated raytrace frame. "
                            "Propagate the frame onto a reflector first.",
                        )
                        return
                    if (
                        focus_plane_name in SYSTEM.system
                        or focus_frame_name in SYSTEM.frames
                    ):
                        self._send_json_error(
                            409,
                            f"Focus results already exist for frame {frame_name}.",
                        )
                        return

                    previous_elements = set(SYSTEM.system)
                    previous_frames = set(SYSTEM.frames)
                    try:
                        focus_position = SYSTEM.findRTfocus(frame_name)
                        if (
                            focus_plane_name not in SYSTEM.system
                            or focus_frame_name not in SYSTEM.frames
                        ):
                            raise RuntimeError(
                                "PyPO did not create the expected focus plane and frame."
                            )
                    except Exception as error:
                        for added_name in set(SYSTEM.system) - previous_elements:
                            SYSTEM.removeElement(added_name)
                        for added_name in set(SYSTEM.frames) - previous_frames:
                            SYSTEM.removeFrame(added_name)
                            FRAME_TYPES.pop(added_name, None)
                            FRAME_SOURCES.pop(added_name, None)
                        self.log_error(
                            "PyPO failed to find focus for frame %s: %s",
                            frame_name,
                            error,
                        )
                        self._send_json_error(
                            400,
                            str(error) or "Could not find the frame's focus.",
                        )
                        return

                    FRAME_TYPES[focus_frame_name] = "Focus"
                    FRAME_SOURCES[focus_frame_name] = frame_name
                    if CURRENT_FIGURE is not None:
                        plt.close(CURRENT_FIGURE)
                        CURRENT_FIGURE = None
                    content = json.dumps(
                        {
                            "elements": get_elements(),
                            "focus_plane": focus_plane_name,
                            "focus_frame": focus_frame_name,
                            "position": np.asarray(focus_position).tolist(),
                        }
                    ).encode("utf-8")
                self._send_json(200, content)
                return

            if path == "/api/elements/remove":
                removal = make_removal_dict(payload)
                name = removal["name"]
                category = removal["category"]
                delete_empty_groups = set(removal["delete_empty_groups"])
                with PLOT_LOCK:
                    object_dict = SYSTEM.system if category == "reflector" else SYSTEM.frames
                    if name not in object_dict:
                        self._send_json_error(404, f"Unknown {category}: {name}")
                        return
                    groups_becoming_empty = {
                        group_name
                        for group_name, group in SYSTEM.groups.items()
                        if category == "reflector"
                        and group["members"] == [name]
                    }
                    if not delete_empty_groups.issubset(groups_becoming_empty):
                        self._send_json_error(
                            400,
                            "Only groups that become empty when removing this reflector "
                            "can be deleted.",
                        )
                        return
                    try:
                        if category == "reflector":
                            # PyPO also removes the reflector from any groups.
                            SYSTEM.removeElement(name)
                            for group_name in delete_empty_groups:
                                SYSTEM.removeGroup(group_name)
                        else:
                            SYSTEM.removeFrame(name)
                            FRAME_TYPES.pop(name, None)
                            FRAME_SOURCES.pop(name, None)
                            for child_name, source_name in list(FRAME_SOURCES.items()):
                                if source_name == name:
                                    FRAME_SOURCES.pop(child_name, None)
                    except Exception as error:
                        self.log_error("PyPO failed to remove %s %s: %s", category, name, error)
                        self._send_json_error(
                            400,
                            str(error) or f"Could not remove {category}.",
                        )
                        return

                    if CURRENT_FIGURE is not None:
                        plt.close(CURRENT_FIGURE)
                        CURRENT_FIGURE = None
                    content = json.dumps({"elements": get_elements()}).encode("utf-8")
                self._send_json(200, content)
                return

            if path == "/api/raytrace":
                run_rt_dict = make_raytrace_dict(payload)
                with PLOT_LOCK:
                    input_name = run_rt_dict["fr_in"]
                    target_name = run_rt_dict["t_name"]
                    if input_name not in SYSTEM.frames:
                        self._send_json_error(404, f"Unknown input frame: {input_name}")
                        return
                    if target_name not in SYSTEM.system:
                        self._send_json_error(404, f"Unknown target surface: {target_name}")
                        return
                    if SYSTEM.system[target_name].get("gmode") == 2:
                        self._send_json_error(
                            400,
                            "Ray tracing is not supported for this far-field reflector.",
                        )
                        return

                    base_name = run_rt_dict["fr_out"]
                    output_name = base_name
                    suffix = 1
                    while output_name in SYSTEM.frames:
                        output_name = f"{base_name}_{suffix}"
                        suffix += 1
                    run_rt_dict["fr_out"] = output_name

                    previous_frames = set(SYSTEM.frames)
                    try:
                        SYSTEM.runRayTracer(run_rt_dict)
                    except Exception as error:
                        for added_name in set(SYSTEM.frames) - previous_frames:
                            del SYSTEM.frames[added_name]
                            FRAME_TYPES.pop(added_name, None)
                            FRAME_SOURCES.pop(added_name, None)
                        self.log_error(
                            "PyPO ray tracing failed from %s to %s: %s",
                            input_name,
                            target_name,
                            error,
                        )
                        self._send_json_error(
                            400,
                            str(error) or "PyPO could not propagate the rays.",
                        )
                        return

                    FRAME_TYPES[output_name] = "Raytrace"
                    FRAME_SOURCES[output_name] = input_name
                    content = json.dumps(
                        {"elements": get_elements(), "output": output_name}
                    ).encode("utf-8")
                self._send_json(200, content)
                return

            # Saves update metadata; loads validate a separate System before replacing live state.
            if path in ("/api/system/save", "/api/system/load"):
                if not isinstance(payload, dict):
                    raise InvalidElementData("Expected a JSON object.")
                system_name = validate_system_name(payload)
                if path == "/api/system/save":
                    overwrite = payload.get("overwrite", False)
                    if not isinstance(overwrite, bool):
                        raise InvalidElementData("overwrite must be a boolean.")
                    with PLOT_LOCK:
                        # Do not silently replace an existing save unless the UI
                        # has confirmed replacement and sent the overwrite flag.
                        if (
                            (SYSTEMS_DIR / f"{system_name}.pyposystem").exists()
                            and not overwrite
                        ):
                            self._send_json_error(
                                409,
                                f"A saved system named {system_name} already exists.",
                            )
                            return
                        try:
                            # PyPO writes the main save file; a sidecar records
                            # frame labels used only by the web UI.
                            SYSTEM.setSavePathSystems(str(SYSTEMS_DIR))
                            SYSTEM.saveSystem(system_name)
                            metadata_path = SYSTEMS_DIR / f"{system_name}.json"
                            metadata_path.write_text(
                                json.dumps(
                                    {
                                        "frame_types": FRAME_TYPES,
                                        "frame_sources": FRAME_SOURCES,
                                    }
                                ),
                                encoding="utf-8",
                            )
                        except Exception as error:
                            self.log_error("Could not save PyPO system %s: %s", system_name, error)
                            self._send_json_error(
                                500,
                                str(error) or "Could not save the system.",
                            )
                            return
                        CURRENT_SYSTEM_NAME = system_name
                        # Return the refreshed list and active name to update toolbar state.
                        content = json.dumps(
                            {
                                "systems": _saved_system_names(),
                                "current": CURRENT_SYSTEM_NAME,
                            }
                        ).encode("utf-8")
                    self._send_json(200, content)
                    return

                with PLOT_LOCK:
                    system_path = SYSTEMS_DIR / f"{system_name}.pyposystem"
                    if not system_path.is_file():
                        self._send_json_error(
                            404,
                            f"Saved system not found: {system_name}",
                        )
                        return
                    # Load into a fresh object so failures cannot corrupt active state.
                    candidate = System(verbose=False, override=False)
                    candidate.setSavePathSystems(str(SYSTEMS_DIR))
                    # Preserve the live SYSTEM until this candidate fully loads.
                    initial_state = candidate.__dict__
                    try:
                        candidate.loadSystem(system_name)
                        # A failed load can leave a newly constructed System empty.
                        if candidate.__dict__ is initial_state:
                            raise InvalidElementData("The saved system could not be loaded.")
                        required_dictionaries = (
                            "system",
                            "frames",
                            "fields",
                            "currents",
                            "scalarfields",
                            "groups",
                            "assoc",
                        )
                        # Confirm all collections needed by the app exist before
                        # promoting the candidate to the live system.
                        if any(
                            not isinstance(getattr(candidate, attribute, None), dict)
                            for attribute in required_dictionaries
                        ):
                            raise InvalidElementData("The saved file is not a valid PyPO system.")
                        candidate.setSavePathSystems(str(SYSTEMS_DIR))
                        metadata_path = SYSTEMS_DIR / f"{system_name}.json"
                        if metadata_path.is_file():
                            # Restore UI labels only for frames present in the
                            # loaded file; stale sidecar entries are ignored.
                            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
                            frame_types = metadata.get("frame_types", {})
                            if not isinstance(frame_types, dict) or any(
                                not isinstance(name, str) or not isinstance(kind, str)
                                for name, kind in frame_types.items()
                            ):
                                raise InvalidElementData("Saved frame metadata is invalid.")
                            candidate_frame_types = {
                                name: kind
                                for name, kind in frame_types.items()
                                if name in candidate.frames
                            }
                            frame_sources = metadata.get("frame_sources", {})
                            if not isinstance(frame_sources, dict) or any(
                                not isinstance(name, str) or not isinstance(source, str)
                                for name, source in frame_sources.items()
                            ):
                                raise InvalidElementData("Saved frame source metadata is invalid.")
                            candidate_frame_sources = {
                                name: source
                                for name, source in frame_sources.items()
                                if name in candidate.frames and source in candidate.frames
                            }
                        else:
                            # Systems saved outside this app have no sidecar labels.
                            candidate_frame_types = {}
                            candidate_frame_sources = {}
                    except Exception as error:
                        self.log_error("Could not load PyPO system %s: %s", system_name, error)
                        self._send_json_error(
                            400,
                            str(error) or "Could not load the saved system.",
                        )
                        return

                    if CURRENT_FIGURE is not None:
                        plt.close(CURRENT_FIGURE)
                        CURRENT_FIGURE = None
                    # Swap only after every validation and metadata read succeeded.
                    SYSTEM = candidate
                    FRAME_TYPES = candidate_frame_types
                    FRAME_SOURCES = candidate_frame_sources
                    CURRENT_SYSTEM_NAME = system_name
                    content = json.dumps(
                        {
                            "elements": get_elements(),
                            "systems": _saved_system_names(),
                            "current": CURRENT_SYSTEM_NAME,
                        }
                    ).encode("utf-8")
                self._send_json(200, content)
                return

            # Validate form fields before locking; no shared state is needed yet.
            if not isinstance(payload, dict):
                raise InvalidElementData("Expected a JSON object.")
            element_kind = payload.get("kind")
            # Each form kind maps to a different PyPO constructor and schema.
            if element_kind == "quadric":
                element_type, element = make_reflector_dict(payload)
            elif element_kind == "plane":
                element_type = "Plane"
                element = make_plane_dict(payload)
            elif element_kind in ("tube", "gaussian"):
                element_type = element_kind
                element = make_frame_dict(payload, element_kind)
            else:
                raise InvalidElementData("Select an element type.")
        except (ValueError, UnicodeDecodeError) as error:
            # Invalid JSON and invalid form values are client errors (HTTP 400).
            self._send_json_error(400, str(error))
            return

        with PLOT_LOCK:
            if element_type in ("tube", "gaussian"):
                previous_names = set(SYSTEM.frames)
                method_name = "createTubeFrame" if element_type == "tube" else "createGRTFrame"
                try:
                    getattr(SYSTEM, method_name)(element)
                except Exception as error:
                    # PyPO may mutate its collection before raising. Roll back only
                    # names added by this request, preserving pre-existing frames.
                    for added_name in set(SYSTEM.frames) - previous_names:
                        del SYSTEM.frames[added_name]
                    self.log_error("PyPO failed to add %s frame: %s", element_type, error)
                    self._send_json_error(400, str(error) or "PyPO rejected the frame.")
                    return

                added_names = set(SYSTEM.frames) - previous_names
                if added_names:
                    # Preserve the selected form type for the UI and save sidecar.
                    FRAME_TYPES[next(iter(added_names))] = (
                        "Tube" if element_type == "tube" else "Gaussian"
                    )
            else:
                method_name, _ = ELEMENT_TYPES[element_type]
                previous_names = set(SYSTEM.system)
                try:
                    getattr(SYSTEM, method_name)(element)
                except Exception as error:
                    # Discard partial reflectors while leaving existing objects intact.
                    for added_name in set(SYSTEM.system) - previous_names:
                        del SYSTEM.system[added_name]
                    self.log_error("PyPO failed to add %s: %s", element_type, error)
                    self._send_json_error(400, str(error) or "PyPO rejected the element.")
                    return

            content = json.dumps({"elements": get_elements()}).encode("utf-8")

        self._send_json(201, content)

    def _send_json(self, status, content):
        """Send an API response with explicit length and disabled caching.

        ``no-store`` keeps mutable system responses and plot URLs from being
        served out of a browser or intermediary cache.
        """
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(content)

    def _send_json_error(self, status, message):
        """Keep API errors in the same JSON shape as successful responses."""
        self._send_json(status, json.dumps({"error": message}).encode("utf-8"))


if __name__ == "__main__":
    # Initialize demo state only for the standalone server, never on import.
    address = ("127.0.0.1", 8000)
    if not (BUILD_DIR / "index.html").is_file():
        print(
            "Svelte build not found; run `npm --prefix web/frontend run build` "
            "to serve the app."
        )
    initialize_demo_elements()
    # WebAgg must be listening before the API can return figure URLs.
    WEBAGG_PORT = start_webagg_server()
    with HTTPServer(address, PyPOWebHandler) as server:
        print(f"PyPO web app: http://{address[0]}:{address[1]}")
        print(f"Matplotlib WebAgg server: http://127.0.0.1:{WEBAGG_PORT}")
        print("Press Ctrl+C to stop the server.")
        # Matplotlib runs concurrently in its own thread; this loop serves the
        # browser UI/API on the main thread until the process is stopped.
        server.serve_forever()
