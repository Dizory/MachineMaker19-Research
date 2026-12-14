"""Exercise the independent MM-09 binary comparison without a local installation."""
import struct
import unittest

from verify_milling_worker import EXAMPLE, IDENTITY, check_image, load, sparse_cases, split_pose


HEADER = b"OpenGL stream file (version 2.00)".ljust(105, b"\x00")
MATRIX = struct.pack("<B16d", 7, 0, 1, 0, 0, -1, 0, 0, 0, 0, 0, 1, 0, 17, -23, 12, 1)
POSE = [0, -1, 0, 17, 1, 0, 0, -23, 0, 0, 1, 12, 0, 0, 0, 1]
VERTEX = struct.pack("<B3f", 3, 1, 2, 3)
SNAP = struct.pack("<B6d", 8, 1, 2, 3, 0, 1, 0)
BODY = HEADER + VERTEX + SNAP


class MillingImages(unittest.TestCase):
    def test_explicit_and_implicit_identity(self):
        self.assertFalse(check_image(BODY, BODY, IDENTITY))
        self.assertTrue(check_image(BODY + struct.pack("<B16d", 7, *IDENTITY), BODY, IDENTITY))
        with self.assertRaisesRegex(ValueError, "pose"):
            check_image(BODY + MATRIX, BODY, IDENTITY)

    def test_sparse_cases_cover_each_target_subset_once(self):
        doc = load(EXAMPLE / "example.mm.json")
        request = dict(layout=load(EXAMPLE / "layout.json"), poses=load(EXAMPLE / "poses.json"))
        seen = set()
        for case, job in sparse_cases(doc, request):
            bindings = job["layout"]["bindings"]
            targets = frozenset(b["target"] for b in bindings)
            self.assertTrue(targets <= {"Base", "X", "Y", "Z"})
            self.assertLessEqual(len(targets), 2)
            self.assertEqual(len(targets), len(bindings))
            self.assertNotIn(targets, seen)
            seen.add(targets)
            assigned = {n["id"]: n["model"] for n in case["nodes"] if n["model"]}
            self.assertEqual(set(assigned), {b["nodeId"] for b in bindings})
            self.assertEqual(set(assigned.values()), {m["path"] for m in case["models"]})
            self.assertEqual(job["poses"]["placements"], [
                dict(nodeId=b["nodeId"], matrixRowMajor=IDENTITY) for b in reversed(bindings)])
        self.assertEqual(len(seen), 11)
        self.assertEqual(doc, load(EXAMPLE / "example.mm.json"))
        self.assertEqual(request["layout"], load(EXAMPLE / "layout.json"))
        self.assertEqual(request["poses"], load(EXAMPLE / "poses.json"))

    def test_only_the_pose_record_may_change(self):
        self.assertEqual(split_pose(BODY), (BODY, None, None))
        data = HEADER + VERTEX + MATRIX + SNAP
        check_image(data, BODY, POSE)
        self.assertEqual(split_pose(data)[2], len(HEADER + VERTEX) + 1)
        for changed in (HEADER + MATRIX + SNAP, HEADER + MATRIX + VERTEX,
                        HEADER + MATRIX + SNAP + VERTEX, data[:-1] + b"\x01"):
            with self.subTest(length=len(changed)), self.assertRaisesRegex(ValueError, "content"):
                check_image(changed, BODY, POSE)

    def test_missing_duplicate_wrong_and_truncated_poses(self):
        for bad in (BODY, BODY + MATRIX * 2, BODY + MATRIX[:-1], BODY + b"\xff",
                    BODY + MATRIX[:-8] + struct.pack("<d", float("nan"))):
            with self.subTest(length=len(bad)), self.assertRaises(ValueError):
                check_image(bad, BODY, POSE)
        with self.assertRaisesRegex(ValueError, "pose"):
            check_image(BODY + MATRIX, BODY, [1, *POSE[1:]])
