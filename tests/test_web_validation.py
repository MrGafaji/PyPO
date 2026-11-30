import unittest

from web_validation import InvalidElementData, make_raytrace_dict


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


if __name__ == "__main__":
    unittest.main()
