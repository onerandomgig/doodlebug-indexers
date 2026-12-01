import { Hono } from "hono";

export const health = new Hono();
health.get("/health", (c) => c.text("ok"));
