import {test} from 'node:test';
import assert from 'node:assert/strict';
import {mergeStaffCalendarPage} from './staff-calendar-page.ts';
import type {ResourceId} from './transport.ts';

const row = (id: string, hour: string) => ({appointment_id: id as ResourceId, hour});

test('an appointment moved past the cursor replaces its stale row instead of appearing twice', () => {
  const original = row('9007199254740992', '10:00');
  const samePage = row('9007199254740993', '10:24');
  const moved = row(original.appointment_id, '10:24:30');
  const later = row('9', '12:00');
  assert.deepEqual(mergeStaffCalendarPage([original, samePage], [moved, later]), [samePage, moved, later]);
});

test('a disjoint or empty next page preserves the ordered loaded prefix', () => {
  const first = row('1', '10:00');
  const later = row('2', '12:00');
  assert.deepEqual(mergeStaffCalendarPage([first], [later]), [first, later]);
  assert.deepEqual(mergeStaffCalendarPage([first], []), [first]);
});
