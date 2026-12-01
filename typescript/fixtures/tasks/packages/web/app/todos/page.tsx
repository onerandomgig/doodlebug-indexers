import { addTodo, listTodos } from "../../server/store";
import { createTodo } from "../actions";

async function addTwice(form: FormData) {
  "use server";
  addTodo(String(form.get("title")));
  addTodo(String(form.get("title")));
}

export default function TodosPage() {
  return (
    <main>
      <form action={createTodo} />
      <form action={addTwice} />
      <p>{listTodos().length}</p>
    </main>
  );
}
