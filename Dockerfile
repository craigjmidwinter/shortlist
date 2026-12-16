FROM python:3.12-slim
WORKDIR /app
COPY . /app
ENV JOBKIT_HOST=127.0.0.1 JOBKIT_DATA=/data
EXPOSE 8787
CMD ["python3", "server/app.py"]
