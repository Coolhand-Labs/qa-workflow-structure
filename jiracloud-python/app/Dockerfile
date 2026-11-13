# The listener, poller and agent. Built by `az acr build` in Azure (make deploy)
# and locally by `make test`, both from a context that scripts/build-context.sh
# assembles: app/, plus the repository's shared/ and generator/.
#
# Unlike the local demos, shared/ and generator/ are baked into the image: the
# pods run in AKS, far from this checkout. A merged Coolhand PR to generator/
# takes effect after `make deploy`.
FROM python:3.12-slim
WORKDIR /srv
COPY app/requirements.txt /srv/app/requirements.txt
RUN pip install --no-cache-dir -r /srv/app/requirements.txt
COPY shared /srv/shared
COPY generator /srv/generator
COPY app /srv/app
RUN useradd --uid 10001 --no-create-home agent
USER 10001
ENV PYTHONUNBUFFERED=1
EXPOSE 8000
CMD ["uvicorn", "app.listener.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
