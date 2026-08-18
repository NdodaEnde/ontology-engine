# Ontology Engine runtime.
#
# One image serves any tenant: which database it talks to and which packs it
# loads are configuration, never build inputs. Baking a tenant into an image
# would mean rebuilding to onboard a client, and would make it possible to ship
# the wrong image to the wrong hospital.

FROM python:3.13-slim AS base

# psycopg[binary] ships its own libpq, so no build toolchain is needed.
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# Dependencies first: this layer is cached unless requirements.txt changes, so
# an application edit does not reinstall the world.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY ontology_engine/ ./ontology_engine/
COPY packs/ ./packs/
COPY db/ ./db/
# scripts/ ships in the image so tenant provisioning can run INSIDE the compose
# network — the stack deliberately publishes no Postgres port, so the host
# cannot reach the database and `docker compose run api python scripts/...` is
# the supported onboarding path.
COPY scripts/ ./scripts/

# Run unprivileged. Nothing here needs to write to the filesystem.
RUN useradd --create-home --uid 10001 ontology
USER ontology

EXPOSE 8000

# No default OE_JWT_SECRET and no default OE_PACKS: with OE_ENV=production the
# app refuses to start without them, which is the intended behaviour. A default
# secret in an image is a published secret.
ENV OE_ENV=production \
    OE_LOG_LEVEL=INFO

# The load balancer's check. Deliberately /health, which is public and reveals
# nothing about the deployment.
HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2).status==200 else 1)"

# One worker per container, scaled by running more containers. The connection
# pool is per-process, so N workers × OE_POOL_MAX must stay under the database's
# max_connections — keeping workers at 1 makes that arithmetic obvious.
# --proxy-headers: the throttles key on the CLIENT address, and behind the
# bundled Caddy every request otherwise arrives from the proxy's one IP — so
# eight strangers' reset attempts would 429 the whole tenant. Trusting all
# forwarders is safe HERE because compose publishes no api port: the only
# route in is Caddy. A deployment that exposes the api directly must narrow
# --forwarded-allow-ips to its proxy.
CMD ["python", "-m", "uvicorn", "ontology_engine.runtime.app:app", \
     "--host", "0.0.0.0", "--port", "8000", "--workers", "1", \
     "--proxy-headers", "--forwarded-allow-ips", "*"]
