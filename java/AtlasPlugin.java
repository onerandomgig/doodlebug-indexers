package atlas;

import com.sun.source.tree.*;
import com.sun.source.util.*;
import java.io.File;
import java.io.IOException;
import java.io.PrintWriter;
import java.nio.file.Files;
import java.util.*;
import javax.lang.model.element.*;
import javax.lang.model.type.*;
import javax.lang.model.util.Elements;
import javax.lang.model.util.Types;

/**
 * A javac plugin (-Xplugin:CodeAtlas). After javac has attributed a class, it writes down every class,
 * method, constructor, field and call as javac resolved them, in the rows the Kotlin plugin writes
 * (indexers/kotlin/AtlasPlugin.kt), to .atlas-ir/<path>.java.tsv at the top of the checkout. So a call is
 * the method javac chose, overloads and inheritance included, never a guess from its name.
 *
 * Rows, tab-separated: P package; C class; F method or constructor; E call; V field; A annotation on a
 * class, method or field; G a supertype's type arguments, as in JpaRepository<Owner, Integer>.
 */
public final class AtlasPlugin implements Plugin {
    @Override public String getName() { return "CodeAtlas"; }

    @Override public void init(JavacTask task, String... args) {
        Trees trees = Trees.instance(task);
        Map<CompilationUnitTree, StringBuilder> written = new HashMap<>();
        task.addTaskListener(new TaskListener() {
            @Override public void finished(TaskEvent event) {
                if (event.getKind() == TaskEvent.Kind.ANALYZE && event.getTypeElement() != null) {
                    CompilationUnitTree unit = event.getCompilationUnit();
                    String path = repositoryPath(unit);
                    if (path == null) return;
                    StringBuilder out = written.computeIfAbsent(unit, u -> new StringBuilder(
                        "P\t\t" + (u.getPackageName() == null ? "" : u.getPackageName().toString()) + "\n"));
                    ClassTree top = trees.getTree(event.getTypeElement());
                    if (top != null) {
                        new Recorder(task, trees, unit, path, out).scan(trees.getPath(unit, top), null);
                    }
                    // A file with several top-level classes is analyzed once per class: written again each time.
                    save(unit, out);
                }
            }
        });
    }

    // The indexer marks the top of the checkout with this file, so paths are written relative to it.
    private static final String ROOT_MARKER = ".atlas-root";
    private static final Map<String, String> roots = new HashMap<>();

    private static String rootOf(File directory) {
        if (directory == null) return null;
        String key = directory.getPath();
        if (roots.containsKey(key)) return roots.get(key);
        String found = new File(directory, ROOT_MARKER).isFile() ? key : rootOf(directory.getParentFile());
        roots.put(key, found);
        return found;
    }

    /** A source file's path from the top of the repository, or null when it is outside it. */
    static String repositoryPath(CompilationUnitTree unit) {
        if (!"file".equals(unit.getSourceFile().toUri().getScheme())) return null;
        File source = new File(unit.getSourceFile().toUri()).getAbsoluteFile();
        String root = rootOf(source.getParentFile());
        return root == null ? null : source.getPath().substring(root.length() + 1);
    }

    private static void save(CompilationUnitTree unit, StringBuilder rows) {
        File source = new File(unit.getSourceFile().toUri()).getAbsoluteFile();
        String root = rootOf(source.getParentFile());
        File destination = new File(root, ".atlas-ir/" + repositoryPath(unit) + ".tsv");
        destination.getParentFile().mkdirs();
        try {
            Files.writeString(destination.toPath(), rows);
        } catch (IOException e) {
            throw new RuntimeException(e);
        }
    }
}

/** Reads one top-level class and everything in it, writing rows as it goes. */
final class Recorder extends TreePathScanner<Void, Void> {
    private final Trees trees;
    private final Types types;
    private final Elements elements;
    private final CompilationUnitTree unit;
    private final SourcePositions positions;
    private final String path;
    private final StringBuilder out;

    private String enclosingClass = "";
    private TypeElement classElement;
    private String owner = "";
    private ExecutableElement method;
    // The constructors of the class being read that run its field initializers and initializer blocks:
    // all but those that start with this(...). Calls there are recorded as theirs.
    private List<String> constructors = List.of();
    // True while reading a field initializer or an initializer block, outside any method.
    private boolean building = false;
    // How many lambdas with parameters the code being read is in: a callback someone else runs later.
    private int callbackDepth = 0;

