import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from audit import review
from plated_pads import resolve_pads
from test_geometry import segment
from via_checks import analyze_vias,review_vias
from power_paths import analyze_power,review_power


def through(**kwargs):
    return dict(dict(netName="3V3",num="1",layerId=12,plated=True,centerX=0,centerY=0,
                     hole=dict(holeType="ROUND",width=20,height=20),
                     defaultPad=dict(padType="ELLIPSE",width=40,height=40)),**kwargs)


def circuit():
    return {("LAYER","1"):dict(layerId=1,layerName="top",layerType="TOP"),
            ("LAYER","2"):dict(layerId=2,layerName="bottom",layerType="BOTTOM"),
            ("LINE","a"):segment((-10,0),(0,0),net="3V3"),
            ("LINE","b"):segment((0,0),(10,0),net="3V3",layer=2)}


def footprint_case(side=2, local="p1"):
    board = circuit()
    board["COMPONENT","c"] = dict(attrs={"Designator":"J1"},layerId=side,angle=90,
                                  x=4 if side==1 else -4,y=-2)
    board["ATTR","a"] = dict(parentId="c",key="Footprint",value="fp")
    board["PAD_NET",json.dumps(["PAD_NET","c","1",local])] = dict(padNet="3V3")
    return board, {"fp":{("PAD","p1"):through(centerX=2,centerY=4,netName="IGNORE")}}


def write_pad_case(path):
    def doc(kind,rows):
        records = [(("DOCHEAD",""),dict(docType=kind,uuid="fp" if kind=="FOOTPRINT" else "pcb")),*rows.items()]
        return "".join(json.dumps(dict(type=k,id=i))+"||"+json.dumps(v)+"|\n" for (k,i),v in records)
    board,lib = footprint_case()
    with zipfile.ZipFile(path,"w") as z:
        z.writestr("board.epru",doc("PCB",board))
        z.writestr("library.epru",doc("FOOTPRINT",lib["fp"]))


class PlatedTests(unittest.TestCase):
    def test_standalone(self):
        p=circuit()
        p["PAD","x"]=through()
        resolve_pads(p,{})
        self.assertEqual(analyze_vias(p,None,50)["pad_joins"][0]["pad_id"],"x")
        self.assertEqual(analyze_power(p,"3V3",2,None)["path_count"],1)

    def test_negative_cases(self):
        for opts in [dict(plated=False),dict(hole=None),dict(hole={"width":0,"height":0}),
                     dict(layerId=1),dict(netName="GND"),dict(centerX=0.01),dict(padOffsetX=1),
                     dict(unusedInnerLayers=[2]),dict(defaultPad={"width":20,"height":40})]:
            with self.subTest(opts=opts):
                p=circuit()
                p["PAD","x"]=through(**opts)
                resolve_pads(p,{})
                self.assertEqual(analyze_vias(p,None,50)["counts"]["layer_join_no_via"],1)
                self.assertEqual(analyze_power(p,"3V3",2,None)["path_count"],2)

    def test_rotation_and_mirror(self):
        for side in (1,2):
            for local in ("","p1"):
                p,lib=footprint_case(side,local)
                resolve_pads(p,lib)
                join, = analyze_vias(p,None,50)["pad_joins"]
                self.assertEqual((join["ref"],join["pin"],join["net"]),("J1","1","3V3"))

    def test_unresolved(self):
        for local,missing in [("p1",True),("wrong",False)]:
            p,lib=footprint_case(local=local)
            resolve_pads(p,{} if missing else lib)
            self.assertEqual(analyze_vias(p,None,50)["count"],1)

    def test_same_center(self):
        p=circuit()
        p["PAD","x"]=through()
        p["PAD","y"]=through(netName="GND")
        resolve_pads(p,{})
        self.assertEqual(analyze_vias(p,None,50)["count"],1)

    def test_archive_order_and_tools(self):
        with tempfile.TemporaryDirectory() as t:
            path=Path(t)/"fixture.epro2"
            write_pad_case(path)
            b=review(path)["boards"][0]
            self.assertEqual(b["pad_stats"]["recognized"],1)
            self.assertEqual(b["pad_joins"],review_vias(path)["boards"][0]["pad_joins"])
            self.assertEqual(b["hits"],[])
            self.assertEqual(review_power(path,"3V3")["boards"][0]["path_count"],1)
