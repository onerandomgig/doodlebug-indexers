import { Processor, WorkerHost } from "@nestjs/bullmq";
import { CatsService } from "../cats/cats.service";

@Processor("mail")
export class MailProcessor extends WorkerHost {
  constructor(private readonly cats: CatsService) {
    super();
  }

  async process() {
    return this.cats.create("welcome");
  }
}
