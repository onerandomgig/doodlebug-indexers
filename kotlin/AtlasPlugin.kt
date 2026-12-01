@file:OptIn(org.jetbrains.kotlin.compiler.plugin.ExperimentalCompilerApi::class,
    org.jetbrains.kotlin.ir.symbols.UnsafeDuringIrConstructionAPI::class)

package atlas

import java.io.File
import java.io.PrintWriter
import org.jetbrains.kotlin.backend.common.extensions.IrGenerationExtension
import org.jetbrains.kotlin.backend.common.extensions.IrPluginContext
import org.jetbrains.kotlin.compiler.plugin.CompilerPluginRegistrar
import org.jetbrains.kotlin.config.CompilerConfiguration
import org.jetbrains.kotlin.ir.IrElement
import org.jetbrains.kotlin.ir.IrStatement
import org.jetbrains.kotlin.ir.declarations.*
import org.jetbrains.kotlin.ir.expressions.*
import org.jetbrains.kotlin.ir.types.*
import org.jetbrains.kotlin.ir.util.fileOrNull
import org.jetbrains.kotlin.ir.util.fqNameWhenAvailable
import org.jetbrains.kotlin.ir.visitors.IrVisitorVoid
import org.jetbrains.kotlin.ir.visitors.acceptChildrenVoid
import org.jetbrains.kotlin.ir.visitors.acceptVoid

class AtlasRegistrar : CompilerPluginRegistrar() {
    override val pluginId = "local.code.atlas"
    override val supportsK2 = true
    override fun ExtensionStorage.registerExtensions(configuration: CompilerConfiguration) {
        IrGenerationExtension.registerExtension(AtlasIndex)
    }
}

private fun typeName(type: IrType): String {
    val classifier = (type as? IrSimpleType)?.classifier
    return when (classifier) {
        is org.jetbrains.kotlin.ir.symbols.IrClassSymbol -> classifier.owner.fqNameWhenAvailable?.asString() ?: "local"
        is org.jetbrains.kotlin.ir.symbols.IrTypeParameterSymbol -> "#" + classifier.owner.index
        else -> "?"
    }
}

private fun IrFunction.key(): String {
    val name = fqNameWhenAvailable?.asString() ?: this.name.asString()
    val types = parameters.filter { it.kind != IrParameterKind.DispatchReceiver }
    return name + "(" + types.joinToString(",") { typeName(it.type) } + ")"
}

// The indexer marks the top of the checkout with this file, so paths can be written relative to it
// whatever the repository's layout is.
private const val ROOT_MARKER = ".atlas-root"
private val roots = HashMap<String, String?>()

private fun rootOf(directory: File?): String? {
    if (directory == null) return null
    return roots.getOrPut(directory.path) {
        if (File(directory, ROOT_MARKER).isFile) directory.path else rootOf(directory.parentFile)
    }
}

/** A source file's path from the top of the repository, or null when it is outside it. */
private fun repositoryPath(name: String): String? {
    val source = File(name).absoluteFile
    val root = rootOf(source.parentFile) ?: return null
    return source.path.removePrefix("$root/")
}

private fun location(declaration: IrDeclaration): String {
    val file = declaration.fileOrNull ?: return ""
    val path = repositoryPath(file.fileEntry.name) ?: return ""
    return path + "@" + declaration.startOffset
}

/** Each parameter's default when it is a literal: "null", "true" or "false"; "?" for any other default, "" for none. */
private fun defaults(function: IrFunction): String =
    function.parameters.filter { it.kind != IrParameterKind.DispatchReceiver }.joinToString(",") {
        val default = it.defaultValue?.expression
        when {
            default == null -> ""
            default is IrConst && (default.kind == IrConstKind.Null || default.value is Boolean) -> default.value.toString()
            else -> "?"
        }
    }

