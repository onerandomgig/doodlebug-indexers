import { drizzle } from "drizzle-orm/node-postgres";
import { orders } from "./schema";

const db = drizzle(process.env.DATABASE_URL ?? "");

export interface Order {
  id: number;
  customerId: number;
}

/** Where orders are kept. */
export interface OrderStore {
  save(order: Order): Promise<void>;
  list(): Promise<Order[]>;
}

export class DrizzleOrderStore implements OrderStore {
  async save(order: Order): Promise<void> {
    await db.insert(orders).values(order);
  }

  async list(): Promise<Order[]> {
    return db.select().from(orders);
  }
}

/** Place an order: check it, then keep it. */
export async function placeOrder(store: OrderStore, order: Order): Promise<void> {
  if (order.id <= 0) throw new Error("no id");
  await store.save(order);
}

export function countUsers(users: string[]): number {
  return users.length;
}
