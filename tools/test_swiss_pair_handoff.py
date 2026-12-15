"""Validate the static CH pair handoff with synthetic receipts."""

import unittest
from pathlib import Path

from swiss_split_ch_pair import pair_arguments
from test_swiss_acceptance_request import sample_arguments
from verify_swiss_split_ch import ASSEMBLY_FLAGS, checked_pair_arguments


PAIR_FIELD = "controlChPairArguments"
XML_SHA = "a" * 64
OTHER_SHA = "f" * 64


def receipts():
    path = r"C:\synthetic\machine.xml"
    axes = sample_arguments(Path("synthetic"))["expectedAxes"]
    angles = [0, 45.25, 90]
    result = dict(ASSEMBLY_FLAGS, xmlPath=path, skeleton=dict(xmlSha256=XML_SHA), generatedCh=[],
                  axisComparison=dict(matches=True, actualCount=9, expectedCount=9, missingFromSpec=[],
                                      missingFromSkeleton=[], differences=[]),
                  headAuditArguments=dict(path=path, sourceSha256=XML_SHA, expectedAxes=axes,
                                          swissHeadAnglesDeg=angles))
    audit = dict(schema="mm.machine-files/1", complete=True, sourceSha256=XML_SHA, links=[],
                 xmlAxisComparison=dict(matches=True, expectedCount=9, comparedCount=9, comparedFields=27,
                                        kinematicsChecked=False, unitsChecked=False, differences=[], unresolved=[]),
                 swissHeads=[dict(angleDeg=a, effectiveDeg=a, initialDeg=45.25, designDeg=0,
                                  xmlAxisParameters=[dict(axis=row["axis"], status="ok", min=row["min"],
                                                          max=row["max"], initialValue=row["home"])
                                                     for row in reversed(axes)]) for a in angles])
    for node, osd_hash, ch_hash in (("AxisX1", "b", "c"), ("AxisY2", "d", "e")):
        osd_sha, ch_sha = osd_hash * 64, ch_hash * 64
        result["generatedCh"].append(dict(model=f"Images/{node}.ch", sourceOsdSha256=osd_sha,
                                          sha256=ch_sha))
        audit["links"].append(dict(
            parentId=node, schemaIndex=0, referencesValid=True,
            osd=dict(reference=f"Images\\{node}.osd", status="ok", sha256=osd_sha),
            ch=dict(reference=f"Images\\{node}.ch", status="ok", sha256=ch_sha),
        ))
    result[PAIR_FIELD] = pair_arguments(result)
    return result, audit


