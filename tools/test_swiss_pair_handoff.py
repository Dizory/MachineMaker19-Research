"""Validate the static CH pair handoff with synthetic receipts."""

import unittest

from swiss_split_ch_pair import pair_arguments
from verify_swiss_split_ch import checked_pair_arguments


PAIR_FIELD = "controlChPairArguments"
XML_SHA = "a" * 64
OTHER_SHA = "f" * 64


def receipts():
    path = r"C:\synthetic\machine.xml"
    result = dict(xmlPath=path, skeleton=dict(xmlSha256=XML_SHA), generatedCh=[],
                  headAuditArguments=dict(path=path, sourceSha256=XML_SHA))
    audit = dict(schema="mm.machine-files/1", complete=True, sourceSha256=XML_SHA, links=[])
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
