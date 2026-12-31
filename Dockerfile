FROM astral/uv:0.14-python3.12-trixie-slim

WORKDIR /site
ENV UV_NO_DEV=1 UV_PYTHON_DOWNLOADS=never
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --locked

COPY . .
RUN useradd --create-home visitor && mkdir -p var && chown visitor var
USER visitor

EXPOSE 8501
CMD [".venv/bin/streamlit", "run", "streamlit_app.py", "--server.address=0.0.0.0", "--server.headless=true"]
