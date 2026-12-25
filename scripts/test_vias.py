import unittest
from test_geometry import segment
from via_checks import analyze_vias, review_vias


def via(x, y, kind="NORMAL", net="S"):
    return dict(centerX=x, centerY=y, viaType=kind, netName=net)


class ViaTests(unittest.TestCase):
    def setUp(self):
        self.pcb = {("LAYER", str(i)): dict(layerId=i, layerType=t, layerName=t)
                    for i, t in enumerate(["TOP", "BOTTOM", "SIGNAL"], 1)}
        self.pcb.update({
            ("VIA", "a"): via(0, 0), ("VIA", "b"): via(3, 4),
            ("LINE", "1"): segment((-10, 0), (0, 0)),
            ("LINE", "2"): segment((3, 0), (0, 0), layer=3),
            ("LINE", "3"): segment((3, 0), (3, 4), layer=3),
            ("LINE", "4"): segment((3, 4), (10, 4))})

    def hits(self, limit=7):
        return analyze_vias(self.pcb, None, limit)["hits"]

    def test_path_length(self):
        hit, = self.hits()
        self.assertEqual((hit["layer_ids"], hit["line_ids"], hit["length_mil"]), ([1,3,1], ["2","3"], 7))
        self.assertFalse(self.hits(6.99))

    def test_different_exit_and_branch(self):
        self.pcb["LINE","4"]["layerId"] = 2
        self.assertFalse(self.hits())
        self.pcb["LINE","4"]["layerId"] = 1
        self.pcb["LINE","5"] = segment((3,0),(4,0),layer=3)
        self.assertFalse(self.hits())

    def test_unknown_span_and_unused(self):
        for kind in ["BLIND", "SUTURE", "UNKNOWN"]:
            self.pcb["VIA","b"] = via(3,4,kind)
            self.assertFalse(self.hits())
        self.pcb["VIA","b"] = dict(via(3,4), unusedInnerLayers=[3])
        self.assertFalse(self.hits())

    def test_duplicate(self):
        self.pcb["VIA","c"] = via(0,0)
        hit, = self.hits()
        self.assertEqual((hit["rule"],hit["via_ids"]), ("duplicate_via",["a","c"]))

    def test_same_net_required(self):
        self.pcb["VIA","b"] = via(3,4,net="OTHER")
        hit, = self.hits()
        self.assertEqual((hit["rule"],hit["point"]), ("layer_join_no_via",(3,4)))
        self.assertFalse(analyze_vias(self.pcb, "OTHER", 7)["hits"])

    def test_threshold(self):
        for bad in [0,-1,float("nan"),float("inf")]:
            with self.assertRaises(ValueError):
                review_vias("unused", max_return_mil=bad)
