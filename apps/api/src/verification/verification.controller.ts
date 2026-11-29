import { Body, Controller, ForbiddenException, Get, Post, Req, UseGuards } from '@nestjs/common';
import { ApiBearerAuth, ApiTags } from '@nestjs/swagger';
import { AuthGuard } from '../common/auth.guard';
import { DatabaseService } from '../common/database.service';

@ApiTags('verification')
@ApiBearerAuth()
@UseGuards(AuthGuard)
@Controller('verification')
export class VerificationController {
  constructor(private readonly db: DatabaseService) {}

  @Get('status')
  async status(@Req() req: any) {
    const res = await this.db.query(`SELECT verification_status FROM profiles WHERE id = $1`, [req.user.id]);
    const history = await this.db.query(
      `SELECT id, method, status, reason, created_at FROM student_verifications WHERE user_id = $1 ORDER BY created_at DESC LIMIT 5`,
      [req.user.id],
    );
    return { status: res.rows[0]?.verification_status || 'UNVERIFIED', history: history.rows };
  }

  @Post('submit')
  async submit(@Req() req: any, @Body() body: { method: string; institutionalEmail?: string; inviteCode?: string }) {
    const isDemoAllowed = process.env.DEMO_MODE === 'true' && process.env.ALLOW_SYNTHETIC_VERIFICATION === 'true';
    let nextStatus = 'PENDING';
    if (body.method === 'DEMO_SYNTHETIC') {
      if (!isDemoAllowed) throw new ForbiddenException('Synthetic demo verification is disabled outside demo mode');
      nextStatus = 'VERIFIED';
    }
    await this.db.withTransaction(async (client) => {
      await client.query(
        `INSERT INTO student_verifications (user_id, method, status, institutional_email) VALUES ($1, $2, $3, $4)`,
        [req.user.id, body.method || 'INSTITUTIONAL_EMAIL', nextStatus, body.institutionalEmail ?? null],
      );
      await client.query(`UPDATE profiles SET verification_status = $2, updated_at = NOW() WHERE id = $1`, [req.user.id, nextStatus]);
    });
    return { status: nextStatus, method: body.method };
  }
}
