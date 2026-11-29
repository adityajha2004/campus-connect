import { Body, Controller, ForbiddenException, Get, NotFoundException, Param, Post, Req, UseGuards } from '@nestjs/common';
import { ApiBearerAuth, ApiTags } from '@nestjs/swagger';
import { AuthGuard } from '../common/auth.guard';
import { DatabaseService } from '../common/database.service';

@ApiTags('orders')
@ApiBearerAuth()
@UseGuards(AuthGuard)
@Controller('orders')
export class OrdersController {
  constructor(private readonly db: DatabaseService) {}

  @Get()
  async list(@Req() req: any) {
    const res = await this.db.query(
      `SELECT o.*, s.accepted_price_paise, s.deposit_amount_paise, p.status AS payment_status, d.status AS deposit_status
       FROM orders o
       JOIN order_terms_snapshots s ON s.order_id = o.id
       LEFT JOIN payments p ON p.order_id = o.id
       LEFT JOIN security_deposits d ON d.order_id = o.id
       WHERE o.requester_id = $1 OR o.provider_id = $1
       ORDER BY o.created_at DESC`,
      [req.user.id],
    );
    return { items: res.rows };
  }

  @Get(':id')
  async detail(@Req() req: any, @Param('id') id: string) {
    const res = await this.db.query(`SELECT * FROM orders WHERE id = $1`, [id]);
    if (res.rowCount === 0) throw new NotFoundException('Order not found');
    const order = res.rows[0];
    if (order.requester_id !== req.user.id && order.provider_id !== req.user.id && req.user.role !== 'ADMIN') {
      throw new ForbiddenException('Not authorized to view this order');
    }
    return order;
  }

  @Post(':id/start')
  async start(@Req() req: any, @Param('id') id: string) {
    const res = await this.db.query(
      `UPDATE orders SET status = 'IN_PROGRESS', started_at = NOW(), updated_at = NOW()
       WHERE id = $1 AND provider_id = $2 AND status = 'CONFIRMED' RETURNING *`,
      [id, req.user.id],
    );
    if (res.rowCount === 0) throw new ForbiddenException('Order cannot be started');
    return res.rows[0];
  }

  @Post(':id/complete')
  async submitCompletion(@Req() req: any, @Param('id') id: string, @Body() body: { completionNotes: string }) {
    const res = await this.db.query(
      `UPDATE orders SET status = 'COMPLETION_SUBMITTED', completion_submitted_at = NOW(), completion_notes = $3, updated_at = NOW()
       WHERE id = $1 AND provider_id = $2 AND status = 'IN_PROGRESS' RETURNING *`,
      [id, req.user.id, body.completionNotes || 'Service completed'],
    );
    if (res.rowCount === 0) throw new ForbiddenException('Order completion cannot be submitted');
    return res.rows[0];
  }
}
