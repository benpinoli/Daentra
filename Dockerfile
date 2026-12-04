FROM ghcr.io/astral-sh/uv:0.11.7 AS uv
FROM python:3.13-slim
COPY --from=uv /uv /usr/local/bin/uv

ENV UV_PYTHON_DOWNLOADS=never UV_LINK_MODE=copy PYTHONUNBUFFERED=1 DAENTRA_DATA=/var/lib/daentra
WORKDIR /app
COPY pyproject.toml uv.lock /app/
RUN uv sync --locked --no-dev --group data --group cloud --no-install-project
COPY daentra /app/daentra
COPY mobile-treatment-demo/dist/denver/denver.json /app/mobile-treatment-demo/dist/denver/denver.json
RUN uv sync --locked --no-dev --group data --group cloud \
    && useradd -r -u 10001 -m daentra \
    && mkdir -p /var/lib/daentra \
    && chown daentra /var/lib/daentra
ENV PATH="/app/.venv/bin:$PATH"
USER daentra
EXPOSE 8000
ENTRYPOINT ["daentra"]
CMD ["serve", "--host", "0.0.0.0"]
