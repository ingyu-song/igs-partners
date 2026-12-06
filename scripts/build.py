"""Build local (dashboard/index.html) and public GitHub Pages (index.html) dashboards.

- dashboard/index.html: full local build (includes data/network.json when present; gitignored).
- index.html: clean public build for GitHub Pages (strips private network.json, points assets to dashboard/assets/).
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def js(obj):
    # JSON inside <script>: escape every < so nothing can close the tag
    return json.dumps(obj, ensure_ascii=False).replace("<", "\\u003c")


tpl = (ROOT / "dashboard" / "template.html").read_text()
flow = json.loads((ROOT / "data" / "dealflow.json").read_text())
roster = json.loads((ROOT / "agents" / "roster.json").read_text())
debates = json.loads((ROOT / "agents" / "ic-debates.json").read_text())

net_path = ROOT / "data" / "network.json"
net_local = json.loads(net_path.read_text()) if net_path.exists() else {"items": []}

base = (
    tpl.replace("/*DEALFLOW*/", js(flow))
    .replace("/*ROSTER*/", js(roster))
    .replace("/*ICDEBATES*/", js(debates))
)

# 1. Local full build (dashboard/index.html)
local_out = base.replace("/*NETWORK*/", js(net_local))
(ROOT / "dashboard" / "index.html").write_text(local_out)

# 2. Clean public build at repo root (index.html) for GitHub Pages
public_out = (
    base.replace("/*NETWORK*/", js({"items": []}))
    .replace("url('assets/", "url('dashboard/assets/")
)
(ROOT / "index.html").write_text(public_out)

print(
    f"built dashboard/index.html ({len(local_out)} bytes, local) & index.html ({len(public_out)} bytes, public), "
    f"{flow.get('count')} flow items, {len(roster.get('members', []))} team agents"
)
