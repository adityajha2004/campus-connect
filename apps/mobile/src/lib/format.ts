import { formatPaiseToInr } from '@campus-connect/config';

export const inr = (paise: number | null | undefined): string => formatPaiseToInr(Number(paise || 0));

export function rupeesToPaise(input: string): number {
  const cleaned = input.replace(/[^0-9.]/g, '');
  if (!cleaned) return NaN;
  const [whole, frac = ''] = cleaned.split('.');
  return Number(whole || '0') * 100 + Number((frac + '00').slice(0, 2));
}

export function relativeTime(iso: string | null | undefined, now: number = Date.now()): string {
  if (!iso) return '';
  const diff = new Date(iso).getTime() - now;
  const abs = Math.abs(diff);
  const mins = Math.round(abs / 60000);
  const hours = Math.round(abs / 3600000);
  const days = Math.round(abs / 86400000);
  let core: string;
  if (mins < 1) return 'just now';
  if (mins < 60) core = `${mins}m`;
  else if (hours < 24) core = `${hours}h`;
  else if (days < 7) core = `${days}d`;
  else return new Date(iso).toLocaleDateString(undefined, { day: 'numeric', month: 'short' });
  return diff < 0 ? `${core} ago` : `in ${core}`;
}

export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return '—';
  const d = new Date(iso);
  return d.toLocaleString(undefined, { weekday: 'short', day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit' });
}

export function formatDuration(mins: number): string {
  if (mins < 60) return `${mins} min`;
  const h = Math.floor(mins / 60);
  const m = mins % 60;
  return m ? `${h}h ${m}m` : `${h}h`;
}

export function initials(name: string | null | undefined): string {
  if (!name) return '?';
  const parts = name.trim().split(/\s+/).slice(0, 2);
  return parts.map((p) => p[0]?.toUpperCase() || '').join('') || '?';
}

export function makeClientId(prefix: string): string {
  return `${prefix}-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
}
