# Kotlin indexer

Reads a Gradle project written in Kotlin.

## How it works

1. `indexer.py` compiles the project with a small compiler plugin, `AtlasPlugin.kt`. The plugin writes down every class, function and call as the Kotlin compiler resolved it, so a call is never guessed from a name. A call in a class's `init` block or in a property's initializer runs while the object is built, so it is recorded as a call of the class's constructor.
   For each call it also writes what is known of its arguments as compiled: a literal `null`, `true` or `false`, one left out so the default applies, or the caller's own parameter handed on unchanged. And when the call sits under a plain test of one of its function's own parameters, it writes that test: `if (p != null)`, `if (flag)`, `!flag`, `&&`, `||`, `p?.let { }`, a `when` branch, or an earlier `if (p == null) return` or `p ?: return` in the same block. Any other condition counts as none.
2. `facts.py` turns those records into modules, files, types and functions. A module is any Gradle project with a `src/main/kotlin` folder, wherever it sits.
3. `routes.py` finds the HTTP operations. If the repository has OpenAPI files, each documented operation is matched to its Ktor handler. If it has none, every route the code registers is an operation. A `handle { }` block answers every method on its route, such as a catch-all `route("{...}")`, so its method is `ANY`.
4. Spring Boot services: the plugin also writes each declaration's annotations, each property's type, and the static types a call is made on and given, as the Java plugin does. `../jvm/spring.py`, shared with the Java indexer (see `../java/README.md`), turns them into Spring routes, `@Scheduled` jobs, message listeners, event calls, the tables `@Entity` classes declare and the tables Spring Data repositories read and write, beside the Ktor routes. A repository with no Spring annotations gets nothing from it.
5. Java beside the Kotlin: when a module has a `src/main/java` folder, the same Gradle build compiles it with the Java indexer's javac plugin, and its classes, functions and calls join the map (see "Mixed Kotlin and Java" in `../java/README.md`).
6. `runs.py` answers two questions about how start-up code runs, for `atlas/background.py`: whether a call sits in a lambda that takes parameters (a callback someone else runs later), and whether a function starts a coroutine or thread and waits in it, or puts work on a timer (work that keeps running).

## What it needs

- The project must build with `./gradlew compileKotlin`.
- A JDK the project accepts. It runs Gradle on the newest JDK installed and tells Gradle about the others.
- The project's Kotlin compiler in the local Gradle cache. Building the project once puts it there.

## What it does not see

- Routes whose path is worked out at run time. A path held in a constant, or passed as a string to a function that registers the route, is followed; any other path is not, and with no OpenAPI file such a route is left out.
- Calls made through reflection, or chosen by configuration.
- Calls made in a property's initializer at the top of a file, outside any class. They run when the file's class is first loaded, which no function stands for.
- A lambda or function reference in a property initializer is taken as kept for later, as in `val check = { ... }`, `Pool(open = ::connect)` or `by lazy { ... }`, so building the object does not run it. Two kinds count as run at once: one handed to an inline function such as `apply` or `map`, and a builder block, a lambda typed `T.() -> Unit` that is given nothing but the thing it configures, as in `HttpClient { install(...) }` or `Json { ... }`. A lambda that is given values (`onCall { call -> ... }`) or suspends (a request handler, `launch { ... }`) stays kept. Two errors remain. A plain lambda that a function which is not inline runs straight away, such as `joinToString { ... }`, or a lambda passed to Java as an interface, is missed. A plugin's builder block, such as `createApplicationPlugin { ... }`, runs when the plugin is installed, not when it is built, yet counts as run while building.
- In a function's own body every lambda counts as run at once, so a callback a function only hands on, such as `Pool(open = { ... })`, is recorded as that function's calls. The shape of a lambda does not tell the two apart there: wrappers that run their block straight away take plain lambdas as often as callbacks do.
- A callback written with the implicit `it`, such as `forEach { send(it) }`. `runs.py` knows a callback only by its named parameters.
- Web frameworks other than Ktor and Spring.
- A guard on anything but a parameter, such as a local `val` that is not a plain copy of one, a property, or a `var`. A test of a nullable `Boolean` against `true` or `false`. A default that is not a literal. A call straight to an override, which inherits its defaults rather than declaring them, so a parameter it leaves out counts as unknown.
