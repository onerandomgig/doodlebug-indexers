import { z } from "zod";
import { publicProcedure, router } from "../trpc";
import { addTodo, listTodos } from "../store";

function byTitle(title: string) {
  return listTodos().filter((todo) => todo.title === title);
}

export const todoRouter = router({
  list: publicProcedure.query(() => listTodos()),
  add: publicProcedure.input(z.object({ title: z.string() })).mutation(({ input }) => addTodo(input.title)),
  search: {
    byTitle: publicProcedure.input(z.string()).query(({ input }) => byTitle(input)),
  },
});