/** A value seen through the casts the compiler adds on its own, such as after a smart cast. */
private fun unwrapped(expression: IrExpression?): IrExpression? =
    if (expression is IrTypeOperatorCall && expression.operator in setOf(
            IrTypeOperator.IMPLICIT_CAST, IrTypeOperator.IMPLICIT_NOTNULL, IrTypeOperator.IMPLICIT_COERCION_TO_UNIT)
    ) unwrapped(expression.argument) else expression

/** True for code that never finishes normally: return, throw, break, continue, or a call that returns Nothing. */
private fun exits(expression: IrExpression?): Boolean = when (val e = unwrapped(expression)) {
    is IrReturn, is IrThrow, is IrBreakContinue -> true
    is IrCall -> e.type.isNothing()
    is IrBlock -> e.origin == null && e.statements.lastOrNull().let { it is IrExpression && exits(it) }
    else -> false
}

private fun clean(value: Any?): String = value.toString().replace("\\", "\\\\")
    .replace("\t", "\\t").replace("\n", "\\n").replace("\r", "\\r")

private class Recorder(private val out: PrintWriter) : IrVisitorVoid() {
    private fun row(vararg fields: Any?) = out.println(fields.joinToString("\t", transform = ::clean))
    private var owner = ""
    private var enclosingClass = ""
    // The constructors of the class being read. Its init blocks and property initializers run in them.
    private var constructors = listOf<String>()
    // True while reading an init block or a property initializer, outside any function.
    private var building = false
    private var inPropertyInitializer = false
    // True inside a lambda or function reference that a property initializer keeps as a value, to be run
    // later: `val check = { ... }`, `Pool(open = ::connect)`, `by lazy { ... }`. Building does not run it.
    // The exceptions, in runAtOnce, are known from the compiler's types, never from a function's name.
    private var keptForLater = false
    // Lambdas and references that run at once: those handed to an inline function, such as apply or forEach,
    // and builder blocks.
    private val runAtOnce = HashSet<IrElement>()

    // What is known, at the call being read, about the parameters of the function it is in: the code
    // around it runs it only when parameter `index` is "null", "!null", "true" or "false". Only plain
    // shapes count: `if (p != null)`, `if (flag)`, `!flag`, `&&`, `||`, `p?.let { }`, `when` branches,
    // and an earlier `if (p == null) return` or `p ?: return` in the same block. Anything else is not known.
    private var function: IrFunction? = null
    private var guards = listOf<Pair<Int, String>>()
    // Local vals that hold a parameter unchanged, as the compiler writes `p?.let` and `p ?: return`.
    private val aliases = HashMap<IrValueDeclaration, Pair<IrFunction, Int>>()

    // ---------- annotations, properties and type arguments, for framework adapters (indexers/jvm/) ----------

    /** One A row per annotation: its class, its values as JSON, and the annotations its own class carries. */
    private fun annotationRows(id: String, annotations: List<IrConstructorCall>) {
        for (annotation in annotations) {
            val type = annotation.symbol.owner.parent as? IrClass ?: continue
            val meta = LinkedHashSet<String>()
            metaAnnotations(type, meta, 0)
            row("A", id, type.fqNameWhenAvailable?.asString() ?: type.name.asString(), annotationJson(annotation),
                meta.joinToString("|"))
        }
    }

    private fun metaAnnotations(type: IrClass, found: MutableSet<String>, depth: Int) {
        if (depth > 3) return
        for (annotation in type.annotations) {
            val holder = annotation.symbol.owner.parent as? IrClass ?: continue
            val name = holder.fqNameWhenAvailable?.asString() ?: continue
            if (name.startsWith("java.lang.annotation.") || name.startsWith("kotlin.") || !found.add(name)) continue
            metaAnnotations(holder, found, depth + 1)
        }
    }

    private fun annotationJson(annotation: IrConstructorCall): String {
        val parameters = annotation.symbol.owner.parameters
        return parameters.indices.mapNotNull { index ->
            val value = annotation.arguments.getOrNull(index) ?: return@mapNotNull null
            quoted(parameters[index].name.asString()) + ":" + annotationValue(value)
        }.joinToString(",", "{", "}")
    }

