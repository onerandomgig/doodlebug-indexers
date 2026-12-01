import { pgTable, serial, text } from "drizzle-orm/pg-core";

export const cats = pgTable("cats", {
  id: serial("id").primaryKey(),
  name: text("name").notNull(),
});
