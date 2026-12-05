/**
 * Centralized CampusConnect configuration, branding, design tokens,
 * financial policies (integer paise & basis points), matching weights,
 * reputation priors, and deterministic state transition matrices.
 */

export const BRANDING = {
  appName:
    (globalThis as { process?: { env?: Record<string, string | undefined> } }).process?.env?.APP_NAME ||
    'CampusConnect',
  tagline: 'Verified student-to-student services, priced by you.',
  supportEmail: 'support@campusconnect.demo',
  currency: 'INR',
  currencySymbol: '₹',
  demoBannerText: 'DEMO MODE — All balances & transactions are simulated (no real money).',
} as const;

const LIGHT_COLORS = {
  background: '#F6F7FB',
  surface: '#FFFFFF',
  surfaceMuted: '#F1F3F9',
  surfaceElevated: '#FFFFFF',
  border: '#E4E7EF',
  borderStrong: '#CBD2E1',
  textPrimary: '#0F172A',
  textSecondary: '#475569',
  textMuted: '#64748B',
  primary: '#4F46E5', // Indigo 600 — brand
  primaryDark: '#4338CA',
  primaryLight: '#EEF2FF',
  onPrimary: '#FFFFFF',
  accent: '#2563EB',
  success: '#059669',
  successLight: '#ECFDF5',
  warning: '#D97706',
  warningLight: '#FFFBEB',
  danger: '#DC2626',
  dangerLight: '#FEF2F2',
  overlay: 'rgba(15, 23, 42, 0.45)',
  skeleton: '#E9ECF4',
} as const;

const DARK_COLORS: { [K in keyof typeof LIGHT_COLORS]: string } = {
  background: '#0B1020',
  surface: '#131A2E',
  surfaceMuted: '#1B2340',
  surfaceElevated: '#1A2238',
  border: '#26304F',
  borderStrong: '#37426A',
  textPrimary: '#E8EBF7',
  textSecondary: '#AEB6D0',
  textMuted: '#7F89A9',
  primary: '#818CF8', // Indigo 400 — brand on dark
  primaryDark: '#A5B4FC',
  primaryLight: '#1F2452',
  onPrimary: '#0B1020',
  accent: '#60A5FA',
  success: '#34D399',
  successLight: '#0E2C24',
  warning: '#FBBF24',
  warningLight: '#2E2410',
  danger: '#F87171',
  dangerLight: '#341618',
  overlay: 'rgba(0, 0, 0, 0.6)',
  skeleton: '#1E2742',
};

export type ThemeColors = { [K in keyof typeof LIGHT_COLORS]: string };
export type ColorSchemeName = 'light' | 'dark';

export const THEME_PALETTES: Record<ColorSchemeName, ThemeColors> = {
  light: LIGHT_COLORS,
  dark: DARK_COLORS,
};

export const THEME_TOKENS = {
  colors: LIGHT_COLORS,
  radius: {
    sm: 8,
    md: 12,
    lg: 16,
    xl: 22,
    full: 9999,
  },
  spacing: {
    xxs: 2,
    xs: 4,
    sm: 8,
    md: 12,
    lg: 16,
    xl: 24,
    xxl: 32,
  },
  typography: {
    display: { fontSize: 28, fontWeight: '800', letterSpacing: -0.5 },
    title: { fontSize: 22, fontWeight: '800', letterSpacing: -0.3 },
    heading: { fontSize: 17, fontWeight: '700' },
    body: { fontSize: 15, fontWeight: '400' },
    bodyStrong: { fontSize: 15, fontWeight: '600' },
    caption: { fontSize: 13, fontWeight: '500' },
    micro: { fontSize: 11, fontWeight: '600', letterSpacing: 0.3 },
  },
} as const;

/** Human-readable labels for server enums (single source for mobile + admin). */
export const STATUS_LABELS: Record<string, string> = {
  DRAFT: 'Draft',
  OPEN: 'Open',
  RESERVED: 'Reserved',
  BOOKED: 'Booked',
  COMPLETED: 'Completed',
  CANCELLED: 'Cancelled',
  EXPIRED: 'Expired',
  AWAITING_COMMITMENTS: 'Awaiting commitments',
  CONFIRMED: 'Confirmed',
  IN_PROGRESS: 'In progress',
  COMPLETION_SUBMITTED: 'Awaiting confirmation',
  DISPUTED: 'Disputed',
  SETTLEMENT_PENDING: 'Settling',
  SETTLED: 'Settled',
  REFUNDED: 'Refunded',
  REMOTE: 'Remote',
  ON_CAMPUS_SYNTHETIC: 'On campus',
  HYBRID: 'Hybrid',
  SAME_COLLEGE: 'My college',
  SELECTED_COLLEGES: 'Selected colleges',
  CITY_WIDE: 'My city',
  ALL_SUPPORTED_COLLEGES: 'All colleges',
  UNVERIFIED: 'Unverified',
  PENDING: 'Pending',
  VERIFIED: 'Verified',
  REJECTED: 'Rejected',
  AVAILABLE: 'Available',
  BUSY: 'Busy',
  UNAVAILABLE: 'Unavailable',
  REMOTE_ONLY: 'Remote only',
};

export function labelFor(value: string | null | undefined): string {
  if (!value) return '';
  return STATUS_LABELS[value] || value.replace(/_/g, ' ').toLowerCase().replace(/^\w/, (c) => c.toUpperCase());
}

