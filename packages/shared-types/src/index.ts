export type UserRole = 'STUDENT' | 'ADMIN';

export type VerificationStatus = 'UNVERIFIED' | 'PENDING' | 'VERIFIED' | 'REJECTED' | 'EXPIRED';

export type AvailabilityStatus = 'AVAILABLE' | 'BUSY' | 'UNAVAILABLE' | 'REMOTE_ONLY';

export type ServiceMode = 'REMOTE' | 'ON_CAMPUS_SYNTHETIC' | 'HYBRID';

export type VisibilityScope =
  | 'SAME_COLLEGE'
  | 'SELECTED_COLLEGES'
  | 'CITY_WIDE'
  | 'ALL_SUPPORTED_COLLEGES';

export type TaskStatus =
  | 'DRAFT'
  | 'OPEN'
  | 'RESERVED'
  | 'BOOKED'
  | 'COMPLETED'
  | 'CANCELLED'
  | 'EXPIRED';

export type OrderStatus =
  | 'RESERVED'
  | 'AWAITING_COMMITMENTS'
  | 'CONFIRMED'
  | 'IN_PROGRESS'
  | 'COMPLETION_SUBMITTED'
  | 'DISPUTED'
  | 'COMPLETED'
  | 'SETTLEMENT_PENDING'
  | 'SETTLED'
  | 'CANCELLED'
  | 'EXPIRED'
  | 'REFUNDED';

export type PaymentStatus = 'PENDING' | 'CONFIRMED' | 'FAILED' | 'RELEASED' | 'REFUNDED';

export type DepositStatus =
  | 'NOT_REQUIRED'
  | 'PENDING'
  | 'CONFIRMED'
  | 'HELD_IN_SIMULATION'
  | 'RETURN_PENDING'
  | 'RETURNED'
  | 'FORFEITURE_PENDING'
  | 'FORFEITED'
  | 'DISPUTED'
  | 'RELEASED';

export type DisputeStatus =
  | 'OPEN'
  | 'UNDER_REVIEW'
  | 'AWAITING_INFORMATION'
  | 'RESOLVED_PROVIDER_DEFAULT'
  | 'RESOLVED_SUCCESS'
  | 'RESOLVED_NO_FAULT'
  | 'CLOSED';

export interface College {
  id: string;
  name: string;
  shortName: string;
  city: string;
  state: string;
  approvedDomains: string[];
  isActive: boolean;
  syntheticZones: Array<{ code: string; name: string; lat: number; lng: number }>;
}

export interface StudentProfile {
  id: string;
  displayName: string;
  collegeId: string;
  collegeName?: string;
  department?: string | null;
  graduationYear?: number | null;
  role: UserRole;
  verificationStatus: VerificationStatus;
  availabilityStatus: AvailabilityStatus;
  skills: string[];
  categoryIds: string[];
  syntheticZoneCode?: string | null;
  overallRating: number;
  overallReviewCount: number;
  completedOrdersCount: number;
}

export interface ServiceCategory {
  id: string;
  slug: string;
  name: string;
  description: string;
  supportsRemote: boolean;
  isActive: boolean;
  fields: Array<{
    key: string;
    label: string;
    fieldType: 'TEXT' | 'NUMBER' | 'SELECT' | 'BOOLEAN';
    required: boolean;
    options?: string[];
  }>;
}

export interface ServiceTask {
  id: string;
  requesterId: string;
  categoryId: string;
  title: string;
  description: string;
  requiredSkills: string[];
  initialPricePaise: number;
  currentPricePaise: number;
  currency: 'INR';
  priceVersion: number;
  preferredStartAt: string;
  estimatedDurationMinutes: number;
  completionDeadlineAt: string;
  expiresAt: string;
  serviceMode: ServiceMode;
  visibilityScope: VisibilityScope;
  collegeId: string;
  selectedCollegeIds?: string[];
  categoryFields: Record<string, unknown>;
  status: TaskStatus;
  createdAt: string;
  updatedAt: string;
}

export interface PriceRevision {
  id: string;
  taskId: string;
  previousPricePaise: number;
  newPricePaise: number;
  revisionNumber: number;
  authorId: string;
  createdAt: string;
}

export interface RecommendedProvider {
  providerId: string;
  displayName: string;
  verificationStatus: VerificationStatus;
  collegeId: string;
  collegeName: string;
  categoryId: string;
  categoryRating: number;
  categoryReviewCount: number;
  categoryCompletedCount: number;
  skills: string[];
  availabilityStatus: AvailabilityStatus;
  proximityBand: string;
  completionReliability: number;
  matchScore: number;
  featureBreakdown: Record<string, number>;
}

export interface OrderTermsSnapshot {
  acceptedPricePaise: number;
  depositBps: number;
  depositAmountPaise: number;
  successCommissionBps: number;
  successCommissionPaise: number;
  compensationBps: number;
  financialPolicyVersion: string;
  serviceTitle: string;
  serviceDescription: string;
  completionDeadlineAt: string;
}

export interface Order {
  id: string;
  taskId: string;
  requesterId: string;
  providerId: string;
  categoryId: string;
  status: OrderStatus;
  paymentStatus: PaymentStatus;
  depositStatus: DepositStatus;
  terms: OrderTermsSnapshot;
  reservationExpiresAt: string;
  startedAt?: string | null;
  completionSubmittedAt?: string | null;
  completionNotes?: string | null;
  completedAt?: string | null;
  settledAt?: string | null;
  createdAt: string;
}

export interface FinancialSummary {
  orderId: string;
  isSimulated: true;
  acceptedPricePaise: number;
  providerDepositPaise: number;
  successCommissionPaise: number;
  totalCommittedPaise: number;
  requesterRefundPaise: number;
  requesterCompensationPaise: number;
  providerServiceEarningsPaise: number;
  providerDepositReturnedPaise: number;
  providerTotalPayoutPaise: number;
  platformSuccessAllocationPaise: number;
  platformDefaultAllocationPaise: number;
  remainingHeldPaise: number;
  conservationVerified: boolean;
}

export interface LedgerEntry {
  id: string;
  transactionGroupId: string;
  orderId?: string | null;
  accountCode: string;
  userId?: string | null;
  entryType: 'DEBIT' | 'CREDIT';
  amountPaise: number;
  transactionType: string;
  policyVersion: string;
  createdAt: string;
}

export interface ChatMessage {
  id: string;
  conversationId: string;
  senderId: string;
  clientMessageId: string;
  body: string;
  createdAt: string;
}

export interface NotificationItem {
  id: string;
  userId: string;
  eventType: string;
  title: string;
  body: string;
  payload: Record<string, unknown>;
  isRead: boolean;
  createdAt: string;
}
