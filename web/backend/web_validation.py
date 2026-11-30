"""Validate web form payloads and translate them into PyPO parameter data.

This module deliberately has no dependency on the HTTP handler or its live
``System`` instance. The request handler can therefore test and reuse the
validation/conversion boundary without starting either local server.
"""

import math
import re

import numpy as np
from PyPO.Enums import Modes, Projections


# Resource limits apply to generated surface grids and raytrace frames.
MAX_GRID_POINTS = 2_000_000
MAX_FRAME_RAYS = 1_000_000

# Map browser reflector labels to the PyPO creation method and internal type ID.
ELEMENT_TYPES = {
    "Parabola": ("addParabola", 0),
    "Hyperbola": ("addHyperbola", 1),
    "Ellipse": ("addEllipse", 2),
    "Plane": ("addPlane", 3),
}


class InvalidElementData(ValueError):
    """Raised when a browser request is incomplete or outside accepted limits.

    The request handler converts these validation failures to HTTP 400 JSON
    responses, keeping invalid user input separate from unexpected server errors.
    """


def _finite_number(value, field):
    """Convert a JSON number while rejecting booleans, infinities, and NaNs.

    Python treats ``bool`` as a subclass of ``int``, so it must be rejected
    explicitly rather than accidentally accepting ``true`` as the number 1.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise InvalidElementData(f"{field} must be a number.")
    try:
        is_finite = math.isfinite(value)
    except OverflowError as error:
        raise InvalidElementData(f"{field} must be finite.") from error
    if not is_finite:
        raise InvalidElementData(f"{field} must be finite.")
    try:
        return float(value)
    except OverflowError as error:
        raise InvalidElementData(f"{field} is outside the supported range.") from error


def _vector(payload, field, size, integer=False):
    """Read a fixed-length numeric array from an API request.

    Values are checked one by one before conversion to NumPy so malformed
    arrays fail with a useful field-specific message instead of a low-level
    dtype-conversion error.
    """
    values = payload.get(field)
    if not isinstance(values, list) or len(values) != size:
        raise InvalidElementData(f"{field} must contain {size} values.")

    converted = []
    for value in values:
        number = _finite_number(value, field)
        if integer:
            # Keep integer-only dimensions exact before narrowing to an ndarray.
            if not number.is_integer():
                raise InvalidElementData(f"{field} values must be integers.")
            integer_value = int(number)
            if integer_value > np.iinfo(np.int64).max:
                raise InvalidElementData(f"{field} values exceed the supported range.")
            converted.append(integer_value)
        else:
            converted.append(number)
    return np.asarray(converted, dtype=int if integer else float)


def parse_scalar(payload, field, integer=False):
    """Read and validate one required numeric request field.

    Integer scalars are limited to the range expected by the receiving PyPO
    fields; other numbers are returned as finite Python floats.
    """
    if field not in payload:
        raise InvalidElementData(f"{field} is required.")
    number = _finite_number(payload[field], field)
    if integer:
        if not number.is_integer():
            raise InvalidElementData(f"{field} must be an integer.")
        if number < 0 or number > np.iinfo(np.uint32).max:
            raise InvalidElementData(f"{field} must be between 0 and {np.iinfo(np.uint32).max}.")
        return int(number)
    return number


def _element_name(payload):
    """Validate a PyPO object name before using it as a system key.

    Restricting names to letters, digits, and underscores avoids ambiguous
    identifiers in PyPO and aligns with the element-form validation rules.
    """
    name = payload.get("name")
    if (
        not isinstance(name, str)
        or len(name.strip()) > 128
        or not re.fullmatch(r"[A-Za-z0-9_]+", name.strip())
    ):
        raise InvalidElementData("Name must contain only letters, numbers, and underscores.")
    return name.strip()


def validate_system_name(payload):
    """Validate a save-file name, which also permits hyphens.

    This name is later combined with the fixed systems directory and extension,
    so accepting only a conservative character set prevents path components.
    """
    name = payload.get("name")
    if (
        not isinstance(name, str)
        or len(name.strip()) > 128
        or not re.fullmatch(r"[A-Za-z0-9_-]+", name.strip())
    ):
        raise InvalidElementData(
            "System name must contain only letters, numbers, underscores, and hyphens."
        )
    return name.strip()


def make_transformation_dict(payload):
    """Translate the browser transform form into PyPO enums and vectors.

    The web API uses readable strings for category, operation, and mode. This
    boundary converts the mode to PyPO's enum and validates all coordinate
    vectors before they reach ``System.translateGrids`` or ``rotateGrids``.
    """
    if not isinstance(payload, dict):
        raise InvalidElementData("Expected a JSON object.")

    name = payload.get("name")
    if not isinstance(name, str) or not name or len(name) > 256:
        raise InvalidElementData("Provide a valid reflector, frame, or group name.")

    category = payload.get("category")
    if category not in ("reflector", "frame", "group"):
        raise InvalidElementData("Select a reflector, frame, or group.")

    operation = payload.get("operation")
    if operation not in ("translation", "rotation"):
        raise InvalidElementData("Select translation or rotation.")

    mode = payload.get("mode")
    if mode not in ("relative", "absolute"):
        raise InvalidElementData("Select a relative or absolute mode.")

    transformation = {
        "name": name,
        "category": category,
        "operation": operation,
        # PyPO consumes enum values rather than the labels sent by the browser.
        "mode": Modes.ABS if mode == "absolute" else Modes.REL,
        "vector": _vector(payload, "vector", 3),
    }
    # Translation has no pivot; rotation always needs one from the form.
    if operation == "rotation":
        transformation["pivot"] = _vector(payload, "pivot", 3)

    return transformation


def make_removal_dict(payload):
    """Validate the target of an element-removal request."""
    if not isinstance(payload, dict):
        raise InvalidElementData("Expected a JSON object.")

    category = payload.get("category")
    if category not in ("reflector", "frame"):
        raise InvalidElementData("Select a reflector or frame.")

    delete_empty_groups = payload.get("delete_empty_groups", [])
    if not isinstance(delete_empty_groups, list):
        raise InvalidElementData("delete_empty_groups must be a list.")
    normalized_groups = [
        _element_name({"name": group_name}) for group_name in delete_empty_groups
    ]
    if len(set(normalized_groups)) != len(normalized_groups):
        raise InvalidElementData("An empty group can only be selected once.")
    if category != "reflector" and normalized_groups:
        raise InvalidElementData("Only reflector removal can delete empty groups.")

    return {
        "name": _element_name(payload),
        "category": category,
        "delete_empty_groups": normalized_groups,
    }


def make_group_dict(payload):
    """Validate a group name and its selected reflector members."""
    if not isinstance(payload, dict):
        raise InvalidElementData("Expected a JSON object.")

    name = _element_name(payload)
    members = payload.get("members")
    if not isinstance(members, list) or not members:
        raise InvalidElementData("Select at least one reflector for the group.")
    if any(
        not isinstance(member, str)
        or not re.fullmatch(r"[A-Za-z0-9_]{1,128}", member.strip())
        for member in members
    ):
        raise InvalidElementData(
            "Group members must be reflector names containing only letters, "
            "numbers, and underscores."
        )

    normalized_members = [member.strip() for member in members]
    if len(set(normalized_members)) != len(normalized_members):
        raise InvalidElementData("A reflector can only be selected once.")

    return {"name": name, "members": normalized_members}


def make_group_removal_dict(payload):
    """Validate a group-removal request."""
    if not isinstance(payload, dict):
        raise InvalidElementData("Expected a JSON object.")

    remove_members = payload.get("remove_members", False)
    if not isinstance(remove_members, bool):
        raise InvalidElementData("remove_members must be true or false.")

    return {
        "name": _element_name(payload),
        "remove_members": remove_members,
    }


def make_snapshot_dict(payload):
    """Validate a snapshot operation for a reflector, frame, or group."""
    if not isinstance(payload, dict):
        raise InvalidElementData("Expected a JSON object.")

    category = payload.get("category")
    if category not in ("reflector", "frame", "group"):
        raise InvalidElementData("Select a reflector, frame, or group.")

    action = payload.get("action")
    if action not in ("take", "revert", "delete"):
        raise InvalidElementData("Select whether to take, revert, or delete a snapshot.")

    snapshot_name = payload.get("snapshot_name")
    if (
        not isinstance(snapshot_name, str)
        or len(snapshot_name.strip()) > 128
        or not re.fullmatch(r"[A-Za-z0-9_-]+", snapshot_name.strip())
    ):
        raise InvalidElementData(
            "Snapshot name must contain only letters, numbers, underscores, and hyphens."
        )

    return {
        "name": _element_name(payload),
        "category": category,
        "action": action,
        "snapshot_name": snapshot_name.strip(),
    }


def make_frame_plot_dict(payload):
    """Validate a frame plot target and its two-axis projection."""
    if not isinstance(payload, dict):
        raise InvalidElementData("Expected a JSON object.")

    project = payload.get("project", "xy")
    if not isinstance(project, str) or project not in Projections.__members__:
        raise InvalidElementData("Select a valid pair of frame plot axes.")

    return {
        "name": _element_name(payload),
        "project": Projections[project],
    }


def make_raytrace_dict(payload):
    """Validate the browser ray-tracing form and build PyPO's run dictionary."""
    if not isinstance(payload, dict):
        raise InvalidElementData("Expected a JSON object.")

    def selected_name(field, label):
        value = payload.get(field)
        if not isinstance(value, str) or not value.strip() or len(value) > 256:
            raise InvalidElementData(f"Select a valid {label}.")
        return value.strip()

    output_name = _element_name({"name": payload.get("fr_out")})
    tolerance = abs(_finite_number(payload.get("tol", 1e-3), "tol"))
    initial_guess = _finite_number(payload.get("t0", 1), "t0")
    thread_count = _finite_number(payload.get("nThreads", 1), "nThreads")
    if (
        not thread_count.is_integer()
        or thread_count < 1
        or thread_count > np.iinfo(np.uint32).max
    ):
        raise InvalidElementData(
            f"nThreads must be an integer between 1 and {np.iinfo(np.uint32).max}."
        )

    device = payload.get("device", "CPU")
    if device not in ("CPU", "GPU"):
        raise InvalidElementData("Select CPU or GPU hardware.")

    return {
        "fr_in": selected_name("fr_in", "input frame"),
        "t_name": selected_name("t_name", "target surface"),
        "fr_out": output_name,
        "tol": tolerance,
        "nThreads": int(thread_count),
        "t0": initial_guess,
        "device": device,
    }


