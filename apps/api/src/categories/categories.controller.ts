import { Controller, Get, NotFoundException, Param } from '@nestjs/common';
import { ApiTags } from '@nestjs/swagger';
import { DatabaseService } from '../common/database.service';

@ApiTags('categories')
@Controller('categories')
export class CategoriesController {
  constructor(private readonly db: DatabaseService) {}

  @Get()
  async list() {
    const res = await this.db.query(
      `SELECT id, slug, name, description, supports_remote, is_active FROM categories WHERE is_active = TRUE ORDER BY name ASC`,
    );
    return { items: res.rows };
  }

  @Get(':id')
  async detail(@Param('id') id: string) {
    const cat = await this.db.query(`SELECT * FROM categories WHERE id = $1`, [id]);
    if (cat.rowCount === 0) throw new NotFoundException('Category not found');
    const fields = await this.db.query(`SELECT * FROM category_fields WHERE category_id = $1`, [id]);
    return { ...cat.rows[0], fields: fields.rows };
  }
}
