# The Python runtime of the listener, poller and agent (app/). Chosen with
# APP_RUNTIME=python in .env; see "Runtimes" in qa_workflow_plan.md.
FROM python:3.12-slim
WORKDIR /srv
COPY app/requirements.txt /srv/app/requirements.txt
RUN pip install --no-cache-dir -r /srv/app/requirements.txt
COPY app /srv/app
COPY shared /srv/shared
ENV PYTHONUNBUFFERED=1
EXPOSE 8000
HEALTHCHECK --interval=5s --retries=20 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://localhost:8000/health', timeout=3)"]
CMD ["uvicorn", "app.listener.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
