export interface Todo {
  id: string;
  title: string;
}

const todos: Todo[] = [];

export function listTodos() {
  return todos;
}

export function addTodo(title: string) {
  const todo = { id: String(todos.length + 1), title };
  todos.push(todo);
  return todo;
}
