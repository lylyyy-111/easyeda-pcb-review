import unittest
from test_geometry import segment
from test_vias import via
from power_paths import analyze_power, review_power


class PowerTests(unittest.TestCase):
    def setUp(self):
        self.pcb = {("LAYER", str(i)): dict(layerId=i, layerType=t, layerName=t)
                    for i, t in enumerate(["TOP", "BOTTOM"], 1)}
        for i, w in enumerate([20, 5, 5, 10]):
            self.pcb["LINE", str(i)] = segment((i+1, 0), (i, 0), w)

    def check(self, ratio=2, minimum=None):
        return analyze_power(self.pcb, "S", ratio, minimum)

    def test_merged_and_threshold(self):
        p, = self.check(minimum=6)["paths"]
        h, = p["hits"]
        self.assertEqual((p["length"], h["length"], h["width"]), (4, 2, 5))
        self.assertEqual(h["reasons"], ["below_min", "neck"])
        self.assertEqual(self.check(2.01, 5)["count"], 0)

    def test_one_side_and_missing_net(self):
        del self.pcb["LINE","3"]
        self.assertEqual(self.check()["count"], 0)
        self.assertEqual(self.check(minimum=6)["count"], 1)
        self.assertEqual(analyze_power(self.pcb, "V", 2, None)["paths"], [])

    def test_branch(self):
        self.pcb["LINE","x"] = segment((2,0), (2,1))
        b = self.check()
        self.assertEqual((b["path_count"], b["count"]), (3,0))

    def test_layer_transition(self):
        for i in ("2","3"):
            self.pcb["LINE",i]["layerId"] = 2
        self.assertEqual(self.check()["path_count"], 2)
        for kind in ["BLIND","SUTURE"]:
            self.pcb["VIA","v"] = via(2,0,kind)
            self.assertEqual(self.check()["count"], 0)
        self.pcb["VIA","v"] = via(2,0)
        self.assertEqual(self.check()["paths"][0]["hits"][0]["layers"], [1,2])
        self.pcb["VIA","v"]["unusedInnerLayers"] = [2]
        self.assertEqual(self.check()["path_count"], 2)

    def test_duplicate(self):
        self.pcb["LINE","d"] = segment((1,0),(2,0))
        b = self.check()
        self.assertEqual((b["duplicates_collapsed"], b["paths"][0]["length"]), (1,4))

    def test_ring(self):
        points = [(0,0),(0,3),(4,3),(4,0),(0,0)]
        for i, w in enumerate([5,10,10,5]):
            self.pcb["LINE",str(i)] = segment(points[i],points[i+1],w)
        p, = self.check()["paths"]
        self.assertTrue(p["ring"])
        self.assertEqual((p["length"], p["hits"][0]["length"]), (14,7))

    def test_validation(self):
        for args in [(" ",2,None), ("S",1,None), ("S",2,0), ("S",2,float("nan"))]:
            with self.assertRaises(ValueError):
                review_power("unused", *args)
