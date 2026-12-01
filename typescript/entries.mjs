// Code that makes an entry point without registering a route by a call: decorators (Nest's @Get, @Cron),
// the settings that shape a whole app's paths (Nest's setGlobalPrefix), and tRPC routers. These record what
// the code says; the adapters in frameworks/ decide what it means.
import { isInlineFunction, lineOf, nameOf, ts } from "./compiler.mjs";
import { idOf, originOf, writtenName } from "./resolve.mjs";
import { argument, declarationOf } from "./sites.mjs";

/** A class's or a method's decorators: `@Get(":id")` is { name: "Get", origin: "@nestjs/common", args: [{ path: ":id" }] }. */
export function decoratorsOf(checker, file, node) {
	const decorators = ts.canHaveDecorators(node) ? (ts.getDecorators(node) ?? []) : [];
	return decorators.map((decorator) => {
		const call = ts.isCallExpression(decorator.expression) ? decorator.expression : null;
		const callee = call ? call.expression : decorator.expression;
		const name = ts.isIdentifier(callee) ? callee.text : ts.isPropertyAccessExpression(callee) ? callee.name.text : "";
		return {
			name,
			origin: originOf(checker, callee),
			args: (call?.arguments ?? []).map((a) => argument(checker, file, a)),
			line: lineOf(file, decorator.getStart(file)),
		};
	});
}

// Calls that set something for every route of an app: Nest's prefix and versioning.
const APP_SETTINGS = new Set(["setGlobalPrefix", "enableVersioning"]);

/** `app.setGlobalPrefix("api")` and the like, or null. `text` keeps what the checker cannot read, such as an enum. */
export function settingSite(checker, file, call, holder) {
	const callee = call.expression;
	if (!ts.isPropertyAccessExpression(callee) || !APP_SETTINGS.has(callee.name.text)) return null;
	return {
		holder,
		method: callee.name.text,
		args: call.arguments.map((a) => argument(checker, file, a)),
		text: file.text.slice(call.getStart(file), call.end),
		line: lineOf(file, call.getStart(file)),
	};
}

// ---------- tRPC ----------

const PROCEDURES = new Set(["query", "mutation", "subscription"]);

function unwrapped(node) {
	while (node && (ts.isParenthesizedExpression(node) || ts.isAsExpression(node) || ts.isSatisfiesExpression(node))) node = node.expression;
	return node;
}

/** The object a call to a tRPC router is given, `{ list: ... }` in `router({ list: ... })`, or null. The name
 * must say router (`router`, `t.router`, `createTRPCRouter`): other tRPC calls take an object too, such as
 * `fetchRequestHandler({ router: appRouter })`. */
function routerShape(checker, call) {
	const shape = call.arguments.length === 1 ? unwrapped(call.arguments[0]) : null;
	if (!shape || !ts.isObjectLiteralExpression(shape) || !/router$/i.test(writtenName(call.expression))) return null;
	return originOf(checker, call.expression)?.startsWith("@trpc/") ? shape : null;
}

/** `publicProcedure.input(schema).query(resolver)`: the `.query(...)` call, or null. */
function procedureCall(node) {
	node = unwrapped(node);
	if (!node || !ts.isCallExpression(node) || !node.arguments.length) return null;
	return ts.isPropertyAccessExpression(node.expression) && PROCEDURES.has(node.expression.name.text) ? node : null;
}

/**
 * A tRPC router, `export const appRouter = router({ health: publicProcedure.query(...), post: postRouter })`,
 * as { holder, variable, procedures, children }: each procedure with its keys and its resolver, and each
 * router it nests by name. A router written inline as a value of another is read as part of that one.
 */
export function trpcRouter(checker, file, call, holder) {
	const shape = routerShape(checker, call);
	if (!shape) return null;
	let parent = call.parent;
	while (ts.isParenthesizedExpression(parent) || ts.isAsExpression(parent) || ts.isSatisfiesExpression(parent)) parent = parent.parent;
	if (ts.isPropertyAssignment(parent)) return null;
	const router = {
		holder,
		variable: ts.isVariableDeclaration(parent) ? idOf(parent) : null,
		line: lineOf(file, call.getStart(file)),
		procedures: [],
		children: [],
	};
	readShape(checker, file, shape, [], router);
	return router;
}

