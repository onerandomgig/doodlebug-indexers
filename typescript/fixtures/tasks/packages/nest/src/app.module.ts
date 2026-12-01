import { Module } from "@nestjs/common";
import { CatsController } from "./cats/cats.controller";
import { CatsService } from "./cats/cats.service";
import { TidyService } from "./jobs/tidy.service";
import { AudioProcessor } from "./jobs/audio.processor";
import { MailProcessor } from "./jobs/mail.processor";

@Module({ controllers: [CatsController], providers: [CatsService, TidyService, AudioProcessor, MailProcessor] })
export class AppModule {}
