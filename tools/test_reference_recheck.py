"""Static AxisY controls. No editor, XML writes, installations or user files."""
from math import inf, nan, nextafter
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

from verify_reference_recheck import (TEMPLATE, TOLERANCE, UNSUPPORTED, XML, ZERO, axis_y,
                                      compare_axis_y, pinned_axis_y, shift, verify)


def points(center=ZERO, face=ZERO):
    return dict(units="mm", frame="assembly-zero", spindleFace=list(face), tableCenter=list(center))


def operation(matrix, key="T1", kind="TTranslateX", value="1"):
    return ET.SubElement(matrix, "SCType", ID=key, Type=kind, DefaultValue=value)


def synthetic():
    root = ET.Element("SCCollection")
    machine = ET.SubElement(root, "SCType", Type="AbstractMachine")
    schema = ET.SubElement(machine, "Schema")
    meta = ET.SubElement(schema, "SCType", ID="MechanismParameters")
    ET.SubElement(meta, "SCType", ID="GenericMachine_Template", DefaultValue=TEMPLATE)
    states = ET.SubElement(machine, "MachineStateParameters")

    def axis(parent, letter, sign):
        key = "Axis" + letter
        node = ET.SubElement(parent, "SCType", ID=key, Type="TMachineAxis")
        ET.SubElement(node, "AxisType", DefaultValue="Linear")
        ET.SubElement(node, "ParameterName", DefaultValue=key + "Pos")
        direction = ET.SubElement(node, "Direction")
        for a in "XYZ":
            ET.SubElement(direction, a, DefaultValue=sign if a == letter else "0")
        state = ET.SubElement(states, "SCType", Type="TMachineStateParameter", ID=key + "Pos")
        ET.SubElement(state, "Address", DefaultValue=letter)
        return node

    y = axis(schema, "Y", "-1")
    x = axis(y, "X", "-1")
    z = axis(schema, "Z", "1")
    wrapper = ET.SubElement(x, "SCType", ID="WorkpieceWorkpieceWrapper", Type="TMachineNode")
    work = ET.SubElement(wrapper, "SCType", ID="Workpiece", Type="TWorkpieceHolderNode")
    tool = ET.SubElement(z, "SCType", ID="Tool", Type="TToolHolderNode")
    return root, (schema, y, x, z, wrapper, work, tool)


