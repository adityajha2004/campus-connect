import { Body, Controller, Get, Patch, Post, Param, Req, UseGuards } from '@nestjs/common';
import { ApiBearerAuth, ApiTags } from '@nestjs/swagger';
import { AuthGuard } from '../common/auth.guard';
import { DatabaseService } from '../common/database.service';

@ApiTags('users')
@ApiBearerAuth()
@UseGuards(AuthGuard)
@Controller('users')
export class UsersController {
  constructor(private readonly db: DatabaseService) {}

  @Get('me')
  async me(@Req() req: any) {
    const profile = await this.db.query(
      `SELECT p.id, p.display_name, p.college_id, c.name AS college_name, p.department, p.graduation_year,
              p.role, p.verification_status, p.availability_status, p.synthetic_zone_code
       FROM profiles p JOIN colleges c ON c.id = p.college_id WHERE p.id = $1`,
      [req.user.id],
    );
    const skills = await this.db.query(`SELECT skill FROM user_skills WHERE user_id = $1`, [req.user.id]);
    return { ...profile.rows[0], skills: skills.rows.map((r: any) => r.skill) };
  }

  @Patch('me')
  async updateMe(@Req() req: any, @Body() body: any) {
    await this.db.query(
      `UPDATE profiles SET display_name = COALESCE($2, display_name), department = COALESCE($3, department),
       graduation_year = COALESCE($4, graduation_year), synthetic_zone_code = COALESCE($5, synthetic_zone_code),
       updated_at = NOW() WHERE id = $1`,
      [req.user.id, body.displayName ?? null, body.department ?? null, body.graduationYear ?? null, body.syntheticZoneCode ?? null],
    );
    if (Array.isArray(body.skills)) {
      await this.db.query(`DELETE FROM user_skills WHERE user_id = $1`, [req.user.id]);
      for (const s of body.skills.slice(0, 15)) {
        await this.db.query(`INSERT INTO user_skills (user_id, skill) VALUES ($1, $2) ON CONFLICT DO NOTHING`, [req.user.id, String(s).trim().toLowerCase()]);
      }
    }
    return this.me(req);
  }

  @Get('me/preferences')
  async getPreferences(@Req() req: any) {
    const res = await this.db.query(`SELECT * FROM user_preferences WHERE user_id = $1`, [req.user.id]);
    return res.rows[0] || null;
  }

  @Patch('me/preferences')
  async updatePreferences(@Req() req: any, @Body() body: any) {
    await this.db.query(
      `UPDATE user_preferences SET preferred_category_ids = COALESCE($2, preferred_category_ids),
       preferred_service_modes = COALESCE($3, preferred_service_modes),
       min_preferred_price_paise = COALESCE($4, min_preferred_price_paise), updated_at = NOW() WHERE user_id = $1`,
      [req.user.id, body.preferredCategoryIds ?? null, body.preferredServiceModes ?? null, body.minPreferredPricePaise ?? null],
    );
    return this.getPreferences(req);
  }

  @Patch('me/availability')
  async updateAvailability(@Req() req: any, @Body() body: any) {
    if (body.availabilityStatus) {
      await this.db.query(`UPDATE profiles SET availability_status = $2, updated_at = NOW() WHERE id = $1`, [req.user.id, body.availabilityStatus]);
    }
    if (Array.isArray(body.windows)) {
      await this.db.query(`DELETE FROM user_availability WHERE user_id = $1`, [req.user.id]);
      for (const w of body.windows) {
        await this.db.query(`INSERT INTO user_availability (user_id, start_at, end_at) VALUES ($1, $2, $3)`, [req.user.id, w.startAt, w.endAt]);
      }
    }
    return { status: 'updated', availabilityStatus: body.availabilityStatus };
  }

  @Post(':id/block')
  async blockUser(@Req() req: any, @Param('id') blockedId: string, @Body() body: any) {
    await this.db.query(
      `INSERT INTO blocked_users (blocker_id, blocked_id, reason) VALUES ($1, $2, $3) ON CONFLICT DO NOTHING`,
      [req.user.id, blockedId, body?.reason ?? null],
    );
    return { blocked: true, blockedId };
  }
}
