FROM python:3.12-slim
WORKDIR /app
COPY . /app
# Defaults under the older names on purpose: the app reads SHORTLIST_* first, so `-e SHORTLIST_DATA=...` and an
# existing `-e JOBKIT_DATA=...` both override these.
ENV JOBKIT_HOST=127.0.0.1 JOBKIT_DATA=/data
EXPOSE 8787
CMD ["python3", "server/app.py"]