    private fun annotationValue(value: IrElement): String = when (value) {
        is IrConst -> when (val v = value.value) {
            is String -> quoted(v)
            is Char -> quoted(v.toString())
            null -> "null"
            else -> v.toString()
        }
        is IrVararg -> value.elements.joinToString(",", "[", "]") { annotationValue(it) }
        is IrGetEnumValue -> quoted(value.symbol.owner.name.asString())
        is IrClassReference -> quoted(typeName(value.classType))
        is IrConstructorCall -> {
            val type = (value.symbol.owner.parent as? IrClass)?.fqNameWhenAvailable?.asString().orEmpty()
            val body = annotationJson(value)
            "{" + quoted("@") + ":" + quoted(type) + (if (body == "{}") "}" else "," + body.substring(1))
        }
        else -> "null"
    }

    private fun quoted(text: String): String = buildString {
        append('"')
        for (c in text) when {
            c == '"' || c == '\\' -> append('\\').append(c)
            c < ' ' -> append("\\u%04x".format(c.code))
            else -> append(c)
        }
        append('"')
    }

    /**
     * One V row per property with a backing field: its type, its type's arguments, and its annotations,
     * which Kotlin puts on the property, its field, or the constructor parameter it is set from.
     */
    private fun propertyRow(classId: String, property: IrProperty) {
        val field = property.backingField ?: return
        if (property.startOffset < 0 || property.isDelegated) return
        val id = location(property) + ":" + property.name.asString()
        val arguments = (field.type as? IrSimpleType)?.arguments.orEmpty()
        row("V", id, property.startOffset, property.endOffset, property.name.asString(), typeName(field.type), classId,
            arguments.joinToString("|", transform = ::argumentName), "")
        val parameter = (unwrapped(field.initializer?.expression) as? IrGetValue)?.symbol?.owner as? IrValueParameter
        annotationRows(id, property.annotations + field.annotations + parameter?.annotations.orEmpty())
    }

    private fun argumentName(argument: IrTypeArgument): String = (argument as? IrTypeProjection)?.type?.let(::typeName) ?: "?"

    override fun visitElement(element: IrElement) = element.acceptChildrenVoid(this)

    /** Reads [body] as code of its own: a class, or a function, whatever encloses it. */
    private fun fresh(body: () -> Unit) {
        val wasBuilding = building
        val wasInitializer = inPropertyInitializer
        val wasKept = keptForLater
        val wasGuards = guards
        building = false
        inPropertyInitializer = false
        keptForLater = false
        guards = listOf()
        body()
        building = wasBuilding
        inPropertyInitializer = wasInitializer
        keptForLater = wasKept
        guards = wasGuards
    }

    override fun visitClass(declaration: IrClass) {
        if (declaration.startOffset < 0 || declaration.origin.name != "DEFINED") return
        val id = location(declaration)
        val name = declaration.name.asString()
        row("C", id, declaration.startOffset, declaration.endOffset, name,
            declaration.kind.name, enclosingClass, declaration.fqNameWhenAvailable?.asString() ?: name,
            declaration.superTypes.joinToString("|") { typeName(it) })
        annotationRows(id, declaration.annotations)
        for (superType in declaration.superTypes) {
            val arguments = (superType as? IrSimpleType)?.arguments.orEmpty()
            if (arguments.isNotEmpty()) row("G", id, typeName(superType), arguments.joinToString("|", transform = ::argumentName))
        }
        declaration.declarations.filterIsInstance<IrProperty>().forEach { propertyRow(id, it) }
        val parent = enclosingClass
        val oldOwner = owner
        val oldConstructors = constructors
        enclosingClass = id
        owner = ""
        constructors = constructorsRunningInit(declaration)
        val oldFunction = function
        function = null
        fresh { declaration.acceptChildrenVoid(this) }
        function = oldFunction
        owner = oldOwner
        constructors = oldConstructors
        enclosingClass = parent
    }

