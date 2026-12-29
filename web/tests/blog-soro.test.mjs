import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..');
test('React blog keeps Sports News and Game Previews and drops Trending', () => {
  const page = readFileSync(path.join(root, 'web/src/pages/BlogPage.jsx'), 'utf8');
  assert.ok(page.includes('Sports News'));
  assert.ok(page.includes('Game Previews'));
  assert.ok(!page.includes('SoroTrending'));
  assert.ok(!page.includes('Trending in Sports'));
  assert.ok(!page.includes('soro-blog'));
});
