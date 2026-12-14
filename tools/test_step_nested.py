"""Verify STEP nesting and occurrence detection without running a native importer."""
from hashlib import sha256
import unittest

from verify_base_points import tetrahedron
from verify_milling_worker import IDENTITY
from verify_step_nested import POINTS, check_tree, controls, identify, parent_point, step_assembly, transform


def sample(points):
    data = tetrahedron(points, IDENTITY)
    return data[:105] + bytes([6]) + bytes(64) + data[105:]


class StepNestedTests(unittest.TestCase):
    def test_one_definition_and_four_occurrence_links(self):
        data = step_assembly(nested=True)
        self.assertEqual(sha256(data).hexdigest(), "8bae99c6ddae43a9904cf45b4a56e4a44ee44e2850f580bfe159c07ef1dff4fa")
        self.assertEqual(data.count(b"=FACETED_BREP("), 1)
        self.assertEqual(data.count(b"=PRODUCT("), 3)
        self.assertEqual(data.count(b"=NEXT_ASSEMBLY_USAGE_OCCURRENCE("), 4)

    def test_composed_and_reversed(self):
        corners = {"DB": (-94, 76, 24), "CB": (86, -41, 69), "CA": (111, -28, 58), "DA": (-69, 87, 37)}
        for label, point in corners.items():
            self.assertEqual(controls(label)[0], point)
            self.assertEqual(identify(sample(controls(label))), (label, 12, 0))
        wrong = [transform(parent_point("D", p), 1) for p in POINTS]
        self.assertEqual(wrong[0], (-129, -71, 58))
        with self.assertRaises(ValueError):
            identify(sample(wrong))

    def test_repeated_labels_and_changed_order(self):
        parent = {"": None, "t": "", "u": "t", "v": "t", "i": "u", "j": "v",
                  "1": "i", "2": "i", "3": "j", "4": "j"}
        labels = {"1": "DB", "2": "DA", "3": "CA", "4": "CB"}
        nodes = [dict(id=k, parent=p, name="same", model=k if k in labels else None)
                 for k, p in reversed(parent.items())]
        rows = check_tree(nodes, labels)
        self.assertEqual([(r["nodeId"], r["target"]) for r in rows], [("4", "X"), ("3", "X"), ("2", "Z"), ("1", "Z")])
        for changes in ({"1": "DA"}, {"1": "CB", "4": "DB"}):
            with self.assertRaises(ValueError):
                check_tree(nodes, labels | changes)
