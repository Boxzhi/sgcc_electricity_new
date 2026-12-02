import json
import sys
import time
from urllib.request import urlopen

expected = sys.argv[1]
bases = ("electricity_charge_balance","last_electricity_usage",
         "yearly_electricity_usage","yearly_electricity_charge",
         "month_electricity_usage","month_electricity_charge")
ids = [f"sensor.{base}_{suffix}" for base in bases for suffix in ("5282","3142")]
deadline = time.monotonic()+25
while time.monotonic()<deadline:
    try:
        with urlopen("http://127.0.0.1:18765/api/states",timeout=2) as response:
            rows = {row["entity_id"]:row["state"] for row in json.load(response)}
        runtime = rows.get("sensor.luxe_sgcc_runtime")
        if expected == "online":
            ok = runtime=="online" and all(rows.get(i) not in (None,"unknown","unavailable") for i in ids)
        else:
            ok = runtime=="offline" and all(rows.get(i)=="unavailable" for i in ids)
        if ok:
            assert rows.get("sensor.other_5282")=="99"
            assert "sensor.month_peak_usage_5282" not in rows
            print(f"12/12 states {expected}; unrelated/optional states unchanged: PASS")
            sys.exit(0)
    except OSError:
        pass
    time.sleep(0.5)
raise SystemExit(f"Expected {expected} not observed")
