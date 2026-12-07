import type {ResourceId} from './transport';

export function personalBookingPage(staffId: ResourceId) {
  return 'book/barber/' + staffId;
}
