import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createHash } from 'node:crypto';
import vm from 'node:vm';

// Exercise the real page helpers without React, a browser, or network calls.
const path = new URL('../src/pages/DogsPage.jsx', import.meta.url);
const source = readFileSync(path, 'utf8')
  .split('export default function DogsPage()')[0]
  .replace(/^import .*;\r?\n/gm, '');
const context = vm.createContext({});
vm.runInContext(source, context);

function card({ away = 150, home = -170, pick = 'away', spread = '', xs = '', market = 'Home Team -3.5' } = {}) {
  return `<article data-game-id="NBA_1" data-away="Away Team" data-home="Home Team">
<div class="ml-line face-books-ml"><span class="ml-src books">Market Odds</span><span class="ml-num ${away > 0 ? 'dog' : 'fav'}">${away}</span></div>
<div class="ml-line face-books-ml"><span class="ml-src books">Market Odds</span><span class="ml-num ${home > 0 ? 'dog' : 'fav'}">${home}</span></div>
<div class="pc-box"><div class="pc-name">XSharp</div><div class="pc-side ${pick}">Pick</div></div></div>
<table><tbody><tr><td class="market-k">Spread</td><td class="val-books">${market}</td><td class="val-pl">${spread || 'N/A'}</td><td class="val-xs">${xs || 'N/A'}</td></tr></tbody></table>
</article>`;
}

test('Dogs page is the exact owner-supplied working version', () => {
  assert.equal(createHash('sha256').update(readFileSync(path)).digest('hex'),
    'b5e2b4ed111758daf21e373672475bc183118dd873436e86ab57308395bf6dea');
});

test('current model pick on plus-money side qualifies and is highlighted', () => {
  const marked = context.markFaceDogPicks(card(), null);
  assert.equal(marked.keep, true);
  assert.equal(marked.dogSide, 'away');
  assert.match(marked.html, /is-dog-pick/);
});

test('working version preserves its model-favorite spread selection', () => {
  const marked = context.markFaceDogPicks(card({
    pick: 'home', spread: 'Home Team -2', xs: 'Home Team -2',
  }), null);
  assert.equal(marked.keep, false);
});

test('working version excludes both-minus moneyline games', () => {
  const marked = context.markFaceDogPicks(card({ pick: 'home', spread: 'Home Team -2' }),
    { away_ml: -105, home_ml: -115, spread: -3.5 });
  assert.equal(marked.keep, false);
});

test('working version does not invent an underdog from a model pickem', () => {
  assert.equal(context.markFaceDogPicks(card({ pick: 'home', spread: 'PK' }), null).keep, false);
  assert.equal(context.markFaceDogPicks(card({ pick: 'home', spread: 'PK', market: 'PK' }),
    { away_ml: -110, home_ml: -110, spread: 0 }).keep, false);
});

test('a model projecting favorite to cover does not become an ATS dog', () => {
  assert.equal(context.markFaceDogPicks(card({ pick: 'home', spread: 'Home Team -8' }), null).keep, false);
});

test('working version honors a saved qualifying ID independently of face marking', () => {
  const item = { html: card({ pick: 'home' }) };
  const marked = context.markFaceDogPicks(item.html, null);
  assert.equal(marked.keep, false);
  assert.equal(context.qualifies(item, new Set(['NBA_1']),
    new Map([['NBA_1', [{ market: 'moneyline' }]]]), marked), true);
});

test('working version rejects both-minus live prices without explicit dog metadata', () => {
  const marked = context.markFaceDogPicks(card(), { away_ml: -105, home_ml: -115 });
  assert.equal(marked.keep, false);
  assert.equal(marked.dogSide, null);
});

test('working version retains its supplied dog-side metadata', () => {
  const marked = context.markFaceDogPicks(card(), {
    away_ml: -170, home_ml: 150, dog_side: 'away',
  });
  assert.equal(marked.dogSide, 'away');
  assert.equal(marked.keep, true);
});

test('a model projection naming the market dog still qualifies for spreads', () => {
  const marked = context.markFaceDogPicks(card({ pick: 'home', spread: 'Away Team -2.5' }), null);
  assert.equal(marked.keep, true);
  assert.match(marked.html, /val-pl is-dog-spread/);
});

test('unknown market odds never use PredictionLab moneylines as proof of a dog', () => {
  const html = card().replace(/<span class="ml-num [^"]*">[^<]+/g,
    '<span class="ml-num ">N/A').replace('Home Team -3.5', 'N/A')
    + '<div class="face-pl-ml"><span class="ml-num dog">+500</span></div>';
  assert.equal(context.markFaceDogPicks(html, null).keep, false);
});

test('working version accepts a true dog from its qualifying ID list', () => {
  const item = { html: card() };
  const marked = context.markFaceDogPicks(item.html, null);
  assert.equal(context.qualifies(item, new Set(), new Map(), marked), false);
  assert.equal(context.qualifies(item, new Set(['NBA_1']), new Map(), marked), true);
  assert.equal(context.qualifies(item, new Set(['NBA_1']),
    new Map([['NBA_1', [{ market: 'moneyline' }]]]), marked), true);
});
