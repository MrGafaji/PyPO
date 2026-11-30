import unittest

from web.backend.web_validation import (
    InvalidElementData,
    make_frame_plot_dict,
    make_focus_finder_dict,
    make_group_dict,
    make_group_removal_dict,
    make_raytrace_dict,
    make_removal_dict,
    make_snapshot_dict,
    make_transformation_dict,
)


class TestRaytraceValidation(unittest.TestCase):
    def test_raytrace_form_defaults_match_pypo(self):
        run_dict = make_raytrace_dict(
            {
                "fr_in": "source_frame",
                "t_name": "target_reflector",
                "fr_out": "output_frame",
            }
        )

        self.assertEqual(
            run_dict,
            {
                "fr_in": "source_frame",
                "t_name": "target_reflector",
                "fr_out": "output_frame",
                "tol": 1e-3,
                "nThreads": 1,
                "t0": 1.0,
                "device": "CPU",
            },
        )

    def test_raytrace_rejects_invalid_thread_count(self):
        with self.assertRaises(InvalidElementData):
            make_raytrace_dict(
                {
                    "fr_in": "source_frame",
                    "t_name": "target_reflector",
                    "fr_out": "output_frame",
                    "nThreads": 0,
                }
            )

    def test_raytrace_rejects_invalid_hardware(self):
        with self.assertRaises(InvalidElementData):
            make_raytrace_dict(
                {
                    "fr_in": "source_frame",
                    "t_name": "target_reflector",
                    "fr_out": "output_frame",
                    "device": "TPU",
                }
            )


class TestGroupValidation(unittest.TestCase):
    def test_group_name_and_members_are_normalized(self):
        group = make_group_dict(
            {"name": "  Primary  ", "members": [" mirror_a ", "mirror_b"]}
        )

        self.assertEqual(
            group,
            {"name": "Primary", "members": ["mirror_a", "mirror_b"]},
        )

    def test_group_requires_at_least_one_unique_member(self):
        for members in ([], ["mirror_a", "mirror_a"]):
            with self.subTest(members=members):
                with self.assertRaises(InvalidElementData):
                    make_group_dict({"name": "Primary", "members": members})

    def test_group_rejects_invalid_member_names(self):
        with self.assertRaises(InvalidElementData):
            make_group_dict({"name": "Primary", "members": ["bad name"]})

    def test_group_removal_defaults_to_preserving_members(self):
        removal = make_group_removal_dict({"name": "Primary"})

        self.assertEqual(removal, {"name": "Primary", "remove_members": False})

    def test_group_removal_rejects_non_boolean_member_choice(self):
        with self.assertRaises(InvalidElementData):
            make_group_removal_dict({"name": "Primary", "remove_members": "yes"})

    def test_group_can_be_selected_for_transformation(self):
        transformation = make_transformation_dict(
            {
                "name": "Primary",
                "category": "group",
                "operation": "translation",
                "mode": "relative",
                "vector": [1, 2, 3],
            }
        )

        self.assertEqual(transformation["category"], "group")
        self.assertEqual(transformation["vector"].tolist(), [1.0, 2.0, 3.0])


class TestFramePlotValidation(unittest.TestCase):
    def test_frame_plot_defaults_to_xy_projection(self):
        plot = make_frame_plot_dict({"name": "frame_a"})

        self.assertEqual(plot["name"], "frame_a")
        self.assertEqual(plot["project"].name, "xy")

    def test_frame_plot_accepts_valid_axis_pairs(self):
        for project in ("xy", "yz", "zx", "yx", "zy", "xz"):
            with self.subTest(project=project):
                result = make_frame_plot_dict(
                    {"name": "frame_a", "project": project}
                )
                self.assertEqual(result["project"].name, project)

    def test_frame_plot_rejects_invalid_axis_pairs(self):
        for project in ("xx", "x", "abc", 1):
            with self.subTest(project=project):
                with self.assertRaises(InvalidElementData):
                    make_frame_plot_dict({"name": "frame_a", "project": project})


class TestSnapshotValidation(unittest.TestCase):
    def test_snapshot_operations_validate_and_normalize_payload(self):
        snapshot = make_snapshot_dict(
            {
                "name": " reflector_a ",
                "category": "reflector",
                "action": "take",
                "snapshot_name": "  before-move  ",
            }
        )

        self.assertEqual(
            snapshot,
            {
                "name": "reflector_a",
                "category": "reflector",
                "action": "take",
                "snapshot_name": "before-move",
            },
        )

    def test_snapshot_rejects_invalid_categories_actions_and_names(self):
        base = {
            "name": "reflector_a",
            "category": "reflector",
            "action": "take",
            "snapshot_name": "before_move",
        }
        invalid_payloads = (
            {**base, "category": "source"},
            {**base, "action": "restore"},
            {**base, "snapshot_name": "bad name"},
            {**base, "snapshot_name": ""},
        )
        for payload in invalid_payloads:
            with self.subTest(payload=payload):
                with self.assertRaises(InvalidElementData):
                    make_snapshot_dict(payload)


class TestFocusFinderValidation(unittest.TestCase):
    def test_focus_finder_requires_a_frame_name(self):
        self.assertEqual(
            make_focus_finder_dict({"frame": "  frame_a "}),
            {"frame": "frame_a"},
        )

    def test_focus_finder_rejects_missing_or_invalid_frame_name(self):
        for payload in ({}, {"frame": ""}, {"frame": "  "}, {"frame": 42}):
            with self.subTest(payload=payload):
                with self.assertRaises(InvalidElementData):
                    make_focus_finder_dict(payload)


class TestRemovalValidation(unittest.TestCase):
    def test_removal_defaults_to_preserving_groups(self):
        removal = make_removal_dict({"name": "mirror_a", "category": "reflector"})

        self.assertEqual(
            removal,
            {
                "name": "mirror_a",
                "category": "reflector",
                "delete_empty_groups": [],
            },
        )

    def test_removal_normalizes_selected_empty_groups(self):
        removal = make_removal_dict(
            {
                "name": "mirror_a",
                "category": "reflector",
                "delete_empty_groups": ["  primary  ", "secondary"],
            }
        )

        self.assertEqual(
            removal["delete_empty_groups"],
            ["primary", "secondary"],
        )

    def test_removal_rejects_invalid_empty_group_choices(self):
        invalid_payloads = (
            {
                "name": "mirror_a",
                "category": "reflector",
                "delete_empty_groups": ["primary", " primary "],
            },
            {
                "name": "frame_a",
                "category": "frame",
                "delete_empty_groups": ["primary"],
            },
            {
                "name": "mirror_a",
                "category": "reflector",
                "delete_empty_groups": "primary",
            },
        )
        for payload in invalid_payloads:
            with self.subTest(payload=payload):
                with self.assertRaises(InvalidElementData):
                    make_removal_dict(payload)


if __name__ == "__main__":
    unittest.main()
