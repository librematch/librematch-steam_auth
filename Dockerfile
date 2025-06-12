# 1. Base Image
FROM python:3.11-slim-bookworm

# 2. Install uv
RUN pip install uv

# 3. Set Up Application Directory
WORKDIR /app

# Set environment variables for uv
ENV UV_CACHE_DIR=/tmp/.uv-cache
ENV HOME=/tmp

# 4. Copy Project Files
COPY pyproject.toml uv.lock README.md .env ./ 
COPY poc_steam_proxy/ ./poc_steam_proxy/

# 5. Install Dependencies and activate environment
RUN uv sync && uv run pip install -e .

# 6. Expose Port
EXPOSE 5000

# 8. Define Default Command
CMD [".venv/bin/python", "-m", "poc_steam_proxy"]
