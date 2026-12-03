import assert from 'node:assert/strict';
import test from 'node:test';
import {businessDay, businessNow, minuteOf, movedStartAt, shiftDay, startAt, timeOf, validDay} from './owner-date.ts';

test('owner day follows Jerusalem rather than the device date', () => {
  const now = new Date('2027-01-03T22:04:05Z');
  assert.equal(businessDay(now), '2027-01-04');
  assert.equal(businessNow(now), '2027-01-04T00:04:05');
});

test('owner calendar shifts civil dates independently of daylight-saving changes', () => {
  assert.equal(shiftDay('2027-03-25', 7), '2027-04-01');
  assert.equal(shiftDay('2028-03-01', -1), '2028-02-29');
  assert.equal(validDay('2027-02-29'), false);
  assert.equal(validDay('0000-01-01'), false);
  assert.equal(startAt('2027-03-26', '09:40'), '2027-03-26T09:40:00');
});

test('date-only moves preserve the exact server clock and staff-only moves leave it out', () => {
  const original = '2027-03-26T09:40:30.012300';
  assert.equal(minuteOf(original), '09:40');
  assert.equal(movedStartAt(original, '2027-03-27', '09:40'), '2027-03-27T09:40:30.012300');
  assert.equal(movedStartAt(original, '2027-03-27', '09:41'), '2027-03-27T09:41:00');
  assert.equal(movedStartAt(original, '2027-03-26', '09:40'), undefined);
  assert.equal(movedStartAt('2027-03-26T09:40:30', '2027-03-27', '09:40'), '2027-03-27T09:40:30');
});

test('owner displays meaningful clock precision without adding zero seconds', () => {
  assert.equal(timeOf('2027-03-26T09:40:00'), '09:40');
  assert.equal(timeOf('2027-03-26T09:40:00.000000'), '09:40');
  assert.equal(timeOf('2027-03-26T09:40:30.000000'), '09:40:30');
  assert.equal(timeOf('2027-03-26T09:40:00.012300'), '09:40:00.0123');
  assert.equal(timeOf('2027-03-26T09:40:30.012345'), '09:40:30.012345');
});
