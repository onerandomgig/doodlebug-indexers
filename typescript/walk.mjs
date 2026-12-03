// Reads one source file with the type checker: its classes and functions, and every call each function
// makes, resolved to the declaration it runs.
//
// What counts as a function: a function, method, constructor, getter or setter, and a function written
// inline as the value of a variable, a class property or an object's property (`const save = () => {}`).
// Any other inline function, such as a callback handed to `map` or to a web server, belongs to the
// function it is written in, as in the Kotlin indexer. Code at the top of a file, outside any function,
// runs when the file is first imported: it is the file's "<top level>" function.
// A class's "<init>" holds its constructor and the code in its property initializers and static blocks.
import { docBefore, isInlineFunction, lineOf, nameOf, ts } from "./compiler.mjs";
import { calledDeclaration, externalName, idOf, symbolOf, writtenName } from "./resolve.mjs";
import { commentedNode, functionName, functionValue, holderName, parameterTypes, writtenStart } from "./shapes.mjs";
import { drizzleTable, modelSite, routeSite } from "./sites.mjs";
import { decoratorsOf, messageTable, settingSite, trpcRouter } from "./entries.mjs";

/**
 * Collects declarations and calls across all files. `functions[i].sites` hold each call as
 * { target: a declaration id, or null, name, line, kind, start, end, handedOver }; extract.mjs turns
 * the ids into positions in `functions` once every file is read.
 */
export class Collector {
	constructor() {
		this.files = [];
		this.types = [];
		this.functions = [];
		this.routes = [];
		this.tables = [];
		this.decorated = []; // { type, fn (null for the class itself), decorators }
		this.settings = [];
		this.routers = [];
		this.messages = []; // entries of tables of named handlers (entries.mjs messageTable)
		this.byId = new Map(); // declaration id -> function index
		this.classes = new Map(); // class declaration id -> its <init> function index
		this.overrides = []; // [function index, ids of the declarations it overrides]
		this.keys = new Set();
	}

	/** Read one file. `path` is its path in the repository; `stem` is that path without its extension. */
	read(checker, file, path) {
		const fileIndex = this.files.length;
		const record = { path, imports: [], exports: {} };
		this.files.push(record);
		if (usesServer(file.statements)) record.useServer = true;
		new FileWalk(this, checker, file, fileIndex, path).run();
		record.imports = importsOf(checker, file);
		record.exports = exportsOf(checker, file);
		const module = checker.getSymbolAtLocation(file);
		record.exportsSomething = !!module && checker.getExportsOfModule(module).length > 0;
	}
}

class FileWalk {
	constructor(collector, checker, file, fileIndex, path) {
		Object.assign(this, { collector, checker, file, fileIndex, path });
		this.stem = path.replace(/\.(d\.)?[mc]?tsx?$/, "").replaceAll("/", ".");
		this.topLevel = null;
	}

	run() {
		for (const statement of this.file.statements) {
			this.statement = statement;
			this.visit(statement, { holder: null, owner: null, handed: false });
		}
		if (this.topLevel != null) this.placeTopLevel();
	}

	/** The top level runs from its first statement that makes a call to its last, not the whole file:
	 * atlas/domain.py reads a function's text for SQL, and the file's other functions are not this one's. */
	placeTopLevel() {
		const fn = this.collector.functions[this.topLevel];
		fn.line = lineOf(this.file, fn.start);
		fn.endLine = lineOf(this.file, Math.max(fn.start, fn.end - 1));
	}

	// ---------- declarations ----------

	addType(node, kind, ctx) {
		const name = node.name?.text ?? "<anonymous>";
		const types = this.collector.types;
		const parent = ctx.owner;
		const start = node.getStart(this.file);
		types.push({
			file: this.fileIndex,
			name,
			qualified: `${this.stem}.${parent != null ? `${types[parent].name}.` : ""}${name}`,
			kind,
			parent,
			supers: (node.heritageClauses ?? []).flatMap((h) => h.types.map((t) => this.file.text.slice(t.getStart(this.file), t.end))),
			doc: docBefore(this.file, node),
			line: lineOf(this.file, start),
			endLine: lineOf(this.file, Math.max(start, node.end - 1)),
			start,
			end: node.end,
		});
		return types.length - 1;
	}