    Recorder(JavacTask task, Trees trees, CompilationUnitTree unit, String path, StringBuilder out) {
        this.trees = trees;
        this.types = task.getTypes();
        this.elements = task.getElements();
        this.unit = unit;
        this.positions = trees.getSourcePositions();
        this.path = path;
        this.out = out;
    }

    private void row(Object... fields) {
        StringJoiner line = new StringJoiner("\t");
        for (Object field : fields) line.add(clean(String.valueOf(field)));
        out.append(line).append('\n');
    }

    private static String clean(String value) {
        return value.replace("\\", "\\\\").replace("\t", "\\t").replace("\n", "\\n").replace("\r", "\\r");
    }

    private long start(Tree tree) { return positions.getStartPosition(unit, tree); }
    private long end(Tree tree) { return positions.getEndPosition(unit, tree); }

    // ---------- names ----------

    String typeName(TypeMirror type) {
        TypeMirror erased = types.erasure(type);
        switch (erased.getKind()) {
            case DECLARED: {
                Name name = ((TypeElement) ((DeclaredType) erased).asElement()).getQualifiedName();
                return name.length() == 0 ? "local" : name.toString();
            }
            case ARRAY: return typeName(((ArrayType) erased).getComponentType()) + "[]";
            case ERROR: return "?";
            default: return erased.toString();
        }
    }

    private String qualifiedName(Element element) {
        if (element instanceof TypeElement) {
            Name name = ((TypeElement) element).getQualifiedName();
            return name.length() == 0 ? "" : name.toString();
        }
        return "";
    }

    /** As the Kotlin plugin writes a function: pkg.Class.name(param types), a constructor's name being <init>. */
    String key(ExecutableElement function) {
        String holder = qualifiedName(function.getEnclosingElement());
        StringJoiner parameters = new StringJoiner(",", "(", ")");
        for (VariableElement parameter : function.getParameters()) parameters.add(typeName(parameter.asType()));
        return (holder.isEmpty() ? "" : holder + ".") + function.getSimpleName() + parameters;
    }

    /** Where a function is declared in this repository's source, as F rows name it, or "" when it is not. */
    private String functionId(ExecutableElement function) {
        TreePath declared = trees.getPath(function);
        if (declared == null) return "";
        String file = AtlasPlugin.repositoryPath(declared.getCompilationUnit());
        if (file == null) return "";
        long at = elements.getOrigin(function) == Elements.Origin.MANDATED || declared.getLeaf().getKind() != Tree.Kind.METHOD
            ? trees.getSourcePositions().getStartPosition(declared.getCompilationUnit(), trees.getTree(function.getEnclosingElement()))
            : trees.getSourcePositions().getStartPosition(declared.getCompilationUnit(), declared.getLeaf());
        return file + "@" + at + ":" + function.getSimpleName();
    }

    // ---------- declarations ----------

    @Override public Void visitClass(ClassTree node, Void unused) {
        Element found = trees.getElement(getCurrentPath());
        if (!(found instanceof TypeElement)) return null;
        TypeElement type = (TypeElement) found;
        String id = path + "@" + start(node);
        String name = type.getSimpleName().length() == 0 ? "<anonymous>" : type.getSimpleName().toString();
        String qualified = qualifiedName(type).isEmpty() ? name : qualifiedName(type);
        List<TypeMirror> supers = new ArrayList<>();
        if (type.getSuperclass().getKind() == TypeKind.DECLARED && !typeName(type.getSuperclass()).equals("java.lang.Object")) {
            supers.add(type.getSuperclass());
        }
        supers.addAll(type.getInterfaces());
        StringJoiner superNames = new StringJoiner("|");
        for (TypeMirror s : supers) superNames.add(typeName(s));
        row("C", id, start(node), end(node), name, kindOf(type), enclosingClass, qualified, superNames);
        annotations(id, type);
        for (TypeMirror s : supers) {
            List<? extends TypeMirror> arguments = ((DeclaredType) s).getTypeArguments();
            if (arguments.isEmpty()) continue;
            StringJoiner names = new StringJoiner("|");
            for (TypeMirror argument : arguments) names.add(typeName(argument));
            row("G", id, typeName(s), names);
        }

        String wasClass = enclosingClass, wasOwner = owner;
        TypeElement wasElement = classElement;
        ExecutableElement wasMethod = method;
        List<String> wasConstructors = constructors;
        boolean wasBuilding = building;
        int wasDepth = callbackDepth;
        enclosingClass = id;
        classElement = type;
        owner = "";
        method = null;
        building = false;
        callbackDepth = 0;
        constructors = constructorsRunningInitializers(node);
        for (Tree member : node.getMembers()) scan(member, null);
        enclosingClass = wasClass;
        classElement = wasElement;
        owner = wasOwner;
        method = wasMethod;
        constructors = wasConstructors;
        building = wasBuilding;
        callbackDepth = wasDepth;
        return null;
    }

