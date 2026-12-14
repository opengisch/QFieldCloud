FROM python:3.14-slim-trixie

COPY --from=ghcr.io/astral-sh/uv:0.13.12 /uv /uvx /bin/

SHELL ["/bin/bash", "-o", "pipefail", "-c"]

# install Python dependencies
COPY ./requirements.txt /requirements.txt
RUN uv pip install --system --no-cache -r /requirements.txt \
    && rm /requirements.txt

COPY ./purgeobjects.py /purgeobjects.py

# Keep container running to allow ofelia to exec into it.
CMD ["tail", "-f", "/dev/null"]
