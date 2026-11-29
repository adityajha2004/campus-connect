import { Controller, Get, Param, Query, Req, UseGuards } from '@nestjs/common';
import { ApiBearerAuth, ApiTags } from '@nestjs/swagger';
import { AuthGuard } from '../common/auth.guard';
import { DatabaseService } from '../common/database.service';

@ApiTags('matching')
@ApiBearerAuth()
@UseGuards(AuthGuard)
@Controller('matching')
export class MatchingController {
  constructor(private readonly db: DatabaseService) {}

  @Get('feed')
  async providerFeed(@Req() req: any, @Query('sort') sort = 'recommended', @Query('limit') limit = '20') {
    const res = await this.db.query(
      `SELECT t.*, c.name AS category_name
       FROM tasks t JOIN categories c ON c.id = t.category_id
       WHERE t.status = 'OPEN' AND t.expires_at > NOW() AND t.requester_id <> $1
         AND NOT EXISTS (SELECT 1 FROM blocked_users b WHERE (b.blocker_id = $1 AND b.blocked_id = t.requester_id) OR (b.blocker_id = t.requester_id AND b.blocked_id = $1))
       ORDER BY t.created_at DESC LIMIT $2`,
      [req.user.id, Math.min(Number(limit) || 20, 100)],
    );
    return { sort, items: res.rows };
  }

  @Get('tasks/:id/providers')
  async recommendedProviders(@Req() req: any, @Param('id') taskId: string, @Query('sort') sort = 'recommended') {
    const taskRes = await this.db.query(`SELECT * FROM tasks WHERE id = $1`, [taskId]);
    const task = taskRes.rows[0];
    if (!task) return { items: [] };
    const candidates = await this.db.query(
      `SELECT p.id AS provider_id, p.display_name, p.verification_status, p.college_id, c.name AS college_name,
              p.availability_status, COALESCE(pcs.avg_rating, 0) AS category_rating,
              COALESCE(pcs.bayesian_rating, 4.2) AS bayesian_rating,
              COALESCE(pcs.review_count, 0) AS review_count,
              COALESCE(pcs.completed_order_count, 0) AS completed_count,
              COALESCE(pcs.completion_reliability, 0.8) AS completion_reliability
       FROM profiles p
       JOIN colleges c ON c.id = p.college_id
       LEFT JOIN provider_category_statistics pcs ON pcs.provider_id = p.id AND pcs.category_id = $2
       WHERE p.id <> $1 AND p.is_active = TRUE AND p.marketplace_restricted = FALSE AND p.verification_status = 'VERIFIED'
       ORDER BY COALESCE(pcs.bayesian_rating, 4.2) DESC LIMIT 30`,
      [task.requester_id, task.category_id],
    );
    return { taskId, sort, items: candidates.rows };
  }
}
