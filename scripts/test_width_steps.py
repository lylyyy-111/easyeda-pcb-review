import json
from pathlib import Path
import tempfile
import unittest
import zipfile
from width_steps import analyze, review


def line(x, width, layer=1, net="V"):
    return dict(startX=0, startY=0, endX=x, endY=0, layerId=layer, width=width, netName=net)


class WidthTests(unittest.TestCase):
    def setUp(self):
        self.pcb = {("LAYER", str(i)): dict(layerId=i, layerName=str(i), layerType=t)
                    for i, t in enumerate(["TOP", "BOTTOM", "DOCUMENT"], 1)}
        self.pcb["LINE", "a"] = line(-10, 20)
        self.pcb["LINE", "b"] = line(6, 5)

    def test_threshold_and_cap(self):
        hit, = analyze(self.pcb, 4, "V")["hits"]
        self.assertTrue(hit["inside_round_cap"])
        self.assertEqual(hit["narrow_id"], "b")
        self.assertEqual(analyze(self.pcb, 4.01, None)["count"], 0)
        self.assertEqual(analyze(self.pcb, 2, "GND")["checked"], 0)
        self.pcb["LINE", "b"] = line(8, 5)
        self.assertFalse(analyze(self.pcb, 2, None)["hits"][0]["inside_round_cap"])

    def test_exclusions(self):
        for b in [line(6, 5, 2), line(6, 5, net="N"), line(6, 5, net=""),
                  line(0, 5), line(6, 20), dict(line(6, 5), startY=0.0001)]:
            with self.subTest(b=b):
                self.pcb["LINE", "b"] = b
                self.assertEqual(analyze(self.pcb, 2, None)["count"], 0)
        for uid in ("a", "b"):
            self.pcb["LINE", uid]["layerId"] = 3
        self.assertEqual(analyze(self.pcb, 2, None)["checked"], 0)

    def test_branch(self):
        self.pcb["LINE", "c"] = dict(line(3, 5), endY=1)
        self.assertEqual(analyze(self.pcb, 2, None)["count"], 0)

    def test_archive(self):
        def record(k, i, v):
            return json.dumps(dict(type=k, id=i)) + "||" + json.dumps(v) + "|\n"
        block = record("DOCHEAD", "", dict(docType="PCB"))
        block += "".join(record(k, i, v) for (k, i), v in self.pcb.items())
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "example.epro2"
            with zipfile.ZipFile(path, "w") as z:
                z.writestr("board.epru", block + block + record("LINE", "b", None)
                           + record("DOCHEAD", "", dict(docType="SCH_PAGE")))
            self.assertEqual([b["count"] for b in review(path)["boards"]], [1, 0])

    def test_invalid_ratio(self):
        for bad in (1, 0, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                review("unused", bad)
