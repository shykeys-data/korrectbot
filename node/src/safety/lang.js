"use strict";
// Lightweight chat-language detector tuned for African communities (no external models).
// Keyword scoring for English, Nigerian Pidgin, Yoruba, Hausa, Igbo, Swahili, French, Portuguese, Zulu,
// plus script detection for Arabic and Amharic. Short/ambiguous messages return null (not counted).

const LANG_NAMES = {
  en: "English", pcm: "Pidgin", yo: "Yoruba", ha: "Hausa", ig: "Igbo", sw: "Swahili",
  fr: "French", pt: "Portuguese", ar: "Arabic", am: "Amharic", zu: "Zulu",
};

const WORDS = {
  pcm: ["dey", "wetin", "abeg", "una", "oga", "sabi", "wahala", "dem", "comot", "pikin", "wey", "sef", "abi", "shey",
    "sha", "naim", "nawa", "chop", "oya", "jare", "gbam", "e don", "make we", "no be", "i go", "dey go", "na so",
    "how far", "wahala dey", "don", "kuku"],
  yo: ["bawo", "jowo", "ekaro", "ekaaro", "ese", "ẹ", "mo", "ni", "omo", "oti", "kini", "ejo", "daadaa", "ore", "owo",
    "lo", "wa", "sebi", "abi", "oluwa", "ekule", "ekasan"],
  ha: ["sannu", "nagode", "lafiya", "yaya", "wallahi", "kai", "ina", "zan", "kuma", "amma", "yanzu", "gaskiya", "kudi",
    "mutane", "dan", "nawa", "barka", "haka"],
  ig: ["kedu", "biko", "nna", "ndewo", "daalu", "nwanne", "ego", "ihe", "maka", "gini", "onye", "nne", "chineke", "imela", "obi"],
  sw: ["habari", "asante", "sana", "rafiki", "ndiyo", "hapana", "pesa", "nini", "karibu", "mambo", "poa", "sawa", "kwa",
    "na", "wewe", "mimi", "leo", "kesho"],
  fr: ["bonjour", "merci", "je", "vous", "est", "les", "oui", "non", "pour", "avec", "pas", "comment", "salut", "mais",
    "une", "des", "c'est", "très"],
  pt: ["obrigado", "obrigada", "você", "não", "sim", "olá", "bom", "dia", "como", "está", "muito", "para"],
  zu: ["sawubona", "ngiyabonga", "yebo", "unjani", "ngiyaphila", "kahle"],
  en: ["the", "is", "are", "and", "you", "what", "how", "when", "this", "that", "with", "have", "please", "thanks",
    "price", "market", "today", "why", "can", "will", "would", "about", "good", "morning"],
};
const AMBIGUOUS = new Set(["na", "wa", "lo", "ni", "ina", "dan", "abi", "kai", "obi", "nne", "don", "kwa", "dia", "bom"]);

function detect(text) {
  text = String(text || "").trim();
  if (text.length < 6) return null;
  if ((text.match(/[؀-ۿ]/g) || []).length >= 3) return "ar";
  if ((text.match(/[ሀ-፿]/g) || []).length >= 3) return "am";
  const low = text.toLowerCase();
  const toks = low.match(/[a-zà-ÿẹọṣ']+/gu) || [];
  if (toks.length < 2) return null;
  const set = new Set(toks);
  const joined = ` ${toks.join(" ")} `;
  const scores = {};
  for (const [lang, words] of Object.entries(WORDS)) {
    let s = 0;
    for (const w of words) {
      if (w.includes(" ")) { if (joined.includes(` ${w} `)) s += 2; }
      else if (set.has(w)) s += AMBIGUOUS.has(w) ? 0.4 : 1;
    }
    if (s) scores[lang] = s;
  }
  if (/[ẹọṣ]/.test(low)) scores.yo = (scores.yo || 0) + 2;
  const langs = Object.keys(scores);
  if (!langs.length) return null;
  let best = langs.reduce((a, b) => (scores[b] > scores[a] ? b : a));
  if (best === "en" && (scores.pcm || 0) >= 1) best = "pcm"; // any clear Pidgin marker wins over English
  return scores[best] >= 1 ? best : null;
}

module.exports = { detect, LANG_NAMES };
