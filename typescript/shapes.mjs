// What a declaration is called and what its parameters are, read from the syntax alone.
// extract.mjs and regions.mjs both use these, so a function today and the same function in the text
// a commit removed are named the same way (atlas/changes.py matches them by name, class and types).
import { isInlineFunction, nameOf, ts } from "./compiler.mjs";

/** A parameter's type as one simple name: `Request` for `express.Request`, `Array` for `string[]`. */
export function simpleType(file, typeNode) {
	if (!typeNode) return "any";
	if (ts.isTypeReferenceNode(typeNode)) {
		const name = typeNode.typeName;
		return ts.isIdentifier(name) ? name.text : name.right.text;
	}
	if (ts.isArrayTypeNode(typeNode) || ts.isTupleTypeNode(typeNode)) return "Array";
	if (ts.isFunctionTypeNode(typeNode) || ts.isConstructorTypeNode(typeNode)) return "Function";
	if (ts.isTypeLiteralNode(typeNode) || ts.isMappedTypeNode(typeNode)) return "object";
	if (ts.isUnionTypeNode(typeNode)) return typeNode.types.map((t) => simpleType(file, t)).join("|");
	if (ts.isLiteralTypeNode(typeNode)) return typeNode.literal.kind === ts.SyntaxKind.NullKeyword ? "null" : "literal";
	if (ts.isParenthesizedTypeNode(typeNode)) return simpleType(file, typeNode.type);
	return file.text.slice(typeNode.getStart(file), typeNode.end).replace(/[^\w]/g, "") || "any";
}

/** The simple names of a function's parameter types, in order. */
export function parameterTypes(file, fn) {
	return (fn.parameters ?? []).map((p) => simpleType(file, p.type));
}

/** A function-like node, or the variable or property that holds one: what calls resolve to. */
export function functionValue(node) {
	let value = node;
	while (value && (ts.isParenthesizedExpression(value) || ts.isAsExpression(value) || ts.isSatisfiesExpression(value)))
		value = value.expression;
	return value && isInlineFunction(value) ? value : null;
}

/** The name a declaration is called by, or null for one that is not a named function. */
export function functionName(file, node) {
	if (ts.isFunctionDeclaration(node)) return node.name?.text ?? "default";
	if (ts.isConstructorDeclaration(node)) return "<init>";
	if (ts.isGetAccessorDeclaration(node)) return `<get-${nameOf(file, node.name)}>`;
	if (ts.isSetAccessorDeclaration(node)) return `<set-${nameOf(file, node.name)}>`;
	if (ts.isMethodDeclaration(node) || ts.isMethodSignature(node)) return nameOf(file, node.name);
	return null;
}

/** For `const save = () => {}`, `handle = () => {}` in a class, `save: () => {}` in an object: its name. */
export function holderName(file, node) {
	if (ts.isVariableDeclaration(node) && ts.isIdentifier(node.name)) return node.name.text;
	if (ts.isPropertyDeclaration(node) || ts.isPropertyAssignment(node)) return nameOf(file, node.name);
	if (ts.isExportAssignment(node)) return "default";
	return null;
}

/** The start of a declaration as written: `export const save = ...` starts at `export`. */
export function writtenStart(file, node) {
	if (ts.isVariableDeclaration(node)) {
		const statement = node.parent?.parent;
		if (statement && ts.isVariableStatement(statement) && statement.declarationList.declarations.length === 1)
			return statement.getStart(file);
	}
	return node.getStart(file);
}

/** The node a declaration's comment sits before. */
export function commentedNode(node) {
	if (ts.isVariableDeclaration(node) && node.parent?.parent && ts.isVariableStatement(node.parent.parent))
		return node.parent.parent;
	return node;
}

export const HTTP_METHODS = new Set(["get", "post", "put", "patch", "delete", "head", "options", "all"]);
