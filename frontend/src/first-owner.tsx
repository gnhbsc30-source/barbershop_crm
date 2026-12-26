import {useEffect, useState} from 'react';
import type {FormEvent} from 'react';
import {api} from './api';

const headers = {'Content-Type':'application/json','X-CSRF-Protection':'1'};
export function FirstOwner() {
  const [email,setEmail] = useState('');
  const [challenge,setChallenge] = useState<{challenge:string;synthetic_code:string}>();
  const [code,setCode] = useState('');
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState('');
  async function submit(event:FormEvent) {
    event.preventDefault(); if(busy) return;
    setBusy(true); setError('');
    try {
      if (!challenge) setChallenge(await api('/first-owner/code',{method:'POST',headers,body:JSON.stringify({email})}));
      else {
        let result: {target:string};
        try {
          result = await api<{target:string}>('/first-owner/verify',{method:'POST',headers,body:JSON.stringify({challenge:challenge.challenge,code})});
        } finally {
          // The browser may have accepted Set-Cookie even if the response
          // body was lost. Ask all existing tabs to revalidate their own
          // session; never broadcast role, tenant, token or appointment data.
          const channel = typeof BroadcastChannel === 'function' ? new BroadcastChannel('barbershop-session') : null;
          channel?.postMessage('changed');
          channel?.close();
        }
        window.location.assign(result.target);
      }
    } catch {
      setError('הכניסה לא אומתה. בקשו קוד חדש כדי לחזור לאותה טיוטה.');
      setChallenge(undefined); setCode('');
    } finally {setBusy(false);}
  }
  return <main><h1>פתיחת מספרה — דמו סינתטי</h1>
    <p>הרשמה וכניסה חוזרת לאותו עסק. אין משלוח דוא״ל. השתמשו בכתובת שמסתיימת ב־<bdi>example.test</bdi>.</p>
    {error && <p role="alert">{error}</p>}
    <form onSubmit={submit}><fieldset disabled={busy}><legend>כניסת בעלים</legend>
      {!challenge ? <label>דוא״ל סינתטי <input type="email" dir="ltr" required value={email} onChange={e=>setEmail(e.target.value)}/></label> : <>
        <p role="status">קוד דמו (לא נשלח): <bdi>{challenge.synthetic_code}</bdi></p>
        <label>קוד חד־פעמי <input required inputMode="numeric" pattern="[0-9]{6}" dir="ltr" value={code} onChange={e=>setCode(e.target.value)}/></label>
      </>}
      <button>{challenge ? 'אימות וכניסה' : 'קבלת קוד דמו'}</button>
    </fieldset></form>
  </main>;
}

export function OwnerCard({csrf,onSaved,blocked,dirty,onBusy}:{csrf:string;onSaved:()=>void;blocked:boolean;dirty:boolean;onBusy:(busy:boolean)=>void}) {
  const [available,setAvailable] = useState(false);
  const [choice,setChoice] = useState('');
  const [name,setName] = useState('');
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState('');
  useEffect(()=>{api<{card_decision:number|null}>('/first-owner/card').then(r=>setAvailable(r.card_decision===null),()=>{});},[]);
  if(!available) return null;
  return <form onSubmit={async e=>{
    e.preventDefault(); if(busy || blocked || !choice) return; setBusy(true); onBusy(true); setError('');
    try {await api('/first-owner/card',{method:'POST',headers:{...headers,'X-CSRF-Token':csrf},body:JSON.stringify({provides_services:choice==='yes',public_name:name})});
      setAvailable(false); onSaved();
    } catch {setError('הבחירה טרם אומתה. רעננו ובדקו את המצב השמור.');}
    finally {setBusy(false); onBusy(false);}
  }}><fieldset disabled={busy || blocked}><legend>האם גם אני מקבל לקוחות?</legend>
    <label><input type="radio" name="owner-card" required checked={choice==='yes'} onChange={()=>setChoice('yes')}/>כן, ליצור כרטיס ספר לחשבון שלי</label>
    <label><input type="radio" name="owner-card" required checked={choice==='no'} onChange={()=>setChoice('no')}/>מנהל בלבד</label>
    {choice==='yes' && <label>שם ציבורי בכרטיס הספר <input required maxLength={120} value={name} onChange={e=>setName(e.target.value)}/></label>}
    <p>רק השם שהזנתם בכוונה יוצג ללקוחות לאחר פתיחה. אין יצירת חשבון צוות.</p>
    <button>שמירת בחירה</button>{dirty && <p>כדי לשמור את בחירת הכרטיס, שמרו קודם את טיוטת ההגדרות.</p>}{error && <p role="alert">{error}</p>}
  </fieldset></form>;
}