class SwissPairHandoffTest(unittest.TestCase):
    def test_numeric_axis_summary_cannot_mask_changed_head_poses(self):
        for legacy in (False, True):
            for change in (
                lambda args, heads: heads.clear(),
                lambda args, heads: heads.reverse(),
                lambda args, heads: heads.append(heads[0]),
                lambda args, heads: heads[1].pop("designDeg"),
                lambda args, heads: heads[0].update(designDeg=False),
                lambda args, heads: heads[1].update(initialDeg=30),
                lambda args, heads: heads[1].update(angleDeg=0, effectiveDeg=0),
                lambda args, heads: heads[1].update(effectiveDeg=32.75),
                lambda args, heads: heads[-1].update(designDeg=12.5, effectiveDeg=77.5),
                lambda args, heads: heads[1]["xmlAxisParameters"].pop(),
                lambda args, heads: heads[0]["xmlAxisParameters"][0].update(initialValue=15),
                lambda args, heads: args["swissHeadAnglesDeg"].reverse(),
                lambda args, heads: next(row for row in args["expectedAxes"] if row["axis"] == "B").update(design=12.5),
            ):
                result, audit = receipts()
                if legacy:
                    del result[PAIR_FIELD]
                change(result["headAuditArguments"], audit["swissHeads"])
                with self.subTest(legacy=legacy, line=change.__code__.co_firstlineno), self.assertRaises(ValueError):
                    checked_pair_arguments(result, audit, allow_legacy=legacy)

    def test_matching_but_non_control_design_is_rejected(self):
        result, audit = receipts()
        args = result["headAuditArguments"]
        next(row for row in args["expectedAxes"] if row["axis"] == "B")["design"] = 12.5
        for pose in audit["swissHeads"]:
            pose.update(designDeg=12.5, effectiveDeg=pose["angleDeg"] - 12.5)
        with self.assertRaises(ValueError):
            checked_pair_arguments(result, audit)

    def test_complete_files_do_not_override_axis_mismatches(self):
        for legacy in (False, True):
            for change in (
                lambda r, a: r["axisComparison"].update(matches=False),
                lambda r, a: a["xmlAxisComparison"].update(matches=False),
                lambda r, a: a["xmlAxisComparison"].update(comparedCount=8),
                lambda r, a: a["xmlAxisComparison"].update(unresolved=["Y2"]),
                lambda r, a: a["swissHeads"][0]["xmlAxisParameters"][0].update(explicitlyDisabled=True),
                lambda r, a: a.pop("xmlAxisComparison"),
            ):
                result, audit = receipts()
                if legacy:
                    del result[PAIR_FIELD]
                change(result, audit)
                with self.subTest(legacy=legacy, change=change), self.assertRaises(ValueError):
                    checked_pair_arguments(result, audit, allow_legacy=legacy)

    def test_returns_original_request(self):
        result, audit = receipts()
        audit["links"].reverse()
        self.assertIs(checked_pair_arguments(result, audit), result[PAIR_FIELD])

    def test_missing_request_requires_legacy_mode(self):
        result, audit = receipts()
        del result[PAIR_FIELD]
        with self.assertRaises(ValueError):
            checked_pair_arguments(result, audit)
        self.assertEqual(checked_pair_arguments(result, audit, allow_legacy=True), pair_arguments(result))

    def test_invalid_request_never_falls_back_to_legacy(self):
        for value in (None, {}, []):
            with self.subTest(value=value):
                result, audit = receipts()
                result[PAIR_FIELD] = value
                with self.assertRaises(ValueError):
                    checked_pair_arguments(result, audit, allow_legacy=True)

    def test_explicit_unavailability_precedes_pair_validation(self):
        for value, reason in (
            ("axis_mismatch", "axis_mismatch"),
            ("axis_comparison_missing", "axis_comparison_missing"),
            ("image_set_mismatch", "image_set_mismatch"),
            (None, "unknown reason"),
            (["axis_mismatch"], "unknown reason"),
            ("arbitrary server text", "unknown reason"),
        ):
            for legacy in (False, True):
                for has_pair in (False, True):
                    with self.subTest(value=value, legacy=legacy, has_pair=has_pair):
                        result, audit = receipts()
                        if not has_pair:
                            del result[PAIR_FIELD]
                            del result["generatedCh"]
                        result["controlChPairUnavailable"] = value
                        with self.assertRaises(ValueError) as raised:
                            checked_pair_arguments(result, audit, allow_legacy=legacy)
                        self.assertEqual(str(raised.exception), f"controlChPairUnavailable: {reason}")

    def test_rejects_modified_request(self):
        for field in ("rotation", "translation", "sourceSha256", "osdSha256", "chSha256"):
            with self.subTest(field=field):
                result, audit = receipts()
                request = result[PAIR_FIELD]
                body = request["secondBody"]
                if field == "rotation":
                    body["separatedToBase"][0:3] = [0, -1, 0]
                    body["separatedToBase"][4:7] = [1, 0, 0]
                elif field == "translation":
                    body["overlapToBase"][3] += 1
                elif field == "sourceSha256":
                    request[field] = OTHER_SHA
                else:
                    body[field] = OTHER_SHA
                with self.assertRaises(ValueError):
                    checked_pair_arguments(result, audit, allow_legacy=True)

    def test_rejects_missing_or_ambiguous_y2(self):
        for source in ("generatedCh", "links"):
            for count in (0, 2):
                with self.subTest(source=source, y2_count=count):
                    result, audit = receipts()
                    rows = result[source] if source == "generatedCh" else audit[source]
                    rows[1:] = [dict(rows[1]) for _ in range(count)]
                    with self.assertRaises(ValueError):
                        checked_pair_arguments(result, audit)

    def test_rejects_mismatched_audit(self):
        for row_name, field, value in (
            ("input", "path", "other.xml"),
            ("input", "sourceSha256", OTHER_SHA),
            ("audit", "complete", False),
            ("audit", "sourceSha256", OTHER_SHA),
            ("link", "schemaIndex", 1),
            ("link", "referencesValid", False),
            ("osd", "sha256", OTHER_SHA),
            ("ch", "sha256", OTHER_SHA),
            ("osd", "status", "missing"),
            ("ch", "reference", r"Images\AxisX1.ch"),
        ):
            with self.subTest(row_name=row_name, field=field):
                result, audit = receipts()
                link = audit["links"][1]
                rows = dict(input=result["headAuditArguments"], audit=audit, link=link,
                            osd=link["osd"], ch=link["ch"])
                rows[row_name][field] = value
                with self.assertRaises(ValueError):
                    checked_pair_arguments(result, audit)


if __name__ == "__main__":
    unittest.main()
