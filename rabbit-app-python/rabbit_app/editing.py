def character_index(text: str, offset: int) -> int:
    if offset < 0:
        return len(text)
    return len(text.encode("utf-16-le")[:offset * 2].decode("utf-16-le", errors="ignore"))


def selection_offset(text: str, index: int) -> int:
    return len(text[:index].encode("utf-16-le")) // 2


def replace_selection(text: str, start: int, end: int, replacement: str) -> tuple[str, int]:
    start, end = sorted((character_index(text, start), character_index(text, end)))
    updated = text[:start] + replacement + text[end:]
    return updated, selection_offset(updated, start + len(replacement))


def indent_selection(text: str, start: int, end: int, outdent: bool = False) -> tuple[str, int, int]:
    first, last = sorted((character_index(text, start), character_index(text, end)))
    if first == last and not outdent:
        updated, cursor = replace_selection(text, start, end, "    ")
        return updated, cursor, cursor
    line_start = text.rfind("\n", 0, first) + 1
    line_end = text.find("\n", last)
    if last > first and text[last - 1:last] == "\n":
        line_end = last - 1
    if line_end < 0:
        line_end = len(text)
    lines = text[line_start:line_end].split("\n")
    if outdent:
        lines = [line[1:] if line.startswith("\t") else line[min(4, len(line) - len(line.lstrip(" "))):] for line in lines]
    else:
        lines = ["    " + line for line in lines]
    replacement = "\n".join(lines)
    updated = text[:line_start] + replacement + text[line_end:]
    return updated, selection_offset(updated, line_start), selection_offset(updated, line_start + len(replacement))