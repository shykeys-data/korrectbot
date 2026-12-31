"use strict";
// FR-3 impersonation detection (pure logic; photo download happens in the join handler).
//  • name/username closely resembles a protected admin (look-alike characters folded first)
//  • name/username contains a staff keyword (your brand/admin/support/official ...) at the start or end of a word,
//    so "badminton" is NOT flagged
//  • profile photo is (nearly) identical to an admin's photo (perceptual hash, see photohash.js)
const { fold, skeleton } = require("./text");

function tokens(text) {
  const t = String(text || "").replace(/(?<=[a-z0-9])(?=[A-Z])/g, " ");
  return fold(t).split(/[^a-z0-9]+/).filter(Boolean);
}

function keywordHits(text, keywords) {
  const hits = [];
  const toks = tokens(text);
  const joined = toks.join("");
  for (const kw of keywords || []) {
    const k = skeleton(kw);
    if (!k) continue;
    if (toks.some((t) => t === k || t.startsWith(k) || t.endsWith(k))) hits.push(kw);
    else if (k.length >= 8 && joined.includes(k)) hits.push(kw); // "customer care" written as one word
  }
  return hits;
}

// Ratcliff/Obershelp similarity (same as Python's difflib.SequenceMatcher.ratio)
function matchingChars(a, b) {
  if (!a.length || !b.length) return 0;
  let best = 0, ai = 0, bi = 0;
  const prev = new Array(b.length + 1).fill(0);
  for (let i = 1; i <= a.length; i++) {
    let diag = 0;
    for (let j = 1; j <= b.length; j++) {
      const tmp = prev[j];
      prev[j] = a[i - 1] === b[j - 1] ? diag + 1 : 0;
      if (prev[j] > best) { best = prev[j]; ai = i - best; bi = j - best; }
      diag = tmp;
    }
  }
  if (!best) return 0;
  return best + matchingChars(a.slice(0, ai), b.slice(0, bi)) + matchingChars(a.slice(ai + best), b.slice(bi + best));
}
const similarity = (a, b) => (!a || !b ? 0 : (2 * matchingChars(a, b)) / (a.length + b.length));

/**
 * @param protectedList [{userId|null, names:[skeleton...]}]
 * @returns {{reasons: string[], similarTo: string|null}}
 */
function checkIdentity(userId, first, last, username, protectedList, keywords, threshold = 0.85) {
  if (protectedList.some((p) => p.userId === userId)) return { reasons: [], similarTo: null }; // the real admin
  const reasons = [];
  let similarTo = null;
  const full = `${first || ""} ${last || ""}`.trim();
  const candidates = [skeleton(full), skeleton(username || ""), skeleton(first || "")].filter((c) => c.length >= 3);

  outer: for (const p of protectedList) {
    for (const pname of p.names) {
      if (pname.length < 5) continue; // very short names ("Moh") are too common to match on alone
      for (const c of candidates) {
        const close = similarity(c, pname) >= threshold;
        const contains = pname.length >= 6 && c.includes(pname); // "jane_doe_support" contains "janedoe"
        if (close || contains) {
          similarTo = pname;
          reasons.push(`name looks like admin '${pname}'`);
          break outer;
        }
      }
    }
  }
  const kw = [...new Set([...keywordHits(full, keywords), ...keywordHits(username || "", keywords)])].sort();
  if (kw.length) reasons.push("name contains " + kw.map((k) => `'${k}'`).join(", "));
  return { reasons, similarTo };
}

module.exports = { checkIdentity, keywordHits, similarity, tokens };
