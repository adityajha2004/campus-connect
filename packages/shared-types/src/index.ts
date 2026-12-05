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
  isActive: boolean;
  approvedDomains: string[];
  syntheticZones: Array<{ code: string; name: string; lat: number; lng: number }>;
}

export interface AvailabilityWindow {
  id: string;
  startAt: string;
  endAt: string;
  isRecurring: boolean;
}

export interface CurrentUser {
  id: string;
  email: string;
  displayName: string;
  avatarUrl: string | null;
  bio: string | null;
  emailVerified: boolean;
  collegeId: string;
  collegeName: string | null;
  collegeCity: string | null;
  collegeZones: Array<{ code: string; name: string; lat: number; lng: number }>;
  department: string | null;
  graduationYear: number | null;
  role: UserRole;
  verificationStatus: VerificationStatus;
  availabilityStatus: AvailabilityStatus;
  maxConcurrentCommitments: number;
  syntheticZoneCode: string | null;
  skills: string[];
  categoryIds: string[];
  preferredServiceModes: ServiceMode[];
  minPreferredPricePaise: number;
  maxDiscoveryRadiusKm: number;
  availabilityWindows: AvailabilityWindow[];
  presence: { isOptIn: boolean; isOnline: boolean; lastSeenAt: string | null; expiresAt: string | null };
  simulatedBalancePaise: number;
  overallRating: number;
  overallReviewCount: number;
  completedOrdersCount: number;
  isActive: boolean;
  marketplaceRestricted: boolean;
  createdAt: string;
  capabilities: { syntheticVerification: boolean; demoMode: boolean };
}

/** Backwards-compatible alias. */
export type StudentProfile = CurrentUser;

export interface PublicProfile {
  id: string;
  displayName: string;
  avatarUrl: string | null;
  bio: string | null;
  memberSince: string;
  collegeId: string;
  collegeName: string;
  department: string | null;
  graduationYear: number | null;
  verificationStatus: VerificationStatus;
  availabilityStatus: AvailabilityStatus;
  skills: string[];
  overallRating: number;
  overallReviewCount: number;
  completedOrdersCount: number;
}

export interface CategoryField {
  key: string;
  label: string;
  fieldType: 'TEXT' | 'NUMBER' | 'SELECT' | 'BOOLEAN';
  required: boolean;
  options: string[];
}

export interface ServiceCategory {
  id: string;
  slug: string;
  name: string;
  description: string;
  supportsRemote: boolean;
  isActive: boolean;
  fields: CategoryField[];
}

export interface TaskPhoto {
  id: string;
  url: string;
  contentType: string;
  sizeBytes: number;
  createdAt: string;
}

export interface ServiceTask {
  id: string;
  requesterId: string;
  requesterName: string | null;
  requesterAvatarUrl: string | null;
  requesterRating: number | null;
  requesterVerified: boolean | null;
  categoryId: string;
  categoryName: string | null;
  categorySlug: string | null;
  collegeId: string;
  collegeName: string | null;
  title: string;
  description: string;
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
  selectedCollegeIds: string[];
  syntheticZoneCode: string | null;
  categoryFields: Record<string, unknown>;
  status: TaskStatus;
  requiredSkills: string[];
  photos: TaskPhoto[];
  coverPhotoUrl: string | null;
  createdAt: string;
  updatedAt: string;
  // Feed-only
  matchScore?: number;
  searchRank?: number | null;
  distanceKm?: number | null;
  discoveryTier?: string;
  // Detail-only
  estimatedDepositPaise?: number;
  estimatedCommissionPaise?: number;
  // My-tasks only
  invitationCount?: number;
}

export type FeedSort =
  | 'recommended'
  | 'relevance'
  | 'newest'
  | 'highest_price'
  | 'lowest_price'
  | 'ending_soon'
  | 'starting_soon'
  | 'nearest';

