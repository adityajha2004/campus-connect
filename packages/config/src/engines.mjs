/**
 * Deterministic Core Engines (Pure ESM — executable in Node.js 18+ without build step)
 * Covers: Financial Settlement & Conservation (integer paise / basis points),
 * Bayesian Category Reputation, Smoothed Completion Reliability, Synthetic Proximity,
 * Interval-Overlap Availability, 5-Stage Matching Scoring, and State Machines.
 */

export const BPS_DENOMINATOR = 10000;

/**
 * Deterministic half-up integer rounding in paise:
 * roundHalfUpBps(amountPaise, bps) = floor((amountPaise * bps + 5000) / 10000)
 * Never uses floating-point arithmetic.
 */
export function roundHalfUpBps(amountPaise, bps) {
  if (!Number.isInteger(amountPaise) || amountPaise < 0) {
    throw new Error(`Invalid integer paise amount: ${amountPaise}`);
  }
  if (!Number.isInteger(bps) || bps < 0 || bps > BPS_DENOMINATOR) {
    throw new Error(`Invalid basis points: ${bps}`);
  }
  const bigAmt = BigInt(amountPaise);
  const bigBps = BigInt(bps);
  return Number((bigAmt * bigBps + 5000n) / 10000n);
}

export function calculateCommitments(acceptedPricePaise, policy) {
  const depositPaise = roundHalfUpBps(acceptedPricePaise, policy.providerDepositBps);
  const commissionPaise = roundHalfUpBps(acceptedPricePaise, policy.successCommissionBps);
  const requesterCommitPaise = acceptedPricePaise + commissionPaise;
  const totalCommittedPaise = requesterCommitPaise + depositPaise;
  return {
    acceptedPricePaise,
    depositPaise,
    commissionPaise,
    requesterCommitPaise,
    totalCommittedPaise,
  };
}

/**
 * Computes exact settlement allocation across all 6 scenarios and verifies
 * the financial conservation invariant in integer paise.
 */
export function computeSettlement(outcome, acceptedPricePaise, policy) {
  const { depositPaise, commissionPaise, totalCommittedPaise } = calculateCommitments(
    acceptedPricePaise,
    policy,
  );

  let providerServiceEarningsPaise = 0;
  let providerDepositReturnedPaise = 0;
  let requesterRefundPaise = 0;
  let requesterCompensationPaise = 0;
  let platformSuccessAllocationPaise = 0;
  let platformDefaultAllocationPaise = 0;
  let remainingHeldPaise = 0;

  switch (outcome) {
    case 'SUCCESSFUL_COMPLETION':
      providerServiceEarningsPaise = acceptedPricePaise;
      providerDepositReturnedPaise = depositPaise;
      platformSuccessAllocationPaise = commissionPaise;
      break;

    case 'PROVIDER_DEFAULT': {
      requesterRefundPaise = acceptedPricePaise + commissionPaise;
      requesterCompensationPaise = roundHalfUpBps(depositPaise, policy.requesterCompensationBps);
      platformDefaultAllocationPaise = depositPaise - requesterCompensationPaise;
      break;
    }

    case 'NO_FAULT_CANCELLATION':
    case 'REQUESTER_CANCELLATION':
    case 'RESERVATION_EXPIRED':
      requesterRefundPaise = acceptedPricePaise + commissionPaise;
      providerDepositReturnedPaise = depositPaise;
      break;

    case 'DISPUTE_FROZEN':
      remainingHeldPaise = totalCommittedPaise;
      break;

    default:
      throw new Error(`Unsupported settlement outcome: ${outcome}`);
  }

  const providerTotalPayoutPaise = providerServiceEarningsPaise + providerDepositReturnedPaise;
  const totalRefundedPaise = requesterRefundPaise + requesterCompensationPaise;
  const totalPlatformAllocationPaise =
    platformSuccessAllocationPaise + platformDefaultAllocationPaise;

  const distributedTotal =
    totalRefundedPaise +
    providerTotalPayoutPaise +
    totalPlatformAllocationPaise +
    remainingHeldPaise;

  const conservationVerified = distributedTotal === totalCommittedPaise;
  if (!conservationVerified) {
    throw new Error(
      `Financial conservation violated: committed=${totalCommittedPaise}, distributed=${distributedTotal}`,
    );
  }

  return {
    outcome,
    acceptedPricePaise,
    depositPaise,
    commissionPaise,
    totalCommittedPaise,
    providerServiceEarningsPaise,
    providerDepositReturnedPaise,
    providerTotalPayoutPaise,
    requesterRefundPaise,
    requesterCompensationPaise,
    platformSuccessAllocationPaise,
    platformDefaultAllocationPaise,
    remainingHeldPaise,
    conservationVerified,
  };
}

/**
 * Bayesian weighted category rating: (v * R + m * C) / (v + m)
 */
export function computeBayesianRating(reviewCount, avgRating, priorWeightM = 5, globalMeanC = 4.2) {
  if (reviewCount <= 0) return globalMeanC;
  return (reviewCount * avgRating + priorWeightM * globalMeanC) / (reviewCount + priorWeightM);
}

