import json, lib
log = {}
for sym in ("IWM", "SPY"):
    for slip in (0.5, 1.0):
        lib.build_all(sym, slip, log)
p = lib.OUT / "build.json"
old = json.loads(p.read_text()) if p.exists() else {}
old.update(log); p.write_text(json.dumps(old, indent=1))
print(json.dumps(old, indent=1))
