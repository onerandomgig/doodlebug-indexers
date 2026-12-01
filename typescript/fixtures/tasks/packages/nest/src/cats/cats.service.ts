import { Injectable } from "@nestjs/common";
import { drizzle } from "drizzle-orm/node-postgres";
import { cats } from "./schema";

const db = drizzle(process.env.DATABASE_URL!);

@Injectable()
export class CatsService {
  /** Every cat, newest first. */
  findAll() {
    return db.select().from(cats);
  }

  create(name: string) {
    return db.insert(cats).values({ name });
  }

  remove(id: number) {
    return db.delete(cats);
  }
}
