import unittest
from geometry import analyze_geometry, review_geometry


def segment(a, b, width=5, net="S", layer=1):
    return dict(startX=a[0], startY=a[1], endX=b[0], endY=b[1], width=width,
                netName=net, layerId=layer)


class GeometryTests(unittest.TestCase):
    def setUp(self):
        self.pcb = {("LAYER", str(i)): dict(layerId=i, layerType=t, layerName=t)
                    for i, t in enumerate(["TOP", "BOTTOM"], 1)}
        self.pcb["LINE", "a"] = segment((10, 0), (0, 0))

    def hits(self, *args, **kw):
        self.pcb["LINE", "b"] = segment((0, 0), *args, **kw)
        return analyze_geometry(self.pcb, None, 2)["hits"]

    def test_angles(self):
        self.assertEqual(self.hits((1, 1))[0]["angle_deg"], 45)
        for p in [(0, 1), (-1, -1), (1, 0), (0, 0)]:
            self.assertEqual(self.hits(p), [])

    def test_duplicate_direction_and_group(self):
        self.pcb["LINE", "c"] = self.pcb["LINE", "a"].copy()
        hit, = self.hits((10, 0))
        self.assertEqual((hit["rule"], hit["ids"]), ("duplicate", ["a", "b", "c"]))

    def test_isolation(self):
        for kw in [dict(layer=2), dict(net="OTHER"), dict(width=6)]:
            self.assertEqual(self.hits((10, 0), **kw), [])
            self.assertEqual(self.hits((-1, 0), **kw), [])
        self.assertEqual(analyze_geometry(self.pcb, "OTHER", 2)["checked"], 0)

    def test_short_only_once(self):
        self.assertFalse(self.hits((-2.01, 0)))
        self.pcb["LINE", "c"] = segment((-2, 0), (-12, 0))
        hit, = self.hits((-2, 0))
        self.assertEqual(hit["rule"], "short_collinear")
        self.assertEqual(sorted(hit["neighbors"]), ["a", "c"])

    def test_via_and_branch(self):
        self.pcb["VIA", "v"] = dict(netName="S", centerX=0, centerY=0)
        self.assertFalse(self.hits((1, 1)))
        self.assertFalse(self.hits((-1, 0)))
        del self.pcb["VIA", "v"]
        self.pcb["LINE", "c"] = segment((0, 0), (0, 10))
        self.assertFalse(self.hits((1, 1)))
        self.assertFalse(self.hits((-1, 0)))

    def test_threshold(self):
        for bad in [0, -1, float("inf"), float("nan")]:
            with self.assertRaises(ValueError):
                review_geometry("unused", short_mil=bad)
