package atlas;

import java.io.File;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.List;
import javax.tools.ToolProvider;

/**
 * javac with the Atlas plugin added, for Maven. Maven is told to fork its compiler and run this instead of
 * javac (-Dmaven.compiler.fork=true -Dmaven.compiler.executable=<a script that runs this>), so the
 * project's pom.xml is never changed. Maven hands its options in an @argfile; this reads them, puts the
 * plugin where javac looks for plugins (the processor path when there is one, else the class path, which
 * keeps annotation processors such as Lombok found where they were), and runs the JDK's own compiler.
 */
public final class Javac {
    public static void main(String[] given) throws Exception {
        List<String> args = new ArrayList<>();
        for (String arg : given) {
            if (arg.startsWith("@")) args.addAll(argumentFile(Path.of(arg.substring(1))));
            else args.add(arg);
        }
        args.removeIf(arg -> arg.startsWith("-J"));  // options for a forked JVM; this one is already running
        String plugin = new File(Javac.class.getProtectionDomain().getCodeSource().getLocation().toURI()).getPath();
        if (!appendTo(args, plugin, "-processorpath", "--processor-path")
            && !appendTo(args, plugin, "-classpath", "-cp", "--class-path")) {
            args.add(0, plugin);
            args.add(0, "-classpath");
        }
        args.add("-Xplugin:CodeAtlas");
        System.exit(ToolProvider.getSystemJavaCompiler().run(null, null, null, args.toArray(new String[0])));
    }

    /** Adds the plugin to the path after the first of these options. False when none is there. */
    private static boolean appendTo(List<String> args, String plugin, String... options) {
        for (int i = 0; i < args.size() - 1; i++) {
            if (List.of(options).contains(args.get(i))) {
                args.set(i + 1, args.get(i + 1) + File.pathSeparator + plugin);
                return true;
            }
        }
        return false;
    }

    /** The arguments in a javac @argfile: separated by white space, each perhaps in double or single quotes. */
    private static List<String> argumentFile(Path file) throws Exception {
        String text = Files.readString(file);
        List<String> found = new ArrayList<>();
        StringBuilder current = null;
        char quote = 0;
        for (int i = 0; i < text.length(); i++) {
            char c = text.charAt(i);
            if (quote != 0) {
                if (c == quote) quote = 0;
                else if (c == '\\' && i + 1 < text.length()) current.append(text.charAt(++i));
                else current.append(c);
            } else if (c == '"' || c == '\'') {
                quote = c;
                if (current == null) current = new StringBuilder();
            } else if (Character.isWhitespace(c)) {
                if (current != null) found.add(current.toString());
                current = null;
            } else {
                if (current == null) current = new StringBuilder();
                current.append(c);
            }
        }
        if (current != null) found.add(current.toString());
        return found;
    }
}
