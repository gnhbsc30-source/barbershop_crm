import assert from 'node:assert/strict';
import test from 'node:test';
import {displayMilliseconds} from './guest-display.ts';

test('a late read cannot renew the display past its original window', () => {
  assert.equal(displayMilliseconds('5000', 5000, 5000), 0);
  assert.equal(displayMilliseconds('5000', 100, 5100), 0);
  assert.equal(displayMilliseconds('5000', 5000, 100), 0);
  assert.ok(displayMilliseconds('5000', 400, 400) <= 4600);
  assert.equal(displayMilliseconds('250', 100.1, 100), 149);
  assert.equal(displayMilliseconds('250', 250, 250), 0);
});

test('missing or invalid authorization lifetime fails closed', () => {
  for (const value of [null, '', '0', '-1', '1.5', '5001', '5e3', '5000, 5000']) {
    assert.equal(displayMilliseconds(value, 0, 0), 0);
  }
  assert.equal(displayMilliseconds('5000', 1, -10000), 0);
});
