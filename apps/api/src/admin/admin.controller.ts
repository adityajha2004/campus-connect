import { Body, Controller, Get, Param, Post, Req, UseGuards } from '@nestjs/common';
import { ApiBearerAuth, ApiTags } from '@nestjs/swagger';
import { AdminGuard, AuthGuard } from '../common/auth.guard';
import { DatabaseService } from '../common/database.service';

@ApiTags('admin')
@ApiBearerAuth()
@UseGuards(AuthGuard, AdminGuard)
@Controller('admin')
export class AdminController {
  constructor(private readonly db: DatabaseService) {}

  @Get('metrics')
  async metrics() {
    const users = await this.db.query(`SELECT COUNT(*) AS total, COUNT(*) FILTER (WHERE verification_status = 'VERIFIED') AS verified FROM profiles`);
    const tasks = await this.db.query(`SELECT COUNT(*) FILTER (WHERE status = 'OPEN') AS active FROM tasks`);
    const orders = await this.db.query(`SELECT COUNT(*) AS total, COUNT(*) FILTER (WHERE status = 'SETTLED') AS completed FROM orders`);
    const ledger = await this.db.query(
      `SELECT COALESCE(SUM(CASE WHEN entry_type='DEBIT' THEN amount_paise ELSE 0 END),0) AS debits,
              COALESCE(SUM(CASE WHEN entry_type='CREDIT' THEN amount_paise ELSE 0 END),0) AS credits
       FROM ledger_entries`,
    );
    return {
      totalUsers: Number(users.rows[0].total),
      verifiedUsers: Number(users.rows[0].verified),
      activeRequests: Number(tasks.rows[0].active),
      totalOrders: Number(orders.rows[0].total),
      completedServices: Number(orders.rows[0].completed),
      ledgerBalanced: ledger.rows[0].debits === ledger.rows[0].credits,
      totalDebitsPaise: Number(ledger.rows[0].debits),
      totalCreditsPaise: Number(ledger.rows[0].credits),
    };
  }

  @Post('verifications/:userId/decision')
  async decideVerification(@Req() req: any, @Param('userId') userId: string, @Body() body: { status: 'VERIFIED' | 'REJECTED'; reason?: string }) {
    await this.db.query(`UPDATE profiles SET verification_status = $2, updated_at = NOW() WHERE id = $1`, [userId, body.status]);
    await this.db.query(
      `INSERT INTO audit_logs (actor_id, action, entity_type, entity_id, metadata) VALUES ($1,'VERIFICATION_DECISION','PROFILE',$2,$3)`,
      [req.user.id, userId, JSON.stringify(body)],
    );
    return { userId, status: body.status };
  }
}
