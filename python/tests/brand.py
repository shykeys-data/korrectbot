"""Test-only brand overlay: the shipped config.yaml is a blank template, so tests plug in a fictional
"Acme" community with known official links, admins and referral codes."""
from __future__ import annotations

import copy
from typing import Any


def apply_test_brand(cfg: dict[str, Any]) -> dict[str, Any]:
    cfg = copy.deepcopy(cfg)
    cfg.setdefault("group", {})["name"] = "Acme Community"
    cfg["protected_admins"] = [{"username": "kingsley_dev", "name": "Kingsley"}, {"username": "Sam_ACME", "name": "Sam"}]
    pol = cfg.setdefault("links_policy", {})
    pol["allowlist"] = ["acme.com", "support.acme.io", "t.me/AcmeNews", "t.me/acmeofficial"]
    pol["allowed_referral_codes"] = ["official"]
    pol["lookalike_keywords"] = ["acme"]
    imp = cfg.setdefault("impersonation", {})
    imp["keywords"] = ["acme", *imp.get("keywords", [])]
    return cfg
