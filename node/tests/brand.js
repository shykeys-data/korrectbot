"use strict";
// Test-only brand overlay: the shipped config.js is a blank template, so tests plug in a fictional
// "Acme" community with known official links, admins and referral codes.
function applyTestBrand(base) {
  const cfg = structuredClone(base);
  cfg.group = { ...(cfg.group || {}), name: "Acme Community" };
  cfg.protected_admins = [{ username: "kingsley_dev", name: "Kingsley" }, { username: "Sam_ACME", name: "Sam" }];
  cfg.links_policy = {
    ...(cfg.links_policy || {}),
    allowlist: ["acme.com", "support.acme.io", "t.me/AcmeNews", "t.me/acmeofficial"],
    allowed_referral_codes: ["official"],
    lookalike_keywords: ["acme"],
  };
  cfg.impersonation = { ...(cfg.impersonation || {}), keywords: ["acme", ...((cfg.impersonation || {}).keywords || [])] };
  return cfg;
}
module.exports = { applyTestBrand };