	addFunction(node, name, ctx, { range = node, owner = ctx.owner, parameters = node } = {}) {
		const functions = this.collector.functions;
		const start = writtenStart(this.file, range);
		const types = parameterTypes(this.file, parameters);
		const ownerName = owner != null ? `${this.collector.types[owner].name}.` : "";
		let key = `${this.stem}.${ownerName}${name}(${types.join(",")})`;
		for (let n = 2; this.collector.keys.has(key); n++) key = `${this.stem}.${ownerName}${name}#${n}(${types.join(",")})`;
		this.collector.keys.add(key);
		functions.push({
			file: this.fileIndex,
			name,
			key,
			owner,
			outer: ctx.holder != null && ctx.holder !== this.topLevel ? ctx.holder : null,
			doc: docBefore(this.file, commentedNode(range)),
			line: lineOf(this.file, start),
			endLine: lineOf(this.file, Math.max(start, range.end - 1)),
			start,
			end: range.end,
			takesFunction: (parameters.parameters ?? []).some((p) => this.isFunctionParameter(p)),
			sites: [],
		});
		const index = functions.length - 1;
		if (usesServer(node.body?.statements)) functions[index].useServer = true;
		this.collector.byId.set(idOf(node), index);
		if (range !== node) this.collector.byId.set(idOf(range), index);
		return index;
	}

	isFunctionParameter(parameter) {
		if (parameter.type && (ts.isFunctionTypeNode(parameter.type) || ts.isConstructorTypeNode(parameter.type))) return true;
		try {
			return this.checker.getTypeAtLocation(parameter).getCallSignatures().length > 0;
		} catch {
			return false;
		}
	}

	topLevelFunction() {
		if (this.topLevel == null) {
			const functions = this.collector.functions;
			const key = `${this.stem}.<top level>()`;
			this.collector.keys.add(key);
			functions.push({
				file: this.fileIndex,
				name: "<top level>",
				key,
				owner: null,
				outer: null,
				doc: "",
				line: 1,
				endLine: 1,
				start: this.file.end,
				end: 0,
				takesFunction: false,
				topLevel: true,
				sites: [],
			});
			this.topLevel = functions.length - 1;
		}
		return this.topLevel;
	}

	/** Declare a class: its type, its <init>, and each member. */
	visitClass(node, ctx) {
		const type = this.addType(node, ts.isClassLike(node) && hasModifier(node, ts.SyntaxKind.AbstractKeyword) ? "abstract_class" : "class", ctx);
		this.decorate(type, null, node);
		const written = node.members.find((m) => ts.isConstructorDeclaration(m) && m.body);
		const init = written
			? this.addFunction(written, "<init>", ctx, { owner: type })
			: this.addFunction(node, "<init>", ctx, { owner: type, parameters: { parameters: [] } });
		this.collector.classes.set(idOf(node), init);
		if (node.name) this.collector.classes.set(idOf(node.name), init);
		const inside = { holder: init, owner: type, handed: false };
		for (const clause of node.heritageClauses ?? []) for (const t of clause.types) this.visit(t.expression, inside);
		for (const member of node.members) {
			const value = ts.isPropertyDeclaration(member) ? functionValue(member.initializer) : null;
			if (ts.isConstructorDeclaration(member)) {
				if (member.body) this.visitBody(member, { holder: init, owner: null, handed: false });
			} else if (functionName(this.file, member)) {
				const fn = this.addFunction(member, functionName(this.file, member), ctx, { owner: type });
				this.overridesOf(fn, node, member);
				this.decorate(type, fn, member);
				this.visitBody(member, { holder: fn, owner: null, handed: false });
			} else if (value) {
				const fn = this.addFunction(value, nameOf(this.file, member.name), ctx, { range: member, owner: type });
				this.overridesOf(fn, node, member);
				this.visitBody(value, { holder: fn, owner: null, handed: false });
			} else {
				ts.forEachChild(member, (child) => this.visit(child, inside));
			}
		}
		return type;
	}

