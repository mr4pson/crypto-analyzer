import { Module } from '@nestjs/common';
import { APP_ENV, loadEnv } from '@crypto-analyzer/config';
import { DatabaseModule } from '@crypto-analyzer/data-access';
import { AppController } from './app.controller';
import { AppService } from './app.service';
import { MigrationService } from './migration.service';

const env = loadEnv();

@Module({
  imports: [DatabaseModule.forRoot(env.DATABASE_URL)],
  controllers: [AppController],
  providers: [
    AppService,
    MigrationService,
    { provide: APP_ENV, useValue: env },
  ],
})
export class AppModule {}
