import { Body, Controller, ForbiddenException, Get, Param, Post, Req, UseGuards } from '@nestjs/common';
import { ApiBearerAuth, ApiTags } from '@nestjs/swagger';
import { AuthGuard } from '../common/auth.guard';
import { DatabaseService } from '../common/database.service';

@ApiTags('reviews')
@ApiBearerAuth()
@UseGuards(AuthGuard)
@Controller('reviews')
export class ReviewsController {
  constructor(private readonly db: DatabaseService) {}

  @Post()
  async create(@Req() req: any, @Body() body: { orderId: string; rating: number; comment?: string }) {
    const orderRes = await this.db.query(`SELECT * FROM orders WHERE id = $1`, [body.orderId]);
    const order = orderRes.rows[0];
    if (!order || order.requester_id !== req.user.id || order.status !== 'SETTLED') {
      throw new ForbiddenException('Review allowed only by requester on settled orders');
    }
    const rev = await this.db.query(
      `INSERT INTO reviews (order_id, reviewer_id, reviewed_user_id, category_id, rating, comment)
       VALUES ($1,$2,$3,$4,$5,$6) RETURNING *`,
      [order.id, req.user.id, order.provider_id, order.category_id, body.rating, body.comment ?? null],
    );
    return rev.rows[0];
  }

  @Get('users/:id')
  async userReviews(@Param('id') userId: string) {
    const res = await this.db.query(`SELECT * FROM reviews WHERE reviewed_user_id = $1 ORDER BY created_at DESC`, [userId]);
    return { items: res.rows };
  }
}
