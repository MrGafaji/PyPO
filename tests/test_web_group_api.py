import json
import runpy
import sys
import unittest
from http.server import HTTPServer
from pathlib import Path
from threading import Thread
from urllib.error import HTTPError
from unittest.mock import call, patch
from urllib.request import Request, urlopen

import numpy as np
from PyPO.Enums import GridModes, Projections
import web.backend.webserver as webserver

try:
    from . import TestTemplates
except ImportError:
    import TestTemplates


class TestGroupAPI(unittest.TestCase):
    def setUp(self):
        self.previous_system = webserver.SYSTEM
        self.previous_figure = webserver.CURRENT_FIGURE
        self.previous_frame_types = webserver.FRAME_TYPES.copy()
        self.previous_frame_sources = webserver.FRAME_SOURCES.copy()
        webserver.CURRENT_FIGURE = None
        self.system = TestTemplates.getSystemWithReflectors()
        webserver.SYSTEM = self.system
        webserver.FRAME_TYPES = {}
        webserver.FRAME_SOURCES = {}
        self.server = HTTPServer(("127.0.0.1", 0), webserver.PyPOWebHandler)
        self.server_thread = Thread(target=self.server.serve_forever)
        self.server_thread.start()
        self.base_url = f"http://127.0.0.1:{self.server.server_port}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.server_thread.join()
        if (
            webserver.CURRENT_FIGURE is not None
            and webserver.CURRENT_FIGURE is not self.previous_figure
        ):
            webserver.plt.close(webserver.CURRENT_FIGURE)
        webserver.CURRENT_FIGURE = self.previous_figure
        webserver.SYSTEM = self.previous_system
        webserver.FRAME_TYPES = self.previous_frame_types
        webserver.FRAME_SOURCES = self.previous_frame_sources

    def _post(self, path, payload):
        request = Request(
            f"{self.base_url}{path}",
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(request) as response:
            return json.load(response)

    def test_group_creation_uses_selected_reflectors(self):
        member = next(iter(self.system.system))

        result = self._post(
            "/api/groups",
            {"name": "new_group", "members": [member]},
        )

        self.assertEqual(result["created"], "new_group")
        self.assertEqual(self.system.groups["new_group"]["members"], [member])

    def test_frame_plot_uses_selected_projection(self):
        frame_name = next(iter(self.system.frames))
        plot_frame = self.system.plotRTframe
        with patch.object(self.system, "plotRTframe", wraps=plot_frame) as plot_spy:
            self._post(
                "/api/frames/plot",
                {"name": frame_name, "project": "yz", "size": 300},
            )

        plot_spy.assert_called_once_with(
            frame_name,
            project=Projections.yz,
            ret=True,
        )

    def test_system_plot_includes_selected_propagated_frames(self):
        frame_data = {
            "nRays": 1,
            "nRing": 1,
            "angx0": 0,
            "angy0": 0,
            "x0": 1,
            "y0": 1,
        }
        for frame_name, frame_type in (
            ("source_frame", "Tube"),
            ("propagated_frame", "Raytrace"),
            ("second_propagated_frame", "Raytrace"),
        ):
            self.system.createTubeFrame(
                webserver.make_frame_dict(
                    {"name": frame_name, **frame_data},
                    "tube",
                )
            )
            webserver.FRAME_TYPES[frame_name] = frame_type
        webserver.FRAME_SOURCES.update(
            {
                "propagated_frame": "source_frame",
                "second_propagated_frame": "propagated_frame",
            }
        )

        with patch.object(
            self.system,
            "plotSystem",
            side_effect=lambda **kwargs: webserver.plt.subplots(),
        ) as plot_spy:
            self._post("/api/system/plot", {"size": 300})
            self._post(
                "/api/system/plot",
                {"ray_frames": ["second_propagated_frame"], "size": 300},
            )
            self._post(
                "/api/system/plot",
                {"include_rays": True, "size": 300},
            )

        self.assertEqual(
            plot_spy.call_args_list,
            [
                call(show=False, ret=True),
                call(
                    show=False,
                    ret=True,
                    RTframes=["propagated_frame", "second_propagated_frame"],
                ),
                call(
                    show=False,
                    ret=True,
                    RTframes=[
                        "source_frame",
                        "propagated_frame",
                        "second_propagated_frame",
                    ],
                ),
            ],
        )

    def test_system_plot_adds_legacy_single_source_to_selected_frame(self):
        frame_data = {
            "nRays": 1,
            "nRing": 1,
            "angx0": 0,
            "angy0": 0,
            "x0": 1,
            "y0": 1,
        }
        for frame_name, frame_type in (
            ("source_frame", "Tube"),
            ("propagated_frame", "Raytrace"),
        ):
            self.system.createTubeFrame(
                webserver.make_frame_dict(
                    {"name": frame_name, **frame_data},
                    "tube",
                )
            )
            webserver.FRAME_TYPES[frame_name] = frame_type

        with patch.object(
            self.system,
            "plotSystem",
            side_effect=lambda **kwargs: webserver.plt.subplots(),
        ) as plot_spy:
            self._post(
                "/api/system/plot",
                {"ray_frames": ["propagated_frame"], "size": 300},
            )

        plot_spy.assert_called_once_with(
            show=False,
            ret=True,
            RTframes=["source_frame", "propagated_frame"],
        )

    def test_system_plot_draws_selected_propagation_segment(self):
        frame_data = {
            "nRays": 1,
            "nRing": 1,
            "angx0": 0,
            "angy0": 0,
            "x0": 1,
            "y0": 1,
        }
        for frame_name, position in (
            ("source_frame", [0, 0, 0]),
            ("propagated_frame", [0, 0, 10]),
        ):
            self.system.createTubeFrame(
                webserver.make_frame_dict(
                    {"name": frame_name, **frame_data},
                    "tube",
                )
            )
            if position != [0, 0, 0]:
                self.system.translateGrids(
                    frame_name,
                    np.asarray(position),
                    obj=webserver.Objects.FRAME,
                )
        webserver.FRAME_TYPES.update(
            {"source_frame": "Tube", "propagated_frame": "Raytrace"}
        )
        webserver.FRAME_SOURCES["propagated_frame"] = "source_frame"

        self._post(
            "/api/system/plot",
            {"ray_frames": ["propagated_frame"], "size": 300},
        )

        ray_line = webserver.CURRENT_FIGURE.axes[0].lines[-1]
        self.assertEqual(len(ray_line.get_data_3d()[0]), 2)

    def test_system_plot_rejects_source_frames_in_ray_selection(self):
        source_frame = next(iter(self.system.frames))
        webserver.FRAME_TYPES[source_frame] = "Tube"

        with self.assertRaises(HTTPError) as error:
            self._post("/api/system/plot", {"ray_frames": [source_frame]})

        self.assertEqual(error.exception.code, 400)

    def test_system_plot_rejects_non_boolean_include_rays(self):
        with self.assertRaises(HTTPError) as error:
            self._post("/api/system/plot", {"include_rays": "yes"})

        self.assertEqual(error.exception.code, 400)

    def test_focus_finder_creates_and_returns_focus_objects(self):
        frame_name = "input_frame"
        self.system.createTubeFrame(
            webserver.make_frame_dict(
                {
                    "name": frame_name,
                    "nRays": 1,
                    "nRing": 1,
                    "angx0": 0,
                    "angy0": 0,
                    "x0": 1,
                    "y0": 1,
                },
                "tube",
            )
        )
        webserver.FRAME_TYPES[frame_name] = "Raytrace"
        focus_position = np.asarray([1.0, 2.0, 3.0])

        def find_focus(name):
            self.system.addPlane(
                webserver.make_plane_dict(
                    {
                        "name": f"focal_plane_{name}",
                        "gmode": "xy",
                        "gridsize": [3, 3],
                        "lims_x": [-1, 1],
                        "lims_y": [-1, 1],
                    }
                )
            )
            self.system.createTubeFrame(
                webserver.make_frame_dict(
                    {
                        "name": f"focus_{name}",
                        "nRays": 1,
                        "nRing": 1,
                        "angx0": 0,
                        "angy0": 0,
                        "x0": 1,
                        "y0": 1,
                    },
                    "tube",
                )
            )
            return focus_position

        with patch.object(self.system, "findRTfocus", side_effect=find_focus) as focus_spy:
            result = self._post("/api/analysis/focus", {"frame": frame_name})

        focus_spy.assert_called_once_with(frame_name)
        self.assertEqual(result["focus_plane"], f"focal_plane_{frame_name}")
        self.assertEqual(result["focus_frame"], f"focus_{frame_name}")
        self.assertEqual(result["position"], focus_position.tolist())
        self.assertEqual(
            webserver.FRAME_TYPES[f"focus_{frame_name}"],
            "Focus",
        )
        self.assertIn(f"focal_plane_{frame_name}", self.system.system)
        self.assertIn(f"focus_{frame_name}", self.system.frames)
        with self.assertRaises(HTTPError) as conflict:
            self._post("/api/analysis/focus", {"frame": frame_name})
        self.assertEqual(conflict.exception.code, 409)

    def test_focus_finder_rejects_unpropagated_source_frames(self):
        frame_name = "source_frame"
        self.system.createTubeFrame(
            webserver.make_frame_dict(
                {
                    "name": frame_name,
                    "nRays": 1,
                    "nRing": 1,
                    "angx0": 0,
                    "angy0": 0,
                    "x0": 1,
                    "y0": 1,
                },
                "tube",
            )
        )
        webserver.FRAME_TYPES[frame_name] = "Tube"

        with self.assertRaises(HTTPError) as error:
            self._post("/api/analysis/focus", {"frame": frame_name})

        self.assertEqual(error.exception.code, 400)
        self.assertIn("Propagate the frame", error.exception.read().decode())
        self.assertNotIn(f"focal_plane_{frame_name}", self.system.system)
        self.assertNotIn(f"focus_{frame_name}", self.system.frames)

    def test_removing_group_only_preserves_members_and_other_groups(self):
        members = list(self.system.system)[:2]
        self.system.groupElements("remove_only", members[0])
        self.system.groupElements("shared_group", *members)

        self._post(
            "/api/groups/remove",
            {"name": "remove_only", "remove_members": False},
        )

        self.assertIn(members[0], self.system.system)
        self.assertNotIn("remove_only", self.system.groups)
        self.assertEqual(self.system.groups["shared_group"]["members"], members)

    def test_removing_group_members_updates_other_groups(self):
        members = list(self.system.system)[:3]
        self.system.groupElements("remove_members", *members[:2])
        self.system.groupElements("other_group", *members[1:])

        self._post(
            "/api/groups/remove",
            {"name": "remove_members", "remove_members": True},
        )

        self.assertNotIn(members[0], self.system.system)
        self.assertNotIn(members[1], self.system.system)
        self.assertEqual(self.system.groups["other_group"]["members"], [members[2]])

    def test_transforming_group_transforms_all_members(self):
        members = list(self.system.system)[:2]
        self.system.groupElements("transform_group", *members)
        positions = {
            member: self.system.system[member]["pos"].copy() for member in members
        }

        self._post(
            "/api/elements/transform",
            {
                "name": "transform_group",
                "category": "group",
                "operation": "translation",
                "mode": "relative",
                "vector": [1, 2, 3],
            },
        )

        for member in members:
            np.testing.assert_allclose(
                self.system.system[member]["pos"] - positions[member],
                [1, 2, 3],
            )

    def test_snapshots_support_reflectors_frames_and_groups(self):
        members = list(self.system.system)[:2]
        frame_name = "snapshot_frame"
        self.system.createTubeFrame(
            webserver.make_frame_dict(
                {
                    "name": frame_name,
                    "nRays": 8,
                    "nRing": 3,
                    "angx0": 3,
                    "angy0": 3,
                    "x0": 25,
                    "y0": 25,
                },
                "tube",
            )
        )
        webserver.FRAME_TYPES[frame_name] = "Tube"
        group_name = "snapshot_group"
        self.system.groupElements(group_name, *members)
        objects = (
            ("reflector", members[0]),
            ("frame", frame_name),
            ("group", group_name),
        )
        reflector_transforms = {
            member: self.system.system[member]["transf"].copy() for member in members
        }
        frame_transform = self.system.frames[frame_name].transf.copy()

        for category, name in objects:
            self._post(
                "/api/snapshots",
                {
                    "name": name,
                    "category": category,
                    "action": "take",
                    "snapshot_name": "before_transform",
                },
            )

        translation = np.asarray([1.0, 0.0, 0.0])
        self.system.translateGrids(members[0], translation)
        self.system.translateGrids(
            frame_name,
            translation,
            obj=webserver.Objects.FRAME,
        )
        self.system.translateGrids(
            group_name,
            translation,
            obj=webserver.Objects.GROUP,
        )

        for category, name in reversed(objects):
            self._post(
                "/api/snapshots",
                {
                    "name": name,
                    "category": category,
                    "action": "revert",
                    "snapshot_name": "before_transform",
                },
            )

        for member in members:
            np.testing.assert_allclose(
                self.system.system[member]["transf"],
                reflector_transforms[member],
            )
        np.testing.assert_allclose(
            self.system.frames[frame_name].transf,
            frame_transform,
        )

        for category, name in objects:
            self._post(
                "/api/snapshots",
                {
                    "name": name,
                    "category": category,
                    "action": "delete",
                    "snapshot_name": "before_transform",
                },
            )
        self.assertNotIn("before_transform", self.system.system[members[0]]["snapshots"])
        self.assertNotIn("before_transform", self.system.frames[frame_name].snapshots)
        self.assertNotIn(
            "before_transform",
            self.system.groups[group_name]["snapshots"],
        )

    def test_snapshot_api_rejects_unknown_object_or_snapshot(self):
        with self.assertRaises(HTTPError) as context:
            request = Request(
                f"{self.base_url}/api/snapshots",
                data=json.dumps(
                    {
                        "name": "unknown",
                        "category": "reflector",
                        "action": "take",
                        "snapshot_name": "saved",
                    }
                ).encode(),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            urlopen(request)
        self.assertEqual(context.exception.code, 404)

        with self.assertRaises(HTTPError) as context:
            request = Request(
                f"{self.base_url}/api/snapshots",
                data=json.dumps(
                    {
                        "name": next(iter(self.system.system)),
                        "category": "reflector",
                        "action": "revert",
                        "snapshot_name": "missing",
                    }
                ).encode(),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            urlopen(request)
        self.assertEqual(context.exception.code, 404)


class TestStandaloneServerImports(unittest.TestCase):
    def test_standalone_import_includes_group_and_plot_validators(self):
        backend_dir = Path(__file__).resolve().parents[1] / "web" / "backend"
        sys.path.insert(0, str(backend_dir))
        try:
            module = runpy.run_path(
                str(backend_dir / "webserver.py"),
                run_name="webserver_standalone_import_test",
            )
        finally:
            sys.path.remove(str(backend_dir))

        self.assertTrue(callable(module["make_group_dict"]))
        self.assertTrue(callable(module["make_frame_plot_dict"]))
        self.assertTrue(callable(module["make_snapshot_dict"]))
        self.assertTrue(callable(module["make_focus_finder_dict"]))


class TestTutorialDemoSetup(unittest.TestCase):
    def test_empty_app_system_matches_gui_tutorial_one_starting_elements(self):
        previous_system = webserver.SYSTEM
        previous_frame_types = webserver.FRAME_TYPES
        previous_frame_sources = webserver.FRAME_SOURCES
        webserver.SYSTEM = webserver.System(verbose=False, override=False)
        webserver.FRAME_TYPES = {}
        webserver.FRAME_SOURCES = {}
        try:
            webserver.initialize_demo_elements()

            self.assertEqual(list(webserver.SYSTEM.system), ["primary"])
            self.assertEqual(list(webserver.SYSTEM.frames), ["start"])
            self.assertEqual(webserver.FRAME_TYPES, {"start": "Tube"})

            primary = webserver.SYSTEM.system["primary"]
            self.assertEqual(primary["pmode"], "focus")
            self.assertEqual(primary["gmode"], GridModes.uv.value)
            np.testing.assert_array_equal(primary["focus_1"], [0, 0, 3500])
            np.testing.assert_array_equal(primary["vertex"], [0, 0, 0])
            np.testing.assert_array_equal(primary["gridsize"], [801, 801])
            np.testing.assert_array_equal(primary["lims_u"], [0, 5000])
            np.testing.assert_array_equal(primary["lims_v"], [0, 360])

            start = webserver.SYSTEM.frames["start"]
            self.assertEqual(start.size, 401)
            np.testing.assert_allclose(start.pos, [0, 0, 3000])
        finally:
            webserver.SYSTEM = previous_system
            webserver.FRAME_TYPES = previous_frame_types
            webserver.FRAME_SOURCES = previous_frame_sources


if __name__ == "__main__":
    unittest.main()
