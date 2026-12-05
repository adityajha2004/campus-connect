import test from 'node:test';
import assert from 'node:assert/strict';
import {
  roundHalfUpBps,
  computeSettlement,
  computeBayesianRating,
  computeCompletionReliability,
  haversineKm,
  computeProximityScore,
  intervalsOverlap,
  scoreProviderForTask,
  scoreTaskForProvider,
  assertValidTransition,
  STATE_MATRICES,
} from '../../packages/config/src/engines.mjs';

const DEFAULT_POLICY = {
  providerDepositBps: 1000,
  requesterCompensationBps: 5000,
  successCommissionBps: 0,
};

test('Deterministic integer-paise half-up rounding', () => {
  assert.equal(roundHalfUpBps(10000, 1000), 1000); // INR 100 -> INR 10
  assert.equal(roundHalfUpBps(15000, 1000), 1500); // INR 150 -> INR 15
  assert.equal(roundHalfUpBps(1000, 5000), 500);   // INR 10 -> INR 5
  assert.equal(roundHalfUpBps(1005, 5000), 503);   // Half-up: 502.5 -> 503 paise
});

test('Settlement Scenario A: Successful Completion (INR 100 + INR 10 deposit)', () => {
  const s = computeSettlement('SUCCESSFUL_COMPLETION', 10000, DEFAULT_POLICY);
  assert.equal(s.providerServiceEarningsPaise, 10000);
  assert.equal(s.providerDepositReturnedPaise, 1000);
  assert.equal(s.providerTotalPayoutPaise, 11000);
  assert.equal(s.platformSuccessAllocationPaise, 0);
  assert.equal(s.requesterRefundPaise, 0);
  assert.equal(s.conservationVerified, true);
});

test('Settlement Scenario B: Confirmed Provider Default (INR 100 + INR 10 deposit)', () => {
  const s = computeSettlement('PROVIDER_DEFAULT', 10000, DEFAULT_POLICY);
  assert.equal(s.requesterRefundPaise, 10000);
  assert.equal(s.requesterCompensationPaise, 500);
  assert.equal(s.platformDefaultAllocationPaise, 500);
  assert.equal(s.providerTotalPayoutPaise, 0);
  assert.equal(s.conservationVerified, true);
});

test('Settlement Scenario C: No-Fault Cancellation', () => {
  const s = computeSettlement('NO_FAULT_CANCELLATION', 10000, DEFAULT_POLICY);
  assert.equal(s.requesterRefundPaise, 10000);
  assert.equal(s.providerDepositReturnedPaise, 1000);
  assert.equal(s.platformDefaultAllocationPaise, 0);
  assert.equal(s.platformSuccessAllocationPaise, 0);
  assert.equal(s.conservationVerified, true);
});

test('Property-based financial conservation across 1,200 randomized prices, policies & outcomes', () => {
  const outcomes = [
    'SUCCESSFUL_COMPLETION',
    'PROVIDER_DEFAULT',
    'NO_FAULT_CANCELLATION',
    'REQUESTER_CANCELLATION',
    'RESERVATION_EXPIRED',
    'DISPUTE_FROZEN',
  ];
  let seed = 42;
  const nextRand = () => {
    seed = (seed * 1664525 + 1013904223) % 4294967296;
    return seed / 4294967296;
  };

  for (let i = 0; i < 1200; i++) {
    const pricePaise = 2000 + Math.floor(nextRand() * 4998000);
    const policy = {
      providerDepositBps: Math.floor(nextRand() * 3001),       // 0% to 30%
      requesterCompensationBps: Math.floor(nextRand() * 10001), // 0% to 100%
      successCommissionBps: Math.floor(nextRand() * 1001),      // 0% to 10%
    };
    const outcome = outcomes[i % outcomes.length];
    const s = computeSettlement(outcome, pricePaise, policy);
    assert.equal(s.conservationVerified, true);
    assert.ok(s.providerServiceEarningsPaise >= 0);
    assert.ok(s.providerDepositReturnedPaise >= 0);
    assert.ok(s.requesterRefundPaise >= 0);
    assert.ok(s.requesterCompensationPaise >= 0);
    assert.ok(s.platformSuccessAllocationPaise >= 0);
    assert.ok(s.platformDefaultAllocationPaise >= 0);
    assert.ok(s.remainingHeldPaise >= 0);
  }
});

