#!/usr/bin/env python3
"""Fixture tests for all five Client Whitelist subscription renderers."""
from __future__ import annotations

import copy
import json
from pathlib import Path
import sys

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))

from routing.whitelist.dlc import ExpandedClientList  # noqa: E402
from routing.whitelist.renderers import (  # noqa: E402
    RendererError,
    render_clash_template,
    render_mihomo_template,
    render_singbox_template,
    render_stash_template,
    render_xray_template,
)


def raises(error_type, function, *args, **kwargs):
    try:
        function(*args, **kwargs)
    except error_type:
        return
    raise AssertionError(f"expected {error_type.__name__} from {function.__name__}")


DATA = ExpandedClientList(
    suffix_domains=("example.com", "youtube.com"),
    exact_domains=("login.example.net",),
    networks=("149.154.160.0/20", "2001:db8:1234::/48"),
)

# Xray: preserve every pre-existing outbound and unowned rule, replace only
# rules whose explicit ruleTag belongs to this renderer.
xray_template = {
    "log": {"loglevel": "warning"},
    "routing": {
        "domainStrategy": "AsIs",
        "rules": [
            {
                "type": "field",
                "domain": ["geosite:category-ru"],
                "outboundTag": "block",
                "ruleTag": "operator-ru-guard",
            },
            {
                "type": "field",
                "domain": ["domain:old.example"],
                "outboundTag": "direct",
                "ruleTag": "server-deployment:client-whitelist:v1:domains",
            },
        ],
    },
    "outbounds": [
        {"tag": "proxy", "protocol": "vless", "settings": {"vnext": []}},
        {"tag": "operator-custom", "protocol": "freedom", "settings": {}},
    ],
}
xray_one = render_xray_template(xray_template, DATA)
assert xray_one["routing"]["domainStrategy"] == "IPOnDemand"
assert xray_one["routing"]["domainMatcher"] == "hybrid"
assert xray_one["outbounds"][0] == xray_template["outbounds"][0]
assert xray_one["outbounds"][1] == xray_template["outbounds"][1]
assert {item["tag"] for item in xray_one["outbounds"]} == {
    "proxy", "operator-custom", "direct", "block"
}
xray_rules = xray_one["routing"]["rules"]
assert xray_rules[0]["outboundTag"] == "proxy"
assert "domain:example.com" in xray_rules[0]["domain"]
assert "full:login.example.net" in xray_rules[0]["domain"]
assert xray_rules[1]["ip"] == list(DATA.networks)
assert xray_rules[2]["ruleTag"] == "operator-ru-guard"
assert xray_rules[-1]["outboundTag"] == "direct"
xray_two = render_xray_template(xray_one, DATA)
assert xray_two == xray_one
# A non-standard single proxy outbound is selected without rewriting its tag.
custom_xray = copy.deepcopy(xray_template)
custom_xray["outbounds"][0]["tag"] = "node-egress"
custom_xray_one = render_xray_template(custom_xray, DATA)
custom_rules = [rule for rule in custom_xray_one["routing"]["rules"] if rule.get("ruleTag", "").startswith("server-deployment:client-whitelist:")]
assert custom_rules and all(rule["outboundTag"] == "node-egress" for rule in custom_rules)

# Ambiguous proxy candidates fail closed and report available tags.
ambiguous_xray = copy.deepcopy(custom_xray)
ambiguous_xray["outbounds"].append({"tag": "backup-egress", "protocol": "trojan", "settings": {}})
try:
    render_xray_template(ambiguous_xray, DATA)
except RendererError as exc:
    assert "node-egress (vless)" in str(exc)
    assert "backup-egress (trojan)" in str(exc)
else:
    raise AssertionError("ambiguous proxy outbounds must not be guessed")

# An explicit operator-selected proxy tag is used exactly; invalid overrides fail closed.
explicit_xray = render_xray_template(custom_xray, DATA, proxy_tag="node-egress", auto_detect_proxy=False)
explicit_rules = [rule for rule in explicit_xray["routing"]["rules"] if rule.get("ruleTag", "").startswith("server-deployment:client-whitelist:")]
assert explicit_rules and all(rule["outboundTag"] == "node-egress" for rule in explicit_rules)
raises(RendererError, render_xray_template, custom_xray, DATA, proxy_tag="missing-egress", auto_detect_proxy=False)