	/** Note a class's or a method's decorators, where a framework such as Nest finds its entry points. */
	decorate(type, fn, node) {
		const decorators = decoratorsOf(this.checker, this.file, node);
		if (decorators.length) this.collector.decorated.push({ type, fn, decorators });
	}

	visitInterface(node, ctx) {
		const type = this.addType(node, "interface", ctx);
		for (const member of node.members) {
			if (ts.isMethodSignature(member)) this.addFunction(member, nameOf(this.file, member.name), ctx, { owner: type });
			else if (ts.isPropertySignature(member) && member.type && ts.isFunctionTypeNode(member.type)) {
				const fn = this.addFunction(member, nameOf(this.file, member.name), ctx, { owner: type, parameters: member.type });
				this.collector.byId.set(idOf(member.type), fn);
			}
		}
	}

	/** Note what a class member overrides or implements, to be matched once every file is read. */
	overridesOf(fn, classNode, member) {
		const name = member.name && nameOf(this.file, member.name);
		if (!name) return;
		const ids = [];
		for (const clause of classNode.heritageClauses ?? [])
			for (const t of clause.types) {
				try {
					const base = this.checker.getTypeAtLocation(t);
					const property = base.getProperty(name);
					for (const d of property?.declarations ?? []) ids.push(idOf(d));
				} catch {
					// a base type the checker cannot read has nothing to match
				}
			}
		if (ids.length) this.collector.overrides.push([fn, ids]);
	}

	// ---------- walking ----------

	visitBody(fn, ctx) {
		for (const p of fn.parameters ?? []) if (p.initializer) this.visit(p.initializer, ctx);
		if (fn.body) this.visit(fn.body, ctx);
	}

	visit(node, ctx) {
		if (!node) return;
		const file = this.file;
		if (ts.isFunctionDeclaration(node)) {
			if (!node.body) return;
			const fn = this.addFunction(node, functionName(file, node), ctx);
			return this.visitBody(node, { holder: fn, owner: null, handed: false });
		}
		if (ts.isClassDeclaration(node) || ts.isClassExpression(node)) return void this.visitClass(node, ctx);
		if (ts.isInterfaceDeclaration(node)) return this.visitInterface(node, ctx);
		if (ts.isEnumDeclaration(node)) {
			this.addType(node, "enum_class", ctx);
			return ts.forEachChild(node, (child) => this.visit(child, ctx));
		}
		if (ts.isTypeAliasDeclaration(node)) {
			if (ts.isTypeLiteralNode(node.type)) this.addType(node, "type", ctx);
			return;
		}
		if (ts.isModuleDeclaration(node) && node.flags & ts.NodeFlags.Ambient) return;
		if (ts.isImportDeclaration(node) || ts.isImportEqualsDeclaration(node) || ts.isTypeNode(node)) return;
		if (ts.isVariableDeclaration(node)) {
			const table = drizzleTable(file, node);
			if (table) this.collector.tables.push({ ...table, file: this.path });
		}
		if (ts.isObjectLiteralExpression(node)) {
			const entries = messageTable(this.checker, file, node, this.holderOf(ctx));
			if (entries) this.collector.messages.push(...entries);
		}

		const value =
			ts.isVariableDeclaration(node) || ts.isPropertyAssignment(node) || ts.isExportAssignment(node)
				? functionValue(node.initializer ?? node.expression)
				: null;
		if (value) {
			const fn = this.addFunction(value, holderName(file, node), ctx, { range: node, owner: null });
			if (ts.isPropertyAssignment(node)) this.handOver(node, value, holderName(file, node), ctx);
			return this.visitBody(value, { holder: fn, owner: null, handed: false });
		}
		if (ts.isMethodDeclaration(node) && ts.isObjectLiteralExpression(node.parent)) {
			const fn = this.addFunction(node, functionName(file, node), ctx, { owner: null });
			this.handOver(node, node, functionName(file, node), ctx);
			return this.visitBody(node, { holder: fn, owner: null, handed: false });
		}
		if (ts.isVariableDeclaration(node) && node.initializer && ts.isClassExpression(node.initializer)) {
			return void this.visitClass(node.initializer, ctx);
		}
		if (isInlineFunction(node)) {
			// A function given to someone else with values to work on is a callback: they run it later.
			const handed = ctx.handed || (node.parameters.length > 0 && isHandedOver(node));
			return this.visitBody(node, { ...ctx, handed });
		}
		if (ts.isCallExpression(node) || ts.isNewExpression(node) || ts.isTaggedTemplateExpression(node) || ts.isJsxOpeningLikeElement(node))
			this.recordCall(node, ctx);
		else if (isValueUse(node)) this.recordReference(node, ctx);
		ts.forEachChild(node, (child) => this.visit(child, ctx));
	}

