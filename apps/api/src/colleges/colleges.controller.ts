import { Controller, Get, Query } from '@nestjs/common';
import { ApiTags } from '@nestjs/swagger';
import { DatabaseService } from '../common/database.service';

@ApiTags('colleges')
@Controller('colleges')
export class CollegesController {
  constructor(private readonly db: DatabaseService) {}

  @Get()
  async list(@Query('q') q?: string) {
    const params: unknown[] = [];
    let sql = `SELECT id, name, short_name, city, state, is_active, synthetic_zones FROM colleges WHERE is_active = TRUE`;
    if (q) {
      params.push(`%${q}%`);
      sql += ` AND (name ILIKE $1 OR short_name ILIKE $1 OR city ILIKE $1)`;
    }
    sql += ` ORDER BY name ASC`;
    const res = await this.db.query(sql, params);
    return { items: res.rows };
  }
}