    private static String kindOf(TypeElement type) {
        switch (type.getKind()) {
            case INTERFACE: return "INTERFACE";
            case ENUM: return "ENUM_CLASS";
            case ANNOTATION_TYPE: return "ANNOTATION_CLASS";
            case RECORD: return "RECORD";
            default: return "CLASS";
        }
    }

    private List<String> constructorsRunningInitializers(ClassTree node) {
        List<String> found = new ArrayList<>();
        for (Tree member : node.getMembers()) {
            if (!(member instanceof MethodTree)) continue;
            Element element = trees.getElement(new TreePath(getCurrentPath(), member));
            if (!(element instanceof ExecutableElement) || element.getKind() != ElementKind.CONSTRUCTOR) continue;
            if (!startsWithThis((MethodTree) member)) found.add(functionId((ExecutableElement) element));
        }
        found.removeIf(String::isEmpty);
        return found;
    }

    private static boolean startsWithThis(MethodTree constructor) {
        if (constructor.getBody() == null || constructor.getBody().getStatements().isEmpty()) return false;
        StatementTree first = constructor.getBody().getStatements().get(0);
        if (!(first instanceof ExpressionStatementTree)) return false;
        ExpressionTree call = ((ExpressionStatementTree) first).getExpression();
        return call instanceof MethodInvocationTree
            && ((MethodInvocationTree) call).getMethodSelect().toString().equals("this");
    }

    @Override public Void visitMethod(MethodTree node, Void unused) {
        Element found = trees.getElement(getCurrentPath());
        if (!(found instanceof ExecutableElement)) return null;
        ExecutableElement function = (ExecutableElement) found;
        String id = functionId(function);
        if (id.isEmpty()) return null;
        boolean generated = elements.getOrigin(function) == Elements.Origin.MANDATED;
        // A method an annotation processor added to the tree, such as a Lombok getter, has no place in the text.
        if (!generated && end(node) < 0) return null;
        // A constructor javac wrote, as for a class that declares none, takes the class's place.
        long from = generated ? start(trees.getTree(classElement)) : start(node);
        long to = generated ? from : end(node);
        long body = node.getBody() == null || generated ? -1 : start(node.getBody());
        row("F", id, from, to, function.getSimpleName(), key(function), enclosingClass, "", body,
            String.join("|", overridden(function)), "");
        annotations(id, function);
        if (generated || node.getBody() == null) return null;
        String wasOwner = owner;
        ExecutableElement wasMethod = method;
        owner = id;
        method = function;
        scan(node.getBody(), null);
        owner = wasOwner;
        method = wasMethod;
        return null;
    }

    /** The keys of the methods this one overrides directly: the nearest in each line of supertypes. */
    private List<String> overridden(ExecutableElement function) {
        if (function.getKind() != ElementKind.METHOD || function.getModifiers().contains(Modifier.STATIC)) return List.of();
        List<String> found = new ArrayList<>();
        Deque<TypeMirror> queue = new ArrayDeque<>(types.directSupertypes(classElement.asType()));
        Set<String> seen = new HashSet<>();
        while (!queue.isEmpty()) {
            TypeMirror next = queue.poll();
            if (next.getKind() != TypeKind.DECLARED || !seen.add(typeName(next))) continue;
            TypeElement holder = (TypeElement) ((DeclaredType) next).asElement();
            ExecutableElement match = null;
            for (Element member : holder.getEnclosedElements()) {
                if (member.getKind() == ElementKind.METHOD && member.getSimpleName().equals(function.getSimpleName())
                    && elements.overrides(function, (ExecutableElement) member, classElement)) {
                    match = (ExecutableElement) member;
                }
            }
            if (match != null) found.add(key(match));
            else queue.addAll(types.directSupertypes(next));
        }
        return found;
    }