    /** The primary constructor, or with none every secondary one, since each of those runs the init blocks. */
    private fun constructorsRunningInit(declaration: IrClass): List<String> {
        val declared = declaration.declarations.filterIsInstance<IrConstructor>()
            .filter { it.startOffset >= 0 && it.origin.name == "DEFINED" }
        val running = declared.filter { it.isPrimary }.ifEmpty { declared }
        return running.map { location(it) + ":" + it.name.asString() }
    }

    // An init block and a property initializer belong to no function, but run while the object is built,
    // so their calls are recorded as the constructor's.
    override fun visitAnonymousInitializer(declaration: IrAnonymousInitializer) = whileBuilding(declaration, false)
    override fun visitField(declaration: IrField) = whileBuilding(declaration, true)

    private fun whileBuilding(declaration: IrDeclaration, propertyInitializer: Boolean) {
        val wasBuilding = building
        val wasInitializer = inPropertyInitializer
        building = owner.isEmpty()
        inPropertyInitializer = propertyInitializer
        declaration.acceptChildrenVoid(this)
        building = wasBuilding
        inPropertyInitializer = wasInitializer
    }

    /** Reads a lambda or a function reference, which a property initializer may keep instead of running. */
    private fun readValue(expression: IrExpression, record: () -> Unit = {}) {
        val wasKept = keptForLater
        keptForLater = keptForLater || (inPropertyInitializer && expression !in runAtOnce)
        record()
        expression.acceptChildrenVoid(this)
        keptForLater = wasKept
    }

    override fun visitFunctionExpression(expression: IrFunctionExpression) = readValue(expression)

    override fun visitFunction(declaration: IrFunction) {
        val name = declaration.name.asString()
        if (declaration.origin.name.contains("LAMBDA") || name.startsWith("<anonymous")) {
            declaration.acceptChildrenVoid(this)
            return
        }
        if (declaration.startOffset < 0) return
        if (declaration.origin.name !in setOf("DEFINED", "LOCAL_FUNCTION")) {
            return
        }
        val id = location(declaration) + ":" + name
        val overrides = (declaration as? IrSimpleFunction)?.overriddenSymbols.orEmpty()
        row("F", id, declaration.startOffset, declaration.endOffset, name,
            declaration.key(), enclosingClass, owner, declaration.body?.startOffset ?: -1,
            overrides.joinToString("|") { it.owner.key() }, defaults(declaration))
        annotationRows(id, declaration.annotations)
        val previous = owner
        val previousFunction = function
        owner = id
        function = declaration
        fresh { declaration.acceptChildrenVoid(this) }
        owner = previous
        function = previousFunction
    }

    private fun call(target: IrFunction, expression: IrExpression, kind: String) {
        if (expression.startOffset < 0 || keptForLater) return
        // A call in an init block or a property initializer is the constructor's. The last column says so,
        // because it sits outside the constructor's own text.
        val callers = if (building) constructors else listOf(owner).filter { it.isNotEmpty() }
        if (callers.isEmpty()) return
        val name = target.name.asString()
        if (name.startsWith("<get-") || name.startsWith("<set-")) {
            // Implicit property accessors are not functions a human can navigate.
            if (target.origin.name != "DEFINED") return
        }
        val loc = location(target)
        // A function reference passes nothing yet: its arguments come when it is run.
        val passed = if ((kind == "call" || kind == "construct") && expression is IrMemberAccessExpression<*>) {
            arguments(target, expression)
        } else {
            ""
        }
        val known = if (building) "" else guards.distinct().joinToString(",") { (index, test) -> "$index:$test" }
        // The static types the call is made on and given, for framework adapters such as Spring Data's.
        val access = expression as? IrMemberAccessExpression<*>
        val receiver = access?.let { call ->
            target.parameters.indexOfFirst { it.kind == IrParameterKind.DispatchReceiver }
                .takeIf { it >= 0 }?.let { call.arguments.getOrNull(it)?.type }?.let(::typeName)
        }.orEmpty()
        val given = if (kind == "call" || kind == "construct") access?.let { call ->
            target.parameters.indices.filter { target.parameters[it].kind == IrParameterKind.Regular }
                .joinToString(",") { call.arguments.getOrNull(it)?.type?.let(::typeName) ?: "" }
        }.orEmpty() else ""
        for (caller in callers) {
            row("E", caller, expression.startOffset, expression.endOffset, target.key(),
                if (loc.isEmpty()) "" else "$loc:$name", kind, if (building) "class body" else "", passed, known,
                receiver, given)
        }
    }