def make_focus_finder_dict(payload):
    """Validate the selected raytrace frame for focus finding."""
    if not isinstance(payload, dict):
        raise InvalidElementData("Expected a JSON object.")

    frame_name = payload.get("frame")
    if (
        not isinstance(frame_name, str)
        or not frame_name.strip()
        or len(frame_name) > 256
    ):
        raise InvalidElementData("Select a valid raytrace frame.")

    return {"frame": frame_name.strip()}


def make_reflector_dict(payload):
    """Validate a quadric form and convert it to the dictionary PyPO expects.

    The selected parameterization determines which fields PyPO requires:
    focus mode uses focal points/vertex, while manual mode uses coefficients.
    The grid mode similarly selects cartesian limits or UV parameters.
    """
    if not isinstance(payload, dict):
        raise InvalidElementData("Expected a JSON object.")

    quadric_type = payload.get("type")
    if not isinstance(quadric_type, str) or quadric_type not in ELEMENT_TYPES:
        raise InvalidElementData("Select Parabola, Hyperbola, or Ellipse.")
    if quadric_type == "Plane":
        raise InvalidElementData("Select Parabola, Hyperbola, or Ellipse.")

    name = _element_name(payload)

    pmode = payload.get("pmode")
    if pmode not in ("focus", "manual"):
        raise InvalidElementData("Select a parameter mode.")

    gmode = payload.get("gmode")
    if gmode not in ("xy", "uv"):
        raise InvalidElementData("Select a grid mode.")

    grid_size = _vector(payload, "gridsize", 2, integer=True)
    if np.any(grid_size <= 0):
        raise InvalidElementData("Grid size values must be positive.")
    # Check the product too: each dimension can be valid while the grid overall
    # is still too large to allocate safely.
    if int(grid_size[0]) * int(grid_size[1]) > MAX_GRID_POINTS:
        raise InvalidElementData("Grid size may contain at most 2,000,000 points.")

    reflector = {
        "name": name.strip(),
        "pmode": pmode,
        "gmode": gmode,
        "gridsize": grid_size,
        "flip": payload.get("flip", False),
    }
    if not isinstance(reflector["flip"], bool):
        raise InvalidElementData("flip must be a boolean.")

    if pmode == "focus":
        reflector["focus_1"] = _vector(payload, "focus_1", 3)
        if quadric_type == "Parabola":
            reflector["vertex"] = _vector(payload, "vertex", 3)
        else:
            # Hyperbolas and ellipses are defined by both foci and eccentricity.
            reflector["focus_2"] = _vector(payload, "focus_2", 3)
            reflector["ecc"] = parse_scalar(payload, "ecc")
    else:
        coefficient_count = 2 if quadric_type == "Parabola" else 3
        reflector["coeffs"] = _vector(payload, "coeffs", coefficient_count)

    if quadric_type == "Ellipse":
        orientation = payload.get("orient", "x")
        if orientation not in ("x", "z"):
            raise InvalidElementData("Major axis orientation must be x or z.")
        reflector["orient"] = orientation

    if gmode == "xy":
        reflector["lims_x"] = _vector(payload, "lims_x", 2)
        reflector["lims_y"] = _vector(payload, "lims_y", 2)
    else:
        # UV surfaces can be offset, eccentric, or rotated in their local plane.
        reflector["lims_u"] = _vector(payload, "lims_u", 2)
        reflector["lims_v"] = _vector(payload, "lims_v", 2)
        reflector["gcenter"] = (
            _vector(payload, "gcenter", 2) if "gcenter" in payload else np.zeros(2)
        )
        reflector["ecc_uv"] = parse_scalar(payload, "ecc_uv") if "ecc_uv" in payload else 0.0
        reflector["rot_uv"] = parse_scalar(payload, "rot_uv") if "rot_uv" in payload else 0.0

    surface_error = payload.get("surface_error", False)
    if not isinstance(surface_error, bool):
        raise InvalidElementData("surface_error must be a boolean.")
    if surface_error:
        # Surface error is optional and only add its fields when enabled.
        reflector["rms"] = parse_scalar(payload, "rms")
        reflector["rms_seed"] = parse_scalar(payload, "rms_seed", integer=True)

    return quadric_type, reflector


