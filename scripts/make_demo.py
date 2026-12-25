"""Rebuild the public, synthetic parser fixture without reading any board."""
from pathlib import Path
import json
from zipfile import ZipFile, ZipInfo
from test_v40 import power_fixture


def document(kind, key, data):
    def row(t, i, d):
        return json.dumps(dict(type=t,id=i))+"||"+json.dumps(d)+"|\n"
    return row("DOCHEAD","",dict(docType=kind,uuid=key))+"".join(
        row(t,i,d) for (t,i),d in data.items())


def generate(path):
    pcb,lib=power_fixture()
    with ZipFile(path,"w") as z:
        z.writestr(ZipInfo("demo.epru"),document("PCB","pcb",pcb))
        for ref,fp in lib.items():
            z.writestr(ZipInfo(ref+".epru"),document("FOOTPRINT",ref,fp))


if __name__=="__main__":
    out=Path(__file__).resolve().parent.parent/"checks"/"pdn.epro2"
    generate(out)
    print(out)
