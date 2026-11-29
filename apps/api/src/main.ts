import 'reflect-metadata';
import { NestFactory } from '@nestjs/core';
import { DocumentBuilder, SwaggerModule } from '@nestjs/swagger';
import { AppModule } from './app.module';
import { validateEnv } from './config/env.config';

async function bootstrap() {
  const env = validateEnv();
  const app = await NestFactory.create(AppModule);

  app.setGlobalPrefix(env.apiPrefix);
  app.enableCors({
    origin: env.corsOrigins,
    credentials: true,
  });

  const swaggerConfig = new DocumentBuilder()
    .setTitle('CampusConnect API')
    .setDescription(
      'Student-to-Student Service Marketplace REST API (Modular Monolith, Dual-Sided Simulated Security Deposits, Double-Entry Ledger)',
    )
    .setVersion('1.0.0')
    .addBearerAuth()
    .build();
  const document = SwaggerModule.createDocument(app, swaggerConfig);
  SwaggerModule.setup('docs', app, document);

  await app.listen(env.port, env.host);
  console.log(`[CampusConnect API] Listening on http://${env.host}:${env.port}/${env.apiPrefix}`);
}

bootstrap();