class ReferenceRecheckTests(unittest.TestCase):
    def test_published_and_numeric_cases(self):
        cases = verify()
        self.assertTrue(cases["reference-mcp20"]["matches"])
        self.assertEqual(cases["rounded"]["componentMatches"], [False] * 3)
        self.assertEqual(cases["lost-offset"]["componentMatches"], [True, False, True])
        self.assertEqual(cases["boundary"]["actual"][2], nextafter(TOLERANCE, inf))
        self.assertEqual(cases["boundary"]["componentMatches"], [True, True, False])

    def test_pin_before_parser(self):
        with patch.object(ET, "fromstring", side_effect=AssertionError):
            with self.assertRaisesRegex(ValueError, "Unexpected reference fixture"):
                pinned_axis_y(b"not the sample")
        self.assertEqual(pinned_axis_y(XML.read_bytes()), (-160.123456789, 125.125, -449.11111111112))

    def test_signed_limits_and_independent_components(self):
        for sign in (-1, 1):
            t = sign * TOLERANCE
            self.assertTrue(compare_axis_y(points(), [t, t, t])["matches"])
            for index in range(3):
                actual = [t, t, t]
                actual[index] = nextafter(t, sign * inf)
                report = compare_axis_y(points(), actual)
                self.assertFalse(report["matches"])
                self.assertEqual(report["componentMatches"], [i != index for i in range(3)])

    def test_invalid_inputs_and_overflow(self):
        for ref in (dict(points(), frame="Base"), dict(points(), units="inch"), points([1, 2]),
                    points([False, 0, 0]), points([inf, 0, 0]), points([1e308]*3, [-1e308]*3)):
            with self.assertRaisesRegex(ValueError, "REFERENCE_FORMAT"):
                compare_axis_y(ref, ZERO)
        for actual in (None, [], [True]*3, ["0"]*3, [0, nan, 0], [inf]*3, [-1e308]*3):
            with self.assertRaisesRegex(ValueError, UNSUPPORTED):
                compare_axis_y(points([1e308]*3), actual)

    def test_absent_and_sparse_translations(self):
        root, (_, y, *_) = synthetic()
        self.assertEqual(axis_y(root), ZERO)
        matrix = ET.SubElement(y, "Matrix")
        operation(matrix, "T1", "TTranslateZ", "-2.5e-3")
        operation(matrix, "T2", "TTranslateX", "5")
        self.assertEqual(axis_y(root), (5, 0, -0.0025))

    def test_rounded_numeric_sample_on_new_nodes(self):
        root, (_, y, *_) = synthetic()
        matrix = ET.SubElement(y, "Matrix")
        for i, (axis, value) in enumerate(zip("XYZ", ("-160.12", "125.13", "-449.11")), 1):
            operation(matrix, f"T{i}", "TTranslate" + axis, value)
        ref = points([-35.123456789, 85.125, 75.88888888888], [125, -40, 525])
        self.assertEqual(compare_axis_y(ref, axis_y(root)), verify()["rounded"])

    def test_rotation_and_unexpected_offset_on_each_branch(self):
        for index in range(7):
            for kind in ("TRotateZ", "TTranslateY"):
                if index == 1 and kind == "TTranslateY":
                    continue
                root, nodes = synthetic()
                operation(ET.SubElement(nodes[index], "Matrix"), kind=kind)
                with self.assertRaisesRegex(ValueError, UNSUPPORTED):
                    axis_y(root)

    def test_duplicate_nodes_matrices_and_operations(self):
        for key in ("AxisY", "AxisX", "AxisZ", "Workpiece", "Tool", "WorkpieceWorkpieceWrapper"):
            root, (_, _, x, *_) = synthetic()
            ET.SubElement(x, "SCType", ID=key)
            with self.assertRaisesRegex(ValueError, UNSUPPORTED):
                axis_y(root)
        for issue in ("second", "id", "component", "alternate", "unexpected", "nested", "empty"):
            root, (_, y, *_) = synthetic()
            matrix = ET.SubElement(y, "Matrix")
            if issue != "empty":
                op = operation(matrix)
            if issue == "second":
                ET.SubElement(y, "Matrix")
            elif issue == "id":
                operation(matrix, kind="TTranslateY")
            elif issue == "component":
                operation(matrix, key="T2")
            elif issue == "alternate":
                ET.SubElement(y, "SCType", Type="Matrix")
            elif issue == "unexpected":
                ET.SubElement(matrix, "Rotate")
            elif issue == "nested":
                ET.SubElement(op, "Value")
            with self.assertRaisesRegex(ValueError, UNSUPPORTED):
                axis_y(root)

    def test_reject_other_geometry_or_ambiguous_bindings(self):
        for path in ("SCType/Schema/SCType/SCType[@ID='GenericMachine_Template']",
                     ".//SCType[@ID='AxisY']/Direction/Y", ".//SCType[@ID='AxisX']/AxisType",
                     ".//SCType[@ID='AxisZ']/ParameterName", ".//SCType[@ID='AxisYPos']/Address"):
            root, _ = synthetic()
            root.find(path).set("DefaultValue", "unexpected")
            with self.assertRaisesRegex(ValueError, UNSUPPORTED):
                axis_y(root)
        root, (schema, y, x, *_) = synthetic()
        y.remove(x)
        schema.append(x)
        with self.assertRaisesRegex(ValueError, UNSUPPORTED):
            axis_y(root)

    def test_reject_bad_literal_or_expression(self):
        for value in ("", "NaN", "INF", "-1e999", "0_1", "0,125", "d1", "1 + 3"):
            node = ET.Element("SCType")
            operation(ET.SubElement(node, "Matrix"), value=value)
            with self.assertRaisesRegex(ValueError, UNSUPPORTED):
                shift(node)