export const FINANCIAL_POLICY_DEFAULTS = {
  version: 'v1',
  providerDepositBps: 1000, // 10.00%
  requesterCompensationBps: 5000, // 50.00% of forfeited deposit
  successCommissionBps: 0, // 0.00%
  bpsDenominator: 10000,
  minTaskPricePaise: 2000, // INR 20
  maxTaskPricePaise: 5000000, // INR 50,000
  initialDemoCreditPaise: 500000, // INR 5,000 simulated credit
  reservationTimeoutSeconds: 900, // 15 minutes
  completionReviewWindowSeconds: 172800, // 48 hours
} as const;

/**
 * Initial engineering heuristics for 5-stage deterministic matching.
 * Weights are NOT claimed to be statistically optimized prior to live data.
 */
export const MATCHING_WEIGHTS = {
  providerRanking: {
    categoryReputation: 0.25,
    proximityRelevance: 0.20,
    availabilityCompatibility: 0.20,
    skillRelevance: 0.15,
    completionReliability: 0.15,
    responseReliability: 0.05,
  },
  requestRanking: {
    categoryRelevance: 0.25,
    skillRelevance: 0.20,
    availabilityCompatibility: 0.20,
    proximityRelevance: 0.15,
    requestFreshness: 0.10,
    pricePreferenceCompatibility: 0.10,
  },
  neutralFallback: 0.5,
  proximityDistanceScaleKm: 2.5,
} as const;

export const REPUTATION_PRIORS = {
  bayesianPriorWeightM: 5,
  defaultGlobalMeanC: 4.2,
  reliabilityAlpha: 4,
  reliabilityBeta: 1,
} as const;

export const TASK_TRANSITIONS: Record<string, readonly string[]> = {
  DRAFT: ['OPEN', 'CANCELLED'],
  OPEN: ['RESERVED', 'CANCELLED', 'EXPIRED'],
  RESERVED: ['BOOKED', 'OPEN', 'EXPIRED', 'CANCELLED'],
  BOOKED: ['COMPLETED', 'CANCELLED'],
  COMPLETED: [],
  CANCELLED: [],
  EXPIRED: [],
};

export const ORDER_TRANSITIONS: Record<string, readonly string[]> = {
  RESERVED: ['AWAITING_COMMITMENTS', 'EXPIRED', 'CANCELLED'],
  AWAITING_COMMITMENTS: ['CONFIRMED', 'EXPIRED', 'CANCELLED'],
  CONFIRMED: ['IN_PROGRESS', 'CANCELLED', 'DISPUTED', 'REFUNDED'],
  IN_PROGRESS: ['COMPLETION_SUBMITTED', 'DISPUTED', 'CANCELLED', 'REFUNDED'],
  COMPLETION_SUBMITTED: ['COMPLETED', 'DISPUTED', 'SETTLED'],
  DISPUTED: ['SETTLEMENT_PENDING', 'REFUNDED', 'COMPLETED', 'SETTLED'],
  COMPLETED: ['SETTLEMENT_PENDING', 'SETTLED'],
  SETTLEMENT_PENDING: ['SETTLED', 'REFUNDED'],
  SETTLED: [],
  CANCELLED: ['REFUNDED'],
  EXPIRED: ['REFUNDED'],
  REFUNDED: [],
};

export const DEPOSIT_TRANSITIONS: Record<string, readonly string[]> = {
  NOT_REQUIRED: [],
  PENDING: ['CONFIRMED', 'HELD_IN_SIMULATION', 'RELEASED'],
  CONFIRMED: ['HELD_IN_SIMULATION', 'RELEASED'],
  HELD_IN_SIMULATION: ['RETURN_PENDING', 'FORFEITURE_PENDING', 'DISPUTED', 'RELEASED'],
  RETURN_PENDING: ['RETURNED'],
  RETURNED: [],
  FORFEITURE_PENDING: ['FORFEITED'],
  FORFEITED: [],
  DISPUTED: ['RETURN_PENDING', 'FORFEITURE_PENDING', 'RELEASED'],
  RELEASED: [],
};

export const DISPUTE_TRANSITIONS: Record<string, readonly string[]> = {
  OPEN: ['UNDER_REVIEW', 'AWAITING_INFORMATION', 'RESOLVED_PROVIDER_DEFAULT', 'RESOLVED_SUCCESS', 'RESOLVED_NO_FAULT'],
  UNDER_REVIEW: ['AWAITING_INFORMATION', 'RESOLVED_PROVIDER_DEFAULT', 'RESOLVED_SUCCESS', 'RESOLVED_NO_FAULT'],
  AWAITING_INFORMATION: ['UNDER_REVIEW', 'RESOLVED_PROVIDER_DEFAULT', 'RESOLVED_SUCCESS', 'RESOLVED_NO_FAULT'],
  RESOLVED_PROVIDER_DEFAULT: ['CLOSED'],
  RESOLVED_SUCCESS: ['CLOSED'],
  RESOLVED_NO_FAULT: ['CLOSED'],
  CLOSED: [],
};

export const PROHIBITED_SERVICE_KEYWORDS = [
  'exam impersonation',
  'proxy attendance',
  'attendance falsification',
  'take my exam',
  'write my graded assignment',
  'homework outsourcing',
  'login credentials',
  'campus gate pass',
  'unauthorized campus access',
  'impersonate student',
  'do my online quiz',
  'complete my graded exam',
  'fake id',
  'fake medical certificate',
] as const;

export function formatPaiseToInr(paise: number): string {
  const rupees = paise / 100;
  return `₹${rupees.toLocaleString('en-IN', {
    minimumFractionDigits: paise % 100 === 0 ? 0 : 2,
    maximumFractionDigits: 2,
  })}`;
}
