def main() -> None:
    """`uv run backend` starts the API on :8000 with reload."""
    import uvicorn

    uvicorn.run("backend.main:app", host="127.0.0.1", port=8000, reload=True)
