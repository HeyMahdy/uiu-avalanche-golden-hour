"""Start the server: python -m app"""

import uvicorn

if __name__ == "__main__":
    # One process only: the worker keeps its per-run tasks in memory.
    uvicorn.run("app.main:create_app", factory=True, host="0.0.0.0", port=9000)
