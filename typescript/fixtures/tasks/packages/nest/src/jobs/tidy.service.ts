import { Injectable } from "@nestjs/common";
import { Cron, Interval, Timeout } from "@nestjs/schedule";
import { CatsService } from "../cats/cats.service";

@Injectable()
export class TidyService {
  constructor(private readonly cats: CatsService) {}

  @Cron("0 3 * * *")
  removeStrays() {
    return this.cats.remove(0);
  }

  @Interval(60_000)
  countCats() {
    return this.cats.findAll();
  }

  @Timeout(5_000)
  warmUp() {
    return this.cats.findAll();
  }
}