    /** The parameter of the function being read that [expression] is, unchanged, or null. */
    private fun parameterIndex(expression: IrExpression?): Int? {
        val value = (unwrapped(expression) as? IrGetValue)?.symbol?.owner ?: return null
        aliases[value]?.let { (holder, index) -> return index.takeIf { holder == function } }
        val own = function?.parameters?.filter { it.kind != IrParameterKind.DispatchReceiver } ?: return null
        return own.indexOf(value).takeIf { it >= 0 }
    }

    /**
     * What a call passes for each of the callee's parameters, comma-separated: "null", "true" or "false"
     * for a literal, "-" when it is left out so the default applies, "p<n>" for the caller's own parameter
     * n handed on unchanged, "" for anything else.
     */
    private fun arguments(target: IrFunction, expression: IrMemberAccessExpression<*>): String {
        if (building) return ""
        val values = target.parameters.indices.filter { target.parameters[it].kind != IrParameterKind.DispatchReceiver }
            .map { position ->
                val argument = expression.arguments.getOrNull(position)
                val literal = unwrapped(argument) as? IrConst
                when {
                    argument == null -> "-"
                    literal != null && (literal.kind == IrConstKind.Null || literal.value is Boolean) -> literal.value.toString()
                    else -> parameterIndex(argument)?.let { "p$it" } ?: ""
                }
            }
        return if (values.all { it.isEmpty() }) "" else values.joinToString(",")
    }

    /** The one fact that [condition] being true is exactly, such as `p == null`, `flag` or `!flag`. */
    private fun test(condition: IrExpression): Pair<Int, String>? {
        val call = unwrapped(condition) as? IrCall
        val name = call?.symbol?.owner?.fqNameWhenAvailable?.asString()
        if (call == null) {
            val index = parameterIndex(condition) ?: return null
            return if (unwrapped(condition)!!.type.isBoolean()) index to "true" else null
        }
        if (name == "kotlin.Boolean.not") return call.arguments.getOrNull(0)?.let(::test)?.let(::negated)
        if (name != "kotlin.internal.ir.EQEQ" && name != "kotlin.internal.ir.EQEQEQ") return null
        val (left, right) = (call.arguments.getOrNull(0) to call.arguments.getOrNull(1))
        for ((value, other) in listOf(left to right, right to left)) {
            val index = parameterIndex(value) ?: continue
            val literal = unwrapped(other) as? IrConst ?: continue
            if (literal.kind == IrConstKind.Null) return index to "null"
            if (literal.value is Boolean && unwrapped(value)!!.type.isBoolean()) return index to literal.value.toString()
        }
        return null
    }

    private fun negated(fact: Pair<Int, String>): Pair<Int, String> = fact.first to when (fact.second) {
        "null" -> "!null"
        "!null" -> "null"
        "true" -> "false"
        else -> "true"
    }

    /** Facts that hold where [condition] is true. `a && b` holds both a's and b's. */
    private fun whenTrue(condition: IrExpression): List<Pair<Int, String>> {
        val e = unwrapped(condition)
        if (e is IrWhen && e.origin == IrStatementOrigin.ANDAND && e.branches.size == 2)
            return whenTrue(e.branches[0].condition) + whenTrue(e.branches[0].result)
        if (e is IrCall && e.symbol.owner.fqNameWhenAvailable?.asString() == "kotlin.Boolean.not")
            return e.arguments.getOrNull(0)?.let(::whenFalse).orEmpty()
        return listOfNotNull(test(condition))
    }