	/** A function written in the options handed to a call, `Bun.serve({ fetch(req) { ... } })`, is run by
	 * whoever was given the options. The code making that call is where it starts, so it calls it. */
	handOver(property, fn, name, ctx) {
		const options = property.parent;
		const call = options.parent;
		if (!(ts.isCallExpression(call) || ts.isNewExpression(call)) || !call.arguments?.includes(options)) return;
		this.site({ ...ctx, handed: true }, property, idOf(fn), name, "call");
	}

	holderOf(ctx) {
		return ctx.holder ?? this.topLevelFunction();
	}

	site(ctx, node, target, name, kind) {
		const start = node.getStart(this.file);
		const holder = this.holderOf(ctx);
		if (holder === this.topLevel) {
			const fn = this.collector.functions[holder];
			fn.start = Math.min(fn.start, this.statement.getStart(this.file));
			fn.end = Math.max(fn.end, this.statement.end);
		}
		this.collector.functions[holder].sites.push({
			target,
			name,
			line: lineOf(this.file, start),
			kind,
			start,
			end: node.end,
			handedOver: ctx.handed,
		});
	}

	recordCall(node, ctx) {
		const checker = this.checker;
		if (ts.isJsxOpeningLikeElement(node) && /^[a-z]/.test(node.tagName.getText(this.file))) return; // a DOM element
		const declaration = calledDeclaration(checker, node);
		const kind = ts.isNewExpression(node) ? "construct" : "call";
		let target = null;
		if (declaration && !declaration.getSourceFile().isDeclarationFile) {
			const owner = ts.isConstructorDeclaration(declaration) ? declaration.parent : declaration;
			target = ts.isClassLike(owner) ? `class:${idOf(owner)}` : idOf(declaration);
		}
		const callee = ts.isJsxOpeningLikeElement(node) ? node.tagName : node.expression ?? node.tag;
		// The name is kept for a target too, in case it is declared in a file this indexer does not read.
		const name = target
			? writtenName(callee)
			: externalName(checker, this.file, callee, declaration?.getSourceFile().isDeclarationFile ? declaration : undefined);
		this.site(ctx, node, target, name, kind);
		if (ts.isCallExpression(node)) {
			const holder = this.holderOf(ctx);
			const route = routeSite(checker, this.file, node, holder);
			if (route) this.collector.routes.push(route);
			const model = modelSite(checker, this.file, node);
			if (model) this.collector.functions[holder].models = [...(this.collector.functions[holder].models ?? []), model];
			const setting = settingSite(checker, this.file, node, holder);
			if (setting) this.collector.settings.push(setting);
			const router = trpcRouter(checker, this.file, node, holder);
			if (router) this.collector.routers.push(router);
		}
	}

