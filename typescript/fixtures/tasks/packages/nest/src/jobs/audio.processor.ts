import { Process, Processor } from "@nestjs/bull";
import { CatsService } from "../cats/cats.service";

@Processor("audio")
export class AudioProcessor {
  constructor(private readonly cats: CatsService) {}

  @Process("meow")
  record() {
    return this.cats.findAll();
  }
}