function readShape(checker, file, shape, keys, router) {
	for (const property of shape.properties) {
		if (!ts.isPropertyAssignment(property) && !ts.isShorthandPropertyAssignment(property)) continue;
		const at = [...keys, nameOf(file, property.name)];
		const value = unwrapped(ts.isPropertyAssignment(property) ? property.initializer : property.name);
		const procedure = procedureCall(value);
		const inner = ts.isCallExpression(value) ? routerShape(checker, value) : null;
		if (procedure) {
			const resolver = procedure.arguments[procedure.arguments.length - 1];
			const start = resolver.getStart(file);
			router.procedures.push({
				keys: at,
				type: procedure.expression.name.text,
				args: [argument(checker, file, resolver)],
				start,
				end: resolver.end,
				line: lineOf(file, start),
				endLine: lineOf(file, resolver.end - 1),
			});
		} else if (inner) readShape(checker, file, inner, at, router);
		else if (ts.isObjectLiteralExpression(value)) readShape(checker, file, value, at, router);
		else if (ts.isIdentifier(value) || ts.isPropertyAccessExpression(value)) {
			const declaration = ts.isShorthandPropertyAssignment(property) ? shorthandValue(checker, property) : declarationOf(checker, value);
			if (declaration && !declaration.getSourceFile().isDeclarationFile) router.children.push({ keys: at, router: idOf(declaration) });
		}
	}
}

/** The variable `{ post }` stands for, through an import. */
function shorthandValue(checker, property) {
	let symbol = checker.getShorthandAssignmentValueSymbol(property);
	if (symbol && symbol.flags & ts.SymbolFlags.Alias) symbol = checker.getAliasedSymbol(symbol);
	return symbol?.valueDeclaration ?? symbol?.declarations?.[0];
}

// A key that names a message, a method or a command: "chat.send", "user:create", "files/read".
const MESSAGE_KEY = /^[A-Za-z][\w-]*(?:[.:/][\w-]+)+$/;
// A table by this name or type is one even with a single entry.
const TABLE_WORD = /handler|method|rpc|command|event|action|route|procedure/i;

/**
 * A table of named handlers, `const chatHandlers: Handlers = { "chat.send": async (req) => ..., "chat.abort": abort }`,
 * as a JSON-RPC, WebSocket or IPC server keeps the messages it answers. Each entry is a message someone sends:
 * { key, holder, start, end, line, endLine, args }, placed like a route registration. Null when it is not one.
 */
export function messageTable(checker, file, node, holder) {
	const entries = [];
	for (const property of node.properties) {
		if (!ts.isPropertyAssignment(property) && !ts.isMethodDeclaration(property)) continue;
		if (!property.name || !ts.isStringLiteral(property.name) || !MESSAGE_KEY.test(property.name.text)) continue;
		const value = ts.isMethodDeclaration(property) ? property : unwrapped(property.initializer);
		const handler = ts.isMethodDeclaration(value) || isInlineFunction(value) ? value
			: (ts.isIdentifier(value) || ts.isPropertyAccessExpression(value)) && isFunction(declarationOf(checker, value)) ? value : null;
		if (!handler) continue;
		// The whole entry, key and all: a handler written inline is made a function from its property.
		const start = property.getStart(file);
		entries.push({
			key: property.name.text,
			holder,
			args: [ts.isMethodDeclaration(handler)
				? { inline: { start, end: handler.end, line: lineOf(file, start), endLine: lineOf(file, handler.end - 1) } }
				: argument(checker, file, handler)],
			start,
			end: property.end,
			line: lineOf(file, start),
			endLine: lineOf(file, property.end - 1),
		});
	}
	if (!entries.length) return null;
	if (entries.length >= 2) return entries;
	return TABLE_WORD.test(tableName(node)) ? entries : null;
}

function isFunction(declaration) {
	if (!declaration || declaration.getSourceFile().isDeclarationFile) return false;
	if (ts.isFunctionDeclaration(declaration) || ts.isMethodDeclaration(declaration)) return true;
	return ts.isVariableDeclaration(declaration) && !!declaration.initializer && isInlineFunction(unwrapped(declaration.initializer));
}

/** What the table is called and typed as, for the one-entry case: "chatHandlers: GatewayRequestHandlers". */
function tableName(node) {
	let parent = node.parent;
	while (parent && (ts.isParenthesizedExpression(parent) || ts.isAsExpression(parent) || ts.isSatisfiesExpression(parent)))
		parent = parent.parent;
	if (parent && (ts.isVariableDeclaration(parent) || ts.isPropertyAssignment(parent) || ts.isPropertyDeclaration(parent)))
		return `${parent.name?.getText?.() ?? ""} ${parent.type?.getText?.() ?? ""}`;
	return "";
}
