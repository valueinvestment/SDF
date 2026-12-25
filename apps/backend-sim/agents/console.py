def console_safe(text: str) -> str:
    """Escape non-ASCII so printing LLM text can't raise on a cp949 Windows console
    (which would otherwise turn a good agent result into the fallback). Keeps newlines."""
    return text.encode("ascii", "backslashreplace").decode("ascii")
