import { publicProcedure, router } from "../trpc";
import { todoRouter } from "./todo";

export const appRouter = router({
  health: publicProcedure.query(() => "ok"),
  todo: todoRouter,
});

export type AppRouter = typeof appRouter;