test('Bayesian rating prevents 1-review 5.0 provider from beating 25-review 4.85 provider', () => {
  const singleReview = computeBayesianRating(1, 5.0, 5, 4.2);
  const established = computeBayesianRating(25, 4.85, 5, 4.2);
  const newProvider = computeBayesianRating(0, 0, 5, 4.2);
  assert.ok(established > singleReview, `Expected ${established} > ${singleReview}`);
  assert.equal(newProvider, 4.2);
});

test('Completion reliability smoothing & neutral default for new providers', () => {
  const newProv = computeCompletionReliability(0, 0, 4, 1);
  const strong = computeCompletionReliability(20, 0, 4, 1);
  const defaulted = computeCompletionReliability(5, 3, 4, 1);
  assert.equal(newProv, 0.8);
  assert.ok(strong > newProv);
  assert.ok(defaulted < newProv);
});

test('Synthetic proximity distance, exponential decay & interval overlap', () => {
  const d = haversineKm(28.6139, 77.2090, 28.6165, 77.2115);
  assert.ok(d > 0.2 && d < 0.6);
  const sNear = computeProximityScore(0.3, 2.5);
  const sFar = computeProximityScore(4.0, 2.5);
  assert.ok(sNear > sFar);

  assert.equal(intervalsOverlap('2026-12-01T10:00:00Z', '2026-12-01T11:00:00Z', '2026-12-01T10:30:00Z', '2026-12-01T11:30:00Z'), true);
  assert.equal(intervalsOverlap('2026-12-01T10:00:00Z', '2026-12-01T11:00:00Z', '2026-12-01T11:00:00Z', '2026-12-01T12:00:00Z'), false);
});

test('5-stage matching redistributes proximity weight cleanly for REMOTE services', () => {
  const remoteAllOnes = scoreProviderForTask({
    categoryReputation: 1,
    proximityRelevance: 0, // ignored for REMOTE
    availabilityCompatibility: 1,
    skillRelevance: 1,
    completionReliability: 1,
    responseReliability: 1,
  }, 'REMOTE');
  assert.equal(remoteAllOnes, 1);

  const taskRemoteAllOnes = scoreTaskForProvider({
    categoryRelevance: 1,
    skillRelevance: 1,
    availabilityCompatibility: 1,
    proximityRelevance: 0,
    requestFreshness: 1,
    pricePreferenceCompatibility: 1,
  }, 'REMOTE');
  assert.equal(taskRemoteAllOnes, 1);
});

test('State machine transition matrix enforces valid transitions only', () => {
  assert.equal(assertValidTransition('task', 'DRAFT', 'OPEN'), true);
  assert.equal(assertValidTransition('order', 'CONFIRMED', 'IN_PROGRESS'), true);
  assert.equal(assertValidTransition('deposit', 'HELD_IN_SIMULATION', 'RETURN_PENDING'), true);
  assert.throws(() => assertValidTransition('deposit', 'HELD_IN_SIMULATION', 'RETURNED'));
  assert.throws(() => assertValidTransition('task', 'COMPLETED', 'OPEN'));
  assert.throws(() => assertValidTransition('order', 'SETTLED', 'DISPUTED'));
});

test('JS state matrices stay in sync with the authoritative Python backend', async () => {
  const { readFileSync } = await import('node:fs');
  const { fileURLToPath } = await import('node:url');
  const pyPath = fileURLToPath(new URL('../../apps/api/app/core/state_machines.py', import.meta.url));
  const py = readFileSync(pyPath, 'utf8');
  for (const machine of ['order', 'deposit']) {
    const block = py.split(`"${machine}": {`)[1].split('\n    },')[0];
    for (const line of block.split('\n')) {
      const m = line.match(/^\s+"([A-Z_]+)": (?:\{(.*)\}|set\(\)),?$/);
      if (!m) continue;
      const pyTargets = (m[2] || '').split(',').map((x) => x.trim().replace(/"/g, '')).filter(Boolean).sort();
      const jsTargets = [...(STATE_MATRICES[machine][m[1]] || [])].sort();
      assert.deepEqual(jsTargets, pyTargets, `${machine}.${m[1]} drifted between JS and Python`);
    }
  }
});
