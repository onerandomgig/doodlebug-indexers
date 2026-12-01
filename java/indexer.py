"""The Java indexer. Give it a checked-out Maven or Gradle project and it returns the facts the viewer draws:
modules, files, classes, functions, the calls between them, and, through the Spring adapter
(indexers/jvm/spring.py), the routes, jobs, listeners and tables Spring declares.

It compiles the project with its own build and a small javac plugin (AtlasPlugin.java), so every call is
the one javac resolved, not a guess from names. Nothing is written into the project's build files: Gradle
gets an init script, Maven a forked compiler that adds the plugin (Javac.java). It needs the project to
build: Maven or Gradle (a wrapper in the project, or on the PATH), and a JDK the project accepts.

A Gradle project with Kotlin production code is the Kotlin indexer's, which runs this plugin in the same
build for the project's Java, so one map holds both languages.
"""
from pathlib import Path
import os
import re
import shutil
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "jvm"))  # shared with the Kotlin indexer: records, spring, jdks

from facts import read_facts
from jdks import installed_jdks, javac_plugin
# atlas/background.py asks these how start-up code runs; atlas/domain.py asks where SQL can be.
from runs import callback, repeats, sql_text  # noqa: F401

LANGUAGE = "java"
SKIPPED_FOLDERS = {"build", "target", ".gradle", "node_modules", ".git"}
# The newest Java each Gradle version runs on, from Gradle's compatibility table.
GRADLE_RUNS_ON = [((9, 1), 25), ((8, 14), 24), ((8, 10), 23), ((8, 8), 22), ((8, 5), 21), ((7, 6), 19),
                  ((7, 5), 18), ((7, 3), 17), ((7, 0), 16), ((6, 7), 15), ((0, 0), 11)]


def kotlin_reads(files):
    """The Kotlin indexer's own test: a Gradle wrapper and Kotlin production code. Such a project is its."""
    return "gradlew" in files and any(p.endswith(".kt") and "src/main/kotlin/" in p for p in files)


def reads(files):
    """understands(), from the paths git tracks: a Maven or Gradle build and Java production code."""
    builds = any(p.rsplit("/", 1)[-1] in ("pom.xml", "build.gradle", "build.gradle.kts") for p in files)
    java = any(p.endswith(".java") and "src/main/java/" in p for p in files)
    return builds and java and not kotlin_reads(files)


def understands(source):
    done = subprocess.run(["git", "-C", str(source), "ls-files"], capture_output=True, text=True)
    files = done.stdout.split("\n") if done.returncode == 0 else \
        [p.relative_to(source).as_posix() for p in Path(source).rglob("*") if p.is_file()]
    return reads(files)


def run(args, **kwargs):
    subprocess.run([str(arg) for arg in args], check=True, **kwargs)


def tool(source, wrapper, command):
    """The project's own wrapper, else the tool on the PATH. Stops with a reason when there is neither."""
    if (source / wrapper).is_file():
        os.chmod(source / wrapper, 0o755)
        return source / wrapper
    found = shutil.which(command)
    if not found:
        raise SystemExit(f"Reading this Java project needs {command}: it has no {wrapper} and {command} is not installed.")
    return found


def gradle_version(source):
    """The Gradle version the wrapper asks for, or None without a wrapper."""
    properties = source / "gradle/wrapper/gradle-wrapper.properties"
    found = re.search(r"gradle-(\d+)\.(\d+)", properties.read_text()) if properties.is_file() else None
    return (int(found[1]), int(found[2])) if found else None


def jdk_for_gradle(version, jdks):
    """The newest installed JDK this Gradle runs on."""
    newest = next(java for since, java in GRADLE_RUNS_ON if version >= since) if version else jdks[0][0]
    usable = [(major, home) for major, home in jdks if major <= newest]
    if not usable:
        raise SystemExit(f"This project's Gradle {version[0]}.{version[1]} runs on Java {newest} or older. "
                         f"Install a JDK {newest} and index again.")
    return Path(usable[0][1])


def check_toolchain(source, jdks):
    """A Gradle toolchain names the Java the project compiles with. Without that JDK, say so plainly, unless
    the build may download one itself (the foojay resolver)."""
    settings = " ".join(p.read_text() for p in source.glob("settings.gradle*"))
    if "foojay" in settings:
        return
    for build in source.glob("**/build.gradle*"):
        if SKIPPED_FOLDERS & set(build.relative_to(source).parts):
            continue
        wanted = re.search(r"JavaLanguageVersion\.of\(\s*(\d+)\s*\)|jvmToolchain\(\s*(\d+)\s*\)", build.read_text())
        major = wanted and int(wanted[1] or wanted[2])
        if major and major not in {m for m, _home in jdks}:
            raise SystemExit(f"This project compiles with Java {major} (its Gradle toolchain). Install a JDK {major} and index again.")


def build_with_gradle(source, plugin, jdks):
    check_toolchain(source, jdks)
    java = jdk_for_gradle(gradle_version(source), jdks)
    env = dict(os.environ, JAVA_HOME=str(java), ATLAS_JAVAC_PLUGIN=str(plugin))
    run([tool(source, "gradlew", "gradle"), "compileJava", "-I", HERE / "atlas.init.gradle",
         "-Porg.gradle.java.installations.paths=" + ",".join(home for _, home in jdks),
         "--no-build-cache", "--no-daemon", "--console=plain"], cwd=source, env=env)


# Checks a Maven build may run before compiling. None of them changes what is compiled.
MAVEN_SKIPS = ["-Dcheckstyle.skip", "-Denforcer.skip", "-Dspotless.check.skip", "-Dspring-javaformat.skip",
               "-Djacoco.skip", "-Drat.skip", "-Dlicense.skip", "-Dmaven.javadoc.skip", "-Dpmd.skip",
               "-Dspotbugs.skip", "-Dmodernizer.skip", "-Danimal.sniffer.skip"]


def build_with_maven(source, plugin, work, java):
    """Maven forks its compiler and runs ours, a script that runs Javac.java, which adds the plugin."""
    compiler = work / "javac-with-atlas"
    compiler.write_text(f'#!/bin/sh\nexec "{java}/bin/java" -cp "{plugin}" atlas.Javac "$@"\n')
    compiler.chmod(0o755)
    env = dict(os.environ, JAVA_HOME=str(java))
    run([tool(source, "mvnw", "mvn"), "-B", "-q", "compile", "-DskipTests", "-Dmaven.compiler.fork=true",
         "-Dmaven.compiler.executable=" + str(compiler), "-Dmaven.compiler.useIncrementalCompilation=false",
         *MAVEN_SKIPS], cwd=source, env=env)


def index(source, work):
    """Compile the checkout in `source` with the plugin and return the facts. `work` is scratch space."""
    source, work = Path(source), Path(work)
    (source / ".atlas-root").write_text("")  # tells the plugin where the repository starts
    jdks = installed_jdks()
    java = Path(jdks[0][1])
    plugin = javac_plugin(work, java)
    print("Step: Compiling with javac", flush=True)
    if (source / "pom.xml").is_file():
        build_with_maven(source, plugin, work, java)
    else:
        build_with_gradle(source, plugin, jdks)
    return read_facts(source)
