FROM python:3.12-slim
# PDF export inside the container: Debian's Chromium prints the resume and cover note, and pdftotext (poppler-utils)
# reads each PDF back for the ATS check. The app needs no Python package (pdftotext is tried before pypdf).
RUN apt-get update \
    && apt-get install -y --no-install-recommends chromium poppler-utils \
    && rm -rf /var/lib/apt/lists/*
# A fixed non-root user owns the data folder; the app never runs as root in the container.
RUN useradd --uid 10001 --user-group --create-home --shell /usr/sbin/nologin shortlist \
    && mkdir -p /data && chown 10001:10001 /data && chmod 700 /data
WORKDIR /app
COPY . /app
# Defaults under the older names on purpose: the app reads SHORTLIST_* first, so `-e SHORTLIST_DATA=...` and an
# existing `-e JOBKIT_DATA=...` both override these.
ENV JOBKIT_HOST=127.0.0.1 JOBKIT_DATA=/data CHROME_BIN=/usr/bin/chromium
# Inside this container only, Chromium runs without its own sandbox, which cannot start here without extra privileges.
# The container is the boundary: a non-root user, no added capability, the default seccomp profile, the app bound to
# 127.0.0.1 in the image and published on the host's 127.0.0.1 only by docker-compose.yml. Chromium prints only the
# app's own HTML and fetches nothing while it does (core/render_resume.py). Outside a container the default stays
# sandboxed: nothing else sets this (docs/security.md).
ENV SHORTLIST_BROWSER_NO_SANDBOX=1
USER 10001:10001
EXPOSE 8787
CMD ["python3", "server/app.py"]
