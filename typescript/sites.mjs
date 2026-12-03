// Calls that mean more than a call: registering an HTTP route, and reading or writing a table through
// Prisma or Drizzle. These record what the code says; routes.py and models.py decide what it means.
import { isInlineFunction, lineOf, nameOf, ts } from "./compiler.mjs";
import { chainOf, idOf, originOf, symbolOf } from "./resolve.mjs";
import { HTTP_METHODS } from "./shapes.mjs";

// Express, Fastify and Hono register routes with these, and mount routers and plugins with the last three.
const ROUTE_CALLS = new Set([...HTTP_METHODS, "on", "use", "route", "register"]);

export function stringValue(checker, node) {
	if (!node) return null;
	if (ts.isStringLiteralLike(node)) return node.text;
	try {
		const type = checker.getTypeAtLocation(node);
		return type.isStringLiteral() ? type.value : null;
	} catch {
		return null;
	}
}

export function declarationOf(checker, node) {
	const symbol = symbolOf(checker, node);
	return symbol?.valueDeclaration ?? symbol?.declarations?.[0];
}

/** What one argument of a route registration is: a path, a handler, a router, or options. */
export function argument(checker, file, node) {
	const path = stringValue(checker, node);
	if (path != null) return { path };
	if (isInlineFunction(node)) {
		const start = node.getStart(file);
		return { inline: { start, end: node.end, line: lineOf(file, start), endLine: lineOf(file, node.end - 1) } };
	}
	if (ts.isIdentifier(node) || ts.isPropertyAccessExpression(node)) {
		const declaration = declarationOf(checker, node);
		return declaration && !declaration.getSourceFile().isDeclarationFile ? { ref: idOf(declaration) } : { other: true };
	}
	if (ts.isCallExpression(node)) {
		const declaration = declarationOf(checker, node.expression);
		if (declaration && !declaration.getSourceFile().isDeclarationFile) return { calls: idOf(declaration) };
		const routes = routesOf(checker, node);
		return routes ? { routesOf: routes } : { other: true };
	}
	if (ts.isArrayLiteralExpression(node)) {
		const paths = node.elements.map((e) => stringValue(checker, e));
		if (paths.length && paths.every((p) => p != null)) return { paths };
	}
	if (ts.isObjectLiteralExpression(node)) {
		const options = {};
		for (const p of node.properties) {
			const key = p.name && nameOf(file, p.name);
			if (ts.isPropertyAssignment(p)) {
				const methods = ts.isArrayLiteralExpression(p.initializer)
					? p.initializer.elements.map((e) => stringValue(checker, e))
					: [stringValue(checker, p.initializer)];
				options[key] = key === "handler" ? argument(checker, file, p.initializer) : methods.length > 1 ? methods : methods[0];
			} else if (ts.isMethodDeclaration(p) && key === "handler") {
				const start = p.getStart(file);
				options.handler = { inline: { start, end: p.end, line: lineOf(file, start), endLine: lineOf(file, p.end - 1) } };
			}
		}
		return { options };
	}
	return { other: true };
}

/** Koa: `other.routes()` hands over the routes of the router `other`. Its declaration's id, or null. */
function routesOf(checker, call) {
	const callee = call.expression;
	if (!ts.isPropertyAccessExpression(callee) || callee.name.text !== "routes" || !ts.isIdentifier(callee.expression)) return null;
	const declaration = declarationOf(checker, callee.expression);
	return declaration && !declaration.getSourceFile().isDeclarationFile ? idOf(declaration) : null;
}

/** Koa: the prefix a router is made with, `/api` for `new Router({ prefix: "/api" })`, or null. */
function prefixOf(checker, declaration) {
	const init = declaration && ts.isVariableDeclaration(declaration) ? declaration.initializer : null;
	const options = init && ts.isNewExpression(init) ? init.arguments?.[0] : null;
	if (!options || !ts.isObjectLiteralExpression(options)) return null;
	const prefix = options.properties.find((p) => ts.isPropertyAssignment(p) && p.name.getText() === "prefix");
	return prefix ? stringValue(checker, prefix.initializer) : null;
}

