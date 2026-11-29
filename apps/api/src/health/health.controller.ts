import { Controller, Get } from '@nestjs/common';
import { ApiTags } from '@nestjs/swagger';
import { DatabaseService } from '../common/database.service';

@ApiTags('health')
@Controller('health')
export class HealthController {
  constructor(private readonly db: DatabaseService) {}

  @Get()
  liveness() {
    return { status: 'ok', service: 'campus-connect-api', timestamp: new Date().toISOString() };
  }

  @Get('ready')
  async readiness() {
    await this.db.query('SELECT 1');
    return { status: 'ready', database: 'connected', timestamp: new Date().toISOString() };
  }
}
