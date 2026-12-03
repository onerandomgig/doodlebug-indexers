"""Framework adapters. Each finds the entry points one framework serves, as use cases shaped like
indexers/README.md's `apis`, from what extract.mjs read. A new framework is one new file, added here.

Each adapter has `find(extracted, functions, files, modules)`, returning its use cases."""
from frameworks import express, fastify, hono, koa, medusa, messages, nest, nextjs, trpc

ADAPTERS = [express, fastify, hono, nextjs, medusa, nest, trpc, koa, messages]
