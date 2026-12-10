import {useRef} from 'react';
import type {ReactNode} from 'react';

const chairPhoto = new URL('./assets/customer-barber-chair.webp', import.meta.url).href;

function CalendarMark() {
  return <svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round">
    <rect x="4" y="6" width="16" height="14" rx="2"/><path d="M8 4v4m8-4v4M4 11h16m-11 5h2m2 0h2"/>
  </svg>;
}

export function CustomerWindow({children}: {children: ReactNode}) {
  const panel = useRef<HTMLDivElement>(null);
  return <>
    <div className="customer-window__stage">
      <img className="customer-window__photo" src={chairPhoto} alt="" aria-hidden="true" fetchPriority="high"/>
      <div className="customer-window__intro">
        <p className="customer-window__eyebrow">הזמנת תור למספרה</p>
        <p className="customer-window__headline">הסגנון שלך.<span>בזמן שלך.</span></p>
        <p className="customer-window__description">בוחרים שירות ומועד, ובודקים מחיר ומשך טיפול לפני האישור.</p>
        <button type="button" className="customer-window__jump" onClick={() => panel.current?.focus()}>לטופס ההזמנה</button>
      </div>
      <div className="customer-window__panel" ref={panel} tabIndex={-1}>
        <p className="customer-window__card-title"><CalendarMark/> קביעת תור</p>
        {children}
      </div>
    </div>
    <div className="customer-window__footer">את פרטי התור רואים לפני האישור.</div>
  </>;
}

export function BookingProgress({step, personal = false}: {step: 1 | 2 | 3; personal?: boolean}) {
  return <ol className="customer-window__steps" aria-label="שלבי קביעת תור">
    {['שירותים', personal ? 'יום ושעה' : 'ספר ומועד', 'אישור'].map((label, i) =>
      <li key={label} aria-current={i + 1 === step ? 'step' : undefined}>{label}</li>)}
  </ol>;
}
