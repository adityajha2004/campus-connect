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

export const THEME_TOKENS = {
  colors: {
    background: '#F8FAFC',
    surface: '#FFFFFF',
    surfaceMuted: '#F1F5F9',
    border: '#E2E8F0',
    textPrimary: '#0F172A',
    textSecondary: '#475569',
    textMuted: '#64748B',
    primary: '#4F46E5', // Indigo 600
    primaryDark: '#4338CA',
    primaryLight: '#EEF2FF',
    accent: '#2563EB', // Blue 600
    success: '#059669',
    successLight: '#ECFDF5',
    warning: '#D97706',
    warningLight: '#FFFBEB',
    danger: '#DC2626',
    dangerLight: '#FEF2F2',
  },
  radius: {
    sm: 8,
    md: 12,
    lg: 16,
    full: 9999,
  },
  spacing: {
    xs: 4,
    sm: 8,
    md: 12,
    lg: 16,
    xl: 24,
  },
} as const;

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
  CONFIRMED: ['IN_PROGRESS', 'CANCELLED', 'DISPUTED'],
  IN_PROGRESS: ['COMPLETION_SUBMITTED', 'DISPUTED', 'CANCELLED'],
  COMPLETION_SUBMITTED: ['COMPLETED', 'DISPUTED'],
  DISPUTED: ['SETTLEMENT_PENDING', 'REFUNDED', 'COMPLETED'],
  COMPLETED: ['SETTLEMENT_PENDING', 'SETTLED'],
  SETTLEMENT_PENDING: ['SETTLED', 'REFUNDED'],
  SETTLED: [],
  CANCELLED: ['REFUNDED'],
  EXPIRED: ['REFUNDED'],
  REFUNDED: [],
};

export const DEPOSIT_TRANSITIONS: Record<string, readonly string[]> = {
  NOT_REQUIRED: [],
  PENDING: ['CONFIRMED', 'RELEASED'],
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
] as const;

export function formatPaiseToInr(paise: number): string {
  const rupees = paise / 100;
  return `₹${rupees.toLocaleString('en-IN', {
    minimumFractionDigits: paise % 100 === 0 ? 0 : 2,
    maximumFractionDigits: 2,
  })}`;
}
