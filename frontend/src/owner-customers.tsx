import {useState} from 'react';
import type {FormEvent} from 'react';
import {ApiError} from './api';
import {ownerRequest} from './owner-api';
import type {CustomerChoice, CustomerPage} from './owner-api';
import {OwnerError, useOwnerAction, useOwnerRead} from './owner-common';

export function OwnerCustomerPicker({slug, selection, select, onSessionLost}: {
  slug: string; selection: CustomerChoice | null; select: (customer: CustomerChoice | null) => void; onSessionLost: () => void;
}) {
  const [name, setName] = useState('');
  const [method, setMethod] = useState<'name_prefix' | 'phone'>('name_prefix');
  const [query, setQuery] = useState('');
  const [searchSequence, setSearchSequence] = useState(0);
  function search(event: FormEvent) {
    event.preventDefault();
    const input = name.trim();
    if (method === 'name_prefix' ? input.length < 2 : !/^\+?[0-9]{7,15}$/.test(input)) return;
    select(null);
    setQuery(new URLSearchParams({[method]: input}).toString());
    setSearchSequence(previous => previous + 1);
  }
  return <>
    <form onSubmit={search}>
      <label className="owner-stack-label">אופן חיפוש<select value={method} onChange={event => {
        setMethod(event.target.value === 'phone' ? 'phone' : 'name_prefix'); setName(''); setQuery(''); select(null);
      }}><option value="name_prefix">תחילת שם</option><option value="phone">מספר טלפון מלא</option></select></label>
      <label className="owner-stack-label">חיפוש לקוח<input type={method === 'phone' ? 'tel' : 'text'} required
        pattern={method === 'phone' ? '\\+?[0-9]{7,15}' : undefined} minLength={method === 'phone' ? 7 : 2}
        maxLength={method === 'phone' ? 16 : 100} dir={method === 'phone' ? 'ltr' : 'auto'} value={name}
        onChange={event => setName(event.target.value)}/></label>
      <button>חיפוש</button>
    </form>
    {query && <Results key={searchSequence} slug={slug} query={query} select={select} selection={selection} onSessionLost={onSessionLost}/>}
  </>;
}

function Results({slug, query, select, selection, onSessionLost}: {
  slug: string; query: string; select: (customer: CustomerChoice | null) => void;
  selection: CustomerChoice | null; onSessionLost: () => void;
}) {
  const path = '/customers?' + query;
  const first = useOwnerRead<CustomerPage>(slug, path, onSessionLost);
  const [pages, setPages] = useState<CustomerPage[]>([]);
  const [error, setError] = useState('');
  const {act, busy} = useOwnerAction();
  const tail = pages.at(-1) ?? first.data;
  const rows = [...(first.data?.customers ?? []), ...pages.flatMap(page => page.customers)];
  function more() {
    const cursor = tail?.next_after_id;
    if (!cursor) return;
    void act(async signal => {
      setError('');
      try {
        const {value} = await ownerRequest<CustomerPage>(slug, path + '&after_id=' + cursor, signal);
        if (!signal.aborted) setPages(old => [...old, value]);
      } catch (failure) {
        if (signal.aborted) return;
        if (failure instanceof ApiError && failure.status === 401) onSessionLost();
        else setError('לא ניתן לטעון לקוחות נוספים.');
      }
    });
  }
  if (first.error !== undefined) return <OwnerError message="לא ניתן להשלים את החיפוש." retry={first.reload}/>;
  if (!first.data) return <p role="status">מחפשים לקוחות…</p>;
  if (!rows.length) return <p role="status">לא נמצאו לקוחות בחיפוש הזה.</p>;
  return <fieldset><legend>תוצאות חיפוש</legend>
    {rows.map(item => <label className="option" key={item.customer_id}><input type="radio" name="owner-customer"
      checked={selection?.customer_id === item.customer_id} onChange={() => select(item)}/>
      <span><bdi>{item.name}</bdi>{item.phone && <> · <bdi>{item.phone}</bdi></>}</span></label>)}
    {tail?.next_after_id && <button type="button" disabled={busy} onClick={more}>טעינת לקוחות נוספים</button>}
    {error && <OwnerError message={error}/>}
  </fieldset>;
}
