"""The Kotlin indexer. Give it a checked-out Gradle project and it returns the facts the viewer draws:
modules, files, classes, functions, the calls between them, and the HTTP operations the code serves.

It compiles the project with a small compiler plugin (AtlasPlugin.kt), so every call is the one the
Kotlin compiler resolved, not a guess from names. It needs the project to build: Gradle, a JDK the
project accepts. The Kotlin compiler the project uses is fetched by its own Gradle when it is not cached.
A project that has Java beside its Kotlin is compiled with the Java indexer's javac plugin in the same
build, so its Java is read too. Spring (indexers/jvm/spring.py) is found as in Java.
"""
from pathlib import Path
import os
import re
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "jvm"))  # shared with the Java indexer: records, spring, jdks

from facts import has_java, read_facts
from jdks import installed_jdks, javac_plugin
import sql
# atlas/background.py asks these how start-up code runs: as a callback, or as a loop of its own.
from runs import callback, repeats  # noqa: F401
# atlas/changes.py asks this where functions and route handlers were in code a commit removed.
from regions import code_regions  # noqa: F401

LANGUAGE = "kotlin"
# True once index() has read a repository whose tables are Spring Data entities. Its code then names them as
# fields and paths too (`owners`, "owners/findOwners"), so only SQL strings are searched for table names.
# Other Kotlin keeps its SQL in vals and templates, and all of a function's text is searched, as before.
strings_only = False


def sql_text(text):
    """For atlas/domain.py: where a function's SQL can be."""
    return sql.sql_text(text) if strings_only else text


def understands(source):
    """True when this is a Gradle project with Kotlin production code."""
    has_gradle = (source / "gradlew").is_file()
    return has_gradle and any(source.glob("**/src/main/kotlin/**/*.kt"))


def reads(files):
    """understands(), from the paths git tracks: the desktop app asks before a folder is added, quickly."""
    return "gradlew" in files and any(path.endswith(".kt") and "src/main/kotlin/" in path for path in files)


def run(args, **kwargs):
    subprocess.run([str(arg) for arg in args], check=True, **kwargs)


def kotlin_version(source):
    """The Kotlin version the project builds with, from its version catalogue or its build files."""
    catalogue = source / "gradle/libs.versions.toml"
    if catalogue.exists():
        found = re.search(r'^kotlin\s*=\s*"([^"]+)"', catalogue.read_text(), re.M)
        if found:
            return found[1]
    for build in source.glob("**/build.gradle*"):
        text = build.read_text()
        found = re.search(r'kotlin\("jvm"\)\s+version\s+"([^"]+)"|org\.jetbrains\.kotlin\.jvm["\')]+\s+version\s+"([^"]+)"', text)
        if found:
            return found[1] or found[2]
        # A version held in a val, as in `val kotlinVersion = "2.4.21"` and `kotlin("jvm") version kotlinVersion`.
        named = re.search(r'kotlin\("jvm"\)\s+version\s+(\w+)', text)
        held = named and re.search(r'\bval\s+' + named[1] + r'\s*=\s*"([^"]+)"', text)
        if held:
            return held[1]
    raise SystemExit("Could not find the project's Kotlin version.")


class CompilerMissing(SystemExit):
    """The Kotlin compiler the project uses is not in the Gradle cache."""


def fetch_compiler(source, version, env, jdk_homes):
    """Have the project's own Gradle download its Kotlin compiler. A project never built here needs this."""
    print("Step: Fetching the Kotlin compiler", flush=True)
    run([source / "gradlew", "atlasFetchCompiler", "-I", HERE / "atlas.fetch.gradle",
         "-Porg.gradle.java.installations.paths=" + jdk_homes, "--no-daemon", "--console=plain"],
        cwd=source, env=dict(env, ATLAS_KOTLIN=version))


def compiler_jars(version):
    cache = Path(os.getenv("GRADLE_USER_HOME", Path.home() / ".gradle")) / "caches/modules-2/files-2.1"
    jars = []
    for artifact, ver in [
        ("kotlin-compiler-embeddable", version), ("kotlin-stdlib", version),
        ("kotlin-script-runtime", version), ("kotlin-daemon-embeddable", version),
        ("kotlin-reflect", "*"), ("kotlinx-coroutines-core-jvm", "*"),
        ("annotations", "13.0"),
    ]:
        matches = sorted(p for p in cache.glob(f"*/{artifact}/{ver}/*/{artifact}-*.jar")
                         if not p.name.endswith(("-sources.jar", "-javadoc.jar")))
        if not matches:
            raise CompilerMissing(f"Missing {artifact} for Kotlin {version}. Build the project once with Gradle first.")
        jars.append(str(matches[-1]))
    return os.pathsep.join(jars)


def compile_plugin(work, version, java):
    classes = work / "plugin-classes"
    classes.mkdir(exist_ok=True)
    cp = compiler_jars(version)
    run([java / "bin/java", "-cp", cp, "org.jetbrains.kotlin.cli.jvm.K2JVMCompiler",
         "-no-stdlib", "-no-reflect", "-cp", cp, "-d", classes, HERE / "AtlasPlugin.kt"])
    service = classes / "META-INF/services/org.jetbrains.kotlin.compiler.plugin.CompilerPluginRegistrar"
    service.parent.mkdir(exist_ok=True, parents=True)
    service.write_text("atlas.AtlasRegistrar\n")
    jar = work / "index-plugin.jar"
    run([java / "bin/jar", "cf", jar, "-C", classes, "."])
    return jar


def index(source, work):
    """Compile the checkout in `source` with the plugin and return the facts. `work` is scratch space."""
    (source / ".atlas-root").write_text("")  # tells the plugin where the repository starts
    jdks = installed_jdks()
    java = Path(jdks[0][1])
    version, homes = kotlin_version(source), ",".join(home for _, home in jdks)
    try:
        compiler_jars(version)
    except CompilerMissing:
        fetch_compiler(source, version, dict(os.environ, JAVA_HOME=str(java)), homes)
    plugin = compile_plugin(work, version, java)
    env = dict(os.environ, JAVA_HOME=str(java), ATLAS_PLUGIN=str(plugin))
    tasks, scripts = ["compileKotlin"], ["-I", HERE / "atlas.init.gradle"]
    if has_java(source):
        # Java beside the Kotlin: the same build runs the javac plugin, so one map holds both languages.
        env["ATLAS_JAVAC_PLUGIN"] = str(javac_plugin(work, java))
        tasks.append("compileJava")
        scripts += ["-I", HERE.parent / "java/atlas.init.gradle"]
    # Gradle runs on the newest JDK and may pick any installed one for the project's own toolchain.
    run([source / "gradlew", *tasks, *scripts, "-Porg.gradle.java.installations.paths=" + homes,
         "-Pkotlin.incremental=false", "--no-build-cache", "--no-daemon", "--console=plain"], cwd=source, env=env)
    facts = read_facts(source)
    global strings_only
    strings_only = bool(facts.get("schema"))
    return facts