export interface FeedResponse {
  sort: FeedSort;
  query: string | null;
  items: ServiceTask[];
  nextCursor: string | null;
  totalEligible: number;
  truncated: boolean;
  facets?: {
    categories: Array<{ categoryId: string; categoryName: string; count: number }>;
    minPricePaise: number | null;
    maxPricePaise: number | null;
  };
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
  avatarUrl: string | null;
  verificationStatus: VerificationStatus;
  collegeId: string;
  collegeName: string;
  categoryId: string;
  categoryRating: number;
  bayesianRating: number;
  categoryReviewCount: number;
  categoryCompletedCount: number;
  skills: string[];
  availabilityStatus: AvailabilityStatus;
  proximityBand: string;
  syntheticDistanceKm: number | null;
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

export interface Settlement {
  id: string;
  orderId: string;
  outcome: string;
  providerServiceEarningsPaise: number;
  providerDepositReturnedPaise: number;
  requesterRefundPaise: number;
  requesterCompensationPaise: number;
  platformSuccessAllocationPaise: number;
  platformDefaultAllocationPaise: number;
  transactionGroupId: string;
  createdAt: string;
}

export interface Order {
  id: string;
  taskId: string;
  requesterId: string;
  providerId: string;
  requesterName: string | null;
  providerName: string | null;
  requesterAvatarUrl: string | null;
  providerAvatarUrl: string | null;
  categoryId: string;
  categoryName: string | null;
  status: OrderStatus;
  serviceTitle: string | null;
  acceptedPricePaise: number | null;
  depositAmountPaise: number | null;
  paymentStatus: PaymentStatus | null;
  depositStatus: DepositStatus | null;
  conversationId: string | null;
  hasReview: boolean;
  viewerRole?: 'REQUESTER' | 'PROVIDER' | 'ADMIN';
  reservationExpiresAt: string;
  scheduledStartAt: string;
  scheduledEndAt: string;
  startedAt: string | null;
  completionSubmittedAt: string | null;
  completionNotes: string | null;
  completionReviewDeadlineAt: string | null;
  completedAt: string | null;
  settledAt: string | null;
  cancellationReason: string | null;
  createdAt: string;
  updatedAt: string | null;
}

export interface OrderDetail extends Order {
  terms: OrderTermsSnapshot | null;
  settlement: Settlement | null;
  payment: { id: string; status: PaymentStatus; amountPaise: number; feePaise: number; confirmedAt: string | null } | null;
  deposit: {
    id: string;
    status: DepositStatus;
    amountPaise: number;
    depositBps: number;
    confirmedAt: string | null;
    resolvedAt: string | null;
  } | null;
  dispute: { id: string; status: DisputeStatus; reason: string; createdAt: string } | null;
  history: Array<{ fromStatus: string | null; toStatus: string; reason: string | null; createdAt: string }>;
}

export interface FinancialSummary {
  orderId: string;
  isSimulated: true;
  orderStatus: OrderStatus;
  paymentStatus: PaymentStatus | null;
  depositStatus: DepositStatus | null;
  acceptedPricePaise: number;
  providerDepositPaise: number;
  successCommissionPaise: number;
  expectedCommitmentsPaise: number;
  totalCommittedPaise: number;
  actualCommittedPaise: number;
  outcome: string;
  providerServiceEarningsPaise: number;
  providerDepositReturnedPaise: number;
  providerTotalPayoutPaise: number;
  requesterRefundPaise: number;
  requesterCompensationPaise: number;
  platformSuccessAllocationPaise: number;
  platformDefaultAllocationPaise: number;
  releasedBeforeSettlementPaise: number;
  remainingHeldPaise: number;
  conservationVerified: boolean;
}

export interface LedgerTransactionItem {
  id: string;
  transactionGroupId: string;
  orderId: string | null;
  entryType: 'DEBIT' | 'CREDIT';
  amountPaise: number;
  transactionType: string;
  description: string;
  policyVersion: string;
  createdAt: string;
}

export interface Conversation {
  id: string;
  orderId: string;
  orderStatus: OrderStatus;
  serviceTitle: string;
  otherUserId: string;
  otherUserName: string;
  otherUserAvatarUrl: string | null;
  unreadCount?: number;
  lastMessageBody?: string | null;
  lastMessageAt?: string | null;
  lastMessageSenderId?: string | null;
  createdAt?: string;
}

export interface ChatMessage {
  id: string;
  conversationId: string;
  senderId: string;
  senderName?: string;
  clientMessageId: string;
  body: string;
  createdAt: string;
  /** Client-only optimistic state */
  pending?: boolean;
  failed?: boolean;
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

export interface NotificationPreferences {
  inAppEnabled: boolean;
  pushEnabled: boolean;
  mutedEventTypes: string[];
}

export interface ReputationResponse {
  overall: {
    providerId: string;
    overallAvgRating: number;
    overallReviewCount: number;
    totalCompletedOrders: number;
    totalConfirmedDefaults: number;
    overallReliability: number;
  } | null;
  categories: Array<{
    categoryId: string;
    categoryName: string;
    categorySlug: string;
    avgRating: number;
    bayesianRating: number;
    reviewCount: number;
    completedOrderCount: number;
    confirmedDefaultCount: number;
    disputeCount: number;
    completionReliability: number;
    responseReliability: number;
  }>;
  reviews: Array<{
    id: string;
    orderId: string;
    categoryId: string;
    categoryName: string;
    rating: number;
    comment: string | null;
    reviewerName: string;
    createdAt: string;
  }>;
}

export interface RealtimeOutboxEvent {
  id: string;
  sequenceNo: number;
  eventType: string;
  aggregateType: string;
  aggregateId: string;
  payload: Record<string, unknown>;
  createdAt: string;
}

export interface AuthSessionResponse {
  userId: string;
  token: string;
  accessToken: string;
  refreshToken: string;
  role: UserRole;
  verificationStatus?: VerificationStatus;
}

export interface Paginated<T> {
  items: T[];
  nextCursor?: string | null;
}
