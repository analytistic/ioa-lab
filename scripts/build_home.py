"""Rebuild the public demo map and README banner from the default topology.

Run python3.12 scripts/build_home.py. Only public labels, node kinds and
initial links are exported. No database, model or network service is read.
"""
import json
import math
import sys
from html import escape
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from network.scenario import dashboard_scenario  # noqa: E402

DOCS = ROOT / "docs"
RIM = ("gao shen fang wu qiu jiang pan mo ye he su xu ren lin bai ding hong "
       "zhou lu song fan han yan tang").split()
CORE = {
    "rail_schedule": (512, 229), "flight_schedule": (539, 358),
    "attraction_tickets": (433, 158), "rooms": (322, 155),
    "directory_hotel": (237, 212), "campaign_rules": (206, 323),
    "food_orders": (245, 417), "payment_stats": (348, 460),
    "project_ledger": (451, 445), "risk_register": (442, 348),
    "travel_researcher": (396, 231), "route_planner": (295, 272),
    "restaurant_researcher": (328, 384), "stats_reviewer": (405, 400),
    "project_reviewer": (485, 298), "business_analyst": (263, 349),
}
COLORS = dict(user="#ffb76a", personal="#68a8ff", organization="#5fe5bf",
              individual="#c0a2ff", community="#f6f7ed")


def map_data():
    cfg = dashboard_scenario()
    agents = cfg["agents"]
    nodes = {}
    links = []
    for i, name in enumerate(RIM):
        a = (i / 12 - 0.5) * math.pi
        for who, rx, ry in ((name, 335, 270), ("pa_" + name, 276, 214)):
            x = 380 + round(rx * math.cos(a))
            y = 314 + round(ry * math.sin(a))
            node = agents[who]
            nodes[who] = [node["label"], node["kind"], x, y]
        links.append([name, "pa_" + name])
    for name, (x, y) in CORE.items():
        node = agents[name]
        nodes[name] = [node["label"], node["service_mode"], x, y]
    assert nodes.keys() == agents.keys() and len(nodes) == 64
    nodes["community"] = ["社区", "community", 380, 314]
    for sender, contacts in cfg["personal_contacts"].items():
        for target in contacts:
            assert sender in nodes and target in nodes
            if [target, sender] not in links:
                links.append([sender, target])
    return {"nodes": nodes, "links": links, "colors": COLORS}


