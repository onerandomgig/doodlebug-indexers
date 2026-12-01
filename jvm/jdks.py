"""The JDKs on this machine, and the javac plugin built with one of them."""
from pathlib import Path
import os
import re
import subprocess

JAVA_PLUGIN = Path(__file__).resolve().parent.parent / "java"


def installed_jdks():
    """Every JDK on this machine, newest first, as (major version, home)."""
    homes = [os.environ.get("JAVA_HOME")]
    homes += [str(p) for p in Path("/opt/homebrew/opt").glob("openjdk*/libexec/openjdk.jdk/Contents/Home")]
    homes += [str(p) for p in Path("/Library/Java/JavaVirtualMachines").glob("*/Contents/Home")]
    homes += [str(p) for p in (Path.home() / "Library/Java/JavaVirtualMachines").glob("*/Contents/Home")]
    homes += [str(p) for p in Path("/usr/lib/jvm").glob("*")]
    found = {}
    for home in filter(None, homes):
        release = Path(home) / "release"
        version = re.search(r'^JAVA_VERSION="(\d+)', release.read_text(), re.M) if release.is_file() else None
        if version:
            found.setdefault(str(Path(home).resolve()), int(version[1]))
    if not found:
        raise SystemExit("No JDK found. Set JAVA_HOME.")
    return sorted(((major, home) for home, major in found.items()), reverse=True)


def javac_plugin(work, java):
    """Compile indexers/java/AtlasPlugin.java into a jar javac loads with -Xplugin:CodeAtlas. `java` is a JDK's home.
    It is compiled for Java 17, so a project built on any JDK from 17 on can run it."""
    classes = work / "javac-plugin-classes"
    classes.mkdir(exist_ok=True)
    subprocess.run([str(Path(java) / "bin/javac"), "--release", "17", "-nowarn", "-d", str(classes),
                    str(JAVA_PLUGIN / "AtlasPlugin.java"), str(JAVA_PLUGIN / "Javac.java")], check=True)
    service = classes / "META-INF/services/com.sun.source.util.Plugin"
    service.parent.mkdir(parents=True, exist_ok=True)
    service.write_text("atlas.AtlasPlugin\n")
    jar = work / "javac-plugin.jar"
    subprocess.run([str(Path(java) / "bin/jar"), "cf", str(jar), "-C", str(classes), "."], check=True)
    return jar
