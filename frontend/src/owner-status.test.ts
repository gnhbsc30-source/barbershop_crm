import assert from 'node:assert/strict';
import test from 'node:test';
import {availableStatusActions} from './owner-status.ts';

test('owner status actions follow the Jerusalem clock at exact start and five minutes later', () => {
  const start = '2027-01-04T10:00:00.123456';
  assert.deepEqual(availableStatusActions(start, new Date('2027-01-04T08:00:00.123Z')), ['CANCELLED']);
  assert.deepEqual(availableStatusActions(start, new Date('2027-01-04T08:00:00.124Z')), ['COMPLETED']);
  assert.deepEqual(availableStatusActions(start, new Date('2027-01-04T08:05:00.123Z')), ['COMPLETED']);
  assert.deepEqual(availableStatusActions(start, new Date('2027-01-04T08:05:00.124Z')), ['COMPLETED', 'NO_SHOW']);
});

test('the grace period can cross midnight', () => {
  const start = '2027-01-04T23:58:00';
  assert.deepEqual(availableStatusActions(start, new Date('2027-01-04T22:02:59Z')), ['COMPLETED']);
  assert.deepEqual(availableStatusActions(start, new Date('2027-01-04T22:03:00Z')), ['COMPLETED', 'NO_SHOW']);
});
