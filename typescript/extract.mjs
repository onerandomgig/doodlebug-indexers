// Reads a TypeScript repository with the type checker and writes what it found as JSON.
//
//     node extract.mjs request.json
//
// The request names the repository's folder (`root`), the source files to read (`files`, paths in the
// repository), its tsconfig.json files (`configs`), how its own packages are imported (`paths`, as in
// tsconfig, since a checkout has no node_modules to find them in) and where to write (`out`).
//
// Each tsconfig.json is one program, checked with its own options. A file is read once, by the first
// program that includes it; files no tsconfig includes are read together with default options.
import { readFileSync, writeFileSync } from "node:fs";
import { dirname, join, relative } from "node:path";
import { ts } from "./compiler.mjs";
import { Collector } from "./walk.mjs";

const request = JSON.parse(readFileSync(process.argv[2], "utf8"));
const root = request.root;
const wanted = new Set(request.files.map((path) => join(root, path)));

const DEFAULTS = {
	target: ts.ScriptTarget.ES2022,
	module: ts.ModuleKind.ESNext,
	moduleResolution: ts.ModuleResolutionKind.Bundler,
	jsx: ts.JsxEmit.Preserve,
	allowJs: false,
	strict: true,
};

/** A tsconfig's options as the checker needs them here: nothing emitted, and the repository's packages findable. */
function prepared(options) {
	return {
		...options,
		noEmit: true,
		skipLibCheck: true,
		ignoreDeprecations: "6.0",
		paths: { ...request.paths, ...(options.paths ?? {}) },
	};
}

function configProgram(config) {
	const path = join(root, config);
	const parsed = ts.getParsedCommandLineOfConfigFile(path, {}, { ...ts.sys, onUnRecoverableConfigFileDiagnostic: () => {} });
	if (!parsed) return null;
	const files = parsed.fileNames.filter((f) => wanted.has(f));
	if (!files.length) return null;
	const options = prepared(parsed.options);
	if (!parsed.options.paths) options.pathsBasePath = dirname(path);
	return ts.createProgram({ rootNames: files, options });
}

const collector = new Collector();
const done = new Set();

function readProgram(program) {
	const checker = program.getTypeChecker();
	for (const file of program.getSourceFiles()) {
		if (!wanted.has(file.fileName) || done.has(file.fileName)) continue;
		done.add(file.fileName);
		collector.read(checker, file, relative(root, file.fileName));
	}
}

for (const config of request.configs) {
	const program = configProgram(config);
	if (program) readProgram(program);
	process.stdout.write(`Read ${config}\n`);
}
const rest = [...wanted].filter((f) => !done.has(f));
if (rest.length) readProgram(ts.createProgram({ rootNames: rest, options: prepared(DEFAULTS) }));

// ---------- declaration ids to positions ----------

function functionOf(id) {
	if (id == null) return null;
	if (id.startsWith("class:")) return collector.classes.get(id.slice(6)) ?? null;
	return collector.byId.get(id) ?? collector.classes.get(id) ?? null;
}

for (const fn of collector.functions) {
	fn.implementations = [];
	fn.sites = fn.sites.map((site) => {
		const target = functionOf(site.target);
		return target == null ? { ...site, target: null } : { ...site, target, name: null };
	});
}
for (const [fn, ids] of collector.overrides)
	for (const id of ids) {
		const base = collector.byId.get(id);
		if (base != null && base !== fn) collector.functions[base].implementations.push(fn);
	}
const paths = new Map(collector.files.map((f, i) => [join(root, f.path), i]));
for (const file of collector.files) {
	file.imports = file.imports.map((f) => paths.get(f)).filter((i) => i != null);
	file.exports = Object.fromEntries(
		Object.entries(file.exports)
			.map(([name, id]) => [name, functionOf(id)])
			.filter(([, fn]) => fn != null),
	);
}

/** A route registration's ids as positions: a handler or router function, or the variable a router is held in. */
function resolvedArgument(arg) {
	if (arg.ref) {
		const fn = functionOf(arg.ref);
		return fn != null ? { fn } : { receiver: arg.ref };
	}
	if (arg.calls) {
		const fn = functionOf(arg.calls);
		return fn != null ? { returnedBy: fn } : { other: true };
	}
	if (arg.options?.handler) return { options: { ...arg.options, handler: resolvedArgument(arg.options.handler) } };
	return arg;
}

for (const route of collector.routes) {
	route.args = route.args.map(resolvedArgument);
	const parameter = route.receiver.parameter;
	if (parameter) parameter.fn = functionOf(parameter.fn) ?? functionOf(parameter.holder ?? null);
}

// A tRPC procedure is placed like a route registration: its resolver, in the function the router is made in.
const procedures = collector.routers.flatMap((router, index) =>
	router.procedures.map((p) => ({ ...p, router: index, holder: router.holder, args: p.args.map(resolvedArgument) })),
);
for (const router of collector.routers) delete router.procedures;
// An entry of a table of named handlers is placed the same way: its handler, in the function the table is made in.
const messages = collector.messages.map((m) => ({ ...m, args: m.args.map(resolvedArgument) }));
for (const entry of collector.decorated) for (const d of entry.decorators) d.args = d.args.map(resolvedArgument);

writeFileSync(
	request.out,
	JSON.stringify({
		files: collector.files,
		types: collector.types,
		functions: collector.functions,
		routes: collector.routes,
		tables: collector.tables,
		decorated: collector.decorated,
		settings: collector.settings,
		routers: collector.routers,
		procedures,
		messages,
	}),
);
process.stdout.write(`${collector.files.length} files, ${collector.types.length} types, ${collector.functions.length} functions.\n`);
