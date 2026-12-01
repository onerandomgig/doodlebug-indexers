"use server";

import { addTodo } from "../server/store";

/** Adds a to-do from the form on the page. */
export async function createTodo(form: FormData) {
  addTodo(String(form.get("title")));
}
