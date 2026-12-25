"""Only synthetic components, footprints, copper and currents."""
import json
import unittest
from audit import settings,board_review,compact
from plated_pads import resolve_pads
from test_v20 import pad
from test_geometry import segment
from test_vias import via
from power_review import bridges

CASE=dict(source="IN",load="OUT",layer=1,current_a=2,sheet_mohm=.5,grid_mil=1,budget_mv=7)


def bare():
    return {("LAYER",str(i)):dict(layerId=i,layerName=t,layerType=t)
            for i,t in enumerate(("TOP","BOTTOM"),1)}


def power_fixture():
    pcb=bare()
    pcb["META","M"]=dict(title="电源与球栅阵列 · 合成演示")
    lib={}
    def part(ref,rows,value=""):
        pcb["COMPONENT",ref]=dict(x=0,y=0,layerId=1,angle=0,attrs=dict(Designator=ref,Footprint=ref,Value=value))
        lib[ref]={}
        for pin,x,y,net in rows:
            lib[ref]["PAD",pin]=dict(pad(x,y,"ELLIPSE",w=14,h=14),num=pin)
            if net:
                pcb["PAD_NET",json.dumps(["PAD_NET",ref,pin,""])]=dict(padNet=net)
    part("U1",[(letter+str(col+1),40+col*40,120-i*40,net)
               for i,(letter,nets) in enumerate(zip("ABC",[("VDD","GND","S"),("CLK","VDDIO","IO"),(None,"RST","VDD")]))
               for col,net in enumerate(nets)])
    part("C1",[("1",40,150,"VDD"),("2",80,150,"GND")],"100nF")
    pcb["LINE","c1"]=segment((40,120),(40,150),net="VDD")
    pcb["LINE","c2"]=segment((80,120),(80,150),net="GND")
    pcb["LINE","feed"]=segment((40,120),(0,120),net="VDD")
    pcb["VIA","feed_v"]=dict(via(0,120,net="VDD"),viaDiameter=12,holeDiameter=5)
    pcb["LINE","plane"]=segment((0,120),(120,40),12,"VDD",2)
    pcb["VIA","vip"]=dict(via(120,40,net="VDD"),viaDiameter=12,holeDiameter=5)
    pcb["LINE","stub"]=segment((40,80),(10,80),net="CLK")
    pcb["PAD","IN"]=pad(20,-10,net="3V3")
    pcb["PAD","OUT"]=pad(120,-10,net="3V3")
    pcb["LINE","lane"]=segment((20,-10),(120,-10),10,"3V3")
    pcb["PAD","RET"]=pad(20,-40,net="GND")
    pcb["PAD","RTN"]=pad(120,-40,net="GND")
    pcb["LINE","return"]=segment((20,-40),(120,-40),10,"GND")
    return pcb,lib


def run(pcb,lib=None,**opts):
    resolve_pads(pcb,lib or {})
    return board_review(pcb,settings(opts))


