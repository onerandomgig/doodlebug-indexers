import { Pool } from "pg";

const pool = new Pool();

export async function renameCustomer(id: number, name: string): Promise<void> {
  await pool.query("UPDATE customers SET name = $1 WHERE id = $2", [name, id]);
}

export async function sweepCustomers(): Promise<void> {
  await pool.query("DELETE FROM customers WHERE name = ''");
}
