// Loads the TypeScript compiler this indexer pins (package.json), from wherever indexer.py installed it.
// ATLAS_TYPESCRIPT_HOME names that folder; without it, the compiler is looked for beside this file.
import { createRequire } from "node:module";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const home = process.env.ATLAS_TYPESCRIPT_HOME || dirname(fileURLToPath(import.meta.url));
export const ts = createRequire(join(home, "package.json"))("typescript");

/** The 1-based line a position is on. */
export function lineOf(file, position) {
	return file.getLineAndCharacterOfPosition(position).line + 1;
}

/** The node's text as written. */
export function textOf(file, node) {
	return file.text.slice(node.getStart(file), node.end);
}

/** The /** ... *\/ comment just before a node, as one line of words, or "". */
export function docBefore(file, node) {
	const comments = ts.getLeadingCommentRanges(file.text, node.pos) ?? [];
	const last = comments.at(-1);
	if (!last || !file.text.startsWith("/**", last.pos)) return "";
	const inside = file.text.slice(last.pos + 3, last.end - 2);
	return inside
		.replace(/^\s*\* ?/gm, "")
		.replace(/\s+/g, " ")
		.trim();
}

/** A function's name for a property name node: `get`, `"quoted"`, `[computed]`. */
export function nameOf(file, name) {
	if (!name) return null;
	if (ts.isIdentifier(name) || ts.isPrivateIdentifier(name) || ts.isStringLiteral(name) || ts.isNumericLiteral(name))
		return name.text;
	return textOf(file, name);
}

/** True for a function written inline as a value: `() => {}` or `function () {}`. */
export function isInlineFunction(node) {
	return ts.isArrowFunction(node) || ts.isFunctionExpression(node);
}
