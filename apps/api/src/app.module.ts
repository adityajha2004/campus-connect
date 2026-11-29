import { Module } from '@nestjs/common';
import { DatabaseService } from './common/database.service';
import { HealthController } from './health/health.controller';
import { AuthController } from './auth/auth.controller';
import { UsersController } from './users/users.controller';
import { CollegesController } from './colleges/colleges.controller';
import { VerificationController } from './verification/verification.controller';
import { CategoriesController } from './categories/categories.controller';
import { TasksController } from './tasks/tasks.controller';
import { MatchingController } from './matching/matching.controller';
import { OrdersController } from './orders/orders.controller';
import { MessagingController } from './messaging/messaging.controller';
import { ReviewsController } from './reviews/reviews.controller';
import { NotificationsController } from './notifications/notifications.controller';
import { AdminController } from './admin/admin.controller';

@Module({
  controllers: [
    HealthController,
    AuthController,
    UsersController,
    CollegesController,
    VerificationController,
    CategoriesController,
    TasksController,
    MatchingController,
    OrdersController,
    MessagingController,
    ReviewsController,
    NotificationsController,
    AdminController,
  ],
  providers: [DatabaseService],
})
export class AppModule {}
