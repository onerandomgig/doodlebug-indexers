// Where each function and route handler sits in one file's text, read with the TypeScript parser alone.
// atlas/changes.py asks this of code as it was before a commit, which no type checker saw.
//
// It answers requests on its standard input, one JSON line each, {path, text}, with one JSON line:
// {functions, handlers, quiet} as indexers/README.md describes code_regions, or null for a file it does
// not read. Functions are named as extract.mjs names them (shapes.mjs), so today's match.
import { createInterface } from "node:readline";
import { isInlineFunction, lineOf, nameOf, ts } from "./compiler.mjs";
import { functionName, functionValue, holderName, HTTP_METHODS, parameterTypes, writtenStart } from "./shapes.mjs";

const NEXT_METHODS = new Set(["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"]);

function regions(path, text) {
	if (!/\.[mc]?tsx?$/.test(path) || path.endsWith(".d.ts")) return null;
	const kind = path.endsWith("x") ? ts.ScriptKind.TSX : ts.ScriptKind.TS;
	const file = ts.createSourceFile(path, text, ts.ScriptTarget.Latest, true, kind);
	const functions = [];
	const handlers = [];
	const nextRoute = /(^|\/)app\/(.*\/)?route\.[mc]?tsx?$/.test(path);

	function add(name, range, parameters, ctx) {
		const start = writtenStart(file, range);
		const found = {
			name,
			owner: ctx.owner,
			outer: ctx.outer,
			types: parameterTypes(file, parameters),
			first: lineOf(file, start),
			last: lineOf(file, Math.max(start, range.end - 1)),
		};
		functions.push(found);
		if (nextRoute && ctx.outer == null && ctx.owner == null && NEXT_METHODS.has(name))
			handlers.push({ method: name, path, function: name, first: found.first, last: found.last });
		return found;
	}

	function visit(node, ctx) {
		if (ts.isClassDeclaration(node) || ts.isClassExpression(node)) {
			const owner = node.name?.text ?? "";
			for (const member of node.members) {
				const value = ts.isPropertyDeclaration(member) ? functionValue(member.initializer) : null;
				const name = ts.isConstructorDeclaration(member) ? "<init>" : functionName(file, member);
				const inside = { owner, outer: ctx.outer };
				if (name) {
					add(name, member, member, inside);
					visitBody(member, { owner: null, outer: name });
				} else if (value) {
					const holder = nameOf(file, member.name);
					add(holder, member, value, inside);
					visitBody(value, { owner: null, outer: holder });
				} else ts.forEachChild(member, (child) => visit(child, ctx));
			}
			return;
		}
		if (ts.isFunctionDeclaration(node) && node.body) {
			const name = functionName(file, node);
			add(name, node, node, ctx);
			return visitBody(node, { owner: null, outer: name });
		}
		const value =
			ts.isVariableDeclaration(node) || ts.isPropertyAssignment(node) || ts.isExportAssignment(node)
				? functionValue(node.initializer ?? node.expression)
				: null;
		if (value) {
			const name = holderName(file, node);
			add(name, node, value, { owner: null, outer: ctx.outer });
			return visitBody(value, { owner: null, outer: name });
		}
		if (ts.isMethodDeclaration(node) && ts.isObjectLiteralExpression(node.parent)) {
			const name = functionName(file, node);
			add(name, node, node, { owner: null, outer: ctx.outer });
			return visitBody(node, { owner: null, outer: name });
		}
		if (ts.isCallExpression(node)) handler(node, ctx);
		ts.forEachChild(node, (child) => visit(child, ctx));
	}

	function visitBody(fn, ctx) {
		for (const p of fn.parameters ?? []) if (p.initializer) visit(p.initializer, ctx);
		if (fn.body) visit(fn.body, ctx);
	}

	// `app.get("/users", handler)`: a call named for an HTTP method, with a path and something to run.
	function handler(call, ctx) {
		const callee = call.expression;
		if (!ts.isPropertyAccessExpression(callee) || !HTTP_METHODS.has(callee.name.text) || call.arguments.length < 2) return;
		const first = call.arguments[0];
		const last = call.arguments.at(-1);
		if (!ts.isStringLiteralLike(first) || !first.text.startsWith("/")) return;
		if (!isInlineFunction(last) && !ts.isIdentifier(last) && !ts.isPropertyAccessExpression(last) && !ts.isCallExpression(last)) return;
		const start = call.getStart(file);
		const method = callee.name.text === "all" ? "ANY" : callee.name.text.toUpperCase();
		handlers.push({
			method,
			path: first.text,
			function: ctx.outer ?? "<top level>",
			first: lineOf(file, start),
			last: lineOf(file, call.end - 1),
		});
	}

	for (const statement of file.statements) visit(statement, { owner: null, outer: null });
	return { functions, handlers, quiet: quietLines(file, text) };
}

/** Lines with no code on them: only space or a comment. */
function quietLines(file, text) {
	const code = new Set();
	const scanner = ts.createScanner(ts.ScriptTarget.Latest, true, file.languageVariant, text);
	for (let token = scanner.scan(); token !== ts.SyntaxKind.EndOfFileToken; token = scanner.scan()) {
		const first = lineOf(file, scanner.getTokenStart());
		const last = lineOf(file, Math.max(scanner.getTokenStart(), scanner.getTokenEnd() - 1));
		for (let line = first; line <= last; line++) code.add(line);
	}
	const total = file.getLineStarts().length;
	const quiet = [];
	for (let line = 1; line <= total; line++) if (!code.has(line)) quiet.push(line);
	return quiet;
}

const lines = createInterface({ input: process.stdin });
lines.on("line", (line) => {
	let answer = null;
	try {
		const { path, text } = JSON.parse(line);
		answer = regions(path, text);
	} catch (problem) {
		process.stderr.write(`code_regions: ${problem}\n`);
	}
	process.stdout.write(`${JSON.stringify(answer)}\n`);
});
