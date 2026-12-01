// What a call runs, as the type checker resolved it, and, for a call out of the repository, what it calls.
//
// A call into the repository's own code resolves to a declaration. A call out of it, into a package the
// checkout has not installed, does not: its package is found from the import the call's receiver comes
// from, one step back at most (`pool.query()` where `const pool = new Pool()` and Pool is imported from
// "pg" is "pg.query").
import { ts } from "./compiler.mjs";

/** A declaration's id: its file and where it starts. The same in every program that reads the file. */
export function idOf(node) {
	const file = node.getSourceFile();
	return `${file.fileName}:${node.getStart(file)}`;
}

function unwrap(node) {
	while (
		node &&
		(ts.isParenthesizedExpression(node) ||
			ts.isAsExpression(node) ||
			ts.isNonNullExpression(node) ||
			ts.isAwaitExpression(node) ||
			ts.isSatisfiesExpression(node) ||
			ts.isTypeAssertionExpression(node))
	)
		node = node.expression;
	return node;
}

/** The symbol an expression names, through any import alias. */
export function symbolOf(checker, node) {
	let symbol;
	try {
		symbol = checker.getSymbolAtLocation(ts.isPropertyAccessExpression(node) ? node.name : node);
	} catch {
		return undefined;
	}
	if (symbol && symbol.flags & ts.SymbolFlags.Alias) {
		const aliased = checker.getAliasedSymbol(symbol);
		if (aliased?.declarations?.length) return aliased;
	}
	return symbol;
}

/** The declaration a call runs, or undefined when the checker does not know it. */
export function calledDeclaration(checker, call) {
	let declaration;
	try {
		declaration = checker.getResolvedSignature(call)?.declaration;
	} catch {
		declaration = undefined;
	}
	if (declaration && ts.isJSDocSignature?.(declaration)) declaration = undefined;
	if (!declaration) {
		const callee = ts.isJsxOpeningLikeElement(call) ? call.tagName : call.expression ?? call.tag;
		declaration = symbolOf(checker, callee)?.declarations?.[0];
	}
	// An overload's signature has no body; the declaration with the body is what runs.
	if (declaration && (ts.isFunctionDeclaration(declaration) || ts.isMethodDeclaration(declaration)) && !declaration.body) {
		const symbol = declaration.symbol ?? (declaration.name && checker.getSymbolAtLocation(declaration.name));
		declaration = symbol?.declarations?.find((d) => d.body) ?? declaration;
	}
	return declaration;
}

/** `a.b().c` as its root, `a`, and the names after it, ["b", "c"]. `this.x` counts as the root. */
export function chainOf(expression) {
	const names = [];
	let node = unwrap(expression);
	for (;;) {
		if (ts.isCallExpression(node)) node = unwrap(node.expression);
		else if (ts.isPropertyAccessExpression(node) && node.expression.kind !== ts.SyntaxKind.ThisKeyword) {
			names.unshift(node.name.text);
			node = unwrap(node.expression);
		} else if (ts.isElementAccessExpression(node)) {
			const key = node.argumentExpression;
			names.unshift(ts.isStringLiteral(key) ? key.text : "[]");
			node = unwrap(node.expression);
		} else return { root: node, names };
	}
}

function specifierOf(declaration) {
	let node = declaration;
	while (node && !ts.isImportDeclaration(node) && !ts.isImportEqualsDeclaration(node)) node = node.parent;
	if (!node) return null;
	const specifier = ts.isImportDeclaration(node) ? node.moduleSpecifier : node.moduleReference?.expression;
	if (!specifier || !ts.isStringLiteral(specifier)) return null;
	const text = specifier.text.replace(/^node:/, "");
	return text.startsWith(".") ? null : text;
}

/** The imported name an import binding stands for: `Pool` in `import { Pool } from "pg"`, else null. */
function importedName(declaration) {
	if (ts.isImportSpecifier(declaration)) return (declaration.propertyName ?? declaration.name).text;
	return null;
}

/**
 * The package a value comes from: "pg" for `pool` in `const pool = new Pool()` with Pool imported from "pg".
 * Follows an import into the repository's own code, a variable's initializer, and a parameter's or
 * property's declared type, a few steps at most. Null when it is not from a package.
 */