def make_plane_dict(payload):
    """Validate a plane form and convert it to the dictionary PyPO expects.

    Plane grids support cartesian (xy), parametric (uv), and angular (AoE)
    bounds; the chosen mode controls which limit fields are included.
    """
    if not isinstance(payload, dict):
        raise InvalidElementData("Expected a JSON object.")

    gmode = payload.get("gmode")
    if gmode not in ("xy", "uv", "AoE"):
        raise InvalidElementData("Select a grid mode.")

    grid_size = _vector(payload, "gridsize", 2, integer=True)
    if np.any(grid_size <= 0):
        raise InvalidElementData("Grid size values must be positive.")
    # Bound total grid allocation, not just individual dimensions.
    if int(grid_size[0]) * int(grid_size[1]) > MAX_GRID_POINTS:
        raise InvalidElementData("Grid size may contain at most 2,000,000 points.")

    flip = payload.get("flip", False)
    if not isinstance(flip, bool):
        raise InvalidElementData("flip must be a boolean.")

    plane = {
        "name": _element_name(payload),
        "gmode": gmode,
        "gridsize": grid_size,
        "flip": flip,
    }

    if gmode == "xy":
        plane["lims_x"] = _vector(payload, "lims_x", 2)
        plane["lims_y"] = _vector(payload, "lims_y", 2)
    elif gmode == "uv":
        plane["lims_u"] = _vector(payload, "lims_u", 2)
        plane["lims_v"] = _vector(payload, "lims_v", 2)
        plane["gcenter"] = (
            _vector(payload, "gcenter", 2)
            if "gcenter" in payload
            else np.zeros(2)
        )
        plane["ecc_uv"] = parse_scalar(payload, "ecc_uv") if "ecc_uv" in payload else 0.0
        plane["rot_uv"] = parse_scalar(payload, "rot_uv") if "rot_uv" in payload else 0.0
    else:
        # AoE (azimuth/elevation) grids use their own angular limit names.
        plane["lims_Az"] = _vector(payload, "lims_Az", 2)
        plane["lims_El"] = _vector(payload, "lims_El", 2)

    surface_error = payload.get("surface_error", False)
    if not isinstance(surface_error, bool):
        raise InvalidElementData("surface_error must be a boolean.")
    if surface_error:
        if gmode == "AoE":
            raise InvalidElementData("Surface error is not supported with AoE grid mode.")
        plane["rms"] = parse_scalar(payload, "rms")
        plane["rms_seed"] = parse_scalar(payload, "rms_seed", integer=True)

    return plane


