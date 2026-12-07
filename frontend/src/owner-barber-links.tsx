import {useState} from 'react';
import type {Staff} from './owner-api';
import {personalBookingPage} from './booking-link';

function ShareLink({base, member}: {base: string; member: Staff}) {
  const url = new URL(base + '/' + personalBookingPage(member.staff_id), window.location.origin).href;
  const [feedback, setFeedback] = useState('');
  async function copy() {
    try {
      await navigator.clipboard.writeText(url);
      setFeedback('הקישור הועתק.');
    } catch {
      setFeedback('לא ניתן להעתיק אוטומטית. אפשר לבחור ולהעתיק מהשדה.');
    }
  }

  return <li>
    <label className="owner-stack-label">
      קישור של <bdi>{member.staff_name}</bdi>
      <input value={url} dir="ltr" readOnly onFocus={event => event.currentTarget.select()}/>
    </label>
    <button type="button" onClick={() => void copy()} aria-label={'העתקת קישור של ' + member.staff_name}>העתקה</button>
    {feedback && <p role="status">{feedback}</p>}
  </li>;
}

export function OwnerBarberLinks({base, staff}: {base: string; staff: Staff[]}) {
  if (!staff.length) return null;
  return <details className="booking-summary">
    <summary>קישורי הזמנה אישיים</summary>
    <p>הקישור בוחר את הספר מראש. הוא זמין רק לספר פעיל שמציע שירות פעיל.</p>
    <ul>{staff.map(member => <ShareLink key={member.staff_id} base={base} member={member}/>)}</ul>
  </details>;
}
