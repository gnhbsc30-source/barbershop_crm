import {useState} from 'react';
import type {Staff} from './owner-api';
import {personalBookingPage} from './booking-link';
import {OwnerError, useOwnerRead} from './owner-common';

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

function ShareableLinks({base, slug, onSessionLost}: {base: string; slug: string; onSessionLost: () => void}) {
  const links = useOwnerRead<{staff: Staff[]}>(slug, '/booking-links', onSessionLost);
  if (links.error !== undefined) {
    return <OwnerError message="לא ניתן לטעון את קישורי ההזמנה." retry={links.reload}/>;
  }
  if (!links.data) return <p role="status">טוענים קישורי הזמנה…</p>;
  if (!links.data.staff.length) return <p>אין כרגע ספרים פעילים עם שירות שאפשר להזמין.</p>;
  return <ul>{links.data.staff.map(member => <ShareLink key={member.staff_id} base={base} member={member}/>)}</ul>;
}

export function OwnerBarberLinks(props: {base: string; slug: string; onSessionLost: () => void}) {
  const [open, setOpen] = useState(false);
  return <details className="booking-summary" onToggle={event => setOpen(event.currentTarget.open)}>
    <summary>קישורי הזמנה אישיים</summary>
    <p>הקישור בוחר את הספר מראש. ברשימה מופיעים רק ספרים פעילים שמציעים שירות פעיל.</p>
    {open && <ShareableLinks {...props}/>}
  </details>;
}
