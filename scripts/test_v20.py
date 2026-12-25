import base64
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from audit import board_review,settings,compact
from online import select_live,review_live
from test_geometry import segment
from test_plated import circuit,write_pad_case
from plated_pads import resolve_pads
from test_vias import via


def pad(x,y,kind="RECT",layer=1,net="S",angle=0,w=10,h=10,r=0):
    return dict(centerX=x,centerY=y,layerId=layer,netName=net,padAngle=angle,
                defaultPad=dict(width=w,height=h,padType=kind,radius=r))


def check(p):
    resolve_pads(p,{})
    return board_review(p,settings())


class CopperTest(unittest.TestCase):
    def setUp(self):
        self.p = {k:v for k,v in circuit().items() if k[0]=="LAYER"}
        self.p["PAD","L"]=pad(0,0)
        self.p["PAD","R"]=pad(100,0,"ELLIPSE")

    def test_edge(self):
        self.p["LINE","wire"]=segment((6,0),(94,0),2)
        b=check(self.p)
        self.assertNotIn("pad_groups",b["counts"])
        self.assertEqual([p["contacts"] for p in b["copper"]["pads"]],[1,1])
        self.p["LINE","wire"]["startX"]=6.01
        self.assertEqual(check(self.p)["counts"]["pad_groups"],1)

    def test_crossing(self):
        self.p["LINE","wire"]=segment((0,0),(100,0))
        self.p["LINE","other"]=segment((40,-15),(40,15),net="OTHER")
        self.assertEqual(check(self.p)["counts"]["copper_contact"],1)
        self.p["LINE","other"]["layerId"]=2
        self.assertNotIn("copper_contact",check(self.p)["counts"])

    def test_mid_join(self):
        self.p["LINE","a"]=segment((0,0),(50,0))
        self.p["LINE","b"]=segment((50,-50),(50,50))
        self.p["LINE","c"]=segment((50,12),(100,0))
        self.assertNotIn("pad_groups",check(self.p)["counts"])

    def test_via_layer(self):
        self.p["PAD","R"]["layerId"]=2
        self.p["LINE","a"]=segment((2,0),(47,0))
        self.p["LINE","b"]=segment((54,0),(98,0),layer=2)
        self.p["VIA","v"]=dict(via(50,0),viaDiameter=10)
        self.assertNotIn("pad_groups",check(self.p)["counts"])
        self.p["VIA","v"]["unusedInnerLayers"]=[2]
        self.assertIn("pad_groups",check(self.p)["counts"])
        self.p["VIA","v"]["viaType"]="BLIND"
        self.assertEqual(check(self.p)["copper"]["skipped"]["via"],1)

    def test_rounded_corner(self):
        self.p["PAD","L"]=pad(0,0,r=5)
        self.p["PAD","X"]=pad(4,4,net="X",w=0.2,h=0.2)
        self.assertNotIn("copper_contact",check(self.p)["counts"])
        self.p["PAD","L"]=pad(0,0)
        self.assertIn("copper_contact",check(self.p)["counts"])

    def test_rotation(self):
        self.p["PAD","L"]=pad(0,0,"OVAL",angle=90,w=20,h=4)
        self.p["PAD","X"]=pad(0,8,net="X",w=1,h=1)
        self.assertIn("copper_contact",check(self.p)["counts"])
        self.p["PAD","L"]["padAngle"]=0
        self.assertNotIn("copper_contact",check(self.p)["counts"])

    def test_unknown(self):
        self.p["PAD","L"]=pad(0,0,"POLYGON")
        self.assertEqual(check(self.p)["copper"]["skipped"]["pad"],1)


class LiveTest(unittest.TestCase):
    def setUp(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/"test.epro2"
            write_pad_case(p)
            raw=p.read_bytes()
        self.msg=dict(project="test",uuid="pcb",body=base64.b64encode(raw).decode(),
                      size=len(raw),counts={"LINE":2,"VIA":0,"COMPONENT":1})

    def test_review(self):
        with patch("online.capture",return_value=self.msg):
            report=compact(review_live("test"),net="3V3")
            self.assertEqual(report["source"]["divergent"],[])
            self.assertNotIn("body",report["source"])
            self.assertEqual(report["boards"][0]["copper"]["pads"][0]["ref"],"J1")

    def test_changed(self):
        self.msg["counts"]["VIA"]=10
        with patch("online.capture",return_value=self.msg):
            report=review_live()
            self.assertEqual(report["source"]["divergent"],["VIA"])
            self.assertIn("VIA",report["boards"][0]["notes"][0])

    def test_mismatch(self):
        for key,val in [("uuid","bad"),("project","wrong"),("size",1),("body","aaaa")]:
            with self.assertRaises(ValueError):
                select_live({**self.msg,key:val},"test")

    def test_fallback(self):
        with patch("online.capture",side_effect=RuntimeError("offline")):
            with self.assertRaises(RuntimeError):
                review_live("test")