/** The object a route is registered on, found under any chained calls: `app` in `app.route("/x").get(h)`. */
function receiverOf(checker, callee) {
	let receiver = callee.expression;
	let routePath = null;
	while (ts.isCallExpression(receiver) && ts.isPropertyAccessExpression(receiver.expression)) {
		const method = receiver.expression.name.text;
		if (HTTP_METHODS.has(method)) receiver = receiver.expression.expression;
		else if (method === "route" && receiver.arguments.length === 1) {
			routePath = stringValue(checker, receiver.arguments[0]);
			receiver = receiver.expression.expression;
		} else break;
	}
	const { root } = chainOf(receiver);
	const declaration = ts.isIdentifier(root) || ts.isPropertyAccessExpression(root) ? declarationOf(checker, root) : undefined;
	const found = { id: declaration ? idOf(declaration) : null, origin: originOf(checker, root), routePath };
	const prefix = prefixOf(checker, declaration);
	if (prefix != null) found.prefix = prefix;
	if (declaration && ts.isParameter(declaration)) {
		const fn = declaration.parent;
		found.parameter = { fn: idOf(fn), index: fn.parameters.indexOf(declaration) };
		if (ts.isVariableDeclaration(fn.parent) || ts.isPropertyAssignment(fn.parent)) found.parameter.holder = idOf(fn.parent);
	}
	return found;
}

/** A call that may register a route or mount a router, or null. `holder` is the function it is made in. */
export function routeSite(checker, file, call, holder) {
	const callee = call.expression;
	if (!ts.isPropertyAccessExpression(callee) || !ROUTE_CALLS.has(callee.name.text)) return null;
	const args = call.arguments.map((a) => argument(checker, file, a));
	const method = callee.name.text;
	const mounts = method === "use" || method === "route" || method === "register";
	if (!mounts && !args.some((a) => a.path != null) && !ts.isCallExpression(callee.expression)) return null;
	const start = call.getStart(file);
	return {
		holder,
		method,
		args,
		receiver: receiverOf(checker, callee),
		line: lineOf(file, start),
		endLine: lineOf(file, call.end - 1),
		start,
		end: call.end,
	};
}

// ---------- tables, through Prisma and Drizzle ----------

const PRISMA = {
	r: ["findUnique", "findUniqueOrThrow", "findFirst", "findFirstOrThrow", "findMany", "count", "aggregate", "groupBy"],
	w: ["create", "createMany", "createManyAndReturn", "update", "updateMany", "updateManyAndReturn", "upsert", "delete", "deleteMany"],
};
const PRISMA_MODE = Object.fromEntries(Object.entries(PRISMA).flatMap(([mode, ops]) => ops.map((op) => [op, mode])));
const DRIZZLE_MODE = { from: "r", innerJoin: "r", leftJoin: "r", rightJoin: "r", fullJoin: "r", join: "r", insert: "w", update: "w", delete: "w" };
const DRIZZLE_TABLES = new Set(["pgTable", "mysqlTable", "sqliteTable", "table"]);

/** The table a Drizzle table variable declares, `users` for `pgTable("users", ...)`, or null. */
function drizzleTableName(checker, node) {
	const declaration = declarationOf(checker, node);
	if (!declaration || !ts.isVariableDeclaration(declaration) || !declaration.initializer) return null;
	return tableDeclared(declaration.initializer);
}

function tableDeclared(init) {
	if (!ts.isCallExpression(init)) return null;
	const callee = init.expression;
	const name = ts.isIdentifier(callee) ? callee.text : ts.isPropertyAccessExpression(callee) ? callee.name.text : "";
	const first = init.arguments[0];
	return DRIZZLE_TABLES.has(name) && first && ts.isStringLiteralLike(first) ? first.text : null;
}

// Medusa reads across modules with `query.graph({ entity: "order", fields: [...] })`, or `query.index`.
const MEDUSA_QUERIES = new Set(["graph", "index"]);

