import { BadRequestException, Body, ConflictException, Controller, ForbiddenException, Get, NotFoundException, Param, Patch, Post, Req, UseGuards } from '@nestjs/common';
import { ApiBearerAuth, ApiTags } from '@nestjs/swagger';
import { AuthGuard } from '../common/auth.guard';
import { DatabaseService } from '../common/database.service';
import { acceptTaskSchema, createTaskSchema, increasePriceSchema } from '@campus-connect/validation';
import { PROHIBITED_SERVICE_KEYWORDS, FINANCIAL_POLICY_DEFAULTS } from '@campus-connect/config';

@ApiTags('tasks')
@ApiBearerAuth()
@UseGuards(AuthGuard)
@Controller('tasks')
export class TasksController {
  constructor(private readonly db: DatabaseService) {}

  @Get()
  async list(@Req() req: any) {
    const res = await this.db.query(
      `SELECT * FROM tasks WHERE status = 'OPEN' AND expires_at > NOW() ORDER BY created_at DESC LIMIT 50`,
    );
    return { items: res.rows };
  }

  @Post()
  async create(@Req() req: any, @Body() body: unknown) {
    const parsed = createTaskSchema.safeParse(body);
    if (!parsed.success) throw new BadRequestException(parsed.error.flatten());
    const data = parsed.data;
    const text = `${data.title} ${data.description}`.toLowerCase();
    for (const kw of PROHIBITED_SERVICE_KEYWORDS) {
      if (text.includes(kw)) throw new BadRequestException(`Prohibited academic/security service keyword detected: ${kw}`);
    }
    const expiresAt = data.expiresAt || new Date(Date.now() + 24 * 3600 * 1000).toISOString();
    return this.db.withTransaction(async (client) => {
      const res = await client.query(
        `INSERT INTO tasks (requester_id, category_id, college_id, title, description, initial_price_paise, current_price_paise,
         preferred_start_at, estimated_duration_minutes, completion_deadline_at, expires_at, service_mode, visibility_scope, category_fields, status)
         VALUES ($1,$2,$3,$4,$5,$6,$6,$7,$8,$9,$10,$11,$12,$13,'DRAFT') RETURNING *`,
        [req.user.id, data.categoryId, req.user.collegeId, data.title, data.description, data.initialPricePaise,
         data.preferredStartAt, data.estimatedDurationMinutes, data.completionDeadlineAt, expiresAt,
         data.serviceMode, data.visibilityScope, JSON.stringify(data.categoryFields)],
      );
      const task = res.rows[0];
      for (const s of data.requiredSkills) {
        await client.query(`INSERT INTO task_required_skills (task_id, skill) VALUES ($1, $2) ON CONFLICT DO NOTHING`, [task.id, s.toLowerCase()]);
      }
      return task;
    });
  }

  @Get(':id')
  async detail(@Param('id') id: string) {
    const res = await this.db.query(`SELECT * FROM tasks WHERE id = $1`, [id]);
    if (res.rowCount === 0) throw new NotFoundException('Task not found');
    return res.rows[0];
  }

  @Post(':id/publish')
  async publish(@Req() req: any, @Param('id') id: string) {
    const res = await this.db.query(
      `UPDATE tasks SET status = 'OPEN', updated_at = NOW() WHERE id = $1 AND requester_id = $2 AND status = 'DRAFT' RETURNING *`,
      [id, req.user.id],
    );
    if (res.rowCount === 0) throw new ConflictException('Task cannot be published');
    return res.rows[0];
  }

  @Post(':id/increase-price')
  async increasePrice(@Req() req: any, @Param('id') id: string, @Body() body: unknown) {
    const parsed = increasePriceSchema.safeParse(body);
    if (!parsed.success) throw new BadRequestException(parsed.error.flatten());
    return this.db.withTransaction(async (client) => {
      const lock = await client.query(`SELECT * FROM tasks WHERE id = $1 FOR UPDATE`, [id]);
      if (lock.rowCount === 0) throw new NotFoundException('Task not found');
      const task = lock.rows[0];
      if (task.requester_id !== req.user.id) throw new ForbiddenException('Only requester can increase price');
      if (task.status !== 'OPEN') throw new ConflictException('Price can only be increased while task is OPEN');
      if (task.price_version !== parsed.data.expectedPriceVersion) throw new ConflictException('Stale price version');
      if (parsed.data.newPricePaise <= task.current_price_paise) throw new BadRequestException('New price must exceed current price');

      const nextVersion = task.price_version + 1;
      const updated = await client.query(
        `UPDATE tasks SET current_price_paise = $2, price_version = $3, updated_at = NOW() WHERE id = $1 RETURNING *`,
        [id, parsed.data.newPricePaise, nextVersion],
      );
      await client.query(
        `INSERT INTO task_price_history (task_id, previous_price_paise, new_price_paise, revision_number, author_id) VALUES ($1,$2,$3,$4,$5)`,
        [id, task.current_price_paise, parsed.data.newPricePaise, nextVersion, req.user.id],
      );
      await client.query(
        `INSERT INTO event_outbox (event_type, aggregate_type, aggregate_id, payload) VALUES ('TASK_PRICE_INCREASED','TASK',$1,$2)`,
        [id, JSON.stringify({ taskId: id, newPricePaise: parsed.data.newPricePaise, priceVersion: nextVersion })],
      );
      return updated.rows[0];
    });
  }