    /** Facts that hold where [condition] is false. `a || b` false holds both a's and b's opposites. */
    private fun whenFalse(condition: IrExpression): List<Pair<Int, String>> {
        val e = unwrapped(condition)
        if (e is IrWhen && e.origin == IrStatementOrigin.OROR && e.branches.size == 2)
            return whenFalse(e.branches[0].condition) + whenFalse(e.branches[1].result)
        if (e is IrCall && e.symbol.owner.fqNameWhenAvailable?.asString() == "kotlin.Boolean.not")
            return e.arguments.getOrNull(0)?.let(::whenTrue).orEmpty()
        return listOfNotNull(test(condition)?.let(::negated))
    }

    private fun <T> guarded(facts: List<Pair<Int, String>>, body: () -> T): T {
        val was = guards
        guards = guards + facts
        try {
            return body()
        } finally {
            guards = was
        }
    }

    // A branch runs only when its condition is true and every earlier one was false.
    override fun visitWhen(expression: IrWhen) {
        var before = listOf<Pair<Int, String>>()
        for (branch in expression.branches) {
            guarded(before) { branch.condition.acceptVoid(this) }
            guarded(before + whenTrue(branch.condition)) { branch.result.acceptVoid(this) }
            before = before + whenFalse(branch.condition)
        }
    }

    override fun visitVariable(declaration: IrVariable) {
        val holder = function
        if (!declaration.isVar && holder != null)
            parameterIndex(declaration.initializer)?.let { aliases[declaration] = holder to it }
        super.visitVariable(declaration)
    }

    /**
     * What holds after [statement] finishes normally, when it is a first branch that leaves, as in
     * `if (p == null) return` or `val x = p ?: return`.
     */
    private fun afterwards(statement: IrStatement): List<Pair<Int, String>> = when (statement) {
        is IrVariable -> statement.initializer?.let(::afterwards).orEmpty()
        is IrTypeOperatorCall ->
            if (statement.operator == IrTypeOperator.IMPLICIT_COERCION_TO_UNIT) afterwards(statement.argument) else listOf()
        is IrWhen -> statement.branches.firstOrNull()
            ?.takeIf { it !is IrElseBranch && exits(it.result) }?.let { whenFalse(it.condition) }.orEmpty()
        is IrBlock -> if (statement.origin == IrStatementOrigin.ELVIS) statement.statements.flatMap(::afterwards) else listOf()
        else -> listOf()
    }

    private fun readInOrder(statements: List<IrStatement>) {
        val was = guards
        for (statement in statements) {
            statement.acceptVoid(this)
            guards = guards + afterwards(statement)
        }
        guards = was
    }

    override fun visitBlockBody(body: IrBlockBody) = readInOrder(body.statements)
    override fun visitContainerExpression(expression: IrContainerExpression) = readInOrder(expression.statements)

    /**
     * True for a builder block: a lambda whose only input is the thing it configures, as in
     * `HttpClient { install(...) }` or `Json { encodeDefaults = true }`, typed `T.() -> Unit`. The function
     * it is handed to runs it to set that thing up. A callback is shaped differently: it is given values,
     * as in `onCall { call -> ... }`, or it suspends, as a request handler or a coroutine body does.
     */
    private fun isBuilderBlock(argument: IrExpression?): Boolean {
        val lambda = (argument as? IrFunctionExpression)?.function ?: return false
        val receivers = lambda.parameters.count { it.kind == IrParameterKind.ExtensionReceiver }
        val values = lambda.parameters.count { it.kind == IrParameterKind.Regular }
        return receivers == 1 && values == 0 && !lambda.isSuspend
    }

