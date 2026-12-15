"""Offline checks for the split-head scenario. No server, machine XML or native code."""
from copy import deepcopy
from pathlib import Path
import unittest

from verify_swiss_osd_assembly import check_handoff, expected_handoff
from verify_swiss_split_machine import ANGLES, check_audit_axes, checked_xml, check_poses


class SplitScenarioTests(unittest.TestCase):
    def test_refuse_external_xml_before_read(self):
        machine = "MM_" + "1" * 32
        with self.assertRaisesRegex(ValueError, "fresh XML path"):
            checked_xml(dict(id=machine, xmlPath=str(Path("other") / (machine + ".xml"))), Path("run"))
        with self.assertRaisesRegex(ValueError, "machine ID"):
            checked_xml(dict(id="../machine"), Path("run"))

    def test_empty_axis_is_pinned_but_not_required(self):
        chain = [dict(role="Base"), dict(role="X1", axis="X1"), dict(role="B", axis="B")]
        rows = [dict(parentId="AxisX1", status="EMPTY_AXIS", model="x"),
                dict(parentId="AxisB", status="ok", model="b")]
        files = [dict(path=p, sha256=v * 64) for p, v in (("x", "1"), ("b", "2"), ("id.xml", "3"))]
        case = dict(id="id", xmlPath="id.xml", images=rows, inventory=dict(files=files),
                    skeleton=dict(kinematicChains=dict(axial11=chain)))
        args = expected_handoff(case)
        self.assertEqual(["AxisB"], args["requiredBodies"])
        self.assertEqual([["Schema", "AxisX1"], ["Schema", "AxisX1", "AxisB"]],
                         [p["schemaPath"] for p in args["expectedImages"]])
        self.assertEqual("3" * 64, args["sourceSha256"])
        case["auditArguments"] = dict(args, path="foreign.xml")
        with self.assertRaisesRegex(ValueError, "Assembly audit arguments.path"):
            check_handoff(self.fail, case)
        rows[1]["status"] = "EMPTY_AXIS"
        case["auditArguments"] = None
        self.assertIsNone(check_handoff(self.fail, case))

    def test_numeric_match_cannot_override_disabled_control_axis(self):
        axes = ("X1", "Y1", "Z1", "C1", "X2", "Y2", "Z2", "C2", "B")
        audit = dict(xmlAxisComparison=dict(matches=True, expectedCount=9, comparedCount=9,
                     comparedFields=27, kinematicsChecked=False, unitsChecked=False, differences=[], unresolved=[]),
                     swissHeads=[dict(xmlAxisParameters=[dict(axis=a, status="ok") for a in axes]) for _ in ANGLES])
        check_audit_axes(audit)
        for axis in ("X1", "Y2"):
            changed = deepcopy(audit)
            changed["swissHeads"][-1]["xmlAxisParameters"][axes.index(axis)]["explicitlyDisabled"] = True
            with self.assertRaisesRegex(ValueError, "Disabled control axis " + axis):
                check_audit_axes(changed)

    def test_pose_correspondence(self):
        ref = [dict(angleDeg=a, effectiveDeg=a, frame="X1", units="mm",
                    fixedBoundsMm=[[0, 0, 0], [1, 1, 1]], rotatingBoundsMm=[[2, 0, 0], [3, 1, 1]],
                    surfaceSeparation=dict(gapMm=1), holders=dict(lathe7=[1]*16, axial11=[2]*16))
               for a in ANGLES]
        check_poses(ref, deepcopy(ref))
        for changed in (ref[:-1], ref[::-1]):
            with self.assertRaises(ValueError):
                check_poses(ref, changed)
        for key in ("lathe7", "axial11"):
            changed = deepcopy(ref)
            changed[1]["holders"][key][7] += 0.01
            with self.assertRaisesRegex(ValueError, key):
                check_poses(ref, changed)
        changed = deepcopy(ref)
        changed[2]["surfaceSeparation"]["gapMm"] = 0
        with self.assertRaisesRegex(ValueError, "gapMm"):
            check_poses(ref, changed)


if __name__ == "__main__":
    unittest.main()