  @Get(':id/price-history')
  async priceHistory(@Param('id') id: string) {
    const res = await this.db.query(`SELECT * FROM task_price_history WHERE task_id = $1 ORDER BY revision_number ASC`, [id]);
    return { items: res.rows };
  }

  @Post(':id/accept')
  async accept(@Req() req: any, @Param('id') id: string, @Body() body: unknown) {
    const parsed = acceptTaskSchema.safeParse(body);
    if (!parsed.success) throw new BadRequestException(parsed.error.flatten());
    return this.db.withTransaction(async (client) => {
      const lock = await client.query(`SELECT * FROM tasks WHERE id = $1 FOR UPDATE`, [id]);
      if (lock.rowCount === 0) throw new NotFoundException('Task not found');
      const task = lock.rows[0];
      if (task.requester_id === req.user.id) throw new ForbiddenException('Cannot accept own task');
      if (task.status !== 'OPEN') throw new ConflictException('Task is no longer available');
      if (task.price_version !== parsed.data.expectedPriceVersion) {
        throw new ConflictException({ message: 'Stale price version', currentPricePaise: task.current_price_paise, currentPriceVersion: task.price_version });
      }
      const policy = (await client.query(`SELECT * FROM financial_policy_versions WHERE is_active = TRUE LIMIT 1`)).rows[0];
      const depositPaise = Number((BigInt(task.current_price_paise) * BigInt(policy.provider_deposit_bps) + 5000n) / 10000n);
      const commissionPaise = Number((BigInt(task.current_price_paise) * BigInt(policy.success_commission_bps) + 5000n) / 10000n);
      const reservationExpiresAt = new Date(Date.now() + FINANCIAL_POLICY_DEFAULTS.reservationTimeoutSeconds * 1000).toISOString();
      const endAt = new Date(new Date(task.preferred_start_at).getTime() + task.estimated_duration_minutes * 60000).toISOString();

      await client.query(`UPDATE tasks SET status = 'RESERVED', updated_at = NOW() WHERE id = $1`, [id]);
      const orderRes = await client.query(
        `INSERT INTO orders (task_id, requester_id, provider_id, category_id, status, reservation_expires_at, scheduled_start_at, scheduled_end_at)
         VALUES ($1,$2,$3,$4,'AWAITING_COMMITMENTS',$5,$6,$7) RETURNING *`,
        [id, task.requester_id, req.user.id, task.category_id, reservationExpiresAt, task.preferred_start_at, endAt],
      );
      const order = orderRes.rows[0];
      await client.query(
        `INSERT INTO order_terms_snapshots (order_id, accepted_price_paise, deposit_bps, deposit_amount_paise, success_commission_bps,
         success_commission_paise, compensation_bps, financial_policy_version, service_title, service_description, completion_deadline_at)
         VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11)`,
        [order.id, task.current_price_paise, policy.provider_deposit_bps, depositPaise, policy.success_commission_bps,
         commissionPaise, policy.requester_compensation_bps, policy.version, task.title, task.description, task.completion_deadline_at],
      );
      await client.query(`INSERT INTO payments (order_id, payer_id, amount_paise, fee_paise, status) VALUES ($1,$2,$3,$4,'PENDING')`,
        [order.id, task.requester_id, task.current_price_paise, commissionPaise]);
      await client.query(`INSERT INTO security_deposits (order_id, provider_id, amount_paise, deposit_bps, status) VALUES ($1,$2,$3,$4,'PENDING')`,
        [order.id, req.user.id, depositPaise, policy.provider_deposit_bps]);
      return { order, depositAmountPaise: depositPaise, acceptedPricePaise: task.current_price_paise };
    });
  }
}