    @Override public Void visitVariable(VariableTree node, Void unused) {
        Element found = trees.getElement(getCurrentPath());
        if (found == null || found.getKind() != ElementKind.FIELD) return super.visitVariable(node, unused);
        String id = path + "@" + start(node) + ":" + node.getName();
        TypeMirror type = found.asType();
        StringJoiner arguments = new StringJoiner("|");
        if (type.getKind() == TypeKind.DECLARED) {
            for (TypeMirror argument : ((DeclaredType) type).getTypeArguments()) arguments.add(typeName(argument));
        }
        Set<Modifier> modifiers = found.getModifiers();
        String flags = (modifiers.contains(Modifier.STATIC) ? "static " : "") + (modifiers.contains(Modifier.TRANSIENT) ? "transient" : "");
        row("V", id, start(node), end(node), node.getName(), typeName(type), enclosingClass, arguments, flags.trim());
        annotations(id, found);
        // A static field's initializer runs when the class is loaded, which no function stands for.
        if (node.getInitializer() != null && !modifiers.contains(Modifier.STATIC)) {
            whileBuilding(() -> scan(node.getInitializer(), null));
        }
        return null;
    }

    @Override public Void visitBlock(BlockTree node, Void unused) {
        boolean initializer = getCurrentPath().getParentPath().getLeaf() instanceof ClassTree;
        if (!initializer) return super.visitBlock(node, unused);
        if (!node.isStatic()) whileBuilding(() -> super.visitBlock(node, unused));
        return null;
    }

    private void whileBuilding(Runnable read) {
        boolean was = building;
        building = true;
        read.run();
        building = was;
    }

    // ---------- calls ----------

    private void call(Element target, Tree at, String kind, List<? extends ExpressionTree> arguments, String receiver) {
        if (!(target instanceof ExecutableElement)) return;
        ExecutableElement function = (ExecutableElement) target;
        List<String> callers = building ? constructors : owner.isEmpty() ? List.of() : List.of(owner);
        // A call javac wrote itself, such as the super() a constructor makes without saying so, has no end.
        if (callers.isEmpty() || end(at) < 0) return;
        String local = functionId(function);
        String passed = building || arguments == null ? "" : passed(function, arguments);
        StringJoiner argumentTypes = new StringJoiner(",");
        if (arguments != null) {
            for (ExpressionTree argument : arguments) {
                TypeMirror type = trees.getTypeMirror(new TreePath(getCurrentPath(), argument));
                argumentTypes.add(type == null ? "?" : typeName(type));
            }
        }
        for (String caller : callers) {
            row("E", caller, start(at), end(at), key(function), local, kind, building ? "class body" : "",
                passed, "", receiver, argumentTypes, callbackDepth > 0 ? "callback" : "");
        }
    }

    /** As the Kotlin plugin writes it: per parameter, a literal null, true or false, "p<n>" for the caller's own parameter n, else "". */
    private String passed(ExecutableElement target, List<? extends ExpressionTree> arguments) {
        if (arguments.size() != target.getParameters().size()) return "";
        List<String> values = new ArrayList<>();
        for (ExpressionTree argument : arguments) {
            String value = "";
            if (argument.getKind() == Tree.Kind.NULL_LITERAL) value = "null";
            else if (argument.getKind() == Tree.Kind.BOOLEAN_LITERAL) value = String.valueOf(((LiteralTree) argument).getValue());
            else if (argument instanceof IdentifierTree && method != null) {
                Element named = trees.getElement(new TreePath(getCurrentPath(), argument));
                int index = method.getParameters().indexOf(named);
                if (index >= 0) value = "p" + index;
            }
            values.add(value);
        }
        return values.stream().allMatch(String::isEmpty) ? "" : String.join(",", values);
    }

    /** The static type the call is made on: what is before the dot, or the class the code is in. */
    private String receiverOf(MethodInvocationTree node, Element target) {
        if (target != null && target.getModifiers().contains(Modifier.STATIC)) return "";
        ExpressionTree select = node.getMethodSelect();
        if (select instanceof MemberSelectTree) {
            TypeMirror type = trees.getTypeMirror(new TreePath(getCurrentPath(), ((MemberSelectTree) select).getExpression()));
            return type == null ? "" : typeName(type);
        }
        return classElement == null ? "" : qualifiedName(classElement);
    }

    /** Scans the arguments that are values, then records the call, then the lambdas, as they run. */
    private void inEvaluationOrder(List<? extends ExpressionTree> arguments, Runnable record) {
        for (ExpressionTree argument : arguments) {
            if (!(argument instanceof LambdaExpressionTree)) scan(argument, null);
        }
        record.run();
        for (ExpressionTree argument : arguments) {
            if (argument instanceof LambdaExpressionTree) scan(argument, null);
        }
    }

