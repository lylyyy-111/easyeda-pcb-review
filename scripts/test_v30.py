import json
from pathlib import Path
import tempfile
import unittest
import zipfile
from audit import review
from copper import trace
from test_v20 import pad,check
from test_plated import circuit
from test_vias import via


def area(p,uid,lid,paths,n="S",strokes=()):
    p["POUR",uid]=dict(netName=n,layerId=lid)
    p["POURED",json.dumps(["POURED",uid])]=dict(pourFill=[
        dict(fill=True,path=paths,strokeWidth=0),
        *[dict(fill=False,path=[s],strokeWidth=w) for s,w in strokes]])


def fixture():
    p={k:v for k,v in circuit().items() if k[0]=="LAYER"}
    p["PAD","L"]=pad(0,0)
    p["PAD","R"]=pad(100,0)
    return p


class CopperZones(unittest.TestCase):
    def setUp(self):
        self.p=fixture()
        self.rect=["R",-10,10,120,20,0,0]

    def path(self):
        return trace(check(self.p)["copper"],"L","R")

    def test_thermal(self):
        area(self.p,"a",1,[self.rect,["CIRCLE",0,0,8]])
        self.assertEqual(self.path()["status"],"no_modeled_path")
        area(self.p,"a",1,[self.rect,["CIRCLE",0,0,8]],strokes=[([2,0,"L",12,0],2)])
        self.assertEqual([x["kind"] for x in self.path()["steps"]],["PAD","POUR","PAD"])

    def test_same_id_two_islands(self):
        area(self.p,"a",1,[["CIRCLE",0,0,12],["CIRCLE",100,0,12]])
        self.assertEqual(self.path()["status"],"no_modeled_path")
        area(self.p,"b",1,[["R",10,3,80,6,0,0]])
        self.assertEqual(len(self.path()["steps"]),5)

    def test_layer_transition(self):
        self.p["PAD","R"]["layerId"]=2
        for lid in (1,2):
            area(self.p,str(lid),lid,[self.rect])
        self.assertEqual(self.path()["status"],"no_modeled_path")
        self.p["VIA","v"]=dict(via(50,0),holeDiameter=6,viaDiameter=12)
        self.assertEqual([s["kind"] for s in self.path()["steps"]],["PAD","POUR","VIA","POUR","PAD"])
        self.p["VIA","v"]["unusedInnerLayers"]=[2]
        self.assertEqual(self.path()["status"],"no_modeled_path")

    def test_drill_cut(self):
        area(self.p,"c",1,[["R",0,2,100,4,0,0]])
        self.p["PAD","h"]=dict(pad(50,0,net="",layer=12),plated=False,
                               hole=dict(holeType="ROUND",width=10,height=10))
        self.assertEqual(self.path()["status"],"no_modeled_path")

    def test_no_implicit_join(self):
        area(self.p,"orphan",1,[self.rect])
        del self.p["POUR","orphan"]
        self.p["POUR","outer"]=dict(netName="S",layerId=1,path=[self.rect])
        b=check(self.p)
        self.assertEqual(len(b["copper"]["zone_issues"]),2)
        self.assertEqual(self.path()["status"],"no_modeled_path")

    def test_stroke_open(self):
        self.p["POUR","p"]=dict(netName="S",layerId=1)
        self.p["POURED",'["POURED","p"]']=dict(pourFill=[
            dict(fill=False,strokeWidth=1,path=[[0,0,"L",0,25,100,25]])])
        self.assertEqual(self.path()["status"],"no_modeled_path")

    def test_layer_fill(self):
        self.p["LAYER_FILL",'["LAYER_FILL",1]']=dict(fill=[dict(id="f",netName="S",path=[self.rect])])
        self.assertEqual(self.path()["steps"][1]["kind"],"LAYER_FILL")

    def test_foreign_overlap_and_cutout(self):
        area(self.p,"b",1,[self.rect],"N")
        self.assertEqual(check(self.p)["counts"]["copper_contact"],2)
        area(self.p,"b",1,[self.rect,["CIRCLE",0,0,8],["CIRCLE",100,0,8]],"N")
        self.assertNotIn("copper_contact",check(self.p)["counts"])

    def test_arc_and_teardrop(self):
        self.p["ARC","arc"]=dict(layerId=1,startX=0,startY=0,endX=90,endY=0,
                                 angle=180,arcType="DOT",width=3,netName="S")
        self.p["TEARDROP","td"]=dict(layerId=1,netName="S",path=[88,0,"L",97,5,97,-5])
        self.assertEqual(self.path()["status"],"modeled_path")

    def test_grid_not_solid(self):
        self.p["FILL","a"]=dict(netName="S",layerId=1,fillStyle="GRID",path=[self.rect])
        self.assertEqual(self.path()["status"],"no_modeled_path")

    def test_explicit_zone_group(self):
        area(self.p,"a",1,[self.rect,["CIRCLE",70,40,5]])
        b=check(self.p)
        self.assertEqual(b["counts"]["unanchored_zone"],1)
        self.assertEqual(b["copper"]["net_rows"][0]["before"],2)
        self.assertEqual(b["copper"]["net_rows"][0]["islands"],1)


class Replay(unittest.TestCase):
    def test_order_and_scope(self):
        def rec(k,i,v,t=1):
            return json.dumps(dict(type=k,id=i,ticket=t))+"||"+(json.dumps(v) if v else "")+"|\n"
        def head(k,uid):
            return rec("DOCHEAD","",dict(docType=k,uuid=uid))
        def device(m):
            return rec("COMPONENT","r",dict(attrs={"Designator":"R1","Value":m}))
        data=head("PCB","a")+rec("META","META",dict(board="A"))+device("100k")
        data+=rec("LAYER","top",dict(layerId=1,layerName="T",layerType="TOP"))
        data+=rec("POUR","p",dict(layerId=1,netName="S"))
        data+=rec("POURED",'["POURED","p"]',None,3)
        data+=rec("POURED",'["POURED", "p"]',dict(pourFill=[dict(fill=True,path=[["CIRCLE",0,0,40]])]),1)
        for uid,val in [("A","10k"),("B","13k")]:
            data+=head("SCH","s"+uid)+rec("META","META",dict(board=uid))
            data+=head("SCH_PAGE","p"+uid)+rec("META","META",dict(schematic="s"+uid))+device(val)
        data+=head("PCB","removed")+rec("DELETE_DOC","",dict(isDelete=True))
        with tempfile.TemporaryDirectory() as d:
            f=Path(d)/"s.epro2"
            with zipfile.ZipFile(f,"w") as z:
                z.writestr("history.epru",data)
            b,=review(f)["boards"]
            self.assertEqual(b["design"]["pages"],1)
            self.assertEqual(b["design"]["differences"][0]["sch"],"10k")
            self.assertEqual(len(b["copper"]["zone_issues"]),1)
            self.assertFalse(b["copper"]["zones"])
