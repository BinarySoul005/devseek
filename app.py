"""Vercel entrypoint for the search API.

Vercel's Python runtime looks for a FastAPI instance named ``app`` in
``app.py`` at the project root. This module exposes the same application that
``uvicorn docsearch.api:app`` runs locally, so the API needs no build command
and no output directory. The read-only SQLite index is added to the function
bundle by ``vercel.json``.
"""

from docsearch.api import create_app

app = create_app()