class Engineering(unittest.TestCase):
    def setUp(self):
        self.p,self.lib=power_fixture()

    def check(self,**opts):
        self.board=run(self.p,self.lib,**opts)
        return self.board["engineering"]

    def test_dc_strip_and_loop(self):
        d,loop=self.check(dc_cases=[CASE,dict(CASE,return_source="RET",return_load="RTN")])["dc"]
        self.assertEqual(d["status"],"estimated")
        self.assertAlmostEqual(d["r_mohm"],4.55,places=5)
        self.assertAlmostEqual(loop["drop_mv"],18.2,places=4)
        self.assertAlmostEqual(loop["loss_mw"],36.4,places=4)
        self.assertEqual(self.board["counts"]["dc_drop"],2)

    def test_dc_no_path_or_wrong_contact(self):
        del self.p["LINE","lane"]
        rows=self.check(dc_cases=[CASE,dict(CASE,load="RET"),dict(CASE,load="ghost")])["dc"]
        self.assertEqual([r["status"] for r in rows],["no_modeled_path","invalid_pair","missing_or_ambiguous_pad"])
        self.assertFalse(any("drop_mv" in r for r in rows))

    def test_dc_limits(self):
        rows=self.check(dc_cases=[dict(CASE,grid_mil=.001),dict(CASE,grid_mil=10),dict(CASE,layer=2)])["dc"]
        self.assertEqual([r["status"] for r in rows],["grid_limit","unresolved_contacts","off_layer"])

    def test_dc_cross_layer_only(self):
        self.p["PAD","IN"]["layerId"]=2
        self.assertEqual(self.check(dc_cases=[dict(CASE,source="U1.A1",load="U1.C3")])["dc"][0]["status"],"no_layer_path")

    def test_dc_plane_and_slot(self):
        del self.p["LINE","lane"]
        self.p["POUR","a"]=dict(netName="3V3",layerId=1)
        path=[["R",15,-5,110,10,0,0]]
        self.p["POURED",json.dumps(["POURED","a"])]=dict(pourFill=[dict(fill=True,path=path)])
        self.assertAlmostEqual(self.check(dc_cases=[CASE])["dc"][0]["drop_mv"],9.1,places=4)
        path.append(["R",65,-4,2,12,0,0])
        self.assertNotIn("drop_mv",self.check(dc_cases=[CASE])["dc"][0])

    def test_dc_foreign_contact(self):
        self.p["LINE","x"]=segment((50,0),(50,-20),net="X")
        self.assertEqual(self.check(dc_cases=[CASE])["dc"][0]["status"],"foreign_contact")

    def test_validation(self):
        for opts in (dict(bga_refs="U"),dict(ic_refs=[1]),dict(decap_mil=0),dict(dc_cases=[{}]),dict(pdn_targets={"X":{}}),
                     *[dict(dc_cases=[dict(CASE,**kw)]) for kw in
                       (dict(current_a=True),dict(layer="1"),dict(grid_mil=0),dict(extra=1),
                        dict(sheet_mohm=float("inf")),dict(return_source="RET"))]):
            with self.assertRaises(ValueError):
                settings(opts)

    def test_bridge_and_alternative(self):
        e=self.check()
        self.assertEqual(self.board["counts"]["supply_via"],2)
        self.assertEqual(next(r for r in e["rails"] if r["net"]=="VDD")["changing_vias"],2)
        self.p["LINE","link"]=segment((40,120),(120,40),net="VDD")
        self.check()
        self.assertNotIn("supply_via",self.board["counts"])

    def test_long_graph(self):
        nodes=[["VDD","PAD" if i in (0,3000) else "VIA",str(i),1,[1],[j for j in (i-1,i+1) if 0<=j<=3000]]
               for i in range(3001)]
        self.assertEqual(len(set(bridges(nodes,{"VDD"}))),2999)

    def test_cap_net_match(self):
        e=self.check()
        ds={d["pin"]:d for d in e["decaps"]}
        self.assertEqual(ds["A1"]["shared"],2)
        self.assertEqual(ds["A1"]["supply_mil"],30)
        self.assertEqual(ds["A1"]["value"],"100nF")
        self.assertEqual(ds["B2"]["status"],"missing")
        self.assertEqual(self.board["counts"]["decap_far"],1)
        self.assertFalse(e["dc"])

    def test_bank_no_double_count(self):
        e=self.check(pdn_targets={"VDD":dict(step_a=.3,ripple_mv=30,hold_ns=20)})
        bank=e["banks"][0]
        self.assertEqual((bank["nominal_uf"],bank["ideal_uf"],bank["target_mohm"]),(.1,.2,100))
        self.assertEqual(bank["refs"],["C1"])

    def test_no_assumed_units(self):
        from power_review import nominal_uf
        self.assertEqual(nominal_uf("2.2 μF"),2.2)
        for v in ("104","2.2","DNP","1MF","4.7uF / 10V",100):
            self.assertIsNone(nominal_uf(v))

    def test_split_return(self):
        del self.p["LINE","c2"]
        self.assertEqual(self.check()["decaps"][0]["status"],"return_split")
        self.assertNotIn("decap_far",self.board["counts"])

    def test_bypass_nearest_disconnected(self):
        self.p["COMPONENT","C2"]=dict(x=0,y=-16,layerId=1,angle=0,attrs=dict(Designator="C2",Footprint="C2",Value="1uF"))
        for pin,net in [("1","VDD"),("2","GND")]:
            self.p["PAD_NET",json.dumps(["PAD_NET","C2",pin,""])]=dict(padNet=net)
        self.lib["C2"]=dict(self.lib["C1"])
        self.lib["C2"]["PAD","2"]=dict(self.lib["C1"]["PAD","2"],centerX=60)
        e=self.check()
        self.assertEqual(e["decaps"][0]["cap"],"C1")
        self.assertEqual((e["decaps"][0]["candidates"],e["decaps"][0]["compatible"]),(2,1))
        self.assertEqual(len(e["banks"]),2)

    def test_target_without_cap(self):
        self.check(pdn_targets={"VDDIO":dict(step_a=.1,ripple_mv=50,hold_ns=20)})
        self.assertTrue(any("VDDIO" in s and "双端电容" in s for s in self.board["notes"]))

    def test_split_supply(self):
        del self.p["LINE","c1"]
        self.assertEqual(self.check()["decaps"][0]["status"],"supply_split")

    def test_via_return(self):
        self.check(decap_return_mil=18)
        self.assertIn("decap_return",self.board["counts"])
        self.p["VIA","g"]=dict(via(80,150,net="GND"),viaDiameter=10,holeDiameter=4)
        self.check(decap_return_mil=18)
        self.assertIn("decap_return",self.board["counts"])
        self.p["LINE","g"]=segment((80,150),(120,150),net="GND",layer=2)
        self.check(decap_return_mil=18)
        self.assertNotIn("decap_return",self.board["counts"])

    def test_bga(self):
        e=self.check()
        self.assertEqual(e["packages"][0]["mode"],"grid")
        b={r["pin"]:r for r in e["balls"]}
        self.assertEqual(b["C1"]["state"],"unassigned")
        self.assertEqual(b["B1"]["state"],"no_peer")
        self.assertEqual(b["B1"]["route"],"stub")
        self.assertEqual(b["B2"]["role"],"power")
        self.assertEqual(b["C3"]["drill_ids"],["vip"])
        self.assertEqual(b["C3"]["route"],"via")
        self.assertEqual(self.board["counts"]["bga_drill"],1)

    def test_package_override(self):
        del self.lib["U1"]["PAD","C1"]
        self.assertFalse(self.check()["packages"])
        self.assertEqual(self.check(bga_refs=["U1"])["packages"][0]["total"],8)

    def test_compact(self):
        cfg=settings()
        self.check()
        report=dict(version="4.0",source={},file="s",boards=[self.board],settings=cfg)
        r=compact(report,limit=1,net="VDD")["boards"][0]["engineering"]
        self.assertEqual((r["balls_count"],len(r["balls"]),r["decaps_count"]),(2,1,2))
        self.assertFalse(compact(report,limit=0)["boards"][0]["engineering"]["balls"])