/** The entity such a query names, `order` for `{ entity: "order" }`, or null. */
function medusaEntity(options) {
	if (!options || !ts.isObjectLiteralExpression(options)) return null;
	const named = options.properties.find((p) => ts.isPropertyAssignment(p) && p.name.getText() === "entity");
	return named && ts.isStringLiteralLike(named.initializer) ? named.initializer.text : null;
}

/** A read or write of a table: { prisma: model, mode }, { table: name, mode }, { drizzleQuery: key, mode }
 * or { medusaEntity: name, mode }. */
export function modelSite(checker, file, call) {
	const callee = call.expression;
	if (!ts.isPropertyAccessExpression(callee)) return null;
	const op = callee.name.text;
	const line = lineOf(file, call.getStart(file));
	if (DRIZZLE_MODE[op] && call.arguments[0]) {
		const table = drizzleTableName(checker, call.arguments[0]);
		if (table) return { table, mode: DRIZZLE_MODE[op], line };
	}
	const entity = MEDUSA_QUERIES.has(op) ? medusaEntity(call.arguments[0]) : null;
	if (entity) return { medusaEntity: entity, mode: "r", line };
	const holder = callee.expression;
	if (PRISMA_MODE[op] && ts.isPropertyAccessExpression(holder)) {
		const inner = holder.expression;
		if (ts.isPropertyAccessExpression(inner) && inner.name.text === "query")
			return { drizzleQuery: holder.name.text, mode: "r", line };
		return { prisma: holder.name.text, mode: PRISMA_MODE[op], line };
	}
	return null;
}

/** A Drizzle table declared as `export const users = pgTable("users", { id: serial("id").primaryKey() })`. */
export function drizzleTable(file, declaration) {
	const init = declaration.initializer;
	const name = init && tableDeclared(init);
	if (!name || !ts.isIdentifier(declaration.name)) return null;
	let shape = init.arguments[1];
	if (shape && isInlineFunction(shape)) shape = shape.body;
	while (shape && ts.isParenthesizedExpression(shape)) shape = shape.expression;
	const columns = [];
	const refs = [];
	for (const p of shape && ts.isObjectLiteralExpression(shape) ? shape.properties : []) {
		if (!ts.isPropertyAssignment(p)) continue;
		const column = drizzleColumn(nameOf(file, p.name), p.initializer);
		columns.push(column.column);
		if (column.ref) refs.push(column.ref);
	}
	return { name, variable: declaration.name.text, line: lineOf(file, declaration.getStart(file)), columns, refs };
}

function drizzleColumn(key, init) {
	const called = [];
	let node = init;
	let base = null;
	let ref = null;
	while (ts.isCallExpression(node)) {
		const callee = node.expression;
		if (ts.isPropertyAccessExpression(callee) && ts.isCallExpression(callee.expression)) {
			called.push(callee.name.text);
			if (callee.name.text === "references") ref = referenced(node.arguments[0]);
			node = callee.expression;
		} else {
			base = node;
			break;
		}
	}
	const type = base ? (ts.isIdentifier(base.expression) ? base.expression.text : ts.isPropertyAccessExpression(base.expression) ? base.expression.name.text : "") : "";
	const first = base?.arguments[0];
	const name = first && ts.isStringLiteralLike(first) ? first.text : key;
	const keyed = called.includes("primaryKey");
	return {
		column: { name, type, key: keyed, required: keyed || called.includes("notNull") },
		ref: ref ? [[name], ref.table, [ref.column]] : null,
	};
}

/** `() => users.id` as { table: "users" (the variable), column: "id" }. */
function referenced(fn) {
	let body = fn && isInlineFunction(fn) ? fn.body : null;
	while (body && ts.isParenthesizedExpression(body)) body = body.expression;
	if (body && ts.isPropertyAccessExpression(body) && ts.isIdentifier(body.expression))
		return { table: body.expression.text, column: body.name.text };
	return null;
}
