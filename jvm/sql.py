"""Where SQL can be in Java or Kotlin code, for atlas/domain.py: in strings and text blocks that read as SQL.
Only those are searched for table names, so a variable, a field or a view's name that happens to be named
like a table (`owners`, `"owners/findOwners"`) is not taken for one."""
import re

# A text block, a string, a character, or a comment.
LITERAL = re.compile(r'"""[\s\S]*?"""|"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\'|//[^\n]*|/\*[\s\S]*?\*/')
SQL_WORD = re.compile(r"\b(select|insert|update|delete|from|join|into|table|returning|values)\b", re.I)


def sql_text(text):
    """The text with everything but its SQL strings turned to spaces, so offsets stay where they were."""
    out = [c if c == "\n" else " " for c in text]
    for match in LITERAL.finditer(text):
        if not match[0].startswith(("//", "/*")) and SQL_WORD.search(match[0]):
            out[match.start():match.end()] = match[0]
    return "".join(out)
