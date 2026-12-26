import {apiResponse} from './api';
import {encodeJson} from './transport';
import type {ResourceId} from './transport';

export type Staff = {staff_id: ResourceId; staff_name: string};
export type Service = {service_id: ResourceId; name: string};
export type Terms = {
  items: {service_id: ResourceId; duration_minutes: number; price: string}[];
  total_duration_minutes: number;
  total_price: string;
  currency: 'ILS';
};
export type Appointment = Staff & Omit<Terms, 'items'> & {
  items: (Terms['items'][number] & {service_name: string})[];
  appointment_id: ResourceId;
  customer_name: string;
  start_datetime: string;
  end_datetime: string;
  status: 'BOOKED' | 'COMPLETED' | 'CANCELLED' | 'NO_SHOW';
};
export type Detail = Appointment & {customer_phone: string | null; notes: string | null};
export type CalendarPage = {business_timezone: string; appointments: Appointment[]; next_cursor: string | null;
  calendar_clock_ready?: boolean; calendar_as_of?: string | null};
export type Options = {services: Service[]; staff: Staff[]};
export type CustomerChoice = {customer_id: ResourceId; name: string; phone: string | null};
export type CustomerPage = {customers: CustomerChoice[]; next_after_id: ResourceId | null};
export type Slot = {staff_id: ResourceId; service_ids: ResourceId[]; start_datetime: string};
export type Quote = {staff_id: ResourceId; start_datetime: string; end_datetime: string; confirmation: Terms};
export type Customer = {type: 'EXISTING'; customer_id: ResourceId} | {type: 'NEW'; name: string; phone?: string};
type Write = {method: 'POST' | 'PATCH'; csrf: string; payload?: unknown; etag?: string; attempt?: string};

export function ownerRequest<T>(slug: string, path: string, signal: AbortSignal, write?: Write) {
  const headers = new Headers({'X-Barbershop-Slug': slug});
  if (write) {
    if (write.payload !== undefined) headers.set('Content-Type', 'application/json');
    headers.set('X-CSRF-Token', write.csrf);
    if (write.etag) headers.set('If-Match', write.etag);
    if (write.attempt) headers.set('Idempotency-Key', write.attempt);
  }
  return apiResponse<T>('/owner' + path, {signal, headers, method: write?.method,
    body: write?.payload !== undefined ? encodeJson(write.payload) : undefined});
}

export function catalogPath(ids: ResourceId[] = []) {
  const query = new URLSearchParams();
  for (const id of ids) query.append('service_id', id);
  return '/booking-options' + (ids.length ? '?' + query : '');
}
