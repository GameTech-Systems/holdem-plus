// Plus-card calculator: given your two hole cards and the flop, what can the
// third hole card (the plus card) do for you? Exact counts over the 47 cards
// you cannot see. Used by strategy.html; checked against the Python reference
// in sim/plus_card_calc.py by test_plus_card_calc.py.
//
// Cards are strings like "Ah", "Td", "9c". Categories: 0 high card, 1 pair,
// 2 two pair, 3 trips, 4 straight, 5 flush, 6 full house, 7 quads,
// 8 straight flush.
(function (root) {
  "use strict";
  const RANKS = "23456789TJQKA";
  const SUITS = "cdhs";
  const CATEGORY_NAMES = ["High card", "Pair", "Two pair", "Three of a kind", "Straight", "Flush",
    "Full house", "Four of a kind", "Straight flush"];

  function parse(card) {
    const r = RANKS.indexOf(card[0].toUpperCase()), s = SUITS.indexOf(card[1].toLowerCase());
    if (card.length !== 2 || r < 0 || s < 0) throw new Error("Not a card: " + card);
    return { r, s };
  }

  // Highest straight in a set of ranks (0..12), or -1. Ace also plays low.
  function straightHigh(rankSet) {
    for (let hi = 12; hi >= 3; hi--) {
      let ok = true;
      for (let k = 0; k < 5; k++) {
        const r = hi - k;
        if (!(r === -1 ? rankSet.has(12) : rankSet.has(r))) { ok = false; break; }
      }
      if (ok) return hi;
    }
    return -1;
  }

  // Category of the best 5-card hand from 5 or more cards.
  function category(cards) {
    const bySuit = [[], [], [], []], counts = new Array(13).fill(0);
    cards.forEach((c) => { bySuit[c.s].push(c.r); counts[c.r]++; });
    for (const ranks of bySuit) {
      if (ranks.length >= 5 && straightHigh(new Set(ranks)) >= 0) return 8;
    }
    const groups = counts.filter((n) => n > 0).sort((a, b) => b - a);
    if (groups[0] >= 4) return 7;
    if (groups[0] === 3 && groups[1] >= 2) return 6;
    if (bySuit.some((ranks) => ranks.length >= 5)) return 5;
    if (straightHigh(new Set(cards.map((c) => c.r))) >= 0) return 4;
    if (groups[0] === 3) return 3;
    if (groups[0] === 2 && groups[1] === 2) return 2;
    if (groups[0] === 2) return 1;
    return 0;
  }

  function maxSuit(cards) {
    const n = [0, 0, 0, 0];
    cards.forEach((c) => n[c.s]++);
    return Math.max(...n);
  }

  // Four distinct ranks inside some five-rank window (open-ended or gutshot).
  function hasStraightDraw(cards) {
    const set = new Set(cards.map((c) => c.r));
    for (let lo = -1; lo <= 8; lo++) {
      let n = 0;
      for (let k = 0; k < 5; k++) {
        const r = lo + k;
        if (r === -1 ? set.has(12) : set.has(r)) n++;
      }
      if (n >= 4) return true;
    }
    return false;
  }

  function plusCardOdds(holeStrs, flopStrs) {
    const known = holeStrs.concat(flopStrs);
    if (holeStrs.length !== 2 || flopStrs.length !== 3) throw new Error("Need 2 hole cards and 3 flop cards");
    if (new Set(known.map((c) => c.toUpperCase())).size !== 5) throw new Error("A card is used twice");
    const hole = holeStrs.map(parse), flop = flopStrs.map(parse), now = hole.concat(flop);
    const used = new Set(now.map((c) => c.r * 4 + c.s));
    const before = category(now);
    const madeStraightOrBetter = before >= 4;
    const hadFlushDraw = maxSuit(now) >= 4, hadStraightDraw = hasStraightDraw(now);
    const out = { unseen: 0, before, improves: 0, pairsHoleCard: 0, newFlushDraw: 0, newStraightDraw: 0,
      byCategory: new Array(9).fill(0) };
    for (let r = 0; r < 13; r++) for (let s = 0; s < 4; s++) {
      if (used.has(r * 4 + s)) continue;
      const c = { r, s }, after = now.concat([c]), cat = category(after);
      out.unseen++;
      out.byCategory[cat]++;
      if (cat > before) out.improves++;
      if (hole.some((h) => h.r === r)) out.pairsHoleCard++;
      if (cat < 5 && !hadFlushDraw && maxSuit(after) === 4) out.newFlushDraw++;
      if (cat < 4 && !madeStraightOrBetter && !hadStraightDraw && hasStraightDraw(after)) out.newStraightDraw++;
    }
    return out;
  }

  const api = { plusCardOdds, category, CATEGORY_NAMES, RANKS, SUITS };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.PlusCard = api;
})(typeof window !== "undefined" ? window : globalThis);
