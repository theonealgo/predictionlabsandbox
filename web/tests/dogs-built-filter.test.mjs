import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';
import { parseAst } from '../node_modules/rollup/dist/es/parseAst.js';

const root = new URL('../../', import.meta.url);
const index = readFileSync(new URL('static/web/index.html', root), 'utf8');
const asset = /<script[^>]*type="module"[^>]*src="\/([^"]+)"/.exec(index)?.[1];
assert.ok(asset, 'The served frontend index must reference its built JavaScript');
const source = readFileSync(new URL(asset, root), 'utf8');
const tree = parseAst(source);
const functions = new Map(tree.body.filter((n) => n.type === 'FunctionDeclaration')
  .map((n) => [n.id.name, n]));
const filter = [...functions.values()].find((n) => {
  const body = source.slice(n.start, n.end);
  return body.includes('spreadDogs:') && body.includes('is-dog-spread');
});
assert.ok(filter, 'The served bundle must contain the tested Dogs filter');

function walk(node, fn) {
  if (!node || typeof node !== 'object') return;
  fn(node);
  for (const value of Object.values(node)) {
    if (Array.isArray(value)) value.forEach((child) => walk(child, fn));
    else if (value && typeof value === 'object') walk(value, fn);
  }
}

test('actual served filter marks Portland XSharp spread red without marking Denver ML', () => {
  const portland = `<div class="game-card" data-game-id="NBA_401910116"
data-away="Denver Nuggets" data-home="Portland Trail Blazers">
<div class="ml-line face-books-ml"><span class="ml-num fav">-124</span></div>
<div class="ml-line face-books-ml"><span class="ml-num dog">+105</span></div>
<div class="pc-box"><div class="pc-name">XSharp</div><div class="pc-side away">Nuggets</div></div></div>
<table><tbody><tr><td class="market-k">Spread</td><td class="val-books">Denver Nuggets -1.5</td>
<td class="val-pl">Denver Nuggets -1.5</td><td class="val-xs">Portland Trail Blazers -3</td></tr></tbody></table></div>`;
  const result = mark(portland, { home_ml: 105, away_ml: -124, spread: 1.5 });
  assert.equal(result.keep, true);
  assert.match(result.html, /class="val-xs is-dog-spread">Portland Trail Blazers -3/);
  assert.doesNotMatch(result.html, /class="val-pl is-dog-spread"/);
  assert.doesNotMatch(result.html, /pc-box is-dog-pick/);
  const cssAsset = /href="\/(static\/web\/assets\/[^"]+\.css)"/.exec(index)?.[1];
  assert.ok(cssAsset);
  const css = readFileSync(new URL(cssAsset, root), 'utf8');
  assert.match(css, /td\.is-dog-spread[^{}]*\{[^}]*color:\s*#b91c1c\s*!important/);
});
const selected = new Map();
function select(node) {
  if (selected.has(node.id.name)) return;
  selected.set(node.id.name, node);
  walk(node.body, (child) => {
    if (child.type === 'CallExpression' && child.callee.type === 'Identifier'
      && functions.has(child.callee.name)) select(functions.get(child.callee.name));
  });
}
select(filter);
const context = vm.createContext({});
vm.runInContext([...selected.values()].map((n) => source.slice(n.start, n.end)).join('\n'), context);
const mark = context[filter.id.name];
const pageSource = readFileSync(new URL('web/src/pages/DogsPage.jsx', root), 'utf8')
  .split('export default function DogsPage()')[0].replace(/^import .*;\r?\n/gm, '');
const reference = vm.createContext({});
vm.runInContext(pageSource, reference);
const html = `<article data-away="Away Team" data-home="Home Team">
<div class="ml-line face-books-ml"><span class="ml-num fav">-105</span></div>
<div class="ml-line face-books-ml"><span class="ml-num fav">-115</span></div>
<table><tbody><tr><td class="market-k">Spread</td><td class="val-books">Home Team -5</td>
<td class="val-pl">Home Team -2</td><td class="val-xs">Home Team -2</td></tr></tbody></table></article>`;

for (const [name, projection, book] of [
  ['both-minus prices', 'Home Team -2', { away_ml: -105, home_ml: -115, spread: -5 }],
  ['favorite selection', 'Home Team -8', { away_ml: 150, home_ml: -170, spread: -5 }],
  ['working underdog selection', 'Away Team -2', { away_ml: 150, home_ml: -170, spread: -5 }],
]) {
  test(`served Dogs filter matches restored working source: ${name}`, () => {
    const fixture = html.replaceAll('Home Team -2', projection);
    assert.equal(JSON.stringify(mark(fixture, book)),
      JSON.stringify(reference.markFaceDogPicks(fixture, book)));
  });
}

export { mark as markServedDogsCard };