    @Override public Void visitMethodInvocation(MethodInvocationTree node, Void unused) {
        ExpressionTree select = node.getMethodSelect();
        if (select instanceof MemberSelectTree) scan(((MemberSelectTree) select).getExpression(), null);
        Element target = trees.getElement(getCurrentPath());
        inEvaluationOrder(node.getArguments(), () -> call(target, node, "call", node.getArguments(), receiverOf(node, target)));
        return null;
    }

    @Override public Void visitNewClass(NewClassTree node, Void unused) {
        if (node.getEnclosingExpression() != null) scan(node.getEnclosingExpression(), null);
        Element target = trees.getElement(getCurrentPath());
        // An anonymous class's constructor is javac's own. Its methods are read as the class's.
        boolean anonymous = node.getClassBody() != null;
        inEvaluationOrder(node.getArguments(), () -> {
            if (!anonymous) call(target, node, "construct", node.getArguments(), "");
        });
        if (anonymous) scan(node.getClassBody(), null);
        return null;
    }

    @Override public Void visitMemberReference(MemberReferenceTree node, Void unused) {
        scan(node.getQualifierExpression(), null);
        // A reference kept in a field, as in `Comparator c = Foo::compare`, runs later: building does not run it.
        if (!building) call(trees.getElement(getCurrentPath()), node, "reference", null, "");
        return null;
    }

    @Override public Void visitLambdaExpression(LambdaExpressionTree node, Void unused) {
        // A lambda kept in a field runs later, not while the object is built.
        if (building) return null;
        int was = callbackDepth;
        if (!node.getParameters().isEmpty()) callbackDepth++;
        scan(node.getBody(), null);
        callbackDepth = was;
        return null;
    }

    // ---------- annotations ----------

    /** One A row per annotation: its class, its values as JSON, and the annotations its own class carries. */
    private void annotations(String id, Element element) {
        for (AnnotationMirror annotation : element.getAnnotationMirrors()) {
            TypeElement type = (TypeElement) annotation.getAnnotationType().asElement();
            Set<String> meta = new LinkedHashSet<>();
            metaAnnotations(type, meta, 0);
            row("A", id, type.getQualifiedName(), json(annotation), String.join("|", meta));
        }
    }

    private void metaAnnotations(TypeElement type, Set<String> found, int depth) {
        if (depth > 3) return;
        for (AnnotationMirror annotation : type.getAnnotationMirrors()) {
            TypeElement holder = (TypeElement) annotation.getAnnotationType().asElement();
            String name = holder.getQualifiedName().toString();
            if (name.startsWith("java.lang.annotation.") || name.startsWith("kotlin.") || !found.add(name)) continue;
            metaAnnotations(holder, found, depth + 1);
        }
    }

    private String json(AnnotationMirror annotation) {
        StringJoiner fields = new StringJoiner(",", "{", "}");
        for (Map.Entry<? extends ExecutableElement, ? extends AnnotationValue> entry : annotation.getElementValues().entrySet()) {
            fields.add(quoted(entry.getKey().getSimpleName().toString()) + ":" + json(entry.getValue().getValue()));
        }
        return fields.toString();
    }

    private String json(Object value) {
        if (value instanceof String) return quoted((String) value);
        if (value instanceof Number || value instanceof Boolean) return value.toString();
        if (value instanceof Character) return quoted(value.toString());
        if (value instanceof TypeMirror) return quoted(typeName((TypeMirror) value));
        if (value instanceof VariableElement) return quoted(((VariableElement) value).getSimpleName().toString());
        if (value instanceof AnnotationMirror) {
            AnnotationMirror nested = (AnnotationMirror) value;
            String body = json(nested);
            String type = quoted("@") + ":" + quoted(((TypeElement) nested.getAnnotationType().asElement()).getQualifiedName().toString());
            return body.equals("{}") ? "{" + type + "}" : "{" + type + "," + body.substring(1);
        }
        if (value instanceof List) {
            StringJoiner items = new StringJoiner(",", "[", "]");
            for (Object item : (List<?>) value) items.add(json(((AnnotationValue) item).getValue()));
            return items.toString();
        }
        return "null";
    }

    private static String quoted(String text) {
        StringBuilder out = new StringBuilder("\"");
        for (char c : text.toCharArray()) {
            if (c == '"' || c == '\\') out.append('\\').append(c);
            else if (c < 0x20) out.append(String.format("\\u%04x", (int) c));
            else out.append(c);
        }
        return out.append('"').toString();
    }
}
