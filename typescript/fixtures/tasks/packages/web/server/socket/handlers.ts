// What the web socket answers: a table of named handlers, as a JSON-RPC or WebSocket server keeps them.
import { addTodo, listTodos } from "../store";

type Handlers = Record<string, (params: { title?: string }) => unknown>;

function ping() {
	return "pong";
}

export const socketHandlers: Handlers = {
	"todo.list": () => listTodos(),
	"todo.add": async (params) => addTodo(params.title ?? ""),
	"system.ping": ping,
};

// Not a table of handlers: its values are not functions.
export const labels = { "todo.list": "List", "todo.add": "Add" };
