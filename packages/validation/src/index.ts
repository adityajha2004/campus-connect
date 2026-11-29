import { z } from 'zod';

export const registerSchema = z.object({
  email: z.string().email(),
  password: z.string().min(8).max(128),
  displayName: z.string().min(2).max(80),
  collegeId: z.string().uuid(),
  department: z.string().max(80).optional(),
  graduationYear: z.number().int().min(2024).max(2035).optional(),
  inviteCode: z.string().min(4).max(64).optional(),
});

export const loginSchema = z.object({
  email: z.string().email(),
  password: z.string().min(1),
});

export const createTaskSchema = z.object({
  categoryId: z.string().uuid(),
  title: z.string().min(5).max(140),
  description: z.string().min(10).max(2000),
  requiredSkills: z.array(z.string().min(1).max(40)).max(15).default([]),
  initialPricePaise: z.number().int().min(2000).max(5000000),
  preferredStartAt: z.string().datetime(),
  estimatedDurationMinutes: z.number().int().min(15).max(480),
  completionDeadlineAt: z.string().datetime(),
  expiresAt: z.string().datetime().optional(),
  serviceMode: z.enum(['REMOTE', 'ON_CAMPUS_SYNTHETIC', 'HYBRID']).default('REMOTE'),
  visibilityScope: z
    .enum(['SAME_COLLEGE', 'SELECTED_COLLEGES', 'CITY_WIDE', 'ALL_SUPPORTED_COLLEGES'])
    .default('SAME_COLLEGE'),
  selectedCollegeIds: z.array(z.string().uuid()).optional(),
  categoryFields: z.record(z.unknown()).default({}),
});

export const increasePriceSchema = z.object({
  newPricePaise: z.number().int().min(2000).max(5000000),
  expectedPriceVersion: z.number().int().min(1),
});

export const acceptTaskSchema = z.object({
  expectedPriceVersion: z.number().int().min(1),
  idempotencyKey: z.string().min(8).max(128),
});

export const commitmentSchema = z.object({
  idempotencyKey: z.string().min(8).max(128),
  acceptedTerms: z.literal(true),
});

export const submitCompletionSchema = z.object({
  completionNotes: z.string().min(5).max(1500),
  evidenceSummary: z.string().max(1000).optional(),
});

export const createReviewSchema = z.object({
  orderId: z.string().uuid(),
  rating: z.number().int().min(1).max(5),
  comment: z.string().max(1000).optional(),
});

export const createDisputeSchema = z.object({
  reason: z.string().min(10).max(1500),
  evidenceSummary: z.string().max(1500).optional(),
});

export const resolveDisputeSchema = z.object({
  outcome: z.enum(['RESOLVED_PROVIDER_DEFAULT', 'RESOLVED_SUCCESS', 'RESOLVED_NO_FAULT']),
  resolutionReason: z.string().min(10).max(1500),
  idempotencyKey: z.string().min(8).max(128),
});

export const sendMessageSchema = z.object({
  clientMessageId: z.string().min(8).max(128),
  body: z.string().min(1).max(2000),
});