export function originOf(checker, node, depth = 0) {
	if (!node || depth > 4) return null;
	node = unwrap(node);
	if (ts.isCallExpression(node) || ts.isNewExpression(node)) return originOf(checker, chainOf(node.expression).root, depth + 1);
	if (ts.isBinaryExpression(node))
		return originOf(checker, node.left, depth + 1) ?? originOf(checker, node.right, depth + 1);
	if (ts.isPropertyAccessExpression(node) && node.expression.kind !== ts.SyntaxKind.ThisKeyword)
		return originOf(checker, chainOf(node).root, depth + 1);
	if (!ts.isIdentifier(node) && !ts.isPropertyAccessExpression(node)) return null;
	let symbol;
	try {
		symbol = checker.getSymbolAtLocation(ts.isPropertyAccessExpression(node) ? node.name : node);
	} catch {
		return null;
	}
	if (!symbol) return null;
	if (symbol.flags & ts.SymbolFlags.Alias) {
		const binding = symbol.declarations?.[0];
		const aliased = checker.getAliasedSymbol(symbol);
		const inside = aliased?.declarations?.find((d) => !d.getSourceFile().isDeclarationFile);
		if (inside) return declarationOrigin(checker, inside, depth + 1);
		return binding ? specifierOf(binding) : null;
	}
	const declaration = symbol.valueDeclaration ?? symbol.declarations?.[0];
	return declaration ? declarationOrigin(checker, declaration, depth + 1) : null;
}

function declarationOrigin(checker, declaration, depth) {
	if (declaration.getSourceFile().isDeclarationFile) return null;
	if (ts.isVariableDeclaration(declaration) || ts.isPropertyDeclaration(declaration) || ts.isParameter(declaration)) {
		if (declaration.type && ts.isTypeReferenceNode(declaration.type)) {
			const name = declaration.type.typeName;
			const found = originOf(checker, ts.isIdentifier(name) ? name : name.left, depth);
			if (found) return found;
		}
		return declaration.initializer ? originOf(checker, declaration.initializer, depth) : null;
	}
	return null;
}

/** The package a declaration in a .d.ts file belongs to, from its path, or null for TypeScript's own lib. */
function packageOfFile(fileName) {
	if (/\/typescript\/lib\/lib\.[\w.]+\.d\.ts$/.test(fileName)) return null;
	const found = fileName.match(/node_modules\/((?:@[^/]+\/)?[^/]+)\//);
	return found ? found[1].replace(/^@types\//, "") : null;
}

function rootName(root) {
	if (ts.isIdentifier(root)) return root.text;
	if (ts.isPropertyAccessExpression(root)) return root.name.text;
	if (root.kind === ts.SyntaxKind.ThisKeyword) return "this";
	return "";
}

/** A call's name as written, without its arguments: `db.select.from` for `db.select().from(t)`. */
export function writtenName(callee) {
	const { root, names } = chainOf(callee);
	return [rootName(root), ...names].filter(Boolean).join(".");
}

/**
 * A name for a call the repository does not declare, such as "pg.query", "fetch" or "Array.map".
 * `declaration` is what the checker found, in a .d.ts file, or undefined.
 */
export function externalName(checker, file, callee, declaration) {
	const { root, names } = chainOf(callee);
	const written = writtenName(callee);
	if (declaration) {
		const where = packageOfFile(declaration.getSourceFile().fileName);
		// A call or construct signature has no name of its own: `new Error()` is called by what is written.
		if (!declaration.name || !ts.isIdentifier(declaration.name)) return [where, written].filter(Boolean).join(".");
		const container = declaration.parent;
		const containerName = container?.name && ts.isIdentifier(container.name) ? container.name.text : null;
		return [where, containerName, declaration.name.text].filter(Boolean).join(".");
	}
	const origin = originOf(checker, root);
	if (origin) {
		const binding = ts.isIdentifier(root) ? symbolBinding(checker, root) : null;
		const imported = binding ? importedName(binding) : null;
		return [origin, imported, ...names].filter(Boolean).join(".");
	}
	return written || file.text.slice(callee.getStart(file), callee.end);
}

function symbolBinding(checker, identifier) {
	try {
		const symbol = checker.getSymbolAtLocation(identifier);
		return symbol && symbol.flags & ts.SymbolFlags.Alias ? symbol.declarations?.[0] : null;
	} catch {
		return null;
	}
}
