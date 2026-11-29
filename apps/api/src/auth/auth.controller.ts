import { Body, Controller, Post, UnauthorizedException, BadRequestException } from '@nestjs/common';
import { ApiTags } from '@nestjs/swagger';
import * as crypto from 'crypto';
import * as jwt from 'jsonwebtoken';
import { DatabaseService } from '../common/database.service';
import { registerSchema, loginSchema } from '@campus-connect/validation';
import { FINANCIAL_POLICY_DEFAULTS } from '@campus-connect/config';

@ApiTags('auth')
@Controller('auth')
export class AuthController {
  constructor(private readonly db: DatabaseService) {}

  @Post('register')
  async register(@Body() body: unknown) {
    const parsed = registerSchema.safeParse(body);
    if (!parsed.success) throw new BadRequestException(parsed.error.flatten());
    const data = parsed.data;
    const demoInvite = process.env.DEMO_INVITE_CODE || 'FOUNDERS-2026';
    if (process.env.DEMO_MODE === 'true' && data.inviteCode && data.inviteCode !== demoInvite) {
      throw new UnauthorizedException('Invalid demonstration invite code');
    }
    const userId = crypto.randomUUID();
    return this.db.withTransaction(async (client) => {
      await client.query(
        `INSERT INTO profiles (id, email, display_name, college_id, department, graduation_year)
         VALUES ($1, $2, $3, $4, $5, $6)`,
        [userId, data.email.toLowerCase(), data.displayName, data.collegeId, data.department ?? null, data.graduationYear ?? null],
      );
      await client.query(`INSERT INTO user_preferences (user_id) VALUES ($1)`, [userId]);
      await client.query(`INSERT INTO provider_reputation_statistics (provider_id) VALUES ($1)`, [userId]);
      const acctRes = await client.query(
        `INSERT INTO simulated_accounts (account_code, owner_user_id, account_type, is_simulated)
         VALUES ($1, $2, 'USER_AVAILABLE', TRUE) RETURNING id`,
        [`USER:${userId}:AVAILABLE`, userId],
      );
      await client.query(
        `INSERT INTO simulated_account_balances (account_id, balance_paise) VALUES ($1, $2)`,
        [acctRes.rows[0].id, FINANCIAL_POLICY_DEFAULTS.initialDemoCreditPaise],
      );
      const token = jwt.sign(
        { sub: userId, email: data.email.toLowerCase(), role: 'STUDENT', college_id: data.collegeId, verification_status: 'UNVERIFIED' },
        process.env.SUPABASE_JWT_SECRET || process.env.JWT_SECRET || 'dev-secret',
        { expiresIn: '7d' },
      );
      return { userId, token, verificationStatus: 'UNVERIFIED', simulatedCreditPaise: FINANCIAL_POLICY_DEFAULTS.initialDemoCreditPaise };
    });
  }

  @Post('login')
  async login(@Body() body: unknown) {
    const parsed = loginSchema.safeParse(body);
    if (!parsed.success) throw new BadRequestException(parsed.error.flatten());
    const res = await this.db.query(
      `SELECT id, email, role, college_id, verification_status FROM profiles WHERE email = $1 AND is_active = TRUE`,
      [parsed.data.email.toLowerCase()],
    );
    if (res.rowCount === 0) throw new UnauthorizedException('Invalid credentials');
    const u = res.rows[0];
    const token = jwt.sign(
      { sub: u.id, email: u.email, role: u.role, college_id: u.college_id, verification_status: u.verification_status },
      process.env.SUPABASE_JWT_SECRET || process.env.JWT_SECRET || 'dev-secret',
      { expiresIn: '7d' },
    );
    return { userId: u.id, token, role: u.role, verificationStatus: u.verification_status };
  }
}