def make_frame_dict(payload, frame_type):
    """Validate tube/Gaussian form fields and normalize them for PyPO.

    Both frame types have a ray-count limit. Their remaining fields differ:
    tube frames specify ring/angle geometry, while Gaussian frames require
    physical beam parameters and optionally a deterministic random seed.
    """
    if not isinstance(payload, dict):
        raise InvalidElementData("Expected a JSON object.")

    frame = {
        "name": _element_name(payload),
        "nRays": parse_scalar(payload, "nRays", integer=True),
    }
    if frame["nRays"] > MAX_FRAME_RAYS:
        raise InvalidElementData(f"Number of rays may not exceed {MAX_FRAME_RAYS}.")

    if frame_type == "tube":
        frame["nRing"] = parse_scalar(payload, "nRing", integer=True)
        if frame["nRing"] > MAX_FRAME_RAYS:
            raise InvalidElementData(f"Number of rings may not exceed {MAX_FRAME_RAYS}.")
        for field in ("angx0", "angy0", "x0", "y0"):
            frame[field] = parse_scalar(payload, field)
    else:
        for field in ("n", "lam", "x0", "y0"):
            frame[field] = parse_scalar(payload, field)
        if frame["n"] <= 0 or frame["lam"] <= 0:
            raise InvalidElementData("Refractive index and wavelength must be positive.")
        if frame["x0"] <= 0 or frame["y0"] <= 0:
            raise InvalidElementData("Gaussian beamwaists must be positive.")
        if "seed" in payload:
            frame["seed"] = parse_scalar(payload, "seed", integer=True)
        else:
            # PyPO uses -1 to request a non-fixed seed when none was supplied.
            frame["seed"] = -1

    return frame
