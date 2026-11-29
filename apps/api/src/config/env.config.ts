export interface AppEnvConfig {
  appEnv: string;
  host: string;
  port: number;
  apiPrefix: string;
  databaseUrl: string;
  jwtSecret: string;
  demoMode: boolean;
  simulatedPaymentsOnly: boolean;
  allowSyntheticVerification: boolean;
  corsOrigins: string[];
  providerDepositBps: number;
  requesterCompensationBps: number;
  successCommissionBps: number;
  reservationTimeoutSeconds: number;
}

export function validateEnv(): AppEnvConfig {
  const appEnv = process.env.APP_ENV || process.env.NODE_ENV || 'development';
  const databaseUrl = process.env.DATABASE_URL || '';
  const jwtSecret = process.env.SUPABASE_JWT_SECRET || process.env.JWT_SECRET || '';
  const demoMode = process.env.DEMO_MODE === 'true';
  const allowSyntheticVerification = process.env.ALLOW_SYNTHETIC_VERIFICATION === 'true';

  if (!databaseUrl) {
    throw new Error('Missing required DATABASE_URL environment variable.');
  }
  if (!jwtSecret || jwtSecret.length < 16) {
    throw new Error('Missing or weak JWT_SECRET / SUPABASE_JWT_SECRET (min 16 chars).');
  }
  // Security guardrail: prevent demo/synthetic shortcuts in production
  if (appEnv === 'production' && (demoMode || allowSyntheticVerification)) {
    throw new Error(
      'FATAL SECURITY ERROR: DEMO_MODE and ALLOW_SYNTHETIC_VERIFICATION must be false in production.',
    );
  }

  return {
    appEnv,
    host: process.env.API_HOST || '0.0.0.0',
    port: Number(process.env.API_PORT || 4000),
    apiPrefix: process.env.API_PREFIX || 'api/v1',
    databaseUrl,
    jwtSecret,
    demoMode,
    simulatedPaymentsOnly: process.env.SIMULATED_PAYMENTS_ONLY !== 'false',
    allowSyntheticVerification,
    corsOrigins: (process.env.CORS_ORIGINS || 'http://localhost:3000,http://localhost:8081').split(','),
    providerDepositBps: Number(process.env.PROVIDER_DEPOSIT_BPS || 1000),
    requesterCompensationBps: Number(process.env.REQUESTER_COMPENSATION_BPS || 5000),
    successCommissionBps: Number(process.env.SUCCESS_COMMISSION_BPS || 0),
    reservationTimeoutSeconds: Number(process.env.RESERVATION_TIMEOUT_SECONDS || 900),
  };
}