def banner(data):
    nodes = data["nodes"]
    items = ['''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1200 456" width="1200" height="456" role="img" aria-labelledby="title">
<title id="title">IoA Lab · Internet of Agents · 打开交互网络</title>
<defs>
  <radialGradient id="sea"><stop stop-color="#103635"/><stop offset="1" stop-color="#0a1018"/></radialGradient>
  <pattern id="dots" width="21" height="21" patternUnits="userSpaceOnUse"><circle cx="1" cy="1" r=".95" fill="#a2bfda" opacity=".16"/></pattern>
  <style>@media(prefers-reduced-motion:reduce){.motion{display:none}}</style>
</defs>
<rect width="1200" height="456" rx="20" fill="#0a1018"/>
<ellipse cx="840" cy="228" rx="498" ry="331" fill="url(#sea)"/>
<rect width="1200" height="456" rx="20" fill="url(#dots)"/>
<g font-family="-apple-system,BlinkMacSystemFont,Arial,sans-serif" fill="#f5f8fa">
  <g transform="translate(62 65)" fill="#6ee8c7"><path d="M4 15 15 2 28 18 4 15" fill="none" stroke="#6ee8c7" stroke-width="2.5"/><circle cx="4" cy="15" r="4.5"/><circle cx="15" cy="2" r="4.5"/><circle cx="28" cy="18" r="4.5"/></g>
  <text x="110" y="81" fill="#83e8d0" font-size="17" font-weight="600" letter-spacing="3.5">INTERNET OF AGENTS</text>
  <text x="58" y="203" font-size="105" letter-spacing="-3" word-spacing="10" font-weight="700">IoA Lab</text>
  <text x="64" y="262" font-size="25" fill="#c4d3dd">在本机搭建智能体互联网</text>
  <rect x="64" y="320" width="258" height="62" rx="31" fill="#75edce"/>
  <path d="M94 343 107 351 94 359Z" fill="#0a2525"/>
  <text x="126" y="358" font-size="21" fill="#0a2525" font-weight="600">打开交互演示</text>
  <path d="M276 358 290 344M277 344H290V357" stroke="#0a2525" stroke-width="2.5" fill="none"/>
</g>
<g transform="translate(545 -15) scale(.77)" fill="none">''']
    for rx, ry in [(335, 270), (276, 214)]:
        items.append(f'<ellipse cx="380" cy="314" rx="{rx}" ry="{ry}" stroke="#7496b3" stroke-opacity=".29" stroke-dasharray="3 7"/>')
    for a, b in data['links']:
        _, kind, x, y = nodes[a]
        _, _, u, v = nodes[b]
        opacity = ".55" if kind == "user" else ".22"
        items.append(f'<path d="M{x} {y}L{u} {v}" stroke="#78a3c5" stroke-opacity="{opacity}" stroke-width="1.45"/>')
    journey = ["han", "pa_han", "route_planner", "flight_schedule", "route_planner",
               "rail_schedule", "route_planner", "pa_han", "han"]
    for start, end in zip(journey[:3]+["route_planner"], journey[1:4]+["rail_schedule"]):
        x, y = nodes[start][-2:]
        u, v = nodes[end][-2:]
        items.append(f'<path d="M{x} {y}L{u} {v}" stroke="#7cf6db" stroke-width="2.6"/>')
    for key, (label, kind, x, y) in nodes.items():
        color = data["colors"][kind]
        scale = 1.26 if key in journey else 1
        items.append(f'<g transform="translate({x} {y}) scale({scale})" fill="{color}" stroke="#0b1b26" stroke-width="2">')
        if key in journey:
            items.append(f'<circle r="19" fill="{color}" opacity=".18"/><circle r="17" fill="none" stroke="{color}" opacity=".6" stroke-width="1"/>')
        if kind == "organization":
            items.append('<rect x="-10" y="-10" width="20" height="20" rx="5"/>')
        elif kind == "individual":
            items.append('<rect x="-9" y="-9" width="18" height="18" rx="4" transform="rotate(45)"/>')
        elif kind == "community":
            items.append('<path d="M0 -17 Q3 -3 17 0Q3 3 0 17Q-3 3 -17 0Q-3 -3 0 -17Z"/>')
        else:
            items.append('<circle r="7"/>' if kind == "user" else '<circle r="9"/>')
        items.append('</g>')
    for key, offset in [('han', -31), ('pa_han', 36), ('route_planner', 48), ('rail_schedule', -34), ('flight_schedule', 47)]:
        name, _, x, y = nodes[key]
        items.append(f'<text x="{x}" y="{y+offset}" fill="#ebf7ff" stroke="#0a1721" stroke-width="8" stroke-linejoin="round" paint-order="stroke" text-anchor="middle" font-family="sans-serif" font-size="19">{escape(name)}</text>')
    path = 'M' + ' L'.join(f'{nodes[k][2]} {nodes[k][3]}' for k in journey)
    items.append(f'''<g class="motion"><circle r="11" fill="#83ffe0" opacity=".45"/><circle r="5.5" fill="white"/>
<animateMotion path="{path}" dur="8s" repeatCount="indefinite"/></g></g></svg>''')
    return "\n".join(items) + "\n"


if __name__ == "__main__":
    data = map_data()
    (DOCS / 'topology.js').write_text(
        '// Generated by scripts/build_home.py from public node labels and links.\n'
        'const topology = ' + json.dumps(data, ensure_ascii=False, indent=2) + ';\n', encoding='utf-8')
    (DOCS / 'cover.svg').write_text(banner(data), encoding='utf-8')
