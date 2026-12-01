import Fastify, { type FastifyInstance } from "fastify";
import { DrizzleOrderStore } from "@shop/core";

async function listItems() {
  return new DrizzleOrderStore().list();
}

export async function routes(fastify: FastifyInstance) {
  fastify.get("/items", listItems);
  fastify.route({ method: ["POST"], url: "/items", handler: async () => ({ ok: true }) });
}

const server = Fastify();
server.register(routes, { prefix: "/v1" });
