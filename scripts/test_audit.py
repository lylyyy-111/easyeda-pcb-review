import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from audit import review, settings, board_review, compact, save_report
from reference import Plane
from signals import closest
from test_geometry import segment
from test_vias import via


def sample():
    p = {("META","M"):dict(title="四层演示 · 合成样例")}
    def add(kind,key,data):
        p[kind,json.dumps([kind,key])] = data
    for i,(layer,kind) in enumerate([(1,"TOP"),(16,"SIGNAL"),(15,"SIGNAL"),(2,"BOTTOM")]):
        add("LAYER",layer,dict(layerId=layer,layerType=kind,layerName=kind+" "+str(layer)))
        add("LAYER_PHYS",layer,dict(zIndex=i))
    for lid in (16,15):
        uid = "g"+str(lid)
        p["POUR",uid] = dict(netName="GND",layerId=lid)
        paths = [[-10,-10,"L",410,-10,410,310,-10,310]]
        if lid==16:
            paths.append([140,20,"L",180,20,180,90,140,90])
        add("POURED",uid,dict(pourFill=[dict(fill=True,strokeWidth=0,path=paths)]))
    for name,y,end in [("USB_D+",50,310),("USB_D-",58,280)]:
        add("NET",name,dict(differentialName="USB",equalLengthGroupName=None))
        p["LINE",name]=segment((10,y),(end,y),5,name)
    p["LINE","in"] = segment((15,150),(200,150),5,"CLK")
    p["LINE","out"] = segment((200,150),(380,250),5,"CLK",2)
    p["VIA","clk"] = via(200,150,net="CLK")
    p["VIA","gnd"] = via(380,150,"SUTURE","GND")
    for i,(a,b,w) in enumerate([(15,80,20),(80,120,5),(120,320,20)]):
        p["LINE",str(i)] = segment((a,220),(b,220),w,"3V3")
    return p


def write_fixture(path, pcb):
    raw = ""
    for board in [pcb,{("LAYER","1"):dict(layerId=1,layerName="Top",layerType="TOP")}]:
        for (k,uid),v in [(("DOCHEAD",""),dict(docType="PCB")),*board.items()]:
            raw += json.dumps(dict(type=k,id=uid))+"||"+json.dumps(v)+"|\n"
    with zipfile.ZipFile(path,"w") as z:
        z.writestr("synthetic.epru",raw)


class AuditTests(unittest.TestCase):
    def setUp(self):
        self.p = sample()

    def check(self,**cfg):
        return board_review(self.p,settings(cfg))

    def test_geometry_distance(self):
        self.assertEqual(closest((0,0),(10,10),(10,0),(0,10))[0],0)
        self.assertEqual(closest((0,0),(5,0),(8,4),(11,8))[0],5)
        self.assertEqual(closest((0,0),(10,0),(3,0),(6,0))[0],0)

    def test_summary(self):
        b = self.check()
        self.assertEqual(b["counts"],dict(width_step=2,power_neck=1,pair_gap=1,length_delta=1,plane_gap=2,return_via=1))
        self.assertEqual(b["reference"]["stack"],[1,16,15,2])
        self.assertEqual(b["groups"][0]["min_gap"],3)
        self.assertEqual(b["groups"][0]["delta"],30)
        self.assertEqual([h["length"] for h in b["hits"] if h["rule"]=="plane_gap"],[40,40])

    def test_boundaries(self):
        self.assertEqual(self.check(gap_mil=3,skew_mil=30,return_mil=180,void_mil=41)["counts"],
                         dict(width_step=2,power_neck=1))

    def test_group_sources(self):
        for k,v in self.p.items():
            if k[0]=="NET":
                v.update(differentialName=None,equalLengthGroupName="bus")
        self.assertEqual([g["source"] for g in self.check()["groups"]],["suffix","length"])
        self.assertEqual([g["source"] for g in self.check(pairs=[["USB_D+","USB_D-"]])["groups"]],["manual","length"])

    def test_unknown_length(self):
        self.p["ARC","bend"]=dict(netName="USB_D-")
        self.assertNotIn("length_delta",self.check()["counts"])
        self.p["LINE","extra"]=segment((11,0),(12,0),net="USB_D+")
        self.assertEqual(len(self.check()["groups"][0]["uncertain"]),2)

    def test_no_cache_no_inference(self):
        del self.p["POURED",json.dumps(["POURED","g16"])]
        b = self.check()
        self.assertNotIn("plane_gap",b["counts"])
        self.assertEqual(b["reference"]["checked"],1)
        self.assertTrue(b["notes"])

    def test_stack_fallback(self):
        del self.p["LAYER_PHYS",json.dumps(["LAYER_PHYS",16])]
        self.assertEqual(self.check()["reference"]["checked"],0)
        self.assertEqual(self.check(reference_layers={"1":16,"2":15})["reference"]["checked"],4)

    def test_unsupported_and_partial(self):
        part = self.p["POURED",json.dumps(["POURED","g16"])]["pourFill"]
        part.append(dict(fill=True,path=[["unknown"]]))
        self.assertNotIn("plane_gap",self.check()["counts"])

    def test_circular_and_stroke(self):
        pl = Plane()
        pl.add([[0,0,"L",100,0,100,100,0,100],["CIRCLE",50,50,10]])
        self.assertFalse(pl.inside((50,50)))
        self.assertTrue(pl.inside((50,20)))
        pl.stroke([[20,50,"L",80,50]],2)
        self.assertTrue(pl.inside((50,50)))
        self.assertFalse(pl.inside((50,53)))
        p = Plane()
        p.add([[0,0,"ARC",180,20,0,"ARC",180,0,0]])
        self.assertTrue(p.inside((10,0)))

    def test_no_false_return(self):
        self.p["VIA","gnd"]=via(210,150,"SUTURE","GND")
        self.assertNotIn("return_via",self.check()["counts"])
        del self.p["VIA","gnd"]
        self.assertNotIn("return_via",self.check(reference_layers={"2":16})["counts"])

    def test_options(self):
        for opt in [dict(ratio=1),dict(typo=0),dict(gap_mil=-1),dict(pairs=[["A","A"]]),
                    dict(reference_layers={"top":1}),dict(signal_nets="bad"),dict(void_mil=float("inf"))]:
            with self.assertRaises(ValueError):
                settings(opt)

    def test_end_to_end(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/"fixture.epro2"
            self.p["META","M"]["title"]="</script><img src=x>"
            write_fixture(path,self.p)
            before=path.read_bytes()
            r=review(path)
            self.assertEqual(len(r["boards"]),2)
            self.assertEqual(r["boards"][1]["hits"],[])
            self.assertEqual(compact(r,1,0,"plane_gap")["boards"][0]["matched"],2)
            dest=save_report(r,Path(temp))
            self.assertNotIn("</script><img",dest.read_text(encoding="utf-8"))
            self.assertNotEqual(dest, save_report(r,Path(temp)))
            self.assertEqual(before,path.read_bytes())
