"""One source file's text and the ways its positions are counted.

Python's ast counts columns in UTF-8 bytes, the language server in UTF-16 units and the snapshot in
characters. A file keeps its lines so each can be turned into the others.
"""
import ast


class Text:
    def __init__(self, path, code):
        self.path = path
        self.code = code
        self.lines = code.split("\n")
        self.starts = [0]
        for line in self.lines:
            self.starts.append(self.starts[-1] + len(line) + 1)
        try:
            self.tree = ast.parse(code)
        except (SyntaxError, ValueError):  # not Python 3 the parser reads: the file has no declarations
            self.tree = None

    def column(self, line, byte_col):
        """A column in characters, from ast's column in bytes."""
        text = self.lines[line - 1] if 0 < line <= len(self.lines) else ""
        return byte_col if text.isascii() else len(text.encode()[:byte_col].decode(errors="replace"))

    def offset(self, line, byte_col):
        """A character offset into the file."""
        return self.starts[min(max(line, 1), len(self.lines)) - 1] + self.column(line, byte_col)

    def utf16(self, line, byte_col):
        """A column in UTF-16 units, as the language server counts."""
        text = self.lines[line - 1] if 0 < line <= len(self.lines) else ""
        if text.isascii():
            return byte_col
        head = text.encode()[:byte_col].decode(errors="replace")
        return len(head.encode("utf-16-le")) // 2

    def from_utf16(self, line, units):
        """A column in characters, from the language server's UTF-16 column (line counts from 1)."""
        text = self.lines[line - 1] if 0 < line <= len(self.lines) else ""
        if text.isascii():
            return units
        count = 0
        for index, ch in enumerate(text):
            if count >= units:
                return index
            count += 2 if ord(ch) > 0xFFFF else 1
        return len(text)

    def source(self, node):
        """The text of an expression, as written."""
        return ast.get_source_segment(self.code, node) or ""