# Remnawave can inject the virtual Host as the proxy outbound at subscription time.
# The stored template has only static direct/block outbounds; the dynamic proxy is not
# supposed to be inserted into the saved outbounds array by this renderer.
dynamic_xray = {
    "routing": {"rules": []},
    "outbounds": [
        {"tag": "direct", "protocol": "freedom"},
        {"tag": "block", "protocol": "blackhole"},
    ],
    "remnawave": {"addVirtualHostAsOutbound": True},
}
dynamic_xray_rendered = render_xray_template(dynamic_xray, DATA)
dynamic_rules = [rule for rule in dynamic_xray_rendered["routing"]["rules"] if rule.get("ruleTag", "").startswith("server-deployment:client-whitelist:")]
assert dynamic_rules and all(rule["outboundTag"] == "proxy" for rule in dynamic_rules)
assert [item["tag"] for item in dynamic_xray_rendered["outbounds"]] == ["direct", "block"]
assert dynamic_xray_rendered["remnawave"]["addVirtualHostAsOutbound"] is True

# An injectHosts group with tagPrefix=proxy also creates the first outbound as proxy.
injected_xray = copy.deepcopy(dynamic_xray)
injected_xray["remnawave"] = {
    "injectHosts": [
        {"selector": {"type": "tagRegex", "pattern": "^edge-"}, "tagPrefix": "proxy"}
    ]
}
injected_xray_rendered = render_xray_template(injected_xray, DATA)
injected_rules = [rule for rule in injected_xray_rendered["routing"]["rules"] if rule.get("ruleTag", "").startswith("server-deployment:client-whitelist:")]
assert injected_rules and all(rule["outboundTag"] == "proxy" for rule in injected_rules)

# Without a static proxy, an explicit Remnawave injection directive is required.
no_dynamic_proxy = copy.deepcopy(dynamic_xray)
no_dynamic_proxy.pop("remnawave")
raises(RendererError, render_xray_template, no_dynamic_proxy, DATA)

# A known Full Tunnel catch-all is explicitly converted to DIRECT for Whitelist-only.
xray_full_tunnel = copy.deepcopy(xray_template)
xray_full_tunnel["routing"]["rules"].append({
    "type": "field", "network": "tcp,udp", "outboundTag": "proxy"
})
xray_whitelist = render_xray_template(xray_full_tunnel, DATA)
assert xray_whitelist["routing"]["rules"][-1]["outboundTag"] == "direct"
# An unknown catch-all is still rejected.
xray_bad = copy.deepcopy(xray_template)
xray_bad["routing"]["rules"].append({
    "type": "field", "network": "tcp,udp", "outboundTag": "unmapped-egress"
})
raises(RendererError, render_xray_template, xray_bad, DATA)
xray_bad_order = copy.deepcopy(xray_template)
xray_bad_order["routing"]["rules"] = [
    {"type": "field", "network": "tcp,udp", "outboundTag": "direct"},
    {"type": "field", "domain": ["domain:later.example"], "outboundTag": "proxy"},
]
raises(RendererError, render_xray_template, xray_bad_order, DATA)

# sing-box: current action/outbound schema, two separate OR groups and exact
# ownership-state removal without deleting unrelated rules/rule-sets.
sing_template = {
    "outbounds": [
        {"type": "vless", "tag": "→ Remnawave"},
        {"type": "direct", "tag": "direct"},
        {"type": "block", "tag": "reject"},
    ],
    "route": {
        "final": "direct",
        "auto_detect_interface": False,
        "rules": [
            {"domain_suffix": ["operator.example"], "action": "route", "outbound": "direct"},
            {"domain": ["legacy.example"], "action": "route", "outbound": "direct",
             "rw-whitelist": True},
        ],
        "rule_set": [
            {"type": "local", "tag": "operator-rules", "format": "source"},
            {"type": "local", "tag": "rw-whitelist-legacy", "format": "source"},
            {"type": "local", "tag": "wl-google", "format": "source"},
            {"type": "local", "tag": "geosite-ru", "format": "binary"},
            {"type": "local", "tag": "geoip-ru", "format": "binary"},
        ],
    },
}
sing_one = render_singbox_template(sing_template, DATA)
assert len(sing_one.managed_rules) == 2
assert sing_one.template["route"]["auto_detect_interface"] is False
assert sing_one.template["route"]["default_domain_resolver"] == "local"
assert sing_one.template["route"]["final"] == "direct"
assert sing_one.template["route"]["rules"][0]["domain_suffix"] == [
    "example.com", "youtube.com"
]
assert sing_one.template["route"]["rules"][0]["domain"] == ["login.example.net"]
assert sing_one.template["route"]["rules"][0]["outbound"] == "→ Remnawave"
assert sing_one.template["route"]["rules"][1]["ip_cidr"] == list(DATA.networks)
assert sing_one.template["route"]["rules"][-1] == sing_template["route"]["rules"][0]
assert sing_one.template["route"]["rule_set"] == [
    {"type": "local", "tag": "operator-rules", "format": "source"}
]
sing_two = render_singbox_template(
    sing_one.template, DATA, previous_managed_rules=sing_one.managed_rules
)
assert sing_two.template == sing_one.template
# An additional, identical user rule is retained after only the one recorded
# managed occurrence is removed and rebuilt.
with_duplicate = copy.deepcopy(sing_one.template)
with_duplicate["route"]["rules"].insert(0, copy.deepcopy(sing_one.managed_rules[0]))
sing_three = render_singbox_template(
    with_duplicate, DATA, previous_managed_rules=sing_one.managed_rules
)
assert sing_three.template["route"]["rules"].count(sing_one.managed_rules[0]) == 2
sing_full_tunnel = copy.deepcopy(sing_template)
sing_full_tunnel["route"]["final"] = "→ Remnawave"
sing_whitelist = render_singbox_template(sing_full_tunnel, DATA)
assert sing_whitelist.template["route"]["final"] == "direct"
sing_bad = copy.deepcopy(sing_template)
sing_bad["route"]["final"] = "missing-outbound"
raises(RendererError, render_singbox_template, sing_bad, DATA)

