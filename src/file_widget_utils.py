
import re

def sanitize_filename(name: str) -> str:
    name = str(name or "").replace("\\", "/").split("/")[-1]
    name = re.sub(r"[^\w\- .]", "_", name, flags=re.UNICODE).strip(" .")
    name = name[:180].rstrip(" .") or "file"
    stem = name.split(".", 1)[0].rstrip(" .").upper()
    reserved = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
    if stem in reserved:
        name = f"_{name}"
    return name

RISKY_FILE_EXTENSIONS = frozenset({
    ".exe", ".com", ".scr", ".msi", ".msp", ".bat", ".cmd", ".ps1", ".psm1",
    ".vbs", ".vbe", ".js", ".jse", ".wsf", ".wsh", ".hta", ".lnk", ".url",
    ".reg", ".jar", ".chm", ".html", ".htm", ".xhtml", ".svg",
    ".pdf", ".doc", ".docx", ".docm", ".xls", ".xlsx", ".xlsm",
    ".ppt", ".pptx", ".pptm", ".iso", ".img", ".dll", ".sys", ".ocx", ".cpl",
})

def human_readable_size(size: int) -> str:
    for unit in ['B', 'KB', 'MB', 'GB', 'TB']:
        if size < 1024:
            return f"{size:.2f} {unit}"
        size /= 1024
    return f"{size:.2f} PB"


def _copy_stream_limited(source, destination, maximum_bytes, chunk_size=1024 * 1024):
    total = 0
    while True:
        chunk = source.read(chunk_size)
        if not chunk:
            break
        total += len(chunk)
        if total > maximum_bytes:
            raise ValueError("Распакованный файл превышает лимит 1 ГБ.")
        destination.write(chunk)
    return total