/**
 * Smoothed completion reliability: (s + alpha) / (s + d + alpha + beta)
 */
export function computeCompletionReliability(
  successfulOrders,
  confirmedDefaults,
  alpha = 4,
  beta = 1,
) {
  return (successfulOrders + alpha) / (successfulOrders + confirmedDefaults + alpha + beta);
}

/**
 * Haversine distance in km for synthetic campus-zone coordinates
 */
export function haversineKm(lat1, lng1, lat2, lng2) {
  const toRad = (deg) => (deg * Math.PI) / 180;
  const R = 6371;
  const dLat = toRad(lat2 - lat1);
  const dLng = toRad(lng2 - lng1);
  const a =
    Math.sin(dLat / 2) ** 2 +
    Math.cos(toRad(lat1)) * Math.cos(toRad(lat2)) * Math.sin(dLng / 2) ** 2;
  return 2 * R * Math.atan2(Math.sqrt(a), Math.sqrt(1 - a));
}

export function computeProximityScore(distanceKm, distanceScaleKm = 2.5) {
  if (distanceKm == null || Number.isNaN(distanceKm)) return 0.5;
  return Math.exp(-Math.max(0, distanceKm) / distanceScaleKm);
}

export function getProximityBand(distanceKm, sameZone = false, sameCollege = false) {
  if (sameZone || distanceKm <= 0.35) return 'Same Campus Zone (<350m)';
  if (sameCollege || distanceKm <= 1.5) return 'Same Campus (<1.5 km)';
  if (distanceKm <= 5.0) return 'Nearby College Zone (<5 km)';
  return 'Cross-College / Remote';
}

/**
 * Interval overlap detection for scheduling conflicts
 */
export function intervalsOverlap(startA, endA, startB, endB) {
  const a1 = new Date(startA).getTime();
  const a2 = new Date(endA).getTime();
  const b1 = new Date(startB).getTime();
  const b2 = new Date(endB).getTime();
  return a1 < b2 && b1 < a2;
}

/**
 * Stage B & C: Deterministic provider scoring with proportional weight
 * redistribution for REMOTE services and neutral fallback (0.5) for missing optional signals.
 */
export function scoreProviderForTask(features, serviceMode = 'REMOTE') {
  const baseWeights = {
    categoryReputation: 0.25,
    proximityRelevance: 0.20,
    availabilityCompatibility: 0.20,
    skillRelevance: 0.15,
    completionReliability: 0.15,
    responseReliability: 0.05,
  };

  let weights = { ...baseWeights };
  if (serviceMode === 'REMOTE') {
    const proxWeight = weights.proximityRelevance;
    weights.proximityRelevance = 0;
    const remainingSum = 1 - proxWeight;
    for (const k of Object.keys(weights)) {
      if (k !== 'proximityRelevance') {
        weights[k] = weights[k] / remainingSum;
      }
    }
  }

  let total = 0;
  for (const [key, w] of Object.entries(weights)) {
    const val = features[key] == null ? 0.5 : Math.max(0, Math.min(1, features[key]));
    total += w * val;
  }
  return Number(total.toFixed(6));
}

export function scoreTaskForProvider(features, serviceMode = 'REMOTE') {
  const baseWeights = {
    categoryRelevance: 0.25,
    skillRelevance: 0.20,
    availabilityCompatibility: 0.20,
    proximityRelevance: 0.15,
    requestFreshness: 0.10,
    pricePreferenceCompatibility: 0.10,
  };

  let weights = { ...baseWeights };
  if (serviceMode === 'REMOTE') {
    const proxWeight = weights.proximityRelevance;
    weights.proximityRelevance = 0;
    const remainingSum = 1 - proxWeight;
    for (const k of Object.keys(weights)) {
      if (k !== 'proximityRelevance') {
        weights[k] = weights[k] / remainingSum;
      }
    }
  }

  let total = 0;
  for (const [key, w] of Object.entries(weights)) {
    const val = features[key] == null ? 0.5 : Math.max(0, Math.min(1, features[key]));
    total += w * val;
  }
  return Number(total.toFixed(6));
}

export const STATE_MATRICES = {
  task: {
    DRAFT: ['OPEN', 'CANCELLED'],
    OPEN: ['RESERVED', 'CANCELLED', 'EXPIRED'],
    RESERVED: ['BOOKED', 'OPEN', 'EXPIRED', 'CANCELLED'],
    BOOKED: ['COMPLETED', 'CANCELLED'],
    COMPLETED: [],
    CANCELLED: [],
    EXPIRED: [],
  },
  order: {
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
  },
  deposit: {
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
  },
};

export function assertValidTransition(machineName, fromState, toState) {
  const matrix = STATE_MATRICES[machineName];
  if (!matrix || !matrix[fromState] || !matrix[fromState].includes(toState)) {
    throw new Error(`Invalid ${machineName} transition: ${fromState} -> ${toState}`);
  }
  return true;
}
