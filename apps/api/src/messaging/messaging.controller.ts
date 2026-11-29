import { Body, Controller, ForbiddenException, Get, Param, Post, Req, UseGuards } from '@nestjs/common';
import { ApiBearerAuth, ApiTags } from '@nestjs/swagger';
import { AuthGuard } from '../common/auth.guard';
import { DatabaseService } from '../common/database.service';

@ApiTags('messaging')
@ApiBearerAuth()
@UseGuards(AuthGuard)
@Controller('conversations')
export class MessagingController {
  constructor(private readonly db: DatabaseService) {}

  @Get()
  async list(@Req() req: any) {
    const res = await this.db.query(
      `SELECT c.id, c.order_id, c.created_at FROM conversations c
       JOIN conversation_members cm ON cm.conversation_id = c.id
       WHERE cm.user_id = $1 ORDER BY c.created_at DESC`,
      [req.user.id],
    );
    return { items: res.rows };
  }

  @Get(':id/messages')
  async messages(@Req() req: any, @Param('id') id: string) {
    const member = await this.db.query(`SELECT 1 FROM conversation_members WHERE conversation_id = $1 AND user_id = $2`, [id, req.user.id]);
    if (member.rowCount === 0) throw new ForbiddenException('Not a conversation participant');
    const res = await this.db.query(`SELECT * FROM messages WHERE conversation_id = $1 ORDER BY created_at ASC LIMIT 100`, [id]);
    return { items: res.rows };
  }

  @Post(':id/messages')
  async send(@Req() req: any, @Param('id') id: string, @Body() body: { clientMessageId: string; body: string }) {
    const member = await this.db.query(`SELECT 1 FROM conversation_members WHERE conversation_id = $1 AND user_id = $2`, [id, req.user.id]);
    if (member.rowCount === 0) throw new ForbiddenException('Not a conversation participant');
    const res = await this.db.query(
      `INSERT INTO messages (conversation_id, sender_id, client_message_id, body)
       VALUES ($1,$2,$3,$4) ON CONFLICT (conversation_id, sender_id, client_message_id) DO UPDATE SET body = EXCLUDED.body RETURNING *`,
      [id, req.user.id, body.clientMessageId, body.body],
    );
    return res.rows[0];
  }
}