	recordReference(node, ctx) {
		const symbol = symbolOf(this.checker, node);
		const declaration = symbol?.valueDeclaration ?? symbol?.declarations?.[0];
		if (!declaration || declaration.getSourceFile().isDeclarationFile) return;
		const value = ts.isVariableDeclaration(declaration) || ts.isPropertyDeclaration(declaration) ? functionValue(declaration.initializer) : null;
		if (value || ts.isFunctionDeclaration(declaration) || ts.isMethodDeclaration(declaration))
			this.site(ctx, node, idOf(declaration), writtenName(node), "reference");
	}
}

/** True for code that starts with the "use server" directive: a server action, or a file of them (React, Next.js). */
function usesServer(statements) {
	for (const statement of statements ?? []) {
		if (!ts.isExpressionStatement(statement) || !ts.isStringLiteral(statement.expression)) return false;
		if (statement.expression.text === "use server") return true;
	}
	return false;
}

function hasModifier(node, kind) {
	return (ts.getModifiers?.(node) ?? []).some((m) => m.kind === kind);
}

/** True for an inline function passed as an argument or as a JSX attribute's value. */
function isHandedOver(fn) {
	let parent = fn.parent;
	while (parent && ts.isParenthesizedExpression(parent)) parent = parent.parent;
	if (!parent) return false;
	if (ts.isJsxExpression(parent)) return true;
	return (ts.isCallExpression(parent) || ts.isNewExpression(parent)) && parent.arguments.includes(fn);
}

/** True for a name used as a value where a function may be handed on: `app.get("/", list)`, `onClick={save}`. */
function isValueUse(node) {
	if (!ts.isIdentifier(node) && !ts.isPropertyAccessExpression(node)) return false;
	const parent = node.parent;
	if (!parent) return false;
	if ((ts.isCallExpression(parent) || ts.isNewExpression(parent)) && parent.arguments?.includes(node)) return true;
	if (ts.isJsxExpression(parent) || ts.isArrayLiteralExpression(parent) || ts.isShorthandPropertyAssignment(parent)) return true;
	if (ts.isPropertyAssignment(parent) && parent.initializer === node) return true;
	if (ts.isReturnStatement(parent) || ts.isExportAssignment(parent)) return true;
	if (ts.isVariableDeclaration(parent) && parent.initializer === node) return true;
	return false;
}

/** The repository's files this file imports for what they run, not only for their types. */
function importsOf(checker, file) {
	const found = new Set();
	for (const statement of file.statements) {
		const specifier = ts.isImportDeclaration(statement) || ts.isExportDeclaration(statement) ? statement.moduleSpecifier : null;
		if (!specifier || statement.importClause?.isTypeOnly || statement.isTypeOnly) continue;
		const target = checker.getSymbolAtLocation(specifier)?.valueDeclaration;
		if (target && ts.isSourceFile(target) && !target.isDeclarationFile) found.add(target.fileName);
	}
	// A file loaded when it is needed, `lazy(() => import("./pages/Home"))`, is imported all the same.
	const visit = (node) => {
		if (ts.isCallExpression(node) && node.expression.kind === ts.SyntaxKind.ImportKeyword && node.arguments.length === 1) {
			const target = checker.getSymbolAtLocation(node.arguments[0])?.valueDeclaration;
			if (target && ts.isSourceFile(target) && !target.isDeclarationFile) found.add(target.fileName);
		}
		ts.forEachChild(node, visit);
	};
	visit(file);
	return [...found];
}

/** What the file exports by name, for the exports that are functions: name -> declaration id. */
function exportsOf(checker, file) {
	const exports = {};
	const module = checker.getSymbolAtLocation(file);
	if (!module) return exports;
	for (const symbol of checker.getExportsOfModule(module)) {
		const real = symbol.flags & ts.SymbolFlags.Alias ? checker.getAliasedSymbol(symbol) : symbol;
		const declaration = real?.valueDeclaration ?? real?.declarations?.[0];
		if (declaration && !declaration.getSourceFile().isDeclarationFile) exports[symbol.name] = idOf(declaration);
	}
	return exports;
}