    override fun visitCall(expression: IrCall) {
        val target = expression.symbol.owner
        if (target.isInline) runAtOnce.addAll(expression.arguments.filterNotNull())
        runAtOnce.addAll(expression.arguments.filter(::isBuilderBlock).filterNotNull())
        inEvaluationOrder(expression) {
            call(target, expression, "call")
            heldReference(target, expression)?.let { (held, kind) -> call(held, expression, kind) }
        }
    }

    /**
     * Running a function a property holds, as in `matches(secret, hash)` with
     * `private val matches: (String, String) -> Boolean = AgentApiKeyToken()::matches`, runs the function
     * the property was given: a call to it, kind "held". Only a `val` counts, set from a function
     * reference where it is declared, or from a constructor parameter whose default is one; the second
     * is kind "held default:<n>", n being the parameter, since a caller may pass another function.
     */
    private fun heldReference(target: IrFunction, expression: IrCall): Pair<IrFunction, String>? {
        if (target.name.asString() != "invoke") return null
        val receiver = target.parameters.indexOfFirst { it.kind == IrParameterKind.DispatchReceiver }
        val holder = unwrapped(expression.arguments.getOrNull(receiver))
        val property = when (holder) {
            is IrCall -> (holder.symbol.owner as? IrSimpleFunction)?.correspondingPropertySymbol?.owner
            is IrGetField -> holder.symbol.owner.correspondingPropertySymbol?.owner
            else -> null
        } ?: return null
        if (property.isVar || property.isFakeOverride) return null
        val value = unwrapped(property.backingField?.initializer?.expression)
        referenced(value)?.let { return it to "held" }
        val parameter = (value as? IrGetValue)?.symbol?.owner as? IrValueParameter ?: return null
        val constructor = parameter.parent as? IrConstructor ?: return null
        val held = referenced(unwrapped(parameter.defaultValue?.expression)) ?: return null
        val index = constructor.parameters.filter { it.kind != IrParameterKind.DispatchReceiver }.indexOf(parameter)
        return held to "held default:$index"
    }

    private fun referenced(value: IrExpression?): IrFunction? = when (value) {
        is IrFunctionReference -> value.symbol.owner
        is IrRichFunctionReference -> value.reflectionTargetSymbol?.owner as? IrFunction
        else -> null
    }
    override fun visitConstructorCall(expression: IrConstructorCall) {
        runAtOnce.addAll(expression.arguments.filter(::isBuilderBlock).filterNotNull())
        inEvaluationOrder(expression) { call(expression.symbol.owner, expression, "construct") }
    }

    /**
     * Records a call in the order it runs: its receiver and arguments are worked out before it, so
     * the calls inside them come first, as in register(receiveBody()). A lambda passed to it runs when
     * the callee runs it, so the calls inside a lambda come after.
     */
    private fun inEvaluationOrder(expression: IrMemberAccessExpression<*>, record: () -> Unit) {
        val (lambdas, values) = expression.arguments.filterNotNull().partition { it is IrFunctionExpression }
        values.forEach { it.acceptVoid(this) }
        record()
        lambdas.forEach { it.acceptVoid(this) }
    }
    override fun visitFunctionReference(expression: IrFunctionReference) =
        readValue(expression) { call(expression.symbol.owner, expression, "reference") }
    override fun visitRichFunctionReference(expression: IrRichFunctionReference) =
        readValue(expression) { expression.reflectionTargetSymbol?.owner?.let { call(it, expression, "reference") } }
}

private object AtlasIndex : IrGenerationExtension {
    override fun generate(moduleFragment: IrModuleFragment, pluginContext: IrPluginContext) {
        for (file in moduleFragment.files) {
            val source = File(file.fileEntry.name).absoluteFile
            val root = rootOf(source.parentFile)
            val relative = repositoryPath(file.fileEntry.name)
            if (!source.isFile || root == null || relative == null) continue
            val destination = File(root, ".atlas-ir/$relative.tsv")
            destination.parentFile.mkdirs()
            destination.printWriter().use { out ->
                out.println("P\t\t" + file.packageFqName.asString())
                file.acceptChildrenVoid(Recorder(out))
            }
        }
    }
}
