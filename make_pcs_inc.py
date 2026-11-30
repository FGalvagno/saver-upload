# Genera pcs.inc (lista de PC del config.json) para el instalador.
import json
with open("config.json", "r", encoding="utf-8-sig") as f:
    d = json.load(f)
pcs = []
for i in d.get("instruments", []):
    p = i.get("pc")
    if p and p not in pcs:
        pcs.append(p)
if not pcs:
    pcs = ["pc1"]
with open("pcs.inc", "w", encoding="utf-8") as f:
    f.write('#define PCS "%s"\n' % ",".join(pcs))
print("PC en el instalador:", ", ".join(pcs))