# Each YAML-family format gets an independent invocation/validation while the
# actual line renderer keeps all user rules and comments outside owned blocks.
yaml_templates = {
    "mihomo": """# mihomo fixture
mode: global
proxy-groups:
  - name: "→ Remnawave"
    type: select
    proxies: [node-a]
rules:
  - RULE-SET,operator,DIRECT
  # rw-ru-direct-start
  - DOMAIN,old-owned.example,DIRECT
  # rw-ru-direct-end
  - MATCH,DIRECT
""",
    "stash": """# stash fixture
mode: global
proxy-groups:
  - name: "→ Remnawave"
    type: select
    proxies: [node-a]
rules:
  - DOMAIN,operator.example,DIRECT
  - MATCH,DIRECT
""",
    "clash": """# clash fixture
mode: global
proxy-groups:
  - name: "→ Remnawave"
    type: select
    proxies: [node-a]
rules:
  - RULE-SET,operator,DIRECT
  - MATCH,DIRECT
""",
}
renderers = {
    "mihomo": render_mihomo_template,
    "stash": render_stash_template,
    "clash": render_clash_template,
}
user_rule_markers = {
    "mihomo": "RULE-SET,operator,DIRECT",
    "stash": "DOMAIN,operator.example,DIRECT",
    "clash": "RULE-SET,operator,DIRECT",
}
for kind, renderer in renderers.items():
    first = renderer(yaml_templates[kind], DATA)
    second = renderer(first, DATA)
    assert second == first, kind
    assert "mode: rule" in first, kind
    assert "rw-whitelist-start" in first, kind
    assert "DOMAIN-SUFFIX,example.com,→ Remnawave" in first, kind
    assert "DOMAIN,login.example.net,→ Remnawave" in first, kind
    assert "IP-CIDR,149.154.160.0/20,→ Remnawave,no-resolve" in first, kind
    assert "IP-CIDR6,2001:db8:1234::/48,→ Remnawave,no-resolve" in first, kind
    assert first.index(user_rule_markers[kind]) < first.index("DOMAIN-SUFFIX,example.com")
    assert first.index("DOMAIN-SUFFIX,example.com") < first.rindex("MATCH,DIRECT")
    assert "DOMAIN,old-owned.example,DIRECT" not in first
    assert f"# {kind} fixture" in first
# With no existing catch-all, the managed block supplies default DIRECT.
yaml_no_match = yaml_templates["mihomo"].replace("  - MATCH,DIRECT\n", "")
yaml_generated_match = render_mihomo_template(yaml_no_match, DATA)
assert yaml_generated_match.count("MATCH,DIRECT") == 1
assert yaml.safe_load(yaml_generated_match)["rules"][-1] == "MATCH,DIRECT"
assert "# rw-whitelist-end" in yaml_generated_match
# The known Remnawave Full Tunnel catch-all is explicitly migrated to DIRECT.
yaml_full_tunnel = yaml_templates["clash"].replace("MATCH,DIRECT", "MATCH,→ Remnawave")
yaml_whitelist = render_clash_template(yaml_full_tunnel, DATA)
assert yaml_whitelist.count("MATCH,DIRECT") == 1
assert "MATCH,→ Remnawave" not in yaml_whitelist
# Unknown catch-all groups remain a hard conflict.
yaml_unknown = yaml_templates["clash"].replace("MATCH,DIRECT", "MATCH,UnknownGroup")
raises(RendererError, render_clash_template, yaml_unknown, DATA)
yaml_bad_order = yaml_templates["clash"].replace(
    "  - MATCH,DIRECT\n", "  - MATCH,DIRECT\n  - DOMAIN,unreachable.example,DIRECT\n"
)
raises(RendererError, render_clash_template, yaml_bad_order, DATA)

print("Client Whitelist Xray, sing-box, Mihomo, Stash and Clash renderer tests passed.")
